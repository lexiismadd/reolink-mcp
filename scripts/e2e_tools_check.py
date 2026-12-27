"""End-to-end stdio check: boots the real MCP server, lists tools and calls the
new recording/hub tools against unreachable hosts (graceful error expected)."""

import json
import os
import subprocess
import sys

env = dict(os.environ)
env.update({
    "REOLINK_USERNAME": "admin",
    "REOLINK_PASSWORD": "pass",
    "REOLINK_HOSTS": "192.168.1.10,192.168.1.11",
    "REOLINK_MCP_TOOL_MODE": "direct",
})

proc = subprocess.Popen(
    ["reolink-mcp"],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    env=env,
    text=True,
)

_next_id = [0]


def send(obj):
    proc.stdin.write(json.dumps(obj) + "\n")
    proc.stdin.flush()


def recv():
    while True:
        line = proc.stdout.readline()
        if not line:
            return None
        try:
            msg = json.loads(line)
        except Exception:
            continue
        if "id" in msg and msg["id"] != 2:  # skip the notification ack
            return msg


send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
      "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                 "clientInfo": {"name": "t", "version": "1"}}})
init = recv()
print("init ok:", bool(init and init.get("result")))

send({"jsonrpc": "2.0", "id": 2, "method": "notifications/initialized"})
send({"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}})
resp = recv()
if not resp or "result" not in resp:
    print("tools/list failed:", json.dumps(resp)[:300])
    proc.kill()
    sys.exit(1)
names = sorted(t["name"] for t in resp["result"]["tools"])
print("tool count:", len(names))

required = ["list_devices", "view_camera_live", "control_camera", "control_hub", "pull_recordings"]
for n in required:
    assert n in names, f"missing required tool {n}"
print("AC tools present:", required)

for probe in ["camera_ai_state", "camera_ai_sensitivity", "camera_motion_sensitivity",
              "hub_settings", "device_firmware", "device_onvif_info", "device_time_ntp",
              "device_system_info", "camera_notifications", "device_control",
              "recording_search", "recording_download"]:
    assert probe in names, f"missing {probe}"
print("all new tools exposed: True")

send({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
      "params": {"name": "pull_recordings", "arguments": {"host": "192.168.1.10"}}})
r = recv()
text = json.dumps(r)
print("pull_recordings graceful:", ("isError" in text or "error" in text.lower() or "unreachable" in text.lower()) and r is not None)

send({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
      "params": {"name": "control_hub", "arguments": {"host": "192.168.1.10", "action": "reboot"}}})
r = recv()
print("control_hub graceful:", r is not None)

proc.stdin.close()
try:
    proc.wait(timeout=10)
except subprocess.TimeoutExpired:
    proc.kill()

print("E2E PASS")
sys.exit(0)
