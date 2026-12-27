import pytest
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timedelta, timezone
from reolink_mcp.catalog import TOOLS, _handle_call_tool, _to_compact
from reolink_mcp.config import Config, DeviceTarget
from reolink_mcp.devices import DeviceManager

@pytest.fixture
def config():
    return Config(username="admin", password="pass", targets=[DeviceTarget(host="10.0.0.1")])

@pytest.fixture
def devmgr(config):
    return DeviceManager(config)

async def test_hub_settings(devmgr):
    class FakeHost:
        is_hub = True; is_nvr = False
        channels = [0, 1]
        alarm_volume = 50; message_volume = 40
        hub_alarm_tone_id = lambda self, ch: 3
        hub_visitor_tone_id = lambda self, ch: 1
        chime_list = []
        async def set_hub_audio(self, **kw): pass
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass

    with patch.object(DeviceManager, "connect", return_value=FakeHost()):
        # Read
        res = await _handle_call_tool(devmgr, "hub_settings", {"host": "10.0.0.1"})
        assert res["alarm_volume"] == 50
        # Write
        res = await _handle_call_tool(devmgr, "hub_settings", {"host": "10.0.0.1", "alarm_volume": 80})
        assert res["ok"] is True

async def test_camera_ai_state(devmgr):
    class FakeHost:
        is_hub = False; is_nvr = False
        def ai_supported_types(self, ch): return ["person"]
        def motion_detected(self, ch): return True
        def visitor_detected(self, ch): return False
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        def get_ai_state(self, ch): return {"person": True}

    with patch.object(DeviceManager, "connect", return_value=FakeHost()):
        res = await _handle_call_tool(devmgr, "camera_ai_state", {"host": "10.0.0.1", "channel": 0})
        assert res["motion_detected"] is True
        assert "person" in res["supported_types"]

async def test_recording_download_nvr(devmgr):
    start = datetime.now(timezone.utc)
    end = start + timedelta(minutes=5)
    
    class MockDownload:
        def __init__(self):
            self.stream = AsyncMock()
            self.stream.read.return_value = b"video_data_"
            self.filename = "test.ts"
            self.close = MagicMock()

    class FakeHost:
        is_nvr = True; is_hub = True
        async def download_vod(self, **kw): return MockDownload()
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass

    with patch.object(DeviceManager, "connect", return_value=FakeHost()):
        res = await _handle_call_tool(devmgr, "recording_download", {
            "host": "10.0.0.1",
            "start_time": start.isoformat(),
            "end_time": end.isoformat(),
            "channel": 0
        })
        assert res["content_length"] == 11
        assert res["file_name"] == "test.ts"

async def test_device_reboot(devmgr):
    class FakeHost:
        async def reboot(self): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass

    with patch.object(DeviceManager, "connect", return_value=FakeHost()):
        res = await _handle_call_tool(devmgr, "device_control", {"host": "10.0.0.1", "action": "reboot"})
        assert res["ok"] is True

async def test_pull_recordings(tmp_path, devmgr):
    start = datetime.now(timezone.utc)
    end = start + timedelta(minutes=5)

    class MockDownload:
        def __init__(self):
            self.stream = AsyncMock()
            self.stream.read.return_value = b"videofilexx"
            self.filename = "clip.ts"
            self.close = MagicMock()

    class FakeHost:
        is_nvr = True; is_hub = True
        async def download_vod(self, **kw): return MockDownload()
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass

    with patch.object(DeviceManager, "connect", return_value=FakeHost()):
        res = await _handle_call_tool(devmgr, "pull_recordings", {
            "host": "10.0.0.1",
            "since": start.isoformat(),
            "until": end.isoformat(),
            "output_dir": str(tmp_path),
        })
        assert res["ok"] is True
        assert res["bytes"] == 11
        with open(res["file"], "rb") as f:
            assert f.read() == b"videofilexx"

async def test_control_hub_reboot(devmgr):
    class FakeHost:
        is_hub = True
        async def reboot(self): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass

    with patch.object(DeviceManager, "connect", return_value=FakeHost()):
        res = await _handle_call_tool(devmgr, "control_hub", {"host": "10.0.0.1", "action": "reboot"})
        assert res["ok"] is True

async def test_control_hub_unknown(devmgr):
    class FakeHost:
        is_hub = True
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass

    with patch.object(DeviceManager, "connect", return_value=FakeHost()):
        res = await _handle_call_tool(devmgr, "control_hub", {"host": "10.0.0.1", "action": "bogus"})
        assert "error" in res
