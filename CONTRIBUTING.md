# Contributing to reolink-mcp

## Development setup

```bash
git clone https://github.com/lexiismadd/reolink-mcp
cd reolink-mcp
python -m venv .venv
source .venv/bin/activate
pip install -e . pytest pytest-asyncio
```

## Project layout

```
src/reolink_mcp/
├── __init__.py       # package marker, allows `python -m reolink_mcp.server`
├── config.py         # env-var parsing: load_config(), Config dataclass
├── devices.py        # DeviceManager — on-demand Host lifecycle, DeviceContext
├── catalog.py        # tool registry (_register, TOOLS dict, all handlers)
└── server.py         # FastMCP server, main() entry point
tests/
├── test_all.py       # config parsing, registry, server build, connection lifecycle
└── test_new_tools.py # handler-level tests with fixtures for hub, AI, recordings
scripts/
└── e2e_tools_check.py  # boots the real server, lists tools, calls against unreachable hosts
```

## Running tests

```bash
pytest -q      # 37 tests, < 2 s
```

Tests use mocked or entirely offline fixtures — no real device needed.

## Code conventions

- Python 3.11+, `asyncio`, strict `slots=True` on dataclasses.
- Every `async with devmgr.session(host)` block opens and closes a device
  connection — never hold references to `Host` outside a `with`.
- Tool handlers live in `catalog.py` and are registered via `_register()`.
  New tools add ~50 lines: one handler function, one `_register()` call.
- All new env vars go through `config.py` with a fallback and a test.

## CI / Docker

The GitHub Actions workflow at `.github/workflows/docker-publish.yml`:

1. Runs `pytest -q` on every push/PR to `main`.
2. On push to `main`: builds a multi-arch (`linux/amd64`, `linux/arm64`)
   Docker image and pushes it to `ghcr.io/lexiismadd/reolink-mcp` with
   `latest` and commit-sha tags.

To build locally:

```bash
docker build -t reolink-mcp:local .
```

## Environment variables for local testing

```bash
export REOLINK_USERNAME=admin
export REOLINK_PASSWORD=your_password
export REOLINK_HOSTS=192.168.1.10,192.168.1.11
export REOLINK_MCP_TOOL_MODE=direct
reolink-mcp
```

Or the e2e script sets its own env:

```bash
python scripts/e2e_tools_check.py
```