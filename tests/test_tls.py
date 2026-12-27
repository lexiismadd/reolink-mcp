"""Tests for the TLS / HTTPS configuration of the HTTP transports."""

import os
import ssl
import threading
import time

import pytest

from reolink_mcp.server import _tls_files


@pytest.fixture
def clear_tls_env():
    saved = {k: v for k, v in os.environ.items() if k.startswith("REOLINK_MCP_TLS")}
    for k in list(os.environ):
        if k.startswith("REOLINK_MCP_TLS"):
            del os.environ[k]
    yield
    os.environ.update(saved)
    for k in list(os.environ):
        if k.startswith("REOLINK_MCP_TLS") and k not in saved:
            del os.environ[k]


def _pem(tmp_path, name, body):
    p = tmp_path / name
    p.write_text(body)
    return str(p)


def test_tls_unset_returns_empty(clear_tls_env):
    assert _tls_files() == {}


def test_tls_cert_only_is_hard_error(clear_tls_env, tmp_path):
    os.environ["REOLINK_MCP_TLS_CERT"] = _pem(tmp_path, "c.pem", "cert\n")
    with pytest.raises(ValueError, match="incomplete"):
        _tls_files()


def test_tls_key_only_is_hard_error(clear_tls_env, tmp_path):
    os.environ["REOLINK_MCP_TLS_KEY"] = _pem(tmp_path, "k.pem", "key\n")
    with pytest.raises(ValueError, match="incomplete"):
        _tls_files()


def test_tls_missing_file_is_hard_error(clear_tls_env, tmp_path):
    os.environ["REOLINK_MCP_TLS_CERT"] = str(tmp_path / "nope.pem")
    os.environ["REOLINK_MCP_TLS_KEY"] = str(tmp_path / "alsonope.pem")
    with pytest.raises(ValueError, match="missing file"):
        _tls_files()


def test_tls_pair_returns_uvicorn_ssl_options(clear_tls_env, tmp_path):
    cert = _pem(tmp_path, "c.pem", "cert\n")
    key = _pem(tmp_path, "k.pem", "key\n")
    os.environ["REOLINK_MCP_TLS_CERT"] = cert
    os.environ["REOLINK_MCP_TLS_KEY"] = key
    tls = _tls_files()
    assert tls == {"ssl_certfile": cert, "ssl_keyfile": key}


def test_tls_encrypted_key_password_is_passed_through(clear_tls_env, tmp_path):
    cert = _pem(tmp_path, "c.pem", "cert\n")
    key = _pem(tmp_path, "k.pem", "key\n")
    os.environ["REOLINK_MCP_TLS_CERT"] = cert
    os.environ["REOLINK_MCP_TLS_KEY"] = key
    os.environ["REOLINK_MCP_TLS_KEY_PASSWORD"] = "s3cret"
    tls = _tls_files()
    assert tls["ssl_keyfile_password"] == "s3cret"


def _self_signed(tmp_path):
    """Generate a real self-signed key/cert pair with the ssl module's helper."""
    try:
        from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: F401
    except ImportError:
        pytest.skip("cryptography not installed")
    import subprocess
    cert = tmp_path / "cert.pem"
    key = tmp_path / "key.pem"
    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:2048",
            "-keyout", str(key), "-out", str(cert),
            "-days", "1", "-nodes", "-subj", "/CN=localhost",
        ],
        check=True, capture_output=True,
    )
    return str(cert), str(key)


def test_https_transport_serves_mcp(tmp_path, clear_tls_env):
    """Boot the real server over HTTPS and complete an MCP initialize handshake."""
    import json as _json
    import urllib.request

    cert_path, key_path = _self_signed(tmp_path)
    os.environ["REOLINK_MCP_TLS_CERT"] = cert_path
    os.environ["REOLINK_MCP_TLS_KEY"] = key_path
    os.environ["REOLINK_MCP_TRANSPORT"] = "streamable-http"
    os.environ["REOLINK_MCP_HOST"] = "127.0.0.1"

    # Free port acquisition: bind a probe socket, close, reuse.
    import socket
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    os.environ["REOLINK_MCP_PORT"] = str(port)

    os.environ["REOLINK_USERNAME"] = "u"
    os.environ["REOLINK_PASSWORD"] = "p"
    os.environ["REOLINK_HOST"] = "192.0.2.1"

    from reolink_mcp.server import main

    t = threading.Thread(target=main, daemon=True)
    t.start()
    deadline = time.time() + 15
    # Trust boundary: this test talks to its own in-process server over the
    # loopback interface using a throwaway self-signed certificate generated
    # seconds earlier for this test only. There is no remote endpoint to
    # impersonate, so certificate verification is deliberately off; the client
    # context below never leaves 127.0.0.1.
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    last_err = None
    while time.time() < deadline:
        try:
            body = _json.dumps({
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05", "capabilities": {},
                    "clientInfo": {"name": "t", "version": "0"},
                },
            }).encode()
            req = urllib.request.Request(
                f"https://127.0.0.1:{port}/mcp", data=body, method="POST",
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                },
            )
            with urllib.request.urlopen(req, context=ctx, timeout=3) as resp:
                data = resp.read().decode()
            assert '"serverInfo"' in data and '"reolink-mcp"' in data
            return
        except (OSError, ConnectionError) as exc:  # not up yet
            last_err = exc
            time.sleep(0.3)
    pytest.fail(f"HTTPS MCP server never became reachable: {last_err}")
