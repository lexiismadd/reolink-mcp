"""Environment-driven configuration for the Reolink MCP server.

All connection parameters come from environment variables so the same image can
be pointed at different estates without rebuilding it.

Supported variables
-------------------
REOLINK_USERNAME
    Device account name (usually ``admin``).
REOLINK_PASSWORD
    Device account password.
REOLINK_HOST / REOLINK_HOSTS / REOLINK_IPS
    One or more device addresses. Accepts a single address, a JSON array, or a
    comma/semicolon/whitespace separated list. Each entry may carry a port
    (``192.168.1.10:9000``).
REOLINK_PORT / REOLINK_PORTS
    Optional single port, or a list of ports applied positionally to the host
    list. When omitted, reolink-aio performs its own port discovery.
REOLINK_HTTP_PORT
    The camera's HTTP (web UI / API) port, conventionally ``80``. Used as the
    last-resort default port for hosts that declare no port of their own and
    received none from ``REOLINK_PORT``/``REOLINK_PORTS``.
REOLINK_BC_PORT
    Optional Baichuan port for battery cameras reached through a hub.
REOLINK_HTTPS
    Set to ``1``/``true`` to force the HTTPS API.
REOLINK_TIMEOUT
    Per-request HTTP timeout in seconds (default 30).
REOLINK_STREAM
    Default stream profile, ``main`` or ``sub`` (default ``sub``).
REOLINK_MCP_API_KEY (alias ``API_KEY``)
    Optional shared API key. When set, the ``sse`` / ``streamable-http``
    transports require every HTTP request to present it (``Authorization:
    Bearer <key>`` or ``X-API-Key: <key>``); requests without it are
    rejected with 401 before reaching any tool. The stdio transport is
    unaffected (its clients already run on the same host). A whitespace-only
    value is treated as malformed and the server refuses to start rather
    than silently serving an unauthenticated endpoint.
"""

from __future__ import annotations

import hmac
import json
import logging
import os
from dataclasses import dataclass, field

_LOGGER = logging.getLogger("reolink_mcp.config")

DEFAULT_TIMEOUT = 30
DEFAULT_STREAM = "sub"

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}

# Environment variables that may carry the optional shared API key. The first
# one present wins; REOLINK_MCP_API_KEY is the documented name, API_KEY the
# short alias.
_API_KEY_ENV = ("REOLINK_MCP_API_KEY", "API_KEY")


def _first_env(*names: str) -> str | None:
    for name in names:
        value = os.environ.get(name)
        if value is not None and value.strip() != "":
            return value.strip()
    return None


def _split_list(raw: str) -> list[str]:
    """Split a delimited list, tolerating JSON arrays and odd separators."""
    text = raw.strip()
    if not text:
        return []
    if text.startswith("[") and text.endswith("]"):
        try:
            decoded = json.loads(text)
        except json.JSONDecodeError:
            decoded = None
        if isinstance(decoded, list):
            return [str(item).strip() for item in decoded if str(item).strip()]
    parts: list[str] = []
    for chunk in text.replace(";", ",").replace("\n", ",").split(","):
        for piece in chunk.split():
            piece = piece.strip()
            if piece:
                parts.append(piece)
    return parts


def _parse_bool(raw: str | None, default: bool | None = None) -> bool | None:
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    return default


class ConfigError(ValueError):
    """Raised when an environment variable is present but malformed.

    A malformed security-relevant variable is a hard error: continuing would
    silently downgrade the server to unauthenticated operation.
    """


def _parse_api_key() -> str | None:
    """Read and validate the optional shared API key from the environment.

    Returns None when the variable is not set (authentication stays off).
    Raises :class:`ConfigError` when it is set but unusable.
    """

    raw: str | None = None
    source: str | None = None
    for name in _API_KEY_ENV:
        value = os.environ.get(name)
        if value is None:
            continue
        raw = value
        source = name
        break

    if raw is None:
        return None

    key = raw.strip()
    if not key:
        raise ConfigError(
            f"{source} is set but empty. Provide a non-empty API key, or unset it "
            "to run without authentication."
        )
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in key):
        raise ConfigError(
            f"{source} contains control characters, which cannot be sent in an "
            "HTTP header. Use printable characters only."
        )
    if len(key) < 8:
        _LOGGER.warning(
            "%s is only %d characters long; use a longer random key for the "
            "HTTP transports.",
            source,
            len(key),
        )
    ignored = [name for name in _API_KEY_ENV if name != source and os.environ.get(name) is not None]
    if ignored:
        _LOGGER.warning(
            "Ignoring %s because %s is also set; %s takes precedence.",
            ", ".join(ignored),
            source,
            source,
        )
    return key


@dataclass(slots=True)
class DeviceTarget:
    """A single device address with an optional explicit port."""

    host: str
    port: int | None = None

    @property
    def label(self) -> str:
        return f"{self.host}:{self.port}" if self.port else self.host


@dataclass(slots=True)
class Config:
    """Runtime configuration resolved from the process environment."""

    username: str
    password: str
    targets: list[DeviceTarget] = field(default_factory=list)
    bc_port: int = 9000
    http_port: int | None = None
    use_https: bool | None = None
    timeout: int = DEFAULT_TIMEOUT
    stream: str = DEFAULT_STREAM
    api_key: str | None = None

    @property
    def configured(self) -> bool:
        return bool(self.username and self.password and self.targets)

    @property
    def requires_auth(self) -> bool:
        """True when an API key is configured, so requests must authenticate."""

        return bool(self.api_key)

    def authorize(self, presented: str | None) -> bool:
        """Check a presented API key against the configured one.

        Returns True when no key is configured (authentication is off) or the
        presented key matches. The comparison is constant time.
        """

        if not self.api_key:
            return True
        if not presented:
            return False
        return hmac.compare_digest(presented, self.api_key)

    def missing(self) -> list[str]:
        gaps: list[str] = []
        if not self.username:
            gaps.append("REOLINK_USERNAME")
        if not self.password:
            gaps.append("REOLINK_PASSWORD")
        if not self.targets:
            gaps.append("REOLINK_HOST (or REOLINK_HOSTS / REOLINK_IPS)")
        return gaps


def _parse_port(raw: str | None) -> int | None:
    if not raw:
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError as exc:  # pragma: no cover - defensive
        raise ValueError(f"invalid port value: {raw!r}") from exc


def _split_host_port(entry: str) -> DeviceTarget:
    text = entry.strip()
    if not text:
        return DeviceTarget(host="")
    # IPv6 with brackets, e.g. [fd00::1]:9000
    if text.startswith("["):
        closing = text.find("]")
        if closing != -1:
            host = text[1:closing]
            remainder = text[closing + 1 :]
            if remainder.startswith(":") and remainder[1:].isdigit():
                return DeviceTarget(host=host, port=int(remainder[1:]))
            return DeviceTarget(host=host)
    # Bare IPv6 (more than one colon) has no port.
    if text.count(":") == 1:
        host, _, port_text = text.partition(":")
        if port_text.isdigit():
            return DeviceTarget(host=host.strip(), port=int(port_text))
    return DeviceTarget(host=text)


def load_config(env: dict[str, str] | None = None) -> Config:
    """Build a :class:`Config` from the environment (or a supplied mapping).

    Also sets the module-level singleton so :func:`get_config` and any
    middleware or tools can reach this config without it being passed around.
    """

    if env is not None:
        # Temporarily overlay the supplied mapping on os.environ.
        previous = dict(os.environ)
        os.environ.update(env)
        try:
            return load_config(None)
        finally:
            os.environ.clear()
            os.environ.update(previous)

    username = _first_env("REOLINK_USERNAME", "REOLINK_USER") or ""
    password = _first_env("REOLINK_PASSWORD") or ""
    raw_hosts = _first_env(
        "REOLINK_HOST",
        "REOLINK_HOSTS",
        "REOLINK_IPS",
        "REOLINK_IP",
        "REOLINK_ADDRESS",
        "REOLINK_ADDRESSES",
    )
    entries = _split_list(raw_hosts) if raw_hosts else []

    raw_ports = _first_env("REOLINK_PORT", "REOLINK_PORTS")
    port_list: list[int | None] = []
    if raw_ports:
        for item in _split_list(raw_ports):
            parsed = _parse_port(item)
            port_list.append(parsed)

    targets: list[DeviceTarget] = []
    for index, entry in enumerate(entries):
        target = _split_host_port(entry)
        if not target.host:
            continue
        if target.port is None and index < len(port_list):
            target.port = port_list[index]
        targets.append(target)

    # A single REOLINK_PORT also applies when only one host is configured and the
    # host entry carried no explicit port of its own.
    if len(targets) == 1 and targets[0].port is None and port_list:
        targets[0].port = port_list[0]

    # REOLINK_HTTP_PORT (the camera's HTTP/web-API port, conventionally 80) is
    # the last-resort default for hosts that declare no port of their own and
    # got none from REOLINK_PORT/REOLINK_PORTS.
    http_port = _parse_port(_first_env("REOLINK_HTTP_PORT"))
    if http_port is not None:
        for target in targets:
            if target.port is None:
                target.port = http_port

    bc_port = _parse_port(_first_env("REOLINK_BC_PORT")) or 9000
    use_https = _parse_bool(_first_env("REOLINK_HTTPS"), default=None)

    timeout = DEFAULT_TIMEOUT
    raw_timeout = _first_env("REOLINK_TIMEOUT")
    if raw_timeout:
        try:
            timeout = max(1, int(raw_timeout))
        except ValueError:
            timeout = DEFAULT_TIMEOUT

    stream = (_first_env("REOLINK_STREAM") or DEFAULT_STREAM).lower()
    if stream not in ("main", "sub"):
        stream = DEFAULT_STREAM

    api_key = _parse_api_key()

    config = Config(
        username=username,
        password=password,
        targets=targets,
        bc_port=bc_port,
        http_port=http_port,
        use_https=use_https,
        timeout=timeout,
        stream=stream,
        api_key=api_key,
    )
    # Publish as the module singleton so tools, middleware and get_config()
    # all see this same snapshot without threading it through every call.
    global _CONFIG
    _CONFIG = config
    return config


# Module-level singleton so tools and middleware can reach the config
# without threading an instance through every call chain.
_CONFIG: Config | None = None


def get_config() -> Config:
    """Return the process-wide configuration, loading it on first use."""

    global _CONFIG
    if _CONFIG is None:
        _CONFIG = load_config()
    return _CONFIG


def set_config(config: Config | None) -> None:
    """Set the process-wide config (for tests that load a specific snapshot)."""

    global _CONFIG
    _CONFIG = config
