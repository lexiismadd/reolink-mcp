"""Tests for the optional API key authentication feature.

Covers config parsing, validation, the authorise helper, the ASGI middleware
that protects the HTTP transports, and the server_status integration.
"""

import os
import asyncio
import pytest

import reolink_mcp.config as cfg
from reolink_mcp.config import Config, DeviceTarget
from reolink_mcp.server import build_server, _presented_api_key, _apply_api_key_auth


# ---------------------------------------------------------------------------
# Fixture
# ---------------------------------------------------------------------------


@pytest.fixture
def clear_env():
    """Remove all REOLINK_* / API_KEY vars for each test, then restore."""
    prefixes = ("REOLINK_", "API_KEY")
    saved = {k: v for k, v in os.environ.items() if k.startswith(prefixes)}
    for k in list(os.environ):
        if k.startswith(prefixes):
            del os.environ[k]
    yield
    os.environ.update(saved)
    for k in list(os.environ):
        if k.startswith(prefixes) and k not in saved:
            del os.environ[k]


def _make_config(api_key: str | None = None) -> Config:
    return Config(
        username="admin",
        password="pass",
        targets=[DeviceTarget(host="10.0.0.1")],
        api_key=api_key,
    )


# ---------------------------------------------------------------------------
# Config parsing
# ---------------------------------------------------------------------------


def test_api_key_unset(clear_env):
    """Config with no API key env-var -> api_key=None."""
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "secret"
    os.environ["REOLINK_HOST"] = "10.0.0.1"
    config = cfg.load_config()
    assert config.api_key is None
    assert config.requires_auth is False


def test_api_key_set(clear_env):
    """REOLINK_MCP_API_KEY with a non-empty value."""
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "secret"
    os.environ["REOLINK_HOST"] = "10.0.0.1"
    os.environ["REOLINK_MCP_API_KEY"] = "sk-abc12345"
    config = cfg.load_config()
    assert config.api_key == "sk-abc12345"
    assert config.requires_auth is True


def test_api_key_alias(clear_env):
    """API_KEY alias also works."""
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "secret"
    os.environ["REOLINK_HOST"] = "10.0.0.1"
    os.environ["API_KEY"] = "alias-key-value"
    config = cfg.load_config()
    assert config.api_key == "alias-key-value"


def test_api_key_precedence(clear_env):
    """REOLINK_MCP_API_KEY beats API_KEY when both are set."""
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "secret"
    os.environ["REOLINK_HOST"] = "10.0.0.1"
    os.environ["REOLINK_MCP_API_KEY"] = "primary-key"
    os.environ["API_KEY"] = "secondary-key"
    config = cfg.load_config()
    assert config.api_key == "primary-key"


def test_api_key_whitespace_only(clear_env):
    """Whitespace-only value raises ConfigError."""
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "secret"
    os.environ["REOLINK_HOST"] = "10.0.0.1"
    os.environ["REOLINK_MCP_API_KEY"] = "   "
    with pytest.raises(cfg.ConfigError, match="set but empty"):
        cfg.load_config()


def test_api_key_control_chars(clear_env):
    """Control characters (newline, carriage return) raise ConfigError.

    The null-byte case (\\x00) would itself raise ValueError from os.environ
    before reaching our code; it is excluded here.
    """
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "secret"
    os.environ["REOLINK_HOST"] = "10.0.0.1"
    for bad in ("key\nvalue", "key\rvalue"):
        os.environ["REOLINK_MCP_API_KEY"] = bad
        with pytest.raises(cfg.ConfigError, match="control characters"):
            cfg.load_config()


def test_api_key_short_warns(clear_env, caplog):
    """A key shorter than 8 characters logs a warning but is accepted."""
    caplog.set_level("WARNING")
    os.environ["REOLINK_USERNAME"] = "admin"
    os.environ["REOLINK_PASSWORD"] = "secret"
    os.environ["REOLINK_HOST"] = "10.0.0.1"
    os.environ["REOLINK_MCP_API_KEY"] = "short"
    config = cfg.load_config()
    assert config.api_key == "short"
    assert "only 5 characters long" in caplog.text


# ---------------------------------------------------------------------------
# Config.authorize()
# ---------------------------------------------------------------------------


def test_authorize_none_when_unconfigured():
    """authorize() returns True when no key is configured (auth off)."""
    config = _make_config(None)
    assert config.requires_auth is False
    assert config.authorize(None) is True
    assert config.authorize("anything") is True
    assert config.authorize("") is True


def test_authorize_matching_key():
    """authorize() accepts the correct key."""
    config = _make_config("super-secret")
    assert config.authorize("super-secret") is True
    assert config.authorize("SUPER-SECRET") is False  # case sensitive


def test_authorize_wrong_key():
    """authorize() rejects wrong/empty/missing keys."""
    config = _make_config("super-secret")
    assert config.authorize("wrong-key") is False
    assert config.authorize(None) is False
    assert config.authorize("") is False


# ---------------------------------------------------------------------------
# Globally accessible config
# ---------------------------------------------------------------------------


def test_get_config_default(clear_env):
    """get_config() returns a Config instance (minimal since no vars set)."""
    cfg.set_config(None)  # reset global from previous tests
    config = cfg.get_config()
    assert isinstance(config, Config)


def test_set_config_round_trip():
    """set_config() overrides the global, and get_config() returns it."""
    expected = Config(username="test", password="pw", targets=[])
    cfg.set_config(expected)
    assert cfg.get_config() is expected


# ---------------------------------------------------------------------------
# _presented_api_key helper
# ---------------------------------------------------------------------------


def test_presented_api_key_bearer():
    """Authorization: Bearer <key> is extracted correctly."""
    headers = {"authorization": "Bearer test-key-123"}
    url = type("URL", (), {"query": ""})()
    assert _presented_api_key(headers, url) == "test-key-123"


def test_presented_api_key_x_api_key():
    """X-API-Key header is extracted correctly."""
    headers = {"x-api-key": "test-key-123"}
    url = type("URL", (), {"query": ""})()
    assert _presented_api_key(headers, url) == "test-key-123"


def test_presented_api_key_missing():
    """No auth header -> None."""
    headers = {}
    url = type("URL", (), {"query": ""})()
    assert _presented_api_key(headers, url) is None


def test_presented_api_key_wrong_scheme():
    """Authorization with a non-Bearer scheme is ignored."""
    headers = {"authorization": "Basic dGVzdDpwYXNz"}
    url = type("URL", (), {"query": ""})()
    assert _presented_api_key(headers, url) is None


def test_presented_api_key_from_query():
    """api_key query parameter is accepted (though discouraged)."""
    headers = {}
    url = type("URL", (), {"query": "api_key=query-key-value"})()
    assert _presented_api_key(headers, url) == "query-key-value"


def test_presented_api_key_bearer_wins_over_query():
    """A Bearer header takes precedence over a query parameter."""
    headers = {"authorization": "Bearer header-key", "x-api-key": "hx"}
    url = type("URL", (), {"query": "api_key=query-key"})()
    assert _presented_api_key(headers, url) == "header-key"


def test_presented_api_key_malformed_query_is_ignored():
    """A query string without api_key yields None."""
    headers = {}
    url = type("URL", (), {"query": "session_id=abc&foo=bar"})()
    assert _presented_api_key(headers, url) is None


# ---------------------------------------------------------------------------
# Middleware application (does not fire HTTP; verifies the app wrapper)
# ---------------------------------------------------------------------------


def test_middleware_skipped_no_auth(clear_env):
    """When no API key is configured, apply middleware does not error."""
    config = _make_config(None)
    mcp = build_server(config)
    _apply_api_key_auth(mcp, config, transport="streamable-http")
    _apply_api_key_auth(mcp, config, transport="sse")


def test_middleware_applies_with_key(clear_env):
    """When API key is set, apply middleware wraps without crashing."""
    config = _make_config("test-key-123")
    mcp = build_server(config)
    _apply_api_key_auth(mcp, config, transport="streamable-http")
    assert config.requires_auth is True


# ---------------------------------------------------------------------------
# server_status integration
# ---------------------------------------------------------------------------


def test_server_status_shows_auth(clear_env):
    """server_status reports api_key_required=True when key is set."""
    config = _make_config("some-key")
    mcp = build_server(config)
    result = asyncio.run(
        mcp._tool_manager.call_tool("server_status", {}, convert_result=False)
    )
    assert result["api_key_required"] is True


def test_server_status_no_auth(clear_env):
    """server_status reports api_key_required=False without a key."""
    config = _make_config(None)
    mcp = build_server(config)
    result = asyncio.run(
        mcp._tool_manager.call_tool("server_status", {}, convert_result=False)
    )
    assert result["api_key_required"] is False