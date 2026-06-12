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
from dataclasses import dataclass, field
from PyQt6.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QVBoxLayout, QGridLayout,
    QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QCheckBox,
    QTextEdit, QComboBox, QTabWidget, QTableWidget, QTableWidgetItem,
    QDialog, QDialogButtonBox, QGroupBox, QFileDialog, QSplitter,
    QScrollArea, QFrame, QHeaderView, QFormLayout, QDoubleSpinBox, QSpinBox, QComboBox,
    QSizePolicy, QToolButton,
)
from PyQt6.QtCore import Qt, QObject, pyqtSignal, QTimer, QUrl
from PyQt6.QtGui import QClipboard, QBrush, QColor, QPixmap, QGuiApplication, QDesktopServices, QIcon

try:
    from PyQt6.QtWebEngineWidgets import QWebEngineView  # type: ignore[import-not-found]
    from PyQt6.QtWebEngineCore import QWebEngineSettings  # type: ignore[import-not-found]

    SCAR_HAS_WEB_ENGINE = True
except ImportError:  # pip install PyQt6-WebEngine
    QWebEngineView = None
    QWebEngineSettings = None
    SCAR_HAS_WEB_ENGINE = False

# Pulse @pulseai/web Vite default (apps/web/vite.config.ts: server.port 3000, proxied to mwd-server 3001)
# Set PULSEAI_WEB_URL in the environment to match your dev server (e.g. http://127.0.0.1:3000) — the Pulse “embed URL”
# in MSB + ScarSpace “Web app” should use the same origin as this UI.
#
# Axon (PulseAI) NDJSON parity — 2026:
# - mwd-server maps each line through scarSpacePulseFromNdjson (surface transducer: env AXON_TRANSDUCER_* on server).
# - Axon Command Center “awaiting sync” for New Well sim uses decoder frameSync OR signal.telemetrySync.combinedLock;
#   pulseai.sync.locked stays False during internal stage "synced" (handoff) until survey_sequence/run so the UI
#   matches tool state (Pulse signal-core no longer treats bare syncState "synced" as upstream frame-ready).
PULSEAI_WEB_DEFAULT_URL = os.environ.get("PULSEAI_WEB_URL", "http://127.0.0.1:3000")


def _resolve_app_icon_path() -> str | None:
    """
    Prefer explicit env override; otherwise use Axon logo from the PulseAI repo if present.
    Works in local runs and frozen exe layouts where cwd may vary.
    """
    env_p = (os.environ.get("SCARSPACE_ICON_PATH") or "").strip()
    if env_p and os.path.isfile(env_p):
        return env_p
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(here, "Axon_Logo.png"),
        os.path.join(here, "assets", "Axon_Logo.png"),
        os.path.join(here, "..", "Projects", "PulseAI", "apps", "web", "src", "assets", "Axon_Logo.png"),
        os.path.join(os.getcwd(), "apps", "web", "src", "assets", "Axon_Logo.png"),
    ]
    for p in candidates:
        pp = os.path.abspath(p)
        if os.path.isfile(pp):
            return pp
    return None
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
# Survey qualifiers (spec bands; redrawn each connection / manual survey)
SURVEY_QUAL_BTOTAL_NT = 48000.0  # B-total magnetic field, nT (~48000 ± 1000)
SURVEY_QUAL_ATOTAL = 1.0        # A-total qualifier (~1.00 ± 0.08)
SURVEY_QUAL_DIP = 59.0          # Dip angle, ° (~59 ± 0.5)
SURVEY_BTOTAL_BASE_NT = 48000.0
SURVEY_BTOTAL_MAX_SPREAD_NT = 300.0
SURVEY_BTOTAL_MAX_STEP_NT = 220.0
SURVEY_ATOTAL_MIN = 0.999
SURVEY_ATOTAL_MAX = 1.002
SURVEY_ATOTAL_MAX_STEP = 0.002
connection_depth = 95.0  # Stand length (ft); block height runs 95 -> 0, then connection
SURVEY_MIN_INTERVAL_FT = 90.0  # Never emit surveys tighter than this interval.
SURVEY_MAX_INTERVAL_FT = 95.0
td_depth = 20000.0  # Total depth target
# 15k–17k U-turn: first 90° az, 600 ft apex tangent, second 90° (2000 ft total)
uturn_interval_ft = 2000.0
uturn_first_leg_ft = 700.0   # gradual first 90°
uturn_apex_ft = 600.0       # hold azimuth (drill apex)
uturn_second_leg_ft = 700.0  # gradual second 90°; legs + apex = interval
# Max azimuth change per MD foot while steering (realistic survey-style smoothing)
AZ_MAX_STEP_DEG_PER_MD_FT = 3.0
# Random ± jitter on program azimuth each foot (simulated survey / steering noise)
AZ_PROGRAM_NOISE_MAX_DEG = 3.0
SURVEY_INC_NOISE_MAX_DEG = 3.0
SURVEY_AZ_NOISE_MAX_DEG = 3.0
MWD_SIM_PULSE_HEIGHT_REF_PSI = 250.0
MWD_PULSE_HIGH_PSI = MWD_SIM_PULSE_HEIGHT_REF_PSI
MWD_PULSE_LOW_PSI = 0.0
last_conn_md = MD
last_survey_md = MD
current_survey_interval_ft = connection_depth
block_height_start = 95.0  # Block height starts at 95 ft, decreases as bit drills
wits_block_height_display = 95.0  # WITS ch 0117 — updated each rig tick / connection FSM
edm_trajectory_plan = None  # {"stations":[{md,inc,az},...], "wellbore_id", "source"} or None
wits_use_edm_trajectory = True  # prefer EDM survey stations when loaded (generic fallback otherwise)
EDM_MAX_LATERAL_DEVIATION_FT = 20.0
EDM_CONTINUOUS_INC_AZ_NOISE_DEG = 0.1
EDM_SURVEY_INC_AZ_NOISE_BASE_DEG = 0.12
EDM_LATERAL_DRIFT_FT_PER_MD = 0.025
EDM_LATERAL_REVERSION = 0.06
EDM_LATERAL_SEED_MAX_FT = 3.0
WITS_PULSE_BPS = 0.5  # pulse / telemetry cadence (bits/s) for mud-pulse phase timing on ch 0134
wits_pulse_accum_s = 0.0  # phase timeline within pulse cycle (seconds)
wits_steering_enabled = True  # slide vs rotate from plan azimuth error (else legacy random mode)
wits_auto_slide_lateral = True  # only apply steering slide logic when Inc ≥ lateral threshold
wits_slide_az_threshold_deg = 4.0  # |ΔAz| to target above → slide when auto-slide lateral
wits_lateral_inc_threshold_deg = 85.0  # “lateral” section for slide steering
TF = 0  # Tool Face (Gravity Tool Face)
MTF = 0  # Magnetic Tool Face
HTF = 0  # High Side Tool Face
GAMMA = 80
ROP = 50
GAS = 0.0  # Gas reading (units)
TORQUE = 8.0  # Torque (kft-lbs)
STANDPIPE_PRESSURE = 2800.0  # Standpipe Pressure (psi)
PUMP_STROKES = 65.0  # Pump strokes while drilling
TABLE_RPM = 130.0  # Surface/table RPM
BIT_RPM = 130.0  # Downhole bit RPM
WOB = 25.0  # Weight on bit (klbs)
HOOK_LOAD = 180.0  # Hook load (klbs)
FLOW_IN = 500.0  # Flow in (gpm)
FLOW_OUT = 498.0  # Flow out (gpm)
MUD_WEIGHT_IN = 10.5  # Mud weight in (ppg)
MUD_WEIGHT_OUT = 10.5  # Mud weight out (ppg)
PIT_VOLUME_TOTAL = 900.0  # Active pit volume (bbl)
PIT_GAIN = 0.0  # Pit gain/loss (+ gain, - loss) in bbl
RIG_STATE = 1  # 1=Rotating, 2=Sliding, 3=Off Bottom
PULSE_HEIGHT = 0.0  # MWD differential pulse psi (0 baseline; high rail = MWD_PULSE_HIGH_PSI)
sliding_tf_hold = 0.0  # Hold toolface values steady while sliding (rotating = random walk)
sliding_mtf_hold = 0.0
sliding_htf_hold = 0.0
MUD_WEIGHT = 10.5  # Mud Weight (ppg)
VIBRATION = 2.5  # Vibration (g)
gamma_baseline_api = 95.0
sim_mode = "normal"
mwd_pulse_state = 0  # 0 idle-low, 1 pulse-high, 2 post-pulse-low
mwd_pulse_ticks_remaining = 0
mwd_pulse_gap_ticks = 0
start_time = time.time()

running = False
quick_mode = False
slow_mode = False
server_mode = True
clients = []
clients_lock = threading.Lock()  # Protects clients list for thread-safe add/remove
server_listen_socket_ref = [None]  # [0] = listening socket; stop_sim closes it to release port
server_ws_socket_ref = [None]  # [0] = WebSocket listen socket; stop_sim closes it
rig_state_lock = threading.Lock()  # Protects rig globals for consistent WITS frame snapshots
# True while `connection_sequence()` runs (pump staging / static / pump-up). NDJSON/PulseAI only — does not alter WITS frames.
wits_connection_sequence_active = False
edm_trajectory_plan_lock = threading.Lock()  # Plan swapped when EDM loads (reader: rig_loop / targets)
server_port = 7000
# MWD Tool Simulator (separate TCP port, NDJSON — for surface MWD/decoder software test)
MWD_TOOL_DEFAULT_PORT = 7001
mwd_tool_port = MWD_TOOL_DEFAULT_PORT
mwd_tool_active = False
mwd_tool_listen_ref = [None]
mwd_tool_clients = []
mwd_tool_clients_lock = threading.Lock()
mwd_tool_snapshot = {}
mwd_tool_snapshot_lock = threading.Lock()
mwd_tool_state_lock = threading.Lock()  # synthetic MWD FSM
mwd_synth = {
    "ps": 0,
    "p_ticks": 0,
    "p_gap": 0,  # legacy; sine pulse uses mwd_sine_q_end
    "md": 0.0,
    "dpp": 0.0,
    "dpp_out": 0.0,
    "spp_base": 3000.0,
    "pump": 65.0,
    "hsg": 90.0,
    "mwd_t_prev": 0.0,
    "mwd_t_accum": 0.0,
    "mwd_t_pulse": 0.0,
    "mwd_sine_q_end": 0.0,
    "mwd_queued_line": None,
    "ft_since_survey": 0.0,
    "md_freeze": None,
    "stand_survey_until": 0.0,
    "in_stand_survey": False,
    "mwd_in_stand_hold": False,
    "stand_survey_snap": None,
    "stand_emit_armed": False,
    "next_survey_ft": 95.0,
    # Full telemetry FSM: pumps_off → pumps_ramp → sync_pulses → … (when continuous_pulse_mode is False).
    "sync_stage": "pumps_off",
    "sync_stage_t0": 0.0,
    "sync_wait_logged": False,
    "sync_pulse_idx": 0,
    "sync_pulse_on": False,
    "sync_next_t": 0.0,
    "survey_seq_idx": 0,
    "survey_seq_next_t": 0.0,
    "tool_msg_idx": 0,
    "tool_msg_next_t": 0.0,
    "pulse_surface_gain_ema": 0.0,
    "spp_ripple_gain_ema": 0.0,
    # WITS-aligned NDJSON never advances standalone sync FSM — arm once pumps circulate, then hold run across pump dips.
    "wits_rig_sync_armed": False,
}
# Surface / MWD transducer: LPF + AWGN + ADC quant (mwd_tool_state_loop only)
mwd_xducer_state: dict = {"dpp_filt": 0.0, "spp_filt": 3000.0, "t_prev": 0.0, "inited": False}
mwd_last_survey_emit_t = 0.0
mwd_runtime = {
    "pump_noise_psi": 22.0,
    "spp_to_pulse": 0.12,
    "include_em": True,
    "include_gyro": True,
    "include_survey": True,
    "survey_interval_s": 20.0,
    "em_rssi_base": -78.0,
    "em_jitter": 1.2,
    "gyro_drift_dph": 0.2,
    "gyro_jitter_dph": 0.1,
    "mwd_send_hz": 0.5,  # super-slow telemetry cadence for deliberate debugging/replay
    "mwd_rop_ft_hr": 38.0,  # synthetic standpipe MD: ft per hour
    "mwd_stand_length_ft": 95.0,
    "mwd_stand_length_jitter_pct": 0.25,  # survey sequence trigger varies around stand length (not fixed every 95 ft)
    "mwd_stand_survey_hold_s": 3.5,  # pause: near-zero dpp, frozen MD
    "mwd_enable_stand_survey": False,  # keep continuous pulse flow (no forced flatline re-sync each stand)
    # When False (default), standalone MWD TCP sim runs full startup: pumps_off → pumps_ramp → sync_pulses → … → run.
    # Enable "Skip startup sync" in Mud pulse tab to jump straight to run (legacy fast path).
    "continuous_pulse_mode": False,
    "mwd_step_quick": False,  # faster inter-pulse quiet when True
    "use_wits_rig": True,  # legacy alias: same as align_mwd_to_wits
    "align_mwd_to_wits": True,  # when WITS is running, MWD uses same rig (depth, SPP, survey, etc.)
    "roll_duration_s": 15.0,
    "tool_profile": "generic",  # key in MWD_TOOL_PROFILES — LWD / MWD service class (sim)
    # PulseAI: optional *second* WITS0 path — ScarSpace opens an outbound TCP client to mwd-server’s WITS listener
    # (default 127.0.0.1:5000 = WITS_PORT). Does not replace build_wits / WITS TCP(7000) / WebSocket; it duplicates forward.
    # For one test, pick ONE primary WITS feed: either (A) Pulse MSB “New Well” as TCP client to ScarSpace WITS :7000, or
    # (B) pulseai_connect to mwd-server — not both, or the same job can be double-counted.
    "pulseai_connect": False,
    "pulseai_host": "127.0.0.1",
    "pulseai_port": 5000,  # match PulseAI env WITS_PORT (overridable)
    "pulseai_wits_format": True,  # WITS0 DMEA/INCL/... lines (not raw NDJSON) for parseWitsLine
    "pulseai_add_pack": True,  # flat `pulseai` { } on NDJSON to MWD port; Pulse maps spp/dpp with survey for the strip
    # When True, PulseAI Axon pulse strip flatlines during NDJSON survey_sequence (word-by-word quiet pipe).
    # Default False so rigs see pulses unless explicitly muted.
    "axon_mute_pulses_during_survey_seq": False,
    # WITS: when True, keep pulseai.pulse_train_active True during `connection_sequence` (UI only; rig SPM/DPP unchanged).
    "pulseai_hold_pulse_strip_during_wits_connection": False,
    # Standpipe / MWD transducer: first-order lag (sensor + hydraulic path) + elec. noise + quantize
    "xducer_enable": True,
    "xducer_tau_s": 0.09,  # keep smoothing while preserving pulse edges for decoder lock
    "xducer_noise_spp_psi": 0.6,
    "xducer_noise_dpp_psi": 0.08,
    "xducer_quant_spp_psi": 0.5,  # ~12-bit on 0–5k class
    "xducer_quant_dpp_psi": 0.1,
    # Downlink sim: accept `{"cmd":"downlink",...}` on the MWD tool TCP line (New Well). If False, server rejects (ev: downlink_sim_disabled).
    "downlink_sim_enable": True,
    "downlink_decode_ms": 0,  # artificial decode delay (ms) before session ack; 0 = immediate
    # Pulse realism knobs for surface decoder/filter stress tests.
    "pulse_amp_base_psi": MWD_SIM_PULSE_HEIGHT_REF_PSI,
    "pulse_amp_jitter_pct": 0.45,  # per-pulse random amplitude spread (0..1)
    "pulse_amp_random_walk_psi": 18.0,  # slow drift over time
    "pulse_freq_noise_hz": 0.08,  # cadence noise around telem-driven period
    "pump_noise_mult": 1.0,  # scales standpipe pump-noise effect on pulse amplitude
    # Axon Surface (TCP cmd axon_sim): timed inject + optional restore
    "axon_inject_until": 0.0,
    "axon_saved_pump_noise_mult": None,
    "axon_saved_pump_noise_psi": None,
}

MWD_REALISM_PRESETS = {
    "balanced_field": {
        "label": "Field Balanced",
        "mwd_send_hz": 0.5,
        "pulse_train_period_s": 1.6,
        "xducer_tau_s": 0.09,
        "xducer_noise_dpp_psi": 0.08,
        "pulse_amp_base_psi": MWD_SIM_PULSE_HEIGHT_REF_PSI,
        "pulse_amp_jitter_pct": 0.45,
        "pulse_amp_random_walk_psi": 18.0,
        "pulse_freq_noise_hz": 0.08,
        "pump_noise_mult": 1.0,
    },
    "ultra_smooth": {
        "label": "Ultra Smooth",
        "mwd_send_hz": 0.75,
        "pulse_train_period_s": 1.2,
        "xducer_tau_s": 0.08,
        "xducer_noise_dpp_psi": 0.06,
        "pulse_amp_base_psi": 245.0,
        "pulse_amp_jitter_pct": 0.28,
        "pulse_amp_random_walk_psi": 10.0,
        "pulse_freq_noise_hz": 0.04,
        "pump_noise_mult": 0.8,
    },
    "lab_fast": {
        "label": "Lab Fast",
        "mwd_send_hz": 1.0,
        "pulse_train_period_s": 0.9,
        "xducer_tau_s": 0.07,
        "xducer_noise_dpp_psi": 0.05,
        "pulse_amp_base_psi": 258.0,
        "pulse_amp_jitter_pct": 0.62,
        "pulse_amp_random_walk_psi": 26.0,
        "pulse_freq_noise_hz": 0.12,
        "pump_noise_mult": 1.3,
    },
}
_mwd_log_emit = [None]  # set to Simulator.mwd_log_signal.emit
# MWD downhole tool "session" — settings, self-test, roll test; mirrored to all TCP clients in NDJSON
MWD_CHECK_STEPS = [
    "power_bus",
    "mcu_sram",
    "eeprom",
    "acc_triad",
    "mag_triad",
    "em_modem",
    "poppet_orifice",
    "thermistor",
    "gyro_inertial",
    "ram_crc",
]

MWD_STEP_LABELS = {
    "power_bus": "Power bus & regulators",
    "mcu_sram": "MCU / SRAM",
    "eeprom": "EEPROM / NV",
    "acc_triad": "Accelerometer triad",
    "mag_triad": "Magnetometer triad",
    "em_modem": "EM modem",
    "poppet_orifice": "Poppet / orifice",
    "thermistor": "Thermistor",
    "gyro_inertial": "Gyro inertial",
    "ram_crc": "RAM / CRC",
}


def _mwd_profile(
    pid: str,
    label: str,
    description: str,
    *,
    oem: str = "Generic",
    family: str = "MWD-MP",
    pump_noise_mul: float = 1.0,
    spp_coupling_mul: float = 1.0,
    pulse_amplitude_mul: float = 1.0,
    gamma_mul: float = 1.0,
    vibration_mul: float = 1.0,
    em_rssi_delta: float = 0.0,
    em_jitter_mul: float = 1.0,
    gyro_drift_mul: float = 1.0,
    gyro_jit_mul: float = 1.0,
    default_pump_noise: float = 22.0,
    default_spp_couple: float = 0.12,
    default_hz: float = 4.0,
    default_survey_s: float = 20.0,
    default_em_rssi: float = -78.0,
    default_em_jit: float = 1.2,
    default_gy_d: float = 0.2,
    default_gy_j: float = 0.1,
    default_roll_s: float = 15.0,
    default_tool_id: str = "Axom MWD Tool - Sim -001",
    default_fw: str = "3.2.1-mwd",
    default_serial: str = "SN-WD-88421",
    primary_ah: float = 28.0,
    nominal_battery_v: float = 18.2,
    em_default_on: bool = True,
    gyro_default_on: bool = True,
    survey_default_on: bool = True,
    data_rate_bps: float = 0.5,
) -> dict:
    """Physics / telemetry profile (representative sim — not a vendor data sheet)."""
    return {
        "id": pid,
        "label": label,
        "description": description,
        "oem": oem,
        "family": family,
        "pump_noise_mul": pump_noise_mul,
        "spp_coupling_mul": spp_coupling_mul,
        "pulse_amplitude_mul": pulse_amplitude_mul,
        "gamma_mul": gamma_mul,
        "vibration_mul": vibration_mul,
        "em_rssi_delta": em_rssi_delta,
        "em_jitter_mul": em_jitter_mul,
        "gyro_drift_mul": gyro_drift_mul,
        "gyro_jit_mul": gyro_jit_mul,
        "default_pump_noise": default_pump_noise,
        "default_spp_couple": default_spp_couple,
        "default_hz": default_hz,
        "default_survey_s": default_survey_s,
        "default_em_rssi": default_em_rssi,
        "default_em_jit": default_em_jit,
        "default_gy_d": default_gy_d,
        "default_gy_j": default_gy_j,
        "default_roll_s": default_roll_s,
        "default_tool_id": default_tool_id,
        "default_fw": default_fw,
        "default_serial": default_serial,
        "primary_ah": primary_ah,
        "nominal_battery_v": nominal_battery_v,
        "em_default_on": em_default_on,
        "gyro_default_on": gyro_default_on,
        "survey_default_on": survey_default_on,
        "data_rate_bps": data_rate_bps,
    }


# ---------------------------------------------------------------------------
# MWD / LWD *simulation* profiles — generic names only. Internal gains model
# mud-pulse coupling, pump deconvolution, gamma, and inertial bands for lab /
# integration testing (not any vendor’s certified specs or trademarks).
# ---------------------------------------------------------------------------
MWD_TOOL_PROFILES: dict = {
    "generic": _mwd_profile(
        "generic",
        "Generic MWD (baseline)",
        "Neutral L0 mud-pulse MWD: moderate pump-signal leakage, 0.5 bps class telemetry, all paths enabled. Use as a lab default.",
        oem="Sim",
        family="MWD-MP",
    ),
    "lwd_emphasis": _mwd_profile(
        "lwd_emphasis",
        "LWD-weighted (stronger gamma & pulse coupling)",
        "Emphasizes gamma path and SPP–pulse coupling; slightly calmer gyro than baseline — for testing combined survey + LWD-style feeds (qualitative).",
        oem="Sim",
        family="LWD-MP+",
        pump_noise_mul=0.9,
        spp_coupling_mul=1.12,
        pulse_amplitude_mul=1.04,
        gamma_mul=1.1,
        vibration_mul=1.04,
        em_rssi_delta=-1.0,
        em_jitter_mul=0.9,
        gyro_drift_mul=0.9,
        default_pump_noise=20.0,
        default_spp_couple=0.134,
        default_hz=0.5,
        default_survey_s=15.0,
        default_tool_id="MWD-SIM-LWD-01",
        default_fw="7.2.1-lwd",
        default_serial="SN-MWD-24001",
        primary_ah=32.0,
    ),
    "mp_clean_surface": _mwd_profile(
        "mp_clean_surface",
        "Mud-pulse: low surface pump noise",
        "High-contrast MP path: lower pump-σ, tighter SPP coupling, calmer motion — for decode tests in high-noise or tortuous hole scenarios (qualitative).",
        oem="Sim",
        family="MP-HR",
        pump_noise_mul=0.7,
        spp_coupling_mul=0.9,
        pulse_amplitude_mul=0.99,
        gamma_mul=0.95,
        vibration_mul=0.9,
        gyro_drift_mul=0.85,
        default_pump_noise=16.0,
        default_spp_couple=0.108,
        default_hz=0.5,
        default_survey_s=20.0,
        default_tool_id="MWD-SIM-MP-02",
        default_fw="4.12.0",
        default_serial="SN-MWD-24002",
    ),
    "dd_standard": _mwd_profile(
        "dd_standard",
        "Directional: balanced (standard DD / MWD)",
        "Field-style directional MWD: balanced survey cadence, mid-pack pulse stability — for typical DD integration tests (qualitative).",
        oem="Sim",
        family="MWD-DD",
        pump_noise_mul=0.88,
        spp_coupling_mul=1.02,
        gamma_mul=1.0,
        vibration_mul=0.96,
        em_jitter_mul=0.95,
        default_pump_noise=20.0,
        default_spp_couple=0.118,
        default_hz=0.5,
        default_survey_s=25.0,
        default_tool_id="MWD-SIM-DD-03",
        default_fw="3.8.2",
        default_serial="SN-MWD-24003",
    ),
    "vibration_em_plus": _mwd_profile(
        "vibration_em_plus",
        "Shock + EM path emphasis",
        "Higher torsional / lateral shock, slightly stronger EM path — for shock / toolface and shallow-resistivity-style bus tests (qualitative).",
        oem="Sim",
        family="MWD-SHOCK",
        pump_noise_mul=0.95,
        spp_coupling_mul=1.05,
        gamma_mul=0.98,
        vibration_mul=1.12,
        em_rssi_delta=0.5,
        default_pump_noise=22.0,
        default_spp_couple=0.126,
        default_hz=0.5,
        default_survey_s=18.0,
        default_tool_id="MWD-SIM-EM-04",
        default_fw="5.0.0",
        default_serial="SN-MWD-24004",
    ),
    "endurance_mission": _mwd_profile(
        "endurance_mission",
        "Endurance (long run / time-base)",
        "Stretched battery and drift profile, moderate EM, stable gyro — for time-base, NV mirror, and surface-decode stress (qualitative).",
        oem="Sim",
        family="MWD-END",
        pump_noise_mul=0.92,
        spp_coupling_mul=1.04,
        pulse_amplitude_mul=1.01,
        gamma_mul=1.01,
        vibration_mul=1.0,
        gyro_drift_mul=0.92,
        default_pump_noise=21.0,
        default_spp_couple=0.125,
        default_hz=0.5,
        default_survey_s=22.0,
        default_em_rssi=-80.0,
        default_tool_id="MWD-SIM-EX-05",
        default_fw="6.1.3",
        default_serial="SN-MWD-24005",
        primary_ah=30.0,
    ),
}

# If an older build stored a legacy profile id, map it to the new generic key.
MWD_PROFILE_LEGACY_ALIASES: dict = {
    "ge_tensor": "lwd_emphasis",
    "scientific_drilling": "mp_clean_surface",
    "erdos_miller": "dd_standard",
    "ms_directional": "vibration_em_plus",
    "total_directional": "endurance_mission",
}


def mwd_active_profile_spec() -> dict:
    """Current simulation profile (from `mwd_runtime['tool_profile']`)."""
    k = str(mwd_runtime.get("tool_profile", "generic") or "generic")
    k = MWD_PROFILE_LEGACY_ALIASES.get(k, k)
    return MWD_TOOL_PROFILES.get(k, MWD_TOOL_PROFILES["generic"])
MWD_DEFAULT_SETTINGS = {
    "tool_id": "Axom MWD Tool - Sim -001",
    "fw": "3.2.1-mwd",
    "build": "2025.04.24",
    "encode": "positive_pulse",
    "preamble_bits": 4,
    "em_freq_hz": 2.0,
    "em_tx_power_dbm": 8,
    "battery_v": 18.2,
    "tool_temp_f": 165,
    "max_spp_psi": 5000,
    "pulse_amps": [0, int(MWD_SIM_PULSE_HEIGHT_REF_PSI)],
    "survey_gyro_flags": 3,
    "witsl0": True,
    # PulseAI / tool programming bridge (NDJSON `session.settings` + optional overrides via set_settings)
    "sim_serial": "SN-WD-88421",
    "primary_battery_ah_rated": 28.0,
    "pulse_mode": "PP",
    "data_rate_bps": 0.5,
    "toolface_mode": "mag",
    "gamma_window_s": 2,
    "word_length_bits": 10,
    "preamble_hex": "7E",
    "ecc_mode": "parity",
    "receive_mode": "continuous",
    "decode_threshold": 0.45,
    "agc_target": 0.5,
    # Spacing of mud-pulse train in run/continuous decode (s); auto-clamped against data_rate_bps in synth path.
    "pulse_train_period_s": 1.6,
    "wits_data_rate": 1200,
    "bus_downlink_mirror": True,
    "em_path_enabled": False,
    "em_data_rate_bps": 0.2,
    "em_service_class": "off",
    "receive_all_channels": True,
    "pulse_width_s": 0.5,
    "message_catalog": "",
    # Editable in Pulse (commit_to_tool / set_settings) — mirrored on every NDJSON line
    "operator_message": "",
    "tool_status_message": "",
    # Surface + decode (sim — reflected in mwd_ohd / transducer)
    "surface_ripple_spp_psi": 4.0,
    "dpp_crosstalk_em": 0.0,
    # Mirrors mwd_runtime.continuous_pulse_mode — set True via Pulse set_settings to bypass startup FSM per session.
    "continuous_pulse_mode": False,
}
# Keys mwd_apply_command will merge from a flat JSON object (and params) for set_settings
MWD_SETTABLE_KEYS: frozenset = frozenset(MWD_DEFAULT_SETTINGS.keys()) | {
    "tool_id", "sim_serial", "build", "encode", "preamble_bits", "primary_battery_ah_rated", "preamble_hex",
    "witsl0", "wits_data_rate", "em_path_enabled", "dpp_crosstalk_em", "pulse_train_period_s",
    "continuous_pulse_mode",
}

# String length caps (commit from Pulse)
MWD_USER_MSG_MAX: dict = {
    "operator_message": 4000,
    "tool_status_message": 512,
    "message_catalog": 16000,
}
mwd_user_settings = {}
mwd_user_settings_lock = threading.Lock()
# Ring buffer: lines for PulseAI Tool programming “message log” (MWD bus / self-test)
mwd_tool_log_ring = deque(maxlen=600)
mwd_tool_log_lock = threading.Lock()
mwd_session_lock = threading.RLock()
mwd_session = {
    "mode": "run",  # run | tool_check | roll_test
    "last_cmd_ack": None,
    "ack_show_until_t": 0.0,
    "tc_t0": 0.0,
    "tc_idx": -1,
    "tc_step_name": None,
    "roll_start_t": 0.0,
    "roll_dur_s": 15.0,
    "roll_turn_deg": 0.0,
    "roll_quadrant": 0,
    "roll_quadrant_prev": -1,
    "quadrant_event": None,
    "quadrant_edge_t": 0.0,
    # Simulated downlink from surface (e.g. PulseAI New Well) — `session.downlink` echoes state
    "downlink_target_tf": None,
    "downlink_mode": None,
    "downlink_ppm": None,
    "downlink_pending": None,
    "downlink_last": None,
    "prg_epoch": 0,  # increments on set_settings (Pulse "commit to tool")
    "prg_commit_t": 0.0,
    "tc_i_prev": -1,  # last step index; edge-detect for BHA logging
    "tc_step_results": [],  # {id, result, snr_db, t, msg}
    "last_bha_summary": None,  # after tool_check_done
    "tool_test_events": [],  # {t_unix, kind, message, ...} for PulseAI Tool Test tab (no ScarSpace UI required)
}

# BHA / tool self-test: rolling event list for NDJSON (Pulse binds tool_test tab to this)
MWD_TOOL_TEST_EVENTS_MAX = 100


def _mwd_tool_test_event_append_unlocked(now_t: float, rec: dict) -> None:
    """Append one tool-test event. Caller must hold mwd_session_lock."""
    r = {**rec, "t_unix": float(now_t)}
    L = mwd_session.setdefault("tool_test_events", [])
    L.append(r)
    if len(L) > MWD_TOOL_TEST_EVENTS_MAX:
        mwd_session["tool_test_events"] = L[-MWD_TOOL_TEST_EVENTS_MAX:]

# WITS Level 0 send interval (seconds). Industry typical: 1–10 sec; 1.0 = stable downstream feed.
WITS_SEND_INTERVAL = 1.0
neural_drill_connected = 0  # Connection status: 1 = connected, 0 = not connected
surveys = []  # Store saved surveys
wits_output_format = "raw"  # Kept for legacy; network output always uses raw WITS now.
wits_tcp_send_enabled = True   # Toggle: send WITS over TCP
wits_ws_send_enabled = True    # Toggle: send WITS over WebSocket
wits_feed_enabled = True       # Toggle: update in-app WITS Feed display
ws_send_json = False           # Legacy toggle; no effect now that WS always sends raw WITS
wits_survey_data_mode = "standard"
REAL_WELL_TD_DAYS = 30.0
wits_last_values_global: dict = {}


def sim_tick_seconds() -> float:
    """Main simulation tick interval by speed mode."""
    if quick_mode:
        return 0.05
    if slow_mode:
        return 1.0
    return 1.0


def sim_connection_step_seconds() -> float:
    """Connection sequence ramp step by speed mode."""
    if quick_mode:
        return 0.4
    if slow_mode:
        return 0.8
    return 0.8


def sim_connection_hold_seconds() -> float:
    """Static hold during connection sequence by speed mode."""
    if quick_mode:
        return 2.0
    if slow_mode:
        return 10.0
    return 10.0


def sim_md_delta(current_md: float) -> float:
    """
    Depth increment per simulation tick.
    - Quick/Realtime keep legacy progression.
    - Real Well Mode targets a slower long-run timeline to TD.
    """
    if current_md >= td_depth:
        return 0.0
    if slow_mode and not quick_mode:
        td_days_target = max(1.0, float(REAL_WELL_TD_DAYS))
        ft_per_sec = td_depth / (td_days_target * 24.0 * 3600.0)
        return min(td_depth - current_md, ft_per_sec * sim_tick_seconds())
    return min(td_depth - current_md, 1.0)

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
# WITS channel template (New Well / PulseAI parity)
# -----------------------------
def _bundle_base_dir() -> str:
    """Script dir when running from source; PyInstaller _MEIPASS when frozen."""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


_WITS_TEMPLATE_PATH = os.path.join(_bundle_base_dir(), "wits_file_template.json")

WITS_CHANNEL_TEMPLATE = [
    {"channel": 1, "witsId": 1, "name": "Time", "unit": "s"},
    {"channel": 4, "witsId": 4, "name": "Hole Depth", "unit": "ft"},
    {"channel": 8, "witsId": 8, "name": "Bit Depth", "unit": "ft"},
    {"channel": 17, "witsId": 17, "name": "Block Height", "unit": "ft"},
    {"channel": 107, "witsId": 107, "name": "Survey Inclination", "unit": "deg"},
    {"channel": 109, "witsId": 109, "name": "Survey Azimuth", "unit": "deg"},
    {"channel": 110, "witsId": 110, "name": "Continuous Inclination", "unit": "deg"},
    {"channel": 111, "witsId": 111, "name": "Continuous Azimuth", "unit": "deg"},
    {"channel": 65, "witsId": 65, "name": "Tool Face", "unit": "deg"},
    {"channel": 199, "witsId": 199, "name": "Magnetic Tool Face", "unit": "deg"},
    {"channel": 23, "witsId": 23, "name": "High Side Tool Face", "unit": "deg"},
    {"channel": 31, "witsId": 31, "name": "Tool Temp", "unit": "degF"},
    {"channel": 63, "witsId": 63, "name": "Toolface (Channel 32)", "unit": "deg"},
    {"channel": 44, "witsId": 44, "name": "Gamma Ray", "unit": "API"},
    {"channel": 5, "witsId": 5, "name": "ROP", "unit": "ft/hr"},
    {"channel": 6, "witsId": 6, "name": "Total Gas", "unit": "units"},
    {"channel": 32, "witsId": 32, "name": "Pump 1 Strokes", "unit": "spm"},
    {"channel": 36, "witsId": 36, "name": "Pump 2 Strokes", "unit": "spm"},
    {"channel": 37, "witsId": 37, "name": "Pump 3 Strokes", "unit": "spm"},
    {"channel": 33, "witsId": 33, "name": "Rig State", "unit": ""},
    {"channel": 34, "witsId": 34, "name": "Pulse Height", "unit": ""},
    {"channel": 35, "witsId": 35, "name": "Standpipe Pressure", "unit": "psi"},
    {"channel": 201, "witsId": 201, "name": "Flow In", "unit": "gpm"},
    {"channel": 202, "witsId": 202, "name": "Flow Out", "unit": "gpm"},
    {"channel": 203, "witsId": 203, "name": "WOB", "unit": "klbs"},
    {"channel": 204, "witsId": 204, "name": "Hook Load", "unit": "klbs"},
    {"channel": 205, "witsId": 205, "name": "Rotary RPM", "unit": "rpm"},
    {"channel": 206, "witsId": 206, "name": "Bit RPM", "unit": "rpm"},
    {"channel": 207, "witsId": 207, "name": "Mud Weight In", "unit": "ppg"},
    {"channel": 208, "witsId": 208, "name": "Mud Weight Out", "unit": "ppg"},
    {"channel": 209, "witsId": 209, "name": "Pit Volume Total", "unit": "bbl"},
    {"channel": 210, "witsId": 210, "name": "Pit Gain", "unit": "bbl"},
    {"channel": 115, "witsId": 115, "name": "TVD", "unit": "ft"},
    {"channel": 116, "witsId": 116, "name": "Dip", "unit": "deg"},
    {"channel": 180, "witsId": 180, "name": "Northing", "unit": "ft"},
    {"channel": 118, "witsId": 118, "name": "Easting", "unit": "ft"},
    {"channel": 119, "witsId": 119, "name": "A-Total", "unit": ""},
    {"channel": 121, "witsId": 121, "name": "B-Total", "unit": "nT"},
    {"channel": 124, "witsId": 124, "name": "Gx", "unit": ""},
    {"channel": 125, "witsId": 125, "name": "Gy", "unit": ""},
    {"channel": 126, "witsId": 126, "name": "Gz", "unit": ""},
    {"channel": 127, "witsId": 127, "name": "Bx", "unit": "microT"},
    {"channel": 128, "witsId": 128, "name": "By", "unit": "microT"},
    {"channel": 129, "witsId": 129, "name": "Bz", "unit": "microT"},
]

_WITS_UNIT_TO_WITSML = {
    "s": "s",
    "ft": "ft",
    "deg": "dega",
    "degF": "degF",
    "API": "API",
    "ft/hr": "ft/h",
    "spm": "spm",
    "psi": "psi",
    "gpm": "galUS/min",
    "klbs": "klbf",
    "rpm": "rpm",
    "ppg": "ppg",
    "bbl": "bbl",
    "nT": "nT",
    "microT": "microT",
    "units": "unitless",
    "": "unitless",
}

# Formation gamma beds (MD ft → baseline API) — realistic variation through the well
_GAMMA_FORMATION_BEDS = (
    (800.0, 68.0),
    (2200.0, 95.0),
    (4100.0, 78.0),
    (6200.0, 112.0),
    (8500.0, 88.0),
    (10200.0, 125.0),
    (12800.0, 98.0),
    (14100.0, 138.0),
    (15800.0, 105.0),
    (17200.0, 148.0),
    (18800.0, 118.0),
)

# Depth targets consumed by rig_loop / drilling correlation (updated each tick)
wits_depth_gamma_target = 85.0
wits_depth_hook_bias_klbf = 0.0
wits_depth_gas_bias = 0.0
wits_depth_mw_bias_ppg = 0.0
wits_depth_spp_bias_psi = 0.0


def wits_record_id(wits_id: int) -> str:
    """Map template witsId to ScarSpace 4-digit record id (0105, 0201, 0110, …)."""
    wid = int(wits_id)
    if wid >= 100:
        return f"{wid:04d}"
    return f"01{wid:02d}"


@dataclass
class WellSession:
    name: str
    tcp_port: int
    trajectory_source: str = "survey"
    plan_tracking_mode: str = "exact"
    survey_data_mode: str = "standard"
    edm_file_path: str = ""
    edm_status: str = "No EDM loaded"
    edr_depth: float = 0.0
    md: float = 0.0
    bit: float = 0.0
    inc: float = 8.0
    az: float = 90.0
    tvd: float = 0.0
    ns: float = 0.0
    ew: float = 0.0
    survey_inc: float = 8.0
    survey_az: float = 90.0
    survey_tvd: float = 0.0
    survey_ns: float = 0.0
    survey_ew: float = 0.0
    survey_tool_temp: float = 165.0
    survey_btotal_nt: float = 48000.0
    survey_atotal: float = 1.0
    survey_dip: float = 59.0
    tf: float = 0.0
    mtf: float = 0.0
    htf: float = 0.0
    gamma: float = 80.0
    rop: float = 50.0
    gas: float = 0.0
    torque: float = 8.0
    standpipe_pressure: float = 2800.0
    pump_strokes: float = 65.0
    table_rpm: float = 130.0
    bit_rpm: float = 130.0
    wob: float = 25.0
    hook_load: float = 180.0
    flow_in: float = 500.0
    flow_out: float = 498.0
    mud_weight_in: float = 10.5
    mud_weight_out: float = 10.5
    pit_volume_total: float = 900.0
    pit_gain: float = 0.0
    rig_state: int = 1
    pulse_height: float = 0.0
    wits_block_height_display: float = 95.0
    last_conn_md: float = 0.0
    last_survey_md: float = 0.0
    survey_interval_target_ft: float = connection_depth
    wits_pulse_accum_s: float = 0.0
    sliding_tf_hold: float = 0.0
    sliding_mtf_hold: float = 0.0
    sliding_htf_hold: float = 0.0
    edm_survey_plan: dict | None = None
    edm_definitive_plan: dict | None = None
    edm_position_plan: dict | None = None
    edm_sensor_calibration: dict | None = None
    deviation_ns_ft: float = 0.0
    deviation_ew_ft: float = 0.0
    connection_sequence_active: bool = False
    running: bool = False
    start_time: float = field(default_factory=time.time)
    next_continuous_update_ts: float = 0.0
    continuous_update_interval_s: float = 300.0
    wits_last_values: dict = field(default_factory=dict, repr=False)
    survey_history: list = field(default_factory=list, repr=False)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    clients: list = field(default_factory=list, repr=False)
    clients_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    listen_socket_ref: list = field(default_factory=lambda: [None], repr=False)


class WellManager:
    def __init__(self):
        self._sessions: dict[str, WellSession] = {}
        self._lock = threading.Lock()

    def add(self, session: WellSession) -> None:
        with self._lock:
            self._sessions[session.name] = session

    def remove(self, name: str) -> WellSession | None:
        with self._lock:
            return self._sessions.pop(name, None)

    def get(self, name: str) -> WellSession | None:
        with self._lock:
            return self._sessions.get(name)

    def names(self) -> list[str]:
        with self._lock:
            return list(self._sessions.keys())

    def all(self) -> list[WellSession]:
        with self._lock:
            return list(self._sessions.values())

    def ports(self) -> set[int]:
        with self._lock:
            return {s.tcp_port for s in self._sessions.values()}


WITS_SIX_AXIS_CHANNELS = {"0124", "0125", "0126", "0127", "0128", "0129"}
WITS_REQUIRED_SURVEY_CHANNELS = {"0107", "0109"}
# During connection staging, hold these channels at their last valid value to avoid
# transient value->0->value spikes in downstream consumers.
WITS_HOLD_LAST_DURING_CONNECTION = {
    "0105",  # ROP
    "0132", "0136", "0137",  # pump strokes
    "0135",  # standpipe pressure
    "0201", "0202",  # flow in/out
    "0203", "0204",  # WOB / hook load
    "0205", "0206",  # rotary / bit rpm
    "0207", "0208",  # mud weight in/out
    "0209", "0210",  # pits
}

well_manager = WellManager()
active_well_name = "Well-1"


def make_default_well_session(name: str, tcp_port: int) -> WellSession:
    return WellSession(
        name=name,
        tcp_port=int(tcp_port),
        survey_interval_target_ft=next_survey_interval_ft(),
    )


def get_active_well_session() -> WellSession | None:
    return well_manager.get(active_well_name)


def _session_channel_enabled(ch: str, session: WellSession) -> bool:
    if not _channel_enabled(ch):
        return False
    if ch in WITS_SIX_AXIS_CHANNELS and session.survey_data_mode != "6axis":
        return False
    if ch in WITS_REQUIRED_SURVEY_CHANNELS:
        return True
    return True


def survey_interval_ok(current_md: float, last_survey: float) -> bool:
    """Guard against unrealistic short survey spacing."""
    return (float(current_md) - float(last_survey)) >= SURVEY_MIN_INTERVAL_FT


def next_survey_interval_ft() -> float:
    return random.uniform(SURVEY_MIN_INTERVAL_FT, SURVEY_MAX_INTERVAL_FT)


def wits_value_with_hold(cache: dict, rid: str, value: float, connection_active: bool) -> float:
    """
    Keep last good value for channels that should not spike to zero during
    connection staging, and for non-finite runtime values.
    """
    try:
        fval = float(value)
    except (TypeError, ValueError):
        fval = float("nan")
    prev = cache.get(rid)
    if math.isnan(fval) or math.isinf(fval):
        return float(prev) if prev is not None else 0.0
    if connection_active and rid in WITS_HOLD_LAST_DURING_CONNECTION and abs(fval) < 1e-9 and prev is not None:
        return float(prev)
    cache[rid] = fval
    return fval


def load_wits_channel_template(path: str | None = None) -> list:
    """Load channel template JSON; fall back to embedded WITS_CHANNEL_TEMPLATE."""
    p = path or _WITS_TEMPLATE_PATH
    if os.path.isfile(p):
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                data = data.get("channels") or []
            if isinstance(data, list) and data:
                return data
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass
    return list(WITS_CHANNEL_TEMPLATE)


def _wits_value_getters_by_id() -> dict[int, callable]:
    """Simulation getters keyed by template witsId."""
    return {
        1: lambda: int(time.time() - start_time),
        4: lambda: MD,
        6: lambda: GAS,
        8: lambda: BIT,
        17: lambda: wits_block_height_display,
        107: lambda: SURVEY_INC,
        109: lambda: SURVEY_AZ,
        110: lambda: INC,
        111: lambda: AZ,
        65: lambda: MTF if INC < 6.0 else TF,
        199: lambda: MTF,
        23: lambda: HTF,
        31: lambda: SURVEY_TOOL_TEMP,
        63: lambda: MTF if INC < 6.0 else HTF,
        44: lambda: GAMMA,
        5: lambda: ROP,
        32: lambda: PUMP_STROKES,
        36: lambda: PUMP_STROKES,
        37: lambda: PUMP_STROKES,
        33: lambda: RIG_STATE,
        34: lambda: PULSE_HEIGHT,
        35: lambda: STANDPIPE_PRESSURE,
        201: lambda: FLOW_IN,
        202: lambda: FLOW_OUT,
        203: lambda: WOB,
        204: lambda: HOOK_LOAD,
        205: lambda: TABLE_RPM,
        206: lambda: BIT_RPM,
        207: lambda: MUD_WEIGHT_IN,
        208: lambda: MUD_WEIGHT_OUT,
        209: lambda: PIT_VOLUME_TOTAL,
        210: lambda: PIT_GAIN,
        115: lambda: TVD,
        116: lambda: SURVEY_QUAL_DIP,
        180: lambda: SURVEY_NS,
        118: lambda: SURVEY_EW,
        119: lambda: SURVEY_QUAL_ATOTAL,
        121: lambda: SURVEY_QUAL_BTOTAL_NT,
        124: lambda: math.sin(math.radians(INC)) * math.cos(math.radians(AZ)),
        125: lambda: math.sin(math.radians(INC)) * math.sin(math.radians(AZ)),
        126: lambda: math.cos(math.radians(INC)),
        127: lambda: (SURVEY_QUAL_BTOTAL_NT / 1000.0) * math.sin(math.radians(INC)) * math.cos(math.radians(AZ)),
        128: lambda: (SURVEY_QUAL_BTOTAL_NT / 1000.0) * math.sin(math.radians(INC)) * math.sin(math.radians(AZ)),
        129: lambda: (SURVEY_QUAL_BTOTAL_NT / 1000.0) * math.cos(math.radians(INC)),
    }


def build_wits_channels_from_template(template: list | None = None) -> tuple[dict, dict]:
    """Build wits_channels and witsml_uom_mapping from template rows."""
    rows = template or load_wits_channel_template()
    getters = _wits_value_getters_by_id()
    channels: dict = {}
    uom_map: dict = {}
    for row in rows:
        wid = int(row["witsId"])
        rid = str(row.get("recordId") or "").strip() or wits_record_id(wid)
        name = str(row.get("name") or f"Channel {wid}")
        fn = getters.get(wid)
        if fn is not None:
            channels[rid] = (name, fn)
        unit = str(row.get("unit") or "")
        uom_map[rid] = _WITS_UNIT_TO_WITSML.get(unit, unit or "unitless")
    return channels, uom_map


wits_channels, witsml_uom_mapping = build_wits_channels_from_template()
# Stable UI / table row order (template order)
wits_channel_table_rows = load_wits_channel_template()


def reload_builtin_wits_channels() -> None:
    """Rebuild built-in channels from template; keep user formula channels."""
    global wits_channels, witsml_uom_mapping, wits_channel_table_rows
    wits_channel_table_rows = load_wits_channel_template()
    built_in, uom = build_wits_channels_from_template(wits_channel_table_rows)
    merged = dict(built_in)
    for ch_id, entry in wits_channels.items():
        if ch_id in channel_formulas:
            merged[ch_id] = entry
    wits_channels = merged
    witsml_uom_mapping = uom
    _sync_channel_enabled()


def format_wits_channel_value(ch_id: str, val) -> str:
    """Format a channel value for the WITS table / feed."""
    try:
        if ch_id == "0101":
            return str(int(val))
        fval = float(val)
        if math.isnan(fval) or math.isinf(fval):
            return "0.00"
        return f"{fval:.2f}"
    except (TypeError, ValueError):
        return "—"


# Per-channel enable: ch_id -> True/False. Missing key = enabled (default True).
channel_enabled = {ch: True for ch in wits_channels}
# Store formulas for custom channels (user-added); built-in channels have no entry
channel_formulas = {}


def _wits_well_section(md: float) -> str:
    """Trajectory section at MD (matches generic program in rig_loop)."""
    md = max(0.0, float(md))
    if md <= 7000.0:
        return "vertical"
    if md <= 8000.0:
        return "build"
    if md <= 15000.0:
        return "lateral"
    if md <= 15000.0 + uturn_interval_ft:
        return "uturn"
    return "lateral_post"


def _gamma_baseline_at_md(md: float) -> float:
    """Formation-driven gamma baseline vs measured depth."""
    md = max(0.0, float(md))
    api = 72.0
    for bed_md, bed_api in _GAMMA_FORMATION_BEDS:
        if md >= bed_md:
            api = bed_api
    section = _wits_well_section(md)
    if section == "build":
        api += 8.0
    elif section in ("lateral", "lateral_post"):
        api += 12.0 + 0.0012 * max(0.0, md - 8000.0)
    elif section == "uturn":
        api += 6.0
    return _clamp(api, 45.0, 200.0)


def _tool_temp_target_at_md(md: float, active_drilling: bool) -> float:
    """Geothermal + circulating heat model (deg F)."""
    md = max(0.0, float(md))
    base = 155.0 + (md / 100.0) * 1.35
    if active_drilling:
        base += 12.0 + (INC / 90.0) * 8.0
    return _clamp(base, 145.0, 310.0)


def _apply_wits_depth_profiles(md: float, active_drilling: bool) -> None:
    """
    Depth-aware targets for template channels through the full well.
    Called each rig tick before correlated drilling params.
    """
    global gamma_baseline_api, wits_depth_gamma_target, wits_depth_hook_bias_klbf
    global wits_depth_gas_bias, wits_depth_mw_bias_ppg, wits_depth_spp_bias_psi
    global SURVEY_TOOL_TEMP, SURVEY_QUAL_DIP
    md = max(0.0, float(md))
    section = _wits_well_section(md)
    tgt_gamma = _gamma_baseline_at_md(md)
    wits_depth_gamma_target = tgt_gamma
    gamma_baseline_api += (tgt_gamma - gamma_baseline_api) * (0.08 if quick_mode else 0.04)

    if section in ("lateral", "lateral_post", "uturn"):
        wits_depth_hook_bias_klbf = 8.0 + 0.00035 * md + (INC / 90.0) * 14.0
        wits_depth_spp_bias_psi = 180.0 + (INC / 90.0) * 220.0
        wits_depth_mw_bias_ppg = 0.04 + 0.000002 * md
        wits_depth_gas_bias = 0.35 + 0.00015 * max(0.0, md - 12000.0)
    elif section == "build":
        wits_depth_hook_bias_klbf = 2.0 + 0.0001 * md
        wits_depth_spp_bias_psi = 60.0
        wits_depth_mw_bias_ppg = 0.02
        wits_depth_gas_bias = 0.15
    else:
        wits_depth_hook_bias_klbf = 0.0
        wits_depth_spp_bias_psi = 0.0
        wits_depth_mw_bias_ppg = 0.0
        wits_depth_gas_bias = 0.08

    temp_tgt = _tool_temp_target_at_md(md, active_drilling)
    SURVEY_TOOL_TEMP += (temp_tgt - SURVEY_TOOL_TEMP) * (0.15 if active_drilling else 0.04)

    dip_tgt = 59.0 + 0.00008 * md
    if section in ("lateral", "lateral_post"):
        dip_tgt += 0.35
    SURVEY_QUAL_DIP += (dip_tgt - SURVEY_QUAL_DIP) * 0.02
    SURVEY_QUAL_DIP = _clamp(SURVEY_QUAL_DIP, 57.5, 61.0)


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
    if not _channel_enabled(ch):
        return False
    if ch in WITS_SIX_AXIS_CHANNELS and wits_survey_data_mode != "6axis":
        return False
    return True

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


def _draw_survey_qualifiers(prev_btotal: float | None = None, prev_atotal: float | None = None):
    """Survey qualifier generator with strict A/B-total bounds for realistic WITS QA ranges."""
    b = SURVEY_BTOTAL_BASE_NT + random.uniform(-220.0, 220.0)
    if prev_btotal is not None:
        b = _clamp(
            b,
            float(prev_btotal) - SURVEY_BTOTAL_MAX_STEP_NT,
            float(prev_btotal) + SURVEY_BTOTAL_MAX_STEP_NT,
        )
    b = _clamp(
        b,
        SURVEY_BTOTAL_BASE_NT - SURVEY_BTOTAL_MAX_SPREAD_NT,
        SURVEY_BTOTAL_BASE_NT + SURVEY_BTOTAL_MAX_SPREAD_NT,
    )
    a = 1.0 + random.uniform(-0.0015, 0.0015)
    if prev_atotal is not None:
        a = _clamp(a, float(prev_atotal) - SURVEY_ATOTAL_MAX_STEP, float(prev_atotal) + SURVEY_ATOTAL_MAX_STEP)
    a = _clamp(a, SURVEY_ATOTAL_MIN, SURVEY_ATOTAL_MAX)
    d = 59.0 + random.uniform(-0.5, 0.5)
    return b, a, d


def _normalize_angle_deg(angle):
    return angle % 360.0


def _approach_angle_deg(current, target, max_step):
    """Move current angle toward target by up to max_step, shortest path."""
    diff = ((target - current + 180.0) % 360.0) - 180.0
    if abs(diff) <= max_step:
        return _normalize_angle_deg(target)
    return _normalize_angle_deg(current + (max_step if diff > 0 else -max_step))


def _smoothstep01(t):
    """Hermite ease 0→1 for t in [0,1]."""
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def _dir_vec_from_inc_az(inc_deg, az_deg):
    inc = math.radians(float(inc_deg))
    az = math.radians(float(az_deg))
    si = math.sin(inc)
    return (si * math.cos(az), si * math.sin(az), math.cos(inc))


def _inc_az_from_dir(x, y, z):
    z = max(-1.0, min(1.0, float(z)))
    inc = math.degrees(math.acos(z))
    az = math.degrees(math.atan2(float(y), float(x))) % 360.0
    return inc, az


def _slerp_unit_vectors(v0, v1, t):
    """SLERP between unit direction vectors (minimum-curvature-style tangents)."""
    x0, y0, z0 = v0
    x1, y1, z1 = v1
    dot = x0 * x1 + y0 * y1 + z0 * z1
    dot = max(-1.0, min(1.0, dot))
    if dot > 0.999999:
        x = x0 * (1.0 - t) + x1 * t
        y = y0 * (1.0 - t) + y1 * t
        z = z0 * (1.0 - t) + z1 * t
        n = math.sqrt(x * x + y * y + z * z) or 1.0
        return (x / n, y / n, z / n)
    omega = math.acos(dot)
    so = math.sin(omega)
    if so < 1e-9:
        return v0
    a = math.sin((1.0 - t) * omega) / so
    b = math.sin(t * omega) / so
    return (a * x0 + b * x1, a * y0 + b * y1, a * z0 + b * z1)


def edm_plan_targets_at_md(md: float, stations: list) -> tuple[float, float]:
    """Interpolate Inc/Az along survey stations using SLERP (MC-style tangents)."""
    md = max(0.0, float(md))
    if not stations:
        return 8.0, 90.0
    if md <= stations[0]["md"]:
        return float(stations[0]["inc"]), float(stations[0]["az"])
    if md >= stations[-1]["md"]:
        return float(stations[-1]["inc"]), float(stations[-1]["az"])
    for i in range(len(stations) - 1):
        m0, m1 = stations[i]["md"], stations[i + 1]["md"]
        if m0 <= md <= m1 and m1 > m0:
            tf = (md - m0) / (m1 - m0)
            v0 = _dir_vec_from_inc_az(stations[i]["inc"], stations[i]["az"])
            v1 = _dir_vec_from_inc_az(stations[i + 1]["inc"], stations[i + 1]["az"])
            x, y, z = _slerp_unit_vectors(v0, v1, tf)
            return _inc_az_from_dir(x, y, z)
    return float(stations[-1]["inc"]), float(stations[-1]["az"])


def extract_edm_trajectory_plan(data: dict) -> dict | None:
    """Build sorted MD stations from EDM survey merge (best wellbore by station count)."""
    rows = build_edm_survey_table(data)
    if not rows:
        return None
    by_wb: dict[str, list] = defaultdict(list)
    for r in rows:
        wb = str(r.get("wellbore_id") or r.get("wellbore_uid") or "")
        md, inc, az = r.get("MD"), r.get("Inc"), r.get("Az")
        if md is None or inc is None or az is None:
            continue
        try:
            by_wb[wb].append({"md": float(md), "inc": float(inc), "az": float(az)})
        except (TypeError, ValueError):
            continue
    if not by_wb:
        return None
    main_wb = max(by_wb.keys(), key=lambda w: len(by_wb[w]))
    stations = by_wb[main_wb]
    stations.sort(key=lambda s: s["md"])
    dedup: list = []
    for s in stations:
        if dedup and abs(s["md"] - dedup[-1]["md"]) < 1e-4:
            dedup[-1] = s
        else:
            dedup.append(s)
    if len(dedup) < 2:
        return None
    # spacing sanity (optional soft check)
    for i in range(1, len(dedup)):
        if dedup[i]["md"] < dedup[i - 1]["md"]:
            dedup.sort(key=lambda s: s["md"])
            break
    return {"wellbore_id": main_wb, "stations": dedup, "source": "edm_survey"}


def set_edm_trajectory_plan_from_data(data: dict) -> bool:
    """Store EDM-derived stations for steering targets; returns True if a plan was installed."""
    global edm_trajectory_plan
    plan = extract_edm_trajectory_plan(data)
    with edm_trajectory_plan_lock:
        edm_trajectory_plan = plan
    return plan is not None


def clear_edm_trajectory_plan() -> None:
    global edm_trajectory_plan
    with edm_trajectory_plan_lock:
        edm_trajectory_plan = None


def _generic_depth_program_targets(md):
    """Built-in directional program by MD: hold, build, tangent, U-turn, post-turn hold."""
    md = max(0.0, md)
    base_az = 90.0
    turn_target_az = _normalize_angle_deg(base_az + 180.0)
    mid_az = _normalize_angle_deg(base_az + 90.0)  # apex heading after first 90°
    if md <= 7000.0:
        frac = md / 7000.0
        inc_target = 8.0 + 10.0 * frac
        az_target = base_az
    elif md <= 8000.0:
        t = (md - 7000.0) / 1000.0
        inc_target = 20.0 + 70.0 * _smoothstep01(t)
        az_target = base_az
    elif md <= 15000.0:
        inc_target = 90.0
        az_target = base_az
    elif md <= 15000.0 + uturn_interval_ft:
        d = md - 15000.0
        inc_target = 90.0
        if d < uturn_first_leg_ft:
            frac = _smoothstep01(d / uturn_first_leg_ft)
            az_target = _normalize_angle_deg(base_az + 90.0 * frac)
        elif d < uturn_first_leg_ft + uturn_apex_ft:
            az_target = mid_az
        else:
            d2 = d - uturn_first_leg_ft - uturn_apex_ft
            frac = _smoothstep01(d2 / uturn_second_leg_ft)
            az_target = _normalize_angle_deg(mid_az + 90.0 * frac)
    else:
        inc_target = 90.0
        az_target = turn_target_az
    return inc_target, az_target


def _depth_program_targets(md):
    """Survey targets at MD: EDM planned stations (SLERP) when enabled and loaded; else generic built-in."""
    md = max(0.0, float(md))
    with edm_trajectory_plan_lock:
        use_edm = wits_use_edm_trajectory
        plan = edm_trajectory_plan
    if use_edm and plan and isinstance(plan.get("stations"), list):
        st = plan["stations"]
        if len(st) >= 2:
            return edm_plan_targets_at_md(md, st)
    return _generic_depth_program_targets(md)


def extract_edm_definitive_plan(data: dict) -> dict | None:
    """
    Build an MD/Inc/Az plan from definitive survey stations (offset north/east + tvd).
    """
    trajectories = build_edm_3d_trajectories(data)
    if not trajectories:
        return None
    _wellbore_id, _well_name, xyz = max(trajectories, key=lambda row: len(row[2]) if row and len(row) > 2 else 0)
    if len(xyz) < 2:
        return None
    stations = [{"md": 0.0, "inc": 8.0, "az": 90.0}]
    cum_md = 0.0
    for i in range(1, len(xyz)):
        x0, y0, z0 = xyz[i - 1]
        x1, y1, z1 = xyz[i]
        dx = float(x1) - float(x0)
        dy = float(y1) - float(y0)
        dz = float(z1) - float(z0)
        seg_md = math.sqrt(dx * dx + dy * dy + dz * dz)
        if seg_md <= 1e-6:
            continue
        cum_md += seg_md
        nx = dx / seg_md
        ny = dy / seg_md
        nz = -dz / seg_md  # Z is -TVD in plot helper
        inc, az = _inc_az_from_dir(nx, ny, nz)
        stations.append({"md": cum_md, "inc": float(inc), "az": float(az)})
    if len(stations) < 2:
        return None
    return {"wellbore_id": _wellbore_id, "stations": stations, "source": "edm_definitive"}


def extract_edm_position_plan(data: dict) -> dict | None:
    """MD-indexed plan positions (North/East/TVD) for lateral deviation envelope."""
    rows = build_edm_survey_table(data)
    traj_plan = extract_edm_trajectory_plan(data)
    main_wb = str(traj_plan.get("wellbore_id") or "") if traj_plan else ""

    by_wb: dict[str, list] = defaultdict(list)
    for r in rows:
        md = r.get("MD")
        north = r.get("North")
        east = r.get("East")
        if md is None or north is None or east is None:
            continue
        try:
            wb = str(r.get("wellbore_id") or r.get("wellbore_uid") or "")
            by_wb[wb].append(
                {
                    "md": float(md),
                    "ns": float(north),
                    "ew": float(east),
                    "tvd": float(r.get("TVD") or 0.0),
                    "inc": float(r["Inc"]) if r.get("Inc") is not None else None,
                    "az": float(r["Az"]) if r.get("Az") is not None else None,
                }
            )
        except (TypeError, ValueError):
            continue

    pick_wb = main_wb if main_wb in by_wb and len(by_wb[main_wb]) >= 2 else ""
    if not pick_wb and by_wb:
        pick_wb = max(by_wb.keys(), key=lambda w: len(by_wb[w]))
    if pick_wb and len(by_wb.get(pick_wb) or []) >= 2:
        stations = sorted(by_wb[pick_wb], key=lambda s: s["md"])
        dedup: list = []
        for s in stations:
            if dedup and abs(s["md"] - dedup[-1]["md"]) < 1e-4:
                dedup[-1] = s
            else:
                dedup.append(s)
        if len(dedup) >= 2:
            return {"wellbore_id": pick_wb, "stations": dedup, "source": "edm_survey_position"}

    trajectories = build_edm_3d_trajectories(data)
    if not trajectories:
        return None
    _wellbore_id, _well_name, xyz = max(trajectories, key=lambda row: len(row[2]) if row and len(row) > 2 else 0)
    if len(xyz) < 2:
        return None
    stations = [{"md": 0.0, "ns": float(xyz[0][1]), "ew": float(xyz[0][0]), "tvd": -float(xyz[0][2]), "inc": 8.0, "az": 90.0}]
    cum_md = 0.0
    for i in range(1, len(xyz)):
        x0, y0, z0 = xyz[i - 1]
        x1, y1, z1 = xyz[i]
        dx = float(x1) - float(x0)
        dy = float(y1) - float(y0)
        dz = float(z1) - float(z0)
        seg_md = math.sqrt(dx * dx + dy * dy + dz * dz)
        if seg_md <= 1e-6:
            continue
        cum_md += seg_md
        nx = dx / seg_md
        ny = dy / seg_md
        nz = -dz / seg_md
        inc, az = _inc_az_from_dir(nx, ny, nz)
        stations.append(
            {
                "md": cum_md,
                "ns": float(y1),
                "ew": float(x1),
                "tvd": -float(z1),
                "inc": float(inc),
                "az": float(az),
            }
        )
    if len(stations) < 2:
        return None
    return {"wellbore_id": _wellbore_id, "stations": stations, "source": "edm_definitive_position"}


def edm_plan_position_at_md(md: float, stations: list) -> tuple[float, float, float, float, float]:
    """Interpolate plan NS/EW/TVD at MD; Inc/Az from EDM SLERP on same stations."""
    md = max(0.0, float(md))
    if not stations:
        return 0.0, 0.0, 0.0, 8.0, 90.0
    if md <= stations[0]["md"]:
        s = stations[0]
        inc = float(s.get("inc") or 8.0)
        az = float(s.get("az") or 90.0)
        return float(s["ns"]), float(s["ew"]), float(s.get("tvd") or 0.0), inc, az
    if md >= stations[-1]["md"]:
        s = stations[-1]
        inc = float(s.get("inc") or 8.0)
        az = float(s.get("az") or 90.0)
        return float(s["ns"]), float(s["ew"]), float(s.get("tvd") or 0.0), inc, az
    for i in range(len(stations) - 1):
        m0, m1 = stations[i]["md"], stations[i + 1]["md"]
        if m0 <= md <= m1 and m1 > m0:
            tf = (md - m0) / (m1 - m0)
            s0, s1 = stations[i], stations[i + 1]
            ns = float(s0["ns"]) + tf * (float(s1["ns"]) - float(s0["ns"]))
            ew = float(s0["ew"]) + tf * (float(s1["ew"]) - float(s0["ew"]))
            tvd0 = float(s0.get("tvd") or 0.0)
            tvd1 = float(s1.get("tvd") or 0.0)
            tvd = tvd0 + tf * (tvd1 - tvd0)
            att_stations = [
                {"md": float(s["md"]), "inc": float(s.get("inc") or 8.0), "az": float(s.get("az") or 90.0)}
                for s in stations
            ]
            inc, az = edm_plan_targets_at_md(md, att_stations)
            return ns, ew, tvd, inc, az
    s = stations[-1]
    inc = float(s.get("inc") or 8.0)
    az = float(s.get("az") or 90.0)
    return float(s["ns"]), float(s["ew"]), float(s.get("tvd") or 0.0), inc, az


def edm_lateral_offset_ft(actual_ns: float, actual_ew: float, plan_ns: float, plan_ew: float) -> float:
    return math.hypot(float(actual_ns) - float(plan_ns), float(actual_ew) - float(plan_ew))


def _clamp_lateral_offset(ns_off: float, ew_off: float, max_ft: float) -> tuple[float, float]:
    dist = math.hypot(ns_off, ew_off)
    if dist > max_ft and dist > 0.0:
        scale = max_ft / dist
        return ns_off * scale, ew_off * scale
    return ns_off, ew_off


def _session_has_position_plan(session: WellSession) -> bool:
    plan = session.edm_position_plan
    return bool(plan and isinstance(plan.get("stations"), list) and len(plan.get("stations") or []) >= 2)


def _plan_following_attitude(session: WellSession, md: float, *, continuous_noise: bool = True) -> tuple[float, float]:
    p_inc, p_az = _depth_program_targets_for_session(session, md)
    if continuous_noise:
        p_inc += random.uniform(-EDM_CONTINUOUS_INC_AZ_NOISE_DEG, EDM_CONTINUOUS_INC_AZ_NOISE_DEG)
        p_az += random.uniform(-EDM_CONTINUOUS_INC_AZ_NOISE_DEG, EDM_CONTINUOUS_INC_AZ_NOISE_DEG)
    return _clamp(p_inc, 0.0, 90.0), _normalize_angle_deg(p_az)


def _survey_noise_for_lateral_offset(lateral_ft: float) -> tuple[float, float]:
    frac = _clamp(lateral_ft / max(float(EDM_MAX_LATERAL_DEVIATION_FT), 1.0), 0.0, 1.0)
    inc_n = EDM_SURVEY_INC_AZ_NOISE_BASE_DEG + 0.08 * frac
    az_n = EDM_SURVEY_INC_AZ_NOISE_BASE_DEG + 0.12 * frac
    return inc_n, az_n


def _capture_survey_from_edm_session(session: WellSession) -> None:
    """Survey inc/az follow plan; position uses plan + lateral offset."""
    md = float(session.md)
    p_inc, p_az = _depth_program_targets_for_session(session, md)
    lateral_ft = 0.0
    if _session_has_position_plan(session):
        stations = session.edm_position_plan["stations"]
        p_ns, p_ew, p_tvd, _, _ = edm_plan_position_at_md(md, stations)
        if session.plan_tracking_mode == "deviation":
            lateral_ft = edm_lateral_offset_ft(session.ns, session.ew, p_ns, p_ew)
            session.survey_ns = session.ns
            session.survey_ew = session.ew
        else:
            session.survey_ns = p_ns
            session.survey_ew = p_ew
        session.survey_tvd = p_tvd + random.uniform(-0.3, 0.3)
    else:
        session.survey_tvd = session.tvd
        session.survey_ns = session.ns
        session.survey_ew = session.ew

    inc_n, az_n = _survey_noise_for_lateral_offset(lateral_ft)
    session.survey_inc = _clamp(p_inc + random.uniform(-inc_n, inc_n), 0.0, 90.0)
    session.survey_az = _normalize_angle_deg(p_az + random.uniform(-az_n, az_n))


def _apply_edm_plan_tracking_step(session: WellSession, delta_md: float) -> None:
    """Plan-following inc/az; lateral-only NS/EW deviation when mode is deviation."""
    session.inc, session.az = _plan_following_attitude(session, session.md)

    if not _session_has_position_plan(session):
        if delta_md > 0.0:
            _calc_survey_for_session(session, delta_md)
        return

    stations = session.edm_position_plan["stations"]
    p_ns, p_ew, p_tvd, _, _ = edm_plan_position_at_md(session.md, stations)
    max_dev = float(EDM_MAX_LATERAL_DEVIATION_FT)

    if session.plan_tracking_mode == "exact":
        session.deviation_ns_ft = 0.0
        session.deviation_ew_ft = 0.0
        session.ns = p_ns
        session.ew = p_ew
        session.tvd = p_tvd + random.uniform(-0.3, 0.3)
        return

    step_scale = max(0.0, float(delta_md)) * EDM_LATERAL_DRIFT_FT_PER_MD
    if step_scale <= 0.0:
        step_scale = 0.008
    session.deviation_ns_ft += random.gauss(0.0, step_scale) - session.deviation_ns_ft * EDM_LATERAL_REVERSION
    session.deviation_ew_ft += random.gauss(0.0, step_scale) - session.deviation_ew_ft * EDM_LATERAL_REVERSION
    session.deviation_ns_ft, session.deviation_ew_ft = _clamp_lateral_offset(
        session.deviation_ns_ft,
        session.deviation_ew_ft,
        max_dev,
    )
    session.ns = p_ns + session.deviation_ns_ft
    session.ew = p_ew + session.deviation_ew_ft
    session.tvd = p_tvd + random.uniform(-0.5, 0.5)


def _initialize_session_from_edm_plan(session: WellSession) -> None:
    """Snap session to EDM plan at current/clamped MD; seed lateral offset for deviation mode."""
    if not _session_has_active_edm_plan(session) and not _session_has_position_plan(session):
        return

    stations_pos = (session.edm_position_plan or {}).get("stations") or []
    md_min = float(stations_pos[0]["md"]) if stations_pos else 0.0
    md_max = float(stations_pos[-1]["md"]) if stations_pos else max(float(session.md), md_min)
    session.md = _clamp(float(session.md), md_min, md_max)
    session.bit = session.md

    session.inc, session.az = _plan_following_attitude(session, session.md, continuous_noise=False)

    if _session_has_position_plan(session):
        p_ns, p_ew, p_tvd, _, _ = edm_plan_position_at_md(session.md, stations_pos)
        if session.plan_tracking_mode == "deviation":
            angle = random.uniform(0.0, 2.0 * math.pi)
            seed_r = random.uniform(0.0, EDM_LATERAL_SEED_MAX_FT)
            session.deviation_ns_ft = math.cos(angle) * seed_r
            session.deviation_ew_ft = math.sin(angle) * seed_r
            session.deviation_ns_ft, session.deviation_ew_ft = _clamp_lateral_offset(
                session.deviation_ns_ft,
                session.deviation_ew_ft,
                float(EDM_MAX_LATERAL_DEVIATION_FT),
            )
            session.ns = p_ns + session.deviation_ns_ft
            session.ew = p_ew + session.deviation_ew_ft
        else:
            session.deviation_ns_ft = 0.0
            session.deviation_ew_ft = 0.0
            session.ns = p_ns
            session.ew = p_ew
        session.tvd = p_tvd
    else:
        session.deviation_ns_ft = 0.0
        session.deviation_ew_ft = 0.0

    _capture_survey_from_edm_session(session)


def _session_lateral_off_plan_ft(session: WellSession) -> float | None:
    if session.plan_tracking_mode != "deviation" or not _session_has_position_plan(session):
        return None
    stations = session.edm_position_plan["stations"]
    p_ns, p_ew, _, _, _ = edm_plan_position_at_md(session.md, stations)
    return edm_lateral_offset_ft(session.ns, session.ew, p_ns, p_ew)


def format_well_session_status(session: WellSession) -> str:
    base = (
        f"{session.name}: port {session.tcp_port} | EDM {session.edm_status} | "
        f"source {session.trajectory_source} | mode {session.plan_tracking_mode}"
    )
    lateral = _session_lateral_off_plan_ft(session)
    if lateral is not None:
        base += f" | Lateral off-plan {lateral:.1f}/{EDM_MAX_LATERAL_DEVIATION_FT:.0f} ft"
    return base


def apply_edm_data_to_well_session(session: WellSession, data: dict, file_path: str = "") -> bool:
    """Load trajectory + position plans onto a well session; enable deviation mode when valid."""
    survey_plan = extract_edm_trajectory_plan(data)
    definitive_plan = extract_edm_definitive_plan(data)
    position_plan = extract_edm_position_plan(data)
    sensor_calibration = extract_edm_6axis_calibration(data)
    if survey_plan is None and definitive_plan is None:
        session.edm_status = "Loaded, but no trajectory stations found"
        return False

    if file_path:
        session.edm_file_path = file_path
    session.edm_survey_plan = survey_plan
    session.edm_definitive_plan = definitive_plan
    session.edm_position_plan = position_plan
    session.edm_sensor_calibration = sensor_calibration
    session.edm_status = "Loaded"
    session.plan_tracking_mode = "deviation"
    _initialize_session_from_edm_plan(session)
    set_edm_trajectory_plan_from_data(data)
    return True


def _edm_identity_6axis_calibration() -> dict:
    ident = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    zeros = (0.0, 0.0, 0.0)
    return {
        "gravity_matrix": ident,
        "mag_matrix": ident,
        "gravity_bias": zeros,
        "mag_bias": zeros,
        "source": "identity",
    }


def _parse_3x3_from_row(row: dict, key_prefixes: tuple[str, ...]) -> tuple[tuple[float, ...], ...] | None:
    axis_keys = (
        ("xx", "xy", "xz"),
        ("yx", "yy", "yz"),
        ("zx", "zy", "zz"),
    )
    for pref in key_prefixes:
        vals: list[list[float]] = []
        ok = True
        for row_keys in axis_keys:
            cur: list[float] = []
            for suffix in row_keys:
                v = _edm_float(row, f"{pref}{suffix}", default=None)
                if v is None:
                    ok = False
                    break
                cur.append(float(v))
            if not ok:
                break
            vals.append(cur)
        if ok and len(vals) == 3:
            return (tuple(vals[0]), tuple(vals[1]), tuple(vals[2]))
    return None


def _parse_axis_triplet_from_row(row: dict, key_prefixes: tuple[str, ...]) -> tuple[float, float, float] | None:
    for pref in key_prefixes:
        x = _edm_float(row, f"{pref}x", default=None)
        y = _edm_float(row, f"{pref}y", default=None)
        z = _edm_float(row, f"{pref}z", default=None)
        if x is not None and y is not None and z is not None:
            return (float(x), float(y), float(z))
    return None


def extract_edm_6axis_calibration(data: dict) -> dict:
    """
    Optional EDM tool metadata ingest for 6-axis correction.
    Falls back to identity matrix so standard survey behavior is unchanged.
    """
    fallback = _edm_identity_6axis_calibration()
    if not isinstance(data, dict):
        return fallback
    candidate_tags = ["CD_SURVEY_TOOL", "DP_TOOL_TERM", "MD_SURVEY_MEASUREMENT", "MD_SURVEY_STATION"]
    rows: list[dict] = []
    for tag in candidate_tags:
        items = data.get(tag)
        if isinstance(items, list):
            rows.extend([r for r in items if isinstance(r, dict)])
    if not rows:
        return fallback

    gravity_matrix = None
    mag_matrix = None
    gravity_bias = None
    mag_bias = None
    source_tag = None

    for row in rows:
        kblob = " ".join(str(k).lower() for k in row.keys())
        if not any(h in kblob for h in ("iswca", "iscwsa", "sensor", "matrix", "calib", "transform", "align")):
            continue

        gmat = _parse_3x3_from_row(
            row,
            (
                "iswca_g_",
                "iscwsa_g_",
                "gravity_",
                "grav_",
                "accel_",
                "g_",
                "sensor_g_",
                "matrix_g_",
                "rot_g_",
            ),
        )
        if gmat is None:
            gmat = _parse_3x3_from_row(row, ("iswca_", "iscwsa_", "matrix_", "rot_", "transform_"))
        mmat = _parse_3x3_from_row(
            row,
            (
                "iswca_b_",
                "iscwsa_b_",
                "mag_",
                "magnetic_",
                "sensor_b_",
                "matrix_b_",
                "rot_b_",
                "b_",
            ),
        )
        if mmat is None:
            mmat = _parse_3x3_from_row(row, ("iswca_", "iscwsa_", "matrix_", "rot_", "transform_"))

        gbias = _parse_axis_triplet_from_row(
            row,
            (
                "iswca_g_bias_",
                "iscwsa_g_bias_",
                "gravity_bias_",
                "grav_bias_",
                "accel_bias_",
                "g_bias_",
                "sensor_g_bias_",
            ),
        )
        mbias = _parse_axis_triplet_from_row(
            row,
            (
                "iswca_b_bias_",
                "iscwsa_b_bias_",
                "mag_bias_",
                "magnetic_bias_",
                "b_bias_",
                "sensor_b_bias_",
            ),
        )

        if gravity_matrix is None and gmat is not None:
            gravity_matrix = gmat
            source_tag = source_tag or str(row.get("survey_tool_id") or row.get("tool_name") or "edm_tool_meta")
        if mag_matrix is None and mmat is not None:
            mag_matrix = mmat
            source_tag = source_tag or str(row.get("survey_tool_id") or row.get("tool_name") or "edm_tool_meta")
        if gravity_bias is None and gbias is not None:
            gravity_bias = gbias
        if mag_bias is None and mbias is not None:
            mag_bias = mbias

    if gravity_matrix is None and mag_matrix is None and gravity_bias is None and mag_bias is None:
        return fallback

    return {
        "gravity_matrix": gravity_matrix or fallback["gravity_matrix"],
        "mag_matrix": mag_matrix or gravity_matrix or fallback["mag_matrix"],
        "gravity_bias": gravity_bias or fallback["gravity_bias"],
        "mag_bias": mag_bias or fallback["mag_bias"],
        "source": source_tag or "edm_tool_meta",
    }


def _apply_3x3(matrix: tuple[tuple[float, ...], ...], vector: tuple[float, float, float]) -> tuple[float, float, float]:
    x, y, z = vector
    m = matrix
    return (
        m[0][0] * x + m[0][1] * y + m[0][2] * z,
        m[1][0] * x + m[1][1] * y + m[1][2] * z,
        m[2][0] * x + m[2][1] * y + m[2][2] * z,
    )


def _session_6axis_vectors(
    session: WellSession,
    inc_deg: float | None = None,
    az_deg: float | None = None,
    btotal_nt: float | None = None,
) -> tuple[float, float, float, float, float, float]:
    inc = float(session.inc if inc_deg is None else inc_deg)
    az = float(session.az if az_deg is None else az_deg)
    btotal = float(session.survey_btotal_nt if btotal_nt is None else btotal_nt)
    inc_rad = math.radians(inc)
    az_rad = math.radians(az)
    gx_raw = math.sin(inc_rad) * math.cos(az_rad)
    gy_raw = math.sin(inc_rad) * math.sin(az_rad)
    gz_raw = math.cos(inc_rad)
    b_uT = btotal / 1000.0
    bx_raw = b_uT * gx_raw
    by_raw = b_uT * gy_raw
    bz_raw = b_uT * gz_raw

    cal = session.edm_sensor_calibration or _edm_identity_6axis_calibration()
    g_bias = cal.get("gravity_bias") or (0.0, 0.0, 0.0)
    b_bias = cal.get("mag_bias") or (0.0, 0.0, 0.0)
    g_mat = cal.get("gravity_matrix") or _edm_identity_6axis_calibration()["gravity_matrix"]
    b_mat = cal.get("mag_matrix") or _edm_identity_6axis_calibration()["mag_matrix"]

    g_corr = _apply_3x3(g_mat, (gx_raw + float(g_bias[0]), gy_raw + float(g_bias[1]), gz_raw + float(g_bias[2])))
    b_corr = _apply_3x3(b_mat, (bx_raw + float(b_bias[0]), by_raw + float(b_bias[1]), bz_raw + float(b_bias[2])))
    return g_corr[0], g_corr[1], g_corr[2], b_corr[0], b_corr[1], b_corr[2]


def _depth_program_targets_for_session(session: WellSession, md: float) -> tuple[float, float]:
    md = max(0.0, float(md))
    if not wits_use_edm_trajectory:
        return _generic_depth_program_targets(md)
    plan = None
    if session.trajectory_source == "definitive":
        plan = session.edm_definitive_plan or session.edm_survey_plan
    elif session.trajectory_source == "survey":
        plan = session.edm_survey_plan or session.edm_definitive_plan
    if plan and isinstance(plan.get("stations"), list) and len(plan.get("stations") or []) >= 2:
        return edm_plan_targets_at_md(md, plan["stations"])
    return _generic_depth_program_targets(md)


def _session_has_active_edm_plan(session: WellSession) -> bool:
    if not wits_use_edm_trajectory:
        return False
    if session.trajectory_source == "definitive":
        plan = session.edm_definitive_plan or session.edm_survey_plan
    else:
        plan = session.edm_survey_plan or session.edm_definitive_plan
    return bool(plan and isinstance(plan.get("stations"), list) and len(plan.get("stations") or []) >= 2)


def _capture_survey_from_session_live(session: WellSession) -> None:
    if _session_has_active_edm_plan(session):
        _capture_survey_from_edm_session(session)
        return
    session.survey_inc = _clamp(session.inc + random.uniform(-SURVEY_INC_NOISE_MAX_DEG, SURVEY_INC_NOISE_MAX_DEG), 0.0, 90.0)
    session.survey_az = _normalize_angle_deg(session.az + random.uniform(-SURVEY_AZ_NOISE_MAX_DEG, SURVEY_AZ_NOISE_MAX_DEG))
    session.survey_tvd = session.tvd
    session.survey_ns = session.ns
    session.survey_ew = session.ew


def _calc_survey_for_session(session: WellSession, delta_md: float) -> None:
    inc = math.radians(session.inc)
    az = math.radians(session.az)
    session.tvd += delta_md * math.cos(inc)
    session.ns += delta_md * math.sin(inc) * math.cos(az)
    session.ew += delta_md * math.sin(inc) * math.sin(az)


def _update_mwd_pulse_for_session(session: WellSession, active_drilling: bool) -> None:
    dt = sim_tick_seconds()
    if not active_drilling:
        session.pulse_height = MWD_PULSE_LOW_PSI
        session.wits_pulse_accum_s = 0.0
        return
    bps = max(0.05, min(4.0, float(WITS_PULSE_BPS)))
    bit_period = 1.0 / bps
    cycle_s = max(2.0 * bit_period, 4.0)
    session.wits_pulse_accum_s = (session.wits_pulse_accum_s + dt) % cycle_s
    u = session.wits_pulse_accum_s / cycle_s
    if u < 0.12:
        session.pulse_height = MWD_PULSE_LOW_PSI
    elif u < 0.22:
        session.pulse_height = MWD_PULSE_HIGH_PSI
    elif u < 0.28:
        session.pulse_height = MWD_PULSE_LOW_PSI
    else:
        sub_t = session.wits_pulse_accum_s - 0.28 * cycle_s
        slot = int(sub_t / bit_period)
        session.pulse_height = MWD_PULSE_HIGH_PSI if (slot % 2 == 0) else MWD_PULSE_LOW_PSI


def _simulate_correlated_drilling_params_for_session(
    session: WellSession,
    active_drilling: bool,
    md_delta: float,
) -> None:
    if not active_drilling:
        session.rop = 0.0
        session.wob = 0.0
        session.table_rpm = 0.0
        session.bit_rpm = 0.0
        session.flow_in = _clamp(session.flow_in + random.uniform(-8.0, 6.0), 300.0, 500.0)
        session.flow_out = _clamp(session.flow_in - random.uniform(3.0, 11.0), 280.0, 490.0)
        session.hook_load = 181.0 + random.uniform(-1.2, 1.2)
        return
    # Depth-aware trend for a richer test signal across wells.
    trend = _clamp(session.md / max(1.0, td_depth), 0.0, 1.0)
    if slow_mode and not quick_mode:
        # In Real Well Mode, ROP reflects actual drilled footage/time (ft/hr).
        actual_rop = (max(0.0, float(md_delta)) / max(1e-6, sim_tick_seconds())) * 3600.0
        session.rop = _clamp(actual_rop, 0.0, 200.0)
    else:
        session.rop = _clamp(55.0 - 25.0 * trend + random.uniform(-7.0, 7.0), 8.0, 85.0)
    session.torque = _clamp(6.0 + 7.0 * trend + random.uniform(-1.0, 1.0), 2.0, 18.0)
    session.standpipe_pressure = _clamp(2600.0 + 850.0 * trend + random.uniform(-120.0, 120.0), 1800.0, 4200.0)
    session.pump_strokes = _clamp(62.0 + random.uniform(-3.0, 3.0), 45.0, 85.0)
    session.table_rpm = _clamp(125.0 + random.uniform(-22.0, 22.0), 60.0, 220.0)
    session.bit_rpm = _clamp(session.table_rpm + random.uniform(-8.0, 8.0), 45.0, 230.0)
    session.wob = _clamp(20.0 + 10.0 * (1.0 - trend) + random.uniform(-2.5, 2.5), 8.0, 35.0)
    session.hook_load = _clamp(182.0 - session.wob + random.uniform(-2.0, 2.0), 130.0, 230.0)
    session.flow_in = _clamp(500.0 + random.uniform(-20.0, 20.0), 430.0, 560.0)
    session.flow_out = _clamp(session.flow_in - random.uniform(2.0, 8.0), 410.0, 555.0)
    session.mud_weight_in = _clamp(10.4 + 0.5 * trend + random.uniform(-0.05, 0.05), 9.5, 13.5)
    session.mud_weight_out = _clamp(session.mud_weight_in + random.uniform(-0.07, 0.12), 9.5, 14.0)
    session.gamma = _clamp(75.0 + 55.0 * trend + random.uniform(-9.0, 9.0), 15.0, 220.0)
    session.gas = _clamp(3.0 + 40.0 * max(0.0, trend - 0.55) + random.uniform(-2.0, 2.0), 0.0, 120.0)
    session.pit_gain = _clamp(random.uniform(-0.25, 0.4), -2.0, 4.0)
    session.survey_tool_temp = _tool_temp_target_at_md(session.md, True) + random.uniform(-4.0, 4.0)


def _session_value_for_wits_id(session: WellSession, wid: int):
    gx, gy, gz, bx, by, bz = _session_6axis_vectors(session)
    values = {
        1: int(time.time() - session.start_time),
        4: session.md,
        5: session.rop,
        6: session.gas,
        8: session.bit,
        17: session.wits_block_height_display,
        23: session.htf,
        31: session.survey_tool_temp,
        32: session.pump_strokes,
        33: session.rig_state,
        34: session.pulse_height,
        35: session.standpipe_pressure,
        36: session.pump_strokes,
        37: session.pump_strokes,
        44: session.gamma,
        63: session.mtf if session.inc < 6.0 else session.htf,
        65: session.mtf if session.inc < 6.0 else session.tf,
        107: session.survey_inc,
        109: session.survey_az,
        110: session.inc,
        111: session.az,
        115: session.tvd,
        116: session.survey_dip,
        118: session.survey_ew,
        119: session.survey_atotal,
        121: session.survey_btotal_nt,
        124: gx,
        125: gy,
        126: gz,
        127: bx,
        128: by,
        129: bz,
        180: session.survey_ns,
        199: session.mtf,
        201: session.flow_in,
        202: session.flow_out,
        203: session.wob,
        204: session.hook_load,
        205: session.table_rpm,
        206: session.bit_rpm,
        207: session.mud_weight_in,
        208: session.mud_weight_out,
        209: session.pit_volume_total,
        210: session.pit_gain,
    }
    return values.get(int(wid), 0.0)


def build_wits_for_session(session: WellSession, decoded=False, xml=False, witsml=False) -> str:
    def _safe_float(val):
        try:
            if val is None:
                return 0.0
            fval = float(val)
            if math.isnan(fval) or math.isinf(fval):
                return 0.0
            return fval
        except (TypeError, ValueError):
            return 0.0

    def _safe_int(val):
        try:
            if val is None:
                return 0
            return int(float(val))
        except (TypeError, ValueError):
            return 0

    if witsml:
        return build_wits(decoded=decoded, xml=xml, witsml=True)
    cache = session.wits_last_values
    connection_active = bool(session.connection_sequence_active)
    if xml:
        # Keep XML mode available for diagnostics but use session values.
        rows = load_wits_channel_template()
        frame = '<?xml version="1.0" encoding="UTF-8"?>\n<WITS>\n  <Records>\n    <Record ID="00">\n'
        frame += f'      <Item ID="0101">{_safe_int(time.time() - session.start_time)}</Item>\n'
        mdv = wits_value_with_hold(cache, "0104", session.md, connection_active)
        bitv = wits_value_with_hold(cache, "0108", session.bit, connection_active)
        frame += f'      <Item ID="0104">{_safe_float(mdv):.2f}</Item>\n'
        frame += f'      <Item ID="0108">{_safe_float(bitv):.2f}</Item>\n'
        frame += '    </Record>\n    <Record ID="02">\n'
        for row in rows:
            wid = int(row.get("witsId"))
            rid = str(row.get("recordId") or "").strip() or wits_record_id(wid)
            if rid in ("0101", "0104", "0108"):
                continue
            if not _session_channel_enabled(rid, session):
                continue
            val = _session_value_for_wits_id(session, wid)
            hval = wits_value_with_hold(cache, rid, val, connection_active)
            frame += f'      <Item ID="{rid}">{_safe_float(hval):.2f}</Item>\n'
        frame += "    </Record>\n  </Records>\n</WITS>\n"
        return frame
    if decoded:
        rows = load_wits_channel_template()
        parts = [f"Well: {session.name}", "=" * 50]
        for row in rows:
            wid = int(row.get("witsId"))
            rid = str(row.get("recordId") or "").strip() or wits_record_id(wid)
            if not _session_channel_enabled(rid, session):
                continue
            val = _session_value_for_wits_id(session, wid)
            hval = wits_value_with_hold(cache, rid, val, connection_active)
            parts.append(f"{row.get('name', rid)} = {_safe_float(hval):.2f}")
        return "\n".join(parts) + "\n"
    rows = load_wits_channel_template()
    frame = "&&\r\n00\r\n"
    frame += f"0101,{_safe_int(time.time() - session.start_time)}\r\n"
    mdv = wits_value_with_hold(cache, "0104", session.md, connection_active)
    bitv = wits_value_with_hold(cache, "0108", session.bit, connection_active)
    frame += f"0104,{_safe_float(mdv):.2f}\r\n"
    frame += f"0108,{_safe_float(bitv):.2f}\r\n"
    frame += "02\r\n"
    for row in rows:
        wid = int(row.get("witsId"))
        rid = str(row.get("recordId") or "").strip() or wits_record_id(wid)
        if rid in ("0101", "0104", "0108"):
            continue
        if not _session_channel_enabled(rid, session):
            continue
        val = _session_value_for_wits_id(session, wid)
        hval = wits_value_with_hold(cache, rid, val, connection_active)
        frame += f"{rid},{_safe_float(hval):.2f}\r\n"
    frame += "!!\r\n"
    return frame


def connection_sequence_for_session(session: WellSession) -> None:
    with session.lock:
        session.connection_sequence_active = True
        plan_inc_base, plan_az_base = _depth_program_targets_for_session(session, session.md)
        if wits_use_edm_trajectory:
            survey_inc_base = float(plan_inc_base)
            survey_az_base = float(plan_az_base)
            if session.plan_tracking_mode == "deviation":
                inc_noise_max = 0.35
                az_noise_max = 1.0
            else:
                inc_noise_max = 0.05
                az_noise_max = 0.2
        else:
            survey_inc_base = float(session.inc)
            survey_az_base = float(session.az)
            inc_noise_max = SURVEY_INC_NOISE_MAX_DEG
            az_noise_max = SURVEY_AZ_NOISE_MAX_DEG
        survey_tvd_base = float(session.tvd)
        survey_ns_base = float(session.ns)
        survey_ew_base = float(session.ew)
    step_dt = sim_connection_step_seconds()
    stage_steps = 5
    for i in range(stage_steps):
        frac = max(0.0, 1.0 - (i + 1) / stage_steps)
        with session.lock:
            session.rig_state = 3
            session.rop = 0.0
            session.bit = max(0.0, session.md - 3.0 - (1.2 * (1.0 - frac)))
            session.wits_block_height_display = max(2.0, block_height_start * max(0.05, frac))
            session.pump_strokes = 65.0 * frac
            session.standpipe_pressure = 3500.0 * frac
            session.flow_in = 500.0 * frac
            session.flow_out = max(0.0, session.flow_in - random.uniform(2.0, 8.0))
            session.pulse_height = MWD_PULSE_LOW_PSI
        time.sleep(step_dt)
    time.sleep(sim_connection_hold_seconds())
    for i in range(stage_steps):
        frac = min(1.0, (i + 1) / stage_steps)
        with session.lock:
            session.bit = max(0.0, session.md - 3.0)
            session.wits_block_height_display = max(8.0, block_height_start * 0.25 * frac)
            session.pump_strokes = 65.0 * frac
            session.standpipe_pressure = 3500.0 * frac
            session.flow_in = 500.0 * frac
            session.flow_out = max(0.0, session.flow_in - random.uniform(2.0, 6.0))
            session.pulse_height = MWD_PULSE_LOW_PSI
        time.sleep(step_dt)
    with session.lock:
        session.tf = random.uniform(0, 360)
        session.mtf = random.uniform(0, 360)
        session.htf = random.uniform(0, 360)
        # Capture survey: EDM plan inc/az + lateral position deviation when loaded.
        if _session_has_active_edm_plan(session):
            _capture_survey_from_edm_session(session)
        else:
            session.survey_inc = _clamp(
                survey_inc_base + random.uniform(-inc_noise_max, inc_noise_max),
                0.0,
                90.0,
            )
            session.survey_az = _normalize_angle_deg(
                survey_az_base + random.uniform(-az_noise_max, az_noise_max)
            )
            session.survey_tvd = survey_tvd_base
            session.survey_ns = survey_ns_base
            session.survey_ew = survey_ew_base
        bq, aq, dq = _draw_survey_qualifiers(session.survey_btotal_nt, session.survey_atotal)
        session.survey_btotal_nt = bq
        session.survey_atotal = aq
        session.survey_dip = dq
        session.gas = random.uniform(0.0, 5.0)
        session.rop = random.uniform(35.0, 85.0)
        session.rig_state = 1
        session.pump_strokes = 65.0
        session.standpipe_pressure = 3500.0
        session.flow_in = 500.0
        session.flow_out = 495.0
        session.pulse_height = MWD_PULSE_LOW_PSI
        session.wits_block_height_display = block_height_start
        session.connection_sequence_active = False
        sgx, sgy, sgz, sbx, sby, sbz = _session_6axis_vectors(
            session,
            inc_deg=session.survey_inc,
            az_deg=session.survey_az,
            btotal_nt=session.survey_btotal_nt,
        )
        session.survey_history.append(
            {
                "md": float(session.md),
                "bit": float(session.bit),
                "inc": float(session.survey_inc),
                "az": float(session.survey_az),
                "tvd": float(session.survey_tvd),
                "ns": float(session.survey_ns),
                "ew": float(session.survey_ew),
                "btotal": float(session.survey_btotal_nt),
                "atotal": float(session.survey_atotal),
                "dip": float(session.survey_dip),
                "gx": float(sgx),
                "gy": float(sgy),
                "gz": float(sgz),
                "bx": float(sbx),
                "by": float(sby),
                "bz": float(sbz),
                "sensor_cal_source": str((session.edm_sensor_calibration or {}).get("source") or "identity"),
                "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
        if len(session.survey_history) > 2000:
            session.survey_history = session.survey_history[-2000:]


def rig_loop_for_session(session: WellSession) -> None:
    session.running = True
    while running and server_mode and session.running:
        with session.lock:
            conn_interval_ok = (session.md - session.last_conn_md) >= float(session.survey_interval_target_ft)
            survey_spacing_ok = survey_interval_ok(session.md, session.last_survey_md)
            if conn_interval_ok and survey_spacing_ok:
                need_conn = True
            else:
                need_conn = False
        if need_conn:
            try:
                connection_sequence_for_session(session)
                with session.lock:
                    session.last_conn_md = session.md
                    session.last_survey_md = session.md
                    session.survey_interval_target_ft = next_survey_interval_ft()
            finally:
                with session.lock:
                    session.connection_sequence_active = False
        with session.lock:
            delta = sim_md_delta(session.md)
            if delta > 0.0:
                session.md += delta
                session.bit = session.md
                edm_plan_active = _session_has_active_edm_plan(session)
                if edm_plan_active:
                    _apply_edm_plan_tracking_step(session, delta)
                else:
                    _calc_survey_for_session(session, delta)
                    target_inc, target_az = _depth_program_targets_for_session(session, session.md)
                    inc_step = 0.22 if 7000.0 < session.md <= 8000.0 else 0.15
                    az_step = min(AZ_MAX_STEP_DEG_PER_MD_FT, 0.14)
                    allow_cont_update = True
                    if slow_mode and not quick_mode:
                        now_t = time.time()
                        if session.next_continuous_update_ts <= 0.0:
                            session.next_continuous_update_ts = now_t
                        allow_cont_update = now_t >= session.next_continuous_update_ts
                        if allow_cont_update:
                            session.next_continuous_update_ts = now_t + max(1.0, float(session.continuous_update_interval_s))
                    if allow_cont_update:
                        session.inc = _clamp(session.inc + max(-inc_step, min(inc_step, target_inc - session.inc)), 0.0, 90.0)
                        noisy_az = _normalize_angle_deg(target_az + random.uniform(-AZ_PROGRAM_NOISE_MAX_DEG, AZ_PROGRAM_NOISE_MAX_DEG))
                        session.az = _approach_angle_deg(session.az, noisy_az, az_step)
            else:
                session.rig_state = 3
                session.bit = max(0.0, session.md - 5.0)
            if wits_steering_enabled and delta > 0.0:
                t_inc, t_az = _depth_program_targets_for_session(session, session.md)
                az_err = (((t_az - session.az + 180.0) % 360.0) - 180.0)
                want_slide = wits_auto_slide_lateral and t_inc >= wits_lateral_inc_threshold_deg and abs(az_err) > wits_slide_az_threshold_deg
                if want_slide and session.rig_state != 2:
                    session.rig_state = 2
                    session.sliding_tf_hold = session.tf
                    session.sliding_mtf_hold = session.mtf
                    session.sliding_htf_hold = session.htf
                elif not want_slide:
                    session.rig_state = 1
            if session.rig_state == 2:
                session.sliding_tf_hold = _normalize_angle_deg(session.sliding_tf_hold + random.uniform(-2.0, 2.0))
                session.sliding_mtf_hold = _normalize_angle_deg(session.sliding_mtf_hold + random.uniform(-1.4, 1.4))
                session.sliding_htf_hold = _normalize_angle_deg(session.sliding_htf_hold + random.uniform(-1.4, 1.4))
                session.tf = session.sliding_tf_hold
                session.mtf = session.sliding_mtf_hold
                session.htf = session.sliding_htf_hold
            else:
                session.rig_state = 1 if delta > 0.0 else 3
                session.tf = _normalize_angle_deg(session.tf + random.uniform(-28.0, 28.0))
                session.mtf = _normalize_angle_deg(session.mtf + random.uniform(-32.0, 32.0))
                session.htf = _normalize_angle_deg(session.htf + random.uniform(-32.0, 32.0))
            _simulate_correlated_drilling_params_for_session(session, delta > 0.0, delta)
            _update_mwd_pulse_for_session(session, delta > 0.0 and session.rig_state in (1, 2) and session.pump_strokes > 5.0)
            if session.rig_state in (1, 2):
                cur_interval = max(1.0, float(session.survey_interval_target_ft))
                stand_progress = _clamp(session.md - session.last_conn_md, 0.0, cur_interval)
                frac = stand_progress / cur_interval
                session.wits_block_height_display = _clamp(block_height_start * (1.0 - frac), 0.0, block_height_start)
        time.sleep(sim_tick_seconds())

def _clamp(value, lo, hi):
    return max(lo, min(hi, value))


def _capture_survey_from_live():
    """Capture a realistic survey sample: follows live plan but includes measured noise."""
    global SURVEY_INC, SURVEY_AZ, SURVEY_TVD, SURVEY_NS, SURVEY_EW
    SURVEY_INC = _clamp(INC + random.uniform(-SURVEY_INC_NOISE_MAX_DEG, SURVEY_INC_NOISE_MAX_DEG), 0.0, 90.0)
    SURVEY_AZ = _normalize_angle_deg(AZ + random.uniform(-SURVEY_AZ_NOISE_MAX_DEG, SURVEY_AZ_NOISE_MAX_DEG))
    SURVEY_TVD = TVD
    SURVEY_NS = NS
    SURVEY_EW = EW


def _update_mwd_pulse(active_drilling):
    """Mud-pulse telemetry on ch 0134: numeric 0 / high psi (see MWD_PULSE_HIGH_PSI); phase ∝ WITS_PULSE_BPS."""
    global PULSE_HEIGHT, mwd_pulse_state, mwd_pulse_ticks_remaining, mwd_pulse_gap_ticks
    global wits_pulse_accum_s
    dt = sim_tick_seconds()
    if not active_drilling:
        PULSE_HEIGHT = MWD_PULSE_LOW_PSI
        mwd_pulse_state = 0
        mwd_pulse_ticks_remaining = 0
        mwd_pulse_gap_ticks = 0
        wits_pulse_accum_s = 0.0
        return
    bps = max(0.05, min(4.0, float(WITS_PULSE_BPS)))
    bit_period = 1.0 / bps
    cycle_s = max(2.0 * bit_period, 4.0)
    wits_pulse_accum_s = (wits_pulse_accum_s + dt) % cycle_s
    u = wits_pulse_accum_s / cycle_s
    # Idle → sync pulse → short idle → data (square wave at bit period)
    if u < 0.12:
        PULSE_HEIGHT = MWD_PULSE_LOW_PSI
        mwd_pulse_state = 0
    elif u < 0.22:
        PULSE_HEIGHT = MWD_PULSE_HIGH_PSI
        mwd_pulse_state = 1
    elif u < 0.28:
        PULSE_HEIGHT = MWD_PULSE_LOW_PSI
        mwd_pulse_state = 0
    else:
        sub_t = wits_pulse_accum_s - 0.28 * cycle_s
        slot = int(sub_t / bit_period)
        PULSE_HEIGHT = MWD_PULSE_HIGH_PSI if (slot % 2 == 0) else MWD_PULSE_LOW_PSI
        mwd_pulse_state = 1 if PULSE_HEIGHT >= MWD_PULSE_HIGH_PSI * 0.5 else 2
    mwd_pulse_ticks_remaining = 0
    mwd_pulse_gap_ticks = 0


def _simulate_correlated_drilling_params(active_drilling):
    """Correlated drilling model so SPP/torque/ROP/strokes move together realistically."""
    global sim_mode, ROP, TORQUE, STANDPIPE_PRESSURE, PUMP_STROKES, GAMMA, VIBRATION
    global TABLE_RPM, BIT_RPM, WOB, HOOK_LOAD, FLOW_IN, FLOW_OUT, MUD_WEIGHT
    global MUD_WEIGHT_IN, MUD_WEIGHT_OUT, PIT_GAIN, PIT_VOLUME_TOTAL, GAS, gamma_baseline_api
    _apply_wits_depth_profiles(MD, active_drilling)
    if active_drilling and random.random() < 0.03:
        sim_mode = random.choices(
            ["normal", "high_rop", "tight_hole", "stick_slip"],
            weights=[0.64, 0.18, 0.12, 0.06],
            k=1,
        )[0]
    if not active_drilling:
        sim_mode = "connection"
    section_bias = 0.0
    if MD > 14500.0:
        section_bias = 0.25
    spp_depth = wits_depth_spp_bias_psi
    if sim_mode == "high_rop":
        wob_tgt, table_rpm_tgt, flow_tgt, spp_tgt = 30.0, 165.0, 620.0, 3850.0 + spp_depth
    elif sim_mode == "tight_hole":
        wob_tgt, table_rpm_tgt, flow_tgt, spp_tgt = 22.0, 120.0, 560.0, 4300.0 + spp_depth
    elif sim_mode == "stick_slip":
        wob_tgt, table_rpm_tgt, flow_tgt, spp_tgt = 26.0, 145.0, 590.0, 4000.0 + spp_depth
    elif sim_mode == "connection":
        wob_tgt, table_rpm_tgt, flow_tgt, spp_tgt = 0.0, 0.0, 0.0, 0.0
    else:
        wob_tgt, table_rpm_tgt, flow_tgt, spp_tgt = 25.0, 140.0, 580.0, 3600.0 + spp_depth
    smoothing = 0.30 if quick_mode else 0.22
    WOB += (wob_tgt - WOB) * smoothing + random.uniform(-0.4, 0.4)
    TABLE_RPM += (table_rpm_tgt - TABLE_RPM) * smoothing + random.uniform(-2.5, 2.5)
    FLOW_IN += (flow_tgt - FLOW_IN) * smoothing + random.uniform(-6.0, 6.0)
    STANDPIPE_PRESSURE += (spp_tgt - STANDPIPE_PRESSURE) * smoothing + random.uniform(-35.0, 35.0)
    WOB = _clamp(WOB, 0.0, 40.0)
    TABLE_RPM = _clamp(TABLE_RPM, 0.0, 220.0)
    FLOW_IN = _clamp(FLOW_IN, 0.0, 750.0)
    STANDPIPE_PRESSURE = _clamp(STANDPIPE_PRESSURE, 0.0, 5500.0)
    PUMP_STROKES = _clamp(FLOW_IN / 8.9 + random.uniform(-1.2, 1.2), 0.0, 75.0)
    rop_factor = (WOB / 30.0) * (TABLE_RPM / 160.0) * (FLOW_IN / 600.0)
    if sim_mode == "tight_hole":
        rop_factor *= 0.72
    elif sim_mode == "stick_slip":
        rop_factor *= 0.82
    ROP = (30.0 if not quick_mode else 3000.0) + rop_factor * (55.0 if not quick_mode else 5200.0)
    torque_base = 4.5 + (WOB * 0.22) + (TABLE_RPM * 0.018)
    if sim_mode == "tight_hole":
        torque_base += 3.0
    TORQUE = _clamp(torque_base + random.uniform(-0.7, 0.9), 0.4, 18.0)
    if RIG_STATE == 2 and active_drilling:
        BIT_RPM = TABLE_RPM * random.uniform(0.10, 0.35)
    else:
        BIT_RPM = TABLE_RPM * random.uniform(0.85, 1.05)
    BIT_RPM = _clamp(BIT_RPM, 0.0, 220.0)
    FLOW_OUT = _clamp(FLOW_IN - random.uniform(-8.0, 10.0), 0.0, 760.0)
    MUD_WEIGHT_IN = _clamp(
        10.45 + 0.05 * section_bias + wits_depth_mw_bias_ppg + random.uniform(-0.08, 0.08),
        9.8,
        11.6,
    )
    MUD_WEIGHT_OUT = _clamp(MUD_WEIGHT_IN + random.uniform(-0.12, 0.14), 9.7, 11.8)
    MUD_WEIGHT = MUD_WEIGHT_IN
    PIT_GAIN = random.uniform(-0.20, 0.20)
    PIT_VOLUME_TOTAL = _clamp(PIT_VOLUME_TOTAL + PIT_GAIN * 0.08, 820.0, 980.0)
    gamma_baseline_api += random.uniform(-1.2, 1.2)
    gamma_baseline_api = _clamp(gamma_baseline_api, 55.0, 145.0)
    if random.random() < 0.04:
        gamma_spike = random.uniform(-20.0, 35.0)
    else:
        gamma_spike = 0.0
    GAMMA = _clamp(
        wits_depth_gamma_target + section_bias * 16.0 + gamma_spike + random.uniform(-6.0, 6.0),
        15.0,
        220.0,
    )
    vibe_target = 1.0 + 0.18 * TORQUE + 0.02 * (TABLE_RPM / 10.0)
    if sim_mode == "tight_hole":
        vibe_target += 1.1
    elif sim_mode == "stick_slip":
        vibe_target += 1.5
    VIBRATION = _clamp(VIBRATION + (vibe_target - VIBRATION) * 0.28 + random.uniform(-0.25, 0.25), 0.1, 8.5)
    GAS = _clamp(0.4 + section_bias * 1.0 + wits_depth_gas_bias + random.uniform(0.0, 1.5), 0.0, 8.0)

# -----------------------------
# Safe evaluation environment
# -----------------------------
def evaluate_formula(formula, channel_dict):
    safe_env = {
        "math": math,
        "random": random,
        "time": time.time() - start_time,
        "MD": MD, "BIT": BIT, "TVD": TVD, "NS": NS, "EW": EW,
        "INC": INC, "AZ": AZ, "SURVEY_INC": SURVEY_INC, "SURVEY_AZ": SURVEY_AZ,
        "ROP": ROP, "TF": TF, "MTF": MTF, "HTF": HTF, "GAMMA": GAMMA,
        "GAS": GAS, "TORQUE": TORQUE, "STANDPIPE_PRESSURE": STANDPIPE_PRESSURE,
        "MUD_WEIGHT": MUD_WEIGHT, "VIBRATION": VIBRATION,
        "SURVEY_INC": SURVEY_INC, "SURVEY_AZ": SURVEY_AZ, "SURVEY_TVD": SURVEY_TVD,
        "SURVEY_NS": SURVEY_NS, "SURVEY_EW": SURVEY_EW,
        "SURVEY_QUAL_BTOTAL_NT": SURVEY_QUAL_BTOTAL_NT,
        "SURVEY_QUAL_ATOTAL": SURVEY_QUAL_ATOTAL,
        "SURVEY_QUAL_DIP": SURVEY_QUAL_DIP,
        "TABLE_RPM": TABLE_RPM,
        "BIT_RPM": BIT_RPM,
        "FLOW_IN": FLOW_IN,
        "FLOW_OUT": FLOW_OUT,
        "HOOK_LOAD": HOOK_LOAD,
        "PUMP_STROKES": PUMP_STROKES,
        "STANDPIPE_PRESSURE": STANDPIPE_PRESSURE,
        "RIG_STATE": RIG_STATE,
        "PULSE_HEIGHT": PULSE_HEIGHT,
        "PIT_GAIN": PIT_GAIN,
        "PIT_VOLUME_TOTAL": PIT_VOLUME_TOTAL,
        "MUD_WEIGHT_IN": MUD_WEIGHT_IN,
        "MUD_WEIGHT_OUT": MUD_WEIGHT_OUT,
        "SURVEY_TOOL_TEMP": SURVEY_TOOL_TEMP,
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
    global wits_output_format, wits_last_values_global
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

    def legacy_wits_value(rid: str, val):
        return wits_value_with_hold(
            wits_last_values_global,
            rid,
            val,
            bool(wits_connection_sequence_active),
        )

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
                    xml_frame += f'      <Item ID="0104">{safe_float(legacy_wits_value("0104", MD)):.2f}</Item>\n'
                if _channel_enabled("0108"):
                    xml_frame += f'      <Item ID="0108">{safe_float(legacy_wits_value("0108", BIT)):.2f}</Item>\n'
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
                            val = safe_float(legacy_wits_value(ch, val))
                            xml_frame += f'      <Item ID="{ch}" Name="{name}">{val:.2f}</Item>\n'
                    except Exception as e:
                        print(f"[WITS WARNING] Error getting value for channel {ch} ({name}): {e}")
                        xml_frame += f'      <Item ID="{ch}" Name="{name}">{safe_float(wits_last_values_global.get(ch, 0.0)):.2f}</Item>\n'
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
                frame += f"0104,{safe_float(legacy_wits_value('0104', MD)):.2f}\r\n"   # Hole Depth → channel 4
                frame += f"0108,{safe_float(legacy_wits_value('0108', BIT)):.2f}\r\n"  # Bit Depth → channel 8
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
                            val = safe_float(legacy_wits_value(ch, val))
                            frame += f"{ch},{val:.2f}\r\n"
                    except Exception as e:
                        print(f"[WITS WARNING] Error getting value for channel {ch} ({name}): {e}")
                        frame += f"{ch},{safe_float(wits_last_values_global.get(ch, 0.0)):.2f}\r\n"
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
                        val = safe_float(legacy_wits_value(ch, val))
                        frame += f"{name} = {val:.2f}\n"
                except Exception as e:
                    frame += f"{name} = {safe_float(wits_last_values_global.get(ch, 0.0)):.2f}\n"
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
    def __init__(self, parent=None, width=7, height=5, dpi=90):
        self.fig = Figure(figsize=(width, height), dpi=dpi, facecolor="#030508")
        super().__init__(self.fig)
        self.setParent(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(360, 280)
        self.ax = None
        self.polylines = []
        self.trajectories = []

    def plot_edm_3d(self, polylines, trajectories):
        """Plot lease lines (polylines) and well trajectories (plan + AC offset wells)."""
        self.polylines = polylines or []
        self.trajectories = trajectories or []
        self.fig.clear()
        self.fig.patch.set_facecolor("#030508")
        self.ax = self.fig.add_subplot(111, projection="3d")
        self.ax.set_facecolor("#060b10")
        colors_wells = ["#00e5ff", "#f0b429", "#5ee87a", "#ff7b72", "#d084fc", "#00d4be", "#ff9f43", "#9fb0c0"]
        for i, (name, xyz) in enumerate(self.polylines):
            if len(xyz) < 2:
                continue
            xs, ys, zs = zip(*xyz)
            self.ax.plot(xs, ys, zs, color="#7a94ac", linewidth=1.8, alpha=0.9, label=name if i < 8 else None)
        for i, (wellbore_id, well_name, xyz) in enumerate(self.trajectories):
            if len(xyz) < 2:
                continue
            color = colors_wells[i % len(colors_wells)]
            lbl = well_name if i < 12 else None
            self.ax.plot([p[0] for p in xyz], [p[1] for p in xyz], [p[2] for p in xyz], color=color, linewidth=2.5, alpha=0.95, label=lbl)
        self.ax.set_xlabel("East (ft)", fontsize=9, color="#b8c9d9")
        self.ax.set_ylabel("North (ft)", fontsize=9, color="#b8c9d9")
        self.ax.set_zlabel("TVD (ft, down)", fontsize=9, color="#b8c9d9")
        self.ax.tick_params(colors="#8faabe", labelsize=8)
        self.ax.xaxis.pane.set_edgecolor("#1e3244")
        self.ax.yaxis.pane.set_edgecolor("#1e3244")
        self.ax.zaxis.pane.set_edgecolor("#1e3244")
        self.ax.invert_zaxis()
        if self.polylines or self.trajectories:
            try:
                self.ax.legend(
                    loc="upper left", fontsize=7, facecolor="#080d14", edgecolor="#1e3244", labelcolor="#dde6ee"
                )
            except Exception:
                pass
        else:
            self.ax.text2D(
                0.5, 0.5, "No lease lines or well plan data in this EDM file.",
                transform=self.ax.transAxes, ha="center", fontsize=11, color="#7a94ac"
            )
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


def client_handler_for_session(session: WellSession, conn):
    global neural_drill_connected
    client_addr = ("?", 0)
    frames_sent = 0
    try:
        client_addr = conn.getpeername()
    except Exception:
        pass
    neural_drill_connected = 1
    print(f"[WITS:{session.name}] Client connected from {client_addr[0]}:{client_addr[1]}")
    try:
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        conn.settimeout(10.0)
        if hasattr(socket, "TCP_NODELAY"):
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except Exception:
        pass
    try:
        while running and server_mode and session.running:
            if not wits_tcp_send_enabled:
                time.sleep(WITS_SEND_INTERVAL)
                continue
            with session.lock:
                data = build_wits_for_session(
                    session,
                    decoded=(wits_output_format == "decoded"),
                    xml=(wits_output_format == "xml"),
                    witsml=(wits_output_format == "witsml"),
                )
            _wits_send_all(conn, data.encode("utf-8"))
            frames_sent += 1
            time.sleep(WITS_SEND_INTERVAL)
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError, ConnectionError):
        pass
    finally:
        with session.clients_lock:
            if conn in session.clients:
                session.clients.remove(conn)
            neural_drill_connected = 1 if any(len(s.clients) > 0 for s in well_manager.all()) else 0
        try:
            conn.close()
        except Exception:
            pass
        print(f"[WITS:{session.name}] Client disconnected ({frames_sent} frames)")


def server_for_session(session: WellSession, ready_callback=None):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    session.listen_socket_ref[0] = s
    try:
        s.bind(("0.0.0.0", int(session.tcp_port)))
        s.listen(5)
        s.settimeout(1.0)
        if ready_callback:
            try:
                ready_callback(session, None)
            except Exception:
                pass
        print(f"[WITS:{session.name}] Server listening on 0.0.0.0:{session.tcp_port}")
        while running and server_mode and session.running:
            try:
                c, addr = s.accept()
                with session.clients_lock:
                    session.clients.append(c)
                threading.Thread(target=client_handler_for_session, args=(session, c), daemon=True).start()
            except socket.timeout:
                continue
            except OSError:
                if session.listen_socket_ref[0] is None:
                    break
                continue
    except OSError as e:
        if ready_callback:
            try:
                ready_callback(session, f"Port {session.tcp_port} bind failed: {e}")
            except Exception:
                pass
    finally:
        session.listen_socket_ref[0] = None
        try:
            s.close()
        except Exception:
            pass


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
# MWD Tool Simulator — mud pulse, pump noise, survey bursts, EM + gyro (NDJSON / TCP)
# -----------------------------

def mwd_tool_log_line(text: str) -> None:
    try:
        line = (text or "").rstrip() or " "
        with mwd_tool_log_lock:
            mwd_tool_log_ring.append(line)
    except Exception:
        pass
    fn = _mwd_log_emit[0]
    if fn is not None:
        try:
            fn(text)
        except Exception:
            pass


def mwd_get_settings() -> dict:
    with mwd_user_settings_lock:
        u = dict(mwd_user_settings)
    out = {**MWD_DEFAULT_SETTINGS, **u}
    p = mwd_active_profile_spec()
    out["tool_profile_id"] = p["id"]
    out["tool_profile_name"] = p["label"]
    out["mwd_oem"] = p.get("oem", "Sim")
    out["mwd_family"] = p.get("family", "MWD-MP")
    with mwd_session_lock:
        out["programming_epoch"] = int(mwd_session.get("prg_epoch", 0) or 0)
        out["last_programming_commit_unix_s"] = float(mwd_session.get("prg_commit_t", 0) or 0.0)
    return out


def mwd_tool_messages_from_st(st: dict) -> dict:
    """User/operator-editable strings (Pulse commit_to_tool); echoed on every NDJSON line as mwd_tool_messages."""
    if not isinstance(st, dict):
        st = {}
    return {
        "operator_message": str(st.get("operator_message", "") or "")[: MWD_USER_MSG_MAX["operator_message"]],
        "tool_status_message": str(st.get("tool_status_message", "") or "")[: MWD_USER_MSG_MAX["tool_status_message"]],
        "message_catalog": str(st.get("message_catalog", "") or "")[: MWD_USER_MSG_MAX["message_catalog"]],
    }


def _mwd_sanitize_settings_merge(merge: dict) -> None:
    """Clamp string lengths before applying Pulse commits."""
    for k, mx in MWD_USER_MSG_MAX.items():
        if k in merge and merge[k] is not None:
            merge[k] = str(merge[k])[:mx]


def _mwd_settings_merge_commit_preview(merge: dict) -> str:
    parts = []
    for k in list(merge.keys())[:8]:
        v = merge[k]
        if isinstance(v, str) and len(v) > 70:
            v = v[:68] + "…"
        parts.append(f"{k}={v!r}")
    tail = " …" if len(merge) > 8 else ""
    return ", ".join(parts) + tail


def mwd_build_tool_status_card(st0: dict) -> dict:
    """Status card mirrored to PulseAI with live simulated (randomized) rig-facing stats."""
    tn = str(st0.get("tool_id", "Axom MWD Tool - Sim -001") or "Axom MWD Tool - Sim -001")
    sn = str(st0.get("sim_serial", "SN-WD-88421") or "SN-WD-88421")
    fw = str(st0.get("fw", "3.2.1-mwd") or "3.2.1-mwd")
    tf_ref = str(st0.get("toolface_mode", "mag") or "mag").lower()
    if tf_ref in ("magnetic", "mtf"):
        tf_ref = "mag"
    pulse = str(st0.get("pulse_mode", "PP") or "PP")
    decode_thr = round(float(st0.get("decode_threshold", 0.45) or 0.45), 3)
    batt_pct = int(_clamp(92 + random.randint(-7, 4), 74, 100))
    rssi_dbm = round(-38.0 + random.uniform(-5.0, 5.0), 1)
    em_txt = "on" if bool(st0.get("em_path_enabled", False)) else "—"
    return {
        "tool_name": tn,
        "serial": sn,
        "fw": fw,
        "batt_pct": batt_pct,
        "rssi_dbm": rssi_dbm,
        "tf_ref": tf_ref,
        "pulse": pulse,
        "decode_thr": decode_thr,
        "em": em_txt,
    }


def mwd_reset_session() -> None:
    with mwd_session_lock:
        mwd_session["mode"] = "run"
        mwd_session["last_cmd_ack"] = None
        mwd_session["ack_show_until_t"] = 0.0
        mwd_session["tc_t0"] = 0.0
        mwd_session["tc_idx"] = -1
        mwd_session["tc_step_name"] = None
        mwd_session["roll_start_t"] = 0.0
        mwd_session["roll_dur_s"] = 15.0
        mwd_session["roll_turn_deg"] = 0.0
        mwd_session["roll_quadrant"] = 0
        mwd_session["roll_quadrant_prev"] = -1
        mwd_session["quadrant_event"] = None
        mwd_session["quadrant_edge_t"] = 0.0
        mwd_session["downlink_target_tf"] = None
        mwd_session["downlink_mode"] = None
        mwd_session["downlink_ppm"] = None
        mwd_session["downlink_pending"] = None
        mwd_session["downlink_last"] = None
        with mwd_tool_state_lock:
            mwd_synth["downlink_ppm"] = None
        mwd_session["prg_epoch"] = 0
        mwd_session["prg_commit_t"] = 0.0
        mwd_session["tc_i_prev"] = -1
        mwd_session["tc_step_results"] = []
        mwd_session["last_bha_summary"] = None
        mwd_session["tool_test_events"] = []


def mwd_advance_session(now: float) -> None:
    """Update tool self-test / roll test state machine (called at ~20 Hz from state loop)."""
    with mwd_session_lock:
        mode = mwd_session["mode"]
        if mode == "tool_check":
            t0 = mwd_session["tc_t0"] or now
            elapsed = now - t0
            step_time = 0.55
            n = len(MWD_CHECK_STEPS)
            i = int(elapsed // step_time)
            i_prev = int(mwd_session.get("tc_i_prev", -1) or -1)
            for k in range(max(0, i_prev), min(i, n)):
                sid = MWD_CHECK_STEPS[k]
                snr = _clamp(6.0 + 34.0 * (1.0 - 0.07 * (k + 1)) + random.random() * 3.0, 4.0, 50.0)
                res = "pass" if random.random() > 0.01 else "marginal"
                msg = f"component {k + 1}/{n} within spec" if res == "pass" else "degraded; within test tolerances"
                rec = {
                    "id": sid,
                    "label": MWD_STEP_LABELS.get(sid, sid),
                    "result": res,
                    "snr_db": round(snr, 2),
                    "t": now,
                    "msg": msg,
                }
                mwd_session.setdefault("tc_step_results", []).append(rec)
                mlab = MWD_STEP_LABELS.get(sid, sid)
                _mwd_tool_test_event_append_unlocked(
                    now,
                    {
                        "kind": "step",
                        "step_1based": k + 1,
                        "total_steps": n,
                        "id": sid,
                        "label": mlab,
                        "result": res,
                        "snr_db": rec["snr_db"],
                        "message": f"[BHA] Step {k + 1}/{n}  {mlab}  {res.upper()}  SNR≈{rec['snr_db']} dB  ({sid})",
                    },
                )
                mwd_tool_log_line(
                    f"[MWD BHA] {MWD_STEP_LABELS.get(sid, sid)} — {res.upper()}  SNR≈{rec['snr_db']} dB  ({sid})"
                )
            mwd_session["tc_i_prev"] = min(i, n - 1) if i < n else n
            if i >= n:
                mwd_session["mode"] = "run"
                mwd_session["tc_idx"] = n
                mwd_session["tc_step_name"] = None
                mwd_session["last_bha_summary"] = {
                    "completed_t": now,
                    "all_pass": True,
                    "results": list(mwd_session.get("tc_step_results", []) or []),
                    "steps": list(MWD_CHECK_STEPS),
                }
                mwd_session["last_cmd_ack"] = {
                    "ok": True,
                    "ev": "tool_check_done",
                    "all_pass": True,
                    "steps": list(MWD_CHECK_STEPS),
                    "bha": mwd_session["last_bha_summary"],
                }
                mwd_session["ack_show_until_t"] = now + 4.0
                _mwd_tool_test_event_append_unlocked(
                    now,
                    {
                        "kind": "complete",
                        "all_pass": bool(mwd_session.get("last_bha_summary", {}).get("all_pass", True)),
                        "total_steps": n,
                        "message": f"[BHA] COMPLETE  all {n} subsystems report OK — tool ready for surface / Pulse",
                    },
                )
                mwd_tool_log_line(
                    f"[MWD BHA] COMPLETE  all {n} subsystems report PASS — surface OK for Pulse / command center"
                )
                mwd_session["tc_i_prev"] = -1
                return
            mwd_session["tc_idx"] = i
            mwd_session["tc_step_name"] = MWD_CHECK_STEPS[min(i, n - 1)]
        elif mode == "roll_test":
            t0 = mwd_session.get("roll_start_t") or now
            dur = max(3.0, float(mwd_session.get("roll_dur_s", 15.0) or 15.0))
            frac = (now - t0) / dur
            mwd_session["roll_turn_deg"] = (frac * 360.0) % 360.0
            rdeg = float(mwd_session["roll_turn_deg"])
            qn = int(rdeg // 90.0) % 4
            mwd_session["quadrant_event"] = None
            prev_q = mwd_session.get("roll_quadrant_prev", -1)
            if qn != prev_q:
                mwd_session["roll_quadrant_prev"] = qn
                mwd_session["quadrant_edge_t"] = now
                mwd_session["quadrant_event"] = f"Q{qn}_0_{qn*90}deg"
                mwd_session["roll_quadrant"] = qn
                mwd_tool_log_line(
                    f"[MWD roll] Quadrant {qn+1}/4  ({qn*90}–{(qn+1)*90} deg)  turn={rdeg:.1f} — tool data at quadrant apex for PulseAI"
                )
            else:
                mwd_session["roll_quadrant"] = qn
            if now - t0 >= dur:
                mwd_session["mode"] = "run"
                mwd_session["roll_turn_deg"] = 0.0
                mwd_session["roll_quadrant"] = 0
                mwd_session["roll_quadrant_prev"] = -1
                mwd_session["last_cmd_ack"] = {"ok": True, "ev": "roll_test_done", "msg": "roll complete"}
                mwd_session["ack_show_until_t"] = now + 3.0
        pd = mwd_session.get("downlink_pending")
        if isinstance(pd, dict) and now >= float(pd.get("until_t", 0.0)):
            mwd_session["last_cmd_ack"] = pd.get("ack")
            mwd_session["ack_show_until_t"] = now + 3.0
            mwd_session["downlink_pending"] = None


def mwd_apply_command(text: str, addr) -> None:
    """Handle one command line (JSON or plain) from surface software or UI; mutates mwd_session / settings."""
    t = (text or "").strip()
    if not t:
        return
    cmd = None
    params = {}
    o = None
    try:
        o = json.loads(t)
        if isinstance(o, dict):
            cmd = str(o.get("cmd", o.get("command", "")) or "").strip().lower()
            params = o.get("params", o) if isinstance(o.get("params"), dict) else {}
    except (json.JSONDecodeError, TypeError, ValueError):
        pass
    if not cmd:
        u = t.split(None, 1)
        cmd = (u[0] or "").lower()
        if len(u) > 1:
            params["_rest"] = u[1]
    mwd_tool_log_line(f"[MWD CMD] {addr[0]}:{addr[1] if len(addr) > 1 else '?'} — {t[:500]}")
    now = time.time()
    with mwd_session_lock:
        mwd_session["last_cmd_ack"] = None
        if cmd in ("help", "?"):
            mwd_session["last_cmd_ack"] = {
                "ok": True,
                "ev": "help",
                "commands": [
                    "get_settings — return tool configuration",
                    "set_settings / commit_to_tool / apply_tool_programming — params or top-level keys: tool + operator_message, tool_status_message, message_catalog (plus tool_id, data_rate_bps, ...); updates programming_epoch; echoed as mwd_tool_messages + session.settings",
                    "start_tool_check / tool_check / pulseai_tool_check — 10-step BHA  (NDJSON: session.tool_check, pulseai.bha_test, tested per component in tool_check log)",
                    "start_roll_test / pulseai_roll — {duration_s:15}  (roll sweeps HSF/MTF in pulse stream; use roll test to verify highside)",
                    "stop_test — abort check or roll, resume run",
                    "run / resume — normal telemetry (default mode)",
                    'downlink — {cmd:"downlink", type:"SET_TOOLFACE"|"SET_MODE"|"SET_PULSE_RATE"|"CUSTOM", ...}  (run mode only, not during roll test)',
                    'request_mwd_survey_sequence — {cmd:"request_mwd_survey_sequence", source:"pulseai"}  (run/synced → survey_sequence; PulseAI Command Center)',
                    'axon_sim — {cmd:"axon_sim", mwd_runtime:{pump_noise_psi:…}, rig:{table_rpm:…}, inject:{kind:"pump_surge"|…}}',
                ],
            }
            mwd_session["ack_show_until_t"] = now + 6.0
        elif cmd in ("get_settings", "settings", "get_config"):
            mwd_session["last_cmd_ack"] = {
                "ok": True,
                "ev": "settings",
                "settings": mwd_get_settings(),
            }
            mwd_session["ack_show_until_t"] = now + 5.0
        elif cmd in ("set_settings", "set_config", "commit_to_tool", "apply_tool_programming") and o and isinstance(o, dict):
            merge: dict = {}
            if isinstance(o.get("params"), dict):
                merge.update(o["params"])
            for _k, _v in o.items():
                if _k in MWD_SETTABLE_KEYS and _k not in merge:
                    merge[_k] = _v
            if not merge and cmd in ("set_settings", "set_config") and o.get("params") is not None and not o.get("params"):
                merge = {}
            if merge:
                _mwd_sanitize_settings_merge(merge)
                with mwd_user_settings_lock:
                    mwd_user_settings.update(merge)
                mwd_session["prg_epoch"] = int(mwd_session.get("prg_epoch", 0) or 0) + 1
                mwd_session["prg_commit_t"] = now
                mwd_session["last_cmd_ack"] = {
                    "ok": True,
                    "ev": "set_settings",
                    "programming_epoch": mwd_session["prg_epoch"],
                    "updated_keys": list(merge.keys()),
                }
                mwd_session["ack_show_until_t"] = now + 3.0
                preview = _mwd_settings_merge_commit_preview(merge)
                mwd_tool_log_line(
                    f"[MWD PROG] commit  epoch={mwd_session['prg_epoch']}  keys: {preview}"
                    f"  (surface → tool; next line includes mwd_tool_messages + session.settings)"
                )
            else:
                mwd_session["last_cmd_ack"] = {"ok": False, "ev": "set_settings", "err": "empty params"}
                mwd_session["ack_show_until_t"] = now + 2.0
        elif cmd in ("start_tool_check", "tool_check", "self_test", "bha_test", "pulseai_tool_check"):
            mwd_session["mode"] = "tool_check"
            mwd_session["tc_t0"] = now
            mwd_session["tc_idx"] = 0
            mwd_session["tc_i_prev"] = -1
            mwd_session["tc_step_results"] = []
            mwd_session["tc_step_name"] = MWD_CHECK_STEPS[0]
            mwd_session["last_bha_summary"] = None
            mwd_session["tool_test_events"] = []
            _nt = len(MWD_CHECK_STEPS)
            _mwd_tool_test_event_append_unlocked(
                now,
                {
                    "kind": "start",
                    "test": "bha",
                    "total_steps": _nt,
                    "message": f"[BHA] START  {_nt}-step in-tool self-test  (use PulseAI Tool Test tab: pulseai.tool_test + session.tool_check)",
                },
            )
            mwd_session["last_cmd_ack"] = {
                "ok": True,
                "ev": "tool_check_started",
                "total_steps": _nt,
                "tool_test": "Event log streams on every NDJSON line under session.tool_test.events and pulseai.tool_test.message_log",
            }
            mwd_session["ack_show_until_t"] = now + 2.0
            mwd_tool_log_line(
                f"[MWD BHA] START  {len(MWD_CHECK_STEPS)}-step in-tool self-test  (NDJSON session.tool_check + pulseai.bha_test)"
            )
        elif cmd in ("start_roll_test", "roll_test", "pulseai_roll", "roll_test_quadrants"):
            dur = 15.0
            if o and isinstance(o, dict):
                if "duration_s" in o:
                    dur = float(o["duration_s"])
                if isinstance(o.get("params"), dict) and "duration_s" in o["params"]:
                    dur = float(o["params"]["duration_s"])
            mwd_session["roll_dur_s"] = max(3.0, min(120.0, dur))
            mwd_session["roll_start_t"] = now
            mwd_session["roll_turn_deg"] = 0.0
            mwd_session["roll_quadrant"] = 0
            mwd_session["roll_quadrant_prev"] = -1
            mwd_session["quadrant_event"] = None
            mwd_session["mode"] = "roll_test"
            mwd_session["last_cmd_ack"] = {
                "ok": True,
                "ev": "roll_test_started",
                "duration_s": mwd_session["roll_dur_s"],
            }
            mwd_session["ack_show_until_t"] = now + 2.0
        elif cmd in ("stop_test", "abort", "stop_roll", "stop_check"):
            was_tc = mwd_session.get("mode") == "tool_check"
            if was_tc:
                n_done = len(mwd_session.get("tc_step_results") or [])
                _mwd_tool_test_event_append_unlocked(
                    now,
                    {
                        "kind": "aborted",
                        "message": f"[BHA] STOPPED  after {n_done} step(s) — telemetry run resumed",
                    },
                )
            mwd_session["mode"] = "run"
            mwd_session["tc_idx"] = -1
            mwd_session["tc_step_name"] = None
            mwd_session["roll_turn_deg"] = 0.0
            mwd_session["last_cmd_ack"] = {"ok": True, "ev": "stopped", "msg": "telemetry run"}
            mwd_session["ack_show_until_t"] = now + 2.0
        elif cmd in ("run", "resume", "telemetry", "start_run"):
            mwd_session["mode"] = "run"
            mwd_session["last_cmd_ack"] = {"ok": True, "ev": "run", "msg": "normal telemetry"}
            mwd_session["ack_show_until_t"] = now + 1.5
        elif cmd in ("request_mwd_survey_sequence", "pulseai_request_survey", "scarspace_request_survey"):
            with mwd_tool_state_lock:
                cur_stage = str(mwd_synth.get("sync_stage", "run") or "run")
                if cur_stage not in ("run", "synced", "survey_sequence"):
                    mwd_session["last_cmd_ack"] = {
                        "ok": False,
                        "ev": "request_mwd_survey_sequence",
                        "err": f"sync_stage is {cur_stage!r}; need run, synced, or survey_sequence",
                    }
                    mwd_session["ack_show_until_t"] = now + 4.0
                else:
                    mwd_synth["sync_stage"] = "survey_sequence"
                    mwd_synth["survey_seq_idx"] = 0
                    mwd_synth["survey_seq_next_t"] = now + 0.45
                    mwd_synth["survey_seq_item"] = None
                    mwd_synth["_survey_rx_log_item"] = None
                    mwd_session["last_cmd_ack"] = {"ok": True, "ev": "request_mwd_survey_sequence"}
                    mwd_session["ack_show_until_t"] = now + 3.0
            if mwd_session.get("last_cmd_ack") and mwd_session["last_cmd_ack"].get("ok"):
                mwd_tool_log_line("[MWD SURVEY] surface-requested survey sequence (PulseAI)")
        elif cmd == "downlink" and o and isinstance(o, dict):
            dec_ms = max(0, min(5000, int(mwd_runtime.get("downlink_decode_ms", 0) or 0)))
            if not mwd_runtime.get("downlink_sim_enable", True):
                mwd_session["last_cmd_ack"] = {
                    "ok": False,
                    "ev": "downlink_sim_disabled",
                    "hint": "Enable “Downlink sim” on the MWD Tool Simulator → Downlink sim tab (PulseAI New Well).",
                }
                mwd_session["ack_show_until_t"] = now + 4.0
            else:
                dlt = str(o.get("type", "") or "")
                base_ack: dict = {"ok": True, "type": dlt}
                s = o.get("source")
                if s is not None:
                    base_ack["source"] = s
                err = None
                try:
                    if dlt == "SET_TOOLFACE":
                        v = _normalize_angle_deg(float(o.get("valueDeg", 0.0)))
                        mwd_session["downlink_target_tf"] = v
                        base_ack["valueDeg"] = v
                    elif dlt == "SET_MODE":
                        m = str(o.get("mode", "rotate") or "rotate")
                        if m not in ("slide", "rotate"):
                            raise ValueError("mode")
                        mwd_session["downlink_mode"] = m
                        base_ack["mode"] = m
                    elif dlt == "SET_PULSE_RATE":
                        ppm = float(o.get("pulsesPerMin", 0) or 0.0)
                        if ppm <= 0:
                            raise ValueError("pulsesPerMin")
                        ppcm = min(120.0, max(1.0, ppm))
                        mwd_session["downlink_ppm"] = ppcm
                        with mwd_tool_state_lock:
                            mwd_synth["downlink_ppm"] = ppcm
                        base_ack["pulsesPerMin"] = ppcm
                    elif dlt == "CUSTOM":
                        base_ack["name"] = str(o.get("name", "") or "")
                        if o.get("bits") is not None:
                            base_ack["bits"] = o.get("bits")
                    else:
                        err = f"unknown downlink type: {dlt!r}"
                except (TypeError, ValueError) as e:
                    err = str(e) or "parse"
                if err:
                    mwd_session["last_cmd_ack"] = {"ok": False, "ev": "downlink_reject", "err": err, "type": dlt}
                    mwd_session["ack_show_until_t"] = now + 3.0
                else:
                    mwd_session["downlink_last"] = {**base_ack, "t": now}
                    dec_ack = {**base_ack, "ev": "downlink_decoded", "decode_ms": dec_ms}
                    if dec_ms > 0:
                        mwd_session["downlink_pending"] = {
                            "until_t": now + dec_ms * 0.001,
                            "ack": dec_ack,
                        }
                    else:
                        mwd_session["downlink_pending"] = None
                        mwd_session["last_cmd_ack"] = dec_ack
                        mwd_session["ack_show_until_t"] = now + 3.0
        elif cmd in ("axon_sim", "rig_runtime", "pulseai_axon_sim") and o and isinstance(o, dict):
            # Axon Surface System — merge validated knobs into mwd_runtime + optional rig globals (PulseAI TCP bridge).
            global TABLE_RPM, FLOW_IN, FLOW_OUT, STANDPIPE_PRESSURE, PUMP_STROKES, VIBRATION
            updated_rt: list = []
            updated_rig: list = []
            mr_in = o.get("mwd_runtime")
            if isinstance(mr_in, dict):
                for k, v in mr_in.items():
                    if k not in mwd_runtime:
                        continue
                    cur = mwd_runtime[k]
                    if isinstance(cur, bool) and isinstance(v, bool):
                        mwd_runtime[k] = v
                        updated_rt.append(k)
                    elif isinstance(cur, (int, float)) and isinstance(v, (int, float)):
                        mwd_runtime[k] = float(v)
                        updated_rt.append(k)
                    elif isinstance(v, (str, int, float, bool)):
                        mwd_runtime[k] = v
                        updated_rt.append(k)
            rig_in = o.get("rig") or o.get("rig_surface")
            if isinstance(rig_in, dict):
                if "table_rpm" in rig_in:
                    TABLE_RPM = _clamp(float(rig_in["table_rpm"]), 0.0, 220.0)
                    updated_rig.append("table_rpm")
                if "flow_in_gpm" in rig_in:
                    FLOW_IN = _clamp(float(rig_in["flow_in_gpm"]), 0.0, 750.0)
                    updated_rig.append("flow_in_gpm")
                    FLOW_OUT = _clamp(FLOW_IN - random.uniform(-8.0, 10.0), 0.0, 760.0)
                if "standpipe_psi" in rig_in:
                    STANDPIPE_PRESSURE = _clamp(float(rig_in["standpipe_psi"]), 400.0, 5500.0)
                    updated_rig.append("standpipe_psi")
                if "pump_spm" in rig_in:
                    PUMP_STROKES = _clamp(float(rig_in["pump_spm"]), 0.0, 120.0)
                    updated_rig.append("pump_spm")
                if "vibration_g" in rig_in:
                    VIBRATION = _clamp(float(rig_in["vibration_g"]), 0.0, 50.0)
                    updated_rig.append("vibration_g")
            inj = o.get("inject")
            if isinstance(inj, dict):
                kind = str(inj.get("kind") or "").lower()
                dur = max(0.2, min(60.0, float(inj.get("duration_s", 2.0) or 2.0)))
                if kind == "pump_surge":
                    if mwd_runtime.get("axon_saved_pump_noise_mult") is None:
                        mwd_runtime["axon_saved_pump_noise_mult"] = float(mwd_runtime.get("pump_noise_mult", 1.0) or 1.0)
                    mwd_runtime["pump_noise_mult"] = _clamp(float(inj.get("pump_noise_mult", 2.5) or 2.5), 0.1, 4.0)
                    mwd_runtime["axon_inject_until"] = now + dur
                    updated_rig.append("inject:pump_surge")
                elif kind == "rig_noise_burst":
                    pm = float(inj.get("pump_noise_psi", 38.0) or 38.0)
                    if mwd_runtime.get("axon_saved_pump_noise_psi") is None:
                        mwd_runtime["axon_saved_pump_noise_psi"] = float(mwd_runtime.get("pump_noise_psi", 22.0) or 22.0)
                    mwd_runtime["pump_noise_psi"] = _clamp(pm, 5.0, 120.0)
                    mwd_runtime["axon_inject_until"] = now + dur
                    updated_rig.append("inject:rig_noise_burst")
                elif kind == "sensor_drift":
                    if mwd_runtime.get("axon_sensor_drift_saved_walk") is None:
                        mwd_runtime["axon_sensor_drift_saved_walk"] = float(
                            mwd_runtime.get("pulse_amp_random_walk_psi", 18.0) or 18.0
                        )
                    mwd_runtime["pulse_amp_random_walk_psi"] = _clamp(
                        float(inj.get("pulse_amp_random_walk_psi", 48.0) or 48.0), 0.0, 120.0
                    )
                    mwd_runtime["axon_inject_until"] = now + dur
                    updated_rig.append("inject:sensor_drift")
            mwd_session["last_cmd_ack"] = {
                "ok": True,
                "ev": "axon_sim",
                "mwd_runtime_keys": updated_rt,
                "rig_keys": updated_rig,
            }
            mwd_session["ack_show_until_t"] = now + 3.0
            mwd_tool_log_line(f"[AXON SIM] ack  runtime_keys={updated_rt[:12]}{'…' if len(updated_rt) > 12 else ''}  rig={updated_rig}")
        else:
            mwd_session["last_cmd_ack"] = {
                "ok": False,
                "ev": "unknown_cmd",
                "line": t[:200],
            }
            mwd_session["ack_show_until_t"] = now + 2.0


def mwd_session_block(now: float, wuse: bool) -> dict:
    """Compact session payload for every NDJSON telemetry line."""
    with mwd_session_lock:
        mode = mwd_session["mode"]
        out = {
            "mode": mode,
            "settings": mwd_get_settings(),
        }
        if mwd_session.get("ack_show_until_t", 0) > now and mwd_session.get("last_cmd_ack"):
            out["ack"] = mwd_session["last_cmd_ack"]
        if mode == "tool_check":
            idx = int(mwd_session.get("tc_idx", 0) or 0)
            tot = len(MWD_CHECK_STEPS)
            tr_by_id = {r.get("id"): r for r in (mwd_session.get("tc_step_results") or []) if isinstance(r, dict)}
            _comps = []
            for j, sid in enumerate(MWD_CHECK_STEPS):
                r = tr_by_id.get(sid)
                stres = r.get("result") if isinstance(r, dict) else None
                tested = bool(r)
                current = (0 <= idx < tot) and (j == idx) and not tested
                _comps.append(
                    {
                        "id": sid,
                        "order": j,
                        "label": MWD_STEP_LABELS.get(sid, sid),
                        "tested": tested,
                        "test_result": stres,
                        "snr_db": r.get("snr_db") if isinstance(r, dict) else None,
                        "done": tested,
                        "current": current,
                        "pending": (j > idx) and not tested,
                    }
                )
            out["tool_check"] = {
                "step": idx,
                "total": tot,
                "id": mwd_session.get("tc_step_name"),
                "state": "testing",
                "all_components_ok_so_far": all(c.get("test_result") in (None, "pass", "marginal") for c in _comps if c.get("tested")),
                "progress": f"{1 + int(min(max(idx, 0), tot - 1))}/{tot}" if idx >= 0 else f"0/{tot}",
                "components": _comps,
            }
        if mwd_session.get("last_bha_summary") and mode == "run":
            out["last_bha"] = mwd_session["last_bha_summary"]
        tev = mwd_session.get("tool_test_events") or []
        t0_tc = float(mwd_session.get("tc_t0", 0.0) or 0.0)
        n_steps_tot = len(MWD_CHECK_STEPS)
        n_done = len(mwd_session.get("tc_step_results") or [])
        _lbh = mwd_session.get("last_bha_summary")
        _bha_state = (
            "running"
            if mode == "tool_check"
            else ("complete" if _lbh else "idle")
        )
        if mode == "tool_check" or tev or _lbh:
            out["tool_test"] = {
                "name": "bha_self_test",
                "for_surface": "PulseAI",
                "state": _bha_state,
                "elapsed_s": round(max(0.0, now - t0_tc), 2) if mode == "tool_check" and t0_tc else None,
                "progress_0_1": (
                    1.0
                    if _lbh and mode == "run"
                    else (round(min(1.0, n_done / max(1, n_steps_tot)), 3) if mode == "tool_check" else 0.0)
                ),
                "steps_done": n_done,
                "total_steps": n_steps_tot,
                "active_step_id": mwd_session.get("tc_step_name") if mode == "tool_check" else None,
                "events": list(tev)[-MWD_TOOL_TEST_EVENTS_MAX:],
            }
        if mode == "roll_test":
            rdeg = float(mwd_session.get("roll_turn_deg", 0.0) or 0.0)
            t0 = mwd_session.get("roll_start_t", now)
            dur = max(3.0, float(mwd_session.get("roll_dur_s", 15.0) or 15.0))
            rqn = int(mwd_session.get("roll_quadrant", 0) or 0) % 4
            out["roll_test"] = {
                "status": "running",
                "turn_deg": round(rdeg, 2),
                "elapsed_s": round(now - t0, 2),
                "duration_s": round(dur, 1),
                "frac": round((now - t0) / dur, 3),
                "quadrant_index_0_3": rqn,
                "quadrant_deg": (rqn * 90) % 360,
            }
        if mode == "run" and wuse:
            out["rig"] = "wits"
        if mwd_runtime.get("downlink_sim_enable", True):
            out["downlink"] = {
                "sim_enabled": True,
                "target_tf_deg": mwd_session.get("downlink_target_tf"),
                "mode": mwd_session.get("downlink_mode"),
                "pulses_per_min": mwd_session.get("downlink_ppm"),
                "last": mwd_session.get("downlink_last"),
                "decode_pending": mwd_session.get("downlink_pending") is not None,
            }
        return out


def mwd_apply_roll_to_angles(inc0: float, az0: float, mtf0: float, htf0: float, roll_deg: float) -> tuple:
    """
    MWD in-hole roll: high-side toolface tracks string rotation; magnetic lags and vibrates
    (PulseAI / surface display should see HS TF sweep through ~360° with roll test).
    """
    u = math.radians(roll_deg)
    # High-side follows 1:1 with mechanical roll; mag couples ~0.8–0.95 with wobble
    htf1 = _normalize_angle_deg(float(htf0) + float(roll_deg))
    mtf1 = _normalize_angle_deg(
        float(mtf0) + 0.88 * float(roll_deg) + 1.2 * math.sin(2.0 * u) + 0.9 * math.sin(5.0 * u)
    )
    inc1 = _clamp(inc0 + 0.35 * math.sin(2.0 * u + 0.12) + 0.08 * math.cos(4.0 * u), 0.0, 25.0)
    az1 = _normalize_angle_deg(az0 + 0.22 * math.sin(u) + 0.05 * math.sin(2.0 * u))
    return (inc1, az1, mtf1, htf1)


def mwd_xducer_reset() -> None:
    """Re-run when MWD server starts so filters do not carry over."""
    mwd_xducer_state["dpp_filt"] = 0.0
    mwd_xducer_state["spp_filt"] = 3000.0
    mwd_xducer_state["t_prev"] = 0.0
    mwd_xducer_state["inited"] = False


def mwd_apply_transducer(
    dpp_hydro: float,
    spp_hydro: float,
    now: float,
    cfg: dict,
) -> tuple[float, float, dict]:
    """
    Map hydraulic (ideal) SPP / MWD DPP to *measured* values as after a real pressure
    transducer: first-order low-pass (sensor + fluid/line lag), AWGN, ADC quantization.
    """
    if not bool(cfg.get("xducer_enable", True)):
        return dpp_hydro, spp_hydro, {"enabled": False}
    st = mwd_xducer_state
    tau = max(0.005, float(cfg.get("xducer_tau_s", 0.08) or 0.08))
    if not st.get("inited"):
        st["dpp_filt"] = float(dpp_hydro)
        st["spp_filt"] = float(spp_hydro)
        st["t_prev"] = float(now)
        st["inited"] = True
        d_m, s_m = float(dpp_hydro), float(spp_hydro)
    else:
        t0 = float(st.get("t_prev", now - 0.05))
        dt = _clamp(float(now) - t0, 0.01, 0.25)
        st["t_prev"] = float(now)
        a = 1.0 - math.exp(-dt / tau)
        st["dpp_filt"] = float(st["dpp_filt"]) + a * (float(dpp_hydro) - float(st["dpp_filt"]))
        st["spp_filt"] = float(st["spp_filt"]) + a * (float(spp_hydro) - float(st["spp_filt"]))
        n_d = max(0.0, float(cfg.get("xducer_noise_dpp_psi", 0.0) or 0.0))
        n_s = max(0.0, float(cfg.get("xducer_noise_spp_psi", 0.0) or 0.0))
        d_m = float(st["dpp_filt"]) + (random.gauss(0.0, n_d) if n_d > 0 else 0.0)
        s_m = float(st["spp_filt"]) + (random.gauss(0.0, n_s) if n_s > 0 else 0.0)
    qd = max(0.0, float(cfg.get("xducer_quant_dpp_psi", 0.0) or 0.0))
    qs = max(0.0, float(cfg.get("xducer_quant_spp_psi", 0.0) or 0.0))
    if qd > 0:
        d_m = round(d_m / qd) * qd
    if qs > 0:
        s_m = round(s_m / qs) * qs
    meta = {
        "enabled": True,
        "model": "1st_order_lpf+awgn+quantize",
        "tau_s": round(tau, 4),
        "dpp_hydraulic_psi": round(dpp_hydro, 3),
        "spp_hydraulic_psi": round(spp_hydro, 2),
    }
    return d_m, s_m, meta


def _mwd_synth_pulse_advance(quick_steps: bool, st0: dict, hz: float) -> float:
    """
    Pulse train: baseline 0, then a realistic positive pulse train on `pulse_train_period_s`.
    "Quick" sim uses a shorter period for lab runs.
    Wall-clock `time.time()` schedules trains; FSM `hz` is decoupled from pulse spacing.
    """
    st = mwd_synth
    tnow = time.time()
    pump = float(st.get("pump", 0.0) or 0.0)
    # Below ~0.3 spm treat as fully off; above that scale pulses in gradually (decoder curve).
    low_spm_coupling = _clamp((pump - 0.35) / max(5.65, 1e-6), 0.0, 1.0) ** 0.88
    if pump < 0.35:
        st["dpp"] = 0.0
        st["mwd_t_pulse"] = 0.0
        st["mwd_sine_q_end"] = 0.0
        st["mwd_p_quiet"] = True
        return 0.0
    st.setdefault("pulse_next_t", 0.0)
    st.setdefault("pulse_active_until", 0.0)
    st.setdefault("pulse_amp", 0.0)
    st.setdefault("mwd_p_quiet", True)
    st.setdefault("pulse_amp_walk", 0.0)
    st.setdefault(
        "pulse_height_ref_live_psi",
        _clamp(float(mwd_runtime.get("pulse_amp_base_psi", MWD_SIM_PULSE_HEIGHT_REF_PSI) or MWD_SIM_PULSE_HEIGHT_REF_PSI), 60.0, 380.0),
    )
    period_cfg = _clamp(float(st0.get("pulse_train_period_s", 1.6) or 1.6), 0.35, 60.0)
    bps = _clamp(float(st0.get("data_rate_bps", 0.5) or 0.5), 0.2, 3.0)
    # Real-tool behavior: pulse cadence follows telemetry symbol timing; user setting is an upper bound.
    period_s = min(period_cfg, _clamp(1.0 / bps, 0.35, 5.0))
    # Jitter pulse cadence for realistic decode/filter robustness tests.
    fn = max(0.0, float(mwd_runtime.get("pulse_freq_noise_hz", 0.08) or 0.0))
    if fn > 0:
        period_s += random.uniform(-fn, fn)
        period_s = _clamp(period_s, 0.32, 5.0)
    if quick_steps:
        period_s = max(0.5, min(period_s, 1.25))
    # Width must be large enough versus send cadence so frames don't miss pulses and appear as random flatlines.
    pmax = max(0.16, min(0.36, 0.24 * period_s))
    pulse_w = _clamp(float(st0.get("pulse_width_s", 0.22) or 0.22), 0.08, pmax)
    if float(st.get("pulse_next_t", 0.0) or 0.0) <= 0.0:
        # Initial pulse delay (0.45 s) for realistic startup pacing.
        st["pulse_next_t"] = tnow + 0.45
    if tnow >= float(st.get("pulse_next_t", 0.0) or 0.0):
        # If scheduler stalls, skip backlog rather than dumping burst pulses.
        next_t = float(st.get("pulse_next_t", tnow) or tnow)
        while next_t + period_s <= tnow:
            next_t += period_s
        amp_cfg = _clamp(float(mwd_runtime.get("pulse_amp_base_psi", MWD_SIM_PULSE_HEIGHT_REF_PSI) or MWD_SIM_PULSE_HEIGHT_REF_PSI), 60.0, 380.0)
        # Latch pulse-height reference at pulse start so only incoming pulses adopt new scale.
        st["pulse_height_ref_live_psi"] = amp_cfg
        amp_jit = _clamp(float(mwd_runtime.get("pulse_amp_jitter_pct", 0.45) or 0.45), 0.0, 1.5)
        amp_walk_lim = _clamp(float(mwd_runtime.get("pulse_amp_random_walk_psi", 18.0) or 18.0), 0.0, 120.0)
        pump_mult = _clamp(float(mwd_runtime.get("pump_noise_mult", 1.0) or 1.0), 0.1, 4.0)
        # slow random walk + periodic drift + per-pulse random size
        walk = float(st.get("pulse_amp_walk", 0.0) or 0.0) + random.uniform(-2.2, 2.2)
        walk = _clamp(walk, -amp_walk_lim, amp_walk_lim)
        st["pulse_amp_walk"] = walk
        amp_drift = 24.0 * math.sin(tnow * 0.22) + walk + random.uniform(-amp_cfg * amp_jit * 0.5, amp_cfg * amp_jit * 0.5)
        # Pump-linked intensity coupling
        pump_term = (pump - 58.0) * 0.9 * pump_mult
        amp_base = amp_cfg + amp_drift + pump_term
        st["pulse_amp"] = _clamp(amp_base, 40.0, 380.0)
        st["pulse_active_until"] = tnow + pulse_w
        st["pulse_next_t"] = next_t + period_s
        st["last_pulse_t"] = tnow
    if tnow <= float(st.get("pulse_active_until", 0.0) or 0.0):
        t0 = float(st.get("pulse_active_until", tnow) or tnow) - pulse_w
        phi = _clamp((tnow - t0) / max(0.01, pulse_w), 0.0, 1.0)
        # Narrow gaussian-like peak centered in pulse window.
        shape = math.exp(-((phi - 0.5) / 0.19) ** 2)
        dpp = float(st.get("pulse_amp", 0.0) or 0.0) * shape * low_spm_coupling
        st["dpp"] = dpp
        st["mwd_p_quiet"] = False
        return dpp
    st["dpp"] = 0.0
    st["mwd_p_quiet"] = True
    return 0.0


def _mwd_build_stand_survey_log_line(
    now: float, snap: dict, prof: dict, wuse: bool, cfg: dict, pam: float, pscale: float
) -> dict:
    """
    One NDJSON object: 95ft stand survey as a single message-log row (type mwd_survey_log)
    with survey + survey_sequence shaped like the main stream.
    """
    md = float(snap.get("md", 0.0) or 0.0)
    inc = float(snap.get("inc", 0.0) or 0.0)
    az = float(snap.get("az", 0.0) or 0.0)
    bq = float(snap.get("bq", 48000.0) or 48000.0)
    aq = float(snap.get("aq", 1.0) or 1.0)
    dipq = float(snap.get("dipq", 59.0) or 59.0)
    ttemp = float(snap.get("ttemp", 160.0) or 160.0)
    mtf = float(snap.get("mtf", 0.0) or 0.0)
    htf = float(snap.get("htf", 0.0) or 0.0)
    display_tf = float(mtf) if inc < 6.0 else float(htf)
    gamm = float(snap.get("gamm", 80.0) or 80.0)
    vib = float(snap.get("vib", 2.0) or 2.0)
    vax = float(snap.get("vax", 1.0) or 1.0)
    vlat = float(snap.get("vlat", 0.5) or 0.5)
    s_mode = str(snap.get("s_mode", "normal") or "normal")
    dpp0 = float(snap.get("dpp", 0.0) or 0.0) * pam
    spp0 = float(snap.get("spp0", 3000.0) or 3000.0)
    dpp, spp, _meta = mwd_apply_transducer(dpp0, spp0 + pscale * dpp0, now, cfg)
    _md_m = float(md) * 0.3048
    stand_len_ft = float(snap.get("stand_len", cfg.get("mwd_stand_length_ft", 95)) or 95.0)
    msg1 = (
        f"SURVEY stand={stand_len_ft:.0f}ft  "
        f"MD={md:.1f}ft  Inc={inc:.2f}  Az={az:.2f}  TF*={display_tf:.2f}  "
        f"GAM={gamm:.1f}  nT B={bq:.0f}  m/s² A={aq:.3f}  T={ttemp:.1f}F"
    )
    sseq = {
        "bit_depth_ft": round(float(md), 1),
        "inc_deg": round(inc, 2),
        "azm_deg": round(az, 2),
        "qualifiers": {
            "b_total_nT": round(bq, 0),
            "a_total": round(aq, 3),
            "dip_deg": round(dipq, 2),
        },
        "tool_temp_f": round(ttemp, 1),
        "vibration": {
            "total_g": round(vib, 2),
            "axial_g": round(vax, 2),
            "lateral_g": round(vlat, 2),
        },
        "stick_slip": {"active": s_mode == "stick_slip", "regime": s_mode},
        "toolface": {
            "mtf_deg": round(mtf, 2),
            "htf_deg": round(htf, 2),
            "display_tf_deg": round(display_tf, 2),
            "low_incl_uses_magnetic_mtf": bool(inc < 6.0),
        },
        "gamma_api": round(gamm, 1),
    }
    svy = {
        "sequence": "stand_survey_95ft_single",
        "bit_depth_ft": round(float(md), 1),
        "inc_deg": round(inc, 2),
        "azm_deg": round(az, 2),
        "dip_deg": round(dipq, 2),
        "qualifiers": {
            "b_total_nT": round(bq, 0),
            "a_total": round(aq, 3),
            "dip_deg": round(dipq, 2),
        },
        "tool_temp_f": round(ttemp, 1),
        "vibration": {
            "total_g": round(vib, 2),
            "axial_g": round(vax, 2),
            "lateral_g": round(vlat, 2),
        },
        "stick_slip": {"active": s_mode == "stick_slip", "regime": s_mode},
        "toolface": {
            "mtf_deg": round(mtf, 2),
            "htf_deg": round(htf, 2),
            "display_tf_deg": round(display_tf, 2),
        },
        "gamma_api": round(gamm, 1),
    }
    stx = mwd_get_settings()
    return {
        "v": 1,
        "t_ms": int(now * 1000.0),
        "tool": "mwd_sim",
        "type": "mwd_survey_log",
        "stand_survey": True,
        "msg": msg1,
        "mwd_log": {"line": msg1, "source": "stand_95", "as_single_row": True},
        "spp_psi": round(spp, 2),
        "dpp_mwd_psi": round(dpp, 2),
        "pump_strokes_spm": round(float(snap.get("pump", 65) or 65), 1),
        "pump_noise_psi": 0.0,
        "vibration_g": round(vib, 2),
        "md_ft": round(md, 1),
        "md_m": round(_md_m, 2),
        "inc_deg": round(inc, 2),
        "azm_deg": round(az, 2),
        "mwd_tool_messages": mwd_tool_messages_from_st(stx),
        "survey_sequence": sseq,
        "survey": svy,
        "meta": {
            "wits_rig": wuse,
            "wits_data_aligned": wuse,
            "survey": "stand_95ft_log",
            "adapter": "wits-ScarSpace-mwd-ndjson",
            "mwd_profile_id": prof.get("id"),
        },
    }


def _mwd_bus_log_tick(now: float, pump: float) -> None:
    """Throttled MWD bus / decoder style lines (surface message log)."""
    with mwd_tool_state_lock:
        t0 = float(mwd_synth.get("mwd_bus_t0", 0.0) or 0.0)
        if now - t0 < 1.45:
            return
        mwd_synth["mwd_bus_t0"] = now
    s = mwd_get_settings()
    wn = 1 + int((now * 0.4) % 99)
    pstr = f"{pump:.0f} spm" if pump else "? spm"
    mwd_tool_log_line(
        f"[MWD-TLM] w{wn:02d}  SYNC/QUAL  dthr={float(s.get('decode_threshold', 0.45)):.2f}  bps~{float(s.get('data_rate_bps', 0.5))}  {pstr}  epoch={int(s.get('programming_epoch', 0) or 0)}  OK"
    )


def _mwd_log_tool_vs_wits_tick(now: float, wuse: bool, row: dict) -> None:
    """Throttled lines in the MWD sim log: MWD tool snapshot (NDJSON) vs WITS L0 channel id + name."""
    with mwd_tool_state_lock:
        t0 = float(mwd_synth.get("mwd_sim_compare_t0", 0.0) or 0.0)
        if now - t0 < 3.6:
            return
        mwd_synth["mwd_sim_compare_t0"] = now
    t_md = float(row.get("md_ft", 0) or 0)
    t_inc = float(row.get("inc_deg", 0) or 0)
    t_azi = float(row.get("azm_deg", 0) or 0)
    t_tf = float(row.get("tf_display_deg", 0) or 0)
    t_spp = float(row.get("spp_psi", 0) or 0)
    t_dpp = float(row.get("dpp_mwd_psi", 0) or 0)
    t_gam = float(row.get("gamma_api", 0) or 0)
    t_spm = float(row.get("pump_strokes_spm", 0) or 0)
    w_aligned = bool(wuse and running and server_mode)
    mwd_tool_log_line(
        f"[SIM] MWD tool (this NDJSON) vs WITS L0  —  wits_rig={w_aligned}"
    )
    if w_aligned:
        with rig_state_lock:
            w_md = float(MD)
            w_bit = float(BIT)
            w_inc = float(INC)
            w_azi = float(AZ)
            w_surv_inc = float(SURVEY_INC)
            w_surv_azi = float(SURVEY_AZ)
            w_spp = float(STANDPIPE_PRESSURE)
            w_spm2 = float(PUMP_STROKES)
            w_gam = float(GAMMA)
        mwd_tool_log_line(
            f"  0104 Hole depth (MD) ft   WITS only: {w_md:8.2f}  (MWD `md_ft` = bit / survey depth below)"
        )
        mwd_tool_log_line(
            f"  0108 Bit depth  md_ft     tool: {t_md:8.2f}  |  WITS: {w_bit:8.2f}  Δ {abs(t_md - w_bit):.3f} ft"
        )
        mwd_tool_log_line(
            f"  0110 Continuous Inc °      tool: {t_inc:8.3f}  |  WITS: {w_inc:8.3f}  Δ {abs(t_inc - w_inc):.4f}°"
        )
        d_azi = abs(((t_azi - w_azi) + 180.0) % 360.0 - 180.0)
        mwd_tool_log_line(
            f"  0111 Continuous Az °       tool: {t_azi:8.3f}  |  WITS: {w_azi:8.3f}  Δ {d_azi:.4f}°"
        )
        mwd_tool_log_line(
            f"  0107 Survey Inc °          WITS: {w_surv_inc:8.3f}  |  0109 Survey Az: {w_surv_azi:8.3f}"
        )
        mwd_tool_log_line(
            f"  0132/0135 SPP+spm         tool: {t_spp:7.0f} psi, {t_spm:4.1f} spm  |  WITS: {w_spp:7.0f} psi, {w_spm2:4.1f} spm  ΔSpp {abs(t_spp - w_spp):.2f}"
        )
        mwd_tool_log_line(
            f"  0144 Gamma + MWD DPP      GAM tool {t_gam:5.1f}  WITS {w_gam:5.1f}  |  DPP (MWD) {t_dpp:6.2f} psi  TF* {t_tf:6.1f}°"
        )
    else:
        mwd_tool_log_line(
            f"  WITS rig not aligned here — start WITS + check “Align MWD to WITS” for 0104–0144 side-by-side"
        )
        mwd_tool_log_line(
            f"  Tool (NDJSON)  md_ft {t_md:8.2f} ft  Inc {t_inc:6.2f}°  Az {t_azi:6.2f}°  SPP {t_spp:7.0f}  DPP {t_dpp:6.2f}  GAM {t_gam:5.1f}  spm {t_spm:4.1f}"
        )


def _mwd_effective_continuous_pulse(st0: dict, cfg: dict) -> bool:
    """True = skip startup FSM (instant run). UI/runtime flag OR tool session True wins."""
    return bool(cfg.get("continuous_pulse_mode", False)) or bool(st0.get("continuous_pulse_mode", False))


# Axon / PulseAI: startup survey words in downhole order (one value at a time in message log + NDJSON).
MWD_STARTUP_SURVEY_SEQ: tuple[str, ...] = (
    "Survey Inclination",
    "Survey Azimuth",
    "Survey Dip Angle",
    "Total Magnetic Field",
    "Total Gravity Field",
    "Tool Temperature",
)
MWD_PUMPS_OFF_HOLD_S = 5.0
MWD_PUMPS_RAMP_S = 2.5
MWD_PUMPS_ON_SPM = 62.0
# Graceful pumps-down before full flatline (re-sync / stand survey) — tapers pulses + SPP coupling.
MWD_PUMPS_STAGE_DOWN_S = 4.0
# NDJSON DPP smoothing: higher tracks pulse crests toward pulse_amp (0.34 overly muted ~100 psi reads at 250-class amps).
MWD_DPP_TELEM_SMOOTH_ALPHA = 0.62
# EMA per snapshot toward target pulse/SPP coupling (higher = snappier at ~2–8 Hz send rates).
MWD_SURFACE_GAIN_EMA_ALPHA = 0.16


def _mwd_smoothstep(u: float) -> float:
    u = _clamp(float(u), 0.0, 1.0)
    return u * u * (3.0 - 2.0 * u)


def _mwd_pulse_surface_targets(st: dict, now: float) -> tuple[float, float]:
    """
    Industry-style surface coupling: (pulse_path_gain, spp_ripple_gain) in [0,1].
    Drives gradual mud-pulse visibility + standpipe micro-undulation vs hard on/off.
    """
    stage = str(st.get("sync_stage", "run") or "run")
    spm = float(st.get("pump", 0.0) or 0.0)
    on_sp = max(6.0, float(MWD_PUMPS_ON_SPM))
    if stage == "pumps_staging_down":
        dur = max(0.4, float(MWD_PUMPS_STAGE_DOWN_S))
        t0 = float(st.get("staging_t0", now) or now)
        u = _clamp((now - t0) / dur, 0.0, 1.0)
        su = _mwd_smoothstep(u)
        g0 = float(st.get("staging_gain_start", 1.0) or 1.0)
        g = g0 * (1.0 - su)
        return (max(0.0, min(1.0, g)), max(0.0, min(1.0, g)))
    if stage == "pumps_off":
        return (0.0, 0.0)
    if stage == "pumps_ramp":
        # Pulses/ripple return behind flow — smoothstep on SPM fraction.
        ur = _clamp(spm / on_sp, 0.0, 1.0)
        g = _mwd_smoothstep(ur)
        g = 0.12 * ur + 0.88 * g
        return (max(0.0, min(1.0, g)), max(0.0, min(1.0, 0.15 + 0.85 * g)))
    if stage in ("sync_pulses", "synced", "survey_sequence", "run"):
        return (1.0, 1.0)
    return (1.0, 1.0)


def _mwd_update_surface_gain_ema(st: dict, now: float) -> tuple[float, float]:
    """Writes pulse_surface_gain_ema / spp_ripple_gain_ema on st; returns (pe, se)."""
    pt, stg = _mwd_pulse_surface_targets(st, now)
    a = float(MWD_SURFACE_GAIN_EMA_ALPHA)
    pe0 = float(st.get("pulse_surface_gain_ema", pt) or pt)
    se0 = float(st.get("spp_ripple_gain_ema", stg) or stg)
    pe = pe0 + a * (pt - pe0)
    se = se0 + a * (stg - se0)
    st["pulse_surface_gain_ema"] = pe
    st["spp_ripple_gain_ema"] = se
    return (pe, se)


def _mwd_decode_quality_stage_mul(stage: str) -> float:
    s = str(stage or "")
    if s == "pumps_staging_down":
        return 0.35
    if s in ("pumps_off", "pumps_ramp"):
        return 0.28
    if s == "sync_pulses":
        return 0.58
    if s == "synced":
        return 0.72
    if s == "survey_sequence":
        return 0.85
    return 1.0


def _mwd_default_ndjson_sim_ch(rop: float) -> dict:
    """Baseline decoded-channel snapshot for standalone NDJSON sim (updated once per sim tick)."""
    return {
        "inc": 8.0,
        "az": 90.0,
        "mtf": 87.0,
        "htf": 89.0,
        "bq": 48000.0,
        "aq": 1.0,
        "dipq": 59.0,
        "ttemp": 165.0,
        "gamm": 80.0,
        "vib_t": 2.0,
        "s_mode": "normal",
        "r_rpm": 110.0,
        "r_tq": 6.0,
        "r_wob": 20.0,
        "r_rop": float(rop),
        "spp0": 3000.0,
    }


def _mwd_ndjson_sim_should_advance_telemetry(sync_stage: str, st0: dict, cfg: dict, wuse: bool) -> bool:
    """
    Standalone sim only (not WITS-aligned): advance incl/az/TF/etc. on each *sim tick*, and only in run.
    Prevents high-rate NDJSON polling from smearing telemetry while sync_stage is still acquiring lock.
    """
    if wuse:
        return True
    if _mwd_effective_continuous_pulse(st0, cfg):
        return True
    return str(sync_stage or "") == "run"


def _mwd_seed_ndjson_sim_ch_from_survey_target(st: dict, rop: float) -> None:
    """When startup survey finishes, align frozen samples with last survey targets (no jump back to pre-sync values)."""
    tgt = st.get("survey_seq_target")
    ch = st.get("ndjson_sim_ch")
    if not isinstance(ch, dict):
        ch = _mwd_default_ndjson_sim_ch(rop)
    if isinstance(tgt, dict):
        ch["inc"] = float(tgt.get("inc", ch["inc"]))
        ch["az"] = float(tgt.get("az", ch["az"]))
        ch["mtf"] = float(tgt.get("mtf", ch["mtf"]))
        ch["htf"] = float(tgt.get("htf", ch["htf"]))
        ch["bq"] = float(tgt.get("bq", ch["bq"]))
        ch["aq"] = float(tgt.get("aq", ch["aq"]))
        ch["dipq"] = float(tgt.get("dipq", ch["dipq"]))
        ch["ttemp"] = float(tgt.get("ttemp", ch["ttemp"]))
        ch["gamm"] = float(tgt.get("gamm", ch["gamm"]))
        ch["s_mode"] = str(tgt.get("s_mode", ch["s_mode"]) or ch["s_mode"])
        vax = float(tgt.get("vax", 1.0))
        vlat = float(tgt.get("vlat", 1.0))
        ch["vib_t"] = float(max(0.12, math.sqrt(vax * vax + vlat * vlat)))
    ch["r_rop"] = float(rop)
    st["ndjson_sim_ch"] = ch


def _mwd_sync_sequence_step(st: dict, st0: dict, hz: float, now: float) -> tuple[bool, float]:
    """
    Startup realism sequence for PulseAI:
    pumps OFF → ramp SPM → 4 sync pulses → sync lock → survey sequence (words) → run messages.
    Returns (handled, dpp_override).
    """
    if _mwd_effective_continuous_pulse(st0, mwd_runtime):
        # Production-like continuous telemetry: do not inject startup/re-sync flatline phases.
        stage_now = str(st.get("sync_stage", "run") or "run")
        if stage_now != "run":
            st["sync_stage"] = "run"
            st["sync_stage_t0"] = now
            st["sync_pulse_idx"] = 0
            st["sync_pulse_on"] = False
            st["sync_next_t"] = 0.0
            st["survey_seq_idx"] = 0
            st["survey_seq_next_t"] = 0.0
            st["survey_seq_item"] = None
            st.pop("staging_t0", None)
            st.pop("staging_pump_start", None)
            st.pop("staging_gain_start", None)
            st["pulse_surface_gain_ema"] = 1.0
            st["spp_ripple_gain_ema"] = 1.0
        return (False, 0.0)

    stage = str(st.get("sync_stage", "pumps_off") or "pumps_off")
    if stage == "pumps_staging_down":
        dur = max(0.4, float(MWD_PUMPS_STAGE_DOWN_S))
        t0 = float(st.get("staging_t0", now) or now)
        u = _clamp((now - t0) / dur, 0.0, 1.0)
        su = _mwd_smoothstep(u)
        p0 = float(st.get("staging_pump_start", 65.0) or 65.0)
        st["pump"] = max(0.0, p0 * (1.0 - su))
        if u >= 1.0 - 1e-9:
            st["sync_stage"] = "pumps_off"
            st["sync_stage_t0"] = now
            st["pump"] = 0.0
            st["sync_wait_logged"] = False
            mwd_tool_log_line("[MWD SYNC] pumps OFF — surface standby (mud pulse energy faded)")
        # Let pulse train decay via SPM + surface gain EMA (no hard handled DPP).
        return (False, 0.0)
    if stage == "pumps_off":
        st["pump"] = 0.0
        st["sync_stage_t0"] = float(st.get("sync_stage_t0", 0.0) or now)
        if not st.get("sync_wait_logged", False):
            mwd_tool_log_line("[MWD SYNC] pumps OFF — surface standby (no mud pulse decode)")
            st["sync_wait_logged"] = True
        if now - float(st["sync_stage_t0"]) >= MWD_PUMPS_OFF_HOLD_S:
            st["sync_stage"] = "pumps_ramp"
            st["sync_stage_t0"] = now
            st["sync_wait_logged"] = False
            mwd_tool_log_line("[MWD SYNC] pumps ramping up — bringing SPM online for sync")
        return (True, 0.0)
    if stage == "pumps_ramp":
        t0 = float(st.get("sync_stage_t0", now) or now)
        elapsed = now - t0
        ramp_s = max(0.35, float(MWD_PUMPS_RAMP_S))
        if elapsed >= ramp_s:
            st["pump"] = float(MWD_PUMPS_ON_SPM)
            st["sync_stage"] = "sync_pulses"
            st["sync_stage_t0"] = now
            st["sync_pulse_idx"] = 0
            st["sync_pulse_on"] = False
            st["sync_next_t"] = now + 0.12
            mwd_tool_log_line("[MWD SYNC] start sync pattern — 4 sync pulses")
        else:
            u = min(1.0, max(0.0, elapsed / ramp_s))
            st["pump"] = u * float(MWD_PUMPS_ON_SPM)
        # Pulse train + gradual coupling via surface gain (not flatlined here).
        return (False, 0.0)
    if stage == "sync_pulses":
        bps = max(0.12, min(2.0, float(st0.get("data_rate_bps", 0.5) or 0.5)))
        sym_t = 1.0 / bps
        p_w = _clamp(float(st0.get("pulse_width_s", 0.5) or 0.5), 0.16, min(0.95, sym_t * 0.92))
        q_w = max(0.06, sym_t - p_w)
        if now >= float(st.get("sync_next_t", now) or now):
            if not bool(st.get("sync_pulse_on", False)):
                st["sync_pulse_on"] = True
                st["sync_next_t"] = now + p_w
                mwd_tool_log_line(f"[MWD SYNC] sync pulse {int(st.get('sync_pulse_idx', 0)) + 1}/4")
            else:
                st["sync_pulse_on"] = False
                st["sync_pulse_idx"] = int(st.get("sync_pulse_idx", 0) or 0) + 1
                st["sync_next_t"] = now + q_w
                if int(st["sync_pulse_idx"]) >= 4:
                    st["sync_stage"] = "synced"
                    st["sync_stage_t0"] = now
                    st["survey_seq_idx"] = 0
                    st["survey_seq_next_t"] = now + 0.55
                    st["tool_msg_idx"] = 0
                    st["tool_msg_next_t"] = now + 2.5
                    mwd_tool_log_line("[MWD SYNC] tool is synced")
                    mwd_tool_log_line("[MWD MSG] tool message 1")
        amp = 232.0 + 36.0 * random.random()
        return (True, amp if bool(st.get("sync_pulse_on", False)) else 0.0)
    if stage == "synced":
        if now - float(st.get("sync_stage_t0", now) or now) >= 0.15:
            st["sync_stage"] = "survey_sequence"
            st["survey_seq_idx"] = 0
            st["survey_seq_next_t"] = now + 0.45
            st["_survey_rx_log_item"] = None
            mwd_tool_log_line(
                "[MWD SURVEY] survey word sequence — INC → AZI → DIP → MAG (nT) → GRAVITY (G) → TEMP (°F)"
            )
        return (False, 0.0)
    if stage == "survey_sequence":
        seq = MWD_STARTUP_SURVEY_SEQ
        i = int(st.get("survey_seq_idx", 0) or 0)
        nt = float(st.get("survey_seq_next_t", now) or now)
        if i < len(seq) and now >= nt:
            st["survey_seq_item"] = seq[i]
            st["survey_seq_idx"] = i + 1
            st["survey_seq_next_t"] = now + 0.95
        if int(st.get("survey_seq_idx", 0) or 0) >= len(seq):
            rop_seed = max(0.0, float(mwd_runtime.get("mwd_rop_ft_hr", 38.0) or 38.0))
            _mwd_seed_ndjson_sim_ch_from_survey_target(st, rop_seed)
            st["sync_stage"] = "run"
            st["tool_msg_next_t"] = now + 2.2
            st["tool_msg_idx"] = 1
            st["survey_seq_item"] = None
            st["_survey_rx_log_item"] = None
            mwd_tool_log_line("[MWD SURVEY] survey sequence complete — continuous telemetry")
            mwd_tool_log_line("[MWD MSG] tool message 2")
        # Keep pulses running while survey words land (INC→AZI→DIP→BTOTAL→GTOTAL→TEMP).
        return (False, 0.0)
    if stage == "run":
        nt = float(st.get("tool_msg_next_t", 0.0) or 0.0)
        if now >= nt:
            st["tool_msg_idx"] = 1 + (int(st.get("tool_msg_idx", 1) or 1) % 2)
            mwd_tool_log_line(f"[MWD MSG] tool message {int(st['tool_msg_idx'])}")
            st["tool_msg_next_t"] = now + 4.0 + random.uniform(-0.5, 0.7)
        return (False, 0.0)
    return (False, 0.0)


def _build_surface_mwd_log_line(sync_stage: str, survey_item: str | None, row: dict, shock_g: float) -> str:
    """One concise log line per NDJSON row for Axon message log."""
    md_ft = float(row.get("md_ft", 0.0) or 0.0)
    tf = float(row.get("tf_display_deg", 0.0) or 0.0)
    inc = float(row.get("inc_deg", 0.0) or 0.0)
    az = float(row.get("azm_deg", 0.0) or 0.0)
    spp = float(row.get("spp_psi", 0.0) or 0.0)
    dpp = float(row.get("dpp_mwd_psi", 0.0) or 0.0)
    spm = float(row.get("pump_strokes_spm", 0.0) or 0.0)
    gam = float(row.get("gamma_api", 0.0) or 0.0)
    _ss_row = row.get("survey_sequence") if isinstance(row.get("survey_sequence"), dict) else {}
    _sv_row = row.get("survey") if isinstance(row.get("survey"), dict) else {}
    ttf = float(
        _ss_row.get("tool_temp_f")
        or _sv_row.get("tool_temp_f")
        or (row.get("pulseai") or {}).get("tool_temp_f")
        or 0.0
    )
    q = row.get("survey_sequence", {}) if isinstance(row.get("survey_sequence"), dict) else {}
    qv = q.get("qualifiers", {}) if isinstance(q, dict) else {}
    dip = float(qv.get("dip_deg", 0.0) or 0.0) if isinstance(qv, dict) else 0.0
    btot = float(qv.get("b_total_nT", 0.0) or 0.0) if isinstance(qv, dict) else 0.0
    gtot = float(qv.get("a_total", 0.0) or 0.0) if isinstance(qv, dict) else 0.0
    vib = q.get("vibration", {}) if isinstance(q, dict) else {}
    vax = float(vib.get("axial_g", 0.0) or 0.0) if isinstance(vib, dict) else 0.0
    vlat = float(vib.get("lateral_g", 0.0) or 0.0) if isinstance(vib, dict) else 0.0
    pumps = "ON" if spm >= 4.0 else "OFF"
    stage = (sync_stage or "run").strip()
    if stage == "pumps_staging_down":
        return f"[MWD SYNC] staging pumps down · SPM {spm:.1f} · pulse coupling fading · SPP {spp:.0f} psi"
    if stage == "pumps_off":
        return f"[MWD SYNC] pumps OFF · SPM {spm:.1f} · SPP {spp:.0f} psi · DPP {dpp:.2f} psi"
    if stage == "pumps_ramp":
        return f"[MWD SYNC] pumps ramping up · SPM {spm:.1f} · SPP {spp:.0f} psi"
    if stage == "sync_pulses":
        return f"[MWD SYNC] sync pattern active · pumps {pumps} · DPP {dpp:.2f} psi"
    if stage == "survey_sequence":
        itm = (survey_item or "").strip()
        if itm == "Survey Inclination":
            return f"[MWD SURVEY] INC · {inc:.2f}° · MD {md_ft:.1f} ft · SPM {spm:.1f}"
        if itm == "Survey Azimuth":
            return f"[MWD SURVEY] AZI · {az:.2f}° · Inc {inc:.2f}°"
        if itm == "Survey Dip Angle":
            return f"[MWD SURVEY] DIP · {dip:.2f}° · Az {az:.2f}°"
        if itm == "Total Magnetic Field":
            return f"[MWD SURVEY] MAG · B {btot:.0f} nT · Dip {dip:.2f}°"
        if itm == "Total Gravity Field":
            return f"[MWD SURVEY] GRAVITY · G {gtot:.3f} · B {btot:.0f} nT"
        if itm == "Tool Temperature":
            return f"[MWD SURVEY] TEMP · {ttf:.1f} °F · G {gtot:.3f}"
        return (
            f"[MWD SURVEY] {itm or 'sequence'} · MD {md_ft:.1f} ft · Inc {inc:.2f} · Az {az:.2f} · Dip {dip:.2f}° · "
            f"B {btot:.0f} nT · G {gtot:.3f} · TF {tf:.2f}° · T {ttf:.1f}F · Shock {shock_g:.2f} g · "
            f"Vax {vax:.2f} g · Vlat {vlat:.2f} g · GAM {gam:.1f}"
        )
    return (
        f"[MWD RUN] pumps {pumps} · MD {md_ft:.1f} ft · TF {tf:.2f}° · Inc {inc:.2f} · Az {az:.2f} · "
        f"DPP {dpp:.2f} psi · SPP {spp:.0f} psi · GAM {gam:.1f}"
    )


def mwd_build_one_snapshot(now: float) -> dict:
    """Assemble one NDJSON record for MWD tool clients and UI plot."""
    global mwd_last_survey_emit_t
    with mwd_tool_state_lock:
        _qline = mwd_synth.get("mwd_queued_line")
        _force_wits_conn_survey = bool(mwd_synth.get("mwd_force_wits_connection_survey", False))
    if isinstance(_qline, dict):
        with mwd_tool_state_lock:
            mwd_synth["mwd_queued_line"] = None
        return _qline
    cfg = mwd_runtime
    prof = mwd_active_profile_spec()
    pnm = float(prof.get("pump_noise_mul", 1.0) or 1.0)
    pcm = float(prof.get("spp_coupling_mul", 1.0) or 1.0)
    pam = float(prof.get("pulse_amplitude_mul", 1.0) or 1.0)
    gmm = float(prof.get("gamma_mul", 1.0) or 1.0)
    vmm = float(prof.get("vibration_mul", 1.0) or 1.0)
    st0 = mwd_get_settings()
    pump_j = random.gauss(0.0, max(0.0, float(cfg.get("pump_noise_psi", 20.0)) * pnm))
    wuse = bool(running and server_mode) and bool(
        cfg.get("align_mwd_to_wits", cfg.get("use_wits_rig", True))
    )
    _wits_conn_seq = False
    if wuse:
        with rig_state_lock:
            _wits_conn_seq = bool(wits_connection_sequence_active)
    pscale = max(0.0, float(cfg.get("spp_to_pulse", 0.12)) * pcm)
    dpp = 0.0
    spp0 = 3000.0
    md = 0.0
    pump = 65.0
    inc = 8.0
    az = 90.0
    bq = 48000.0
    aq = 1.0
    dipq = 59.0
    ttemp = 165.0
    svy_type = "none"
    _wits_conn_survey_emit = False
    mtf = 0.0
    htf = 0.0
    gamm = 80.0
    vib_t = 2.0
    s_mode = "normal"
    r_rpm = 130.0
    r_tq = 8.0
    r_wob = 25.0
    r_rop = 50.0
    if wuse:
        with rig_state_lock:
            dpp = float(PULSE_HEIGHT) * pam
            spp0 = float(STANDPIPE_PRESSURE)
            pump = float(PUMP_STROKES)
            md = float(BIT)
            inc = float(SURVEY_INC)
            az = float(SURVEY_AZ)
            bq = float(SURVEY_QUAL_BTOTAL_NT)
            aq = float(SURVEY_QUAL_ATOTAL)
            dipq = float(SURVEY_QUAL_DIP)
            ttemp = float(SURVEY_TOOL_TEMP)
            mtf = float(_normalize_angle_deg(MTF))
            htf = float(_normalize_angle_deg(HTF))
            gamm = float(GAMMA) * gmm
            vib_t = float(VIBRATION) * vmm
            s_mode = str(sim_mode)
            r_rpm = float(TABLE_RPM)
            r_tq = float(TORQUE)
            r_wob = float(WOB)
            r_rop = float(ROP)
        with mwd_tool_state_lock:
            if _mwd_effective_continuous_pulse(st0, cfg):
                mwd_synth["sync_stage"] = "run"
                mwd_synth["wits_rig_sync_armed"] = True
            elif pump >= 5.0:
                mwd_synth["wits_rig_sync_armed"] = True
                mwd_synth["sync_stage"] = "run"
            elif bool(mwd_synth.get("wits_rig_sync_armed")):
                mwd_synth["sync_stage"] = "run"
    else:
        hzs = max(0.25, float(cfg.get("mwd_send_hz", 0.5) or 0.5))
        tickp = 1.0 / hzs
        rop = max(0.0, float(cfg.get("mwd_rop_ft_hr", 38.0) or 0.0))
        stand = max(1.0, float(cfg.get("mwd_stand_length_ft", 95.0) or 95.0))
        stand_jit = _clamp(float(cfg.get("mwd_stand_length_jitter_pct", 0.25) or 0.0), 0.0, 0.8)
        hold_s = max(0.0, float(cfg.get("mwd_stand_survey_hold_s", 3.5) or 0.0))
        st_surv = bool(cfg.get("mwd_enable_stand_survey", False)) and (
            not _mwd_effective_continuous_pulse(st0, cfg)
        )
        quick = bool(cfg.get("mwd_step_quick", False))
        in_h0 = False
        with mwd_tool_state_lock:
            st = mwd_synth
            st.setdefault("next_survey_ft", stand)
            tpr = float(st.get("mwd_t_prev", 0.0) or 0.0)
            if tpr <= 0.0 or tpr > now + 0.1:
                tpr = now
            dt = min(max(now - tpr, 0.0), 0.12)
            st["mwd_t_prev"] = now
            st["mwd_t_accum"] = float(st.get("mwd_t_accum", 0.0) or 0.0) + dt
            u_til = float(st.get("stand_survey_until", 0.0) or 0.0)
            in_h0 = (u_til > now) and bool(st.get("in_stand_survey", False))
            was_h = bool(st.get("mwd_in_stand_hold", False))
            st["mwd_in_stand_hold"] = in_h0
            if st_surv and was_h and (not in_h0) and st.get("stand_emit_armed", False):
                snap0 = st.get("stand_survey_snap") or {}
                st["stand_emit_armed"] = False
                st["in_stand_survey"] = False
                st["stand_survey_until"] = 0.0
                svy_row = _mwd_build_stand_survey_log_line(now, snap0, prof, wuse, cfg, pam, pscale)
                mwd_tool_log_line(f"[MWD] {str(snap0.get('line', 'stand survey'))[:200]}")
                return svy_row
            if in_h0:
                mdf = float(st.get("md_freeze", st.get("md", 0.0)) or 0.0)
                mwd_synth["md"] = mdf
                md = mdf
                dpp = (0.08 + 0.2 * random.random()) * 4.0
                mwd_synth["dpp"] = dpp / max(pam, 0.01)
                inc = float(st.get("ss_inc", 8.0) or 8.0)
                az = float(st.get("ss_az", 90.0) or 90.0)
                bq = float(st.get("ss_bq", 48000.0) or 48000.0)
                aq = float(st.get("ss_aq", 1.0) or 1.0)
                dipq = float(st.get("ss_dipq", 59.0) or 59.0)
                ttemp = float(st.get("ss_ttemp", 160.0) or 160.0)
                mtf = float(st.get("ss_mtf", 0.0) or 0.0)
                htf = float(st.get("ss_htf", 0.0) or 0.0)
                spp0 = float(st.get("ss_spp0", 3000.0) or 3000.0)
                pump = float(st.get("ss_pump", 65.0) or 65.0)
                gamm = float(st.get("ss_gam", 80.0) or 80.0) * gmm
                vib_t = float(st.get("ss_vib", 2.0) or 2.0) * vmm
                s_mode = str(st.get("ss_smode", "normal") or "normal")
                r_rpm = float(st.get("ss_r_rpm", 110.0) or 110.0)
                r_tq = float(st.get("ss_r_tq", 6.0) or 6.0)
                r_wob = float(st.get("ss_r_wob", 20.0) or 20.0)
                r_rop = float(st.get("ss_r_rop", rop) or rop)
            else:
                if float(mwd_synth.get("mwd_t_accum", 0) or 0) >= tickp - 1e-12:
                    mwd_synth["mwd_t_accum"] = float(mwd_synth.get("mwd_t_accum", 0) or 0) - tickp
                    _handled_boot, _dpp_boot = _mwd_sync_sequence_step(mwd_synth, st0, hzs, now)
                    if _handled_boot:
                        mwd_synth["dpp"] = float(_dpp_boot) / max(pam, 0.01)
                    else:
                        _mwd_synth_pulse_advance(quick, st0, hzs)
                    mdp = (rop / 3600.0) * tickp
                    md0 = float(mwd_synth.get("md", 0) or 0) + mdp
                    mwd_synth["md"] = min(60000.0, max(0.0, md0))
                    ftx = float(mwd_synth.get("ft_since_survey", 0) or 0) + mdp
                    next_ft = max(1.0, float(mwd_synth.get("next_survey_ft", stand) or stand))
                    if st_surv and ftx + 1e-8 >= next_ft:
                        mdf0 = float(mwd_synth.get("md", 0) or 0)
                        mwd_synth["ft_since_survey"] = max(0.0, ftx - next_ft)
                        mwd_synth["stand_survey_until"] = 0.0
                        mwd_synth["in_stand_survey"] = False
                        mwd_synth["md_freeze"] = None
                        mwd_synth["dpp"] = 0.0
                        mwd_synth["dpp_out"] = 0.0
                        mwd_synth["mwd_t_pulse"] = 0.0
                        mwd_synth["pulse_active_until"] = 0.0
                        mwd_synth["pulse_next_t"] = now + 0.25
                        mwd_synth["stand_emit_armed"] = False
                        mwd_synth["mwd_t_accum"] = 0.0
                        mwd_synth["sync_stage"] = "pumps_staging_down"
                        mwd_synth["staging_t0"] = now
                        mwd_synth["staging_pump_start"] = float(mwd_synth.get("pump", 65.0) or 65.0)
                        mwd_synth["staging_gain_start"] = float(
                            mwd_synth.get("pulse_surface_gain_ema", 1.0) or 1.0
                        )
                        mwd_synth["sync_stage_t0"] = now
                        mwd_synth["pump"] = float(mwd_synth.get("pump", 65.0) or 65.0)
                        mwd_synth["sync_wait_logged"] = False
                        mwd_synth["sync_pulse_idx"] = 0
                        mwd_synth["sync_pulse_on"] = False
                        mwd_synth["sync_next_t"] = 0.0
                        mwd_synth["survey_seq_idx"] = 0
                        mwd_synth["survey_seq_next_t"] = 0.0
                        mwd_synth["survey_seq_item"] = None
                        mwd_synth["survey_seq_anchor"] = None
                        mwd_synth["survey_seq_target"] = None
                        mwd_tool_log_line("[MWD SYNC] survey point — staging pumps down, then re-sync sequence")
                        sb = float(mwd_synth.get("spp_base", 3000) or 3000) + random.uniform(-2, 2)
                        pk = _clamp(float(mwd_synth.get("pump", 65) or 65) + random.uniform(-0.5, 0.5), 40, 80)
                        inc0 = 8.0 + random.uniform(-0.4, 0.4)
                        hsg0 = float(mwd_synth.get("hsg", 90.0) or 90.0)
                        az0 = _normalize_angle_deg(hsg0 + random.uniform(-0.7, 0.7))
                        mwd_synth["hsg"] = az0
                        mtf0 = float(_normalize_angle_deg(az0 + random.uniform(-5.0, 5.0)))
                        htf0 = float(_normalize_angle_deg(az0 + random.uniform(-2.5, 2.5)))
                        bq0 = 48000.0 + random.uniform(-200, 200)
                        aq0 = 1.0 + random.uniform(-0.04, 0.04)
                        dq0 = 59.0 + random.uniform(-0.35, 0.35)
                        tt0 = 160.0 + random.uniform(0, 6.0)
                        mwd_synth["ss_inc"] = inc0
                        mwd_synth["ss_az"] = az0
                        mwd_synth["ss_mtf"] = mtf0
                        mwd_synth["ss_htf"] = htf0
                        mwd_synth["ss_bq"] = bq0
                        mwd_synth["ss_aq"] = aq0
                        mwd_synth["ss_dipq"] = dq0
                        mwd_synth["ss_ttemp"] = tt0
                        mwd_synth["ss_spp0"] = sb
                        mwd_synth["ss_pump"] = pk
                        gam0 = _clamp(78.0 + 6.0 * math.sin(now * 0.18) + random.uniform(-2.5, 2.5), 20, 220) * gmm
                        v0 = (
                            _clamp(
                                1.35 + 0.55 * abs(math.sin(now * 1.05)) + random.uniform(-0.12, 0.12),
                                0.12,
                                7.8,
                            )
                        ) * vmm
                        ssm0 = "stick_slip" if (int(now) % 24) < 2 else "normal"
                        mwd_synth["ss_gam"] = gam0
                        mwd_synth["ss_vib"] = v0
                        mwd_synth["ss_smode"] = ssm0
                        jn0 = 0.04 * max(0.2, v0) + 0.02
                        vaxs = v0 * 0.55 + 0.18 * float(ssm0 == "stick_slip") + random.gauss(0.0, jn0)
                        vl0 = v0 * 0.45 + 0.4 * float(ssm0 == "stick_slip") + random.gauss(0.0, jn0 * 1.1)
                        k0 = v0 / max(0.01, math.sqrt(vaxs * vaxs + vl0 * vl0))
                        mwd_synth["ss_vax"] = _clamp(vaxs * k0, 0.05, 8.5)
                        mwd_synth["ss_vlat"] = _clamp(vl0 * k0, 0.05, 8.5)
                        disptf0 = mtf0 if inc0 < 6.0 else htf0
                        line0 = (
                            f"SURVEY stand {next_ft:.0f}ft  MD {mdf0:.1f}ft  Inc {inc0:.2f}  "
                            f"Az {az0:.1f}  TF* {disptf0:.1f}  GAM {gam0:.0f}  nT {bq0:.0f}  T {tt0:.0f}F"
                        )
                        mwd_synth["stand_survey_snap"] = {
                            "line": line0,
                            "md": mdf0,
                            "dpp": 0.0,
                            "spp0": sb,
                            "pump": pk,
                            "inc": inc0,
                            "az": az0,
                            "mtf": mtf0,
                            "htf": htf0,
                            "bq": bq0,
                            "aq": aq0,
                            "dipq": dq0,
                            "ttemp": tt0,
                            "gamm": gam0,
                            "vib": v0,
                            "vax": mwd_synth["ss_vax"],
                            "vlat": mwd_synth["ss_vlat"],
                            "s_mode": ssm0,
                            "stand_len": next_ft,
                        }
                        mwd_synth["ss_r_rpm"] = 110.0 + 25.0 * abs(math.sin(now * 0.2))
                        mwd_synth["ss_r_tq"] = 6.0 + 3.0 * random.random() + 0.5 * float(
                            ssm0 == "stick_slip"
                        )
                        mwd_synth["ss_r_wob"] = 20.0 + 8.0 * random.random()
                        mwd_synth["ss_r_rop"] = rop
                        mwd_synth["mwd_sine_q_end"] = now
                        mwd_synth["mwd_t_prev"] = now
                        mwd_synth["mwd_t_accum"] = 0.0
                        mwd_synth["next_survey_ft"] = max(20.0, stand * (1.0 + random.uniform(-stand_jit, stand_jit)))
                    mwd_synth["ft_since_survey"] = ftx
                    _boot_st_tick = str(mwd_synth.get("sync_stage", "run") or "run")
                    if _boot_st_tick in ("pumps_off", "pumps_ramp", "pumps_staging_down"):
                        pass
                    elif _boot_st_tick != "run":
                        _pt = float(mwd_synth.get("pump", MWD_PUMPS_ON_SPM) or MWD_PUMPS_ON_SPM)
                        _pt = _clamp(_pt + random.uniform(-0.5, 0.5), 38.0, 82.0)
                        mwd_synth["pump"] = _pt
                    else:
                        _pt = float(mwd_synth.get("pump", 65.0) or 65.0) + random.uniform(-1, 1)
                        mwd_synth["spp_base"] = _clamp(
                            2800.0
                            + random.uniform(-1.0, 1.0)
                            + 0.02 * max(0.0, float(mwd_synth.get("md", 0) or 0)) * 0.01,
                            2400.0,
                            4000.0,
                        )
                        mwd_synth["pump"] = _clamp(_pt, 40.0, 80.0)
                    if _mwd_ndjson_sim_should_advance_telemetry(_boot_st_tick, st0, cfg, wuse):
                        inc_tick = 8.0 + random.uniform(-0.4, 0.4)
                        hsg_prev = mwd_synth.get("hsg", 90.0)
                        az_tick = _normalize_angle_deg(float(hsg_prev) + random.uniform(-0.8, 0.8))
                        mwd_synth["hsg"] = az_tick
                        bq_tick = 48000.0 + random.uniform(-200, 200)
                        aq_tick = 1.0 + random.uniform(-0.04, 0.04)
                        dipq_tick = 59.0 + random.uniform(-0.4, 0.4)
                        ttemp_tick = 160.0 + random.uniform(0, 8)
                        spp0_tick = float(mwd_synth.get("spp_base", 3000.0) or 3000.0) + random.uniform(-3, 3)
                        mtf_tick = float(_normalize_angle_deg(az_tick + random.uniform(-6.0, 6.0)))
                        htf_tick = float(_normalize_angle_deg(az_tick + random.uniform(-3.0, 3.0)))
                        gamm_tick = (
                            _clamp(
                                78.0 + 6.0 * math.sin(now * 0.18) + random.uniform(-2.5, 2.5),
                                20,
                                220,
                            )
                            * gmm
                        )
                        ss2 = (int(now) % 24) < 2
                        s_mode_tick = "stick_slip" if ss2 else "normal"
                        vib_t_tick = (
                            _clamp(
                                1.35
                                + 0.55 * abs(math.sin(now * 1.05))
                                + (1.55 if s_mode_tick == "stick_slip" else 0.0)
                                + random.uniform(-0.12, 0.12),
                                0.12,
                                7.8,
                            )
                        ) * vmm
                        r_rpm_tick = 110.0 + 25.0 * abs(math.sin(now * 0.2)) + random.uniform(-2, 2)
                        r_tq_tick = 6.0 + 3.0 * random.random() + 0.5 * float(s_mode_tick == "stick_slip")
                        r_wob_tick = 20.0 + 8.0 * random.random()
                        mwd_synth["ndjson_sim_ch"] = {
                            "inc": inc_tick,
                            "az": az_tick,
                            "mtf": mtf_tick,
                            "htf": htf_tick,
                            "bq": bq_tick,
                            "aq": aq_tick,
                            "dipq": dipq_tick,
                            "ttemp": ttemp_tick,
                            "gamm": gamm_tick,
                            "vib_t": vib_t_tick,
                            "s_mode": s_mode_tick,
                            "r_rpm": r_rpm_tick,
                            "r_tq": r_tq_tick,
                            "r_wob": r_wob_tick,
                            "r_rop": rop,
                            "spp0": spp0_tick,
                        }
                    else:
                        mwd_synth.setdefault("ndjson_sim_ch", _mwd_default_ndjson_sim_ch(rop))
                dpp_raw = float(mwd_synth.get("dpp", 0) or 0) * pam
                dpp_prev = float(mwd_synth.get("dpp_out", dpp_raw) or dpp_raw)
                # Smooth output so PulseAI sees steady pulse progression instead of bursty chunk updates.
                dpp = dpp_prev + MWD_DPP_TELEM_SMOOTH_ALPHA * (dpp_raw - dpp_prev)
                mwd_synth["dpp_out"] = dpp
                md = float(mwd_synth.get("md", 0) or 0)
                mwd_synth.setdefault("ndjson_sim_ch", _mwd_default_ndjson_sim_ch(rop))
                _ch = mwd_synth["ndjson_sim_ch"]
                inc = float(_ch["inc"])
                az = float(_ch["az"])
                mtf = float(_ch["mtf"])
                htf = float(_ch["htf"])
                bq = float(_ch["bq"])
                aq = float(_ch["aq"])
                dipq = float(_ch["dipq"])
                ttemp = float(_ch["ttemp"])
                spp0 = float(_ch["spp0"])
                gamm = float(_ch["gamm"])
                vib_t = float(_ch["vib_t"])
                s_mode = str(_ch["s_mode"])
                r_rpm = float(_ch["r_rpm"])
                r_tq = float(_ch["r_tq"])
                r_wob = float(_ch["r_wob"])
                r_rop = float(_ch.get("r_rop", rop) or rop)
                pump = float(mwd_synth.get("pump", 65.0) or 65.0)
        u_held = (float(mwd_synth.get("stand_survey_until", 0) or 0) > now) and mwd_synth.get(
            "in_stand_survey", False
        )
        if u_held and (not in_h0):
            mdf3 = float(mwd_synth.get("md_freeze", mwd_synth.get("md", 0)) or 0)
            dpp3 = (0.08 + 0.2 * random.random()) * 4.0
            mwd_synth["md"] = mdf3
            mwd_synth["dpp"] = dpp3 / max(pam, 0.01)
            dpp_prev = float(mwd_synth.get("dpp_out", dpp3) or dpp3)
            dpp3 = dpp_prev + MWD_DPP_TELEM_SMOOTH_ALPHA * (dpp3 - dpp_prev)
            mwd_synth["dpp_out"] = dpp3
            md = mdf3
            dpp = dpp3
            inc = float(mwd_synth.get("ss_inc", 8) or 8)
            az = float(mwd_synth.get("ss_az", 90) or 90)
            bq = float(mwd_synth.get("ss_bq", 48000) or 48000)
            aq = float(mwd_synth.get("ss_aq", 1) or 1)
            dipq = float(mwd_synth.get("ss_dipq", 59) or 59)
            ttemp = float(mwd_synth.get("ss_ttemp", 160) or 160)
            mtf = float(mwd_synth.get("ss_mtf", 0) or 0)
            htf = float(mwd_synth.get("ss_htf", 0) or 0)
            spp0 = float(mwd_synth.get("ss_spp0", 3000) or 3000)
            pump = float(mwd_synth.get("ss_pump", 65) or 65)
            gamm = float(mwd_synth.get("ss_gam", 80) or 80) * gmm
            vib_t = float(mwd_synth.get("ss_vib", 2) or 2) * vmm
            s_mode = str(mwd_synth.get("ss_smode", "normal") or "normal")
            r_rpm = float(mwd_synth.get("ss_r_rpm", 110) or 110)
            r_tq = float(mwd_synth.get("ss_r_tq", 6) or 6)
            r_wob = float(mwd_synth.get("ss_r_wob", 20) or 20)
            r_rop = float(mwd_synth.get("ss_r_rop", rop) or rop)

    with mwd_session_lock:
        r_mode = mwd_session.get("mode", "run")
        r_turn = float(mwd_session.get("roll_turn_deg", 0.0) or 0.0)
        r_qn = int(mwd_session.get("roll_quadrant", 0) or 0)
        r_qev = mwd_session.get("quadrant_event")
        r_tforoll = float(mwd_session.get("roll_turn_deg", 0.0) or 0.0)
        dltf = mwd_session.get("downlink_target_tf")
    with mwd_tool_state_lock:
        _sync_stage_now = str(mwd_synth.get("sync_stage", "run") or "run")
        _sync_i_now = int(mwd_synth.get("survey_seq_idx", 0) or 0)
        _sync_item_now = mwd_synth.get("survey_seq_item")
        # Exclude brief "synced" handoff — not survey words / steady run yet; keeps pulseai.sync.locked + Axon decoder
        # frame lock story aligned (see scarSpacePulseFromNdjson toolHoldsDecodeEpoch + signal-core telemetry-sync).
        _sync_locked_now = _sync_stage_now in ("survey_sequence", "run")
        if _sync_stage_now == "survey_sequence":
            if not isinstance(mwd_synth.get("survey_seq_anchor"), dict):
                mwd_synth["survey_seq_anchor"] = {
                    "inc": float(inc),
                    "az": float(az),
                    "aq": float(aq),
                    "bq": float(bq),
                    "dipq": float(dipq),
                    "ttemp": float(ttemp),
                    "gamm": float(gamm),
                    "mtf": float(mtf),
                    "htf": float(htf),
                    "vax": float(vax if "vax" in locals() else max(0.1, float(vib_t) * 0.55)),
                    "vlat": float(vlat if "vlat" in locals() else max(0.1, float(vib_t) * 0.45)),
                    "s_mode": str(s_mode),
                }
                mwd_synth["survey_seq_target"] = {
                    "inc": _clamp(float(inc) + random.uniform(-0.35, 0.45), 0.0, 25.0),
                    "az": _normalize_angle_deg(float(az) + random.uniform(-1.2, 1.2)),
                    "aq": _clamp(float(aq) + random.uniform(-0.05, 0.06), 0.2, 2.0),
                    "bq": _clamp(float(bq) + random.uniform(-260.0, 260.0), 38000.0, 62000.0),
                    "dipq": _clamp(float(dipq) + random.uniform(-0.5, 0.5), 45.0, 75.0),
                    "ttemp": _clamp(float(ttemp) + random.uniform(-2.0, 2.0), 120.0, 230.0),
                    "gamm": _clamp(float(gamm) + random.uniform(-4.0, 4.0), 20.0, 260.0),
                    "mtf": _normalize_angle_deg(float(mtf) + random.uniform(-5.0, 5.0)),
                    "htf": _normalize_angle_deg(float(htf) + random.uniform(-4.0, 4.0)),
                    "vax": _clamp((float(vax) if "vax" in locals() else max(0.1, float(vib_t) * 0.55)) + random.uniform(-0.18, 0.2), 0.05, 8.5),
                    "vlat": _clamp((float(vlat) if "vlat" in locals() else max(0.1, float(vib_t) * 0.45)) + random.uniform(-0.18, 0.22), 0.05, 8.5),
                    "s_mode": "stick_slip",
                }
            _anc = mwd_synth.get("survey_seq_anchor", {})
            _tgt = mwd_synth.get("survey_seq_target", {})
        else:
            mwd_synth["survey_seq_anchor"] = None
            mwd_synth["survey_seq_target"] = None
            _anc, _tgt = None, None
    if _sync_stage_now == "survey_sequence" and isinstance(_anc, dict) and isinstance(_tgt, dict):
        # survey_seq_idx 1..6 = words completed (INC, AZI, DIP, MAG, GRAV, TEMP); 0 = none yet.
        _n_seq = len(MWD_STARTUP_SURVEY_SEQ)
        _done = max(0, min(_n_seq, _sync_i_now))
        inc = float(_tgt["inc"] if _done >= 1 else _anc["inc"])
        az = float(_tgt["az"] if _done >= 2 else _anc["az"])
        dipq = float(_tgt["dipq"] if _done >= 3 else _anc["dipq"])
        bq = float(_tgt["bq"] if _done >= 4 else _anc["bq"])
        aq = float(_tgt["aq"] if _done >= 5 else _anc["aq"])
        ttemp = float(_tgt["ttemp"] if _done >= 6 else _anc["ttemp"])
        gamm = float(_tgt["gamm"] if _done >= 6 else _anc["gamm"])
        mtf = float(_tgt["mtf"] if _done >= 6 else _anc["mtf"])
        htf = float(_tgt["htf"] if _done >= 6 else _anc["htf"])
    if r_mode == "roll_test":
        inc, az, mtf, htf = mwd_apply_roll_to_angles(inc, az, mtf, htf, r_turn)

    # Toolface: program mode (from tool settings) or industry default by inclination
    _tfm = str(st0.get("toolface_mode", "auto") or "auto").lower()
    if _tfm in ("mag", "mtf", "magnetic"):
        display_tf = float(mtf)
    elif _tfm in ("hsg", "htf", "gravity", "highside", "gravitytoolface"):
        display_tf = float(htf)
    else:
        display_tf = float(mtf) if inc < 6.0 else float(htf)
    if r_mode == "run" and mwd_runtime.get("downlink_sim_enable", True) and dltf is not None:
        try:
            tfo = _normalize_angle_deg(float(dltf))
            display_tf = tfo
            mtf = tfo
            htf = tfo
        except (TypeError, ValueError):
            pass
    is_stick_slip = s_mode == "stick_slip"
    vib = float(vib_t)
    if _sync_stage_now == "survey_sequence":
        # During startup survey sequence, hold/update channels one-at-a-time.
        if "vax" not in locals():
            vax = _clamp(vib * 0.55, 0.05, 8.5)
        if "vlat" not in locals():
            vlat = _clamp(vib * 0.45, 0.05, 8.5)
    else:
        jn = 0.04 * max(0.2, vib) + 0.02
        vax0 = vib * 0.55 + (0.22 if is_stick_slip and wuse else 0.18 * float(is_stick_slip)) + random.gauss(0.0, jn)
        vlat0 = vib * 0.45 + (0.6 if is_stick_slip and wuse else 0.4 * float(is_stick_slip)) + random.gauss(0.0, jn * 1.1)
        k = vib / max(0.01, math.sqrt(vax0 * vax0 + vlat0 * vlat0))
        vax = _clamp(vax0 * k, 0.05, 8.5)
        vlat = _clamp(vlat0 * k, 0.05, 8.5)

    dpp_add = 0.0
    if bool(st0.get("em_path_enabled", False)):
        emx = max(0.0, float(st0.get("dpp_crosstalk_em", 0.0) or 0.0))
        dpp_add += 0.35 * emx * math.sin(now * 0.4) + 0.12 * emx * abs(math.sin(now * 0.7))
    _pg = 1.0
    _sg = 1.0
    flatline_sync = False
    if not wuse:
        with mwd_tool_state_lock:
            _sync_st_h = str(mwd_synth.get("sync_stage", "run") or "run")
            if _mwd_effective_continuous_pulse(st0, cfg):
                mwd_synth["pulse_surface_gain_ema"] = 1.0
                mwd_synth["spp_ripple_gain_ema"] = 1.0
            else:
                _mwd_update_surface_gain_ema(mwd_synth, now)
            _pg = float(mwd_synth.get("pulse_surface_gain_ema", 1.0) or 1.0)
            _sg = float(mwd_synth.get("spp_ripple_gain_ema", 1.0) or 1.0)
        flatline_sync = _sync_st_h == "pumps_off"
    if _mwd_effective_continuous_pulse(st0, cfg):
        flatline_sync = False
        _pg = 1.0
        _sg = 1.0
    dpp_hydro = (float(dpp) + dpp_add) * _pg
    ripple = float(st0.get("surface_ripple_spp_psi", 4.0) or 0.0) * 0.25
    pmp = max(0.15, float(pump))
    if flatline_sync:
        spp_ripple = 0.0
        pump_j = 0.0
        dpp_hydro = 0.0
        spp_hydro = float(spp0)
    else:
        spp_ripple = ripple * (math.sin(now * (0.3 + 0.02 * max(1.0, pmp))) + 0.3 * random.gauss(0, 0.1)) * _sg
        spp_hydro = spp0 + pscale * dpp_hydro + pump_j * _sg + spp_ripple
    dpp_m, spp_m, xducer_meta = mwd_apply_transducer(dpp_hydro, spp_hydro, now, cfg)
    dpp, spp = dpp_m, spp_m

    # MD in m for PulseAI (MwdData) — also exposed as m for WITS DMEA
    _md_m = float(md) * 0.3048
    _mtm = mwd_tool_messages_from_st(st0)
    _card = mwd_build_tool_status_card(st0)
    row = {
        "v": 1,
        "t_ms": int(now * 1000.0),
        "tool": "mwd_sim",
        "spp_psi": round(spp, 2),
        "dpp_mwd_psi": round(dpp, 2),
        "pump_strokes_spm": round(pump, 1),
        "pump_noise_psi": round(pump_j, 2),
        "vibration_g": round(vib, 2),
        "md_ft": round(md, 1),
        "md_m": round(_md_m, 2),
        "inc_deg": round(inc, 2),
        "azm_deg": round(az, 2),
        "tf_display_deg": round(display_tf, 2),
        "gamma_api": round(gamm, 1),
        "rpm": round(r_rpm, 1),
        "torque_kftlb": round(r_tq, 1),
        "wob_klbf": round(r_wob, 1),
        "rop_fts": round(r_rop, 1),
        "mwd_tool_messages": _mtm,
        "tool_status": _card,
        "sync": {
            "stage": _sync_stage_now,
            "locked": bool(_sync_locked_now),
            "survey_item": _sync_item_now,
        },
    }
    row["transducer"] = xducer_meta
    if xducer_meta.get("enabled") is True:
        row["hydraulic_reference_psi"] = {
            "spp": round(spp_hydro, 2),
            "dpp_mwd": round(dpp_hydro, 2),
        }
    _thr = float(st0.get("decode_threshold", 0.45) or 0.45)
    _bps = max(0.12, float(st0.get("data_rate_bps", 0.5) or 0.5))
    _pw = _clamp(float(st0.get("pulse_width_s", 0.5) or 0.5), 0.18, 1.4)
    _sym = 1.0 / _bps
    _decq = _clamp(
        0.12
        + 0.78 * (0.55 + 0.45 * math.sin(now * 0.31))
        * (0.4 + 0.6 * (1.0 - min(0.12, vib / 6.0)))
        * (0.4 + 0.6 * _thr),
        0.0,
        1.0,
    )
    with mwd_tool_state_lock:
        _de0 = mwd_synth.get("decq_ema", None)
        if _de0 is None or float(_de0) < 0.0:
            mwd_synth["decq_ema"] = float(_decq)
        else:
            mwd_synth["decq_ema"] = 0.91 * float(_de0) + 0.09 * float(_decq)
        _decq_s = _clamp(float(mwd_synth["decq_ema"]), 0.0, 1.0)
    _decq_s = _clamp(_decq_s * _mwd_decode_quality_stage_mul(_sync_stage_now), 0.0, 1.0)
    if not wuse:
        _decq_s = _clamp(_decq_s * max(0.06, float(_pg)), 0.0, 1.0)
    _ptrain = _clamp(float(st0.get("pulse_train_period_s", 5.0) or 5.0), 0.5, 60.0)
    row["mwd_ohd"] = {
        "decode_threshold": round(_thr, 3),
        "decode_quality_0_1": round(_decq_s, 3),
        "telem_bps": round(_bps, 2),
        "symbol_period_s": round(_sym, 3),
        "pulse_train_period_s": round(_ptrain, 2),
        "pulse_width_s": round(min(_pw, _sym * 0.92), 3),
        "pulse_height_ref_psi": round(float(mwd_runtime.get("pulse_amp_base_psi", MWD_SIM_PULSE_HEIGHT_REF_PSI) or MWD_SIM_PULSE_HEIGHT_REF_PSI), 1),
        "pulse_amp_last_psi": round(float(mwd_synth.get("pulse_amp", 0.0) or 0.0), 2),
        "pump_tlm_phase_deg": round((now * 0.6 * pmp) % 360.0, 1),
        "surface_ripple_spp": round(float(spp_ripple), 2),
        "pump_noise_psi": round(float(mwd_runtime.get("pump_noise_psi", 22.0) or 22.0), 2),
        "em_crosstalk_dpp": round(dpp_add, 3),
        "programming_epoch": int(st0.get("programming_epoch", 0) or 0),
    }
    # Survey-sequence payload (emit only during sync survey phase or explicit survey event)
    _survey_seq = {
        "bit_depth_ft": round(float(md), 1),
        "inc_deg": round(inc, 2),
        "azm_deg": round(az, 2),
        "qualifiers": {
            "b_total_nT": round(bq, 0),
            "a_total": round(aq, 3),
            "dip_deg": round(dipq, 2),
        },
        "tool_temp_f": round(ttemp, 1),
        "vibration": {
            "total_g": round(vib, 2),
            "axial_g": round(vax, 2),
            "lateral_g": round(vlat, 2),
            "shock_g": round(max(vax, vlat), 2),
        },
        "stick_slip": {
            "active": bool(is_stick_slip),
            "regime": s_mode,
        },
        "toolface": {
            "mtf_deg": round(mtf, 2),
            "htf_deg": round(htf, 2),
            "display_tf_deg": round(display_tf, 2),
            "low_incl_uses_magnetic_mtf": bool(inc < 6.0),
        },
        "gamma_api": round(gamm, 1),
    }
    if _sync_stage_now == "survey_sequence":
        row["survey_sequence"] = _survey_seq
    if r_mode == "roll_test":
        row.setdefault("survey_sequence", dict(_survey_seq))
        row["survey_sequence"]["roll"] = {
            "quadrant_index_0_3": r_qn,
            "quarter_1_4": r_qn + 1,
            "turn_deg": round(r_tforoll, 2),
            "quadrant_event": r_qev,
            "note": "one full rotation sends distinct quadrant context for 0–90, 90–180, 180–270, 270–360",
        }

    send_survey = bool(cfg.get("include_survey", True))
    interval = float(cfg.get("survey_interval_s", 0.0) or 0.0)
    _emit_periodic_survey = (
        send_survey and interval > 0.5 and (now - mwd_last_survey_emit_t) >= interval
    )
    _emit_wits_conn_survey = send_survey and _force_wits_conn_survey
    if _emit_periodic_survey or _emit_wits_conn_survey:
        mwd_last_survey_emit_t = now
        if _emit_wits_conn_survey:
            with mwd_tool_state_lock:
                mwd_synth["mwd_force_wits_connection_survey"] = False
            _wits_conn_survey_emit = True
        svy_type = "survey"
        row["survey"] = {
            "sequence": "full_survey_with_qualifiers",
            "bit_depth_ft": round(float(md), 1),
            "inc_deg": round(inc, 2),
            "azm_deg": round(az, 2),
            "dip_deg": round(dipq, 2),
            "qualifiers": {
                "b_total_nT": round(bq, 0),
                "a_total": round(aq, 3),
                "dip_deg": round(dipq, 2),
            },
            "tool_temp_f": round(ttemp, 1),
            "vibration": {
                "total_g": round(vib, 2),
                "axial_g": round(vax, 2),
                "lateral_g": round(vlat, 2),
                "shock_g": round(max(vax, vlat), 2),
            },
            "stick_slip": {"active": bool(is_stick_slip), "regime": s_mode},
            "toolface": {
                "mtf_deg": round(mtf, 2),
                "htf_deg": round(htf, 2),
                "display_tf_deg": round(display_tf, 2),
            },
            "gamma_api": round(gamm, 1),
        }
        row["survey_sequence"] = dict(_survey_seq)
        _sur_log_prefix = "[MWD survey]"
        if _wits_conn_survey_emit:
            _sur_log_prefix = "[MWD survey · WITS connection]"
        mwd_tool_log_line(
            f"{_sur_log_prefix} MD={row['survey']['bit_depth_ft']} B={row['survey']['qualifiers']['b_total_nT']}nT A={row['survey']['qualifiers']['a_total']} T={row['survey']['tool_temp_f']}F "
            f"GAM={row['survey']['gamma_api']} vibT/A/L={vib:.2f}/{vax:.2f}/{vlat:.2f} SS={s_mode} TF*={row['survey']['toolface']['display_tf_deg']}"
        )
    _shock_g = round(max(vax, vlat), 2)
    _msg_line = _build_surface_mwd_log_line(_sync_stage_now, _sync_item_now, row, _shock_g)
    row["mwd_log"] = {"line": _msg_line, "source": "scarspace_ndjson", "as_single_row": True}
    row["msg"] = _msg_line
    if _sync_stage_now == "survey_sequence" and _sync_item_now:
        with mwd_tool_state_lock:
            if mwd_synth.get("_survey_rx_log_item") != _sync_item_now:
                mwd_synth["_survey_rx_log_item"] = _sync_item_now
                mwd_tool_log_line(_msg_line)
    if bool(cfg.get("include_em", True)):
        ebase = float(cfg.get("em_rssi_base", -78.0)) + float(prof.get("em_rssi_delta", 0.0) or 0.0)
        j = float(cfg.get("em_jitter", 1.0)) * float(prof.get("em_jitter_mul", 1.0) or 1.0)
        row["em"] = {
            "rssi_dbm": round(ebase + random.uniform(-j, j), 1),
            "ber": round(0.002 + random.random() * 0.01, 4),
            "slot": 1 + (int(now * 2) % 4),
            "freq_hz": 0.5 + 0.25 * (md % 10) / 10.0,
        }
    if bool(cfg.get("include_gyro", True)):
        dph0 = float(cfg.get("gyro_drift_dph", 0.2)) * float(prof.get("gyro_drift_mul", 1.0) or 1.0)
        gj = float(cfg.get("gyro_jitter_dph", 0.1)) * float(prof.get("gyro_jit_mul", 1.0) or 1.0)
        row["gyro"] = {
            "hsg_deg": round(az, 2),
            "g_tf_deg": round(mtf, 2),
            "h_tf_deg": round(htf, 2),
            "turn_rate_dph": round(dph0 + random.uniform(-gj, gj), 3),
            "inertial_incl": round(inc, 2),
        }

    row["meta"] = {
        "wits_rig": wuse,
        "wits_data_aligned": wuse,
        "survey": svy_type,
        "em": bool(cfg.get("include_em", True)),
        "gyro": bool(cfg.get("include_gyro", True)),
        "adapter": "wits-ScarSpace-mwd-ndjson",
        "mwd_profile_id": prof["id"],
        "mwd_profile": prof["label"],
        "mwd_oem": prof.get("oem"),
        "wits_connection_sequence": bool(_wits_conn_seq),
    }
    if _wits_conn_survey_emit:
        row["meta"]["wits_connection_survey_emit"] = True
    row["tool_profile"] = {
        "id": prof["id"],
        "label": prof["label"],
        "oem": prof.get("oem"),
        "family": prof.get("family"),
        "model_note": "Qualitative simulation only — not a vendor data sheet. For integration / UI / decoder testing.",
    }
    if bool(cfg.get("pulseai_add_pack", True)):
        with mwd_session_lock:
            sm_ = mwd_session.get("mode", "run")
            tcname = mwd_session.get("tc_step_name")
            tcr = list(mwd_session.get("tc_step_results", []) or [])
            lbh = mwd_session.get("last_bha_summary")
            pte = list(mwd_session.get("tool_test_events", []) or [])
            tc_t0_ = float(mwd_session.get("tc_t0", 0.0) or 0.0)
        with mwd_tool_state_lock:
            _sync_stage = str(mwd_synth.get("sync_stage", "run") or "run")
            _sync_i = int(mwd_synth.get("sync_pulse_idx", 0) or 0)
            _mwd_stand_hold = bool(mwd_synth.get("mwd_in_stand_hold", False))
        n_bha = len(MWD_CHECK_STEPS)
        t_el = max(0.0, now - tc_t0_) if sm_ == "tool_check" and tc_t0_ else 0.0
        n_done_ = len(tcr)
        prog_ = min(1.0, n_done_ / max(1, n_bha)) if (sm_ == "tool_check" or lbh) else 0.0
        _last_e = pte[-1] if pte and isinstance(pte[-1], dict) else {}
        last_line = str(_last_e.get("message", "") or "")
        # Flat pack for PulseAI mwd-server newWellBridge.ndjsonRowToMwdData (also reads top-level row fields).
        with mwd_tool_state_lock:
            _pulse_ref_live = float(
                mwd_synth.get(
                    "pulse_height_ref_live_psi",
                    _clamp(float(mwd_runtime.get("pulse_amp_base_psi", MWD_SIM_PULSE_HEIGHT_REF_PSI) or MWD_SIM_PULSE_HEIGHT_REF_PSI), 60.0, 380.0),
                )
                or float(MWD_SIM_PULSE_HEIGHT_REF_PSI)
            )
        _pulse_ref_psi = _clamp(_pulse_ref_live, 60.0, 380.0)
        _mute_survey = bool(cfg.get("axon_mute_pulses_during_survey_seq", False)) and _sync_stage == "survey_sequence"
        # pulse_train_active = surface should animate LP/BP/DEC (not “DPP high this sample”).
        # Do NOT gate on sync stage alone — preamble/searching still need pulses or PulseAI flatlines.
        _pump_spm = float(row.get("pump_strokes_spm", 0) or 0)
        _pulse_gate = float(_pg) if not wuse else 1.0
        _pulse_train_on = (
            (not flatline_sync)
            and (not _mwd_stand_hold)
            and (not _mute_survey)
            and (_pulse_gate >= 0.02)
            and (_pump_spm >= 3.0)
        )
        if bool(cfg.get("pulseai_hold_pulse_strip_during_wits_connection", False)) and wuse and _wits_conn_seq:
            _pulse_train_on = True
        row["pulseai"] = {
            "tool_profile_id": prof["id"],
            "tool_profile_label": prof["label"],
            "wits_rig_sync": wuse,
            "wits_connection_sequence_active": bool(_wits_conn_seq),
            "md_ft": row["md_ft"],
            "pulse_height_ref_psi": round(_pulse_ref_psi, 1),
            "mwd_in_stand_hold": _mwd_stand_hold,
            "spp_psi": row["spp_psi"],
            "dpp_mwd_psi": row["dpp_mwd_psi"],
            "inc_deg": round(inc, 2),
            "azm_deg": round(az, 2),
            "tf_display_deg": round(display_tf, 2),
            "highside_tf_deg": round(htf, 2),
            "magnetic_tf_deg": round(mtf, 2),
            "gamma_api": round(gamm, 1),
            "tool_temp_f": round(ttemp, 1),
            "vib_total_g": round(vib, 2),
            "total_gravity_field": round(aq, 3),
            "total_magnetic_field_nT": round(bq, 0),
            "survey_dip_angle_deg": round(dipq, 2),
            "session_mode": sm_,
            "programming_epoch": int(st0.get("programming_epoch", 0) or 0),
            "last_programming_t": float(st0.get("last_programming_commit_unix_s", 0) or 0.0),
            "decode_quality_0_1": float(row.get("mwd_ohd", {}).get("decode_quality_0_1", 0) or 0.0)
            if isinstance(row.get("mwd_ohd"), dict)
            else 0.0,
            "rpm": row["rpm"],
            "wob_klbf": row["wob_klbf"],
            "torque_kftlb": row["torque_kftlb"],
            "rop_fts": row["rop_fts"],
            "pump_strokes_spm": row["pump_strokes_spm"],
            "compass": {
                "mtf_deg": round(mtf, 2),
                "htf_deg": round(htf, 2),
                "hsg_deg": round(az, 2),
                "display_tf_deg": round(display_tf, 2),
                "low_incl_uses_magnetic_mtf": bool(inc < 6.0),
            },
            "tool_messages": _mtm,
            "tool_status": _card,
            "sync": {
                "stage": _sync_stage,
                "locked": _sync_stage in ("survey_sequence", "run"),
                "sync_pulses_seen": _sync_i,
                "sync_pulses_required": 4,
                "survey_item": _sync_item_now,
            },
            "pulse_signal": {
                "dpp_mwd_psi": row["dpp_mwd_psi"],
                "spp_psi": row["spp_psi"],
                "pulse_train_period_s": float(st0.get("pulse_train_period_s", 5.0) or 5.0),
                "pulse_train_active": bool(_pulse_train_on),
                "mwd_in_stand_hold": _mwd_stand_hold,
                "flatline_sync": bool(flatline_sync),
                "wits_connection_sequence_active": bool(_wits_conn_seq),
                "expected_pulse_flatline": bool(_wits_conn_seq and wuse),
                "pulse_surface_gain_0_1": round(float(_pg), 3),
                "spp_ripple_gain_0_1": round(float(_sg), 3),
                "axon_mute_pulses_during_survey_seq": bool(cfg.get("axon_mute_pulses_during_survey_seq", False)),
            },
            "tool_test": {
                "tab_bind": "PulseAI Tool Test — message_log / last_message / bha_test",
                "bha": True,
                "active": sm_ == "tool_check",
                "state": (
                    "running"
                    if sm_ == "tool_check"
                    else ("complete" if (isinstance(lbh, dict) and lbh) else "idle")
                ),
                "elapsed_s": round(t_el, 2) if sm_ == "tool_check" and tc_t0_ else None,
                "progress_0_1": round(prog_, 3),
                "steps_done": n_done_,
                "total_steps": n_bha,
                "message_log": pte[-40:] if pte else [],
                "last_message": last_line,
            },
        }
        if r_mode == "roll_test":
            row["pulseai"]["roll_quadrant"] = r_qn
            row["pulseai"]["turn_deg"] = round(r_tforoll, 2)
            row["pulseai"]["roll_sweep"] = {
                "active": True,
                "highside_follows_string_deg": True,
            }
        if sm_ == "tool_check" and tcname:
            row["pulseai"]["tool_check_id"] = tcname
            row["pulseai"]["bha_test"] = {
                "active": True,
                "active_step": tcname,
                "tested_ids": [r.get("id") for r in tcr if isinstance(r, dict) and r.get("id")],
                "message_log": pte[-40:] if pte else [],
            }
        elif sm_ == "run" and isinstance(lbh, dict) and lbh:
            row["pulseai"]["bha_test"] = {
                "active": False,
                "last": {"completed_t": lbh.get("completed_t"), "all_pass": lbh.get("all_pass", True)},
                "message_log": pte[-40:] if pte else [],
            }
        # Continuous rig NE / TVD (ft) as meters for PulseAI directional.survey (mwd-server; overrides MCM when set)
        _ftm = 0.3048
        row["pulseai"]["tvd_m"] = round(float(TVD) * _ftm, 2)
        row["pulseai"]["n_m"] = round(float(NS) * _ftm, 2)
        row["pulseai"]["e_m"] = round(float(EW) * _ftm, 2)
    vbat = float(st0.get("battery_v", 18.2) or 18.2)
    bat_pct = max(0, min(100, round((vbat / 20.0) * 100)))
    try:
        ah_r = float(st0.get("primary_battery_ah_rated", 28.0) or 28.0)
    except (TypeError, ValueError):
        ah_r = 28.0
    ah_r = max(0.1, ah_r)
    ah_rem = max(0.05, (bat_pct / 100.0) * ah_r)
    with mwd_tool_log_lock:
        log_tail = list(mwd_tool_log_ring)[-40:]
    ttm = []
    with mwd_session_lock:
        _pte = mwd_session.get("tool_test_events", []) or []
    if isinstance(_pte, list) and _pte:
        ttm = _pte[-25:]
    row["tool_programming"] = {
        "sim_serial": str(st0.get("sim_serial", "") or "").strip() or f"SN-{str(st0.get('tool_id', 'Axom MWD Tool - Sim -001'))[:32]}",
        "primary_ah_rated": round(ah_r, 2),
        "primary_ah_remaining": round(ah_rem, 2),
        "battery_pct": bat_pct,
        "log_tail": log_tail,
        "bha_test_event_tail": ttm,
        "operator_message": _mtm["operator_message"],
        "tool_status_message": _mtm["tool_status_message"],
        "message_catalog": _mtm["message_catalog"],
        "tool_status": _card,
        "programming_epoch": int(st0.get("programming_epoch", 0) or 0),
        "last_programming_commit_unix_s": float(st0.get("last_programming_commit_unix_s", 0) or 0.0),
        "data_rate_bps": float(st0.get("data_rate_bps", 0.5) or 0.5),
        "decode_threshold": float(st0.get("decode_threshold", 0.45) or 0.45),
        "em_path_enabled": bool(st0.get("em_path_enabled", False)),
    }
    if bool(cfg.get("pulseai_connect", False)):
        _emit_stat = False
        with mwd_tool_state_lock:
            _t0 = float(mwd_synth.get("pulseai_stat_log_t", 0.0) or 0.0)
            if now - _t0 >= 2.2:
                mwd_synth["pulseai_stat_log_t"] = now
                _emit_stat = True
        if _emit_stat:
            mwd_tool_log_line(
                f"[MWD→PulseAI] tool={_card['tool_name']}  S/N={_card['serial']}  FW={_card['fw']}  "
                f"Batt={_card['batt_pct']}%  RSSI={_card['rssi_dbm']} dBm  TF ref={_card['tf_ref']}  "
                f"Pulse={_card['pulse']}  Decode={_card['decode_thr']}  EM={_card['em']}"
            )
    _mwd_bus_log_tick(now, float(pump))
    _mwd_log_tool_vs_wits_tick(now, wuse, row)
    row["session"] = mwd_session_block(now, wuse)
    return row


def mwd_tool_state_loop() -> None:
    """~40 Hz snapshot generator for MWD sim (smooth pulse progression)."""
    while mwd_tool_active:
        now = time.time()
        ax_until = float(mwd_runtime.get("axon_inject_until") or 0.0)
        if ax_until > 0 and now >= ax_until:
            if mwd_runtime.get("axon_saved_pump_noise_mult") is not None:
                mwd_runtime["pump_noise_mult"] = float(mwd_runtime["axon_saved_pump_noise_mult"])
                mwd_runtime["axon_saved_pump_noise_mult"] = None
            if mwd_runtime.get("axon_saved_pump_noise_psi") is not None:
                mwd_runtime["pump_noise_psi"] = float(mwd_runtime["axon_saved_pump_noise_psi"])
                mwd_runtime["axon_saved_pump_noise_psi"] = None
            if mwd_runtime.get("axon_sensor_drift_saved_walk") is not None:
                mwd_runtime["pulse_amp_random_walk_psi"] = float(mwd_runtime["axon_sensor_drift_saved_walk"])
                mwd_runtime["axon_sensor_drift_saved_walk"] = None
            mwd_runtime["axon_inject_until"] = 0.0
        mwd_advance_session(now)
        with mwd_tool_snapshot_lock:
            mwd_tool_snapshot["latest"] = mwd_build_one_snapshot(now)
        time.sleep(0.025)


def _rate_sleep(next_t: float, hz: float, *, min_hz: float = 0.5, max_hz: float = 12.0) -> float:
    """Monotonic rate pacing with burst protection."""
    h = max(min_hz, min(max_hz, float(hz or 0.0)))
    period = 1.0 / h
    now = time.perf_counter()
    if next_t <= 0.0:
        next_t = now + period
    # If we're too far behind, snap to now+period (prevents bulk-chunk bursts).
    if now - next_t > period * 1.5:
        next_t = now + period
    else:
        next_t += period
    sleep_s = max(0.0, next_t - time.perf_counter())
    if sleep_s > 0.0:
        time.sleep(sleep_s)
    return next_t


def mwd_tool_client_handler(conn, addr, hz: float) -> None:
    frames = 0
    rx_buf = b""
    next_send_t = 0.0
    try:
        try:
            conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            conn.settimeout(0.15)
            if hasattr(socket, "TCP_NODELAY"):
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError as e:
            mwd_tool_log_line(f"[MWD] Client socket options {addr} — {e}")
        _hello_st = mwd_get_settings()
        with mwd_tool_log_lock:
            _hello_log = list(mwd_tool_log_ring)[-40:]
        _hello_msg = mwd_tool_messages_from_st(_hello_st)
        _hello_card = mwd_build_tool_status_card(_hello_st)
        hello = {
            "v": 1,
            "type": "hello",
            "msg": "MWD Tool Simulator — full downhole + surface test harness",
            "proto": "ndjson",
            "line_hint": "UTF-8 JSON or plain one command per line",
            "settings": _hello_st,
            "mwd_tool_messages": _hello_msg,
            "tool_status": _hello_card,
            "mwd_log_tail": _hello_log,
            "commands": [
                "get_settings", "set_settings {params:{}}", "start_tool_check (pulseai_tool_check)",
                "start_roll_test / pulseai_roll {duration_s}", "stop_test", "run", "help",
                "axon_sim — Axon Surface: {mwd_runtime:{…}} rig:{table_rpm,flow_in_gpm,standpipe_psi} inject:{kind,duration_s}",
            ],
            "wits": "If WITS server is running, MWD follows WITS (meta.wits_data_aligned) when 'Align MWD to WITS' is on in the MWD tab.",
            "telemetry": "Every line: session.settings + mwd_tool_messages + tool_programming; pulseai.tool_messages when pulse pack on.",
            "sync_sequence": "startup: pumps OFF -> SPM ramp -> 4 sync pulses -> tool synced -> survey words (INC,AZI,DIP,MAG,G,T) -> run/tool messages",
            "commit_to_tool": {
                "cmd": "commit_to_tool",
                "params": {
                    "tool_id": "Axon MWD Tool - Sim -001",
                    "sim_serial": "SN-WD-88421",
                    "fw": "3.2.1-mwd",
                    "operator_message": "Rig A — your note",
                    "tool_status_message": "OK to drill",
                    "data_rate_bps": 0.5,
                },
                "note": "Also send as set_settings or set_settings with params. Increments programming_epoch; next frame reflects committed state.",
            },
            "tool_test_tab_pulse": {
                "start_json": {"cmd": "start_tool_check"},
                "ndjson": "Each line includes pulseai.tool_test.message_log + last_message, session.tool_check, session.tool_test.events; BHA also in tool_programming.bha_test_event_tail.",
            },
            "sync_hint": "pulseai.sync.locked True only in survey_sequence + run (False during internal synced handoff). pulseai.pulse_signal.pulse_train_active drives pump-on scope; telemetryDiag.syncState feeds signal.telemetrySync (combinedLock uses lock/ok/sync or pulse progress / train — not bare synced).",
            "pressure": "spp_psi and dpp_mwd_psi model a 1st-order transducer (τ, noise, ADC) when enabled; hydraulic_reference_psi + transducer give hydraulic vs. measured split.",
            "pulseai_new_well": {
                "hint": "Axon Command Center → New Well MWD sim: mwd-server opens TCP clients to your host — WITS port = this app WITS port (e.g. 7000), MWD port = MWD tool listener (e.g. 7001).",
                "expects_ndjson": "This port streams NDJSON telemetry (same as below). WITS is separate TCP with Standard WITS L0 &&…!! frames.",
                "mwd_data_bridge": "Top-level spp_psi, dpp_mwd_psi, pump_strokes_spm (and pulseai.* mirrors) map to PulseAI MwdData.sppPsi, dppPsi, pumpStrokesSpm for transducer / pulse-strip parity when samples are fresh.",
                "axon_surface_tcp": "AxonRigSimulatorPanel sends cmd axon_sim with rig {table_rpm, flow_in_gpm, standpipe_psi}, mwd_runtime {pump_noise_psi, pulse_amp_base_psi, mwd_send_hz}, inject {kind: pump_surge|rig_noise_burst|sensor_drift, duration_s, …}.",
            },
        }
        try:
            _wits_send_all(conn, (json.dumps(hello) + "\n").encode("utf-8"))
        except Exception:
            return
        mwd_tool_log_line(f"[MWD] Client connected: {addr[0]}:{addr[1]}")
        while mwd_tool_active:
            with mwd_tool_snapshot_lock:
                pay = mwd_tool_snapshot.get("latest")
            if not pay:
                time.sleep(0.02)
            else:
                line = json.dumps(pay, separators=(",", ":")) + "\n"
                try:
                    _wits_send_all(conn, line.encode("utf-8"))
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError, ConnectionError):
                    break
                frames += 1
            try:
                conn.settimeout(0.0)
                ch = conn.recv(65536)
                if ch:
                    rx_buf += ch
                    while b"\n" in rx_buf:
                        one, rx_buf = rx_buf.split(b"\n", 1)
                        s = one.decode("utf-8", errors="replace").strip()
                        if s:
                            mwd_apply_command(s, addr)
            except (BlockingIOError, socket.timeout, OSError):
                pass
            h = float(mwd_runtime.get("mwd_send_hz", hz))
            next_send_t = _rate_sleep(next_send_t, h, min_hz=0.5, max_hz=12.0)
    finally:
        try:
            conn.close()
        except OSError:
            pass
        with mwd_tool_clients_lock:
            if conn in mwd_tool_clients:
                mwd_tool_clients.remove(conn)
        mwd_tool_log_line(f"[MWD] Disconnected: {addr[0]}:{addr[1]} — frames {frames}")


def mwd_tool_server(port: int, hz: float, on_ready) -> None:
    global mwd_tool_active
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    mwd_tool_listen_ref[0] = s
    try:
        s.bind(("0.0.0.0", int(port)))
        s.listen(8)
        s.settimeout(1.0)
        if on_ready is not None:
            try:
                on_ready(None)
            except Exception:
                pass
        mwd_tool_log_line(f"[MWD] Tool server listening 0.0.0.0:{port} (NDJSON) — {hz} Hz to clients")
        while mwd_tool_active and mwd_tool_listen_ref[0] is s:
            try:
                c, a = s.accept()
                with mwd_tool_clients_lock:
                    mwd_tool_clients.append(c)
                threading.Thread(target=mwd_tool_client_handler, args=(c, a, float(hz)), daemon=True).start()
            except socket.timeout:
                continue
            except OSError as e:
                if mwd_tool_listen_ref[0] is None or not mwd_tool_active:
                    break
                mwd_tool_log_line(f"[MWD] Accept: {e}")
    except OSError as e:
        mwd_tool_log_line(f"[MWD] Bind error: {e}")
        if on_ready is not None:
            try:
                on_ready(str(e))
            except Exception:
                pass
    finally:
        mwd_tool_listen_ref[0] = None
        try:
            s.close()
        except OSError:
            pass
        mwd_tool_log_line("[MWD] Tool server thread stopped.")


def mwd_snapshot_to_pulseai_wits_lines(pay: dict) -> str:
    """WITS0 mnemonic+value lines for local PulseAI (Projects/PulseAI apps/mwd-server witsTcp + shared-types wits.py parseWitsLine)."""
    if not pay:
        return ""
    md = float(pay.get("md_ft", 0) or 0)
    depth_m = float(pay.get("md_m", md * 0.3048) or 0.0)
    inc = float(pay.get("inc_deg", 0) or 0)
    azi = float(pay.get("azm_deg", 0) or 0)
    tf = None
    try:
        tf = float(pay.get("survey_sequence", {}).get("toolface", {}).get("display_tf_deg"))
    except (TypeError, KeyError, ValueError, AttributeError):
        tf = None
    if tf is None:
        try:
            tf = float(pay.get("tf_display_deg", pay.get("pulseai", {}).get("tf_display_deg", 0)) or 0)
        except (TypeError, ValueError):
            tf = 0.0
    tf = ((float(tf) % 360.0) + 360.0) % 360.0
    spp = float(pay.get("spp_psi", 0) or 0)
    dpp = float(pay.get("dpp_mwd_psi", 0) or 0)
    rpm = float(pay.get("rpm", 0) or 0)
    tq = float(pay.get("torque_kftlb", 0) or 0)
    wob = float(pay.get("wob_klbf", 0) or 0)
    rop = float(pay.get("rop_fts", 0) or 0)
    try:
        g = float(pay.get("survey_sequence", {}).get("gamma_api", pay.get("gamma_api", 2.0)) or 2.0)
    except (TypeError, ValueError):
        g = 2.0
    lines = [
        f"DMEA {depth_m:.2f}",
        f"INCL {inc:.3f}",
        f"AZI {azi:.3f}",
        f"TF {tf:.2f}",
        f"RPM {rpm:.1f}",
        f"TQ {tq:.2f}",
        f"WOB {wob:.2f}",
        f"ROP5 {rop:.1f}",
        f"GAM {g:.1f}",
        f"SPP {spp:.1f}",
        f"DPP {dpp:.2f}",
    ]
    return "\n".join(lines) + "\n"


def mwd_wits_frame_to_pulseai_wits_lines(raw_wits: str, pay_fallback: dict | None = None) -> str:
    """
    Convert ScarSpace WITS simulator frame values into PulseAI mnemonic lines.
    Keeps PulseAI ingest format while sourcing values from WITS sim logic.
    """
    vals: dict[str, float] = {}
    for ln in str(raw_wits or "").splitlines():
        s = ln.strip()
        if not s or "," not in s:
            continue
        a, b = s.split(",", 1)
        ch = a.strip()
        if len(ch) != 4 or not ch.isdigit():
            continue
        try:
            vals[ch] = float((b or "").strip())
        except (TypeError, ValueError):
            continue
    pf = pay_fallback or {}
    md_ft = vals.get("0104", float(pf.get("md_ft", 0.0) or 0.0))
    dmea_m = md_ft * 0.3048
    incl = vals.get("0110", float(pf.get("inc_deg", INC) or INC))
    azi = vals.get("0111", float(pf.get("azm_deg", AZ) or AZ))
    tf = vals.get("0165", 0.0)
    if tf == 0.0:
        try:
            tf = float(pf.get("survey_sequence", {}).get("toolface", {}).get("display_tf_deg", 0.0) or 0.0)
        except (TypeError, ValueError, AttributeError):
            tf = 0.0
    rpm = vals.get("0205", float(pf.get("rpm", 0.0) or 0.0))
    wob = vals.get("0203", float(pf.get("wob_klbf", 0.0) or 0.0))
    rop = vals.get("0105", float(pf.get("rop_fts", 0.0) or 0.0))
    gam = vals.get("0144", float(pf.get("gamma_api", 2.0) or 2.0))
    tq = float(pf.get("torque_kftlb", 0.0) or 0.0)  # no dedicated WITS channel currently mapped
    lines = [
        f"DMEA {dmea_m:.2f}",
        f"INCL {incl:.3f}",
        f"AZI {azi:.3f}",
        f"TF {((tf % 360.0) + 360.0) % 360.0:.2f}",
        f"RPM {rpm:.1f}",
        f"TQ {tq:.2f}",
        f"WOB {wob:.2f}",
        f"ROP5 {rop:.1f}",
        f"GAM {gam:.1f}",
    ]
    return "\n".join(lines) + "\n"


def mwd_pulseai_forwarder_loop() -> None:
    """TCP client to PulseAI mwd-server WITS ingest; unrelated to the in-app WITS Level-0 server/TCP path."""
    while mwd_tool_active:
        if not mwd_runtime.get("pulseai_connect", False):
            time.sleep(0.4)
            continue
        h = (mwd_runtime.get("pulseai_host") or "127.0.0.1").strip()
        try:
            p = int(mwd_runtime.get("pulseai_port", 5000))
            if p < 1 or p > 65535:
                p = 5000
        except (TypeError, ValueError):
            p = 5000
        sk = None
        as_wits = bool(mwd_runtime.get("pulseai_wits_format", True))
        try:
            sk = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sk.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            if hasattr(socket, "TCP_NODELAY"):
                sk.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sk.settimeout(8.0)
            sk.connect((h, p))
            mwd_tool_log_line(
                f"[MWD→PulseAI] Connected to {h}:{p}  —  "
                + (
                    "WITS0 text (DMEA INCL AZI TF RPM TQ WOB GAM …) for witsTcp; sources WITS simulator values when WITS server is running"
                    if as_wits
                    else "NDJSON lines (disable “WITS0 for PulseAI” to use JSON)"
                )
            )
            sk.settimeout(None)
            next_send_t = 0.0
            while mwd_tool_active and mwd_runtime.get("pulseai_connect", False):
                with mwd_tool_snapshot_lock:
                    pay = mwd_tool_snapshot.get("latest")
                if not pay:
                    time.sleep(0.05)
                    continue
                if as_wits:
                    # One source of truth: current MWD snapshot (same NDJSON the tool server uses).
                    # Mixing build_wits() with this payload caused desync and PulseAI decode “glitches”.
                    out = mwd_snapshot_to_pulseai_wits_lines(pay)
                else:
                    out = json.dumps(pay, separators=(",", ":")) + "\n"
                _wits_send_all(sk, out.encode("utf-8"))
                hzf = float(mwd_runtime.get("mwd_send_hz", 0.5))
                next_send_t = _rate_sleep(next_send_t, hzf, min_hz=0.5, max_hz=12.0)
        except OSError as e:
            mwd_tool_log_line(
                f"[MWD→PulseAI] Cannot connect to {h}:{p} — {e!s}  —  start PulseAI mwd-server; set WITS_PORT={p} (or match port here)"
            )
        except Exception as e:
            mwd_tool_log_line(f"[MWD→PulseAI] Send error: {e!r}")
        finally:
            if sk is not None:
                try:
                    sk.close()
                except OSError:
                    pass
        for _ in range(25):
            if not mwd_tool_active or not mwd_runtime.get("pulseai_connect", False):
                break
            time.sleep(0.1)


def _mwd_signal_wits_connection_survey():
    """Next MWD NDJSON snapshot will emit survey + survey_sequence (PulseAI), without touching WITS."""
    global mwd_tool_active
    if not mwd_tool_active:
        return
    if not bool(mwd_runtime.get("include_survey", True)):
        return
    with mwd_tool_state_lock:
        mwd_synth["mwd_force_wits_connection_survey"] = True


# -----------------------------
# Connection Sequence (Pumps Down, Pumps Up, Survey)
# -----------------------------
def connection_sequence():
    """Time-based connection FSM when stand drilled out: pump_down → static (break/gap) → pump_up + survey."""
    global STANDPIPE_PRESSURE, TORQUE, ROP, INC, AZ, TF, MTF, HTF, GAMMA
    global GAS, MUD_WEIGHT, VIBRATION
    global PUMP_STROKES, RIG_STATE, PULSE_HEIGHT, BIT, TABLE_RPM, BIT_RPM
    global WOB, HOOK_LOAD, FLOW_IN, FLOW_OUT, MUD_WEIGHT_IN, MUD_WEIGHT_OUT, PIT_GAIN
    global SURVEY_INC, SURVEY_AZ, SURVEY_TVD, SURVEY_NS, SURVEY_EW, SURVEY_TOOL_TEMP
    global SURVEY_QUAL_BTOTAL_NT, SURVEY_QUAL_ATOTAL, SURVEY_QUAL_DIP
    global wits_block_height_display, last_survey_md, current_survey_interval_ft
    global wits_connection_sequence_active
    with rig_state_lock:
        plan_inc_base, plan_az_base = _depth_program_targets(MD)
        if wits_use_edm_trajectory:
            survey_inc_base = float(plan_inc_base)
            survey_az_base = float(plan_az_base)
            inc_noise_max = 0.05
            az_noise_max = 0.2
        else:
            survey_inc_base = float(INC)
            survey_az_base = float(AZ)
            inc_noise_max = SURVEY_INC_NOISE_MAX_DEG
            az_noise_max = SURVEY_AZ_NOISE_MAX_DEG
        survey_tvd_base = float(TVD)
        survey_ns_base = float(NS)
        survey_ew_base = float(EW)
    with rig_state_lock:
        wits_connection_sequence_active = True
    try:
        step_dt = sim_connection_step_seconds()
        # --- Phase A: pump_down / staging off bottom (time-stepped ramps) ---
        stage_steps = 5
        for i in range(stage_steps):
            frac = max(0.0, 1.0 - (i + 1) / stage_steps)
            with rig_state_lock:
                RIG_STATE = 3  # Off bottom during connection
                ROP = 0.0
                BIT = max(0.0, MD - 3.0 - (1.2 * (1.0 - frac)))  # Bit movement while racking
                wits_block_height_display = max(2.0, block_height_start * max(0.05, frac))
                PUMP_STROKES = 65.0 * frac
                STANDPIPE_PRESSURE = 3500.0 * frac
                TORQUE = random.uniform(0.5, 2.0)
                VIBRATION = random.uniform(0.1, 0.5)
                TABLE_RPM = 0.0
                BIT_RPM = 0.0
                WOB = 0.0
                HOOK_LOAD = 182.0 + random.uniform(-1.0, 1.0)
                FLOW_IN = 500.0 * frac
                FLOW_OUT = max(0.0, FLOW_IN - random.uniform(2.0, 8.0))
                MUD_WEIGHT_IN = 10.5 + random.uniform(-0.04, 0.04)
                MUD_WEIGHT_OUT = MUD_WEIGHT_IN + random.uniform(-0.05, 0.06)
                PIT_GAIN = random.uniform(-0.12, 0.15)
                PULSE_HEIGHT = MWD_PULSE_LOW_PSI
            time.sleep(step_dt)
        # --- Phase B: static window (break / survey gap) — time-based hold ---
        with rig_state_lock:
            wits_block_height_display = max(1.5, block_height_start * 0.05)
            BIT = max(0.0, MD - 4.5)
        time.sleep(sim_connection_hold_seconds())
        # --- Phase C: pump_up / circulate before drill ahead ---
        for i in range(stage_steps):
            frac = min(1.0, (i + 1) / stage_steps)
            with rig_state_lock:
                BIT = max(0.0, MD - 3.0)  # Off-bottom circulation
                wits_block_height_display = max(8.0, block_height_start * 0.25 * frac)
                PUMP_STROKES = 65.0 * frac
                STANDPIPE_PRESSURE = 3500.0 * frac
                TORQUE = random.uniform(2.0, 8.0)
                VIBRATION = random.uniform(0.5, 2.0)
                TABLE_RPM = 0.0
                BIT_RPM = 0.0
                WOB = 0.0
                HOOK_LOAD = 181.0 + random.uniform(-1.2, 1.2)
                FLOW_IN = 500.0 * frac
                FLOW_OUT = max(0.0, FLOW_IN - random.uniform(2.0, 6.0))
                MUD_WEIGHT_IN = 10.5 + random.uniform(-0.03, 0.03)
                MUD_WEIGHT_OUT = MUD_WEIGHT_IN + random.uniform(-0.05, 0.05)
                PIT_GAIN = random.uniform(-0.10, 0.12)
                PULSE_HEIGHT = MWD_PULSE_LOW_PSI
            time.sleep(step_dt)
        with rig_state_lock:
            TF = random.uniform(0, 360)
            MTF = random.uniform(0, 360)
            HTF = random.uniform(0, 360)
            # Capture survey from stand-end drilling state (before off-bottom staging drift).
            SURVEY_INC = _clamp(
                survey_inc_base + random.uniform(-inc_noise_max, inc_noise_max),
                0.0,
                90.0,
            )
            SURVEY_AZ = _normalize_angle_deg(
                survey_az_base + random.uniform(-az_noise_max, az_noise_max)
            )
            SURVEY_TVD = survey_tvd_base
            SURVEY_NS = survey_ns_base
            SURVEY_EW = survey_ew_base
            SURVEY_TOOL_TEMP = _tool_temp_target_at_md(MD, False) + random.uniform(-6.0, 6.0)
            bq, aq, dq = _draw_survey_qualifiers(SURVEY_QUAL_BTOTAL_NT, SURVEY_QUAL_ATOTAL)
            SURVEY_QUAL_BTOTAL_NT = bq
            SURVEY_QUAL_ATOTAL = aq
            SURVEY_QUAL_DIP = dq
            GAMMA = _clamp(gamma_baseline_api + random.uniform(-8.0, 8.0), 15.0, 220.0)
            GAS = random.uniform(0, 5)
            ROP = random.uniform(35, 85) if not quick_mode else random.uniform(3500, 8500)
            RIG_STATE = 1  # Resume rotating after connection
            PUMP_STROKES = 65.0
            STANDPIPE_PRESSURE = 3500.0
            FLOW_IN = 500.0
            FLOW_OUT = 495.0
            PULSE_HEIGHT = MWD_PULSE_LOW_PSI
            wits_block_height_display = block_height_start
        _mwd_signal_wits_connection_survey()
        last_survey_md = MD
        current_survey_interval_ft = next_survey_interval_ft()
    finally:
        with rig_state_lock:
            wits_connection_sequence_active = False


def restart_well_simulation() -> None:
    """Reset well / rig simulation to spud (MD 0, initial survey, default drilling params)."""
    global MD, BIT, INC, AZ, TVD, NS, EW, TF, MTF, HTF, GAMMA, ROP, last_conn_md, last_survey_md
    global current_survey_interval_ft
    global SURVEY_INC, SURVEY_AZ, SURVEY_TVD, SURVEY_NS, SURVEY_EW, SURVEY_TOOL_TEMP
    global SURVEY_QUAL_BTOTAL_NT, SURVEY_QUAL_ATOTAL, SURVEY_QUAL_DIP
    global GAS, TORQUE, STANDPIPE_PRESSURE, MUD_WEIGHT, VIBRATION
    global PUMP_STROKES, RIG_STATE, PULSE_HEIGHT, TABLE_RPM, BIT_RPM
    global WOB, HOOK_LOAD, FLOW_IN, FLOW_OUT, MUD_WEIGHT_IN, MUD_WEIGHT_OUT
    global PIT_VOLUME_TOTAL, PIT_GAIN, sliding_tf_hold, sliding_mtf_hold, sliding_htf_hold
    global wits_block_height_display, gamma_baseline_api, sim_mode
    global mwd_pulse_state, mwd_pulse_ticks_remaining, mwd_pulse_gap_ticks, wits_pulse_accum_s
    global wits_depth_gamma_target, wits_depth_hook_bias_klbf, wits_depth_gas_bias
    global wits_depth_mw_bias_ppg, wits_depth_spp_bias_psi, wits_connection_sequence_active
    global start_time, edr_wob, edr_rop, edr_torque, edr_rpm, edr_standpipe, edr_flow, edr_depth
    with rig_state_lock:
        MD = 0.0
        BIT = 0.0
        INC = 8.0
        AZ = 90.0
        TVD = 0.0
        NS = 0.0
        EW = 0.0
        SURVEY_INC = 8.0
        SURVEY_AZ = 90.0
        SURVEY_TVD = 0.0
        SURVEY_NS = 0.0
        SURVEY_EW = 0.0
        SURVEY_TOOL_TEMP = 165.0
        SURVEY_QUAL_BTOTAL_NT = 48000.0
        SURVEY_QUAL_ATOTAL = 1.0
        SURVEY_QUAL_DIP = 59.0
        last_conn_md = 0.0
        last_survey_md = 0.0
        current_survey_interval_ft = connection_depth
        wits_block_height_display = block_height_start
        TF = 0.0
        MTF = 0.0
        HTF = 0.0
        sliding_tf_hold = 0.0
        sliding_mtf_hold = 0.0
        sliding_htf_hold = 0.0
        GAMMA = 80.0
        ROP = 50.0
        GAS = 0.0
        TORQUE = 8.0
        STANDPIPE_PRESSURE = 2800.0
        PUMP_STROKES = 65.0
        TABLE_RPM = 130.0
        BIT_RPM = 130.0
        WOB = 25.0
        HOOK_LOAD = 180.0
        FLOW_IN = 500.0
        FLOW_OUT = 498.0
        MUD_WEIGHT_IN = 10.5
        MUD_WEIGHT_OUT = 10.5
        MUD_WEIGHT = 10.5
        PIT_VOLUME_TOTAL = 900.0
        PIT_GAIN = 0.0
        RIG_STATE = 1
        PULSE_HEIGHT = MWD_PULSE_LOW_PSI
        VIBRATION = 2.5
        gamma_baseline_api = 95.0
        sim_mode = "normal"
        mwd_pulse_state = 0
        mwd_pulse_ticks_remaining = 0
        mwd_pulse_gap_ticks = 0
        wits_pulse_accum_s = 0.0
        wits_depth_gamma_target = 85.0
        wits_depth_hook_bias_klbf = 0.0
        wits_depth_gas_bias = 0.0
        wits_depth_mw_bias_ppg = 0.0
        wits_depth_spp_bias_psi = 0.0
        wits_connection_sequence_active = False
        start_time = time.time()
        edr_wob = 25.0
        edr_rop = 50.0
        edr_torque = 8.0
        edr_rpm = 150.0
        edr_standpipe = 2800.0
        edr_flow = 500.0
        edr_depth = 0.0


# -----------------------------
# Rig Simulation Loop
# -----------------------------
def rig_loop():
    global MD, BIT, INC, AZ, TF, MTF, HTF, GAMMA, ROP, last_conn_md, last_survey_md, current_survey_interval_ft
    global GAS, TORQUE, STANDPIPE_PRESSURE, MUD_WEIGHT, VIBRATION
    global PUMP_STROKES, RIG_STATE, PULSE_HEIGHT
    global TABLE_RPM, BIT_RPM, WOB, HOOK_LOAD, FLOW_IN, FLOW_OUT
    global MUD_WEIGHT_IN, MUD_WEIGHT_OUT, PIT_GAIN
    global sliding_tf_hold, sliding_mtf_hold, sliding_htf_hold
    global wits_block_height_display
    while running and server_mode:
        conn_interval_ok = (MD - last_conn_md) >= float(current_survey_interval_ft)
        survey_spacing_ok = survey_interval_ok(MD, last_survey_md)
        if conn_interval_ok and survey_spacing_ok:
            connection_sequence()
            last_conn_md = MD
        delta = sim_md_delta(MD)
        with rig_state_lock:
            if delta > 0.0:
                MD += delta
                BIT = MD  # On bottom while drilling
                calc_survey(delta)
                target_inc, target_az = _depth_program_targets(MD)
                # Gradual build/turn: slightly faster INC tracking on 7k-8k build and U-turn legs.
                in_build = 7000.0 < MD <= 8000.0
                in_uturn = 15000.0 < MD <= 15000.0 + uturn_interval_ft
                inc_step = 0.28 if in_build else (0.22 if in_uturn else 0.15)
                # Never turn azimuth faster than AZ_MAX_STEP_DEG_PER_MD_FT per foot of MD
                base_az_step = 0.22 if in_uturn else (0.12 if in_build else 0.10)
                az_step = min(AZ_MAX_STEP_DEG_PER_MD_FT, base_az_step)
                # Envelope control by section (generic program only — EDM plan supplies its own shapes)
                with edm_trajectory_plan_lock:
                    _edm_ok = bool(
                        wits_use_edm_trajectory
                        and edm_trajectory_plan
                        and len(edm_trajectory_plan.get("stations") or []) >= 2
                    )
                if _edm_ok:
                    INC = _clamp(target_inc, 0.0, 90.0)
                    AZ = _normalize_angle_deg(target_az)
                else:
                    INC = max(0.0, min(90.0, INC + max(-inc_step, min(inc_step, target_inc - INC))))
                    noisy_az = _normalize_angle_deg(
                        target_az + random.uniform(-AZ_PROGRAM_NOISE_MAX_DEG, AZ_PROGRAM_NOISE_MAX_DEG)
                    )
                    AZ = _approach_angle_deg(AZ, noisy_az, az_step)
                if not _edm_ok:
                    if MD <= 7000.0:
                        INC = min(INC, 20.0)
                    elif 8000.0 < MD <= 15000.0:
                        INC = max(87.0, min(93.0, INC))
                    elif MD > 15000.0 + uturn_interval_ft:
                        INC = max(87.0, min(93.0, INC))
            else:
                # At TD: keep circulating off-bottom and stop making hole.
                RIG_STATE = 3
                BIT = max(0.0, MD - 5.0)
        with rig_state_lock:
            # Slide vs rotate: plan azimuth error on lateral (optional), else legacy random mode
            if wits_steering_enabled and delta > 0.0:
                t_inc, t_az = _depth_program_targets(MD)
                az_err = (((t_az - AZ + 180.0) % 360.0) - 180.0)
                want_slide = (
                    wits_auto_slide_lateral
                    and t_inc >= wits_lateral_inc_threshold_deg
                    and abs(az_err) > wits_slide_az_threshold_deg
                )
                if want_slide:
                    if RIG_STATE != 2:
                        RIG_STATE = 2
                        sliding_tf_hold = TF
                        sliding_mtf_hold = MTF
                        sliding_htf_hold = HTF
                else:
                    RIG_STATE = 1
            elif delta > 0.0 and random.random() < 0.15:
                if RIG_STATE != 2:
                    RIG_STATE = 2
                    sliding_tf_hold = TF
                    sliding_mtf_hold = MTF
                    sliding_htf_hold = HTF
                else:
                    RIG_STATE = 1
            if RIG_STATE == 2:
                sliding_tf_hold = _normalize_angle_deg(sliding_tf_hold + random.uniform(-2.0, 2.0))
                sliding_mtf_hold = _normalize_angle_deg(sliding_mtf_hold + random.uniform(-1.4, 1.4))
                sliding_htf_hold = _normalize_angle_deg(sliding_htf_hold + random.uniform(-1.4, 1.4))
                TF = sliding_tf_hold
                MTF = sliding_mtf_hold
                HTF = sliding_htf_hold
            else:
                RIG_STATE = 1 if delta > 0.0 else 3
                TF = _normalize_angle_deg(TF + random.uniform(-28.0, 28.0))  # Rotating: stronger wander
                MTF = _normalize_angle_deg(MTF + random.uniform(-32.0, 32.0))
                HTF = _normalize_angle_deg(HTF + random.uniform(-32.0, 32.0))
            _simulate_correlated_drilling_params(delta > 0.0)
            if delta <= 0.0:
                # TD circulation mode.
                ROP = 0.0
                WOB = 0.0
                TABLE_RPM = 0.0
                BIT_RPM = 0.0
                FLOW_IN = _clamp(FLOW_IN, 300.0, 480.0)
                FLOW_OUT = _clamp(FLOW_OUT, 290.0, 470.0)
                HOOK_LOAD = 181.0 + random.uniform(-1.0, 1.0)
            else:
                HOOK_LOAD = _clamp(
                    182.0 - WOB + wits_depth_hook_bias_klbf + random.uniform(-1.0, 1.0),
                    130.0,
                    230.0,
                )
            _update_mwd_pulse(delta > 0.0 and RIG_STATE in (1, 2) and PUMP_STROKES > 5.0)
            if RIG_STATE in (1, 2):
                cur_interval = max(1.0, float(current_survey_interval_ft))
                stand_progress = _clamp(MD - last_conn_md, 0.0, cur_interval)
                frac = stand_progress / cur_interval
                wits_block_height_display = _clamp(block_height_start * (1.0 - frac), 0.0, block_height_start)
        time.sleep(sim_tick_seconds())

# -----------------------------
# EDR Plot Widget
# -----------------------------
class EDRPlotWidget(FigureCanvasQTAgg):
    def __init__(self, parent=None, width=9, height=5, dpi=88):
        # Moderate default figure size so the canvas fits common windows; view still scales.
        self.fig = Figure(figsize=(width, height), dpi=dpi, facecolor="#030508")
        super().__init__(self.fig)
        self.setParent(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(400, 260)
        self.max_points = 1000  # Number of depth points to display
        self.depth_window = 100  # Depth window to display (feet)
        self._edr_bg = "#030508"
        self._edr_tick = "#9fb0c0"
        self._edr_grid = "#1e3548"
        self._edr_spine = "#4a6078"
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
        self.fig.patch.set_facecolor(self._edr_bg)
        # Create layout: depth track on left (column 0), plots side by side (columns 1-6), no spacing
        gs = self.fig.add_gridspec(1, 7, width_ratios=[0.5, 1, 1, 1, 1, 1, 1],
                                    hspace=0, wspace=0, left=0.04, right=0.99, top=0.92, bottom=0.2)
        
        # Depth track on the left
        ax_depth = self.fig.add_subplot(gs[0, 0])
        ax_depth.set_facecolor(self._edr_bg)
        ax_depth.tick_params(colors=self._edr_tick, labelsize=9)
        for s in ax_depth.spines.values():
            s.set_color(self._edr_spine)
        ax_depth.set_ylabel('Depth (ft)', color=self._edr_tick, fontsize=11, fontweight='bold')
        ax_depth.invert_yaxis()  # Invert so deeper = down
        ax_depth.set_xlim(-0.5, 0.5)
        ax_depth.set_xticks([])
        ax_depth.grid(True, color=self._edr_grid, alpha=0.55, linestyle='--', axis='y')
        self.ax_depth = ax_depth
        
        # Plot 1: WOB
        ax1 = self.fig.add_subplot(gs[0, 1], sharey=ax_depth)
        ax1.set_facecolor(self._edr_bg)
        ax1.tick_params(colors=self._edr_tick, labelsize=8)
        for s in ax1.spines.values():
            s.set_color(self._edr_spine)
        ax1.set_xlabel('WOB (klbs)', color='#f0b429', fontsize=9, fontweight='bold')
        ax1.set_title('WOB', color='#f0b429', fontsize=10, fontweight='bold', pad=5)
        ax1.invert_yaxis()
        ax1.set_yticklabels([])
        self.line_wob, = ax1.plot([], [], color='#f0b429', linewidth=1.8)
        ax1.grid(True, color=self._edr_grid, alpha=0.55, linestyle='--')
        ax1.set_xlim(0, 60)
        self.ax_wob = ax1
        
        # Plot 2: ROP
        ax2 = self.fig.add_subplot(gs[0, 2], sharey=ax_depth)
        ax2.set_facecolor(self._edr_bg)
        ax2.tick_params(colors=self._edr_tick, labelsize=8)
        for s in ax2.spines.values():
            s.set_color(self._edr_spine)
        ax2.set_xlabel('ROP (ft/hr)', color='#00e5ff', fontsize=9, fontweight='bold')
        ax2.set_title('ROP', color='#00e5ff', fontsize=10, fontweight='bold', pad=5)
        ax2.invert_yaxis()
        ax2.set_yticklabels([])
        self.line_rop, = ax2.plot([], [], color='#00e5ff', linewidth=1.8)
        ax2.grid(True, color=self._edr_grid, alpha=0.55, linestyle='--')
        ax2.set_xlim(0, 100)
        self.ax_rop = ax2
        
        # Plot 3: Torque
        ax3 = self.fig.add_subplot(gs[0, 3], sharey=ax_depth)
        ax3.set_facecolor(self._edr_bg)
        ax3.tick_params(colors=self._edr_tick, labelsize=8)
        for s in ax3.spines.values():
            s.set_color(self._edr_spine)
        ax3.set_xlabel('Torque (kft-lbs)', color='#ff9f43', fontsize=9, fontweight='bold')
        ax3.set_title('Torque', color='#ff9f43', fontsize=10, fontweight='bold', pad=5)
        ax3.invert_yaxis()
        ax3.set_yticklabels([])
        self.line_torque, = ax3.plot([], [], color='#ff9f43', linewidth=1.8)
        ax3.grid(True, color=self._edr_grid, alpha=0.55, linestyle='--')
        ax3.set_xlim(0, 20)
        self.ax_torque = ax3
        
        # Plot 4: RPM
        ax4 = self.fig.add_subplot(gs[0, 4], sharey=ax_depth)
        ax4.set_facecolor(self._edr_bg)
        ax4.tick_params(colors=self._edr_tick, labelsize=8)
        for s in ax4.spines.values():
            s.set_color(self._edr_spine)
        ax4.set_xlabel('RPM', color='#5ee87a', fontsize=9, fontweight='bold')
        ax4.set_title('RPM', color='#5ee87a', fontsize=10, fontweight='bold', pad=5)
        ax4.invert_yaxis()
        ax4.set_yticklabels([])
        self.line_rpm, = ax4.plot([], [], color='#5ee87a', linewidth=1.8)
        ax4.grid(True, color=self._edr_grid, alpha=0.55, linestyle='--')
        ax4.set_xlim(0, 250)
        self.ax_rpm = ax4
        
        # Plot 5: Standpipe Pressure
        ax5 = self.fig.add_subplot(gs[0, 5], sharey=ax_depth)
        ax5.set_facecolor(self._edr_bg)
        ax5.tick_params(colors=self._edr_tick, labelsize=8)
        for s in ax5.spines.values():
            s.set_color(self._edr_spine)
        ax5.set_xlabel('Pressure (psi)', color='#d084fc', fontsize=9, fontweight='bold')
        ax5.set_title('Standpipe', color='#d084fc', fontsize=10, fontweight='bold', pad=5)
        ax5.invert_yaxis()
        ax5.set_yticklabels([])
        self.line_standpipe, = ax5.plot([], [], color='#d084fc', linewidth=1.8)
        ax5.grid(True, color=self._edr_grid, alpha=0.55, linestyle='--')
        ax5.set_xlim(2000, 4000)
        self.ax_standpipe = ax5
        
        # Plot 6: Flow Rate
        ax6 = self.fig.add_subplot(gs[0, 6], sharey=ax_depth)
        ax6.set_facecolor(self._edr_bg)
        ax6.tick_params(colors=self._edr_tick, labelsize=8)
        for s in ax6.spines.values():
            s.set_color(self._edr_spine)
        ax6.set_xlabel('Flow (gpm)', color='#ff7b72', fontsize=9, fontweight='bold')
        ax6.set_title('Flow', color='#ff7b72', fontsize=10, fontweight='bold', pad=5)
        ax6.invert_yaxis()
        ax6.set_yticklabels([])
        self.line_flow, = ax6.plot([], [], color='#ff7b72', linewidth=1.8)
        ax6.grid(True, color=self._edr_grid, alpha=0.55, linestyle='--')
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
        self.setObjectName("scarSurveyDialog")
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
            values_layout.addWidget(QLabel("0107 Survey Inc:"), row, 0)
            values_layout.addWidget(QLabel(f"{survey_data.get('inc', 0):.2f}°"), row, 1)
            row += 1
            values_layout.addWidget(QLabel("0109 Survey Az:"), row, 0)
            values_layout.addWidget(QLabel(f"{survey_data.get('az', 0):.2f}°"), row, 1)
            row += 1
            values_layout.addWidget(QLabel("0110 Cont. Inc:"), row, 0)
            values_layout.addWidget(QLabel(f"{survey_data.get('cont_inc', survey_data.get('inc', 0)):.2f}°"), row, 1)
            row += 1
            values_layout.addWidget(QLabel("0111 Cont. Az:"), row, 0)
            values_layout.addWidget(QLabel(f"{survey_data.get('cont_az', survey_data.get('az', 0)):.2f}°"), row, 1)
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
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        
        self.setLayout(layout)

# -----------------------------
# MWD Tool — live plot (standpipe w/ noise, decoded pulse)
# -----------------------------
class MWDToolPlotWidget(FigureCanvasQTAgg):
    def __init__(self, parent=None, width=8.5, height=2.8, dpi=96):
        self.fig = Figure(figsize=(width, height), dpi=dpi, facecolor="#030508")
        super().__init__(self.fig)
        self.setParent(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(280, 160)
        self.spp = deque(maxlen=450)
        self.dpp = deque(maxlen=450)
        self.fig.patch.set_facecolor("#030508")
        _bg = "#060b10"
        self.ax1 = self.fig.add_subplot(2, 1, 1, facecolor=_bg)
        self.ax2 = self.fig.add_subplot(2, 1, 2, facecolor=_bg)
        for ax in (self.ax1, self.ax2):
            ax.tick_params(colors="#9fb0c0", labelsize=6)
            for s in ax.spines.values():
                s.set_color("#4a6078")
        self.ax1.set_ylabel("SPP (psi)", color="#00e5ff", fontsize=7)
        self.ax2.set_ylabel("DPP MWD", color="#f0b429", fontsize=7)
        self.ax2.set_xlabel("Samples", color="#7a94ac", fontsize=6)
        self.fig.subplots_adjust(left=0.1, right=0.99, top=0.93, bottom=0.24, hspace=0.45)
        (self.ln1,) = self.ax1.plot([], [], color="#00e5ff", linewidth=0.75)
        (self.ln2,) = self.ax2.plot([], [], color="#f0b429", linewidth=0.75)
        self.ax1.grid(True, color="#1e3548", linestyle="--", alpha=0.55)
        self.ax2.grid(True, color="#1e3548", linestyle="--", alpha=0.55)
        self.draw()

    def add_point(self, spp: float, dpp: float) -> None:
        self.spp.append(spp)
        self.dpp.append(dpp)
        n = list(range(len(self.spp)))
        self.ln1.set_data(n, list(self.spp))
        self.ln2.set_data(n, list(self.dpp))
        if self.spp:
            self.ax1.set_xlim(0, max(30, len(self.spp) - 1))
            lo, hi = min(self.spp), max(self.spp)
            pad = max(5.0, 0.01 * (hi - lo or 1))
            self.ax1.set_ylim(lo - pad, hi + pad)
            self.ax2.set_xlim(0, max(30, len(self.dpp) - 1))
            dlo, dhi = min(self.dpp), max(self.dpp)
            dpad = max(5.0, 0.05 * (dhi - dlo or 1))
            self.ax2.set_ylim(dlo - dpad, dhi + dpad)
        self.draw()

# --- Tactical / command-console theme — graphite panels, HUD cyan + amber accents (UI only) ---
SCARSPACE_APP_STYLESHEET = """
QWidget#scarspaceMain { background-color: #030508; color: #dde6ee; }
QWidget {
  font-family: "Bahnschrift", "Segoe UI Semibold", "Segoe UI", "Roboto", system-ui, sans-serif;
  font-size: 13px;
  letter-spacing: 0.02em;
  color: #dde6ee;
}
QScrollArea { background: transparent; border: none; }
QTabWidget::pane, QTabWidget#scarMainTabs::pane {
  border: 1px solid #1a2838;
  border-radius: 4px;
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #0c1118, stop:1 #060a10);
  top: -1px;
  padding: 4px 4px 8px 4px;
}
QTabBar::tab {
  background: transparent;
  color: #6a8299;
  padding: 9px 18px;
  margin-right: 1px;
  border-top-left-radius: 3px;
  border-top-right-radius: 3px;
  min-width: 5em;
  border: 1px solid transparent;
  font-weight: 600;
}
QTabBar::tab:selected {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #101820, stop:1 #0a0f16);
  color: #e8f4ff;
  border: 1px solid #233548;
  border-bottom: 3px solid #00d4be;
}
QTabBar::tab:hover:!selected { background: #0c121a; color: #b8c9d9; border: 1px solid #1c2836; }
QGroupBox {
  font-weight: 600;
  color: #9fb0c4;
  border: 1px solid #1f3044;
  border-radius: 4px;
  margin-top: 16px;
  padding: 14px 10px 10px 10px;
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #0a0f16, stop:1 #06090e);
}
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 6px; color: #e8a838; font-size: 11px; letter-spacing: 0.06em; }
QLineEdit {
  background: #05080c;
  color: #e4edf5;
  border: 1px solid #1e3244;
  border-radius: 3px;
  padding: 6px 10px;
  selection-background-color: #0d4a42;
  selection-color: #e8fff9;
}
QPlainTextEdit, QTextEdit {
  background: #05080c;
  color: #e4edf5;
  border: 1px solid #1e3244;
  border-radius: 3px;
  padding: 6px 10px;
  selection-background-color: #0d4a42;
  selection-color: #e8fff9;
}
QListWidget, QTableWidget, QTableView {
  background: #05080c;
  alternate-background-color: #080d14;
  color: #dde6ee;
  border: 1px solid #1e3244;
  border-radius: 3px;
  gridline-color: #152434;
}
QTableWidget::item:selected, QTableView::item:selected {
  background: #0d2830;
  color: #e8fffb;
}
QHeaderView::section {
  background: #0a1018;
  color: #7a94ac;
  padding: 7px 10px;
  border: none;
  border-bottom: 1px solid #00a896;
  font-weight: 700;
  font-size: 11px;
  letter-spacing: 0.04em;
}
QPushButton {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #121a24, stop:1 #0a1018);
  color: #d4e3f0;
  border: 1px solid #2a4058;
  border-radius: 3px;
  padding: 8px 16px;
  min-height: 22px;
  font-weight: 600;
}
QPushButton:hover { background: #151f2a; border-color: #3d5a78; color: #f0f7fc; }
QPushButton:pressed { background: #080c10; border-color: #00a896; }
QPushButton:disabled { color: #4a5a68; background: #06090c; border-color: #1a222c; }
QPushButton#btnPrimary {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #0a2522, stop:1 #061816);
  color: #8fffea;
  border: 1px solid #00c9b0;
  font-weight: 700;
  letter-spacing: 0.04em;
}
QPushButton#btnPrimary:hover {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #0d3530, stop:1 #082220);
  border-color: #33ffd6;
  color: #eafffb;
}
QPushButton#btnPrimary:pressed { background: #051210; border-color: #00997c; color: #b8fff0; }
QCheckBox, QRadioButton { spacing: 8px; color: #b0c2d4; }
QCheckBox::indicator, QRadioButton::indicator {
  width: 16px; height: 16px; border-radius: 2px;
  border: 1px solid #3d5468; background: #05080c;
}
QRadioButton::indicator { border-radius: 8px; }
QCheckBox::indicator:hover, QRadioButton::indicator:hover { border-color: #00d4be; }
QCheckBox::indicator:checked, QRadioButton::indicator:checked {
  background: #063d38; border: 1px solid #00d4be;
}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled { background: #0a0e12; border-color: #283541; }
QComboBox {
  background: #05080c; color: #e4edf5; border: 1px solid #1e3244; border-radius: 3px;
  padding: 5px 12px; min-height: 26px;
}
QComboBox::drop-down { border: none; width: 1.2em; }
QDoubleSpinBox, QSpinBox {
  background: #05080c; color: #e4edf5; border: 1px solid #1e3244; border-radius: 3px; padding: 5px 8px;
  min-height: 24px;
  font-family: "Cascadia Mono", "Consolas", monospace;
}
QScrollBar:vertical { width: 11px; background: #06090e; margin: 0; border-radius: 2px; }
QScrollBar::handle:vertical {
  background: #2a4055; min-height: 36px; border-radius: 2px; margin: 2px;
}
QScrollBar::handle:vertical:hover { background: #00a896; }
QScrollBar:horizontal { height: 11px; background: #06090e; }
QScrollBar::handle:horizontal { background: #2a4055; min-width: 36px; border-radius: 2px; margin: 2px; }
QScrollBar::handle:horizontal:hover { background: #00a896; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QSplitter::handle { background: #1a2838; }
QSplitter::handle:hover { background: #00d4be; }
QToolTip {
  background: #0a1018; color: #dde6ee; border: 1px solid #2a4058; border-radius: 3px; padding: 6px 10px;
  font-size: 12px;
}
QLabel#scarStatusBar {
  color: #b8e8dc;
  background: #080d14;
  border: 1px solid #1e3244;
  border-left: 3px solid #00d4be;
  border-radius: 3px;
  padding: 9px 14px;
  font-weight: 600;
  font-size: 12px;
  letter-spacing: 0.05em;
  font-family: "Cascadia Mono", "Consolas", monospace;
}
QLabel#ipValue, QLabel#mwdIpValue { color: #5eead4; font-weight: 700; font-size: 13px; font-family: "Cascadia Mono", "Consolas", monospace; }
QLabel#subheading {
  color: #8faabe; font-size: 12px; font-weight: 600; padding: 6px 0 4px 0; letter-spacing: 0.08em;
}
QLabel#bodyHint { color: #6b849c; font-size: 12px; line-height: 1.45; }
QLabel#mwdStatusHint { color: #8faabe; font-size: 12px; font-family: "Cascadia Mono", "Consolas", monospace; }
QTextEdit#witsFeedDisplay {
  background: #040608;
  color: #a8e6dc;
  border: 1px solid #1a3042;
  border-radius: 3px;
  padding: 8px 10px;
  selection-background-color: #0d3d38;
  font-family: "Cascadia Mono", "Consolas", "Courier New", monospace;
  font-size: 11px;
}
QTextEdit#simFeedDisplay {
  background: #040608;
  color: #a8e6dc;
  border: 1px solid #1a3042;
  border-radius: 3px;
  padding: 8px 10px;
  selection-background-color: #0d3d38;
  font-family: "Cascadia Mono", "Consolas", monospace;
  font-size: 11px;
}
QListWidget#witsChannelList {
  background: #05080c;
  color: #cde9f2;
  border: 1px solid #1e3244;
  border-radius: 3px;
  padding: 6px;
  font-family: "Cascadia Mono", "Consolas", monospace;
  font-size: 11px;
}
QListWidget#witsChannelList::item { padding: 3px 6px; }
QListWidget#witsChannelList::item:selected { background: #0d2834; color: #e8fffb; border-radius: 2px; }
QTableWidget#witsChannelTable {
    background-color: #05080c;
    alternate-background-color: #080d14;
    gridline-color: #152434;
    color: #dde6ee;
    border-radius: 3px;
    border: 1px solid #1e3244;
    font-family: 'Cascadia Mono', Consolas, monospace;
    font-size: 10px;
}
QTableWidget#witsChannelTable::item:selected {
    background: #0d2834;
    color: #e8fffb;
}
QSplitter#witsChannelsFeedSplit::handle, QSplitter#witsLeftSplit::handle {
    background: #1e3548;
    width: 4px;
    height: 4px;
}
QSplitter#witsChannelsFeedSplit::handle:hover, QSplitter#witsLeftSplit::handle:hover {
    background: #00a896;
}
QToolButton#witsOptionsToggle {
    background: #0a1018;
    color: #9fb6cc;
    border: 1px solid #1e3548;
    border-radius: 4px;
    padding: 6px 10px;
    font-weight: 600;
    text-align: left;
}
QToolButton#witsOptionsToggle:checked {
    color: #e8fffb;
    border-color: #00a896;
}
QToolButton#witsOptionsToggle:hover { background: #0d1824; color: #dde6ee; }
QWidget#witsOptionsBody {
    background: #05080c;
    border: 1px solid #1e3548;
    border-radius: 4px;
}
QTableWidget#simDataTable {
  background: #05080c;
  alternate-background-color: #080d14;
  color: #cde9f2;
  border: 1px solid #1e3244;
  border-radius: 3px;
  gridline-color: #152434;
  font-family: "Cascadia Mono", "Consolas", monospace;
  font-size: 11px;
}
QTableWidget#simDataTable::item:selected {
  background: #0d2834;
  color: #e8fffb;
}
QTabWidget#simInnerTabs::pane {
  border: 1px solid #1e3244;
  border-radius: 3px;
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #0a1018, stop:1 #05080c);
  top: -1px;
  padding: 4px 4px 6px 4px;
}
QTabWidget#simInnerTabs QTabBar::tab {
  color: #7a94ac;
}
QTabWidget#simInnerTabs QTabBar::tab:selected {
  color: #e8f4ff;
  border-bottom: 3px solid #00d4be;
}
QFrame#scarTopAccent {
  background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
    stop:0 #1a1008, stop:0.12 #e8a020, stop:0.45 #00d4be, stop:0.78 #00786c, stop:1 #030508);
  min-height: 5px; max-height: 5px; border: none;
}
QFrame#scarAppHeader {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #0a0e14, stop:1 #030508);
  border: none;
  border-bottom: 1px solid #1a2838;
  padding: 0;
}
QLabel#appTitle {
  color: #eef6fc;
  font-size: 19px;
  font-weight: 700;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}
QLabel#appSubtitle { color: #7a94ac; font-size: 11px; font-weight: 500; padding-top: 4px; letter-spacing: 0.06em; }
QLabel#appVer {
  color: #00d4be;
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.12em;
  padding: 6px 11px;
  background: #05080c;
  border: 1px solid #1e3244;
  border-radius: 2px;
  margin-bottom: 2px;
  font-family: "Cascadia Mono", "Consolas", monospace;
}
QFrame#scarTabShell {
  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #080d14, stop:1 #030508);
  border: 1px solid #1a2838;
  border-radius: 5px;
  margin: 0 8px 12px 8px;
}
QListWidget::item:selected { background: #0d2834; color: #e8fffb; border-radius: 2px; }
QListWidget::item:hover:!selected { background: #0c121a; border-radius: 2px; }
QComboBox QAbstractItemView {
  background: #05080c; color: #dde6ee; border: 1px solid #1e3244; border-radius: 3px; padding: 4px;
  selection-background-color: #0d3530; selection-color: #ecfffa;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus,
QDoubleSpinBox:focus, QSpinBox:focus, QComboBox:focus {
  border: 1px solid #00d4be;
}
QDialogButtonBox QPushButton { min-width: 88px; }
QLabel#edrWob { color: #f0b429; font-weight: 700; font-size: 12px; font-family: "Cascadia Mono", "Consolas", monospace; }
QLabel#edrRop { color: #00e5ff; font-weight: 700; font-size: 12px; font-family: "Cascadia Mono", "Consolas", monospace; }
QLabel#edrTq { color: #ff9f43; font-weight: 700; font-size: 12px; font-family: "Cascadia Mono", "Consolas", monospace; }
QLabel#edrRpm { color: #5ee87a; font-weight: 700; font-size: 12px; font-family: "Cascadia Mono", "Consolas", monospace; }
QLabel#edrSpp { color: #d084fc; font-weight: 700; font-size: 12px; font-family: "Cascadia Mono", "Consolas", monospace; }
QLabel#edrFlow{ color: #ff7b72; font-weight: 700; font-size: 12px; font-family: "Cascadia Mono", "Consolas", monospace; }
QLabel#edrDepth{ color: #e8eef4; font-weight: 700; font-size: 12px; font-family: "Cascadia Mono", "Consolas", monospace; }
QMessageBox, QDialog#scarSurveyDialog { background-color: #030508; color: #dde6ee; }
QDialog QLineEdit, QDialog QComboBox, QDialog QTextEdit { background: #05080c; }
"""


def scarspace_apply_app_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    app.setStyleSheet(SCARSPACE_APP_STYLESHEET)


def _scarspace_scroll_host(inner: QWidget) -> QScrollArea:
    """Fills available space; inner widget scrolls if taller than the viewport."""
    s = QScrollArea()
    s.setWidgetResizable(True)
    s.setFrameShape(QFrame.Shape.NoFrame)
    s.setWidget(inner)
    s.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    s.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    s.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    return s


class ScarCollapsiblePanel(QWidget):
    """Click header to expand/collapse a block of WITS sim controls."""

    def __init__(self, title: str, parent=None, start_expanded: bool = False):
        super().__init__(parent)
        self._toggle = QToolButton()
        self._toggle.setObjectName("witsOptionsToggle")
        self._toggle.setText(title)
        self._toggle.setCheckable(True)
        self._toggle.setChecked(start_expanded)
        self._toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self._body = QWidget()
        self._body.setObjectName("witsOptionsBody")
        self._body_layout = QVBoxLayout(self._body)
        self._body_layout.setContentsMargins(10, 8, 10, 10)
        self._body_layout.setSpacing(8)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 4)
        root.setSpacing(2)
        root.addWidget(self._toggle)
        root.addWidget(self._body)
        self._toggle.toggled.connect(self._on_toggled)
        self._on_toggled(start_expanded)

    def _on_toggled(self, expanded: bool) -> None:
        self._body.setVisible(expanded)
        self._toggle.setArrowType(
            Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow
        )

    def content_layout(self) -> QVBoxLayout:
        return self._body_layout


# -----------------------------
# UI
# -----------------------------
class Simulator(QWidget):
    # Signal for thread-safe UI updates
    data_update_signal = pyqtSignal(str)
    survey_complete_signal = pyqtSignal(dict)  # Signal when survey completes
    survey_log_signal = pyqtSignal(str)  # Signal for survey log updates
    mwd_log_signal = pyqtSignal(str)  # MWD tool / TCP log
    
    def __init__(self):
        super().__init__()
        self.setObjectName("scarspaceMain")
        self.setWindowTitle("ScarSpace · WITS & MWD Simulator v1.30")
        icon_path = _resolve_app_icon_path()
        if icon_path:
            try:
                self.setWindowIcon(QIcon(icon_path))
            except Exception:
                pass
        self.setGeometry(200, 200, 1100, 900)
        self.setMinimumSize(800, 640)
        
        # Connect signal to slot for thread-safe updates
        self.data_update_signal.connect(self.update_display_safe)
        self.survey_complete_signal.connect(self.show_survey_window)
        self.survey_log_signal.connect(self.append_survey_log)
        self.mwd_log_signal.connect(self._append_mwd_log)
        _mwd_log_emit[0] = self.mwd_log_signal.emit

        # Survey data type: "standard" or "6axis" (shared by WITS and Survey tabs)
        self.survey_data_mode = "standard"
        self.well_name_counter = 1
        if not well_manager.names():
            well_manager.add(make_default_well_session("Well-1", server_port))
        self.selected_well_name = active_well_name
        
        # Create tab widget
        tabs = QTabWidget()
        self.scar_main_tabs = tabs
        tabs.setObjectName("scarMainTabs")
        tabs.setDocumentMode(True)
        tabs.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        
        # WITS Simulator Tab (scrollable so feed + channel list are not clipped)
        wits_inner = QWidget()
        wits_layout = QVBoxLayout(wits_inner)
        wits_layout.setContentsMargins(10, 10, 10, 12)
        self.status = QLabel("Stopped")
        self.status.setObjectName("scarStatusBar")
        wits_layout.addWidget(self.status)

        # Server IP and Port Configuration
        server_info_layout = QHBoxLayout()
        server_info_layout.addWidget(QLabel("Server IP:"))
        self.ip_label = QLabel(get_local_ip())
        self.ip_label.setObjectName("ipValue")
        self.ip_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        server_info_layout.addWidget(self.ip_label)
        
        # Copy IP button (no max width — theme padding needs room or label looks clipped)
        self.copy_ip_btn = QPushButton("Copy IP")
        self.copy_ip_btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.copy_ip_btn.clicked.connect(self.copy_ip)
        server_info_layout.addWidget(self.copy_ip_btn)
        
        server_info_layout.addWidget(QLabel("Port:"))
        self.port_input = QLineEdit()
        self.port_input.setText(str(server_port))
        self.port_input.setMaximumWidth(100)
        server_info_layout.addWidget(self.port_input)
        
        # Copy Port button
        self.copy_port_btn = QPushButton("Copy Port")
        self.copy_port_btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.copy_port_btn.clicked.connect(self.copy_port)
        server_info_layout.addWidget(self.copy_port_btn)
        
        # Copy IP:Port button
        self.copy_address_btn = QPushButton("Copy IP:Port")
        self.copy_address_btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.copy_address_btn.clicked.connect(self.copy_address)
        server_info_layout.addWidget(self.copy_address_btn)
        
        server_info_layout.addStretch()
        wits_layout.addLayout(server_info_layout)

        multi_well_group = QGroupBox("Multi-Well TCP Sessions")
        multi_well_layout = QVBoxLayout()
        selector_row = QHBoxLayout()
        selector_row.addWidget(QLabel("Well:"))
        self.well_selector = QComboBox()
        self.well_selector.currentTextChanged.connect(self.on_well_selected)
        selector_row.addWidget(self.well_selector)
        self.add_well_btn = QPushButton("Add Well")
        self.add_well_btn.clicked.connect(self.add_well_session)
        self.remove_well_btn = QPushButton("Remove Well")
        self.remove_well_btn.clicked.connect(self.remove_well_session)
        selector_row.addWidget(self.add_well_btn)
        selector_row.addWidget(self.remove_well_btn)
        selector_row.addStretch()
        multi_well_layout.addLayout(selector_row)

        well_cfg = QHBoxLayout()
        well_cfg.addWidget(QLabel("Port"))
        self.well_port_spin = QSpinBox()
        self.well_port_spin.setRange(1, 65535)
        self.well_port_spin.valueChanged.connect(self.apply_selected_well_settings)
        well_cfg.addWidget(self.well_port_spin)
        well_cfg.addWidget(QLabel("Trajectory Source"))
        self.well_trajectory_combo = QComboBox()
        self.well_trajectory_combo.addItems(["Survey Stations", "Definitive Plan"])
        self.well_trajectory_combo.currentIndexChanged.connect(self.apply_selected_well_settings)
        well_cfg.addWidget(self.well_trajectory_combo)
        well_cfg.addWidget(QLabel("Plan Tracking"))
        self.well_plan_mode_combo = QComboBox()
        self.well_plan_mode_combo.addItems(["Exact Well Plan", "Plan With Deviation"])
        self.well_plan_mode_combo.currentIndexChanged.connect(self.apply_selected_well_settings)
        well_cfg.addWidget(self.well_plan_mode_combo)
        well_cfg.addWidget(QLabel("Max Lateral Dev (ft)"))
        self.edm_max_lateral_dev_spin = QDoubleSpinBox()
        self.edm_max_lateral_dev_spin.setRange(1.0, 100.0)
        self.edm_max_lateral_dev_spin.setDecimals(1)
        self.edm_max_lateral_dev_spin.setSingleStep(1.0)
        self.edm_max_lateral_dev_spin.setValue(float(EDM_MAX_LATERAL_DEVIATION_FT))
        self.edm_max_lateral_dev_spin.valueChanged.connect(self.apply_selected_well_settings)
        well_cfg.addWidget(self.edm_max_lateral_dev_spin)
        well_cfg.addWidget(QLabel("Survey Mode"))
        self.well_survey_mode_combo = QComboBox()
        self.well_survey_mode_combo.addItems(["Standard Survey", "6-Axis Survey"])
        self.well_survey_mode_combo.currentIndexChanged.connect(self.apply_selected_well_settings)
        well_cfg.addWidget(self.well_survey_mode_combo)
        self.import_well_edm_btn = QPushButton("Import EDM For Well")
        self.import_well_edm_btn.clicked.connect(self.import_edm_for_selected_well)
        well_cfg.addWidget(self.import_well_edm_btn)
        well_cfg.addStretch()
        multi_well_layout.addLayout(well_cfg)

        self.multi_well_status = QLabel("No wells configured")
        self.multi_well_status.setObjectName("bodyHint")
        multi_well_layout.addWidget(self.multi_well_status)
        multi_well_group.setLayout(multi_well_layout)
        wits_layout.addWidget(multi_well_group)

        # Buttons
        btn_layout = QHBoxLayout()
        self.start = QPushButton("Start")
        self.start.setObjectName("btnPrimary")
        self.stop = QPushButton("Stop")
        self.stop.setEnabled(False)
        self.start.clicked.connect(self.start_sim)
        self.stop.clicked.connect(self.stop_sim)
        self.restart_well_btn = QPushButton("Restart Well")
        self.restart_well_btn.setToolTip(
            "Reset MD, bit depth, survey, and drilling channels to spud (0 ft). "
            "Simulation keeps running if already started."
        )
        self.restart_well_btn.clicked.connect(self.restart_well)
        btn_layout.addWidget(self.start)
        btn_layout.addWidget(self.stop)
        btn_layout.addWidget(self.restart_well_btn)
        btn_layout.addStretch()
        wits_layout.addLayout(btn_layout)

        self.wits_options_panel = ScarCollapsiblePanel(
            "Simulator options (data view, checkboxes, steering)",
            start_expanded=False,
        )
        opt = self.wits_options_panel.content_layout()

        self.quick_checkbox = QCheckBox("Quick Simulator Mode")
        self.slow_checkbox = QCheckBox(f"Real Well Mode (~{int(REAL_WELL_TD_DAYS)} days to TD)")
        self.server_checkbox = QCheckBox("Server Mode")
        self.server_checkbox.setChecked(True)
        opt.addWidget(self.quick_checkbox)
        opt.addWidget(self.slow_checkbox)
        real_days_row = QHBoxLayout()
        real_days_row.addWidget(QLabel("Real Well TD target"))
        self.real_well_days_spin = QDoubleSpinBox()
        self.real_well_days_spin.setRange(1.0, 120.0)
        self.real_well_days_spin.setDecimals(1)
        self.real_well_days_spin.setSingleStep(1.0)
        self.real_well_days_spin.setValue(float(REAL_WELL_TD_DAYS))
        self.real_well_days_spin.setSuffix(" days")
        self.real_well_days_spin.setEnabled(False)
        self.real_well_days_spin.valueChanged.connect(self.on_real_well_days_changed)
        real_days_row.addWidget(self.real_well_days_spin)
        real_days_row.addStretch()
        opt.addLayout(real_days_row)
        opt.addWidget(self.server_checkbox)
        self.quick_checkbox.toggled.connect(self.on_speed_mode_toggled)
        self.slow_checkbox.toggled.connect(self.on_speed_mode_toggled)

        data_mode_layout = QHBoxLayout()
        data_mode_layout.addWidget(QLabel("Data View:"))
        self.data_mode = QComboBox()
        self.data_mode.addItems(["Raw WITS"])
        self.data_mode.currentTextChanged.connect(self.on_data_mode_changed)
        data_mode_layout.addWidget(self.data_mode)
        opt.addLayout(data_mode_layout)
        opt.addWidget(QLabel("WITS is sent as standard Level 0 over TCP."))

        survey_type_layout = QHBoxLayout()
        survey_type_layout.addWidget(QLabel("Survey data:"))
        self.survey_type_combo_wits = QComboBox()
        self.survey_type_combo_wits.addItems(["Standard Survey", "6-Axis Survey"])
        self.survey_type_combo_wits.currentIndexChanged.connect(self.on_survey_data_type_changed)
        survey_type_layout.addWidget(self.survey_type_combo_wits)
        survey_type_layout.addStretch()
        opt.addLayout(survey_type_layout)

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
        opt.addLayout(send_toggles_layout)

        wits_sim_row = QHBoxLayout()
        self.wits_edm_traj_cb = QCheckBox("Use EDM survey trajectory (when EDM loaded)")
        self.wits_edm_traj_cb.setChecked(True)
        self.wits_edm_traj_cb.setToolTip(
            "When enabled, steering targets use EDM trajectory for the active well. "
            "If trajectory source is Definitive Plan, definitive well-plan stations are used; "
            "otherwise survey stations are used. If unchecked, built-in generic program is used."
        )
        self.wits_edm_traj_cb.toggled.connect(self.sync_wits_rig_options_from_ui)
        wits_sim_row.addWidget(self.wits_edm_traj_cb)
        wits_sim_row.addWidget(QLabel("Pulse data rate"))
        self.wits_pulse_bps_spin = QDoubleSpinBox()
        self.wits_pulse_bps_spin.setRange(0.05, 4.0)
        self.wits_pulse_bps_spin.setDecimals(2)
        self.wits_pulse_bps_spin.setSingleStep(0.05)
        self.wits_pulse_bps_spin.setValue(0.5)
        self.wits_pulse_bps_spin.setSuffix(" bps")
        self.wits_pulse_bps_spin.setToolTip(
            "Mud-pulse phase timing on channel 0134 (low/high rails follow MWD pulse height ref)"
        )
        self.wits_pulse_bps_spin.valueChanged.connect(self.sync_wits_rig_options_from_ui)
        wits_sim_row.addWidget(self.wits_pulse_bps_spin)
        wits_sim_row.addStretch()
        opt.addLayout(wits_sim_row)

        wits_steer_row = QHBoxLayout()
        self.wits_steering_cb = QCheckBox("Plan-based slide vs rotate (vs random)")
        self.wits_steering_cb.setChecked(True)
        self.wits_steering_cb.toggled.connect(self.sync_wits_rig_options_from_ui)
        wits_steer_row.addWidget(self.wits_steering_cb)
        self.wits_auto_slide_lat_cb = QCheckBox("Auto-slide only lateral (Inc ≥)")
        self.wits_auto_slide_lat_cb.setChecked(True)
        self.wits_auto_slide_lat_cb.toggled.connect(self.sync_wits_rig_options_from_ui)
        wits_steer_row.addWidget(self.wits_auto_slide_lat_cb)
        self.wits_lat_inc_spin = QDoubleSpinBox()
        self.wits_lat_inc_spin.setRange(0.0, 90.0)
        self.wits_lat_inc_spin.setDecimals(1)
        self.wits_lat_inc_spin.setValue(85.0)
        self.wits_lat_inc_spin.setSuffix(" °")
        self.wits_lat_inc_spin.valueChanged.connect(self.sync_wits_rig_options_from_ui)
        wits_steer_row.addWidget(self.wits_lat_inc_spin)
        wits_steer_row.addWidget(QLabel("Slide if |ΔAz| >"))
        self.wits_slide_az_spin = QDoubleSpinBox()
        self.wits_slide_az_spin.setRange(0.5, 30.0)
        self.wits_slide_az_spin.setDecimals(1)
        self.wits_slide_az_spin.setValue(4.0)
        self.wits_slide_az_spin.setSuffix(" °")
        self.wits_slide_az_spin.valueChanged.connect(self.sync_wits_rig_options_from_ui)
        wits_steer_row.addWidget(self.wits_slide_az_spin)
        wits_steer_row.addStretch()
        opt.addLayout(wits_steer_row)

        wits_layout.addWidget(self.wits_options_panel)

        self.data_display = QTextEdit()
        self.data_display.setObjectName("witsFeedDisplay")
        self.data_display.setReadOnly(True)
        self.data_display.setMinimumHeight(120)
        self.data_display.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.data_display.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.data_display.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.data_display.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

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

        # Channel list (checkable: unchecked = channel disabled in WITS output)
        self.channel_list = QListWidget()
        self.channel_list.setObjectName("witsChannelList")
        self.channel_list.itemChanged.connect(self.on_channel_item_changed)
        self.channel_list.itemSelectionChanged.connect(self.on_channel_selected)
        self.update_channel_list()
        ch_label = QLabel("Active WITS Channels (uncheck to disable in output):")
        ch_label.setWordWrap(True)
        ch_label.setObjectName("subheading")
        self.channel_list.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.channel_list.setMinimumHeight(110)
        self.channel_list.setMaximumHeight(220)
        self.channel_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.channel_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        table_label = QLabel("Active WITS Channel Table (live values):")
        table_label.setObjectName("subheading")
        self.wits_channel_table = QTableWidget()
        self.wits_channel_table.setObjectName("witsChannelTable")
        self.wits_channel_table.setColumnCount(5)
        self.wits_channel_table.setHorizontalHeaderLabels(
            ["WITS ID", "Record", "Name", "Unit", "Value"]
        )
        self.wits_channel_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.wits_channel_table.horizontalHeader().setStretchLastSection(True)
        self.wits_channel_table.verticalHeader().setDefaultSectionSize(22)
        self.wits_channel_table.verticalHeader().setVisible(False)
        self.wits_channel_table.setAlternatingRowColors(True)
        self.wits_channel_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.wits_channel_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.wits_channel_table.setMinimumHeight(280)
        self.wits_channel_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._init_wits_channel_table()

        enable_pane = QWidget()
        enable_lo = QVBoxLayout(enable_pane)
        enable_lo.setContentsMargins(0, 0, 0, 0)
        enable_lo.setSpacing(4)
        enable_lo.addWidget(ch_label)
        enable_lo.addWidget(self.channel_list)

        table_pane = QWidget()
        table_lo = QVBoxLayout(table_pane)
        table_lo.setContentsMargins(0, 0, 0, 0)
        table_lo.setSpacing(4)
        table_lo.addWidget(table_label)
        table_lo.addWidget(self.wits_channel_table, 1)

        wits_left_split = QSplitter(Qt.Orientation.Vertical)
        wits_left_split.setObjectName("witsLeftSplit")
        wits_left_split.setChildrenCollapsible(False)
        wits_left_split.addWidget(enable_pane)
        wits_left_split.addWidget(table_pane)
        wits_left_split.setStretchFactor(0, 0)
        wits_left_split.setStretchFactor(1, 1)
        wits_left_split.setSizes([170, 440])

        self.wits_channel_editor_panel = ScarCollapsiblePanel(
            "Channel editor (add / update custom channels)",
            start_expanded=False,
        )
        ch_edit_lo = self.wits_channel_editor_panel.content_layout()
        ch_edit_lo.addLayout(channel_layout)

        wits_channels_pane = QWidget()
        wits_channels_pane.setObjectName("witsChannelsPane")
        wits_channels_pane.setMinimumWidth(420)
        wits_channels_pane.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        ch_pane_lo = QVBoxLayout(wits_channels_pane)
        ch_pane_lo.setContentsMargins(0, 0, 0, 0)
        ch_pane_lo.setSpacing(6)
        ch_pane_lo.addWidget(self.wits_channel_editor_panel)
        ch_pane_lo.addWidget(wits_left_split, 1)

        feed_pane = QWidget()
        feed_pane.setObjectName("witsFeedPane")
        feed_lo = QVBoxLayout(feed_pane)
        feed_lo.setContentsMargins(0, 0, 0, 0)
        feed_lo.setSpacing(4)
        feed_label = QLabel("WITS Feed (latest packet):")
        feed_label.setObjectName("subheading")
        feed_lo.addWidget(feed_label)
        feed_lo.addWidget(self.data_display, 1)

        wits_ch_feed_split = QSplitter(Qt.Orientation.Horizontal)
        wits_ch_feed_split.setObjectName("witsChannelsFeedSplit")
        wits_ch_feed_split.setChildrenCollapsible(False)
        wits_ch_feed_split.setMinimumHeight(520)
        wits_ch_feed_split.addWidget(wits_channels_pane)
        wits_ch_feed_split.addWidget(feed_pane)
        wits_ch_feed_split.setStretchFactor(0, 3)
        wits_ch_feed_split.setStretchFactor(1, 2)
        wits_ch_feed_split.setSizes([620, 380])

        wits_layout.addWidget(wits_ch_feed_split, 1)
        self.well_surveys_group = QGroupBox("Current Well Surveys (auto-captured at connections)")
        well_surveys_layout = QVBoxLayout()
        self.well_surveys_tabs = QTabWidget()
        self.well_surveys_tabs.setObjectName("simInnerTabs")
        self.well_surveys_tabs.setMinimumHeight(190)
        well_surveys_layout.addWidget(self.well_surveys_tabs)
        self.well_surveys_group.setLayout(well_surveys_layout)
        wits_layout.addWidget(self.well_surveys_group)
        wits_inner.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        wits_scroll = _scarspace_scroll_host(wits_inner)
        wits_tab = QWidget()
        wits_outer_layout = QVBoxLayout()
        wits_outer_layout.setContentsMargins(0, 0, 0, 0)
        wits_outer_layout.setSpacing(0)
        wits_outer_layout.addWidget(wits_scroll)
        wits_tab.setLayout(wits_outer_layout)
        tabs.addTab(wits_tab, "WITS Simulator")
        
        # Survey Simulation Tab
        survey_inner = QWidget()
        survey_layout = QVBoxLayout(survey_inner)
        survey_layout.setContentsMargins(10, 10, 10, 12)
        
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
        self.survey_start_btn.setObjectName("btnPrimary")
        self.survey_start_btn.clicked.connect(self.start_survey_simulation)
        self.survey_sim_running = False
        survey_controls.addWidget(self.survey_start_btn)
        survey_controls.addStretch()
        survey_layout.addLayout(survey_controls)
        
        # Message log
        survey_layout.addWidget(QLabel("Message Log:"))
        self.survey_log = QTextEdit()
        self.survey_log.setObjectName("simFeedDisplay")
        self.survey_log.setReadOnly(True)
        self.survey_log.setMinimumHeight(96)
        survey_layout.addWidget(self.survey_log, 1)
        
        # Survey table
        survey_layout.addWidget(QLabel("Saved Surveys:"))
        self.survey_table = QTableWidget()
        self.survey_table.setObjectName("simDataTable")
        self.survey_table.setColumnCount(9)
        self.survey_table.setHorizontalHeaderLabels([
            "Bit Depth", "Inc", "Az", "Dip", "TF", "Tool Temp", "B-Total", "A-Total", "Time"
        ])
        self.survey_table.horizontalHeader().setStretchLastSection(True)
        self.survey_table.setMinimumHeight(200)
        self.survey_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        survey_layout.addWidget(self.survey_table, 2)
        
        survey_scroll = _scarspace_scroll_host(survey_inner)
        survey_tab = QWidget()
        sot = QVBoxLayout()
        sot.setContentsMargins(0, 0, 0, 0)
        sot.setSpacing(0)
        sot.addWidget(survey_scroll)
        survey_tab.setLayout(sot)
        tabs.addTab(survey_tab, "Survey Simulation")
        
        # EDR Simulation Tab
        edr_tab = QWidget()
        edr_layout = QVBoxLayout()
        edr_layout.setContentsMargins(10, 10, 10, 12)
        edr_tab.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        
        # EDR controls
        edr_controls = QHBoxLayout()
        self.edr_start_btn = QPushButton("Start EDR Simulation")
        self.edr_start_btn.setObjectName("btnPrimary")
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
        self.edr_plot = EDRPlotWidget(self, width=9, height=5, dpi=88)
        self.edr_plot.setMinimumHeight(280)
        edr_layout.addWidget(self.edr_plot, 1)
        
        # Value widgets at bottom
        values_layout = QHBoxLayout()
        values_layout.addWidget(QLabel("Current Values:"))
        
        self.wob_value = QLabel("0.0")
        self.wob_value.setObjectName("edrWob")
        values_layout.addWidget(QLabel("WOB:"))
        values_layout.addWidget(self.wob_value)
        
        self.rop_value = QLabel("0.0")
        self.rop_value.setObjectName("edrRop")
        values_layout.addWidget(QLabel("ROP:"))
        values_layout.addWidget(self.rop_value)
        
        self.torque_value = QLabel("0.0")
        self.torque_value.setObjectName("edrTq")
        values_layout.addWidget(QLabel("Torque:"))
        values_layout.addWidget(self.torque_value)
        
        self.rpm_value = QLabel("0.0")
        self.rpm_value.setObjectName("edrRpm")
        values_layout.addWidget(QLabel("RPM:"))
        values_layout.addWidget(self.rpm_value)
        
        self.standpipe_value = QLabel("0.0")
        self.standpipe_value.setObjectName("edrSpp")
        values_layout.addWidget(QLabel("Standpipe:"))
        values_layout.addWidget(self.standpipe_value)
        
        self.flow_value = QLabel("0.0")
        self.flow_value.setObjectName("edrFlow")
        values_layout.addWidget(QLabel("Flow:"))
        values_layout.addWidget(self.flow_value)
        
        self.depth_value = QLabel("10000.0")
        self.depth_value.setObjectName("edrDepth")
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
        edm_tab.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        edm_layout = QVBoxLayout()
        edm_layout.setContentsMargins(10, 10, 10, 12)
        
        edm_header = QLabel("EDM File Viewer — Oil & Gas Electronic Drilling Measurement (Industry Standard)")
        edm_header.setObjectName("subheading")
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
        self.edm_load_btn.setObjectName("btnPrimary")
        self.edm_load_btn.clicked.connect(self.load_edm_file)
        edm_file_layout.addWidget(self.edm_load_btn)
        
        edm_layout.addLayout(edm_file_layout)
        
        self.edm_status_label = QLabel("No file loaded. Click Browse or enter path and Load EDM.")
        self.edm_status_label.setObjectName("bodyHint")
        edm_layout.addWidget(self.edm_status_label)
        
        # EDM data display: tabbed tables per entity type
        self.edm_data_tabs = QTabWidget()
        self.edm_data_tabs.setObjectName("simInnerTabs")
        self.edm_data_tabs.setMinimumHeight(220)
        self.edm_data_tabs.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        edm_layout.addWidget(self.edm_data_tabs, 1)
        
        edm_tab.setLayout(edm_layout)
        tabs.addTab(edm_tab, "EDM Parser")

        # MWD Tool Simulator (NDJSON TCP; mud pulse, pump noise, survey bursts, EM + gyro)
        mwd_root = QWidget()
        mwd_root.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        mwd_root_lo = QVBoxLayout()
        mwd_root_lo.setContentsMargins(10, 10, 10, 12)
        mwd_hdr = QLabel("MWD Tool Simulator — downhole + surface harness. Each TCP client receives NDJSON telemetry; every line includes `session` (settings + mode), optional `ack` after commands. For BHA, operators usually start tests from PulseAI: send `{\"cmd\":\"start_tool_check\"}` on the MWD port — test progress and logs stream in `pulseai.tool_test.message_log`, `session.tool_test.events`, and `session.tool_check`. ScarSpace buttons below are optional. With Downlink sim on, PulseAI can also send `{\"cmd\":\"downlink\", ...}`.")
        mwd_hdr.setWordWrap(True)
        mwd_hdr.setObjectName("subheading")
        mwd_root_lo.addWidget(mwd_hdr)
        mwd_oem = QGroupBox("Tool line & downhole model (simulation profile)")
        mwd_oem_lo = QVBoxLayout()
        oem_leg = QLabel(
            "Pick a *generic* MWD / LWD simulation profile. The model re-weights (1) SPP / pump deconvolution noise, "
            "(2) standpipe–pulse hydraulic coupling, (3) DPP amplitude, (4) gamma path, (5) torsional–lateral shock, "
            "(6) EM path telemetry, and (7) gyro inertiality — for integration, decode, and HIL testing. Values are *qualitative* "
            "only, not vendor data-sheet numbers."
        )
        oem_leg.setObjectName("bodyHint")
        oem_leg.setWordWrap(True)
        mwd_oem_lo.addWidget(oem_leg)
        oem_row = QHBoxLayout()
        oem_row.addWidget(QLabel("Tool profile:"), 0)
        self.mwd_profile_combo = QComboBox()
        for _pid in (
            "generic",
            "lwd_emphasis",
            "mp_clean_surface",
            "dd_standard",
            "vibration_em_plus",
            "endurance_mission",
        ):
            po = MWD_TOOL_PROFILES[_pid]
            self.mwd_profile_combo.addItem(po["label"], _pid)
        pcur = mwd_runtime.get("tool_profile", "generic")
        _pi = self.mwd_profile_combo.findData(pcur)
        self.mwd_profile_combo.setCurrentIndex(0 if _pi < 0 else _pi)
        oem_row.addWidget(self.mwd_profile_combo, 1)
        mwd_oem_lo.addLayout(oem_row)
        self.mwd_profile_desc = QLabel()
        self.mwd_profile_desc.setObjectName("bodyHint")
        self.mwd_profile_desc.setWordWrap(True)
        mwd_oem_lo.addWidget(self.mwd_profile_desc)
        mwd_oem.setLayout(mwd_oem_lo)
        mwd_root_lo.addWidget(mwd_oem)
        mwd_sub = QTabWidget()
        mwd_sub.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        mwd_mp = QWidget()
        mwd_mp.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        mwd_mp_lo = QVBoxLayout()
        mwd_top = QWidget()
        mwd_top_lo = QVBoxLayout(mwd_top)
        mwd_addr = QHBoxLayout()
        mwd_addr.addWidget(QLabel("Listener IP:"))
        self.mwd_ip_label = QLabel(get_local_ip())
        self.mwd_ip_label.setObjectName("mwdIpValue")
        mwd_addr.addWidget(self.mwd_ip_label)
        mwd_addr.addWidget(QLabel("Port:"))
        self.mwd_port_input = QLineEdit()
        self.mwd_port_input.setText(str(MWD_TOOL_DEFAULT_PORT))
        self.mwd_port_input.setMaximumWidth(90)
        mwd_addr.addWidget(self.mwd_port_input)
        self.mwd_copy_btn = QPushButton("Copy IP:Port")
        self.mwd_copy_btn.clicked.connect(self.mwd_copy_address)
        mwd_addr.addWidget(self.mwd_copy_btn)
        mwd_addr.addStretch()
        mwd_top_lo.addLayout(mwd_addr)
        mwd_row1 = QHBoxLayout()
        self.mwd_start_btn = QPushButton("Start MWD tool server")
        self.mwd_start_btn.setObjectName("btnPrimary")
        self.mwd_start_btn.clicked.connect(self.mwd_start_tool)
        self.mwd_stop_btn = QPushButton("Stop")
        self.mwd_stop_btn.setEnabled(False)
        self.mwd_stop_btn.clicked.connect(self.mwd_stop_tool)
        mwd_row1.addWidget(self.mwd_start_btn)
        mwd_row1.addWidget(self.mwd_stop_btn)
        self.mwd_status_lbl = QLabel("Stopped. Independent of WITS Start/Stop.")
        self.mwd_status_lbl.setObjectName("mwdStatusHint")
        mwd_row1.addWidget(self.mwd_status_lbl)
        mwd_row1.addStretch()
        mwd_top_lo.addLayout(mwd_row1)
        mwd_form1 = QFormLayout()
        self.mwd_hz_spin = QDoubleSpinBox()
        self.mwd_hz_spin.setRange(0.25, 20.0)
        self.mwd_hz_spin.setSingleStep(0.25)
        self.mwd_hz_spin.setValue(0.5)
        self.mwd_hz_spin.setSuffix(" /s to each client")
        mwd_form1.addRow("Send rate", self.mwd_hz_spin)
        self.mwd_realism_combo = QComboBox()
        for pid in ("balanced_field", "ultra_smooth", "lab_fast"):
            po = MWD_REALISM_PRESETS[pid]
            self.mwd_realism_combo.addItem(po["label"], pid)
        _r0 = self.mwd_realism_combo.findData("balanced_field")
        self.mwd_realism_combo.setCurrentIndex(0 if _r0 < 0 else _r0)
        self.mwd_realism_combo.setToolTip(
            "Field Balanced: production-like cadence. Ultra Smooth: smoother strip motion. Lab Fast: highest update cadence."
        )
        mwd_form1.addRow("Realism preset", self.mwd_realism_combo)
        self.mwd_pump_spin = QDoubleSpinBox()
        self.mwd_pump_spin.setRange(0.0, 100.0)
        self.mwd_pump_spin.setValue(22.0)
        self.mwd_pump_spin.setPrefix("σ ")
        self.mwd_pump_spin.setSuffix(" pump noise (psi, Gaussian)")
        mwd_form1.addRow("SPP pump noise", self.mwd_pump_spin)
        self.mwd_spp_mwd_spin = QDoubleSpinBox()
        self.mwd_spp_mwd_spin.setRange(0.0, 1.0)
        self.mwd_spp_mwd_spin.setDecimals(3)
        self.mwd_spp_mwd_spin.setSingleStep(0.01)
        self.mwd_spp_mwd_spin.setValue(0.12)
        self.mwd_spp_mwd_spin.setToolTip("Scales MWD DPP (psi) added to standpipe — mimics how pulse couples into surface pressure")
        mwd_form1.addRow("SPP coupling to pulse", self.mwd_spp_mwd_spin)
        self.mwd_amp_base_spin = QDoubleSpinBox()
        self.mwd_amp_base_spin.setRange(40.0, 380.0)
        self.mwd_amp_base_spin.setDecimals(1)
        self.mwd_amp_base_spin.setValue(float(mwd_runtime.get("pulse_amp_base_psi", MWD_SIM_PULSE_HEIGHT_REF_PSI) or MWD_SIM_PULSE_HEIGHT_REF_PSI))
        self.mwd_amp_base_spin.setSuffix(" psi  nominal pulse amplitude")
        mwd_form1.addRow("Pulse amp base", self.mwd_amp_base_spin)
        self.mwd_amp_jitter_spin = QDoubleSpinBox()
        self.mwd_amp_jitter_spin.setRange(0.0, 1.5)
        self.mwd_amp_jitter_spin.setDecimals(3)
        self.mwd_amp_jitter_spin.setSingleStep(0.05)
        self.mwd_amp_jitter_spin.setValue(float(mwd_runtime.get("pulse_amp_jitter_pct", 0.45) or 0.45))
        self.mwd_amp_jitter_spin.setSuffix(" frac  per-pulse random size")
        mwd_form1.addRow("Pulse amp jitter", self.mwd_amp_jitter_spin)
        self.mwd_amp_walk_spin = QDoubleSpinBox()
        self.mwd_amp_walk_spin.setRange(0.0, 120.0)
        self.mwd_amp_walk_spin.setDecimals(1)
        self.mwd_amp_walk_spin.setValue(float(mwd_runtime.get("pulse_amp_random_walk_psi", 18.0) or 18.0))
        self.mwd_amp_walk_spin.setSuffix(" psi  slow drift envelope")
        mwd_form1.addRow("Pulse amp drift", self.mwd_amp_walk_spin)
        self.mwd_freq_noise_spin = QDoubleSpinBox()
        self.mwd_freq_noise_spin.setRange(0.0, 0.5)
        self.mwd_freq_noise_spin.setDecimals(3)
        self.mwd_freq_noise_spin.setSingleStep(0.01)
        self.mwd_freq_noise_spin.setValue(float(mwd_runtime.get("pulse_freq_noise_hz", 0.08) or 0.08))
        self.mwd_freq_noise_spin.setSuffix(" s  cadence jitter")
        mwd_form1.addRow("Pulse freq noise", self.mwd_freq_noise_spin)
        self.mwd_pump_mult_spin = QDoubleSpinBox()
        self.mwd_pump_mult_spin.setRange(0.1, 4.0)
        self.mwd_pump_mult_spin.setDecimals(2)
        self.mwd_pump_mult_spin.setSingleStep(0.05)
        self.mwd_pump_mult_spin.setValue(float(mwd_runtime.get("pump_noise_mult", 1.0) or 1.0))
        self.mwd_pump_mult_spin.setSuffix(" ×  pump coupling")
        mwd_form1.addRow("Pump coupling", self.mwd_pump_mult_spin)
        mwd_form1_w = QWidget()
        mwd_form1_w.setLayout(mwd_form1)
        mwd_top_lo.addWidget(mwd_form1_w)
        self.mwd_wits_cb = QCheckBox("Align MWD to WITS rig (when WITS is running) — same depth, survey, SPP, MWD PULSE, pumps, gamma, vibration, stick/slip; leave off to force fully synthetic MWD only")
        self.mwd_wits_cb.setChecked(True)
        mwd_top_lo.addWidget(self.mwd_wits_cb)
        mwd_xc = QGroupBox("Pressure transducer (SPP + MWD DPP) — 1st-order sensor model")
        mwd_xc_lo = QVBoxLayout()
        mwd_xc_leg = QLabel(
            "Models a piezo / strain SPP transducer and MWD ΔP path: hydraulic truth → low-pass (τ) → white noise → ADC step. "
            "NDJSON spp_psi / dpp_mwd_psi are measured; hydraulic_reference_psi and transducer show hydraulic vs. sensor path."
        )
        mwd_xc_leg.setObjectName("bodyHint")
        mwd_xc_leg.setWordWrap(True)
        mwd_xc_lo.addWidget(mwd_xc_leg)
        self.mwd_xc_en_cb = QCheckBox("Enable transducer (disable = ideal hydraulic, no sensor lag/quantization)")
        self.mwd_xc_en_cb.setChecked(True)
        mwd_xc_lo.addWidget(self.mwd_xc_en_cb)
        mwd_xc_form = QFormLayout()
        self.mwd_xc_tau = QDoubleSpinBox()
        self.mwd_xc_tau.setRange(0.01, 0.4)
        self.mwd_xc_tau.setDecimals(3)
        self.mwd_xc_tau.setValue(0.08)
        self.mwd_xc_tau.setSuffix(" s  τ (lag)")
        self.mwd_xc_tau.setToolTip("Exponential LPF time constant: larger = smoother, slower step response (typ. tens of ms on fast MP SPP).")
        mwd_xc_form.addRow("Time constant", self.mwd_xc_tau)
        self.mwd_xc_nspp = QDoubleSpinBox()
        self.mwd_xc_nspp.setRange(0.0, 4.0)
        self.mwd_xc_nspp.setDecimals(2)
        self.mwd_xc_nspp.setValue(0.6)
        self.mwd_xc_nspp.setPrefix("σ ")
        self.mwd_xc_nspp.setSuffix("  SPP noise (psi, AWGN after filter)")
        mwd_xc_form.addRow("Electrical / cable", self.mwd_xc_nspp)
        self.mwd_xc_ndpp = QDoubleSpinBox()
        self.mwd_xc_ndpp.setRange(0.0, 1.0)
        self.mwd_xc_ndpp.setDecimals(3)
        self.mwd_xc_ndpp.setValue(0.12)
        self.mwd_xc_ndpp.setPrefix("σ ")
        self.mwd_xc_ndpp.setSuffix("  DPP noise (psi)")
        mwd_xc_form.addRow("DPP head", self.mwd_xc_ndpp)
        self.mwd_xc_qs = QDoubleSpinBox()
        self.mwd_xc_qs.setRange(0.0, 2.0)
        self.mwd_xc_qs.setDecimals(2)
        self.mwd_xc_qs.setValue(0.5)
        self.mwd_xc_qs.setSuffix(" psi  SPP ADC step (0 = off)")
        mwd_xc_form.addRow("Quantize", self.mwd_xc_qs)
        self.mwd_xc_qd = QDoubleSpinBox()
        self.mwd_xc_qd.setRange(0.0, 0.5)
        self.mwd_xc_qd.setDecimals(3)
        self.mwd_xc_qd.setValue(0.1)
        self.mwd_xc_qd.setSuffix(" psi  DPP ADC step")
        mwd_xc_form.addRow("DPP quantize", self.mwd_xc_qd)
        w_xc = QWidget()
        w_xc.setLayout(mwd_xc_form)
        mwd_xc_lo.addWidget(w_xc)
        mwd_xc.setLayout(mwd_xc_lo)
        mwd_top_lo.addWidget(mwd_xc)
        pai = QGroupBox("PulseAI mwd-server (New Well + optional WITS0 forwarder)")
        pai_lo = QVBoxLayout()
        self.mwd_pulseai_newwell_lbl = QLabel(
            "New Well MWD sim (PulseAI): start WITS + MWD here first. In PulseAI, set the same host, "
            "WITS port = WITS tab port, MWD port = the MWD tool port above. mwd-server connects to both; NDJSON includes "
            "spp_psi, dpp_mwd_psi, and pulseai for the pulse strip. "
            "WITS0 forward (below) is optional: for one test use either Pulse as client to this WITS port (e.g. 7000) "
            "or enable the outbound link to mwd-server WITS_PORT— not both, to avoid double-counting the same feed."
        )
        self.mwd_pulseai_newwell_lbl.setWordWrap(True)
        self.mwd_pulseai_newwell_lbl.setObjectName("subheading")
        pai_lo.addWidget(self.mwd_pulseai_newwell_lbl)
        self.mwd_pulseai_en_cb = QCheckBox("Connect to PulseAI: send WITS0 text lines to host:port (default 5000 = mwd-server WITS_PORT / witsTcp listener)")
        self.mwd_pulseai_en_cb.setChecked(False)
        pai_lo.addWidget(self.mwd_pulseai_en_cb)
        pai_h = QHBoxLayout()
        pai_h.addWidget(QLabel("Host:"))
        self.mwd_pulseai_host = QLineEdit("127.0.0.1")
        self.mwd_pulseai_host.setMaximumWidth(160)
        pai_h.addWidget(self.mwd_pulseai_host)
        pai_h.addWidget(QLabel("Port:"))
        self.mwd_pulseai_port = QLineEdit("5000")
        self.mwd_pulseai_port.setMaximumWidth(70)
        pai_h.addWidget(self.mwd_pulseai_port)
        self.mwd_open_pulseai_tab_btn = QPushButton("Open Pulse in this app (PulseAI tab)…")
        self.mwd_open_pulseai_tab_btn.setToolTip(
            "Switches to the main PulseAI tab, where the Pulse web UI is embedded in ScarSpace (not your external browser). "
            "BHA / Tool Test: start the run from Pulse (send start_tool_check on the MWD TCP line); each NDJSON line carries pulseai.tool_test and session.tool_test for the Tool Test tab. "
            "Run npm run dev in PulseAI apps/web if the page is blank."
        )
        pai_h.addWidget(self.mwd_open_pulseai_tab_btn)
        pai_h.addStretch()
        pai_lo.addLayout(pai_h)
        self.mwd_pulseai_wits_cb = QCheckBox("WITS0 for PulseAI (DMEA, INCL, AZI, TF, RPM, TQ, WOB, ROP5, GAM) — uncheck to send one NDJSON line per tick instead")
        self.mwd_pulseai_wits_cb.setChecked(True)
        pai_lo.addWidget(self.mwd_pulseai_wits_cb)
        self.mwd_pulseai_pack_cb = QCheckBox("Include flat `pulseai` { } on MWD *server* NDJSON lines (inbound MWD port; not used for WITS-only forward)")
        self.mwd_pulseai_pack_cb.setChecked(True)
        pai_lo.addWidget(self.mwd_pulseai_pack_cb)
        pai.setLayout(pai_lo)
        mwd_top_lo.addWidget(pai)
        self.mwd_synth_q_cb = QCheckBox("Faster MWD telemeter timing (tighter gap, like Quick mode)")
        mwd_top_lo.addWidget(self.mwd_synth_q_cb)
        self.mwd_skip_sync_cb = QCheckBox("Skip startup sync (instant run — legacy)")
        self.mwd_skip_sync_cb.setChecked(False)
        mwd_top_lo.addWidget(self.mwd_skip_sync_cb)
        svy_row = QHBoxLayout()
        self.mwd_svy_en_cb = QCheckBox("Include periodic survey object in stream")
        self.mwd_svy_en_cb.setChecked(True)
        svy_row.addWidget(self.mwd_svy_en_cb)
        svy_row.addWidget(QLabel("every"))
        self.mwd_svy_iv = QDoubleSpinBox()
        self.mwd_svy_iv.setRange(0.0, 600.0)
        self.mwd_svy_iv.setValue(20.0)
        self.mwd_svy_iv.setSuffix(" s  (0 = off)")
        svy_row.addWidget(self.mwd_svy_iv)
        svy_row.addStretch()
        mwd_top_lo.addLayout(svy_row)
        mwd_top_lo.addWidget(QLabel("Message & RX log:"))
        self.mwd_log_text = QTextEdit()
        self.mwd_log_text.setObjectName("simFeedDisplay")
        self.mwd_log_text.setReadOnly(True)
        self.mwd_log_text.setMinimumHeight(88)
        self.mwd_log_text.document().setMaximumBlockCount(3000)
        mwd_top_lo.addWidget(self.mwd_log_text)
        mwd_top_scroll = _scarspace_scroll_host(mwd_top)
        mwd_top_scroll.setMinimumHeight(200)
        mwd_top_scroll.setMaximumHeight(520)
        mwd_mp_lo.addWidget(mwd_top_scroll, 0)
        self.mwd_plot = MWDToolPlotWidget(self, width=8.5, height=2.8, dpi=96)
        self.mwd_plot.setMinimumHeight(180)
        mwd_mp_lo.addWidget(self.mwd_plot, 1)
        mwd_mp.setLayout(mwd_mp_lo)
        mwd_sub.addTab(mwd_mp, "Mud pulse")
        mwd_tt = QWidget()
        mwd_tt_lo = QVBoxLayout()
        mwd_tt_lo.addWidget(QLabel("Tool identity, self-test, and roll test. Actions mirror TCP commands; surface software receives the same `session` and `ack` in the main stream. Save identity here, or send set_settings from your app (JSON with params)."))
        mwd_tt_lo.addWidget(QLabel("Simulated downhole tool ID / firmware (merged into get_settings and every session.settings):"))
        mwd_id_r = QHBoxLayout()
        mwd_id_r.addWidget(QLabel("Tool ID:"))
        self.mwd_set_toolid = QLineEdit()
        self.mwd_set_toolid.setPlaceholderText("Axom MWD Tool - Sim -001")
        mwd_id_r.addWidget(self.mwd_set_toolid, 1)
        mwd_id_r.addWidget(QLabel("FW:"))
        self.mwd_set_fw = QLineEdit()
        self.mwd_set_fw.setPlaceholderText("3.2.1-mwd")
        mwd_id_r.addWidget(self.mwd_set_fw, 1)
        mwd_tt_lo.addLayout(mwd_id_r)
        self.mwd_apply_id_btn = QPushButton("Apply tool ID / firmware to simulator")
        self.mwd_apply_id_btn.clicked.connect(self.mwd_apply_tool_identity)
        mwd_tt_lo.addWidget(self.mwd_apply_id_btn)
        mwd_btns = QHBoxLayout()
        self.mwd_run_check_btn = QPushButton("Run 10-step tool self-check (BHA)")
        self.mwd_run_check_btn.clicked.connect(self.mwd_ui_start_tool_check)
        self.mwd_run_roll_btn = QPushButton("Start roll test")
        self.mwd_run_roll_btn.clicked.connect(self.mwd_ui_start_roll_test)
        self.mwd_run_stop_btn = QPushButton("Stop test & resume run")
        self.mwd_run_stop_btn.clicked.connect(self.mwd_ui_stop_tests)
        mwd_btns.addWidget(self.mwd_run_check_btn)
        mwd_btns.addWidget(self.mwd_run_roll_btn)
        mwd_btns.addWidget(self.mwd_run_stop_btn)
        mwd_tt_lo.addLayout(mwd_btns)
        mwd_pulse_hint = QLabel(
            "For PulseAI Tool Test: connect to the same MWD port; start BHA with {\"cmd\":\"start_tool_check\"} from Pulse (no need to use the buttons here). "
            "Live test lines appear in every NDJSON frame as pulseai.tool_test and session.tool_test."
        )
        mwd_pulse_hint.setWordWrap(True)
        mwd_pulse_hint.setObjectName("bodyHint")
        mwd_tt_lo.addWidget(mwd_pulse_hint)
        mwd_rl = QFormLayout()
        self.mwd_roll_dur = QDoubleSpinBox()
        self.mwd_roll_dur.setRange(3.0, 120.0)
        self.mwd_roll_dur.setValue(15.0)
        self.mwd_roll_dur.setSuffix(" s  (roll test duration / one full turn)")
        mwd_rl.addRow("Roll test", self.mwd_roll_dur)
        w_rl = QWidget()
        w_rl.setLayout(mwd_rl)
        mwd_tt_lo.addWidget(w_rl)
        self.mwd_req_set_btn = QPushButton("Inject get_settings into stream (same as your app sending: {\"cmd\":\"get_settings\"})")
        self.mwd_req_set_btn.clicked.connect(self.mwd_ui_request_settings_ack)
        mwd_tt_lo.addWidget(self.mwd_req_set_btn)
        mwd_tt.setLayout(mwd_tt_lo)
        mwd_sub.addTab(mwd_tt, "Tool & tests")
        mwd_em = QWidget()
        mwd_em_lo = QVBoxLayout()
        mwd_em_lo.addWidget(QLabel("Electromagnetic (formation / EM) telemetry: RSSI, BER, slot, and a slow frequency walk are added to each NDJSON line when \"Include\" is checked (see below)."))
        mwd_em_form = QFormLayout()
        self.mwd_em_en_cb = QCheckBox("Include `em` block in NDJSON")
        self.mwd_em_en_cb.setChecked(True)
        mwd_em_form.addRow(self.mwd_em_en_cb)
        self.mwd_em_rssi = QDoubleSpinBox()
        self.mwd_em_rssi.setRange(-120.0, 0.0)
        self.mwd_em_rssi.setValue(-78.0)
        mwd_em_form.addRow("Base RSSI (dBm)", self.mwd_em_rssi)
        self.mwd_em_jit = QDoubleSpinBox()
        self.mwd_em_jit.setRange(0.0, 20.0)
        self.mwd_em_jit.setValue(1.2)
        mwd_em_form.addRow("Jitter (±dB)", self.mwd_em_jit)
        w_em = QWidget()
        w_em.setLayout(mwd_em_form)
        mwd_em_lo.addWidget(w_em)
        mwd_em_lo.addStretch()
        mwd_em.setLayout(mwd_em_lo)
        mwd_sub.addTab(mwd_em, "EM")
        mwd_gy = QWidget()
        mwd_gy_lo = QVBoxLayout()
        mwd_gy_lo.addWidget(QLabel("Gyro / inertial: HSG, G-TF, H-TF, turn rate are included when \"Include\" is enabled. Values track WITS rig or synthetic path."))
        mwd_gy_form = QFormLayout()
        self.mwd_gy_en_cb = QCheckBox("Include `gyro` block in NDJSON")
        self.mwd_gy_en_cb.setChecked(True)
        mwd_gy_form.addRow(self.mwd_gy_en_cb)
        self.mwd_gy_drift = QDoubleSpinBox()
        self.mwd_gy_drift.setRange(0.0, 5.0)
        self.mwd_gy_drift.setDecimals(3)
        self.mwd_gy_drift.setValue(0.2)
        self.mwd_gy_drift.setSuffix(" turn rate dph (mean)")
        mwd_gy_form.addRow("Gyro bias / drift", self.mwd_gy_drift)
        self.mwd_gy_jit = QDoubleSpinBox()
        self.mwd_gy_jit.setRange(0.0, 1.0)
        self.mwd_gy_jit.setDecimals(3)
        self.mwd_gy_jit.setValue(0.1)
        self.mwd_gy_jit.setSuffix(" jitter dph (±)")
        mwd_gy_form.addRow("Gyro", self.mwd_gy_jit)
        w_gy = QWidget()
        w_gy.setLayout(mwd_gy_form)
        mwd_gy_lo.addWidget(w_gy)
        mwd_gy_lo.addStretch()
        mwd_gy.setLayout(mwd_gy_lo)
        mwd_sub.addTab(mwd_gy, "Gyro")
        mwd_dl = QWidget()
        mwd_dl_lo = QVBoxLayout()
        mwd_dl_leg = QLabel(
            "Keep this on so JSON lines with {\"cmd\":\"downlink\", ...} on the MWD tool port are accepted (same as mwd_runtime[\"downlink_sim_enable\"]=True; "
            "if off, ScarSpace responds with downlink_sim_disabled). Optional decode delay (ms) before `session.ack` (downlink_decoded). "
            "NDJSON includes `session.downlink` with target mode/TF, etc. Pulse: C:\\Users\\tyler\\OneDrive\\Desktop\\Projects\\PulseAI\\apps\\mwd-server"
        )
        mwd_dl_leg.setWordWrap(True)
        mwd_dl_leg.setObjectName("bodyHint")
        mwd_dl_lo.addWidget(mwd_dl_leg)
        self.mwd_downlink_en_cb = QCheckBox("Enable downlink sim (process {\"cmd\":\"downlink\", type, ...} on the MWD tool TCP line — on by default for Pulse New Well)")
        self.mwd_downlink_en_cb.setChecked(bool(mwd_runtime.get("downlink_sim_enable", True)))
        mwd_dl_lo.addWidget(self.mwd_downlink_en_cb)
        mwd_dl_f = QFormLayout()
        self.mwd_downlink_ms = QSpinBox()
        self.mwd_downlink_ms.setRange(0, 5000)
        self.mwd_downlink_ms.setValue(int(mwd_runtime.get("downlink_decode_ms", 0) or 0))
        self.mwd_downlink_ms.setSuffix(" ms  (decode delay before session.ack)")
        mwd_dl_f.addRow("Decode delay", self.mwd_downlink_ms)
        wdl = QWidget()
        wdl.setLayout(mwd_dl_f)
        mwd_dl_lo.addWidget(wdl)
        mwd_dl_lo.addStretch()
        mwd_dl.setLayout(mwd_dl_lo)
        mwd_sub.addTab(mwd_dl, "Downlink sim")
        self.mwd_apply_profile_from_selector(from_ui_init=True)
        self.mwd_apply_realism_preset(from_ui_init=True)
        self.mwd_profile_combo.currentIndexChanged.connect(
            lambda _i: self.mwd_apply_profile_from_selector(from_ui_init=False)
        )
        self.mwd_realism_combo.currentIndexChanged.connect(
            lambda _i: self.mwd_apply_realism_preset(from_ui_init=False)
        )
        mwd_root_lo.addWidget(mwd_sub, 1)
        mwd_root.setLayout(mwd_root_lo)
        tabs.addTab(mwd_root, "MWD Tool Simulator")

        # --- PulseAI: embedded Vite web UI in Qt WebEngine (same window as ScarSpace) ---
        pulseai_root = QWidget()
        pulseai_root.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._w_pulseai_tab = pulseai_root
        pulseai_lo = QVBoxLayout()
        pulseai_lo.setContentsMargins(10, 10, 10, 12)
        pulseai_lo.setSpacing(8)
        pulseai_hdr = QLabel(
            "Pulse’s web UI is embedded in this window (Qt WebEngine) — you do not need a separate web browser. "
            "From the PulseAI repo, start the Vite app (apps/web → npm run dev), then Load the URL or wait for the page below."
        )
        pulseai_hdr.setWordWrap(True)
        pulseai_hdr.setObjectName("subheading")
        pulseai_lo.addWidget(pulseai_hdr, 0)
        if SCAR_HAS_WEB_ENGINE and QWebEngineView is not None and QWebEngineSettings is not None:
            self.pulseai_subtabs = QTabWidget()
            self.pulseai_subtabs.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            w_embed = QWidget()
            w_embed.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            w_e_lo = QVBoxLayout()
            w_e_lo.setContentsMargins(0, 4, 0, 0)
            w_e_lo.setSpacing(6)
            url_row = QHBoxLayout()
            url_row.addWidget(QLabel("URL:"), 0)
            self.pulseai_url_input = QLineEdit(PULSEAI_WEB_DEFAULT_URL)
            self.pulseai_url_input.setPlaceholderText("http://127.0.0.1:3000")
            url_row.addWidget(self.pulseai_url_input, 1)
            self.pulseai_btn_go = QPushButton("Load")
            self.pulseai_btn_ref = QPushButton("Refresh")
            self.pulseai_btn_ext = QPushButton("System browser (optional)…")
            self.pulseai_btn_ext.setToolTip(
                "Open this URL in the OS default browser only for debugging. Normal use: stay in this tab."
            )
            url_row.addWidget(self.pulseai_btn_go, 0)
            url_row.addWidget(self.pulseai_btn_ref, 0)
            url_row.addWidget(self.pulseai_btn_ext, 0)
            w_e_lo.addLayout(url_row)
            self.pulseai_web = QWebEngineView()
            s = self.pulseai_web.settings()
            s.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
            s.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, True)
            s.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
            self.pulseai_web.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            self.pulseai_web.setMinimumHeight(320)
            self.pulseai_web.setUrl(QUrl(PULSEAI_WEB_DEFAULT_URL))
            w_e_lo.addWidget(self.pulseai_web, 1)
            w_embed.setLayout(w_e_lo)

            def _pulseai_go():
                t = (self.pulseai_url_input.text() or "").strip() or PULSEAI_WEB_DEFAULT_URL
                self.pulseai_web.setUrl(QUrl(t))

            def _pulseai_ext():
                t = (self.pulseai_url_input.text() or "").strip() or PULSEAI_WEB_DEFAULT_URL
                QDesktopServices.openUrl(QUrl(t))

            self.pulseai_btn_go.clicked.connect(_pulseai_go)
            self.pulseai_btn_ref.clicked.connect(self.pulseai_web.reload)
            self.pulseai_btn_ext.clicked.connect(_pulseai_ext)

            w_info = QWidget()
            w_i_lo = QVBoxLayout()
            w_i_lo.setContentsMargins(0, 0, 0, 0)
            i_txt = QTextEdit()
            i_txt.setReadOnly(True)
            i_txt.setPlainText(
                "The Pulse Vite app runs inside ScarSpace on the “Pulse (embedded)” sub-tab (Qt WebEngine, not a separate browser window).\n\n"
                "From the PulseAI repo, start the Vite app:\n"
                "  apps/web  —  npm run dev  —  default http://127.0.0.1:3000 (port fixed in vite.config)\n"
                "mwd-server (API / ws) is expected on :3001; the web app proxies /ws, /health, /metrics.\n\n"
                "WITS/MWD: configure Pulse New Well to this machine’s WITS and MWD ports from the WITS / MWD tabs in ScarSpace.\n\n"
                "Troubleshooting: blank page → confirm npm run dev is running; check firewall.\n"
                "If the embedded view is missing, run: pip install PyQt6-WebEngine  then restart."
            )
            w_i_lo.addWidget(i_txt)
            w_info.setLayout(w_i_lo)
            self.pulseai_subtabs.addTab(w_embed, "Pulse (embedded)")
            self.pulseai_subtabs.addTab(w_info, "Info")
            pulseai_lo.addWidget(self.pulseai_subtabs, 1)
        else:
            self.pulseai_web = None
            no = QLabel(
                "To run Pulse’s web UI inside ScarSpace, install the embedded browser engine:\n\n"
                "  pip install PyQt6-WebEngine\n\n"
                f"Then restart. Without it, the fallback is the system browser at: {PULSEAI_WEB_DEFAULT_URL} "
                "(start npm run dev in PulseAI apps/web first)."
            )
            no.setWordWrap(True)
            no.setObjectName("bodyHint")
            pulseai_lo.addWidget(no, 0)
            self.pulseai_open_url_btn = QPushButton("Open URL in system browser (fallback, no WebEngine)")
            self.pulseai_open_url_btn.setToolTip("Use only if you cannot install PyQt6-WebEngine. Prefer embedded view after install.")
            self.pulseai_open_url_btn.clicked.connect(
                lambda: QDesktopServices.openUrl(QUrl(PULSEAI_WEB_DEFAULT_URL))
            )
            pulseai_lo.addWidget(self.pulseai_open_url_btn, 0)
        pulseai_root.setLayout(pulseai_lo)
        tabs.addTab(pulseai_root, "PulseAI")
        self.mwd_open_pulseai_tab_btn.clicked.connect(self.show_pulseai_tab)

        self.mwd_config_timer = QTimer()
        self.mwd_config_timer.setInterval(200)
        self.mwd_config_timer.timeout.connect(self.mwd_flush_runtime_to_module)
        self.mwd_plot_timer = QTimer()
        self.mwd_plot_timer.setInterval(150)
        self.mwd_plot_timer.timeout.connect(self.mwd_update_plot_from_snapshot)

        # Main layout: top accent, title bar, tab shell (cards + hierarchy)
        top_accent = QFrame()
        top_accent.setObjectName("scarTopAccent")
        top_accent.setFixedHeight(5)
        app_header = QFrame()
        app_header.setObjectName("scarAppHeader")
        head_lo = QHBoxLayout()
        head_lo.setContentsMargins(20, 14, 20, 14)
        head_lo.setSpacing(12)
        title_block = QVBoxLayout()
        title_block.setSpacing(0)
        _at = QLabel("New Well Technologies Simulator")
        _at.setObjectName("appTitle")
        _as = QLabel("COMMAND CONSOLE · WITS LEVEL 0 · MWD / LWD · EDM INTELLIGENCE")
        _as.setObjectName("appSubtitle")
        _as.setWordWrap(True)
        title_block.addWidget(_at)
        title_block.addWidget(_as)
        head_lo.addLayout(title_block, 1)
        _ver = QLabel("v1.30")
        _ver.setObjectName("appVer")
        head_lo.addWidget(_ver, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        app_header.setLayout(head_lo)

        tab_shell = QFrame()
        tab_shell.setObjectName("scarTabShell")
        tsh_lo = QVBoxLayout()
        tsh_lo.setContentsMargins(8, 8, 8, 8)
        tsh_lo.setSpacing(0)
        tsh_lo.addWidget(tabs)
        tab_shell.setLayout(tsh_lo)

        main_layout = QVBoxLayout()
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        main_layout.addWidget(top_accent, 0)
        main_layout.addWidget(app_header, 0)
        main_layout.addWidget(tab_shell, 1)
        self.setLayout(main_layout)
        self.refresh_well_selector()
        self.sync_wits_rig_options_from_ui()

    def show_pulseai_tab(self) -> None:
        """Switch the main tab bar to the embedded PulseAI web view (in-app, not the OS browser)."""
        t = getattr(self, "scar_main_tabs", None)
        w = getattr(self, "_w_pulseai_tab", None)
        if t is not None and w is not None:
            t.setCurrentWidget(w)
        wv = getattr(self, "pulseai_web", None)
        if wv is not None:
            wv.setFocus()

    def _init_wits_channel_table(self) -> None:
        """Populate WITS channel table rows from template (all channels)."""
        global wits_channel_table_rows
        wits_channel_table_rows = load_wits_channel_template()
        self.wits_channel_table.setRowCount(len(wits_channel_table_rows))
        for row, spec in enumerate(wits_channel_table_rows):
            wid = int(spec["witsId"])
            rid = str(spec.get("recordId") or "").strip() or wits_record_id(wid)
            for col, text in enumerate(
                [
                    str(wid),
                    rid,
                    str(spec.get("name") or ""),
                    str(spec.get("unit") or ""),
                    "—",
                ]
            ):
                item = QTableWidgetItem(text)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, rid)
                self.wits_channel_table.setItem(row, col, item)

    def update_wits_channel_table(self) -> None:
        """Refresh live values in the WITS channel table."""
        if not hasattr(self, "wits_channel_table"):
            return
        sess = get_active_well_session()
        if sess is None:
            return
        with sess.lock:
            for row in range(self.wits_channel_table.rowCount()):
                rid_item = self.wits_channel_table.item(row, 0)
                if rid_item is None:
                    continue
                rid = rid_item.data(Qt.ItemDataRole.UserRole)
                wid_item = self.wits_channel_table.item(row, 0)
                try:
                    wid = int(wid_item.text()) if wid_item is not None else None
                except Exception:
                    wid = None
                enabled = bool(rid) and _session_channel_enabled(rid, sess)
                if wid is None:
                    text = "—"
                elif not enabled:
                    text = "(off)"
                else:
                    text = format_wits_channel_value(rid, _session_value_for_wits_id(sess, wid))
                val_item = self.wits_channel_table.item(row, 4)
                if val_item is None:
                    val_item = QTableWidgetItem(text)
                    val_item.setFlags(val_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    self.wits_channel_table.setItem(row, 4, val_item)
                else:
                    val_item.setText(text)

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
        reload_builtin_wits_channels()
        self.update_channel_list()

    def refresh_well_selector(self) -> None:
        names = well_manager.names()
        if not names:
            return
        self.well_selector.blockSignals(True)
        self.well_selector.clear()
        self.well_selector.addItems(names)
        idx = self.well_selector.findText(self.selected_well_name)
        if idx < 0:
            self.selected_well_name = names[0]
            idx = 0
        self.well_selector.setCurrentIndex(idx)
        self.well_selector.blockSignals(False)
        self.on_well_selected(self.selected_well_name)

    def on_well_selected(self, name: str) -> None:
        global active_well_name
        if not name:
            return
        sess = well_manager.get(name)
        if sess is None:
            return
        self.selected_well_name = name
        active_well_name = name
        self.well_port_spin.blockSignals(True)
        self.well_port_spin.setValue(int(sess.tcp_port))
        self.well_port_spin.blockSignals(False)
        self.well_trajectory_combo.blockSignals(True)
        self.well_trajectory_combo.setCurrentIndex(1 if sess.trajectory_source == "definitive" else 0)
        self.well_trajectory_combo.blockSignals(False)
        self.well_plan_mode_combo.blockSignals(True)
        self.well_plan_mode_combo.setCurrentIndex(1 if sess.plan_tracking_mode == "deviation" else 0)
        self.well_plan_mode_combo.blockSignals(False)
        self.well_survey_mode_combo.blockSignals(True)
        self.well_survey_mode_combo.setCurrentIndex(1 if sess.survey_data_mode == "6axis" else 0)
        self.well_survey_mode_combo.blockSignals(False)
        self.survey_type_combo_wits.blockSignals(True)
        self.survey_type_combo_wits.setCurrentIndex(1 if sess.survey_data_mode == "6axis" else 0)
        self.survey_type_combo_wits.blockSignals(False)
        self.multi_well_status.setText(format_well_session_status(sess))

    def apply_selected_well_settings(self) -> None:
        global EDM_MAX_LATERAL_DEVIATION_FT
        sess = well_manager.get(self.selected_well_name)
        if sess is None:
            return
        new_port = int(self.well_port_spin.value())
        used = {s.tcp_port for s in well_manager.all() if s.name != sess.name}
        if new_port in used:
            self.status.setText(f"Port {new_port} already in use by another configured well")
            return
        sess.tcp_port = new_port
        sess.trajectory_source = "definitive" if self.well_trajectory_combo.currentIndex() == 1 else "survey"
        prev_mode = sess.plan_tracking_mode
        sess.plan_tracking_mode = "deviation" if self.well_plan_mode_combo.currentIndex() == 1 else "exact"
        sess.survey_data_mode = "6axis" if self.well_survey_mode_combo.currentIndex() == 1 else "standard"
        EDM_MAX_LATERAL_DEVIATION_FT = float(self.edm_max_lateral_dev_spin.value())
        if prev_mode != sess.plan_tracking_mode and _session_has_active_edm_plan(sess):
            if sess.plan_tracking_mode == "exact":
                sess.deviation_ns_ft = 0.0
                sess.deviation_ew_ft = 0.0
            _apply_edm_plan_tracking_step(sess, 0.0)
        self.multi_well_status.setText(format_well_session_status(sess))

    def on_speed_mode_toggled(self, _checked: bool) -> None:
        # Keep Quick/Slow mutually exclusive.
        sender = self.sender()
        if sender is self.quick_checkbox and self.quick_checkbox.isChecked():
            self.slow_checkbox.blockSignals(True)
            self.slow_checkbox.setChecked(False)
            self.slow_checkbox.blockSignals(False)
        elif sender is self.slow_checkbox and self.slow_checkbox.isChecked():
            self.quick_checkbox.blockSignals(True)
            self.quick_checkbox.setChecked(False)
            self.quick_checkbox.blockSignals(False)
        # Prevent accidental mixed pacing modes.
        if self.slow_checkbox.isChecked():
            self.quick_checkbox.setEnabled(False)
            self.real_well_days_spin.setEnabled(True)
        elif self.quick_checkbox.isChecked():
            self.slow_checkbox.setEnabled(False)
            self.real_well_days_spin.setEnabled(False)
        else:
            self.quick_checkbox.setEnabled(True)
            self.slow_checkbox.setEnabled(True)
            self.real_well_days_spin.setEnabled(False)

    def on_real_well_days_changed(self, value: float) -> None:
        global REAL_WELL_TD_DAYS
        REAL_WELL_TD_DAYS = max(1.0, float(value))
        self.slow_checkbox.setText(f"Real Well Mode (~{int(round(REAL_WELL_TD_DAYS))} days to TD)")

    def add_well_session(self) -> None:
        self.well_name_counter += 1
        new_name = f"Well-{self.well_name_counter}"
        used_ports = well_manager.ports()
        base_port = int(self.port_input.text().strip() or "7000")
        port = base_port
        while port in used_ports:
            port += 1
        well_manager.add(make_default_well_session(new_name, port))
        self.selected_well_name = new_name
        self.refresh_well_selector()

    def remove_well_session(self) -> None:
        names = well_manager.names()
        if len(names) <= 1:
            self.status.setText("At least one well session is required")
            return
        sess = well_manager.remove(self.selected_well_name)
        if sess is None:
            return
        sess.running = False
        sock = sess.listen_socket_ref[0]
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
            sess.listen_socket_ref[0] = None
        with sess.clients_lock:
            snapshot = list(sess.clients)
            sess.clients.clear()
        for c in snapshot:
            try:
                c.close()
            except Exception:
                pass
        self.selected_well_name = well_manager.names()[0]
        self.refresh_well_selector()

    def import_edm_for_selected_well(self) -> None:
        sess = well_manager.get(self.selected_well_name)
        if sess is None:
            return
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            f"Select EDM File for {sess.name}",
            "",
            "EDM XML Files (*.edm.xml *.xml);;All Files (*)",
        )
        if not file_path:
            return
        data = parse_edm_file(file_path)
        if not apply_edm_data_to_well_session(sess, data, file_path=file_path):
            self.multi_well_status.setText(format_well_session_status(sess))
            return
        cal_loaded = "yes" if (sess.edm_sensor_calibration or {}).get("source") != "identity" else "no"
        pos_loaded = "yes" if _session_has_position_plan(sess) else "no"
        self.well_plan_mode_combo.blockSignals(True)
        self.well_plan_mode_combo.setCurrentIndex(1 if sess.plan_tracking_mode == "deviation" else 0)
        self.well_plan_mode_combo.blockSignals(False)
        self.multi_well_status.setText(
            f"{format_well_session_status(sess)} | pos {pos_loaded} | 6-axis cal {cal_loaded}"
        )
    
    def copy_ip(self):
        clipboard = QApplication.clipboard()
        clipboard.setText(self.ip_label.text())
        self.status.setText(f"IP address copied: {self.ip_label.text()}")
    
    def copy_port(self):
        clipboard = QApplication.clipboard()
        sess = well_manager.get(self.selected_well_name)
        port_text = str(sess.tcp_port) if sess is not None else self.port_input.text()
        clipboard.setText(port_text)
        self.status.setText(f"Port copied: {port_text}")
    
    def copy_address(self):
        clipboard = QApplication.clipboard()
        sess = well_manager.get(self.selected_well_name)
        port_text = str(sess.tcp_port) if sess is not None else self.port_input.text()
        address = f"{self.ip_label.text()}:{port_text}"
        clipboard.setText(address)
        self.status.setText(f"Address copied: {address}")

    def _append_mwd_log(self, line: str) -> None:
        y = self.mwd_log_text.verticalScrollBar()
        # Auto-follow latest logs unless user has intentionally scrolled up.
        at_bottom = y.value() >= (y.maximum() - 4)
        self.mwd_log_text.append(line)
        if at_bottom:
            y.setValue(y.maximum())

    def mwd_apply_profile_from_selector(self, from_ui_init: bool = False) -> None:
        """Load simulation defaults for the selected generic tool line (mud-pulse / LWD)."""
        if not hasattr(self, "mwd_pump_spin"):
            return
        pid = str(self.mwd_profile_combo.currentData() or "generic")
        mwd_runtime["tool_profile"] = pid
        p = MWD_TOOL_PROFILES.get(pid, MWD_TOOL_PROFILES["generic"])
        self.mwd_profile_desc.setText(p.get("description", ""))
        self.mwd_pump_spin.setValue(float(p.get("default_pump_noise", 22.0)))
        self.mwd_spp_mwd_spin.setValue(float(p.get("default_spp_couple", 0.12)))
        self.mwd_hz_spin.setValue(float(p.get("default_hz", 0.5)))
        self.mwd_svy_iv.setValue(float(p.get("default_survey_s", 20.0)))
        self.mwd_em_rssi.setValue(float(p.get("default_em_rssi", -78.0)))
        self.mwd_em_jit.setValue(float(p.get("default_em_jit", 1.2)))
        self.mwd_gy_drift.setValue(float(p.get("default_gy_d", 0.2)))
        self.mwd_gy_jit.setValue(float(p.get("default_gy_j", 0.1)))
        self.mwd_roll_dur.setValue(float(p.get("default_roll_s", 15.0)))
        mwd_runtime["roll_duration_s"] = float(p.get("default_roll_s", 15.0))
        self.mwd_em_en_cb.setChecked(bool(p.get("em_default_on", True)))
        self.mwd_gy_en_cb.setChecked(bool(p.get("gyro_default_on", True)))
        self.mwd_svy_en_cb.setChecked(bool(p.get("survey_default_on", True)))
        if hasattr(self, "mwd_set_toolid"):
            self.mwd_set_toolid.setText(str(p.get("default_tool_id", "Axom MWD Tool - Sim -001")))
            self.mwd_set_fw.setText(str(p.get("default_fw", "3.2.1-mwd")))
        with mwd_user_settings_lock:
            mwd_user_settings["primary_battery_ah_rated"] = float(p.get("primary_ah", 28.0))
            mwd_user_settings["battery_v"] = float(p.get("nominal_battery_v", 18.2))
            mwd_user_settings["data_rate_bps"] = float(p.get("data_rate_bps", 0.5))
            mwd_user_settings["sim_serial"] = str(p.get("default_serial", "SN-WD-88421"))
            mwd_user_settings["tool_id"] = str(p.get("default_tool_id", "Axom MWD Tool - Sim -001"))
            mwd_user_settings["fw"] = str(p.get("default_fw", "3.2.1-mwd"))
        if not from_ui_init and hasattr(self, "mwd_log_text"):
            self.mwd_log_text.append(f"[MWD] Tool line → {p['label']}  ({p['id']})")
        self.mwd_flush_runtime_to_module()

    def mwd_apply_realism_preset(self, from_ui_init: bool = False) -> None:
        if not hasattr(self, "mwd_realism_combo"):
            return
        pid = str(self.mwd_realism_combo.currentData() or "balanced_field")
        p = MWD_REALISM_PRESETS.get(pid, MWD_REALISM_PRESETS["balanced_field"])
        self.mwd_hz_spin.setValue(float(p.get("mwd_send_hz", 0.5)))
        with mwd_user_settings_lock:
            mwd_user_settings["pulse_train_period_s"] = float(p.get("pulse_train_period_s", 1.6))
        self.mwd_xc_tau.setValue(float(p.get("xducer_tau_s", 0.09)))
        self.mwd_xc_ndpp.setValue(float(p.get("xducer_noise_dpp_psi", 0.08)))
        if hasattr(self, "mwd_amp_base_spin"):
            self.mwd_amp_base_spin.setValue(float(p.get("pulse_amp_base_psi", MWD_SIM_PULSE_HEIGHT_REF_PSI)))
            self.mwd_amp_jitter_spin.setValue(float(p.get("pulse_amp_jitter_pct", 0.45)))
            self.mwd_amp_walk_spin.setValue(float(p.get("pulse_amp_random_walk_psi", 18.0)))
            self.mwd_freq_noise_spin.setValue(float(p.get("pulse_freq_noise_hz", 0.08)))
            self.mwd_pump_mult_spin.setValue(float(p.get("pump_noise_mult", 1.0)))
        if not from_ui_init and hasattr(self, "mwd_log_text"):
            self.mwd_log_text.append(f"[MWD] Realism preset → {p['label']}  ({pid})")
        self.mwd_flush_runtime_to_module()

    def mwd_flush_runtime_to_module(self) -> None:
        mwd_runtime["tool_profile"] = str(self.mwd_profile_combo.currentData() or "generic")
        mwd_runtime["pump_noise_psi"] = float(self.mwd_pump_spin.value())
        mwd_runtime["spp_to_pulse"] = float(self.mwd_spp_mwd_spin.value())
        mwd_runtime["mwd_send_hz"] = float(self.mwd_hz_spin.value())
        if hasattr(self, "mwd_amp_base_spin"):
            mwd_runtime["pulse_amp_base_psi"] = float(self.mwd_amp_base_spin.value())
            mwd_runtime["pulse_amp_jitter_pct"] = float(self.mwd_amp_jitter_spin.value())
            mwd_runtime["pulse_amp_random_walk_psi"] = float(self.mwd_amp_walk_spin.value())
            mwd_runtime["pulse_freq_noise_hz"] = float(self.mwd_freq_noise_spin.value())
            mwd_runtime["pump_noise_mult"] = float(self.mwd_pump_mult_spin.value())
        if hasattr(self, "mwd_realism_combo"):
            mwd_runtime["realism_preset"] = str(self.mwd_realism_combo.currentData() or "balanced_field")
        mwd_runtime["include_em"] = self.mwd_em_en_cb.isChecked()
        mwd_runtime["include_gyro"] = self.mwd_gy_en_cb.isChecked()
        mwd_runtime["include_survey"] = self.mwd_svy_en_cb.isChecked()
        iv = float(self.mwd_svy_iv.value())
        mwd_runtime["survey_interval_s"] = iv if iv > 0.0 else 0.0
        mwd_runtime["em_rssi_base"] = float(self.mwd_em_rssi.value())
        mwd_runtime["em_jitter"] = float(self.mwd_em_jit.value())
        mwd_runtime["gyro_drift_dph"] = float(self.mwd_gy_drift.value())
        mwd_runtime["gyro_jitter_dph"] = float(self.mwd_gy_jit.value())
        a_w = self.mwd_wits_cb.isChecked()
        mwd_runtime["use_wits_rig"] = a_w
        mwd_runtime["align_mwd_to_wits"] = a_w
        mwd_runtime["mwd_step_quick"] = self.mwd_synth_q_cb.isChecked()
        if hasattr(self, "mwd_skip_sync_cb"):
            mwd_runtime["continuous_pulse_mode"] = self.mwd_skip_sync_cb.isChecked()
        mwd_runtime["pulseai_connect"] = self.mwd_pulseai_en_cb.isChecked()
        mwd_runtime["pulseai_wits_format"] = self.mwd_pulseai_wits_cb.isChecked()
        mwd_runtime["pulseai_add_pack"] = self.mwd_pulseai_pack_cb.isChecked()
        mwd_runtime["pulseai_host"] = (self.mwd_pulseai_host.text() or "127.0.0.1").strip() or "127.0.0.1"
        try:
            pp = int((self.mwd_pulseai_port.text() or "5000").strip())
            mwd_runtime["pulseai_port"] = max(1, min(65535, pp))
        except ValueError:
            mwd_runtime["pulseai_port"] = 5000
        mwd_runtime["xducer_enable"] = self.mwd_xc_en_cb.isChecked()
        mwd_runtime["xducer_tau_s"] = float(self.mwd_xc_tau.value())
        mwd_runtime["xducer_noise_spp_psi"] = float(self.mwd_xc_nspp.value())
        mwd_runtime["xducer_noise_dpp_psi"] = float(self.mwd_xc_ndpp.value())
        with mwd_user_settings_lock:
            if "pulse_train_period_s" in mwd_user_settings:
                mwd_user_settings["pulse_train_period_s"] = _clamp(
                    float(mwd_user_settings.get("pulse_train_period_s", 1.6) or 1.6),
                    0.35,
                    60.0,
                )
        mwd_runtime["xducer_quant_spp_psi"] = float(self.mwd_xc_qs.value())
        mwd_runtime["xducer_quant_dpp_psi"] = float(self.mwd_xc_qd.value())
        mwd_runtime["downlink_sim_enable"] = self.mwd_downlink_en_cb.isChecked()
        mwd_runtime["downlink_decode_ms"] = int(self.mwd_downlink_ms.value())

    def mwd_copy_address(self) -> None:
        clipboard = QApplication.clipboard()
        address = f"{self.mwd_ip_label.text()}:{self.mwd_port_input.text().strip()}"
        clipboard.setText(address)
        self.mwd_log_text.append(f"[UI] Copied address: {address}")

    def mwd_start_tool(self) -> None:
        global mwd_tool_active, mwd_last_survey_emit_t, mwd_tool_port, mwd_synth
        if mwd_tool_active:
            return
        try:
            p = int(self.mwd_port_input.text().strip())
            if p < 1 or p > 65535:
                raise ValueError("invalid")
        except Exception:
            self.mwd_status_lbl.setText("Error: enter a valid MWD port (1–65535).")
            return
        self.mwd_flush_runtime_to_module()
        mwd_reset_session()
        hz = float(self.mwd_hz_spin.value())
        mwd_last_survey_emit_t = 0.0
        mwd_tool_port = p
        with mwd_tool_snapshot_lock:
            mwd_tool_snapshot.clear()
        mwd_synth["md"] = 0.0
        mwd_synth["hsg"] = 90.0
        mwd_synth["pump"] = 0.0 if not bool(mwd_runtime.get("continuous_pulse_mode", False)) else 65.0
        mwd_synth["pulse_surface_gain_ema"] = 0.0
        mwd_synth["spp_ripple_gain_ema"] = 0.0
        mwd_synth["ps"] = 0
        mwd_synth["dpp"] = 0.0
        mwd_synth["dpp_out"] = 0.0
        mwd_synth["p_gap"] = 0
        mwd_synth["p_ticks"] = 0
        mwd_synth["ft_since_survey"] = 0.0
        mwd_synth["mwd_t_accum"] = 0.0
        mwd_synth["mwd_t_prev"] = 0.0
        mwd_synth["mwd_queued_line"] = None
        mwd_synth["stand_survey_until"] = 0.0
        mwd_synth["in_stand_survey"] = False
        mwd_synth["mwd_in_stand_hold"] = False
        mwd_synth["stand_emit_armed"] = False
        mwd_synth["stand_survey_snap"] = None
        mwd_synth["md_freeze"] = None
        _base_stand = max(1.0, float(mwd_runtime.get("mwd_stand_length_ft", 95.0) or 95.0))
        _jit_stand = _clamp(float(mwd_runtime.get("mwd_stand_length_jitter_pct", 0.25) or 0.0), 0.0, 0.8)
        mwd_synth["next_survey_ft"] = max(20.0, _base_stand * (1.0 + random.uniform(-_jit_stand, _jit_stand)))
        _t0 = time.time()
        if bool(mwd_runtime.get("continuous_pulse_mode", False)):
            mwd_synth["sync_stage"] = "run"
            mwd_synth["sync_stage_t0"] = _t0
        else:
            mwd_synth["sync_stage"] = "pumps_off"
            mwd_synth["sync_stage_t0"] = _t0
        mwd_synth["sync_pulse_idx"] = 0
        mwd_synth["sync_pulse_on"] = False
        mwd_synth["sync_next_t"] = 0.0
        mwd_synth["sync_wait_logged"] = False
        mwd_synth["survey_seq_idx"] = 0
        mwd_synth["survey_seq_next_t"] = 0.0
        mwd_synth["survey_seq_item"] = None
        mwd_synth["survey_seq_anchor"] = None
        mwd_synth["survey_seq_target"] = None
        mwd_synth["wits_rig_sync_armed"] = False
        mwd_synth["tool_msg_idx"] = 0
        mwd_synth["tool_msg_next_t"] = 0.0
        mwd_synth["ndjson_sim_ch"] = _mwd_default_ndjson_sim_ch(
            max(0.0, float(mwd_runtime.get("mwd_rop_ft_hr", 38.0) or 38.0))
        )
        mwd_synth["mwd_sim_compare_t0"] = 0.0
        mwd_synth["decq_ema"] = -1.0
        mwd_synth["pulse_amp_walk"] = 0.0
        mwd_synth["pulse_next_t"] = 0.0
        mwd_synth["pulse_active_until"] = 0.0
        mwd_synth["pulse_amp"] = 0.0
        mwd_xducer_reset()
        mwd_tool_active = True
        self.mwd_start_btn.setEnabled(False)
        self.mwd_stop_btn.setEnabled(True)
        self.mwd_config_timer.start()
        self.mwd_plot_timer.start()
        self.mwd_log_text.append("[MWD] Starting state + TCP listener (transducer filter reset)…")

        def _on_ready(e):
            QTimer.singleShot(0, lambda: self._mwd_on_server_ready(e, p, hz))

        threading.Thread(target=mwd_tool_state_loop, daemon=True).start()
        threading.Thread(target=mwd_tool_server, args=(p, hz, _on_ready), daemon=True).start()
        threading.Thread(target=mwd_pulseai_forwarder_loop, daemon=True).start()

    def _mwd_on_server_ready(self, e, p: int, hz: float) -> None:
        if e is not None:
            self.mwd_log_signal.emit(f"[MWD] {e}")
            self.mwd_status_lbl.setText(f"Error: {e}")
            self.mwd_stop_tool()
        else:
            self.mwd_status_lbl.setText(
                f"NDJSON {get_local_ip()}:{p}  |  {hz} Hz  |  point your MWD app here; RX lines logged"
            )

    def mwd_stop_tool(self) -> None:
        global mwd_tool_active
        mwd_tool_active = False
        with mwd_tool_state_lock:
            mwd_synth["wits_rig_sync_armed"] = False
        s = mwd_tool_listen_ref[0]
        if s is not None:
            try:
                s.close()
            except OSError:
                pass
        mwd_tool_listen_ref[0] = None
        with mwd_tool_clients_lock:
            snap = list(mwd_tool_clients)
            mwd_tool_clients.clear()
        for c in snap:
            try:
                c.close()
            except OSError:
                pass
        self.mwd_config_timer.stop()
        self.mwd_plot_timer.stop()
        self.mwd_start_btn.setEnabled(True)
        self.mwd_stop_btn.setEnabled(False)
        self.mwd_status_lbl.setText("Stopped. Independent of WITS Start/Stop.")
        self.mwd_log_text.append("[MWD] Stopped (TCP and state).")
        mwd_reset_session()

    def mwd_update_plot_from_snapshot(self) -> None:
        if not mwd_tool_active:
            return
        with mwd_tool_snapshot_lock:
            snap = mwd_tool_snapshot.get("latest")
        if snap is not None:
            self.mwd_plot.add_point(float(snap.get("spp_psi", 0)), float(snap.get("dpp_mwd_psi", 0)))

    def closeEvent(self, event):
        self.mwd_stop_tool()
        super().closeEvent(event)

    def mwd_apply_tool_identity(self) -> None:
        with mwd_user_settings_lock:
            t = (self.mwd_set_toolid.text() or "").strip() or MWD_DEFAULT_SETTINGS["tool_id"]
            f = (self.mwd_set_fw.text() or "").strip() or MWD_DEFAULT_SETTINGS["fw"]
            mwd_user_settings["tool_id"] = t
            mwd_user_settings["fw"] = f
        self.mwd_log_text.append(f"[MWD UI] tool_id / fw updated — surface will see in session.settings")

    def mwd_ui_start_tool_check(self) -> None:
        mwd_apply_command('{"cmd":"start_tool_check"}', ("ui", 0))

    def mwd_ui_start_roll_test(self) -> None:
        d = float(self.mwd_roll_dur.value())
        mwd_apply_command(json.dumps({"cmd": "start_roll_test", "duration_s": d}), ("ui", 0))

    def mwd_ui_stop_tests(self) -> None:
        mwd_apply_command('{"cmd":"stop_test"}', ("ui", 0))

    def mwd_ui_request_settings_ack(self) -> None:
        mwd_apply_command('{"cmd":"get_settings"}', ("ui", 0))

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
            self.edm_status_label.setStyleSheet("color: #00d4be; padding: 2px 0; font-weight: 600; font-family: 'Cascadia Mono', Consolas, monospace;")
    
    def load_edm_file(self):
        path = self.edm_file_input.text().strip()
        if not path:
            self.edm_status_label.setText("Please enter or select an EDM file path.")
            self.edm_status_label.setStyleSheet("color: #ff7b72; padding: 2px 0; font-weight: 600; font-family: 'Cascadia Mono', Consolas, monospace;")
            return
        import os
        if not os.path.isfile(path):
            self.edm_status_label.setText(f"File not found: {path}")
            self.edm_status_label.setStyleSheet("color: #ff7b72; padding: 2px 0; font-weight: 600; font-family: 'Cascadia Mono', Consolas, monospace;")
            return
        data = parse_edm_file(path)
        sess = well_manager.get(self.selected_well_name)
        if sess is not None:
            if apply_edm_data_to_well_session(sess, data, file_path=path):
                cal_loaded = "yes" if (sess.edm_sensor_calibration or {}).get("source") != "identity" else "no"
                pos_loaded = "yes" if _session_has_position_plan(sess) else "no"
                self.well_plan_mode_combo.blockSignals(True)
                self.well_plan_mode_combo.setCurrentIndex(1 if sess.plan_tracking_mode == "deviation" else 0)
                self.well_plan_mode_combo.blockSignals(False)
                self.multi_well_status.setText(
                    f"{format_well_session_status(sess)} | pos {pos_loaded} | 6-axis cal {cal_loaded}"
                )
            else:
                self.multi_well_status.setText(format_well_session_status(sess))
        self.populate_edm_display(data)
        info = data.get("_file_info", {})
        if info.get("error"):
            self.edm_status_label.setText(f"Error: {info['error']}")
            self.edm_status_label.setStyleSheet("color: #ff7b72; padding: 2px 0; font-weight: 600; font-family: 'Cascadia Mono', Consolas, monospace;")
        else:
            version = info.get("version", "Unknown")
            total = sum(len(v) for k, v in data.items() if k != "_file_info" and isinstance(v, list))
            msg = f"Loaded: {path} — EDM {version} — {total} records"
            if getattr(self, "_edm_trajectory_plan_ok", False):
                msg += " — WITS survey trajectory installed."
            else:
                msg += " — No merged survey trajectory (generic WITS program)."
            self.edm_status_label.setText(msg)
            self.edm_status_label.setStyleSheet("color: #00d4be; padding: 2px 0; font-weight: 600; font-family: 'Cascadia Mono', Consolas, monospace;")
    
    def populate_edm_display(self, data):
        """Populate EDM data tabs with parsed entity tables."""
        self.edm_data_tabs.clear()
        if not data:
            clear_edm_trajectory_plan()
            return
        info = data.get("_file_info", {})
        if info.get("error"):
            clear_edm_trajectory_plan()
            err_widget = QWidget()
            err_layout = QVBoxLayout()
            err_label = QLabel(f"Error: {info['error']}")
            err_label.setWordWrap(True)
            err_label.setStyleSheet("color: #ff7b72; padding: 12px; font-size: 13px; font-weight: 600;")
            err_layout.addWidget(err_label)
            err_widget.setLayout(err_layout)
            self.edm_data_tabs.addTab(err_widget, "Error")
            return

        # --- 3D View: lease lines + well plan trajectories + AC offset wells ---
        polylines_3d = build_edm_3d_polylines(data)
        trajectories_3d = build_edm_3d_trajectories(data)
        edm_3d_widget = EDM3DWidget(self)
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
                QTableWidget { background-color: #05080c; alternate-background-color: #080d14; gridline-color: #152434; color: #dde6ee; border-radius: 3px; border: 1px solid #1e3244; }
                QTableWidget::item { padding: 6px 10px; color: #dde6ee; background-color: transparent; font-family: 'Cascadia Mono', Consolas, monospace; font-size: 11px; }
                QTableWidget::item:selected { background: #0d2834; color: #e8fffb; }
                QHeaderView::section { background-color: #0a1018; color: #7a94ac; padding: 8px 10px; font-weight: 700; border: none; border-bottom: 2px solid #00a896; letter-spacing: 0.04em; }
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
                    item.setForeground(QBrush(QColor(221, 230, 238)))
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
        analytics_edit.setStyleSheet(
            "font-family: 'Cascadia Mono', 'Consolas', monospace; font-size: 11px; color: #9fb6cc; "
            "background-color: #05080c; padding: 12px; border: 1px solid #1e3244; border-radius: 3px;"
        )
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
            table.setStyleSheet("""
                QTableWidget {
                    background-color: #05080c;
                    alternate-background-color: #080d14;
                    gridline-color: #152434;
                    color: #dde6ee;
                    border-radius: 3px;
                    border: 1px solid #1e3244;
                }
                QTableWidget::item {
                    padding: 6px 10px;
                    color: #dde6ee;
                    background-color: transparent;
                    font-family: 'Cascadia Mono', Consolas, monospace;
                    font-size: 11px;
                }
                QTableWidget::item:selected { background: #0d2834; color: #e8fffb; }
                QTableWidget::item:alternate { background-color: transparent; }
                QHeaderView::section {
                    background-color: #0a1018;
                    color: #7a94ac;
                    padding: 8px 10px;
                    font-weight: 700;
                    border: none;
                    border-bottom: 2px solid #00a896;
                    letter-spacing: 0.04em;
                }
            """)
            for r, row in enumerate(rows):
                for c, col in enumerate(cols):
                    val = row.get(col, "")
                    display_val = format_edm_value(val, col)
                    item = QTableWidgetItem(display_val)
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    item.setForeground(QBrush(QColor(221, 230, 238)))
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
    
        plan_ok = set_edm_trajectory_plan_from_data(data)
        sess = well_manager.get(self.selected_well_name)
        if sess is not None:
            if sess.trajectory_source == "definitive" and sess.edm_definitive_plan:
                with edm_trajectory_plan_lock:
                    globals()["edm_trajectory_plan"] = dict(sess.edm_definitive_plan)
                plan_ok = True
            elif sess.edm_survey_plan:
                with edm_trajectory_plan_lock:
                    globals()["edm_trajectory_plan"] = dict(sess.edm_survey_plan)
                plan_ok = True
        self._edm_trajectory_plan_ok = bool(plan_ok)

    def on_data_mode_changed(self, text):
        # Data View is now visual-only; network output is always standard WITS Level 0.
        # Keep wits_output_format aligned for any legacy code paths that may still read it.
        global wits_output_format
        wits_output_format = "raw"

    def on_survey_data_type_changed(self, index):
        global wits_survey_data_mode
        self.survey_data_mode = "6axis" if index == 1 else "standard"
        wits_survey_data_mode = self.survey_data_mode
        sess = well_manager.get(self.selected_well_name)
        if sess is not None:
            sess.survey_data_mode = self.survey_data_mode
            self.well_survey_mode_combo.blockSignals(True)
            self.well_survey_mode_combo.setCurrentIndex(index)
            self.well_survey_mode_combo.blockSignals(False)
        # Keep the other tab's dropdown in sync
        other = self.survey_type_combo_survey if self.sender() is self.survey_type_combo_wits else self.survey_type_combo_wits
        other.blockSignals(True)
        other.setCurrentIndex(index)
        other.blockSignals(False)

    def sync_wits_rig_options_from_ui(self):
        """Push WITS-tab steering / pulse / EDM-trajectory toggles to module globals (rig_loop reads these)."""
        global wits_use_edm_trajectory, WITS_PULSE_BPS, wits_steering_enabled, wits_auto_slide_lateral
        global wits_slide_az_threshold_deg, wits_lateral_inc_threshold_deg
        global REAL_WELL_TD_DAYS
        if getattr(self, "wits_edm_traj_cb", None) is not None:
            wits_use_edm_trajectory = self.wits_edm_traj_cb.isChecked()
        if getattr(self, "wits_pulse_bps_spin", None) is not None:
            WITS_PULSE_BPS = float(self.wits_pulse_bps_spin.value())
        if getattr(self, "wits_steering_cb", None) is not None:
            wits_steering_enabled = self.wits_steering_cb.isChecked()
        if getattr(self, "wits_auto_slide_lat_cb", None) is not None:
            wits_auto_slide_lateral = self.wits_auto_slide_lat_cb.isChecked()
        if getattr(self, "wits_lat_inc_spin", None) is not None:
            wits_lateral_inc_threshold_deg = float(self.wits_lat_inc_spin.value())
        if getattr(self, "wits_slide_az_spin", None) is not None:
            wits_slide_az_threshold_deg = float(self.wits_slide_az_spin.value())
        if getattr(self, "real_well_days_spin", None) is not None:
            REAL_WELL_TD_DAYS = max(1.0, float(self.real_well_days_spin.value()))
            self.slow_checkbox.setText(f"Real Well Mode (~{int(round(REAL_WELL_TD_DAYS))} days to TD)")
        self.apply_selected_well_settings()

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

    def restart_well(self):
        """Reset well simulation to spud; refresh WITS feed/table if active."""
        sess = well_manager.get(self.selected_well_name)
        if sess is not None:
            with sess.lock:
                fresh = make_default_well_session(sess.name, sess.tcp_port)
                fresh.trajectory_source = sess.trajectory_source
                fresh.plan_tracking_mode = sess.plan_tracking_mode
                fresh.survey_data_mode = sess.survey_data_mode
                fresh.edm_file_path = sess.edm_file_path
                fresh.edm_status = sess.edm_status
                fresh.edm_survey_plan = sess.edm_survey_plan
                fresh.edm_definitive_plan = sess.edm_definitive_plan
                fresh.edm_position_plan = sess.edm_position_plan
                fresh.edm_sensor_calibration = sess.edm_sensor_calibration
                # Copy values back into existing object referenced by threads.
                sess.__dict__.update({k: v for k, v in fresh.__dict__.items() if k not in {"lock", "clients", "clients_lock", "listen_socket_ref", "running"}})
                if _session_has_active_edm_plan(sess):
                    _initialize_session_from_edm_plan(sess)
        else:
            restart_well_simulation()
        self.update_wits_channel_table()
        if wits_feed_enabled:
            try:
                target = sess if sess is not None else get_active_well_session()
                if target is not None:
                    data = build_wits_for_session(target, decoded=False, xml=False, witsml=False)
                else:
                    data = build_wits(decoded=False, xml=False, witsml=False)
                if data:
                    self.data_update_signal.emit(data)
            except Exception:
                pass
        if running:
            mode = "Quick Mode" if quick_mode else ("Real Well Mode" if slow_mode else "Realtime Mode")
            self.status.setText(f"Well restarted at 0 ft — {mode} (sim running)")
        else:
            self.status.setText("Well restarted at 0 ft — press Start to run")

    def start_sim(self):
        global running, quick_mode, slow_mode, server_mode, start_time, server_port
        start_time = time.time()
        quick_mode = self.quick_checkbox.isChecked()
        slow_mode = self.slow_checkbox.isChecked()
        if quick_mode and slow_mode:
            slow_mode = False
            self.slow_checkbox.setChecked(False)
        server_mode = self.server_checkbox.isChecked()
        self.sync_wits_rig_options_from_ui()
        sessions = well_manager.all()
        if not sessions:
            try:
                base_port = int(self.port_input.text().strip())
            except ValueError:
                base_port = 7000
            sess = make_default_well_session("Well-1", base_port)
            well_manager.add(sess)
            sessions = [sess]
            self.refresh_well_selector()
        ports = [s.tcp_port for s in sessions]
        if len(ports) != len(set(ports)):
            self.status.setText("Error: Duplicate well ports configured. Use unique ports per well.")
            return
        server_port = sessions[0].tcp_port if sessions else server_port
        
        running = True
        mode_text = "Quick Mode" if quick_mode else ("Real Well Mode" if slow_mode else "Realtime Mode")
        local_ip = get_local_ip()

        if server_mode:
            self.status.setText("Starting multi-well WITS servers...")
            self.start.setEnabled(False)
            self.stop.setEnabled(True)

            for session in sessions:
                session.running = True
                session.start_time = time.time()
                def _on_ready(sess, err_msg):
                    QTimer.singleShot(0, lambda s=sess, e=err_msg: self._on_server_ready(e, mode_text, local_ip, s.tcp_port, s.name))
                threading.Thread(target=server_for_session, args=(session,), kwargs={"ready_callback": _on_ready}, daemon=True).start()
                threading.Thread(target=rig_loop_for_session, args=(session,), daemon=True).start()
            threading.Thread(target=self.update_display_loop, daemon=True).start()
            self.status.setText(
                f"Server Running — {mode_text} — {len(sessions)} wells on {', '.join(str(s.tcp_port) for s in sessions)}"
            )
        else:
            threading.Thread(target=client_loop, args=(local_ip, server_port, self.update_display_callback), daemon=True).start()
            self.status.setText(f"Client Mode — connecting to {local_ip}:{server_port}")
            self.start.setEnabled(False)
            self.stop.setEnabled(True)

    def _on_server_ready(self, err_msg, mode_text, local_ip, port, well_name="Well"):
        """Called on main thread when server bind succeeds or fails."""
        if err_msg is not None:
            self.status.setText(f"Error ({well_name}): {err_msg}")
            self.start.setEnabled(True)
            self.stop.setEnabled(False)
        else:
            self.status.setText(f"{well_name} running — {mode_text} — WITS TCP {local_ip}:{port}")
            if wits_feed_enabled:
                try:
                    sess = well_manager.get(well_name)
                    if sess is not None:
                        data = build_wits_for_session(sess, decoded=False, xml=False, witsml=False)
                    else:
                        data = build_wits(decoded=False, xml=False, witsml=False)
                    if data:
                        self.data_update_signal.emit(data)
                except Exception:
                    pass

    def stop_sim(self):
        global running, clients, neural_drill_connected
        running = False
        for session in well_manager.all():
            session.running = False
            sock = session.listen_socket_ref[0]
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
                session.listen_socket_ref[0] = None
            with session.clients_lock:
                snapshot = list(session.clients)
                session.clients.clear()
            for c in snapshot:
                try:
                    c.close()
                except Exception:
                    pass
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
            if wits_feed_enabled:
                mode_text = self.data_mode.currentText()
                sess = get_active_well_session()
                if sess is not None:
                    with sess.lock:
                        data = build_wits_for_session(
                            sess,
                            decoded=(mode_text == "Decoded WITS"),
                            xml=(mode_text == "XML WITS"),
                            witsml=(mode_text == "WITSML"),
                        )
                    self.data_update_signal.emit(data)
            time.sleep(WITS_SEND_INTERVAL)

    def update_display_callback(self, data):
        # Emit signal instead of directly updating UI
        self.data_update_signal.emit(data)
    
    def update_display_safe(self, data):
        # This method runs on the main thread
        self.data_display.setPlainText(data)
        self.update_wits_channel_table()
        self.update_well_surveys_tabs()

    def update_well_surveys_tabs(self) -> None:
        if not hasattr(self, "well_surveys_tabs"):
            return
        tab_widget = self.well_surveys_tabs
        current_name = tab_widget.tabText(tab_widget.currentIndex()) if tab_widget.currentIndex() >= 0 else ""
        tab_widget.blockSignals(True)
        tab_widget.clear()
        for sess in well_manager.all():
            with sess.lock:
                rows = list(sess.survey_history[-400:])
                is_6axis = sess.survey_data_mode == "6axis"
            table = QTableWidget()
            if is_6axis:
                headers = ["#", "MD", "Bit", "Inc", "Az", "TVD", "NS", "EW", "Gx", "Gy", "Gz", "Bx", "By", "Bz", "B-Total", "A-Total", "Time"]
            else:
                headers = ["#", "MD", "Bit", "Inc", "Az", "TVD", "NS", "EW", "B-Total", "A-Total", "Time"]
            table.setColumnCount(len(headers))
            table.setHorizontalHeaderLabels(headers)
            table.setRowCount(len(rows))
            table.verticalHeader().setVisible(False)
            table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            table.setAlternatingRowColors(True)
            table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            table.horizontalHeader().setStretchLastSection(True)
            for r, row in enumerate(rows):
                vals = [str(r + 1), f"{row.get('md', 0.0):.2f}", f"{row.get('bit', 0.0):.2f}", f"{row.get('inc', 0.0):.2f}", f"{row.get('az', 0.0):.2f}", f"{row.get('tvd', 0.0):.2f}", f"{row.get('ns', 0.0):.2f}", f"{row.get('ew', 0.0):.2f}"]
                if is_6axis:
                    vals.extend(
                        [
                            f"{row.get('gx', 0.0):.4f}",
                            f"{row.get('gy', 0.0):.4f}",
                            f"{row.get('gz', 0.0):.4f}",
                            f"{row.get('bx', 0.0):.2f}",
                            f"{row.get('by', 0.0):.2f}",
                            f"{row.get('bz', 0.0):.2f}",
                        ]
                    )
                vals.extend([f"{row.get('btotal', 0.0):.1f}", f"{row.get('atotal', 0.0):.3f}", str(row.get("time", ""))])
                for c, txt in enumerate(vals):
                    item = QTableWidgetItem(txt)
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    table.setItem(r, c, item)
            tab_widget.addTab(table, sess.name)
        tab_widget.blockSignals(False)
        if current_name:
            for idx in range(tab_widget.count()):
                if tab_widget.tabText(idx) == current_name:
                    tab_widget.setCurrentIndex(idx)
                    break
    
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
        global SURVEY_QUAL_BTOTAL_NT, SURVEY_QUAL_ATOTAL, SURVEY_QUAL_DIP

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
        
        # Qualifier bands (same spec as connection survey WITS channels)
        btotal, atotal, dip = _draw_survey_qualifiers(SURVEY_QUAL_BTOTAL_NT, SURVEY_QUAL_ATOTAL)
        with rig_state_lock:
            SURVEY_QUAL_BTOTAL_NT = btotal
            SURVEY_QUAL_ATOTAL = atotal
            SURVEY_QUAL_DIP = dip
        # Get current survey values; build standard or 6-axis data based on mode
        use_6axis = getattr(self, "survey_data_mode", "standard") == "6axis"
        tool_temp = 165.0 + random.uniform(-10, 10)  # Simulated tool temp
        timestamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        
        if use_6axis:
            _capture_survey_from_live()
            sess = well_manager.get(self.selected_well_name)
            if sess is not None:
                with sess.lock:
                    gx, gy, gz, bx, by, bz = _session_6axis_vectors(
                        sess,
                        inc_deg=SURVEY_INC,
                        az_deg=SURVEY_AZ,
                        btotal_nt=btotal,
                    )
            else:
                inc_rad = math.radians(INC)
                az_rad = math.radians(AZ)
                gx = math.sin(inc_rad) * math.cos(az_rad)
                gy = math.sin(inc_rad) * math.sin(az_rad)
                gz = math.cos(inc_rad)
                B_uT = btotal / 1000.0
                bx = B_uT * gx
                by = B_uT * gy
                bz = B_uT * gz
            survey_data = {
                'survey_type': '6axis',
                'bit_depth': BIT,
                'md': MD,
                'inc': SURVEY_INC,
                'az': SURVEY_AZ,
                'cont_inc': INC,
                'cont_az': AZ,
                'btotal': btotal,
                'atotal': atotal,
                'dip': dip,
                'gx': gx, 'gy': gy, 'gz': gz,
                'bx': bx, 'by': by, 'bz': bz,
                'timestamp': timestamp
            }
            self.survey_log_signal.emit(f"\n[{datetime.datetime.now().strftime('%H:%M:%S')}] 6-Axis Survey Values:")
            self.survey_log_signal.emit(f"  Bit Depth: {BIT:.2f} ft  MD: {MD:.2f} ft")
            self.survey_log_signal.emit(f"  Inc: {INC:.2f}°  Az: {AZ:.2f}°  B-Total: {btotal:.1f} nT  A-Total: {atotal:.3f}  Dip: {dip:.2f}°")
            self.survey_log_signal.emit(f"  Gx: {gx:.4f}  Gy: {gy:.4f}  Gz: {gz:.4f}")
            self.survey_log_signal.emit(f"  Bx: {bx:.2f}  By: {by:.2f}  Bz: {bz:.2f} µT\n")
        else:
            _capture_survey_from_live()
            survey_data = {
                'survey_type': 'standard',
                'bit_depth': BIT,
                'inc': SURVEY_INC,
                'az': SURVEY_AZ,
                'cont_inc': INC,
                'cont_az': AZ,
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
            self.survey_log_signal.emit(f"  B-Total: {btotal:.1f} nT")
            self.survey_log_signal.emit(f"  A-Total: {atotal:.3f}\n")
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
    return _bundle_base_dir()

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
        self.setStyleSheet("background-color: #030508;")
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
            lbl.setStyleSheet("background-color: #030508;")
            layout.addWidget(lbl, 1)
        title = QLabel("New Well Technologies Simulator · WITS & MWD Simulator v1.30")
        title.setFixedHeight(self.TITLE_HEIGHT)
        title.setStyleSheet(
            "color: #e8eff7; font-size: 13px; font-weight: 700; letter-spacing: 0.06em; "
            "background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #0a1018, stop:1 #030508); "
            "padding: 12px; border-top: 3px solid #00d4be; border-bottom: 1px solid #1a2838;"
        )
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
if __name__ == "__main__":
    app = QApplication(sys.argv)
    scarspace_apply_app_theme(app)
    main_win = Simulator()

    def show_main_after_splash():
        main_win.setWindowState(main_win.windowState() | Qt.WindowState.WindowMaximized)
        main_win.show()

    splash = SplashScreen(show_main_after_splash)
    splash.center_on_screen()
    splash.show()

    sys.exit(app.exec())
