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
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

DEFAULT_TIMEOUT = 30
DEFAULT_STREAM = "sub"

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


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

    @property
    def configured(self) -> bool:
        return bool(self.username and self.password and self.targets)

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
    """Build a :class:`Config` from the environment (or a supplied mapping)."""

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

    return Config(
        username=username,
        password=password,
        targets=targets,
        bc_port=bc_port,
        http_port=http_port,
        use_https=use_https,
        timeout=timeout,
        stream=stream,
    )
