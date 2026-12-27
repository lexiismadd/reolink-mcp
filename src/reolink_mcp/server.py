"""MCP server entry point for Reolink cameras, hubs and NVRs.

Runs over stdio by default. All device access is strictly on-demand: the
server opens no sockets at import time, starts no timers and never subscribes to
push events. A device is contacted only while a tool call is being served.
"""

from __future__ import annotations

import logging
import os
import sys
from typing import Any
from urllib.parse import parse_qs

from mcp.server.fastmcp import FastMCP

from . import catalog
from .config import Config, ConfigError, load_config
from .devices import DeviceManager

_LOGGER = logging.getLogger("reolink_mcp")

SERVER_NAME = "reolink-mcp"

INSTRUCTIONS = """\
Control Reolink cameras, Home Hubs and NVRs over the local network.

Tools are exposed with progressive disclosure: use `search_tools` to find the
right tool by keyword, `get_tool_details` to read its input schema, then
`call_tool` to run it. Do not guess argument names.

Device addressing: every device tool takes a `host` argument. Use the IP
address or `host:port` of a device configured through the server environment
variables. Call `list_devices` first to see what is reachable and which channels
each hub or NVR exposes.

Recordings: on a standalone camera use channel 0 and pass the `file_name`
returned by `recording_search`. On a hub or NVR use the camera's channel number
and provide `start_time`/`end_time` ISO timestamps.

Everything is on demand. The server never polls and never holds an open
connection between calls.
"""


def _log_level() -> str:
    level = os.environ.get("REOLINK_MCP_LOG_LEVEL", "INFO").upper()
    return level if level in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL") else "INFO"


def _tool_mode() -> str:
    mode = os.environ.get("REOLINK_MCP_TOOL_MODE", "meta").strip().lower()
    return mode if mode in ("meta", "direct") else "meta"


def _http_bind() -> tuple[str, int]:
    """Resolve the bind address for the SSE / streamable-http transports.

    FastMCP defaults to 127.0.0.1, which is unreachable from outside a
    container when the port is published with ``docker run -p``. Default to
    0.0.0.0 so ``-p 8000:8000`` works; override with ``REOLINK_MCP_HOST`` /
    ``REOLINK_MCP_PORT``.
    """
    host = os.environ.get("REOLINK_MCP_HOST", "0.0.0.0").strip() or "0.0.0.0"
    raw_port = os.environ.get("REOLINK_MCP_PORT", "8000").strip()
    try:
        port = int(raw_port)
    except ValueError:
        port = 8000
    if not 1 <= port <= 65535:
        port = 8000
    return host, port


def _tls_files() -> dict[str, str]:
    """Resolve optional TLS material for the HTTP transports.

    Set both ``REOLINK_MCP_TLS_CERT`` (PEM certificate chain) and
    ``REOLINK_MCP_TLS_KEY`` (PEM private key) to serve HTTPS directly instead
    of terminating TLS at a reverse proxy. ``REOLINK_MCP_TLS_KEY_PASSWORD``
    is passed to the key loader when the key is encrypted.

    An incomplete pair is a hard error: silently serving plaintext when the
    operator asked for HTTPS would be worse than refusing to start.
    """
    cert = os.environ.get("REOLINK_MCP_TLS_CERT", "").strip()
    key = os.environ.get("REOLINK_MCP_TLS_KEY", "").strip()
    password = os.environ.get("REOLINK_MCP_TLS_KEY_PASSWORD", "").strip()
    if not cert and not key:
        return {}
    if not cert or not key:
        raise ValueError(
            "TLS configuration is incomplete: set both REOLINK_MCP_TLS_CERT "
            "(certificate chain) and REOLINK_MCP_TLS_KEY (private key) to serve "
            "HTTPS, or neither to serve plain HTTP."
        )
    for label, path in (("REOLINK_MCP_TLS_CERT", cert), ("REOLINK_MCP_TLS_KEY", key)):
        if not os.path.isfile(path):
            raise ValueError(f"{label} points at a missing file: {path}")
    tls: dict[str, str] = {"ssl_certfile": cert, "ssl_keyfile": key}
    if password:
        tls["ssl_keyfile_password"] = password
    return tls


def _run_http_transport(mcp: FastMCP, transport: str, host: str, port: int) -> None:
    """Serve ``sse`` or ``streamable-http``, optionally over TLS.

    FastMCP's own ``run()`` builds a plaintext uvicorn config with no SSL
    options, so the ASGI app is mounted here instead to allow TLS.
    """
    import anyio
    import uvicorn

    app = mcp.sse_app() if transport == "sse" else mcp.streamable_http_app()
    tls = _tls_files()
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level=_log_level().lower(),
        **tls,
    )
    anyio.run(uvicorn.Server(config).serve)


def _presented_api_key(headers, url) -> str | None:
    """Extract the API key an HTTP client presented, if any.

    Accepts ``Authorization: Bearer <key>`` (case-insensitive scheme) or
    ``X-API-Key: <key>``. A ``?api_key=`` query parameter is also honoured,
    which some MCP clients use because they cannot set custom headers.
    """

    auth = headers.get("authorization")
    if auth:
        parts = auth.strip().split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1].strip()
    header_key = headers.get("x-api-key")
    if header_key:
        return header_key.strip() or None
    query = getattr(url, "query", "") or ""
    if query:
        values = parse_qs(query).get("api_key") or []
        if values and values[0].strip():
            return values[0].strip()
    return None


def _apply_api_key_auth(mcp: FastMCP, config: Config, transport: str) -> None:
    """Wrap the mounted HTTP app so unauthenticated requests get 401.

    Only applied when an API key is configured. The check runs before any MCP
    handling, so a rejected request never reaches a tool. Key comparison is
    constant time (see :meth:`Config.authorize`).
    """

    if not config.requires_auth:
        return

    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.responses import JSONResponse

    original_app = mcp.sse_app if transport == "sse" else mcp.streamable_http_app

    def guarded_app(*args, **kwargs):
        app = original_app(*args, **kwargs)

        async def dispatch(request, call_next):
            presented = _presented_api_key(request.headers, request.url)
            if not config.authorize(presented):
                _LOGGER.warning(
                    "Rejected %s request to %s without a valid API key.",
                    transport,
                    request.url.path,
                )
                return JSONResponse(
                    {"error": "unauthorized", "detail": "A valid API key is required."},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
            return await call_next(request)

        return BaseHTTPMiddleware(app=app, dispatch=dispatch)

    if transport == "sse":
        mcp.sse_app = guarded_app  # type: ignore[method-assign]
    else:
        mcp.streamable_http_app = guarded_app  # type: ignore[method-assign]


def build_server(config: Config) -> FastMCP:
    """Create the FastMCP server with the requested tool exposure mode."""

    manager = DeviceManager(config)
    mode = _tool_mode()
    host, port = _http_bind()

    mcp: FastMCP = FastMCP(
        name=SERVER_NAME,
        instructions=INSTRUCTIONS,
        log_level=_log_level(),
        host=host,
        port=port,
    )

    @mcp.tool(
        name="list_devices",
        description=(
            "List every configured Reolink device with model, firmware, channel count and reachability."
        ),
    )
    async def list_devices() -> list[dict]:
        return await catalog._handle_list_devices(manager)

    @mcp.tool(
        name="server_status",
        description=(
            "Report server configuration and health: which hosts are configured, "
            "whether credentials are present, and which tool mode is active."
        ),
    )
    async def server_status() -> dict:
        return {
            "server": SERVER_NAME,
            "tool_mode": mode,
            "configured": config.configured,
            "missing_config": config.missing(),
            "hosts": [t.label for t in config.targets],
            "username": config.username or None,
            "password_set": bool(config.password),
            "default_stream": config.stream,
            "timeout_seconds": config.timeout,
            "bc_port": config.bc_port,
            "http_port": config.http_port,
            "api_key_required": config.requires_auth,
            "available_tool_count": len(catalog.TOOLS),
            "device_contact": "on-demand only (no polling, no push subscription)",
        }

    @mcp.tool(
        name="search_tools",
        description=(
            "Search the Reolink tool catalogue by keyword. Returns matching tool names, "
            "descriptions and categories. Pair with get_tool_details and call_tool."
        ),
    )
    async def search_tools(query: str) -> list[dict]:
        return await catalog._handle_search_tools(query)

    @mcp.tool(
        name="get_tool_details",
        description="Fetch the complete input schema for one tool by name.",
    )
    async def get_tool_details(name: str) -> dict:
        return await catalog._handle_get_tool_details(name)

    @mcp.tool(
        name="list_tool_categories",
        description="Browse tools grouped by category.",
    )
    async def list_tool_categories() -> list[dict]:
        return await catalog._handle_list_tool_categories()

    @mcp.tool(
        name="call_tool",
        description=(
            "Execute any Reolink device tool by name. First call search_tools to find the tool "
            "and get_tool_details to read its input schema, then call_tool with matching arguments."
        ),
    )
    async def call_tool(tool_name: str, arguments: dict[str, Any] | None = None) -> Any:
        return await catalog._handle_call_tool(manager, tool_name, arguments or {})

    if mode == "direct":
        _register_direct_tools(mcp, manager)

    return mcp


def _register_direct_tools(mcp: FastMCP, manager: DeviceManager) -> None:
    """Expose every catalogue tool directly (opt-in via REOLINK_MCP_TOOL_MODE=direct)."""

    for name, spec in catalog.TOOLS.items():
        if name in ("search_tools", "get_tool_details", "list_tool_categories", "call_tool"):
            continue
        handler = spec["handler"]
        description = spec["description"]

        def _make(handler=handler):
            async def _tool(**kwargs: Any) -> Any:
                return await handler(devmgr=manager, **kwargs)

            return _tool

        mcp.add_tool(
            _make(),
            name=name,
            description=description,
        )


def main() -> None:
    logging.basicConfig(
        level=_log_level(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )

    config = load_config()
    if not config.configured:
        missing = ", ".join(config.missing())
        print(
            f"[{SERVER_NAME}] Warning: incomplete configuration (missing: {missing}). "
            "Tools will report the configuration problem when called.",
            file=sys.stderr,
            flush=True,
        )

    mcp = build_server(config)
    transport = os.environ.get("REOLINK_MCP_TRANSPORT", "stdio").strip().lower()
    if transport in ("stdio", ""):
        mcp.run(transport="stdio")
    elif transport in ("sse", "streamable-http"):
        host, port = _http_bind()
        try:
            tls = _tls_files()
        except ValueError as exc:
            print(f"[{SERVER_NAME}] {exc}", file=sys.stderr, flush=True)
            raise SystemExit(2) from exc
        scheme = "https" if tls else "http"
        if config.requires_auth:
            auth_note = "API key auth enabled"
        else:
            auth_note = "no API key set, requests are NOT authenticated"
        print(
            f"[{SERVER_NAME}] Serving {transport} on {host}:{port} "
            f"({scheme}://{host}:{port}{'/sse' if transport == 'sse' else '/mcp'}"
            f"; {auth_note}"
            f"; {'TLS enabled' if tls else 'plaintext, terminate TLS at a proxy if exposed'}).",
            file=sys.stderr,
            flush=True,
        )
        _apply_api_key_auth(mcp, config, transport)
        _run_http_transport(mcp, transport, host, port)
    else:
        print(
            f"[{SERVER_NAME}] Unknown REOLINK_MCP_TRANSPORT {transport!r}; use stdio, sse or streamable-http.",
            file=sys.stderr,
            flush=True,
        )
        raise SystemExit(2)


if __name__ == "__main__":
    main()
