"""Entry point for the Reolink MCP server package.

This file makes the reolink_mcp package a runnable module.
Run with: `python -m reolink_mcp.server`
"""

from .server import main

if __name__ == "__main__":
    main()
