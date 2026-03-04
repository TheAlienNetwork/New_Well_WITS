import sys
import os
import socket
import threading
import time
import math
import random
import datetime
import hashlib
import base64
import json
import xml.etree.ElementTree as ET
from collections import deque, defaultdict
from PyQt6.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QVBoxLayout, QGridLayout,
    QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QCheckBox,
    QTextEdit, QComboBox, QTabWidget, QTableWidget, QTableWidgetItem,
    QDialog, QDialogButtonBox, QGroupBox, QFileDialog, QSplitter,
    QScrollArea, QFrame, QHeaderView
)
from PyQt6.QtCore import Qt, QObject, pyqtSignal, QTimer
from PyQt6.QtGui import QClipboard, QBrush, QColor, QPixmap, QGuiApplication
import matplotlib
matplotlib.use('QtAgg')
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
import matplotlib.pyplot as plt
from mpl_toolkits.mplot3d import Axes3D
import numpy as np

# -----------------------------
# Rig State
# -----------------------------
MD = 0.0  # Start from 0 ft
BIT = 0.0  # Start from 0 ft
INC = 8.0  # Current inclination (used for calc_survey)
AZ = 90.0  # Current azimuth (used for calc_survey)
TVD = 0.0  # Current TVD (calculated continuously)
NS = 0.0  # Current NS (calculated continuously)
EW = 0.0  # Current EW (calculated continuously)
# Survey values - only update after connection/survey sequence
SURVEY_INC = 8.0  # Survey inclination (only updates after survey)
SURVEY_AZ = 90.0  # Survey azimuth (only updates after survey)
SURVEY_TVD = 0.0  # Survey TVD (only updates after survey)
SURVEY_NS = 0.0  # Survey NS (only updates after survey)
SURVEY_EW = 0.0  # Survey EW (only updates after survey)
SURVEY_TOOL_TEMP = 165.0  # Tool temp (only updates after connection)
connection_depth = 95.0  # Stand length (ft); when block height reaches 0, add stand and survey
last_conn_md = MD
block_height_start = 95.0  # Block height starts at 95 ft, decreases as bit drills
TF = 0  # Tool Face (Gravity Tool Face)
MTF = 0  # Magnetic Tool Face
HTF = 0  # High Side Tool Face
GAMMA = 80
ROP = 50
GAS = 0.0  # Gas reading (units)
TORQUE = 8.0  # Torque (kft-lbs)
STANDPIPE_PRESSURE = 2800.0  # Standpipe Pressure (psi)
MUD_WEIGHT = 10.5  # Mud Weight (ppg)
VIBRATION = 2.5  # Vibration (g)
start_time = time.time()

running = False
quick_mode = False
server_mode = True
clients = []
clients_lock = threading.Lock()  # Protects clients list for thread-safe add/remove
server_listen_socket_ref = [None]  # [0] = listening socket; stop_sim closes it to release port
server_ws_socket_ref = [None]  # [0] = WebSocket listen socket; stop_sim closes it
rig_state_lock = threading.Lock()  # Protects rig globals for consistent WITS frame snapshots
server_port = 7000
# WITS Level 0 send interval (seconds). Industry typical: 1–10 sec; 1.0 = stable downstream feed.
WITS_SEND_INTERVAL = 1.0
neural_drill_connected = 0  # Connection status: 1 = connected, 0 = not connected
surveys = []  # Store saved surveys
pending_surveys_queue = []  # Surveys from connection (block height 0) to show popup
pending_surveys_lock = threading.Lock()
wits_output_format = "raw"  # Kept for legacy; network output always uses raw WITS now.
wits_tcp_send_enabled = True   # Toggle: send WITS over TCP
wits_ws_send_enabled = True    # Toggle: send WITS over WebSocket
wits_feed_enabled = True       # Toggle: update in-app WITS Feed display
ws_send_json = False           # Legacy toggle; no effect now that WS always sends raw WITS

# WITSML Configuration
witsml_well_uid = "NeuralDrill-Well-001"
witsml_well_name = "Neural Drill Test Well"
witsml_wellbore_uid = "NeuralDrill-Wellbore-001"
witsml_wellbore_name = "Neural Drill Test Wellbore"
witsml_log_uid = "NeuralDrill-Log-001"
witsml_log_name = "Real-Time Drilling Log"

# EDR Simulation parameters
edr_wob = 25.0  # Weight on Bit (klbs)
edr_rop = 50.0  # Rate of Penetration (ft/hr)
edr_torque = 8.0  # Rotary Torque (kft-lbs)
edr_rpm = 150.0  # Rotary RPM
edr_standpipe = 2800.0  # Standpipe Pressure (psi)
edr_flow = 500.0  # Flow Rate (gpm)
edr_depth = 0.0  # Starting depth for EDR plots

# -----------------------------
# Default WITS Channels
# -----------------------------
# NOTE (industry‑standard friendly):
# - We avoid using 0001–0010, which the WITS 0 spec reserves for well IDs,
#   sidetrack numbers, etc. Instead we expose time/depth and drilling data
#   using widely adopted 01xx/01xx‑style item IDs plus vendor‑specific 011x/012x.
wits_channels = {
    "0101": ("Time", lambda: int(time.time()-start_time)),  # Elapsed time (s) → app channel 1
    "0104": ("Hole Depth", lambda: MD),                     # App default channel 4
    "0108": ("Bit Depth", lambda: BIT),                     # App default channel 8
    "0130": ("Block Height", lambda: max(0.0, block_height_start - (BIT - last_conn_md))),  # 95 ft at start, 0 when drilled 95 ft
    "0110": ("Inclination", lambda: SURVEY_INC),
    "0111": ("Azimuth", lambda: SURVEY_AZ),
    "0112": ("Toolface", lambda: MTF if SURVEY_INC < 6.0 else HTF),  # Updates while drilling (MTF/HTF from rig loop)
    "0122": ("Magnetic Tool Face", lambda: MTF),   # Updates while drilling
    "0123": ("High Side Tool Face", lambda: HTF),  # Updates while drilling
    "0131": ("Tool Temp", lambda: SURVEY_TOOL_TEMP),  # Only updates on connection
    "0163": ("Channel 32", lambda: MTF if SURVEY_INC < 6.0 else HTF),  # WITS ID 63, unit deg (Toolface)
    "0144": ("Gamma", lambda: GAMMA),                      # App default directional gamma channel 44
    "0114": ("ROP", lambda: ROP),
    "0115": ("TVD", lambda: TVD),
    "0116": ("Dip", lambda: math.degrees(math.atan2(math.sqrt(SURVEY_NS**2 + SURVEY_EW**2), SURVEY_TVD)) if SURVEY_TVD > 0 else 0),
    "0117": ("Total NS", lambda: SURVEY_NS),
    "0118": ("Total EW", lambda: SURVEY_EW),
    "0119": ("A-Total", lambda: math.sqrt(SURVEY_NS**2 + SURVEY_EW**2)),
    "0121": ("B-Total", lambda: math.sqrt(SURVEY_NS**2 + SURVEY_EW**2 + SURVEY_TVD**2) if SURVEY_TVD > 0 else 0),
    # 6-axis survey (gravity Gx,Gy,Gz and magnetometer Bx,By,Bz from SURVEY_INC/SURVEY_AZ)
    "0124": ("Gx", lambda: math.sin(math.radians(SURVEY_INC)) * math.cos(math.radians(SURVEY_AZ))),
    "0125": ("Gy", lambda: math.sin(math.radians(SURVEY_INC)) * math.sin(math.radians(SURVEY_AZ))),
    "0126": ("Gz", lambda: math.cos(math.radians(SURVEY_INC))),
    "0127": ("Bx", lambda: 55.0 * math.sin(math.radians(SURVEY_INC)) * math.cos(math.radians(SURVEY_AZ))),
    "0128": ("By", lambda: 55.0 * math.sin(math.radians(SURVEY_INC)) * math.sin(math.radians(SURVEY_AZ))),
    "0129": ("Bz", lambda: 55.0 * math.cos(math.radians(SURVEY_INC))),
}
# Per-channel enable: ch_id -> True/False. Missing key = enabled (default True).
channel_enabled = {ch: True for ch in wits_channels}
# Store formulas for custom channels (user-added); built-in channels have no entry
channel_formulas = {}

def _sync_channel_enabled():
    """Ensure channel_enabled has all keys from wits_channels (new channels default enabled)."""
    global channel_enabled
    for ch in wits_channels:
        if ch not in channel_enabled:
            channel_enabled[ch] = True

def _channel_enabled(ch):
    """True if channel should be included in WITS output (user enable/disable)."""
    return channel_enabled.get(ch, True)

def _channel_included_in_wits(ch):
    """True if channel should be included in current WITS output (Bit Depth, MD, Inc, Az, B/A-Totals, Dip, and 6-axis)."""
    return _channel_enabled(ch)

# -----------------------------
# WITSML Channel to UOM (Unit of Measure) Mapping
# -----------------------------
witsml_uom_mapping = {
    "0101": "s",      # Time - seconds
    "0104": "ft",     # Hole Depth - feet (channel 4)
    "0108": "ft",     # Bit Depth - feet (channel 8)
    "0110": "dega",   # Inclination - degrees
    "0111": "dega",   # Azimuth - degrees
    "0112": "dega",   # Toolface - degrees
    "0122": "dega",   # Magnetic Tool Face - degrees
    "0123": "dega",   # High Side Tool Face - degrees
    "0144": "API",    # Gamma - API units (directional gamma channel 44)
    "0130": "ft",     # Block Height - feet
    "0131": "degF",   # Tool Temp - degrees F (only on connection)
    "0163": "dega",   # Channel 32 - WITS ID 63, unit deg
    "0114": "ft/h",   # ROP - feet per hour
    "0115": "ft",     # TVD - feet
    "0116": "dega",   # Dip - degrees
    "0117": "ft",     # Total NS - feet
    "0118": "ft",     # Total EW - feet
    "0119": "ft",     # A-Total - feet
    "0121": "ft",     # B-Total - feet
    "0124": "unitless",  # Gx - gravity component
    "0125": "unitless",  # Gy - gravity component
    "0126": "unitless",  # Gz - gravity component
    "0127": "microT",    # Bx - magnetometer µT
    "0128": "microT",    # By - magnetometer µT
    "0129": "microT",    # Bz - magnetometer µT
}

# -----------------------------
# Survey Calculation
# -----------------------------
def calc_survey(delta_md):
    global TVD, NS, EW
    inc = math.radians(INC)
    az = math.radians(AZ)
    TVD += delta_md * math.cos(inc)
    NS += delta_md * math.sin(inc) * math.cos(az)
    EW += delta_md * math.sin(inc) * math.sin(az)

# -----------------------------
# Safe evaluation environment
# -----------------------------
def evaluate_formula(formula, channel_dict):
    safe_env = {
        "math": math,
        "random": random,
        "time": time.time() - start_time,
        "MD": MD, "BIT": BIT, "TVD": TVD, "NS": NS, "EW": EW,
        "INC": INC, "AZ": AZ, "ROP": ROP, "TF": TF, "MTF": MTF, "HTF": HTF, "GAMMA": GAMMA,
        "GAS": GAS, "TORQUE": TORQUE, "STANDPIPE_PRESSURE": STANDPIPE_PRESSURE,
        "MUD_WEIGHT": MUD_WEIGHT, "VIBRATION": VIBRATION,
        "SURVEY_INC": SURVEY_INC, "SURVEY_AZ": SURVEY_AZ, "SURVEY_TVD": SURVEY_TVD,
        "SURVEY_NS": SURVEY_NS, "SURVEY_EW": SURVEY_EW
    }
    # Add all channel names for reference
    for ch_id, (name, func) in channel_dict.items():
        try:
            safe_env[name] = func()
        except Exception:
            safe_env[name] = 0
    try:
        return eval(formula, {"__builtins__": {}}, safe_env)
    except Exception:
        return 0

# -----------------------------
# Build WITSML-compliant XML
# -----------------------------
def build_witsml():
    """Build WITSML v1.4.1 compliant Log object XML"""
    def safe_float(val):
        """Convert value to float, handling None, NaN, and other edge cases"""
        try:
            if val is None:
                return 0.0
            if isinstance(val, float) and math.isnan(val):
                return 0.0
            fval = float(val)
            if math.isinf(fval):
                return 0.0
            return fval
        except (ValueError, TypeError):
            return 0.0
    
    def safe_int(val):
        """Convert value to int, handling None, NaN, and other edge cases"""
        try:
            if val is None:
                return 0
            if isinstance(val, float) and math.isnan(val):
                return 0
            return int(float(val))
        except (ValueError, TypeError):
            return 0
    
    try:
        now = datetime.datetime.utcnow()
        timestamp = now.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"  # ISO 8601 with milliseconds
        
        # WITSML namespace and schema location
        witsml_frame = '<?xml version="1.0" encoding="UTF-8"?>\n'
        witsml_frame += '<logs xmlns="http://www.witsml.org/schemas/1series" '
        witsml_frame += 'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        witsml_frame += 'version="1.4.1.1">\n'
        witsml_frame += '  <log uid="' + witsml_log_uid + '">\n'
        witsml_frame += '    <name>' + witsml_log_name + '</name>\n'
        witsml_frame += '    <nameWell>' + witsml_well_name + '</nameWell>\n'
        witsml_frame += '    <uidWell>' + witsml_well_uid + '</uidWell>\n'
        witsml_frame += '    <nameWellbore>' + witsml_wellbore_name + '</nameWellbore>\n'
        witsml_frame += '    <uidWellbore>' + witsml_wellbore_uid + '</uidWellbore>\n'
        witsml_frame += '    <objectGrowing>true</objectGrowing>\n'
        witsml_frame += '    <indexType>measured depth</indexType>\n'
        witsml_frame += '    <indexCurve>Bit Depth</indexCurve>\n'
        witsml_frame += '    <direction>increasing</direction>\n'
        witsml_frame += '    <startDateTimeIndex>' + timestamp + '</startDateTimeIndex>\n'
        witsml_frame += '    <endDateTimeIndex>' + timestamp + '</endDateTimeIndex>\n'
        witsml_frame += '    <startIndex uom="ft">' + f'{safe_float(BIT):.2f}' + '</startIndex>\n'
        witsml_frame += '    <endIndex uom="ft">' + f'{safe_float(BIT):.2f}' + '</endIndex>\n'
        witsml_frame += '    <logCurveInfo>\n'
        witsml_frame += '      <mnemonic>Bit Depth</mnemonic>\n'
        witsml_frame += '      <unit>ft</unit>\n'
        witsml_frame += '      <columnIndex>0</columnIndex>\n'
        witsml_frame += '    </logCurveInfo>\n'
        
        # Add logCurveInfo for each channel (only enabled; 6-axis mode excludes standard survey qualifiers)
        column_index = 1
        for ch, (name, func) in wits_channels.items():
            if ch in ["0101", "0104", "0108"]:
                continue
            if not _channel_included_in_wits(ch):
                continue
            # Get UOM for this channel
            uom = witsml_uom_mapping.get(ch, "unitless")
            # Create mnemonic from channel name (remove spaces, limit length)
            mnemonic = name.replace(" ", "").replace("-", "")[:16]
            witsml_frame += '    <logCurveInfo>\n'
            witsml_frame += f'      <mnemonic>{mnemonic}</mnemonic>\n'
            witsml_frame += f'      <unit>{uom}</unit>\n'
            witsml_frame += f'      <columnIndex>{column_index}</columnIndex>\n'
            witsml_frame += '    </logCurveInfo>\n'
            column_index += 1
        
        # Add logData section with actual data values
        witsml_frame += '    <logData>\n'
        # Index value (Bit Depth)
        witsml_frame += f'      <data>{safe_float(BIT):.2f},'
        
        # Add data values for each channel (only enabled; 6-axis mode excludes standard survey qualifiers)
        data_values = []
        for ch, (name, func) in wits_channels.items():
            if ch in ["0101", "0104", "0108"]:
                continue
            if not _channel_included_in_wits(ch):
                continue
            try:
                val = func()
                if ch == "0101":
                    val = safe_int(val)
                    data_values.append(str(val))
                else:
                    val = safe_float(val)
                    data_values.append(f'{val:.2f}')
            except Exception as e:
                print(f"[WITSML WARNING] Error getting value for channel {ch} ({name}): {e}")
                data_values.append("0.00")
        
        witsml_frame += ','.join(data_values)
        witsml_frame += '</data>\n'
        witsml_frame += '    </logData>\n'
        witsml_frame += '  </log>\n'
        witsml_frame += '</logs>\n'
        
        return witsml_frame
    except Exception as e:
        print(f"[WITSML ERROR] Error building WITSML frame: {e}")
        import traceback
        traceback.print_exc()
        return '<?xml version="1.0" encoding="UTF-8"?>\n<logs xmlns="http://www.witsml.org/schemas/1series" version="1.4.1.1">\n  <error>Failed to build WITSML frame</error>\n</logs>\n'

# -----------------------------
# Build WITS frame
# -----------------------------
def build_wits(decoded=False, xml=False, witsml=False):
    global wits_output_format
    def safe_float(val):
        """Convert value to float, handling None, NaN, and other edge cases"""
        try:
            if val is None:
                return 0.0
            # Check for NaN
            if isinstance(val, float) and math.isnan(val):
                return 0.0
            # Convert to float
            fval = float(val)
            # Check for infinity
            if math.isinf(fval):
                return 0.0
            return fval
        except (ValueError, TypeError):
            return 0.0
    
    def safe_int(val):
        """Convert value to int, handling None, NaN, and other edge cases"""
        try:
            if val is None:
                return 0
            # Check for NaN
            if isinstance(val, float) and math.isnan(val):
                return 0
            # Convert to int
            ival = int(float(val))
            return ival
        except (ValueError, TypeError):
            return 0

    with rig_state_lock:
        # Always build standard WITS Level 0 frames for interoperability
        # for external consumption. XML/WITSML/JSON are no longer used for network output.
        if witsml:
            return build_witsml()
        if xml:
            try:
                now = datetime.datetime.now()
                xml_frame = '<?xml version="1.0" encoding="UTF-8"?>\n'
                xml_frame += '<WITS>\n'
                xml_frame += f'  <Timestamp>{now.strftime("%Y-%m-%dT%H:%M:%S")}</Timestamp>\n'
                xml_frame += '  <Records>\n'
                xml_frame += '    <Record ID="00">\n'
                if _channel_enabled("0101"):
                    xml_frame += f'      <Item ID="0101">{safe_int(time.time() - start_time)}</Item>\n'
                if _channel_enabled("0104"):
                    xml_frame += f'      <Item ID="0104">{safe_float(MD):.2f}</Item>\n'
                if _channel_enabled("0108"):
                    xml_frame += f'      <Item ID="0108">{safe_float(BIT):.2f}</Item>\n'
                xml_frame += '    </Record>\n'
                xml_frame += '    <Record ID="02">\n'
                for ch, (name, func) in wits_channels.items():
                    if ch in ["0101", "0104", "0108"]:
                        continue
                    if not _channel_included_in_wits(ch):
                        continue
                    try:
                        val = func()
                        if ch == "0101":
                            val = safe_int(val)
                            xml_frame += f'      <Item ID="{ch}" Name="{name}">{val}</Item>\n'
                        else:
                            val = safe_float(val)
                            xml_frame += f'      <Item ID="{ch}" Name="{name}">{val:.2f}</Item>\n'
                    except Exception as e:
                        print(f"[WITS WARNING] Error getting value for channel {ch} ({name}): {e}")
                        xml_frame += f'      <Item ID="{ch}" Name="{name}">0.00</Item>\n'
                xml_frame += '    </Record>\n'
                xml_frame += '  </Records>\n'
                xml_frame += '</WITS>\n'
                return xml_frame
            except Exception as e:
                print(f"[WITS ERROR] Error building XML WITS frame: {e}")
                import traceback
                traceback.print_exc()
                return '<?xml version="1.0" encoding="UTF-8"?>\n<WITS>\n  <Error>Failed to build XML frame</Error>\n</WITS>\n'
        if not decoded:
            # Standard WITS Level 0 (ASCII) with explicit frame markers expected by your app:
            #   &&          ← start of frame
            #   00          ← header record
            #   0101,...    ← elapsed time
            #   0104,...    ← hole depth (channel 4)
            #   0108,...    ← bit depth (channel 8)
            #   02          ← data record
            #   <other channels...>
            #   !!          ← end of frame
            try:
                # Record 00 header
                frame = "&&\r\n"
                frame += "00\r\n"
                frame += f"0101,{safe_int(time.time() - start_time)}\r\n"
                frame += f"0104,{safe_float(MD):.2f}\r\n"   # Hole Depth → channel 4
                frame += f"0108,{safe_float(BIT):.2f}\r\n"  # Bit Depth → channel 8
            except Exception as e:
                print(f"[WITS ERROR] Error building Record 00: {e}")
                import traceback
                traceback.print_exc()
                frame = "&&\r\n00\r\n0101,0\r\n0104,0.00\r\n0108,0.00\r\n"
            # Record 02 drilling data
            try:
                frame += "02\r\n"
                for ch, (name, func) in wits_channels.items():
                    # Skip channels already in Record 00
                    if ch in ["0101", "0104", "0108"]:
                        continue
                    if not _channel_included_in_wits(ch):
                        continue
                    try:
                        val = func()
                        if ch == "0101":
                            val = safe_int(val)
                            frame += f"{ch},{val}\r\n"
                        else:
                            val = safe_float(val)
                            frame += f"{ch},{val:.2f}\r\n"
                    except Exception as e:
                        print(f"[WITS WARNING] Error getting value for channel {ch} ({name}): {e}")
                        frame += f"{ch},0.00\r\n"
            except Exception as e:
                print(f"[WITS ERROR] Error building Record 02: {e}")
                import traceback
                traceback.print_exc()
            frame += "!!\r\n"
            return frame
        else:
            frame = "Neural Drill\n"
            frame += "=" * 50 + "\n"
            for ch, (name, func) in wits_channels.items():
                if not _channel_included_in_wits(ch):
                    continue
                try:
                    val = func()
                    if ch == "0101":
                        val = safe_int(val)
                        frame += f"{name} = {val}\n"
                    else:
                        val = safe_float(val)
                        frame += f"{name} = {val:.2f}\n"
                except Exception as e:
                    frame += f"{name} = 0.00\n"
            return frame

# -----------------------------
# Get Local IP Address
# Prefer server IP (default route); use Ethernet IP only when plugged in via Ethernet (10.0.0.x).
# -----------------------------
def get_local_ip():
    server_ip = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        server_ip = s.getsockname()[0]
        s.close()
    except OSError:
        pass
    # When plugged in via Ethernet (e.g. 10.0.0.x), use that IP instead of server IP
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.0.0.1", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip.startswith("10.0.0."):
            return ip
    except OSError:
        pass
    if server_ip:
        return server_ip
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return "127.0.0.1"

# -----------------------------
# EDM (Electronic Drilling Measurement) File Parser
# Industry standard oil & gas EDM XML format
# -----------------------------
def parse_edm_file(filepath):
    """Parse an EDM XML file and return structured data by element type."""
    result = defaultdict(list)
    result["_file_info"] = {"path": filepath, "version": "", "error": None}
    try:
        tree = ET.parse(filepath)
        root = tree.getroot()
        # Get processing instruction for version (first line of file)
        with open(filepath, "r", encoding="utf-8", errors="replace") as f:
            first_lines = "".join(f.readline() for _ in range(3))
            if "DB_Version=" in first_lines:
                import re
                m = re.search(r'DB_Version=([^\s;>]+)', first_lines)
                if m:
                    result["_file_info"]["version"] = m.group(1).strip('"')
        # Iterate all elements (EDM uses flat structure under <export>)
        for elem in root.iter():
            if elem.tag and elem.tag.strip():
                tag = elem.tag.strip()
                attrs = dict(elem.attrib) if elem.attrib else {}
                if attrs:
                    result[tag].append(attrs)
        return dict(result)
    except ET.ParseError as e:
        result["_file_info"]["error"] = f"XML Parse Error: {e}"
        return dict(result)
    except Exception as e:
        result["_file_info"]["error"] = str(e)
        return dict(result)

def get_edm_display_name(tag):
    """Human-readable name for EDM element tags."""
    names = {
        "TOPLEVEL": "Top Level (Geo)",
        "CD_GEO_SYSTEM": "Geo System",
        "CD_GEO_ZONE": "Geo Zone",
        "CD_GEO_DATUM": "Geo Datum",
        "CD_GEO_ELLIPSOID": "Geo Ellipsoid",
        "MD_SITE_TIGHT_GROUP": "Site Tight Group",
        "CD_POLICY": "Policy",
        "CD_SURVEY_TOOL": "Survey Tools",
        "DP_TOOL_TERM": "Tool Terms",
        "CD_WELL": "Wells",
        "CD_WELL_ALL": "Wells (All)",
        "CD_WELLBORE": "Wellbores",
        "CD_DATUM": "Datums",
        "CD_SITE": "Sites (Surface / Lease)",
        "CD_SCENARIO": "Scenarios",
        "CD_WELLBORE_FORMATION": "Wellbore Formations",
        "MD_SURVEY_MEASUREMENT": "Survey Measurements",
        "MD_SURVEY_STATION": "Survey Stations",
        # Anti-Collision (AC) data
        "AC_WELL": "AC Wells",
        "AC_WELLBORE": "AC Wellbores",
        "AC_SCAN": "AC Scans",
        "AC_PAIR": "AC Pairs",
        "AC_CONE": "AC Cones",
        "AC_SURFACE_LEASE": "AC Surface / Lease",
        "AC_LEASE_LINE": "AC Lease Lines",
        "AC_HARDLINE": "AC Hardlines",
        "AC_SLOT": "AC Slots",
        "AC_SITE": "AC Sites",
        "AC_POLICY": "AC Policy",
        "AC_SEPARATION": "AC Separation",
        "AC_PROJECTION": "AC Projections",
        "AC_NOTIFY": "AC Notifications",
        # Surface / lease / hardline
        "CD_LEASE": "Leases",
        "CD_LEASE_LINE": "Lease Lines",
        "CD_HARDLINE": "Hardlines",
        "CD_SURFACE_LOCATION": "Surface Locations",
        "CD_PAD": "Pads",
        "CD_SLOT": "Slots",
        # Polylines (lease lines, section lines, boundaries)
        "CD_POLYLINE_HEADER": "Polylines (Lease / Boundary)",
        "CD_POLYLINE_POINT": "Polyline Points",
    }
    # Any tag starting with AC_ -> Anti-Collision
    if tag.startswith("AC_"):
        return names.get(tag, "AC: " + tag[3:].replace("_", " ").title())
    return names.get(tag, tag.replace("_", " ").title())

def get_edm_attr_readable(attr_name):
    """Convert EDM attribute name to human-readable column header."""
    # Common EDM attributes -> readable labels
    labels = {
        "well_id": "Well ID",
        "wellbore_id": "Wellbore ID",
        "well_common_name": "Well Name",
        "wellbore_name": "Wellbore Name",
        "site_id": "Site ID",
        "policy_id": "Policy ID",
        "survey_tool_id": "Survey Tool ID",
        "tool_name": "Tool Name",
        "tool_type": "Tool Type",
        "description": "Description",
        "tool_application": "Tool Application",
        "create_date": "Created",
        "update_date": "Updated",
        "create_user_id": "Created By",
        "update_user_id": "Updated By",
        "create_app_id": "Created App",
        "update_app_id": "Updated App",
        "geo_latitude": "Latitude",
        "geo_longitude": "Longitude",
        "geo_offset_east": "East Offset",
        "geo_offset_north": "North Offset",
        "datum_id": "Datum ID",
        "datum_name": "Datum Name",
        "datum_elevation": "Datum Elevation (ft)",
        "datum_description": "Datum Description",
        "bh_md": "Bottom Hole MD (ft)",
        "bh_tvd": "Bottom Hole TVD (ft)",
        "ko_md": "Kickoff MD (ft)",
        "ko_tvd": "Kickoff TVD (ft)",
        "is_deviated": "Deviated",
        "is_readonly": "Read Only",
        "is_subsea": "Subsea",
        "default_tool": "Default Tool",
        "not_in_use": "Not In Use",
        "customer_name": "Customer",
        "tight_group_id": "Tight Group ID",
        "tight_group_name": "Tight Group Name",
        "geo_system_id": "Geo System ID",
        "geo_zone_id": "Geo Zone ID",
        "zone_name": "Zone Name",
        "geo_datum_id": "Geo Datum ID",
        "datum_name": "Datum Name",
        "geo_ellipsoid_id": "Ellipsoid ID",
        "revision_number": "Revision",
        "revision_date": "Revision Date",
        "revision_comment": "Revision Comment",
        "current_status": "Status",
        "source_reference": "Source Reference",
        "water_depth": "Water Depth (ft)",
        "convergence": "Convergence",
        "scale_factor": "Scale Factor",
        "slot_ew": "Slot E-W",
        "slot_ns": "Slot N-S",
        "active_ui_unitsys_id": "Units",
        "coord_type": "Coord Type",
        "date_established": "Date Established",
        "is_default": "Default",
        "plugback_md": "Plugback MD (ft)",
        "plugback_tvd": "Plugback TVD (ft)",
        "term_name": "Term Name",
        "term_id": "Term ID",
        "tool_term_id": "Tool Term ID",
        "sequence_no": "Sequence",
        "c_value": "Value",
        "c_units": "Units",
        "c_formula": "Formula",
        "c_range": "Range",
        "vector_type": "Vector Type",
        "tie_type": "Tie Type",
        "max_range": "Max Range",
        "min_range": "Min Range",
        "checksum_value": "Checksum",
        "inclination_range_min": "Inc Min (°)",
        "inclination_range_max": "Inc Max (°)",
        "replaces_tool": "Replaces Tool",
        "tool_parameters": "Tool Parameters",
        "range_comment": "Range Comment",
        "error_level": "Error Level",
        "notify_minimum_separation": "Notify Min Separation",
        "notify_cone": "Notify Cone",
        "notify_projection_length": "Notify Projection Length",
        "survey_calc": "Survey Calc",
        "vs_origin": "VS Origin",
        "use_casing": "Use Casing",
        "magnetic_reference_type": "Mag Reference",
        "magnetic_interference_type": "Mag Interference",
        "inclination_correction_type": "Inc Correction",
        "centralization_type": "Centralization",
        "misalignment_type": "Misalignment Type",
        "gyro_type": "Gyro Type",
        "gyro_reference_type": "Gyro Reference",
        "depth_type": "Depth Type",
        # Survey / trajectory
        "measured_depth": "MD (ft)",
        "inclination": "Inc (°)",
        "azimuth": "Az (°)",
        "tvd": "TVD (ft)",
        "north": "North (ft)",
        "east": "East (ft)",
        "survey_station_id": "Survey Station ID",
        "survey_measurement_id": "Survey Measurement ID",
        "station_md": "Station MD (ft)",
        "station_inc": "Station Inc (°)",
        "station_az": "Station Az (°)",
        "station_tvd": "Station TVD (ft)",
        "md": "MD (ft)",
        "inc": "Inc (°)",
        "az": "Az (°)",
        # AC / lease / hardline
        "lease_id": "Lease ID",
        "lease_name": "Lease Name",
        "lease_line_id": "Lease Line ID",
        "hardline_id": "Hardline ID",
        "surface_location_id": "Surface Location ID",
        "pad_id": "Pad ID",
        "slot_id": "Slot ID",
        "slot_ew": "Slot E-W",
        "slot_ns": "Slot N-S",
        "separation": "Separation (ft)",
        "min_separation": "Min Separation (ft)",
        "notify_minimum_separation": "Notify Min Separation",
        "projection_length": "Projection Length",
        "source": "Source",
        # Polyline (lease line / boundary)
        "header_id": "Polyline ID",
        "attachment_locator": "Attachment Locator",
        "attachment_point": "Attachment (Well/Site)",
        "name": "Name",
        "line_width": "Line Width",
        "line_color": "Line Color",
        "fill_color": "Fill Color",
        "type": "Type",
        "line_type": "Line Type",
        "line_style": "Line Style",
        "is_filled": "Filled",
        "point_id": "Point ID",
        "x": "X",
        "y": "Y",
        "z": "Z",
        "geo_offset_east_lease_line": "Lease Line East Offset",
        "geo_offset_north_lease_line": "Lease Line North Offset",
    }
    key = attr_name.lower().strip()
    if key in labels:
        return labels[key]
    # Generic: split on underscore, title case
    return attr_name.replace("_", " ").title()

def format_edm_value(val, attr_name=""):
    """Format EDM attribute value for readable display."""
    if val is None or val == "":
        return ""
    s = str(val).strip()
    # Timestamp: {ts '2023-03-01 10:26:40'} -> 2023-03-01 10:26:40
    if s.startswith("{ts '") and s.endswith("'}"):
        s = s[5:-2].strip()
    elif s.startswith("{ts \"") and s.endswith("\"}"):
        s = s[5:-2].strip()
    # Yes/No
    if s.upper() == "Y":
        return "Yes"
    if s.upper() == "N":
        return "No"
    # HTML entities
    s = s.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
    # Truncate very long values for display (e.g. base64) - show first part + "..."
    if len(s) > 200 and ("attachment" in attr_name.lower() or "data" in attr_name.lower()):
        return s[:80] + "... [truncated]"
    return s

def _edm_float(row, *keys, default=None):
    """Get first available float from row using possible attribute names."""
    for k in keys:
        v = row.get(k)
        if v is None or v == "":
            continue
        try:
            s = str(v).strip()
            if s.startswith("{ts ") or "attachment" in str(k).lower():
                continue
            return float(s)
        except (ValueError, TypeError):
            continue
    return default

def calc_dogleg_severity(md1, inc1, az1, md2, inc2, az2):
    """Compute dogleg severity (DLS) between two survey stations in °/100 ft.
    Angles in degrees; md in same units (ft). Returns None if invalid or zero interval.
    """
    if md1 is None or md2 is None or inc1 is None or inc2 is None or az1 is None or az2 is None:
        return None
    delta_md = float(md2) - float(md1)
    if delta_md <= 0:
        return None
    inc1_r = math.radians(float(inc1))
    inc2_r = math.radians(float(inc2))
    az1_r = math.radians(float(az1))
    az2_r = math.radians(float(az2))
    # Dogleg angle (radians): cos(beta) = cos(inc1)*cos(inc2) + sin(inc1)*sin(inc2)*cos(az2-az1)
    cos_beta = math.cos(inc1_r) * math.cos(inc2_r) + math.sin(inc1_r) * math.sin(inc2_r) * math.cos(az2_r - az1_r)
    cos_beta = max(-1.0, min(1.0, cos_beta))
    beta_rad = math.acos(cos_beta)
    beta_deg = math.degrees(beta_rad)
    # DLS = angle per 100 ft
    dls = beta_deg * 100.0 / delta_md
    return round(dls, 4)

def build_edm_survey_table(data):
    """Merge all EDM survey data (MD_SURVEY_STATION, MD_SURVEY_MEASUREMENT) into one list
    with normalized columns and computed tortuosity (DLS). Returns list of dicts.
    """
    # Possible attribute names per quantity (EDM varies by vendor)
    md_keys = ["measured_depth", "md", "station_md", "depth", "measure_depth"]
    inc_keys = ["inclination", "inc", "station_inc", "incl"]
    az_keys = ["azimuth", "az", "station_az", "azim"]
    tvd_keys = ["tvd", "station_tvd", "true_vertical_depth", "vertical_depth"]
    north_keys = ["north", "n_s", "ns", "north_south"]
    east_keys = ["east", "e_w", "ew", "east_west"]
    id_keys = ["wellbore_id", "wellbore_uid", "well_id", "survey_id", "survey_station_id", "survey_measurement_id"]

    rows_out = []
    source_tags = ["MD_SURVEY_STATION", "MD_SURVEY_MEASUREMENT"]
    for tag in source_tags:
        if tag not in data or not data[tag]:
            continue
        for r in data[tag]:
            # Collect all keys that might be present
            all_keys = set(r.keys())
            for k in list(all_keys):
                for alias in (md_keys + inc_keys + az_keys + tvd_keys + north_keys + east_keys + id_keys):
                    if k and k.lower() == alias.lower():
                        break
                else:
                    if k and k.lower().replace("_", "") in [x.lower().replace("_", "") for x in md_keys + inc_keys + az_keys]:
                        pass
            md = _edm_float(r, *md_keys)
            inc = _edm_float(r, *inc_keys)
            az = _edm_float(r, *az_keys)
            tvd = _edm_float(r, *tvd_keys)
            north = _edm_float(r, *north_keys)
            east = _edm_float(r, *east_keys)
            wellbore_id = None
            for k in id_keys:
                if r.get(k) not in (None, ""):
                    wellbore_id = r.get(k)
                    break
            row = {
                "source": tag,
                "wellbore_id": wellbore_id or "",
                "MD": md,
                "Inc": inc,
                "Az": az,
                "TVD": tvd,
                "North": north,
                "East": east,
            }
            # Keep all original attributes with readable names for display
            for k, v in r.items():
                if k not in row:
                    row[k] = v
            rows_out.append(row)

    # Sort by wellbore then MD so we can compute DLS between consecutive stations
    def sort_key(x):
        w = (x.get("wellbore_id") or x.get("wellbore_uid") or x.get("well_id") or "")
        m = x.get("MD")
        m = float(m) if m is not None else -1
        return (str(w), m)

    rows_out.sort(key=sort_key)

    # Compute tortuosity (DLS) between consecutive stations per wellbore
    for i in range(1, len(rows_out)):
        prev = rows_out[i - 1]
        curr = rows_out[i]
        w_prev = (prev.get("wellbore_id") or prev.get("wellbore_uid") or "")
        w_curr = (curr.get("wellbore_id") or curr.get("wellbore_uid") or "")
        if w_prev != w_curr:
            continue
        dls = calc_dogleg_severity(
            prev.get("MD"), prev.get("Inc"), prev.get("Az"),
            curr.get("MD"), curr.get("Inc"), curr.get("Az")
        )
        curr["DLS_prev"] = dls  # DLS from previous station

    # Header for DLS on first row (N/A)
    if rows_out:
        rows_out[0]["DLS_prev"] = None
    return rows_out

def build_edm_analytics_summary(data, survey_rows):
    """Produce AI-style analytics summary of EDM data: counts, wells, tortuosity, lease/AC."""
    lines = []
    # Counts
    total = 0
    for k, v in data.items():
        if k == "_file_info" or not isinstance(v, list):
            continue
        total += len(v)
    lines.append(f"Total records: {total}")
    info = data.get("_file_info", {})
    if info.get("version"):
        lines.append(f"EDM version: {info['version']}")
    lines.append("")

    # Well information
    wells = data.get("CD_WELL", []) or data.get("CD_WELL_ALL", [])
    wellbores = data.get("CD_WELLBORE", [])
    datums = data.get("CD_DATUM", [])
    lines.append("--- Well Information ---")
    lines.append(f"Wells: {len(wells)}")
    lines.append(f"Wellbores: {len(wellbores)}")
    lines.append(f"Datums: {len(datums)}")
    if wells:
        names = []
        for w in wells[:20]:
            n = w.get("well_common_name") or w.get("well_name") or w.get("well_id") or "—"
            names.append(str(n))
        lines.append("Well names (sample): " + ", ".join(names[:5]))
    lines.append("")

    # Survey & tortuosity
    lines.append("--- Survey & Tortuosity ---")
    lines.append(f"Survey stations/measurements (merged): {len(survey_rows)}")
    if survey_rows:
        dls_vals = [r.get("DLS_prev") for r in survey_rows if r.get("DLS_prev") is not None]
        if dls_vals:
            lines.append(f"Dogleg severity (DLS °/100 ft): min={min(dls_vals):.2f}, max={max(dls_vals):.2f}, avg={sum(dls_vals)/len(dls_vals):.2f}")
            high = [d for d in dls_vals if d >= 5.0]
            if high:
                lines.append(f"High tortuosity (DLS ≥ 5): {len(high)} intervals")
        wellbores_in_survey = len(set(r.get("wellbore_id") or r.get("wellbore_uid") or "" for r in survey_rows))
        lines.append(f"Wellbores with survey data: {wellbores_in_survey}")
    lines.append("")

    # AC data
    ac_tags = [k for k in data if k.startswith("AC_") and isinstance(data[k], list) and data[k]]
    lines.append("--- Anti-Collision (AC) Data ---")
    if ac_tags:
        for t in ac_tags:
            lines.append(f"  {t}: {len(data[t])} records")
    else:
        lines.append("  No AC_ elements found in this file.")
    lines.append("")

    # Lease / surface / hardline
    site_tags = ["CD_SITE", "CD_POLYLINE_HEADER", "CD_POLYLINE_POINT", "CD_LEASE", "CD_LEASE_LINE", "CD_HARDLINE", "CD_SURFACE_LOCATION", "CD_PAD", "CD_SLOT"]
    lines.append("--- Lease / Surface / Hardline ---")
    for t in site_tags:
        if t in data and data[t]:
            lines.append(f"  {t}: {len(data[t])} records")
    sites = data.get("CD_SITE", [])
    if sites:
        lines.append("  Site/surface locations (CD_SITE) represent surface/lease context for wells.")
    if data.get("CD_POLYLINE_HEADER"):
        lines.append("  Polylines (CD_POLYLINE_HEADER) include lease lines (name like 'LL-...'), section lines, and offset lines; points are in CD_POLYLINE_POINT.")
    return "\n".join(lines)

def _safe_float(val, default=None):
    """Parse float from EDM attribute; return default on failure."""
    if val is None or val == "":
        return default
    try:
        s = str(val).strip()
        if s.startswith("{ts ") or "E-" in s.upper():
            return default
        return float(s)
    except (ValueError, TypeError):
        return default

def build_edm_3d_polylines(data):
    """Extract 3D polyline segments (lease lines, boundaries) from EDM data.
    Returns list of (name, [(x,y,z), ...]) with coords in local East, North, Depth (Z down).
    """
    headers = data.get("CD_POLYLINE_HEADER", [])
    points = data.get("CD_POLYLINE_POINT", [])
    if not headers or not points:
        return []
    by_header = defaultdict(list)
    for p in points:
        hid = p.get("header_id")
        if not hid:
            continue
        x = _safe_float(p.get("x"))
        y = _safe_float(p.get("y"))
        z = _safe_float(p.get("z"))
        if x is None or y is None:
            continue
        if z is None:
            z = 0.0
        seq = _safe_float(p.get("sequence_no"), 0)
        by_header[hid].append((seq, x, y, z))
    header_by_id = {h.get("header_id"): h for h in headers if h.get("header_id")}
    result = []
    for hid, pts in by_header.items():
        pts.sort(key=lambda t: t[0])
        xyz = [(t[1], t[2], t[3]) for t in pts]
        if not xyz:
            continue
        h = header_by_id.get(hid, {})
        name = h.get("name", hid)
        if isinstance(name, str) and "&apos;" in name:
            name = name.replace("&apos;", "'")
        result.append((name, xyz))
    return result

def build_edm_3d_trajectories(data):
    """Extract 3D well plan trajectories (and AC offset wells) from EDM data.
    Uses CD_DEFINITIVE_SURVEY_HEADER (phase=PLAN or PROTOTYPE) and CD_DEFINITIVE_SURVEY_STATION.
    Returns list of (wellbore_id, well_name, [(x,y,z), ...]) with Z = -TVD (depth down).
    """
    headers = data.get("CD_DEFINITIVE_SURVEY_HEADER", [])
    stations = data.get("CD_DEFINITIVE_SURVEY_STATION", [])
    wells = data.get("CD_WELL", []) or data.get("CD_WELL_ALL", [])
    well_names = {w.get("well_id"): (w.get("well_common_name") or w.get("well_name") or w.get("well_id") or "Well") for w in wells}
    if not headers or not stations:
        return []
    plan_headers = [h for h in headers if str(h.get("phase", "")).upper() in ("PLAN", "PROTOTYPE")]
    if not plan_headers:
        plan_headers = headers
    by_def = defaultdict(list)
    for s in stations:
        def_id = s.get("def_survey_header_id")
        if not def_id:
            continue
        east = _safe_float(s.get("offset_east"))
        north = _safe_float(s.get("offset_north"))
        tvd = _safe_float(s.get("tvd"))
        if east is None and north is None:
            continue
        if east is None:
            east = 0.0
        if north is None:
            north = 0.0
        if tvd is None:
            tvd = 0.0
        seq = _safe_float(s.get("sequence_no"), 0)
        z = -float(tvd)
        by_def[def_id].append((seq, east, north, z, s.get("well_id"), s.get("wellbore_id")))
    result = []
    seen_key = set()
    for h in plan_headers:
        def_id = h.get("def_survey_header_id")
        pts = by_def.get(def_id, [])
        if not pts:
            continue
        pts.sort(key=lambda t: t[0])
        well_id = h.get("well_id") or (pts[0][4] if pts else None)
        wellbore_id = h.get("wellbore_id") or (pts[0][5] if pts else None)
        key = (wellbore_id or well_id or def_id,)
        if key in seen_key:
            continue
        seen_key.add(key)
        name = well_names.get(well_id, "Well") if well_id else "Well"
        xyz = [(t[1], t[2], t[3]) for t in pts]
        result.append((wellbore_id or def_id, str(name), xyz))
    return result

# -----------------------------
# EDM 3D View Widget
# -----------------------------
class EDM3DWidget(FigureCanvasQTAgg):
    """Matplotlib 3D canvas for lease lines, well plan trajectories, and AC offset wells."""
    def __init__(self, parent=None, width=10, height=8, dpi=100):
        self.fig = Figure(figsize=(width, height), dpi=dpi, facecolor="#f0f0f0")
        super().__init__(self.fig)
        self.setParent(parent)
        self.ax = None
        self.polylines = []
        self.trajectories = []

    def plot_edm_3d(self, polylines, trajectories):
        """Plot lease lines (polylines) and well trajectories (plan + AC offset wells)."""
        self.polylines = polylines or []
        self.trajectories = trajectories or []
        self.fig.clear()
        self.ax = self.fig.add_subplot(111, projection="3d")
        self.ax.set_facecolor("#f8f8f8")
        colors_wells = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b", "#e377c2", "#7f7f7f"]
        for i, (name, xyz) in enumerate(self.polylines):
            if len(xyz) < 2:
                continue
            xs, ys, zs = zip(*xyz)
            self.ax.plot(xs, ys, zs, color="#333333", linewidth=2, alpha=0.9, label=name if i < 8 else None)
        for i, (wellbore_id, well_name, xyz) in enumerate(self.trajectories):
            if len(xyz) < 2:
                continue
            color = colors_wells[i % len(colors_wells)]
            lbl = well_name if i < 12 else None
            self.ax.plot([p[0] for p in xyz], [p[1] for p in xyz], [p[2] for p in xyz], color=color, linewidth=2.5, alpha=0.95, label=lbl)
        self.ax.set_xlabel("East (ft)", fontsize=9)
        self.ax.set_ylabel("North (ft)", fontsize=9)
        self.ax.set_zlabel("TVD (ft, down)", fontsize=9)
        self.ax.invert_zaxis()
        if self.polylines or self.trajectories:
            try:
                self.ax.legend(loc="upper left", fontsize=7)
            except Exception:
                pass
        else:
            self.ax.text2D(0.5, 0.5, "No lease lines or well plan data in this EDM file.", transform=self.ax.transAxes, ha="center", fontsize=11)
        self.draw()

# -----------------------------
# WebSocket helpers (stdlib-only; same WITS stream as TCP)
# -----------------------------
def _ws_handshake(conn):
    """Read HTTP upgrade request, send 101 response. Returns True on success."""
    try:
        data = b""
        while b"\r\n\r\n" not in data and len(data) < 8192:
            chunk = conn.recv(1024)
            if not chunk:
                return False
            data += chunk
        req = data.decode("utf-8", errors="replace")
        key = None
        for line in req.split("\r\n"):
            if line.lower().startswith("sec-websocket-key:"):
                key = line.split(":", 1)[1].strip()
                break
        if not key:
            return False
        accept = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
        ).decode()
        resp = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        )
        conn.sendall(resp.encode("utf-8"))
        return True
    except Exception:
        return False

def _ws_send_text(conn, text):
    """Send a WebSocket text frame (opcode 0x81, unmasked)."""
    payload = text.encode("utf-8")
    n = len(payload)
    if n < 126:
        header = bytes([0x81, n])
    else:
        header = bytes([0x81, 126, (n >> 8) & 0xFF, n & 0xFF])
    conn.sendall(header + payload)

def _ws_client_handler(conn, addr):
    """Send WITS over WebSocket.

    - By default, sends the same WITS text stream as TCP (raw/XML/WITSML).
    - If ws_send_json is True, wraps each WITS frame in a JSON object so
      browser clients can safely JSON.parse(...) while still accessing the
      original WITS text inside the payload.
    """
    global wits_output_format, wits_ws_send_enabled, ws_send_json
    if not _ws_handshake(conn):
        try:
            conn.close()
        except Exception:
            pass
        return
    try:
        conn.settimeout(10.0)
        if hasattr(socket, "TCP_NODELAY"):
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except Exception:
        pass
    frames_sent = 0
    try:
        while True:
            if not wits_ws_send_enabled:
                time.sleep(WITS_SEND_INTERVAL)
                continue
            # Always send standard WITS Level 0 frames over WebSocket (same as TCP)
            data = build_wits(decoded=False, xml=False, witsml=False)
            if data:
                _ws_send_text(conn, data)
                frames_sent += 1
            time.sleep(WITS_SEND_INTERVAL)
    except Exception as e:
        print(f"[WITS WS] Send error to {addr[0]}:{addr[1]}: {e}")
        sys.stdout.flush()
    finally:
        try:
            conn.close()
        except Exception:
            pass
    print(f"[WITS WS] Client {addr[0]}:{addr[1]} disconnected. Frames sent: {frames_sent}")
    sys.stdout.flush()

def server_websocket(port_ws, ready_callback=None):
    """WebSocket server: send same WITS stream (raw/XML/WITSML) as WebSocket text frames."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server_ws_socket_ref[0] = s
    try:
        s.bind(("0.0.0.0", port_ws))
        s.listen(5)
        s.settimeout(1.0)
        if ready_callback:
            try:
                ready_callback(None)
            except Exception:
                pass
        print(f"[WITS] WebSocket server listening on 0.0.0.0:{port_ws} (same format as Data View)")
        sys.stdout.flush()
        while True:
            try:
                c, addr = s.accept()
                print(f"[WITS WS] Connection from {addr[0]}:{addr[1]}")
                sys.stdout.flush()
                threading.Thread(target=_ws_client_handler, args=(c, addr), daemon=True).start()
            except socket.timeout:
                continue
            except OSError as e:
                if server_ws_socket_ref[0] is None:
                    break
                continue
            except Exception:
                continue
    except Exception as e:
        print(f"[WITS WS] Server error: {e}")
        sys.stdout.flush()
        if ready_callback:
            try:
                ready_callback(str(e))
            except Exception:
                pass
    finally:
        server_ws_socket_ref[0] = None
        try:
            s.close()
        except Exception:
            pass

# -----------------------------
# TCP Server — WITS Level 0 standard: one complete packet per send, persistent connection
# -----------------------------
def _wits_send_all(sock, data_bytes):
    """Send one complete WITS packet (all bytes); raise on connection error or partial send."""
    sent = 0
    length = len(data_bytes)
    while sent < length:
        try:
            n = sock.send(data_bytes[sent:])
            if n == 0:
                raise ConnectionError("socket send returned 0")
            sent += n
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError) as e:
            raise

def client_handler(conn):
    global neural_drill_connected, wits_output_format, wits_tcp_send_enabled
    client_addr = ("?", 0)
    frames_sent = 0
    try:
        client_addr = conn.getpeername()
    except Exception:
        pass
    print(f"[WITS] Client connected from {client_addr[0]}:{client_addr[1]}")
    sys.stdout.flush()

    try:
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        conn.settimeout(10.0)
        if hasattr(socket, 'TCP_NODELAY'):
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except Exception as e:
        print(f"[WITS] Socket options warning: {e}")
        sys.stdout.flush()

    # Send initial WITS frame only if TCP send is enabled
    if wits_tcp_send_enabled:
        # Always send standard WITS Level 0 frames to TCP clients
        data = build_wits(decoded=False, xml=False, witsml=False)
        if not data or not data.strip():
            data = build_wits(decoded=False, xml=False, witsml=False)
        try:
            _wits_send_all(conn, data.encode("utf-8"))
            frames_sent += 1
            neural_drill_connected = 1
            print(f"[WITS] Initial frame sent to {client_addr[0]}:{client_addr[1]} ({len(data)} bytes, format={wits_output_format})")
            sys.stdout.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError, ConnectionError) as e:
            print(f"[WITS ERROR] Initial send failed to {client_addr}: {e}")
            sys.stdout.flush()
            with clients_lock:
                if conn in clients:
                    clients.remove(conn)
                neural_drill_connected = 1 if len(clients) > 0 else 0
            try:
                conn.close()
            except Exception:
                pass
            return
    else:
        neural_drill_connected = 1

    last_log_time = time.time()
    log_interval = 5.0
    try:
        while True:
            try:
                if not wits_tcp_send_enabled:
                    time.sleep(WITS_SEND_INTERVAL)
                    continue
                # One complete WITS packet per send (standard: single frame, then interval)
                data = build_wits(decoded=(wits_output_format == "decoded"), xml=(wits_output_format == "xml"), witsml=(wits_output_format == "witsml"))
                _wits_send_all(conn, data.encode("utf-8"))
                frames_sent += 1
                current_time = time.time()
                if frames_sent <= 3 or (current_time - last_log_time >= log_interval):
                    print(f"[WITS] Frame #{frames_sent} to {client_addr[0]}:{client_addr[1]} ({len(data)} bytes)")
                    sys.stdout.flush()
                    last_log_time = current_time
                time.sleep(WITS_SEND_INTERVAL)
            except socket.timeout:
                continue
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError, ConnectionError) as e:
                print(f"[WITS ERROR] Send to {client_addr[0]}:{client_addr[1]}: {e}")
                sys.stdout.flush()
                break
    finally:
        with clients_lock:
            if conn in clients:
                clients.remove(conn)
            neural_drill_connected = 1 if len(clients) > 0 else 0
        print(f"[WITS] Client {client_addr[0]}:{client_addr[1]} disconnected. Frames sent: {frames_sent}")
        sys.stdout.flush()
        try:
            conn.close()
        except Exception:
            pass

def server(port, ready_callback=None):
    """WITS Level 0 TCP server. ready_callback(None) on success, ready_callback(str) on bind/listen error."""
    global clients, neural_drill_connected
    neural_drill_connected = 0
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server_listen_socket_ref[0] = s
    try:
        s.bind(("0.0.0.0", port))
        s.listen(5)
        s.settimeout(1.0)
        if ready_callback:
            try:
                ready_callback(None)
            except Exception:
                pass
        print(f"[WITS] Server listening on 0.0.0.0:{port} (WITS Level 0 TCP)")
        sys.stdout.flush()
        connection_count = 0
        while True:
            try:
                c, addr = s.accept()
                connection_count += 1
                with clients_lock:
                    clients.append(c)
                print(f"[WITS] Connection #{connection_count} from {addr[0]}:{addr[1]}")
                sys.stdout.flush()
                threading.Thread(target=client_handler, args=(c,), daemon=True).start()
            except socket.timeout:
                continue
            except OSError as e:
                if server_listen_socket_ref[0] is None:
                    break
                print(f"[WITS ERROR] Server accept: {e}")
                sys.stdout.flush()
                continue
            except Exception as e:
                print(f"[WITS ERROR] Server accept: {e}")
                sys.stdout.flush()
                continue
    except OSError as e:
        err_msg = f"Port {port} in use or bind failed: {e}"
        print(f"[WITS ERROR] {err_msg}")
        sys.stdout.flush()
        if ready_callback:
            try:
                ready_callback(err_msg)
            except Exception:
                pass
    except Exception as e:
        err_msg = str(e)
        print(f"[WITS ERROR] Server: {err_msg}")
        sys.stdout.flush()
        if ready_callback:
            try:
                ready_callback(err_msg)
            except Exception:
                pass
    finally:
        server_listen_socket_ref[0] = None
        neural_drill_connected = 0
        print("[WITS] Server stopped")
        try:
            s.close()
        except Exception:
            pass

# -----------------------------
# TCP Client
# -----------------------------
def client_loop(host="127.0.0.1", port=7000, update_callback=None):
    global running
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        s.settimeout(30.0)
        if hasattr(socket, 'TCP_NODELAY'):
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        s.connect((host, port))
        while running:
            chunk = s.recv(4096)
            if not chunk:
                print("[WITS] Server closed connection")
                break
            try:
                data = chunk.decode('utf-8', errors='replace')
            except Exception as e:
                print(f"[WITS] Decode error: {e}")
                continue
            if update_callback and data:
                update_callback(data)
            time.sleep(0.1)
        s.close()
    except OSError as e:
        print(f"[WITS] Client: {e}")
    except Exception as e:
        print(f"[WITS] Client: {e}")

# -----------------------------
# Connection Sequence (Pumps Down, Pumps Up, Survey)
# -----------------------------
def connection_sequence():
    """Simulate connection sequence: pumps down, pumps up, survey (populate survey when block height reaches 0)"""
    global STANDPIPE_PRESSURE, TORQUE, ROP, INC, AZ, TF, MTF, HTF, GAMMA
    global GAS, MUD_WEIGHT, VIBRATION
    global SURVEY_INC, SURVEY_AZ, SURVEY_TVD, SURVEY_NS, SURVEY_EW, SURVEY_TOOL_TEMP
    # Pumps Down
    with rig_state_lock:
        STANDPIPE_PRESSURE = random.uniform(500, 1000)
        TORQUE = random.uniform(0.5, 2.0)
        ROP = 0.0
        VIBRATION = random.uniform(0.1, 0.5)
    time.sleep(2.0 if quick_mode else 10.0)
    # Pumps Up
    with rig_state_lock:
        STANDPIPE_PRESSURE = random.uniform(2500, 3200)
        TORQUE = random.uniform(6, 12)
        VIBRATION = random.uniform(1.5, 4.0)
    time.sleep(2.0 if quick_mode else 10.0)
    time.sleep(1.0 if quick_mode else 5.0)
    with rig_state_lock:
        TF = random.uniform(0, 360)
        MTF = random.uniform(0, 360)
        HTF = random.uniform(0, 360)
        INC = max(0, min(90, INC + random.uniform(-0.3, 0.3)))
        AZ = (AZ + random.uniform(-1, 1)) % 360
        SURVEY_INC = INC
        SURVEY_AZ = AZ
        SURVEY_TVD = TVD
        SURVEY_NS = NS
        SURVEY_EW = EW
        tool_temp = 165.0 + random.uniform(-10, 10)
        SURVEY_TOOL_TEMP = tool_temp
        GAMMA = random.uniform(60, 140)
        GAS = random.uniform(0, 5)
        ROP = random.uniform(40, 90) if not quick_mode else random.uniform(4000, 9000)
        # Build survey data for popup (block height reached 0)
        dip = math.degrees(math.atan2(math.sqrt(NS**2 + EW**2), TVD)) if TVD > 0 else 0
        atotal = math.sqrt(NS**2 + EW**2)
        btotal = math.sqrt(NS**2 + EW**2 + TVD**2) if TVD > 0 else 0
        survey_data = {
            'survey_type': 'standard',
            'bit_depth': BIT,
            'md': MD,
            'inc': INC,
            'az': AZ,
            'dip': dip,
            'tf': TF,
            'tool_temp': tool_temp,
            'btotal': btotal,
            'atotal': atotal,
            'timestamp': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        }
        with pending_surveys_lock:
            pending_surveys_queue.append(survey_data)

# -----------------------------
# Rig Simulation Loop
# -----------------------------
def rig_loop():
    global MD, BIT, INC, AZ, TF, MTF, HTF, GAMMA, ROP, last_conn_md
    global GAS, TORQUE, STANDPIPE_PRESSURE, MUD_WEIGHT, VIBRATION
    while running and server_mode:
        if MD - last_conn_md >= connection_depth:
            connection_sequence()
            last_conn_md = MD
        delta = 1.0
        with rig_state_lock:
            BIT += delta
            MD += delta
            calc_survey(delta)
        with rig_state_lock:
            ROP = random.uniform(40, 90) if not quick_mode else random.uniform(4000, 9000)
            TF = random.uniform(0, 360)
            MTF = random.uniform(0, 360)
            HTF = random.uniform(0, 360)
            GAMMA = random.uniform(60, 140)
            GAS = random.uniform(0, 5)
            TORQUE = random.uniform(6, 12)
            STANDPIPE_PRESSURE = random.uniform(2500, 3200)
            MUD_WEIGHT = random.uniform(10.0, 11.0)
            VIBRATION = random.uniform(1.5, 4.0)
        time.sleep(0.05 if quick_mode else 1)

# -----------------------------
# EDR Plot Widget
# -----------------------------
class EDRPlotWidget(FigureCanvasQTAgg):
    def __init__(self, parent=None, width=14, height=10, dpi=100):
        self.fig = Figure(figsize=(width, height), dpi=dpi, facecolor='black')
        super().__init__(self.fig)
        self.setParent(parent)
        self.max_points = 1000  # Number of depth points to display
        self.depth_window = 100  # Depth window to display (feet)
        
        # Initialize data storage - depth-based
        self.depth_data = deque(maxlen=self.max_points)
        self.data_series = {
            'WOB': deque(maxlen=self.max_points),
            'ROP': deque(maxlen=self.max_points),
            'Torque': deque(maxlen=self.max_points),
            'RPM': deque(maxlen=self.max_points),
            'Standpipe': deque(maxlen=self.max_points),
            'Flow': deque(maxlen=self.max_points)
        }
        
        self.start_depth = 0.0  # Start from 0 ft
        self.setup_plots()
    
    def setup_plots(self):
        self.fig.clear()
        self.fig.patch.set_facecolor('black')
        # Create layout: depth track on left (column 0), plots side by side (columns 1-6), no spacing
        gs = self.fig.add_gridspec(1, 7, width_ratios=[0.5, 1, 1, 1, 1, 1, 1], 
                                    hspace=0, wspace=0, left=0.05, right=0.98, top=0.95, bottom=0.15)
        
        # Depth track on the left
        ax_depth = self.fig.add_subplot(gs[0, 0])
        ax_depth.set_facecolor('black')
        ax_depth.tick_params(colors='white', labelsize=9)
        ax_depth.spines['bottom'].set_color('white')
        ax_depth.spines['top'].set_color('white')
        ax_depth.spines['left'].set_color('white')
        ax_depth.spines['right'].set_color('white')
        ax_depth.set_ylabel('Depth (ft)', color='white', fontsize=11, fontweight='bold')
        ax_depth.invert_yaxis()  # Invert so deeper = down
        ax_depth.set_xlim(-0.5, 0.5)
        ax_depth.set_xticks([])
        ax_depth.grid(True, color='gray', alpha=0.3, linestyle='--', axis='y')
        self.ax_depth = ax_depth
        
        # Plot 1: WOB
        ax1 = self.fig.add_subplot(gs[0, 1], sharey=ax_depth)
        ax1.set_facecolor('black')
        ax1.tick_params(colors='white', labelsize=8)
        ax1.spines['bottom'].set_color('white')
        ax1.spines['top'].set_color('white')
        ax1.spines['left'].set_color('white')
        ax1.spines['right'].set_color('white')
        ax1.set_xlabel('WOB (klbs)', color='yellow', fontsize=9, fontweight='bold')
        ax1.set_title('WOB', color='yellow', fontsize=10, fontweight='bold', pad=5)
        ax1.invert_yaxis()
        ax1.set_yticklabels([])
        self.line_wob, = ax1.plot([], [], 'y-', linewidth=2)
        ax1.grid(True, color='gray', alpha=0.3, linestyle='--')
        ax1.set_xlim(0, 60)
        self.ax_wob = ax1
        
        # Plot 2: ROP
        ax2 = self.fig.add_subplot(gs[0, 2], sharey=ax_depth)
        ax2.set_facecolor('black')
        ax2.tick_params(colors='white', labelsize=8)
        ax2.spines['bottom'].set_color('white')
        ax2.spines['top'].set_color('white')
        ax2.spines['left'].set_color('white')
        ax2.spines['right'].set_color('white')
        ax2.set_xlabel('ROP (ft/hr)', color='cyan', fontsize=9, fontweight='bold')
        ax2.set_title('ROP', color='cyan', fontsize=10, fontweight='bold', pad=5)
        ax2.invert_yaxis()
        ax2.set_yticklabels([])
        self.line_rop, = ax2.plot([], [], 'c-', linewidth=2)
        ax2.grid(True, color='gray', alpha=0.3, linestyle='--')
        ax2.set_xlim(0, 100)
        self.ax_rop = ax2
        
        # Plot 3: Torque
        ax3 = self.fig.add_subplot(gs[0, 3], sharey=ax_depth)
        ax3.set_facecolor('black')
        ax3.tick_params(colors='white', labelsize=8)
        ax3.spines['bottom'].set_color('white')
        ax3.spines['top'].set_color('white')
        ax3.spines['left'].set_color('white')
        ax3.spines['right'].set_color('white')
        ax3.set_xlabel('Torque (kft-lbs)', color='orange', fontsize=9, fontweight='bold')
        ax3.set_title('Torque', color='orange', fontsize=10, fontweight='bold', pad=5)
        ax3.invert_yaxis()
        ax3.set_yticklabels([])
        self.line_torque, = ax3.plot([], [], color='orange', linewidth=2)
        ax3.grid(True, color='gray', alpha=0.3, linestyle='--')
        ax3.set_xlim(0, 20)
        self.ax_torque = ax3
        
        # Plot 4: RPM
        ax4 = self.fig.add_subplot(gs[0, 4], sharey=ax_depth)
        ax4.set_facecolor('black')
        ax4.tick_params(colors='white', labelsize=8)
        ax4.spines['bottom'].set_color('white')
        ax4.spines['top'].set_color('white')
        ax4.spines['left'].set_color('white')
        ax4.spines['right'].set_color('white')
        ax4.set_xlabel('RPM', color='lime', fontsize=9, fontweight='bold')
        ax4.set_title('RPM', color='lime', fontsize=10, fontweight='bold', pad=5)
        ax4.invert_yaxis()
        ax4.set_yticklabels([])
        self.line_rpm, = ax4.plot([], [], 'g-', linewidth=2)
        ax4.grid(True, color='gray', alpha=0.3, linestyle='--')
        ax4.set_xlim(0, 250)
        self.ax_rpm = ax4
        
        # Plot 5: Standpipe Pressure
        ax5 = self.fig.add_subplot(gs[0, 5], sharey=ax_depth)
        ax5.set_facecolor('black')
        ax5.tick_params(colors='white', labelsize=8)
        ax5.spines['bottom'].set_color('white')
        ax5.spines['top'].set_color('white')
        ax5.spines['left'].set_color('white')
        ax5.spines['right'].set_color('white')
        ax5.set_xlabel('Pressure (psi)', color='magenta', fontsize=9, fontweight='bold')
        ax5.set_title('Standpipe', color='magenta', fontsize=10, fontweight='bold', pad=5)
        ax5.invert_yaxis()
        ax5.set_yticklabels([])
        self.line_standpipe, = ax5.plot([], [], 'm-', linewidth=2)
        ax5.grid(True, color='gray', alpha=0.3, linestyle='--')
        ax5.set_xlim(2000, 4000)
        self.ax_standpipe = ax5
        
        # Plot 6: Flow Rate
        ax6 = self.fig.add_subplot(gs[0, 6], sharey=ax_depth)
        ax6.set_facecolor('black')
        ax6.tick_params(colors='white', labelsize=8)
        ax6.spines['bottom'].set_color('white')
        ax6.spines['top'].set_color('white')
        ax6.spines['left'].set_color('white')
        ax6.spines['right'].set_color('white')
        ax6.set_xlabel('Flow (gpm)', color='red', fontsize=9, fontweight='bold')
        ax6.set_title('Flow', color='red', fontsize=10, fontweight='bold', pad=5)
        ax6.invert_yaxis()
        ax6.set_yticklabels([])
        self.line_flow, = ax6.plot([], [], 'r-', linewidth=2)
        ax6.grid(True, color='gray', alpha=0.3, linestyle='--')
        ax6.set_xlim(400, 700)
        self.ax_flow = ax6
    
    def update_plot(self, wob, rop, torque, rpm, standpipe, flow, current_depth):
        # Add new data points based on depth
        self.depth_data.append(current_depth)
        self.data_series['WOB'].append(wob)
        self.data_series['ROP'].append(rop)
        self.data_series['Torque'].append(torque)
        self.data_series['RPM'].append(rpm)
        self.data_series['Standpipe'].append(standpipe)
        self.data_series['Flow'].append(flow)
        
        # Update plots
        if len(self.depth_data) > 1:
            depth_array = np.array(self.depth_data)
            min_depth = max(current_depth - self.depth_window, depth_array.min())
            max_depth = current_depth + 5
            
            # Update depth scale
            self.ax_depth.set_ylim(max_depth, min_depth)
            
            # Update WOB plot
            self.line_wob.set_data(np.array(self.data_series['WOB']), depth_array)
            self.ax_wob.set_ylim(max_depth, min_depth)
            
            # Update ROP plot
            self.line_rop.set_data(np.array(self.data_series['ROP']), depth_array)
            self.ax_rop.set_ylim(max_depth, min_depth)
            
            # Update Torque plot
            self.line_torque.set_data(np.array(self.data_series['Torque']), depth_array)
            self.ax_torque.set_ylim(max_depth, min_depth)
            
            # Update RPM plot
            self.line_rpm.set_data(np.array(self.data_series['RPM']), depth_array)
            self.ax_rpm.set_ylim(max_depth, min_depth)
            
            # Update Standpipe plot
            self.line_standpipe.set_data(np.array(self.data_series['Standpipe']), depth_array)
            self.ax_standpipe.set_ylim(max_depth, min_depth)
            
            # Update Flow plot
            self.line_flow.set_data(np.array(self.data_series['Flow']), depth_array)
            self.ax_flow.set_ylim(max_depth, min_depth)
            
            self.draw()

# -----------------------------
# Survey Window Dialog
# -----------------------------
class SurveyWindow(QDialog):
    def __init__(self, survey_data, parent=None):
        super().__init__(parent)
        self.survey_data = survey_data
        is_6axis = survey_data.get("survey_type") == "6axis"
        self.setWindowTitle("6-Axis Survey Results" if is_6axis else "Survey Results")
        self.setGeometry(300, 300, 440, 480 if is_6axis else 350)
        
        layout = QVBoxLayout()
        values_layout = QGridLayout()
        
        if is_6axis:
            # Bit Depth, MD, Inc, Az, B-Total, A-Total, Dip then 6-axis (with WITS qualifiers)
            row = 0
            values_layout.addWidget(QLabel("0108 Bit Depth:"), row, 0)
            values_layout.addWidget(QLabel(f"{survey_data.get('bit_depth', 0):.2f} ft"), row, 1)
            row += 1
            values_layout.addWidget(QLabel("0102 MD:"), row, 0)
            values_layout.addWidget(QLabel(f"{survey_data.get('md', 0):.2f} ft"), row, 1)
            row += 1
            values_layout.addWidget(QLabel("0110 Inc:"), row, 0)
            values_layout.addWidget(QLabel(f"{survey_data.get('inc', 0):.2f}°"), row, 1)
            row += 1
            values_layout.addWidget(QLabel("0111 Az:"), row, 0)
            values_layout.addWidget(QLabel(f"{survey_data.get('az', 0):.2f}°"), row, 1)
            row += 1
            values_layout.addWidget(QLabel("0121 B-Total:"), row, 0)
            values_layout.addWidget(QLabel(f"{survey_data.get('btotal', 0):.2f}"), row, 1)
            row += 1
            values_layout.addWidget(QLabel("0119 A-Total:"), row, 0)
            values_layout.addWidget(QLabel(f"{survey_data.get('atotal', 0):.2f}"), row, 1)
            row += 1
            values_layout.addWidget(QLabel("0116 Dip:"), row, 0)
            values_layout.addWidget(QLabel(f"{survey_data.get('dip', 0):.2f}°"), row, 1)
            row += 1
            values_layout.addWidget(QLabel("0124 Gx (gravity):"), row, 0)
            values_layout.addWidget(QLabel(f"{survey_data.get('gx', 0):.4f}"), row, 1)
            row += 1
            values_layout.addWidget(QLabel("0125 Gy (gravity):"), row, 0)
            values_layout.addWidget(QLabel(f"{survey_data['gy']:.4f}"), row, 1)
            row += 1
            values_layout.addWidget(QLabel("0126 Gz (gravity):"), row, 0)
            values_layout.addWidget(QLabel(f"{survey_data['gz']:.4f}"), row, 1)
            row += 1
            values_layout.addWidget(QLabel("0127 Bx (mag, µT):"), row, 0)
            values_layout.addWidget(QLabel(f"{survey_data['bx']:.2f}"), row, 1)
            row += 1
            values_layout.addWidget(QLabel("0128 By (mag, µT):"), row, 0)
            values_layout.addWidget(QLabel(f"{survey_data['by']:.2f}"), row, 1)
            row += 1
            values_layout.addWidget(QLabel("0129 Bz (mag, µT):"), row, 0)
            values_layout.addWidget(QLabel(f"{survey_data['bz']:.2f}"), row, 1)
            row += 1
            values_layout.addWidget(QLabel("Time:"), row, 0)
            values_layout.addWidget(QLabel(survey_data.get("timestamp", "")), row, 1)
        else:
            values_layout.addWidget(QLabel("Bit Depth:"), 0, 0)
            values_layout.addWidget(QLabel(f"{survey_data['bit_depth']:.2f} ft"), 0, 1)
            values_layout.addWidget(QLabel("Inclination:"), 1, 0)
            values_layout.addWidget(QLabel(f"{survey_data['inc']:.2f}°"), 1, 1)
            values_layout.addWidget(QLabel("Azimuth:"), 2, 0)
            values_layout.addWidget(QLabel(f"{survey_data['az']:.2f}°"), 2, 1)
            values_layout.addWidget(QLabel("Dip:"), 3, 0)
            values_layout.addWidget(QLabel(f"{survey_data['dip']:.2f}°"), 3, 1)
            values_layout.addWidget(QLabel("Tool Face:"), 4, 0)
            values_layout.addWidget(QLabel(f"{survey_data['tf']:.2f}°"), 4, 1)
            values_layout.addWidget(QLabel("Tool Temp:"), 5, 0)
            values_layout.addWidget(QLabel(f"{survey_data['tool_temp']:.2f}°F"), 5, 1)
            values_layout.addWidget(QLabel("B-Total:"), 6, 0)
            values_layout.addWidget(QLabel(f"{survey_data['btotal']:.2f}"), 6, 1)
            values_layout.addWidget(QLabel("A-Total:"), 7, 0)
            values_layout.addWidget(QLabel(f"{survey_data['atotal']:.2f}"), 7, 1)
            values_layout.addWidget(QLabel("Time:"), 8, 0)
            values_layout.addWidget(QLabel(survey_data.get("timestamp", "")), 8, 1)
        
        group = QGroupBox("6-Axis Survey Values" if is_6axis else "Survey Values")
        group.setLayout(values_layout)
        layout.addWidget(group)
        
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        
        self.setLayout(layout)

# -----------------------------
# UI
# -----------------------------
class Simulator(QWidget):
    # Signal for thread-safe UI updates
    data_update_signal = pyqtSignal(str)
    survey_complete_signal = pyqtSignal(dict)  # Signal when survey completes
    survey_log_signal = pyqtSignal(str)  # Signal for survey log updates
    
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Neural Drill WITS Simulator v1.26")
        self.setGeometry(200, 200, 900, 750)
        
        # Connect signal to slot for thread-safe updates
        self.data_update_signal.connect(self.update_display_safe)
        self.survey_complete_signal.connect(self.show_survey_window)
        self.survey_log_signal.connect(self.append_survey_log)
        
        # Survey data type: "standard" or "6axis" (shared by WITS and Survey tabs)
        self.survey_data_mode = "standard"
        
        # Create tab widget
        tabs = QTabWidget()
        
        # WITS Simulator Tab
        wits_tab = QWidget()
        wits_layout = QVBoxLayout()
        self.status = QLabel("Stopped")
        wits_layout.addWidget(self.status)

        # Server IP and Port Configuration
        server_info_layout = QHBoxLayout()
        server_info_layout.addWidget(QLabel("Server IP:"))
        self.ip_label = QLabel(get_local_ip())
        self.ip_label.setStyleSheet("font-weight: bold; color: blue;")
        self.ip_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        server_info_layout.addWidget(self.ip_label)
        
        # Copy IP button
        self.copy_ip_btn = QPushButton("Copy IP")
        self.copy_ip_btn.setMaximumWidth(70)
        self.copy_ip_btn.clicked.connect(self.copy_ip)
        server_info_layout.addWidget(self.copy_ip_btn)
        
        server_info_layout.addWidget(QLabel("Port:"))
        self.port_input = QLineEdit()
        self.port_input.setText(str(server_port))
        self.port_input.setMaximumWidth(100)
        server_info_layout.addWidget(self.port_input)
        
        # Copy Port button
        self.copy_port_btn = QPushButton("Copy Port")
        self.copy_port_btn.setMaximumWidth(80)
        self.copy_port_btn.clicked.connect(self.copy_port)
        server_info_layout.addWidget(self.copy_port_btn)
        
        # Copy IP:Port button
        self.copy_address_btn = QPushButton("Copy IP:Port")
        self.copy_address_btn.setMaximumWidth(100)
        self.copy_address_btn.clicked.connect(self.copy_address)
        server_info_layout.addWidget(self.copy_address_btn)
        
        server_info_layout.addStretch()
        wits_layout.addLayout(server_info_layout)

        # Buttons
        btn_layout = QHBoxLayout()
        self.start = QPushButton("Start")
        self.stop = QPushButton("Stop")
        self.stop.setEnabled(False)
        self.start.clicked.connect(self.start_sim)
        self.stop.clicked.connect(self.stop_sim)
        btn_layout.addWidget(self.start)
        btn_layout.addWidget(self.stop)
        wits_layout.addLayout(btn_layout)

        # Modes
        self.quick_checkbox = QCheckBox("Quick Simulator Mode")
        self.server_checkbox = QCheckBox("Server Mode")
        self.server_checkbox.setChecked(True)
        wits_layout.addWidget(self.quick_checkbox)
        wits_layout.addWidget(self.server_checkbox)

        # Data View (visual only; network output is always standard WITS Level 0)
        data_mode_layout = QHBoxLayout()
        data_mode_layout.addWidget(QLabel("Data View:"))
        self.data_mode = QComboBox()
        self.data_mode.addItems(["Raw WITS"])
        self.data_mode.currentTextChanged.connect(self.on_data_mode_changed)
        data_mode_layout.addWidget(self.data_mode)
        wits_layout.addLayout(data_mode_layout)
        wits_layout.addWidget(QLabel("WITS is sent as standard Level 0 over TCP."))
        
        # Survey data type (WITS tab)
        survey_type_layout = QHBoxLayout()
        survey_type_layout.addWidget(QLabel("Survey data:"))
        self.survey_type_combo_wits = QComboBox()
        self.survey_type_combo_wits.addItems(["Standard Survey", "6-Axis Survey"])
        self.survey_type_combo_wits.currentIndexChanged.connect(self.on_survey_data_type_changed)
        survey_type_layout.addWidget(self.survey_type_combo_wits)
        survey_type_layout.addStretch()
        wits_layout.addLayout(survey_type_layout)

        # Send toggles: enable/disable WITS output (TCP only)
        send_toggles_layout = QHBoxLayout()
        self.wits_tcp_send_cb = QCheckBox("Send WITS over TCP")
        self.wits_tcp_send_cb.setChecked(True)
        self.wits_tcp_send_cb.toggled.connect(self.on_wits_tcp_send_toggled)
        send_toggles_layout.addWidget(self.wits_tcp_send_cb)
        self.wits_feed_cb = QCheckBox("Update WITS Feed display")
        self.wits_feed_cb.setChecked(True)
        self.wits_feed_cb.toggled.connect(self.on_wits_feed_toggled)
        send_toggles_layout.addWidget(self.wits_feed_cb)
        send_toggles_layout.addStretch()
        wits_layout.addLayout(send_toggles_layout)

        # Data display
        self.data_display = QTextEdit()
        self.data_display.setReadOnly(True)
        wits_layout.addWidget(self.data_display)

        # Dynamic channel section
        channel_layout = QGridLayout()
        channel_layout.addWidget(QLabel("Channel ID"), 0, 0)
        channel_layout.addWidget(QLabel("Name"), 0, 1)
        channel_layout.addWidget(QLabel("Formula/Value"), 0, 2)
        self.channel_id_input = QLineEdit()
        self.channel_id_input.setPlaceholderText("e.g. 0163")
        self.channel_name_input = QLineEdit()
        self.channel_name_input.setPlaceholderText("e.g. Toolface")
        self.channel_formula_input = QLineEdit()
        self.channel_formula_input.setPlaceholderText("e.g. BIT or MTF (select channel to edit)")
        self.add_channel_btn = QPushButton("Add / Update Channel")
        self.add_channel_btn.clicked.connect(self.add_channel)
        channel_layout.addWidget(self.channel_id_input, 1, 0)
        channel_layout.addWidget(self.channel_name_input, 1, 1)
        channel_layout.addWidget(self.channel_formula_input, 1, 2)
        channel_layout.addWidget(self.add_channel_btn, 1, 3)
        wits_layout.addLayout(channel_layout)

        # Channel list (checkable: unchecked = channel disabled in WITS output)
        self.channel_list = QListWidget()
        self.channel_list.itemChanged.connect(self.on_channel_item_changed)
        self.channel_list.itemSelectionChanged.connect(self.on_channel_selected)
        self.update_channel_list()
        wits_layout.addWidget(QLabel("Active WITS Channels (uncheck to disable in output):"))
        wits_layout.addWidget(self.channel_list)
        
        wits_tab.setLayout(wits_layout)
        tabs.addTab(wits_tab, "WITS Simulator")
        
        # Survey Simulation Tab
        survey_tab = QWidget()
        survey_layout = QVBoxLayout()
        
        # Survey data type (Survey tab) - kept in sync with WITS tab
        survey_type_row = QHBoxLayout()
        survey_type_row.addWidget(QLabel("Survey data:"))
        self.survey_type_combo_survey = QComboBox()
        self.survey_type_combo_survey.addItems(["Standard Survey", "6-Axis Survey"])
        self.survey_type_combo_survey.currentIndexChanged.connect(self.on_survey_data_type_changed)
        survey_type_row.addWidget(self.survey_type_combo_survey)
        survey_type_row.addStretch()
        survey_layout.addLayout(survey_type_row)
        
        # Survey simulation controls
        survey_controls = QHBoxLayout()
        self.survey_start_btn = QPushButton("Start Simulation")
        self.survey_start_btn.clicked.connect(self.start_survey_simulation)
        self.survey_sim_running = False
        survey_controls.addWidget(self.survey_start_btn)
        survey_controls.addStretch()
        survey_layout.addLayout(survey_controls)
        
        # Message log
        survey_layout.addWidget(QLabel("Message Log:"))
        self.survey_log = QTextEdit()
        self.survey_log.setReadOnly(True)
        self.survey_log.setMaximumHeight(200)
        survey_layout.addWidget(self.survey_log)
        
        # Survey table
        survey_layout.addWidget(QLabel("Saved Surveys:"))
        self.survey_table = QTableWidget()
        self.survey_table.setColumnCount(9)
        self.survey_table.setHorizontalHeaderLabels([
            "Bit Depth", "Inc", "Az", "Dip", "TF", "Tool Temp", "B-Total", "A-Total", "Time"
        ])
        self.survey_table.horizontalHeader().setStretchLastSection(True)
        survey_layout.addWidget(self.survey_table)
        
        survey_tab.setLayout(survey_layout)
        tabs.addTab(survey_tab, "Survey Simulation")
        
        # EDR Simulation Tab
        edr_tab = QWidget()
        edr_layout = QVBoxLayout()
        
        # EDR controls
        edr_controls = QHBoxLayout()
        self.edr_start_btn = QPushButton("Start EDR Simulation")
        self.edr_start_btn.clicked.connect(self.start_edr_simulation)
        self.edr_stop_btn = QPushButton("Stop EDR Simulation")
        self.edr_stop_btn.clicked.connect(self.stop_edr_simulation)
        self.edr_stop_btn.setEnabled(False)
        self.edr_running = False
        edr_controls.addWidget(self.edr_start_btn)
        edr_controls.addWidget(self.edr_stop_btn)
        edr_controls.addStretch()
        edr_layout.addLayout(edr_controls)
        
        # EDR plots
        self.edr_plot = EDRPlotWidget(self, width=14, height=10)
        edr_layout.addWidget(self.edr_plot)
        
        # Value widgets at bottom
        values_layout = QHBoxLayout()
        values_layout.addWidget(QLabel("Current Values:"))
        
        self.wob_value = QLabel("0.0")
        self.wob_value.setStyleSheet("color: yellow; font-weight: bold; font-size: 12px; padding: 2px 10px;")
        values_layout.addWidget(QLabel("WOB:"))
        values_layout.addWidget(self.wob_value)
        
        self.rop_value = QLabel("0.0")
        self.rop_value.setStyleSheet("color: cyan; font-weight: bold; font-size: 12px; padding: 2px 10px;")
        values_layout.addWidget(QLabel("ROP:"))
        values_layout.addWidget(self.rop_value)
        
        self.torque_value = QLabel("0.0")
        self.torque_value.setStyleSheet("color: orange; font-weight: bold; font-size: 12px; padding: 2px 10px;")
        values_layout.addWidget(QLabel("Torque:"))
        values_layout.addWidget(self.torque_value)
        
        self.rpm_value = QLabel("0.0")
        self.rpm_value.setStyleSheet("color: lime; font-weight: bold; font-size: 12px; padding: 2px 10px;")
        values_layout.addWidget(QLabel("RPM:"))
        values_layout.addWidget(self.rpm_value)
        
        self.standpipe_value = QLabel("0.0")
        self.standpipe_value.setStyleSheet("color: magenta; font-weight: bold; font-size: 12px; padding: 2px 10px;")
        values_layout.addWidget(QLabel("Standpipe:"))
        values_layout.addWidget(self.standpipe_value)
        
        self.flow_value = QLabel("0.0")
        self.flow_value.setStyleSheet("color: red; font-weight: bold; font-size: 12px; padding: 2px 10px;")
        values_layout.addWidget(QLabel("Flow:"))
        values_layout.addWidget(self.flow_value)
        
        self.depth_value = QLabel("10000.0")
        self.depth_value.setStyleSheet("color: white; font-weight: bold; font-size: 12px; padding: 2px 10px;")
        values_layout.addWidget(QLabel("Depth:"))
        values_layout.addWidget(self.depth_value)
        
        values_layout.addStretch()
        edr_layout.addLayout(values_layout)
        
        # EDR update timer
        self.edr_timer = QTimer()
        self.edr_timer.timeout.connect(self.update_edr_plots)
        
        edr_tab.setLayout(edr_layout)
        tabs.addTab(edr_tab, "EDR Simulation")
        
        # EDM Parser Tab - Industry standard oil & gas EDM file viewer
        edm_tab = QWidget()
        edm_layout = QVBoxLayout()
        
        edm_header = QLabel("EDM File Viewer — Oil & Gas Electronic Drilling Measurement (Industry Standard)")
        edm_header.setStyleSheet("font-weight: bold; font-size: 12px; color: #1a5276; padding: 4px 0;")
        edm_layout.addWidget(edm_header)
        
        edm_file_layout = QHBoxLayout()
        edm_file_layout.addWidget(QLabel("EDM File (.edm.xml):"))
        self.edm_file_input = QLineEdit()
        self.edm_file_input.setPlaceholderText("Select or enter path to EDM file...")
        self.edm_file_input.setMinimumWidth(400)
        edm_file_layout.addWidget(self.edm_file_input)
        
        self.edm_browse_btn = QPushButton("Browse...")
        self.edm_browse_btn.clicked.connect(self.browse_edm_file)
        edm_file_layout.addWidget(self.edm_browse_btn)
        
        self.edm_load_btn = QPushButton("Load EDM")
        self.edm_load_btn.setStyleSheet("font-weight: bold; padding: 6px 14px;")
        self.edm_load_btn.clicked.connect(self.load_edm_file)
        edm_file_layout.addWidget(self.edm_load_btn)
        
        edm_layout.addLayout(edm_file_layout)
        
        self.edm_status_label = QLabel("No file loaded. Click Browse or enter path and Load EDM.")
        self.edm_status_label.setStyleSheet("color: #7f8c8d; padding: 2px 0;")
        edm_layout.addWidget(self.edm_status_label)
        
        # EDM data display: tabbed tables per entity type
        self.edm_data_tabs = QTabWidget()
        self.edm_data_tabs.setMinimumHeight(400)
        edm_layout.addWidget(self.edm_data_tabs)
        
        edm_tab.setLayout(edm_layout)
        tabs.addTab(edm_tab, "EDM Parser")
        
        # Main layout
        main_layout = QVBoxLayout()
        main_layout.addWidget(tabs)
        self.setLayout(main_layout)

    def update_channel_list(self):
        _sync_channel_enabled()
        self.channel_list.blockSignals(True)
        self.channel_list.clear()
        for ch, (name, func) in wits_channels.items():
            # Show WITS ID, name, and app channel number (01NN -> ch NN)
            app_ch = ch.replace("01", "", 1) if ch.startswith("01") and len(ch) >= 4 else ch
            try:
                ch_num = int(app_ch) if app_ch.isdigit() else app_ch
            except ValueError:
                ch_num = app_ch
            item = QListWidgetItem(f"{ch} - {name} (ch {ch_num})")
            item.setData(Qt.ItemDataRole.UserRole, ch)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if _channel_enabled(ch) else Qt.CheckState.Unchecked)
            self.channel_list.addItem(item)
        self.channel_list.blockSignals(False)

    def on_channel_item_changed(self, item):
        global channel_enabled
        ch = item.data(Qt.ItemDataRole.UserRole)
        if ch is None:
            return
        channel_enabled[ch] = item.checkState() == Qt.CheckState.Checked

    def on_channel_selected(self):
        """When user selects a channel, populate the edit fields for editing."""
        items = self.channel_list.selectedItems()
        if not items:
            self.channel_id_input.clear()
            self.channel_name_input.clear()
            self.channel_formula_input.clear()
            self.channel_formula_input.setReadOnly(False)
            return
        item = items[0]
        ch = item.data(Qt.ItemDataRole.UserRole)
        if ch is None or ch not in wits_channels:
            return
        name, _ = wits_channels[ch]
        self.channel_id_input.setText(ch)
        self.channel_name_input.setText(name)
        formula = channel_formulas.get(ch)
        if formula is not None:
            self.channel_formula_input.setText(formula)
            self.channel_formula_input.setReadOnly(False)
        else:
            self.channel_formula_input.setText("(built-in)")
            self.channel_formula_input.setReadOnly(True)

    def add_channel(self):
        global channel_formulas
        ch_id = self.channel_id_input.text().strip()
        name = self.channel_name_input.text().strip()
        formula = self.channel_formula_input.text().strip()
        if not ch_id or not name:
            return
        is_builtin = ch_id in wits_channels and ch_id not in channel_formulas
        if is_builtin:
            # Only update name for built-in channels
            wits_channels[ch_id] = (name, wits_channels[ch_id][1])
        else:
            # New channel or custom channel: need formula
            if not formula or formula == "(built-in)":
                return
            wits_channels[ch_id] = (name, lambda f=formula: evaluate_formula(f, wits_channels))
            channel_formulas[ch_id] = formula
        channel_enabled[ch_id] = True
        self.update_channel_list()
    
    def copy_ip(self):
        clipboard = QApplication.clipboard()
        clipboard.setText(self.ip_label.text())
        self.status.setText(f"IP address copied: {self.ip_label.text()}")
    
    def copy_port(self):
        clipboard = QApplication.clipboard()
        clipboard.setText(self.port_input.text())
        self.status.setText(f"Port copied: {self.port_input.text()}")
    
    def copy_address(self):
        clipboard = QApplication.clipboard()
        address = f"{self.ip_label.text()}:{self.port_input.text()}"
        clipboard.setText(address)
        self.status.setText(f"Address copied: {address}")
    
    def browse_edm_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open EDM File",
            "",
            "EDM XML (*.edm.xml *.xml);;All Files (*)"
        )
        if path:
            self.edm_file_input.setText(path)
            self.edm_status_label.setText(f"Selected: {path}")
            self.edm_status_label.setStyleSheet("color: #27ae60; padding: 2px 0;")
    
    def load_edm_file(self):
        path = self.edm_file_input.text().strip()
        if not path:
            self.edm_status_label.setText("Please enter or select an EDM file path.")
            self.edm_status_label.setStyleSheet("color: #c0392b; padding: 2px 0;")
            return
        import os
        if not os.path.isfile(path):
            self.edm_status_label.setText(f"File not found: {path}")
            self.edm_status_label.setStyleSheet("color: #c0392b; padding: 2px 0;")
            return
        data = parse_edm_file(path)
        self.populate_edm_display(data)
        info = data.get("_file_info", {})
        if info.get("error"):
            self.edm_status_label.setText(f"Error: {info['error']}")
            self.edm_status_label.setStyleSheet("color: #c0392b; padding: 2px 0;")
        else:
            version = info.get("version", "Unknown")
            total = sum(len(v) for k, v in data.items() if k != "_file_info" and isinstance(v, list))
            self.edm_status_label.setText(f"Loaded: {path} — EDM {version} — {total} records")
            self.edm_status_label.setStyleSheet("color: #27ae60; padding: 2px 0;")
    
    def populate_edm_display(self, data):
        """Populate EDM data tabs with parsed entity tables."""
        self.edm_data_tabs.clear()
        if not data:
            return
        info = data.get("_file_info", {})
        if info.get("error"):
            err_widget = QWidget()
            err_layout = QVBoxLayout()
            err_label = QLabel(f"Error: {info['error']}")
            err_label.setWordWrap(True)
            err_label.setStyleSheet("color: #c0392b; padding: 10px;")
            err_layout.addWidget(err_label)
            err_widget.setLayout(err_layout)
            self.edm_data_tabs.addTab(err_widget, "Error")
            return

        # --- 3D View: lease lines + well plan trajectories + AC offset wells ---
        polylines_3d = build_edm_3d_polylines(data)
        trajectories_3d = build_edm_3d_trajectories(data)
        edm_3d_widget = EDM3DWidget(self, width=10, height=8)
        edm_3d_widget.plot_edm_3d(polylines_3d, trajectories_3d)
        self.edm_data_tabs.addTab(edm_3d_widget, "3D View")

        # --- Survey Table (All) — consolidated from MD_SURVEY_STATION + MD_SURVEY_MEASUREMENT with tortuosity ---
        survey_rows = build_edm_survey_table(data)
        if survey_rows:
            survey_col_order = ["wellbore_id", "source", "MD", "Inc", "Az", "TVD", "North", "East", "DLS_prev"]
            all_survey_cols = set()
            for row in survey_rows:
                all_survey_cols.update(k for k in row if k not in survey_col_order)
            cols_survey = [c for c in survey_col_order if c == "DLS_prev" or any(r.get(c) is not None and r.get(c) != "" for r in survey_rows)]
            if "DLS_prev" not in cols_survey:
                cols_survey.append("DLS_prev")
            cols_survey += sorted(all_survey_cols - set(cols_survey))
            header_survey = [get_edm_attr_readable(c) if c != "DLS_prev" else "DLS (°/100 ft)" for c in cols_survey]
            table_survey = QTableWidget()
            table_survey.setRowCount(len(survey_rows))
            table_survey.setColumnCount(len(cols_survey))
            table_survey.setHorizontalHeaderLabels(header_survey)
            table_survey.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            table_survey.setAlternatingRowColors(True)
            table_survey.setStyleSheet("""
                QTableWidget { background-color: #ffffff; alternate-background-color: #e8eef4; gridline-color: #bdc3c7; color: #1a1a1a; }
                QTableWidget::item { padding: 6px 10px; color: #1a1a1a; background-color: transparent; }
                QHeaderView::section { background-color: #2c3e50; color: #ffffff; padding: 8px 10px; font-weight: bold; border: 1px solid #1a252f; }
            """)
            for r, row in enumerate(survey_rows):
                for c, col in enumerate(cols_survey):
                    val = row.get(col, "")
                    if col == "DLS_prev":
                        display_val = f"{val:.2f}" if val is not None else "—"
                    else:
                        display_val = format_edm_value(val, col)
                    item = QTableWidgetItem(display_val)
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    item.setForeground(QBrush(QColor(26, 26, 26)))
                    table_survey.setItem(r, c, item)
            table_survey.setSortingEnabled(True)
            scroll_survey = QScrollArea()
            scroll_survey.setWidget(table_survey)
            scroll_survey.setWidgetResizable(True)
            scroll_survey.setFrameShape(QFrame.Shape.NoFrame)
            tab_survey_w = QWidget()
            tab_survey_layout = QVBoxLayout()
            tab_survey_layout.setContentsMargins(0, 0, 0, 0)
            tab_survey_layout.addWidget(scroll_survey)
            tab_survey_w.setLayout(tab_survey_layout)
            self.edm_data_tabs.addTab(tab_survey_w, f"Survey Table (All) ({len(survey_rows)})")

        # --- AI Analytics ---
        analytics_text = build_edm_analytics_summary(data, survey_rows)
        analytics_edit = QTextEdit()
        analytics_edit.setReadOnly(True)
        analytics_edit.setPlainText(analytics_text)
        analytics_edit.setStyleSheet("font-family: Consolas, monospace; font-size: 11px; color: #1a1a1a; background-color: #f8f9fa; padding: 10px;")
        analytics_edit.setMinimumHeight(280)
        self.edm_data_tabs.addTab(analytics_edit, "AI Analytics")

        # Sort keys: put important ones first (well info, AC, lease/surface, survey, then rest)
        priority = ["CD_WELL", "CD_WELL_ALL", "CD_WELLBORE", "CD_DATUM", "CD_SITE", "CD_POLYLINE_HEADER", "CD_POLYLINE_POINT", "CD_LEASE", "CD_LEASE_LINE", "CD_HARDLINE", "CD_SURFACE_LOCATION", "CD_PAD", "CD_SLOT",
                    "CD_POLICY", "CD_SURVEY_TOOL", "MD_SURVEY_STATION", "MD_SURVEY_MEASUREMENT",
                    "CD_GEO_SYSTEM", "CD_GEO_ZONE", "MD_SITE_TIGHT_GROUP", "CD_GEO_DATUM", "CD_GEO_ELLIPSOID", "DP_TOOL_TERM"]
        # Add any AC_* tags to priority (so they appear before generic alphabetical)
        ac_tags = sorted(k for k in data if k.startswith("AC_") and isinstance(data.get(k), list) and data[k])
        keys = [k for k in priority if k in data and data[k]]
        keys += ac_tags
        keys += sorted(k for k in data if k != "_file_info" and isinstance(data[k], list) and k not in priority and k not in ac_tags)
        for tag in keys:
            rows = data[tag]
            if not rows:
                continue
            display_name = get_edm_display_name(tag)
            # Collect all attribute names across rows
            all_attrs = set()
            for row in rows:
                all_attrs.update(row.keys())
            cols = sorted(all_attrs)
            # Readable column headers
            header_labels = [get_edm_attr_readable(col) for col in cols]
            table = QTableWidget()
            table.setRowCount(len(rows))
            table.setColumnCount(len(cols))
            table.setHorizontalHeaderLabels(header_labels)
            table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            table.setAlternatingRowColors(True)
            # High-contrast styling: dark text on light background so data is always visible
            table.setStyleSheet("""
                QTableWidget {
                    background-color: #ffffff;
                    alternate-background-color: #e8eef4;
                    gridline-color: #bdc3c7;
                    color: #1a1a1a;
                }
                QTableWidget::item {
                    padding: 6px 10px;
                    color: #1a1a1a;
                    background-color: transparent;
                }
                QTableWidget::item:alternate {
                    background-color: transparent;
                }
                QHeaderView::section {
                    background-color: #2c3e50;
                    color: #ffffff;
                    padding: 8px 10px;
                    font-weight: bold;
                    border: 1px solid #1a252f;
                }
            """)
            for r, row in enumerate(rows):
                for c, col in enumerate(cols):
                    val = row.get(col, "")
                    display_val = format_edm_value(val, col)
                    item = QTableWidgetItem(display_val)
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    # Force dark text so data is always visible regardless of theme
                    item.setForeground(QBrush(QColor(26, 26, 26)))
                    table.setItem(r, c, item)
            table.setSortingEnabled(True)
            scroll = QScrollArea()
            scroll.setWidget(table)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            # Wrap table in widget for tab
            tab_widget = QWidget()
            tab_layout = QVBoxLayout()
            tab_layout.setContentsMargins(0, 0, 0, 0)
            tab_layout.addWidget(scroll)
            tab_widget.setLayout(tab_layout)
            self.edm_data_tabs.addTab(tab_widget, f"{display_name} ({len(rows)})")
    
    def on_data_mode_changed(self, text):
        # Data View is now visual-only; network output is always standard WITS Level 0.
        # Keep wits_output_format aligned for any legacy code paths that may still read it.
        global wits_output_format
        wits_output_format = "raw"

    def on_survey_data_type_changed(self, index):
        global wits_survey_data_mode
        self.survey_data_mode = "6axis" if index == 1 else "standard"
        wits_survey_data_mode = self.survey_data_mode
        # Keep the other tab's dropdown in sync
        other = self.survey_type_combo_survey if self.sender() is self.survey_type_combo_wits else self.survey_type_combo_wits
        other.blockSignals(True)
        other.setCurrentIndex(index)
        other.blockSignals(False)

    def on_wits_tcp_send_toggled(self, checked):
        global wits_tcp_send_enabled
        wits_tcp_send_enabled = checked

    def on_wits_ws_send_toggled(self, checked):
        global wits_ws_send_enabled
        wits_ws_send_enabled = checked

    def on_wits_feed_toggled(self, checked):
        global wits_feed_enabled
        wits_feed_enabled = checked

    def on_ws_json_toggled(self, checked):
        global ws_send_json
        ws_send_json = checked

    def start_sim(self):
        global running, quick_mode, server_mode, start_time, server_port
        start_time = time.time()
        quick_mode = self.quick_checkbox.isChecked()
        server_mode = self.server_checkbox.isChecked()
        
        # Get port from input
        try:
            port = int(self.port_input.text().strip())
            if port < 1 or port > 65535:
                raise ValueError("Port must be between 1 and 65535")
            server_port = port
        except ValueError as e:
            self.status.setText(f"Error: Invalid port number. {e}")
            return
        
        running = True
        mode_text = "Quick Mode" if quick_mode else "Realtime Mode"
        local_ip = get_local_ip()

        if server_mode:
            self.status.setText("Starting WITS server...")
            self.start.setEnabled(False)
            self.stop.setEnabled(True)

            def _on_ready(err_msg):
                QTimer.singleShot(0, lambda: self._on_server_ready(err_msg, mode_text, local_ip, server_port))

            threading.Thread(target=server, args=(server_port,), kwargs={"ready_callback": _on_ready}, daemon=True).start()
            threading.Thread(target=rig_loop, daemon=True).start()
            threading.Thread(target=self.update_display_loop, daemon=True).start()
        else:
            threading.Thread(target=client_loop, args=(local_ip, server_port, self.update_display_callback), daemon=True).start()
            self.status.setText(f"Client Mode — connecting to {local_ip}:{server_port}")
            self.start.setEnabled(False)
            self.stop.setEnabled(True)

    def _on_server_ready(self, err_msg, mode_text, local_ip, port):
        """Called on main thread when server bind succeeds or fails."""
        if err_msg is not None:
            self.status.setText(f"Error: {err_msg}")
            self.start.setEnabled(True)
            self.stop.setEnabled(False)
        else:
            self.status.setText(f"Server Running — {mode_text} — WITS TCP {local_ip}:{port}")
            if wits_feed_enabled:
                try:
                    # Show the same standard WITS Level 0 frame in the in-app feed
                    data = build_wits(decoded=False, xml=False, witsml=False)
                    if data:
                        self.data_update_signal.emit(data)
                except Exception:
                    pass

    def stop_sim(self):
        global running, clients, neural_drill_connected
        running = False
        # Close listening sockets so server threads exit and release ports
        listen_sock = server_listen_socket_ref[0]
        if listen_sock is not None:
            try:
                listen_sock.close()
            except Exception:
                pass
            server_listen_socket_ref[0] = None
        ws_sock = server_ws_socket_ref[0]
        if ws_sock is not None:
            try:
                ws_sock.close()
            except Exception:
                pass
            server_ws_socket_ref[0] = None
        with clients_lock:
            snapshot = list(clients)
            clients.clear()
        for client in snapshot:
            try:
                client.close()
            except Exception:
                pass
        neural_drill_connected = 0
        self.status.setText("Stopped")
        self.start.setEnabled(True)
        self.stop.setEnabled(False)

    def update_display_loop(self):
        while running and server_mode:
            # Show survey popup when block height reached 0 (connection added stand)
            with pending_surveys_lock:
                pending = list(pending_surveys_queue)
                pending_surveys_queue.clear()
            for survey_data in pending:
                self.survey_complete_signal.emit(survey_data)
            if wits_feed_enabled:
                mode_text = self.data_mode.currentText()
                data = build_wits(decoded=(mode_text == "Decoded WITS"), xml=(mode_text == "XML WITS"), witsml=(mode_text == "WITSML"))
                self.data_update_signal.emit(data)
            time.sleep(WITS_SEND_INTERVAL)

    def update_display_callback(self, data):
        # Emit signal instead of directly updating UI
        self.data_update_signal.emit(data)
    
    def update_display_safe(self, data):
        # This method runs on the main thread
        self.data_display.setPlainText(data)
    
    def append_survey_log(self, message):
        # This method runs on the main thread for thread-safe log updates
        self.survey_log.append(message)
    
    def start_survey_simulation(self):
        if not self.survey_sim_running:
            self.survey_sim_running = True
            self.survey_start_btn.setEnabled(False)
            self.survey_log.clear()
            threading.Thread(target=self.run_survey_simulation, daemon=True).start()
    
    def run_survey_simulation(self):
        global BIT, MD, INC, AZ, TF, NS, EW, TVD
        
        messages = [
            "Initializing survey sequence...",
            "Connecting to MWD tool...",
            "Requesting tool status...",
            "Tool responding - Battery OK",
            "Starting survey acquisition...",
            "Measuring inclination...",
            "Measuring azimuth...",
            "Measuring tool face...",
            "Measuring temperature...",
            "Calculating survey data...",
            "Survey acquisition complete!"
        ]
        
        for i, msg in enumerate(messages):
            if not self.survey_sim_running:  # Check if stopped
                return
            time.sleep(0.8)  # Simulate survey sequence delay
            log_msg = f"[{datetime.datetime.now().strftime('%H:%M:%S')}] {msg}"
            self.survey_log_signal.emit(log_msg)  # Use signal for thread-safe update
        
        # Get current survey values; build standard or 6-axis data based on mode
        use_6axis = getattr(self, "survey_data_mode", "standard") == "6axis"
        dip = math.degrees(math.atan2(math.sqrt(NS**2 + EW**2), TVD)) if TVD > 0 else 0
        atotal = math.sqrt(NS**2 + EW**2)
        btotal = math.sqrt(NS**2 + EW**2 + TVD**2)  # B-total calculation
        tool_temp = 165.0 + random.uniform(-10, 10)  # Simulated tool temp
        timestamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        
        if use_6axis:
            # 6-axis: gravity (Gx,Gy,Gz) and magnetometer (Bx,By,Bz) from inclination/azimuth
            inc_rad = math.radians(INC)
            az_rad = math.radians(AZ)
            gx = math.sin(inc_rad) * math.cos(az_rad)
            gy = math.sin(inc_rad) * math.sin(az_rad)
            gz = math.cos(inc_rad)
            B_total = 55.0  # µT typical Earth field
            bx = B_total * math.sin(inc_rad) * math.cos(az_rad)
            by = B_total * math.sin(inc_rad) * math.sin(az_rad)
            bz = B_total * math.cos(inc_rad)
            survey_data = {
                'survey_type': '6axis',
                'bit_depth': BIT,
                'md': MD,
                'inc': INC,
                'az': AZ,
                'btotal': btotal,
                'atotal': atotal,
                'dip': dip,
                'gx': gx, 'gy': gy, 'gz': gz,
                'bx': bx, 'by': by, 'bz': bz,
                'timestamp': timestamp
            }
            self.survey_log_signal.emit(f"\n[{datetime.datetime.now().strftime('%H:%M:%S')}] 6-Axis Survey Values:")
            self.survey_log_signal.emit(f"  Bit Depth: {BIT:.2f} ft  MD: {MD:.2f} ft")
            self.survey_log_signal.emit(f"  Inc: {INC:.2f}°  Az: {AZ:.2f}°  B-Total: {btotal:.2f}  A-Total: {atotal:.2f}  Dip: {dip:.2f}°")
            self.survey_log_signal.emit(f"  Gx: {gx:.4f}  Gy: {gy:.4f}  Gz: {gz:.4f}")
            self.survey_log_signal.emit(f"  Bx: {bx:.2f}  By: {by:.2f}  Bz: {bz:.2f} µT\n")
        else:
            survey_data = {
                'survey_type': 'standard',
                'bit_depth': BIT,
                'inc': INC,
                'az': AZ,
                'dip': dip,
                'tf': TF,
                'tool_temp': tool_temp,
                'btotal': btotal,
                'atotal': atotal,
                'timestamp': timestamp
            }
            self.survey_log_signal.emit(f"\n[{datetime.datetime.now().strftime('%H:%M:%S')}] Survey Values:")
            self.survey_log_signal.emit(f"  Bit Depth: {BIT:.2f} ft")
            self.survey_log_signal.emit(f"  Inclination: {INC:.2f}°")
            self.survey_log_signal.emit(f"  Azimuth: {AZ:.2f}°")
            self.survey_log_signal.emit(f"  Dip: {dip:.2f}°")
            self.survey_log_signal.emit(f"  Tool Face: {TF:.2f}°")
            self.survey_log_signal.emit(f"  Tool Temp: {tool_temp:.2f}°F")
            self.survey_log_signal.emit(f"  B-Total: {btotal:.2f}")
            self.survey_log_signal.emit(f"  A-Total: {atotal:.2f}\n")
        time.sleep(0.2)  # Small delay to ensure messages are processed
        
        # Signal to show survey window (only if still running)
        if self.survey_sim_running:
            self.survey_complete_signal.emit(survey_data)
    
    def show_survey_window(self, survey_data):
        try:
            dialog = SurveyWindow(survey_data, self)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                # Save survey
                global surveys
                surveys.append(survey_data)
                self.update_survey_table()
        except Exception as e:
            print(f"Error showing survey window: {e}")
        finally:
            # Re-enable only when this was a manual survey (not auto from block height 0)
            if self.survey_sim_running:
                self.survey_sim_running = False
                self.survey_start_btn.setEnabled(True)
    
    def update_survey_table(self):
        global surveys
        self.survey_table.setRowCount(len(surveys))
        # Use 9 columns; headers reflect standard survey; 6-axis rows use cols 1-6 for Gx,Gy,Gz,Bx,By,Bz
        self.survey_table.setColumnCount(9)
        self.survey_table.setHorizontalHeaderLabels([
            "Bit Depth", "Inc/Gx", "Az/Gy", "Dip/Gz", "TF/Bx", "Temp/By", "B-Tot/Bz", "A-Total", "Time"
        ])
        for row, survey in enumerate(surveys):
            if survey.get("survey_type") == "6axis":
                self.survey_table.setItem(row, 0, QTableWidgetItem(f"{survey['bit_depth']:.2f}"))
                self.survey_table.setItem(row, 1, QTableWidgetItem(f"{survey['gx']:.4f}"))
                self.survey_table.setItem(row, 2, QTableWidgetItem(f"{survey['gy']:.4f}"))
                self.survey_table.setItem(row, 3, QTableWidgetItem(f"{survey['gz']:.4f}"))
                self.survey_table.setItem(row, 4, QTableWidgetItem(f"{survey['bx']:.2f}"))
                self.survey_table.setItem(row, 5, QTableWidgetItem(f"{survey['by']:.2f}"))
                self.survey_table.setItem(row, 6, QTableWidgetItem(f"{survey['bz']:.2f}"))
                self.survey_table.setItem(row, 7, QTableWidgetItem(""))
                self.survey_table.setItem(row, 8, QTableWidgetItem(survey.get("timestamp", "")))
            else:
                self.survey_table.setItem(row, 0, QTableWidgetItem(f"{survey['bit_depth']:.2f}"))
                self.survey_table.setItem(row, 1, QTableWidgetItem(f"{survey['inc']:.2f}"))
                self.survey_table.setItem(row, 2, QTableWidgetItem(f"{survey['az']:.2f}"))
                self.survey_table.setItem(row, 3, QTableWidgetItem(f"{survey['dip']:.2f}"))
                self.survey_table.setItem(row, 4, QTableWidgetItem(f"{survey['tf']:.2f}"))
                self.survey_table.setItem(row, 5, QTableWidgetItem(f"{survey['tool_temp']:.2f}"))
                self.survey_table.setItem(row, 6, QTableWidgetItem(f"{survey['btotal']:.2f}"))
                self.survey_table.setItem(row, 7, QTableWidgetItem(f"{survey['atotal']:.2f}"))
                self.survey_table.setItem(row, 8, QTableWidgetItem(survey.get("timestamp", "")))
    
    def start_edr_simulation(self):
        global edr_wob, edr_rop, edr_torque, edr_rpm, edr_standpipe, edr_flow, edr_depth
        if not self.edr_running:
            self.edr_running = True
            self.edr_start_btn.setEnabled(False)
            self.edr_stop_btn.setEnabled(True)
            # Initialize EDR values
            edr_wob = 25.0
            edr_rop = 50.0
            edr_torque = 8.0
            edr_rpm = 150.0
            edr_standpipe = 2800.0
            edr_flow = 500.0
            edr_depth = BIT  # Start from current bit depth
            # Start update timer (update every 500ms for smooth plots)
            self.edr_timer.start(500)
    
    def stop_edr_simulation(self):
        self.edr_running = False
        self.edr_timer.stop()
        self.edr_start_btn.setEnabled(True)
        self.edr_stop_btn.setEnabled(False)
    
    def update_edr_plots(self):
        global edr_wob, edr_rop, edr_torque, edr_rpm, edr_standpipe, edr_flow, edr_depth, BIT
        if self.edr_running:
            # Simulate drilling parameter variations (similar to Pason/Totco)
            edr_wob = max(0, edr_wob + random.uniform(-1, 1))
            edr_rop = max(0, edr_rop + random.uniform(-5, 5))
            edr_torque = max(0, edr_torque + random.uniform(-0.5, 0.5))
            edr_rpm = max(0, edr_rpm + random.uniform(-5, 5))
            edr_standpipe = max(2000, edr_standpipe + random.uniform(-50, 50))
            edr_flow = max(400, edr_flow + random.uniform(-10, 10))
            
            # Simulate depth increasing (drilling down) - increment by 1 ft continuously
            edr_depth = BIT  # Use current bit depth from rig simulation
            
            # Update value widgets
            self.wob_value.setText(f"{edr_wob:.1f}")
            self.rop_value.setText(f"{edr_rop:.1f}")
            self.torque_value.setText(f"{edr_torque:.1f}")
            self.rpm_value.setText(f"{edr_rpm:.0f}")
            self.standpipe_value.setText(f"{edr_standpipe:.0f}")
            self.flow_value.setText(f"{edr_flow:.0f}")
            self.depth_value.setText(f"{edr_depth:.2f}")
            
            # Update plots with depth
            self.edr_plot.update_plot(edr_wob, edr_rop, edr_torque, edr_rpm, edr_standpipe, edr_flow, edr_depth)

# -----------------------------
# Splash Screen (borderless, 3 seconds)
# -----------------------------
def _splash_logo_base():
    """Base path for splash logo (script dir or PyInstaller bundle)."""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))

def _splash_load_logo():
    """Load WITS Simulator logo (prefer .png for sharpness, then .ico). Returns QPixmap or None."""
    base = _splash_logo_base()
    for name in ("WITS Simulator logo.png", "WITS Simulator logo.ico"):
        path = os.path.join(base, name)
        if os.path.isfile(path):
            pix = QPixmap(path)
            if not pix.isNull():
                return pix
    return None

class SplashScreen(QWidget):
    """Borderless splash window; logo fills container except title bar, then closes after 3 seconds."""
    SPLASH_WIDTH = 520
    SPLASH_HEIGHT = 560
    TITLE_HEIGHT = 48   # space for title at bottom

    def __init__(self, on_close_callback, parent=None):
        super().__init__(parent)
        self.on_close_callback = on_close_callback
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setStyleSheet("background-color: #1a252f;")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        logo_w = self.SPLASH_WIDTH
        logo_h = self.SPLASH_HEIGHT - self.TITLE_HEIGHT
        pix = _splash_load_logo()
        if pix is not None:
            screen = QGuiApplication.primaryScreen()
            dpr = screen.devicePixelRatio() if screen else 1.0
            # Stretch to full width: scale so logo width fills the container
            w_px = int(logo_w * dpr)
            scaled = pix.scaledToWidth(w_px, Qt.TransformationMode.SmoothTransformation)
            if dpr != 1.0:
                scaled.setDevicePixelRatio(dpr)
            lbl = QLabel(self)
            lbl.setPixmap(scaled)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setMinimumSize(logo_w, logo_h)
            lbl.setStyleSheet("background-color: #1a252f;")
            layout.addWidget(lbl, 1)
        title = QLabel("Neural Drill WITS Simulator v1.26")
        title.setFixedHeight(self.TITLE_HEIGHT)
        title.setStyleSheet("color: #ecf0f1; font-size: 16px; font-weight: bold; background-color: #1a252f; padding: 8px;")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title, 0)
        self.setFixedSize(self.SPLASH_WIDTH, self.SPLASH_HEIGHT)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._close_splash)

    def _close_splash(self):
        self._timer.stop()
        self.close()
        if self.on_close_callback:
            self.on_close_callback()

    def showEvent(self, event):
        super().showEvent(event)
        self._timer.start(3000)

    def center_on_screen(self):
        screen = QGuiApplication.primaryScreen().geometry()
        x = (screen.width() - self.width()) // 2
        y = (screen.height() - self.height()) // 2
        self.move(x, y)

# -----------------------------
# Run Application
# -----------------------------
app = QApplication(sys.argv)
main_win = Simulator()

def show_main_after_splash():
    main_win.setWindowState(main_win.windowState() | Qt.WindowState.WindowMaximized)
    main_win.show()

splash = SplashScreen(show_main_after_splash)
splash.center_on_screen()
splash.show()

sys.exit(app.exec())
