"""Quick check: EDM load + deviation envelope (no GUI)."""
from __future__ import annotations

import random
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EDM = Path(
    r"c:\Users\tyler\OneDrive\Desktop\New Well MWD Files\Red Bull 29-20 Fed 103H"
    r"\Red Bull 29-20 Fed (103H, 104H, 203H, 204H).edm"
    r"\Red Bull 29-20 Fed (103H, 104H, 203H, 204H).edm.xml"
)

source = (ROOT / "wits-ScarSpace.py").read_text(encoding="utf-8")
cut = source.split("# -----------------------------\n# Run Application\n# -----------------------------")[0]
wits_path = ROOT / "wits-ScarSpace.py"
mod = types.ModuleType("wits_module")
mod.__file__ = str(wits_path)
sys.modules["wits_module"] = mod
exec(compile(cut, str(wits_path), "exec"), mod.__dict__)
ns = mod.__dict__

parse_edm_file = ns["parse_edm_file"]
make_default_well_session = ns["make_default_well_session"]
apply_edm_data_to_well_session = ns["apply_edm_data_to_well_session"]
_session_has_position_plan = ns["_session_has_position_plan"]
_apply_edm_plan_tracking_step = ns["_apply_edm_plan_tracking_step"]
edm_plan_position_at_md = ns["edm_plan_position_at_md"]
edm_lateral_offset_ft = ns["edm_lateral_offset_ft"]
_capture_survey_from_edm_session = ns["_capture_survey_from_edm_session"]
_depth_program_targets_for_session = ns["_depth_program_targets_for_session"]
_normalize_angle_deg = ns["_normalize_angle_deg"]
EDM_CONTINUOUS_INC_AZ_NOISE_DEG = ns["EDM_CONTINUOUS_INC_AZ_NOISE_DEG"]
EDM_MAX_LATERAL_DEVIATION_FT = ns["EDM_MAX_LATERAL_DEVIATION_FT"]


def az_delta(a: float, b: float) -> float:
    return abs(((float(a) - float(b) + 180.0) % 360.0) - 180.0)

data = parse_edm_file(str(EDM))
sess = make_default_well_session("verify", 7000)
ok = apply_edm_data_to_well_session(sess, data, file_path=str(EDM))
assert ok, "EDM apply failed"
assert sess.plan_tracking_mode == "deviation"
assert _session_has_position_plan(sess), "position plan missing"

stations = sess.edm_position_plan["stations"]
md_lo, md_hi = stations[0]["md"], stations[-1]["md"]
sess.md = md_lo + 0.25 * (md_hi - md_lo)

max_lat = 0.0
max_inc_err = 0.0
random.seed(42)
for _step in range(500):
    delta = 5.0
    sess.md = min(md_hi, sess.md + delta)
    _apply_edm_plan_tracking_step(sess, delta)
    p_ns, p_ew, _, _, _ = edm_plan_position_at_md(sess.md, stations)
    lat = edm_lateral_offset_ft(sess.ns, sess.ew, p_ns, p_ew)
    max_lat = max(max_lat, lat)
    t_inc, t_az = _depth_program_targets_for_session(sess, sess.md)
    max_inc_err = max(max_inc_err, abs(sess.inc - t_inc))
    max_inc_err = max(max_inc_err, az_delta(sess.az, t_az))

_capture_survey_from_edm_session(sess)
print(f"position stations: {len(stations)}")
print(f"md range: {md_lo:.1f} - {md_hi:.1f}")
print(f"max lateral off-plan: {max_lat:.2f} ft (limit {EDM_MAX_LATERAL_DEVIATION_FT})")
print(f"max inc/az delta vs plan: {max_inc_err:.3f} deg")
print(f"survey inc/az: {sess.survey_inc:.2f} / {sess.survey_az:.2f}")
assert max_lat <= EDM_MAX_LATERAL_DEVIATION_FT + 0.01, f"lateral {max_lat} exceeds cap"
noise_budget = EDM_CONTINUOUS_INC_AZ_NOISE_DEG + 0.05
assert max_inc_err <= noise_budget, f"inc/az wandered too far from plan: {max_inc_err}"
print("VERIFY OK")
