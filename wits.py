import sys
import socket
import threading
import time
import math
import random
import datetime
from collections import deque
from PyQt6.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QVBoxLayout, QGridLayout,
    QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QCheckBox,
    QTextEdit, QComboBox, QTabWidget, QTableWidget, QTableWidgetItem,
    QDialog, QDialogButtonBox, QGroupBox
)
from PyQt6.QtCore import Qt, QObject, pyqtSignal, QTimer
from PyQt6.QtGui import QClipboard
import matplotlib
matplotlib.use('QtAgg')
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
import matplotlib.pyplot as plt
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
connection_depth = 90.0
last_conn_md = MD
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
server_port = 7000
neural_drill_connected = 0  # Connection status: 1 = connected, 0 = not connected
surveys = []  # Store saved surveys
wits_output_format = "raw"  # Output format: "raw", "decoded", or "xml"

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
wits_channels = {
    "0001": ("Depth", lambda: BIT),  # Channel 01 - Depth
    "0002": ("Inclination", lambda: SURVEY_INC),  # Channel 02 - Inclination (survey value)
    "0003": ("Azimuth", lambda: SURVEY_AZ),  # Channel 03 - Azimuth (survey value)
    "0004": ("ROP", lambda: ROP),  # Channel 04 - ROP
    "0005": ("Gamma", lambda: GAMMA),  # Channel 05 - Gamma
    "0006": ("Gas", lambda: GAS),  # Channel 06 - Gas
    "0007": ("Torque", lambda: TORQUE),  # Channel 07 - Torque
    "0008": ("Standpipe Pressure", lambda: STANDPIPE_PRESSURE),  # Channel 08 - Standpipe Pressure
    "0009": ("Mud Weight", lambda: MUD_WEIGHT),  # Channel 09 - Mud Weight
    "0010": ("Vibration", lambda: VIBRATION),  # Channel 10 - Vibration
    "0101": ("Time", lambda: int(time.time()-start_time)),
    "0102": ("Hole Depth", lambda: MD),
    "0108": ("Bit Depth", lambda: BIT),
    "0110": ("Inclination", lambda: SURVEY_INC),
    "0111": ("Azimuth", lambda: SURVEY_AZ),
    "0112": ("Toolface", lambda: MTF if SURVEY_INC < 6.0 else HTF),  # Use MTF if inc < 6°, HTF if >= 6°
    "0122": ("Magnetic Tool Face", lambda: MTF),
    "0123": ("High Side Tool Face", lambda: HTF),
    "0113": ("Gamma", lambda: GAMMA),
    "0114": ("ROP", lambda: ROP),
    "0115": ("TVD", lambda: TVD),
    "0116": ("Dip", lambda: math.degrees(math.atan2(math.sqrt(SURVEY_NS**2 + SURVEY_EW**2), SURVEY_TVD)) if SURVEY_TVD > 0 else 0),
    "0117": ("Total NS", lambda: SURVEY_NS),
    "0118": ("Total EW", lambda: SURVEY_EW),
    "0119": ("A-Total", lambda: math.sqrt(SURVEY_NS**2 + SURVEY_EW**2)),
    "0121": ("B-Total", lambda: math.sqrt(SURVEY_NS**2 + SURVEY_EW**2 + SURVEY_TVD**2) if SURVEY_TVD > 0 else 0),
    "0120": ("Neural Drill", lambda: neural_drill_connected)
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
        except:
            safe_env[name] = 0
    try:
        return eval(formula, {"__builtins__": {}}, safe_env)
    except:
        return 0

# -----------------------------
# Build WITS frame
# -----------------------------
def build_wits(decoded=False, xml=False):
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
    
    if xml:
        # XML WITS format
        try:
            now = datetime.datetime.now()
            xml_frame = '<?xml version="1.0" encoding="UTF-8"?>\n'
            xml_frame += '<WITS>\n'
            xml_frame += f'  <Timestamp>{now.strftime("%Y-%m-%dT%H:%M:%S")}</Timestamp>\n'
            xml_frame += '  <Records>\n'
            
            # Record 00 (Header)
            xml_frame += '    <Record ID="00">\n'
            xml_frame += f'      <Item ID="0101">{safe_int(time.time() - start_time)}</Item>\n'
            xml_frame += f'      <Item ID="0102">{safe_float(MD):.2f}</Item>\n'
            xml_frame += f'      <Item ID="0108">{safe_float(BIT):.2f}</Item>\n'
            xml_frame += '    </Record>\n'
            
            # Record 02 (Depth-based Drilling Data)
            xml_frame += '    <Record ID="02">\n'
            for ch, (name, func) in wits_channels.items():
                # Skip channels already in Record 00
                if ch in ["0101", "0102", "0108"]:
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
        try:
            # Standard WITS Level 0 (ASCII) format
            # Record 00: Header record with well info, date, time
            # Record 2: Depth-based drilling data
            # Format: RecordID\r\nItemID,Value\r\n...\r\n
            
            # Get current date/time for Record 00
            now = datetime.datetime.now()
            date_str = now.strftime("%Y%m%d")  # YYYYMMDD
            time_str = now.strftime("%H%M%S")  # HHMMSS
            
            # Build Record 00 (Header Record)
            # Format: 00\r\nItemID,Value\r\n...
            frame = "00\r\n"
            frame += f"0101,{safe_int(time.time() - start_time)}\r\n"  # Elapsed time
            frame += f"0102,{safe_float(MD):.2f}\r\n"  # Hole Depth
            frame += f"0108,{safe_float(BIT):.2f}\r\n"  # Bit Depth
        except Exception as e:
            print(f"[WITS ERROR] Error building Record 00: {e}")
            import traceback
            traceback.print_exc()
            frame = "00\r\n0101,0\r\n0102,0.00\r\n0108,0.00\r\n"
        
        # Build Record 2 (Depth-based Drilling Data)
        # This is the main data record for continuous drilling parameters
        try:
            frame += "02\r\n"
            for ch, (name, func) in wits_channels.items():
                # Skip channels already in Record 00
                if ch in ["0101", "0102", "0108"]:
                    continue
                try:
                    val = func()
                    # Handle special case for Time (channel 0101) which should be int
                    if ch == "0101":
                        val = safe_int(val)
                        frame += f"{ch},{val}\r\n"
                    else:
                        val = safe_float(val)
                        frame += f"{ch},{val:.2f}\r\n"
                except Exception as e:
                    # If function fails, send 0.0
                    print(f"[WITS WARNING] Error getting value for channel {ch} ({name}): {e}")
                    frame += f"{ch},0.00\r\n"
        except Exception as e:
            print(f"[WITS ERROR] Error building Record 02: {e}")
            import traceback
            traceback.print_exc()
        
        return frame
    else:
        frame = "Neural Drill\n"
        frame += "=" * 50 + "\n"
        for ch, (name, func) in wits_channels.items():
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
# -----------------------------
def get_local_ip():
    try:
        # Connect to a remote address to determine local IP
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except:
        try:
            return socket.gethostbyname(socket.gethostname())
        except:
            return "127.0.0.1"

# -----------------------------
# TCP Server
# -----------------------------
def client_handler(conn):
    global neural_drill_connected
    print("[WITS DEBUG] ===== client_handler() called - starting =====")
    sys.stdout.flush()
    try:
        neural_drill_connected = 1  # Set connection status when client connects
        frames_sent = 0
        client_addr = conn.getpeername()
        print(f"[WITS DEBUG] WITS Client connected from {client_addr[0]}:{client_addr[1]}")
        sys.stdout.flush()
    except Exception as e:
        print(f"[WITS ERROR] Error in client_handler setup: {e}")
        import traceback
        traceback.print_exc()
        sys.stdout.flush()
        return
    
    # Send initial frame immediately when client connects (even if simulation not started)
    print("[WITS DEBUG] Building initial WITS frame...")
    sys.stdout.flush()
    try:
        global wits_output_format
        data = build_wits(decoded=(wits_output_format == "decoded"), xml=(wits_output_format == "xml"))
        print(f"[WITS DEBUG] WITS frame built successfully ({len(data)} bytes)")
        sys.stdout.flush()
        print("=" * 80)
        print(f"[WITS DEBUG] Initial frame to {client_addr[0]}:{client_addr[1]} ({len(data)} bytes)")
        print("-" * 80)
        print(data)
        print("-" * 80)
        print(f"[WITS DEBUG] Frame bytes (hex): {data.encode('utf-8')[:100].hex()}...")
        print("=" * 80)
        sys.stdout.flush()
        print(f"[WITS DEBUG] Sending frame to socket...")
        sys.stdout.flush()
        bytes_sent = conn.sendall(data.encode('utf-8'))
        frames_sent += 1
        print(f"[WITS DEBUG] ✓ Frame #{frames_sent} sent successfully ({len(data)} bytes transmitted)")
        sys.stdout.flush()
    except Exception as e:
        print(f"[WITS ERROR] Failed to send initial frame to {client_addr}: {e}")
        import traceback
        traceback.print_exc()
        sys.stdout.flush()
        return
    
    # Continue sending data while connection is active
    last_log_time = time.time()
    log_interval = 5.0  # Log every 5 seconds
    try:
        while True:  # Keep connection alive and send data continuously
            try:
                # Check if connection is still alive
                conn.settimeout(1.0)
                global wits_output_format
                data = build_wits(decoded=(wits_output_format == "decoded"), xml=(wits_output_format == "xml"))
                conn.sendall(data.encode('utf-8'))
                frames_sent += 1
                
                # Log periodically (every 5 seconds) or on first few frames
                current_time = time.time()
                should_log = (frames_sent <= 3) or (current_time - last_log_time >= log_interval)
                
                if should_log:
                    print(f"[WITS DEBUG] Frame #{frames_sent} sent ({len(data)} bytes)")
                    if frames_sent <= 3:
                        # Show full frame for first 3 frames
                        print("-" * 80)
                        print(data)
                        print("-" * 80)
                        # Also show decoded version
                        decoded = build_wits(decoded=True)
                        print("[WITS DEBUG] Decoded frame:")
                        print("-" * 80)
                        print(decoded[:500] + "..." if len(decoded) > 500 else decoded)
                        print("-" * 80)
                    else:
                        # Show summary for periodic logs
                        if wits_output_format == "xml":
                            # For XML format, show a summary
                            record_count = data.count('<Record')
                            item_count = data.count('<Item')
                            print(f"  XML Format: {record_count} records, {item_count} items")
                            # Show a sample of the XML
                            lines = data.split('\n')
                            sample_lines = [l.strip() for l in lines[:10] if l.strip()]
                            print(f"  Sample: {' '.join(sample_lines[:3])}...")
                        else:
                            # For raw/decoded format
                            lines = [l for l in data.split('\r\n') if l.strip()]
                            # Count items in each record
                            in_record_00 = False
                            in_record_02 = False
                            record_00_count = 0
                            record_02_count = 0
                            sample_channels = []
                            
                            for line in lines:
                                if line == '00':
                                    in_record_00 = True
                                    in_record_02 = False
                                elif line == '02':
                                    in_record_02 = True
                                    in_record_00 = False
                                elif ',' in line:
                                    if in_record_00:
                                        record_00_count += 1
                                    elif in_record_02:
                                        record_02_count += 1
                                        if len(sample_channels) < 5:
                                            sample_channels.append(line)
                            
                            print(f"  Records: 00 ({record_00_count} items), 02 ({record_02_count} items)")
                            if sample_channels:
                                print(f"  Sample channels: {', '.join(sample_channels[:3])}...")
                    last_log_time = current_time
                
                # Send data at regular intervals (faster when simulation is running)
                time.sleep(0.1 if (quick_mode or running) else 1.0)
            except socket.timeout:
                # Timeout is OK, just continue
                continue
            except Exception as e:
                print(f"[WITS ERROR] Error sending WITS data to {client_addr}: {e}")
                break
    finally:
        # Remove connection from clients list and update status
        if conn in clients:
            clients.remove(conn)
        # Update connection status based on remaining clients
        neural_drill_connected = 1 if len(clients) > 0 else 0
        print(f"WITS Client {client_addr[0]}:{client_addr[1]} disconnected. Total frames sent: {frames_sent}")
        try:
            conn.close()
        except:
            pass

def server(port):
    global clients, neural_drill_connected
    neural_drill_connected = 0  # Reset connection status when server starts
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("0.0.0.0", port))
        s.listen(5)
        s.settimeout(1)
        print(f"WITS Server listening on 0.0.0.0:{port}")
        print(f"[WITS DEBUG] Server ready to accept connections (running={running})")
        print(f"[WITS DEBUG] Server socket: {s.getsockname()}")
        sys.stdout.flush()  # Ensure output is flushed
        # Accept connections continuously, regardless of 'running' state
        # 'running' only controls the rig simulation loop, not server connections
        connection_count = 0
        while True:
            try:
                print(f"[WITS DEBUG] Waiting for connection (attempt {connection_count + 1})...")
                sys.stdout.flush()
                c, addr = s.accept()
                connection_count += 1
                print(f"[WITS DEBUG] ✓ Connection #{connection_count} accepted from {addr[0]}:{addr[1]}")
                sys.stdout.flush()
                clients.append(c)
                # Update connection status when client connects
                neural_drill_connected = 1 if len(clients) > 0 else 0
                print(f"[WITS DEBUG] Active clients: {len(clients)}")
                print(f"[WITS DEBUG] Starting client handler thread for {addr[0]}:{addr[1]}")
                sys.stdout.flush()
                thread = threading.Thread(target=client_handler, args=(c,), daemon=True)
                thread.start()
                print(f"[WITS DEBUG] Client handler thread started (thread ID: {thread.ident})")
                sys.stdout.flush()
            except socket.timeout:
                # Timeout is normal, just continue waiting for connections
                # Print a heartbeat every 10 timeouts (10 seconds) to show we're alive
                if connection_count == 0 and (time.time() - start_time) % 10 < 1:
                    print(f"[WITS DEBUG] Still waiting for connections... (server alive)")
                    sys.stdout.flush()
                continue
            except Exception as e:
                print(f"[WITS ERROR] Server accept error: {e}")
                import traceback
                traceback.print_exc()
                sys.stdout.flush()
                # Don't break on error, keep trying to accept connections
                continue
    except Exception as e:
        print(f"Server Error: {e}")
    finally:
        neural_drill_connected = 0
        print("WITS Server stopped")  # Reset connection status when server stops
        try:
            s.close()
        except:
            pass

# -----------------------------
# TCP Client
# -----------------------------
def client_loop(host="127.0.0.1", port=7000, update_callback=None):
    global running
    try:
        s = socket.socket()
        s.connect((host, port))
        while running:
            data = s.recv(4096).decode()
            if update_callback:
                update_callback(data)
            time.sleep(0.1)
        s.close()
    except Exception as e:
        print("Client Error:", e)

# -----------------------------
# Connection Sequence (Pumps Down, Pumps Up, Survey)
# -----------------------------
def connection_sequence():
    """Simulate connection sequence: pumps down, pumps up, survey"""
    global STANDPIPE_PRESSURE, TORQUE, ROP, INC, AZ, TF, MTF, HTF, GAMMA
    global GAS, MUD_WEIGHT, VIBRATION
    global SURVEY_INC, SURVEY_AZ, SURVEY_TVD, SURVEY_NS, SURVEY_EW
    
    # Pumps Down - reduce pressure and flow
    STANDPIPE_PRESSURE = random.uniform(500, 1000)  # Low pressure during connection
    TORQUE = random.uniform(0.5, 2.0)  # Low torque
    ROP = 0.0  # No drilling during connection
    VIBRATION = random.uniform(0.1, 0.5)  # Low vibration during connection
    time.sleep(2.0 if quick_mode else 10.0)  # Pumps down time
    
    # Pumps Up - restore pressure and flow
    STANDPIPE_PRESSURE = random.uniform(2500, 3200)  # Restore pressure
    TORQUE = random.uniform(6, 12)  # Restore torque
    VIBRATION = random.uniform(1.5, 4.0)  # Restore vibration
    time.sleep(2.0 if quick_mode else 10.0)  # Pumps up time
    
    # Survey Sequence - update survey values ONLY after survey is complete
    time.sleep(1.0 if quick_mode else 5.0)  # Survey acquisition time
    # Update survey-related values - these are the values that will be displayed
    TF = random.uniform(0, 360)
    MTF = random.uniform(0, 360)  # Magnetic Tool Face
    HTF = random.uniform(0, 360)  # High Side Tool Face
    # Update INC and AZ for future calculations
    INC = max(0, min(90, INC + random.uniform(-0.3, 0.3)))  # Gradual inclination change
    AZ = (AZ + random.uniform(-1, 1)) % 360  # Gradual azimuth change
    # Update SURVEY values - these are what get displayed in WITS channels
    SURVEY_INC = INC
    SURVEY_AZ = AZ
    SURVEY_TVD = TVD  # Capture current TVD at survey point
    SURVEY_NS = NS  # Capture current NS at survey point
    SURVEY_EW = EW  # Capture current EW at survey point
    GAMMA = random.uniform(60, 140)
    GAS = random.uniform(0, 5)  # Update gas reading
    
    # Restore ROP and continue drilling
    ROP = random.uniform(40, 90) if not quick_mode else random.uniform(4000, 9000)

# -----------------------------
# Rig Simulation Loop
# -----------------------------
def rig_loop():
    global MD, BIT, INC, AZ, TF, MTF, HTF, GAMMA, ROP, last_conn_md
    global GAS, TORQUE, STANDPIPE_PRESSURE, MUD_WEIGHT, VIBRATION
    while running and server_mode:
        # Check if we need to make a connection (every 90 ft)
        if MD - last_conn_md >= connection_depth:
            # Run connection sequence: pumps down, pumps up, survey
            connection_sequence()
            last_conn_md = MD
        
        # Increment depth by 1 ft continuously to simulate drilling deeper
        delta = 1.0
        BIT += delta
        MD += delta
        calc_survey(delta)
        
        # Make all WITS values random/variable (except survey values)
        ROP = random.uniform(40, 90) if not quick_mode else random.uniform(4000, 9000)
        TF = random.uniform(0, 360)
        MTF = random.uniform(0, 360)  # Magnetic Tool Face
        HTF = random.uniform(0, 360)  # High Side Tool Face
        GAMMA = random.uniform(60, 140)
        # NOTE: INC and AZ are NOT updated here - they only update during connection sequence
        # This ensures survey values (INC, AZ, Dip, A-Total, B-Total) remain constant between surveys
        
        # Update all channel values with random variations
        GAS = random.uniform(0, 5)  # Gas reading (0-5 units)
        TORQUE = random.uniform(6, 12)  # Torque (6-12 kft-lbs)
        STANDPIPE_PRESSURE = random.uniform(2500, 3200)  # Standpipe Pressure (2500-3200 psi)
        MUD_WEIGHT = random.uniform(10.0, 11.0)  # Mud Weight (10.0-11.0 ppg)
        VIBRATION = random.uniform(1.5, 4.0)  # Vibration (1.5-4.0 g)
        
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
        self.setWindowTitle("Survey Results")
        self.setGeometry(300, 300, 400, 350)
        self.survey_data = survey_data
        
        layout = QVBoxLayout()
        
        # Survey values display
        values_layout = QGridLayout()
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
        
        group = QGroupBox("Survey Values")
        group.setLayout(values_layout)
        layout.addWidget(group)
        
        # Buttons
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
        self.setWindowTitle("Neural Drill WITS Simulator v1.10")
        self.setGeometry(200, 200, 900, 750)
        
        # Connect signal to slot for thread-safe updates
        self.data_update_signal.connect(self.update_display_safe)
        self.survey_complete_signal.connect(self.show_survey_window)
        self.survey_log_signal.connect(self.append_survey_log)
        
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

        # Raw/Decoded/XML
        data_mode_layout = QHBoxLayout()
        data_mode_layout.addWidget(QLabel("Data View:"))
        self.data_mode = QComboBox()
        self.data_mode.addItems(["Raw WITS", "Decoded WITS", "XML WITS"])
        self.data_mode.currentTextChanged.connect(self.on_data_mode_changed)
        data_mode_layout.addWidget(self.data_mode)
        wits_layout.addLayout(data_mode_layout)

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
        self.channel_name_input = QLineEdit()
        self.channel_formula_input = QLineEdit()
        self.add_channel_btn = QPushButton("Add / Update Channel")
        self.add_channel_btn.clicked.connect(self.add_channel)
        channel_layout.addWidget(self.channel_id_input, 1, 0)
        channel_layout.addWidget(self.channel_name_input, 1, 1)
        channel_layout.addWidget(self.channel_formula_input, 1, 2)
        channel_layout.addWidget(self.add_channel_btn, 1, 3)
        wits_layout.addLayout(channel_layout)

        # Channel list
        self.channel_list = QListWidget()
        self.update_channel_list()
        wits_layout.addWidget(QLabel("Active WITS Channels:"))
        wits_layout.addWidget(self.channel_list)
        
        wits_tab.setLayout(wits_layout)
        tabs.addTab(wits_tab, "WITS Simulator")
        
        # Survey Simulation Tab
        survey_tab = QWidget()
        survey_layout = QVBoxLayout()
        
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
        
        # Main layout
        main_layout = QVBoxLayout()
        main_layout.addWidget(tabs)
        self.setLayout(main_layout)

    def update_channel_list(self):
        self.channel_list.clear()
        for ch, (name, func) in wits_channels.items():
            self.channel_list.addItem(f"{ch} - {name}")

    def add_channel(self):
        ch_id = self.channel_id_input.text().strip()
        name = self.channel_name_input.text().strip()
        formula = self.channel_formula_input.text().strip()
        if ch_id and name and formula:
            # formula can reference other channels
            wits_channels[ch_id] = (name, lambda f=formula: evaluate_formula(f, wits_channels))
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
    
    def on_data_mode_changed(self, text):
        global wits_output_format
        if text == "Raw WITS":
            wits_output_format = "raw"
        elif text == "Decoded WITS":
            wits_output_format = "decoded"
        elif text == "XML WITS":
            wits_output_format = "xml"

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
            threading.Thread(target=server, args=(server_port,), daemon=True).start()
            threading.Thread(target=rig_loop, daemon=True).start()
            threading.Thread(target=self.update_display_loop, daemon=True).start()
            self.status.setText(f"Server Running — {mode_text} — WITS on {local_ip}:{server_port}")
        else:
            threading.Thread(target=client_loop, args=(local_ip, server_port, self.update_display_callback), daemon=True).start()
            self.status.setText(f"Client Mode — connecting to {local_ip}:{server_port}")
        self.start.setEnabled(False)
        self.stop.setEnabled(True)

    def stop_sim(self):
        global running, clients, neural_drill_connected
        running = False
        # Close all client connections
        for client in clients:
            try:
                client.close()
            except:
                pass
        clients = []
        neural_drill_connected = 0  # Reset connection status
        self.status.setText("Stopped")
        self.start.setEnabled(True)
        self.stop.setEnabled(False)

    def update_display_loop(self):
        while running and server_mode:
            mode_text = self.data_mode.currentText()
            data = build_wits(decoded=(mode_text == "Decoded WITS"), xml=(mode_text == "XML WITS"))
            # Emit signal instead of directly updating UI
            self.data_update_signal.emit(data)
            time.sleep(0.1 if quick_mode else 1.0)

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
        global BIT, INC, AZ, TF, NS, EW, TVD
        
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
        
        # Get current survey values
        dip = math.degrees(math.atan2(math.sqrt(NS**2 + EW**2), TVD)) if TVD > 0 else 0
        atotal = math.sqrt(NS**2 + EW**2)
        btotal = math.sqrt(NS**2 + EW**2 + TVD**2)  # B-total calculation
        tool_temp = 165.0 + random.uniform(-10, 10)  # Simulated tool temp
        
        survey_data = {
            'bit_depth': BIT,
            'inc': INC,
            'az': AZ,
            'dip': dip,
            'tf': TF,
            'tool_temp': tool_temp,
            'btotal': btotal,
            'atotal': atotal,
            'timestamp': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        }
        
        # Display values in message log using signals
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
            # Ensure buttons are re-enabled
            self.survey_sim_running = False
            self.survey_start_btn.setEnabled(True)
    
    def update_survey_table(self):
        global surveys
        self.survey_table.setRowCount(len(surveys))
        for row, survey in enumerate(surveys):
            self.survey_table.setItem(row, 0, QTableWidgetItem(f"{survey['bit_depth']:.2f}"))
            self.survey_table.setItem(row, 1, QTableWidgetItem(f"{survey['inc']:.2f}"))
            self.survey_table.setItem(row, 2, QTableWidgetItem(f"{survey['az']:.2f}"))
            self.survey_table.setItem(row, 3, QTableWidgetItem(f"{survey['dip']:.2f}"))
            self.survey_table.setItem(row, 4, QTableWidgetItem(f"{survey['tf']:.2f}"))
            self.survey_table.setItem(row, 5, QTableWidgetItem(f"{survey['tool_temp']:.2f}"))
            self.survey_table.setItem(row, 6, QTableWidgetItem(f"{survey['btotal']:.2f}"))
            self.survey_table.setItem(row, 7, QTableWidgetItem(f"{survey['atotal']:.2f}"))
            self.survey_table.setItem(row, 8, QTableWidgetItem(survey['timestamp']))
    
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
# Run Application
# -----------------------------
app = QApplication(sys.argv)
w = Simulator()
w.show()
sys.exit(app.exec())
