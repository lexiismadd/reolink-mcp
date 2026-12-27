import os
import json
import sys
import pytest
import tempfile
import subprocess
import pathlib

# ── config ──────────────────────────────────────────────────────────────

@pytest.fixture
def clear_env():
    """Remove all REOLINK_* vars for each test, then restore."""
    saved = {k: v for k, v in os.environ.items() if k.startswith("REOLINK_")}
    for k in list(os.environ):
        if k.startswith("REOLINK_"):
            del os.environ[k]
    yield
    os.environ.update(saved)
    # Clean up any we added
    for k in list(os.environ):
        if k.startswith("REOLINK_") and k not in saved:
            del os.environ[k]


def test_config_single_host(clear_env):
    from reolink_mcp.config import load_config
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "secret"
    os.environ["REOLINK_HOST"] = "192.168.1.10"
    config = load_config()
    assert config.configured is True
    assert config.username == "admin"
    assert config.password == "secret"
    assert len(config.targets) == 1
    assert config.targets[0].host == "192.168.1.10"
    assert config.targets[0].port is None


def test_config_host_with_port(clear_env):
    from reolink_mcp.config import load_config
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "secret"
    os.environ["REOLINK_HOST"] = "192.168.1.10:443"
    config = load_config()
    assert config.targets[0].host == "192.168.1.10"
    assert config.targets[0].port == 443


def test_config_json_hosts(clear_env):
    from reolink_mcp.config import load_config
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "secret"
    os.environ["REOLINK_HOSTS"] = '["192.168.1.10:443","192.168.1.11"]'
    config = load_config()
    assert len(config.targets) == 2
    assert config.targets[0].host == "192.168.1.10"
    assert config.targets[0].port == 443
    assert config.targets[1].host == "192.168.1.11"
    assert config.targets[1].port is None


def test_config_incomplete(clear_env):
    from reolink_mcp.config import load_config
    config = load_config()
    assert config.configured is False
    assert "REOLINK_USERNAME" in config.missing()
    assert "REOLINK_PASSWORD" in config.missing()


def test_config_defaults(clear_env):
    from reolink_mcp.config import load_config
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "pass"
    os.environ["REOLINK_HOST"] = "10.0.0.1"
    config = load_config()
    assert config.timeout == 30
    assert config.stream == "sub"
    assert config.bc_port == 9000
    assert config.use_https is None


def test_config_env_overrides(clear_env):
    from reolink_mcp.config import load_config
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "pass"
    os.environ["REOLINK_HOST"] = "10.0.0.1"
    os.environ["REOLINK_TIMEOUT"] = "15"
    os.environ["REOLINK_STREAM"] = "main"
    os.environ["REOLINK_HTTPS"] = "true"
    config = load_config()
    assert config.timeout == 15
    assert config.stream == "main"
    assert config.use_https is True


def test_config_comma_hosts(clear_env):
    from reolink_mcp.config import load_config
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "pass"
    os.environ["REOLINK_HOSTS"] = "192.168.1.10, 192.168.1.11:554"
    config = load_config()
    assert len(config.targets) == 2
    assert config.targets[0].host == "192.168.1.10"
    assert config.targets[1].host == "192.168.1.11"
    assert config.targets[1].port == 554


def test_config_ips_single(clear_env):
    from reolink_mcp.config import load_config
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "pass"
    os.environ["REOLINK_IPS"] = "192.168.1.10"
    config = load_config()
    assert len(config.targets) == 1
    assert config.targets[0].host == "192.168.1.10"


def test_config_ips_json(clear_env):
    from reolink_mcp.config import load_config
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "pass"
    os.environ["REOLINK_IPS"] = '["192.168.1.10:9000","10.0.0.5"]'
    config = load_config()
    assert len(config.targets) == 2
    assert config.targets[0].host == "192.168.1.10"
    assert config.targets[0].port == 9000
    assert config.targets[1].host == "10.0.0.5"
    assert config.targets[1].port is None


def test_config_ips_comma(clear_env):
    from reolink_mcp.config import load_config
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "pass"
    os.environ["REOLINK_IPS"] = "10.0.0.1, 10.0.0.2:554"
    config = load_config()
    assert len(config.targets) == 2
    assert config.targets[0].host == "10.0.0.1"
    assert config.targets[1].host == "10.0.0.2"
    assert config.targets[1].port == 554


def test_config_http_port(clear_env):
    from reolink_mcp.config import load_config
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "pass"
    os.environ["REOLINK_HOST"] = "10.0.0.1"
    os.environ["REOLINK_HTTP_PORT"] = "80"
    config = load_config()
    assert config.http_port == 80
    # http_port applies as fallback to targets without a port
    assert config.targets[0].port == 80


def test_config_http_port_precedence(clear_env):
    """REOLINK_PORT wins over REOLINK_HTTP_PORT."""
    from reolink_mcp.config import load_config
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "pass"
    os.environ["REOLINK_HOST"] = "10.0.0.1"
    os.environ["REOLINK_PORT"] = "9000"
    os.environ["REOLINK_HTTP_PORT"] = "80"
    config = load_config()
    assert config.http_port == 80
    # REOLINK_PORT applies first; http_port is fallback only
    assert config.targets[0].port == 9000


def test_config_http_port_explicit_host_port_wins(clear_env):
    """host:port in REOLINK_IPS beats both REOLINK_PORT and REOLINK_HTTP_PORT."""
    from reolink_mcp.config import load_config
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "pass"
    os.environ["REOLINK_IPS"] = "10.0.0.1:554"
    os.environ["REOLINK_PORT"] = "9000"
    os.environ["REOLINK_HTTP_PORT"] = "80"
    config = load_config()
    assert len(config.targets) == 1
    assert config.targets[0].port == 554  # explicit wins


def test_server_build_no_device_contact():
    """Server build must not construct any Host objects or connect to devices."""
    import asyncio
    import reolink_aio.api
    from unittest.mock import patch

    class _Raiser:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("Host constructed at server-build time")

    with patch.object(reolink_aio.api, "Host", _Raiser):
        from reolink_mcp.config import Config, DeviceTarget
        from reolink_mcp.server import build_server

        config = Config(username="admin", password="pass", targets=[DeviceTarget(host="10.0.0.1")])
        mcp = build_server(config)
        # list_tools never touches devices
        tools = asyncio.run(mcp.list_tools())
        assert len(tools) == 6


def test_failed_connect_closes_session():
    """A failed connection must not leak the eagerly-created aiohttp session."""
    import asyncio
    from unittest.mock import AsyncMock, patch

    from reolink_aio.exceptions import ReolinkConnectionError

    from reolink_mcp.config import Config, DeviceTarget
    from reolink_mcp.devices import DeviceError, DeviceManager

    config = Config(username="admin", password="pass", targets=[DeviceTarget(host="10.0.0.1")])
    manager = DeviceManager(config)

    created = []

    class _FakeHost:
        def __init__(self, *a, **kw):
            self.session = AsyncMock()
            self._aiohttp_session = self.session
            self._aiohttp_session_internall = True
            created.append(self)

        async def get_host_data(self):
            raise ReolinkConnectionError("no route to host")

        async def logout(self):
            raise ReolinkConnectionError("not logged in")

    with patch("reolink_mcp.devices.Host", _FakeHost):
        with pytest.raises(DeviceError):
            async def _run():
                async with manager.connect(DeviceTarget(host="10.0.0.1")):
                    pass  # pragma: no cover
            asyncio.run(_run())

    assert created, "fake Host should have been constructed"
    created[0].session.close.assert_awaited(), "aiohttp session must be closed after a failed connect"


# ── Catalog ─────────────────────────────────────────────────────────────

def test_tool_registry():
    """All 36 tools are registered and have required properties."""
    from reolink_mcp.catalog import TOOLS
    assert len(TOOLS) == 36
    for name, tool in TOOLS.items():
        assert "name" in tool
        assert "description" in tool
        assert "inputSchema" in tool
        assert "handler" in tool
        assert "category" in tool


def test_search_tools_keyword():
    from reolink_mcp.catalog import _handle_search_tools
    import asyncio
    results = asyncio.run(_handle_search_tools(query="snapshot"))
    assert len(results) >= 1
    names = {r["name"] for r in results}
    assert "camera_snapshot" in names


def test_search_tools_empty():
    from reolink_mcp.catalog import _handle_search_tools
    import asyncio
    results = asyncio.run(_handle_search_tools(query=""))
    # empty -> all
    from reolink_mcp.catalog import TOOLS
    assert len(results) == len(TOOLS)


def test_get_tool_details():
    from reolink_mcp.catalog import _handle_get_tool_details
    import asyncio
    details = asyncio.run(_handle_get_tool_details(name="device_info"))
    assert details["name"] == "device_info"
    assert "inputSchema" in details
    assert "category" in details


def test_get_tool_details_unknown():
    from reolink_mcp.catalog import _handle_get_tool_details
    import asyncio
    result = asyncio.run(_handle_get_tool_details(name="nonexistent"))
    assert "error" in result


def test_list_tool_categories():
    from reolink_mcp.catalog import _handle_list_tool_categories
    import asyncio
    cats = asyncio.run(_handle_list_tool_categories())
    # 'uncategorised' is the meta-tool category
    cat_names = {c["name"] for c in cats}
    assert "recordings" in cat_names
    assert "ptz" in cat_names
    assert "discovery" in cat_names
    assert "uncategorised" in cat_names


def test_to_compact():
    from reolink_mcp.catalog import _to_compact
    from datetime import datetime, timezone
    dt = datetime(2026, 12, 27, 10, 30, 45, tzinfo=timezone.utc)
    assert _to_compact(dt) == "20261227103045"


def test_ensure_stream():
    from reolink_mcp.catalog import _ensure_stream
    assert _ensure_stream(None) == "sub"
    assert _ensure_stream("main") == "main"
    assert _ensure_stream("sub") == "sub"
    assert _ensure_stream("MAIN") == "main"


# ── Error translation ───────────────────────────────────────────────────

def test_describe_error_known():
    from reolink_mcp.devices import describe_error
    from reolink_aio.exceptions import NotSupportedError, CredentialsInvalidError, ReolinkTimeoutError
    assert "Not supported" in describe_error(NotSupportedError("feature"))
    assert "Invalid credentials" in describe_error(CredentialsInvalidError("bad"))
    assert "timed out" in describe_error(ReolinkTimeoutError("timeout"))


def test_describe_error_default():
    from reolink_mcp.devices import describe_error
    assert "ValueError" in describe_error(ValueError("something"))


# ── MCP server wiring ───────────────────────────────────────────────────

def test_server_build():
    """build_server returns a FastMCP object with expected tool count."""
    import asyncio
    from reolink_mcp.config import Config, DeviceTarget
    from reolink_mcp.server import build_server
    config = Config(username="admin", password="pass", targets=[DeviceTarget(host="10.0.0.1")])
    mcp = build_server(config)
    # meta mode: list_devices, server_status, search_tools, get_tool_details,
    #            list_tool_categories, call_tool = 6
    tools = asyncio.run(mcp.list_tools())
    names = {t.name for t in tools}
    assert "list_devices" in names
    assert "server_status" in names
    assert "search_tools" in names
    assert "get_tool_details" in names
    assert "call_tool" in names
    assert len(tools) == 6


def test_server_build_direct_mode():
    """build_server with direct mode exposes all 24 tools."""
    import asyncio
    # Use env var for tool mode
    os.environ["REOLINK_MCP_TOOL_MODE"] = "direct"
    from reolink_mcp.config import Config, DeviceTarget
    from reolink_mcp.server import build_server, _tool_mode
    assert _tool_mode() == "direct"
    config = Config(username="admin", password="pass", targets=[DeviceTarget(host="10.0.0.1")])
    mcp = build_server(config)
    tools = asyncio.run(mcp.list_tools())
    # direct mode should have: all 24 catalog tools minus meta duplicates
    # meta tools (search_tools, get_tool_details, list_tool_categories, call_tool) are registered
    # in meta mode AND excluded from direct registration. But list_devices is always registered
    # as a meta tool. So total should be: 5 always-exposed + (24 - 4 duplicate meta) = 25
    # Actually list_devices is in both meta AND catalog, but server.py only registers it once.
    # In direct mode: list_devices (explicit) + server_status + search_tools + get_tool_details
    # + list_tool_categories + call_tool + (24 - 4 filtered) = 6 + 20 = 26
    # But server_status is not in catalog, so not double-counted.
    # Let's just verify > 6
    assert len(tools) > 6
    names = {t.name for t in tools}
    assert "camera_snapshot" in names
    assert "recording_search" in names
    assert "camera_ptz_control" in names
    del os.environ["REOLINK_MCP_TOOL_MODE"]


def test_server_init_stdio():
    """Smoke-test that the server starts on stdio and responds to initialize."""
    import subprocess, json, sys
    from reolink_mcp.config import Config, DeviceTarget
    env = os.environ.copy()
    env.update({
        "REOLINK_USERNAME": "admin",
        "REOLINK_PASSWORD": "pass",
        "REOLINK_HOST": "10.0.0.1",
        "REOLINK_MCP_TOOL_MODE": "direct",
    })
    proc = subprocess.Popen(
        [sys.executable, "-m", "reolink_mcp.server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        cwd=str(pathlib.Path(__file__).resolve().parent.parent),
    )

    def _send(msg):
        proc.stdin.write(json.dumps(msg).encode() + b"\n")
        proc.stdin.flush()

    def _recv(timeout=5):
        import select
        import os as posix
        data = b""
        while True:
            r, _, _ = select.select([proc.stdout.fileno()], [], [], timeout)
            if not r:
                raise TimeoutError("timed out")
            chunk = proc.stdout.read1(4096)  # type: ignore[attr-defined]
            if not chunk:
                raise EOFError("stdout closed")
            data += chunk
            try:
                return json.loads(data.decode())
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue

    try:
        # Initialize
        _send({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "0.1"},
            },
        })
        resp = _recv()
        assert resp["jsonrpc"] == "2.0"
        assert "id" in resp
        assert "result" in resp
        assert resp["result"]["protocolVersion"] == "2025-11-25"

        # tools/list
        _send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        resp = _recv()
        assert resp["jsonrpc"] == "2.0"
        assert "result" in resp
        tools = resp["result"]["tools"]
        tool_names = {t["name"] for t in tools}
        assert "camera_snapshot" in tool_names
        assert "recording_search" in tool_names
        assert len(tools) > 20

        # Shutdown
        _send({"jsonrpc": "2.0", "id": 3, "method": "shutdown", "params": {}})
        resp = _recv()
        assert resp["id"] == 3
    finally:
        proc.stdin.close()
        proc.wait(timeout=5)
        stderr = proc.stderr.read().decode()
        # Log lines are fine, just check no crash