"""Integration tests: the API key middleware over real HTTP requests.

Exercises the guarded ASGI app end to end (no sockets, real request cycle
through Starlette's TestClient) for the four authorisation scenarios:

1. no API key configured  -> every request passes without auth headers
2. key set, correct key   -> request passes
3. key set, wrong/missing -> 401
4. key set, malformed header (no Bearer scheme) -> 401
"""

import urllib.parse

import pytest
from starlette.testclient import TestClient

from reolink_mcp.config import Config, DeviceTarget
from reolink_mcp.server import build_server, _apply_api_key_auth


def _make_config(api_key):
    return Config(
        username="admin",
        password="pass",
        targets=[DeviceTarget(host="10.0.0.1")],
        api_key=api_key,
    )


def _guarded_client(api_key):
    """Build the guarded streamable-http app and return a TestClient."""
    config = _make_config(api_key)
    mcp = build_server(config)
    _apply_api_key_auth(mcp, config, transport="streamable-http")
    return TestClient(mcp.streamable_http_app())


INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2024-11-05",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}


def _post(client, headers=None, url="/mcp"):
    return client.post(
        url,
        json=INITIALIZE,
        headers={"Accept": "application/json, text/event-stream", **(headers or {})},
    )


# ---------------------------------------------------------------------------
# 1. No API key set: all requests succeed without an auth header
# ---------------------------------------------------------------------------


def test_no_key_plain_request_succeeds():
    with _guarded_client(None) as client:
        resp = _post(client)
    assert resp.status_code == 200
    assert "serverInfo" in resp.text


def test_no_key_arbitrary_garbage_header_still_succeeds():
    """With auth off even a bogus credential is accepted (open server)."""
    with _guarded_client(None) as client:
        resp = _post(client, headers={"Authorization": "Bearer wrong"})
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# 2. API key set: correct key succeeds
# ---------------------------------------------------------------------------


def test_correct_bearer_key_succeeds():
    with _guarded_client("test-key-123") as client:
        resp = _post(client, headers={"Authorization": "Bearer test-key-123"})
    assert resp.status_code == 200
    assert "serverInfo" in resp.text


def test_correct_x_api_key_succeeds():
    with _guarded_client("test-key-123") as client:
        resp = _post(client, headers={"X-API-Key": "test-key-123"})
    assert resp.status_code == 200


def test_correct_query_param_key_succeeds():
    with _guarded_client("test-key-123") as client:
        resp = _post(client, url="/mcp?api_key=test-key-123")
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# 3. API key set: wrong or missing key returns 401
# ---------------------------------------------------------------------------


def test_missing_auth_header_returns_401():
    with _guarded_client("test-key-123") as client:
        resp = _post(client)
    assert resp.status_code == 401
    assert resp.json()["error"] == "unauthorized"
    assert resp.headers["WWW-Authenticate"] == "Bearer"


def test_wrong_bearer_key_returns_401():
    with _guarded_client("test-key-123") as client:
        resp = _post(client, headers={"Authorization": "Bearer not-the-key"})
    assert resp.status_code == 401


def test_wrong_x_api_key_returns_401():
    with _guarded_client("test-key-123") as client:
        resp = _post(client, headers={"X-API-Key": "not-the-key"})
    assert resp.status_code == 401


def test_wrong_query_param_key_returns_401():
    with _guarded_client("test-key-123") as client:
        resp = _post(client, url="/mcp?api_key=not-the-key")
    assert resp.status_code == 401


def test_empty_bearer_returns_401():
    with _guarded_client("test-key-123") as client:
        resp = _post(client, headers={"Authorization": "Bearer "})
    assert resp.status_code == 401


# ---------------------------------------------------------------------------
# 4. API key set: malformed Authorization header returns 401
# ---------------------------------------------------------------------------


def test_header_without_bearer_scheme_returns_401():
    with _guarded_client("test-key-123") as client:
        resp = _post(client, headers={"Authorization": "test-key-123"})
    assert resp.status_code == 401


def test_basic_scheme_returns_401():
    with _guarded_client("test-key-123") as client:
        resp = _post(client, headers={"Authorization": "Basic YWRtaW46cGFzcw=="})
    assert resp.status_code == 401


def test_bearer_with_trailing_junk_is_not_silently_accepted():
    """'Bearer <key> extra' must not match."""
    with _guarded_client("test-key-123") as client:
        resp = _post(
            client, headers={"Authorization": "Bearer test-key-123 extra"}
        )
    assert resp.status_code == 401


def test_401_does_not_leak_mcp_response():
    """A rejected response is the middleware's JSON, not MCP output."""
    with _guarded_client("test-key-123") as client:
        resp = _post(client, headers={"Authorization": "Bearer wrong"})
    assert resp.status_code == 401
    assert "serverInfo" not in resp.text
    assert resp.headers["content-type"].startswith("application/json")
