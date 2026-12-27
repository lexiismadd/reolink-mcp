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

from mcp.server.fastmcp import FastMCP

from . import catalog
from .config import Config, load_config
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


def build_server(config: Config) -> FastMCP:
    """Create the FastMCP server with the requested tool exposure mode."""

    manager = DeviceManager(config)
    mode = _tool_mode()

    mcp: FastMCP = FastMCP(
        name=SERVER_NAME,
        instructions=INSTRUCTIONS,
        log_level=_log_level(),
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
        mcp.run(transport=transport)
    else:
        print(
            f"[{SERVER_NAME}] Unknown REOLINK_MCP_TRANSPORT {transport!r}; use stdio, sse or streamable-http.",
            file=sys.stderr,
            flush=True,
        )
        raise SystemExit(2)


if __name__ == "__main__":
    main()
