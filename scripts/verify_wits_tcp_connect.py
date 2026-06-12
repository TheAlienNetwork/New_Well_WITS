"""Headless WITS TCP server + Neural Drill-style client smoke test."""
from __future__ import annotations

import socket
import sys
import threading
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST_PORT = 17070

source = (ROOT / "wits-ScarSpace.py").read_text(encoding="utf-8")
cut = source.split("# -----------------------------\n# Run Application\n# -----------------------------")[0]
wits_path = ROOT / "wits-ScarSpace.py"
mod = types.ModuleType("wits_module")
mod.__file__ = str(wits_path)
sys.modules["wits_module"] = mod
exec(compile(cut, str(wits_path), "exec"), mod.__dict__)

make_default_well_session = mod.make_default_well_session
build_wits_for_session = mod.build_wits_for_session
server_for_session = mod.server_for_session
rig_loop_for_session = mod.rig_loop_for_session
well_manager = mod.well_manager
running = mod.running
server_mode = mod.server_mode
wits_tcp_send_enabled = mod.wits_tcp_send_enabled

mod.running = True
mod.server_mode = True
mod.wits_tcp_send_enabled = True

sess = make_default_well_session("tcp-test", TEST_PORT)
sess.running = True
sess.start_time = time.time()
sess.survey_data_mode = "6axis"  # Neural Drill / RNA 6-axis mapping
well_manager.add(sess)

ready = threading.Event()
bind_err: list[str] = []


def on_ready(session, err):
    if err:
        bind_err.append(str(err))
    ready.set()


threading.Thread(target=server_for_session, args=(sess,), kwargs={"ready_callback": on_ready}, daemon=True).start()
threading.Thread(target=rig_loop_for_session, args=(sess,), daemon=True).start()

if not ready.wait(timeout=5.0):
    raise SystemExit("WITS server did not become ready")
if bind_err:
    raise SystemExit(f"WITS server bind failed: {bind_err[0]}")

# Build one frame locally
frame = build_wits_for_session(sess, decoded=False, xml=False, witsml=False)
assert frame.startswith("&&"), "missing WITS frame header"
assert frame.endswith("!!\r\n"), "missing WITS frame trailer"
for rid in ("0104", "0108", "0110", "0111", "0124", "0125", "0126"):
    assert f"{rid}," in frame, f"missing channel {rid}"

# TCP client (Neural Drill / RNA connects as TCP client to simulator server)
client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
client.settimeout(8.0)
client.connect(("127.0.0.1", TEST_PORT))
buf = b""
deadline = time.time() + 8.0
while time.time() < deadline and b"!!" not in buf:
    chunk = client.recv(4096)
    if not chunk:
        break
    buf += chunk
client.close()

mod.running = False
sess.running = False
sock = sess.listen_socket_ref[0]
if sock:
    try:
        sock.close()
    except OSError:
        pass

text = buf.decode("utf-8", errors="replace")
assert "&&" in text and "!!" in text, "client did not receive a complete WITS frame"
assert "0104," in text, "hole depth missing from TCP feed"
assert mod.neural_drill_connected == 1, "neural_drill_connected not set after client attach"

print(f"TCP WITS OK — port {TEST_PORT}, frame {len(text)} chars, channels verified")
print("NEURAL DRILL CONNECT OK")
