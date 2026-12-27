# Reolink MCP Server

An MCP (Model Context Protocol) server for Reolink cameras, Home Hubs and NVRs,
built on [`reolink-aio`](https://pypi.org/project/reolink-aio/). It exposes
Reolink device controls — snapshots, PTZ, sirens, spotlights, recording search
and download, hub settings and more — to any MCP client such as Claude Desktop,
an IDE assistant, or the MCP Inspector.

All device access is strictly **on demand**: the server opens no sockets at
start-up, runs no timers and never subscribes to push events. A device is
contacted only while a tool call is in flight, and every session is closed
again afterwards.

## Why `reolink-aio`

The device layer is built on the
[`reolink-aio`](https://github.com/starkillerOG/reolink_aio) Python package
([PyPI](https://pypi.org/project/reolink-aio/)). It was chosen over writing a
raw Reolink API client because it:

- Speaks the Reolink Baichuan/HTTP API natively, including the quirks of
  Home Hubs, NVRs and battery cameras (channel routing, `bc_port`, battery
  channels) that a hand-rolled client gets wrong.
- Handles port/HTTPS discovery automatically when no explicit port is given.
- Exposes capability probes (`host.supported(channel, cap)`) so the server can
  report what a device actually supports rather than guessing.
- Is async (`asyncio`), matching the MCP server model and letting each tool
  call open and close its device session cleanly with `async with`.

This decision was made and reviewed in the project's task tracker — see the
"library choice" task discussion referenced from the parent implementation
task ([t_37b2f7e4 review handoff](#)) for the accepted design audit.

### Credits

`reolink-aio` is written and maintained by
[@starkillerOG](https://github.com/starkillerOG)
([starkillerOG/reolink_aio](https://github.com/starkillerOG/reolink_aio)),
based on the earlier work of [@fwestenberg](https://github.com/fwestenberg/reolink_dev)
and the Baichuan protocol work in
[neolink](https://github.com/QuantumEntangledAndy/neolink)
(@QuantumEntangledAndy, @thirtythreeforty). This project would not exist
without it — consider
[sponsoring the upstream library](https://github.com/sponsors/starkillerOG).

## Features

- On-demand connection only — no polling, no push subscription
- Progressive tool disclosure: the default `meta` mode exposes a handful of
  meta-tools (`search_tools`, `get_tool_details`, `call_tool`,
  `list_tool_categories`) so the client's context window stays small
- `direct` mode to expose all ~35 tools directly if your client prefers that
- Support for Home Hubs, NVRs and standalone cameras in one configuration
- Recording search and download (NVR/hub by time window, standalone cameras
  by file name)
- PTZ, presets, guard, auto-tracking, IR/white-LED/spotlight, siren, motion
  detection, privacy mask, image settings, notifications, NTP, firmware

## Installation

### From Docker (recommended)

```bash
docker pull ghcr.io/lexiismadd/reolink-mcp:latest
```

### From source

Requires Python 3.11+.

```bash
git clone https://github.com/lexiismadd/reolink-mcp
cd reolink-mcp
pip install .
reolink-mcp          # console script
# or: python -m reolink_mcp.server
```

## Running the server

### 1. Single camera over stdio (typical for Claude Desktop / IDEs)

```bash
docker run --rm -i \
  -e REOLINK_USERNAME=admin \
  -e REOLINK_PASSWORD='your_password' \
  -e REOLINK_HOST=192.168.1.10 \
  ghcr.io/lexiismadd/reolink-mcp:latest
```

Or installed locally:

```bash
REOLINK_USERNAME=admin REOLINK_PASSWORD='your_password' \
REOLINK_HOST=192.168.1.10 reolink-mcp
```

### 2. Multiple devices

`REOLINK_HOSTS` / `REOLINK_IPS` accept three formats — pick whichever suits you:

**Single IP** (simplest; `REOLINK_HOST` and `REOLINK_IPS` behave the same):

```bash
-e REOLINK_HOSTS=192.168.1.10
```

**JSON array** (recommended when entries carry per-host ports):

```bash
-e REOLINK_HOSTS='["192.168.1.10", "192.168.1.11:8000"]'
```

**Comma-separated list** (semicolons and whitespace also work):

```bash
-e REOLINK_HOSTS='192.168.1.10,192.168.1.11,192.168.1.12:443'
```

Ports per host can be given inline (`192.168.1.12:443`), positionally via
`REOLINK_PORTS` (or `REOLINK_PORT` for the first host), or left off entirely —
`reolink-aio` will discover the port and HTTPS automatically.

### 3. Non-stdio transports (SSE / HTTP)

For clients that connect over the network instead of spawning a process:

```bash
docker run --rm -p 8000:8000 \
  -e REOLINK_USERNAME=admin \
  -e REOLINK_PASSWORD='your_password' \
  -e REOLINK_HOST=192.168.1.10 \
  -e REOLINK_MCP_TRANSPORT=streamable-http \
  ghcr.io/lexiismadd/reolink-mcp:latest
```

`REOLINK_MCP_TRANSPORT` accepts `stdio` (default), `sse` or
`streamable-http`. With `sse`/`streamable-http` the server listens on
`0.0.0.0:8000` inside the container, so publish the port with `-p` and point
your client at `http://<host>:8000/mcp`.

| Transport | Endpoint path | Notes |
|---|---|---|
| `stdio` | — | Default. The client starts the process and speaks MCP over stdin/stdout. |
| `streamable-http` | `/mcp` | Single endpoint, HTTP POST, with SSE-framed responses. Recommended for remote clients. |
| `sse` | `/sse` | Legacy two-endpoint transport: `/sse` for the event stream, `/messages/` to post. `/mcp` is **not** served in this mode. |

To change the port or restrict the bind address:

```bash
docker run --rm -p 9000:9000 \
  -e REOLINK_MCP_TRANSPORT=streamable-http \
  -e REOLINK_MCP_PORT=9000 \
  -e REOLINK_MCP_HOST=0.0.0.0 \
  ...
```

Set `REOLINK_MCP_HOST=127.0.0.1` to keep the server on loopback only (it will
then not be reachable through a published Docker port).

> The HTTP transports have no authentication of their own. See
> [Security](#security) before exposing them beyond your own machine.

### 4. Serving HTTPS directly (native TLS)

The server can terminate TLS itself instead of relying on a reverse proxy.
Point it at a PEM certificate chain and private key:

```bash
docker run --rm -p 8443:8443 \
  -v /path/to/cert.pem:/certs/cert.pem:ro \
  -v /path/to/key.pem:/certs/key.pem:ro \
  -e REOLINK_USERNAME=admin \
  -e REOLINK_PASSWORD='your_password' \
  -e REOLINK_HOST=192.168.1.10 \
  -e REOLINK_MCP_TRANSPORT=streamable-http \
  -e REOLINK_MCP_PORT=8443 \
  -e REOLINK_MCP_TLS_CERT=/certs/cert.pem \
  -e REOLINK_MCP_TLS_KEY=/certs/key.pem \
  ghcr.io/lexiismadd/reolink-mcp:latest
```

The endpoint is then `https://<host>:8443/mcp` (or `/sse` in `sse` mode).

Rules and notes:

- Both `REOLINK_MCP_TLS_CERT` and `REOLINK_MCP_TLS_KEY` must be set. An
  incomplete pair is a hard error — the server refuses to start rather than
  silently falling back to plaintext.
- A missing certificate or key file is also a hard error.
- `REOLINK_MCP_TLS_KEY_PASSWORD` is passed to the key loader when the private
  key is encrypted.
- The container runs as the unprivileged `reolink` user, so the mounted key
  must be readable by that user (`chmod 644` for a bind-mounted file, or copy
  it into the image).
- The certificate's CN/SAN must match the hostname your client connects to.
- Terminating TLS at a reverse proxy (Caddy, nginx, Traefik) is the other
  option; the container speaks plain HTTP in that case, which is the default.

### Using an env file

Never bake credentials into an image or shell history. Use `--env-file`:

```bash
# .env
REOLINK_USERNAME=admin
REOLINK_PASSWORD=your_password
REOLINK_HOSTS=192.168.1.10,192.168.1.11

docker run --rm -i --env-file .env ghcr.io/lexiismadd/reolink-mcp:latest
```

## Environment variable reference

| Variable | Description | Default |
|---|---|---|
| `REOLINK_USERNAME` | Device account name (usually `admin`; `REOLINK_USER` also accepted) | required |
| `REOLINK_PASSWORD` | Device account password | required |
| `REOLINK_HOST` | Single device address, `host` or `host:port` | required (or `REOLINK_HOSTS`) |
| `REOLINK_HOSTS` / `REOLINK_IPS` | One or more addresses: single IP, JSON array, or comma/semicolon/whitespace-separated list; each entry may carry `:port` | — |
| `REOLINK_PORT` / `REOLINK_PORTS` | A single default port, or a list applied positionally to the host list | auto-discovered |
| `REOLINK_HTTP_PORT` | HTTP/web-API port (conventionally 80); last-resort default for hosts with no explicit port | — |
| `REOLINK_BC_PORT` | Baichuan port for battery cameras reached via a hub | `9000` |
| `REOLINK_HTTPS` | `1`/`true` to force HTTPS, `0`/`false` to force HTTP | auto |
| `REOLINK_TIMEOUT` | Per-request HTTP timeout, seconds | `30` |
| `REOLINK_STREAM` | Default stream profile, `main` or `sub` | `sub` |
| `REOLINK_MCP_TOOL_MODE` | `meta` (progressive disclosure) or `direct` (all tools listed) | `meta` |
| `REOLINK_MCP_TRANSPORT` | `stdio`, `sse` or `streamable-http` | `stdio` |
| `REOLINK_MCP_LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` | `INFO` |
| `REOLINK_MCP_HOST` | Bind address for `sse` / `streamable-http` transports | `0.0.0.0` |
| `REOLINK_MCP_PORT` | Bind port for `sse` / `streamable-http` transports | `8000` |
| `REOLINK_MCP_TLS_CERT` | PEM certificate chain; enables native HTTPS for the HTTP transports | — |
| `REOLINK_MCP_TLS_KEY` | PEM private key matching the certificate | — |
| `REOLINK_MCP_TLS_KEY_PASSWORD` | Passphrase for an encrypted private key | — |

### Worked examples

```bash
# One camera, default port discovery
REOLINK_HOST=192.168.1.10

# Two cameras, port discovery on both (no explicit port)
REOLINK_HOSTS='192.168.1.10,192.168.1.11'

# Two cameras, port pinned on the first (positional ports)
REOLINK_HOSTS='192.168.1.10,192.168.1.11' REOLINK_PORTS='80,8000'

# Hub plus one camera with a custom web-API port, JSON array
REOLINK_HOSTS='["192.168.1.10", "192.168.1.11:8000"]'

# One camera, HTTP port as the fallback default
REOLINK_HOSTS='192.168.1.10' REOLINK_HTTP_PORT=80
```

Precedence for a host's port, most specific first: inline `host:port` →
`REOLINK_PORTS`/`REOLINK_PORT` (positionally) → `REOLINK_HTTP_PORT` →
auto-discovery.

## Tools

Meta-tools (always available): `search_tools`, `get_tool_details`,
`call_tool`, `list_tool_categories`, plus `list_devices` and `server_status`.

Device tool categories (discoverable via `search_tools`):

- **Discovery & status** — `device_info`, `storage_status`, `channel_status`,
  `device_system_info`, `device_onvif_info`
- **Live view** — `view_camera_live`, `camera_snapshot`, `camera_stream_url`
- **PTZ** — `camera_ptz_control`, `camera_ptz_presets`, `camera_ptz_guard`,
  `camera_auto_tracking`
- **Lights & audio** — `camera_ir_lights`, `camera_whiteled`,
  `camera_spotlight`, `camera_siren`
- **Control** — `control_camera`, `camera_motion_detection`,
  `camera_recording`, `camera_privacy_mask`, `camera_image_settings`
- **Detection** — `camera_ai_state`, `camera_ai_sensitivity`,
  `camera_motion_sensitivity`, `camera_notifications`
- **Recordings** — `pull_recordings`, `recording_search`, `recording_download`
- **Hub & system** — `control_hub`, `hub_settings`, `device_control`,
  `device_time_ntp`, `device_firmware`

Set `REOLINK_MCP_TOOL_MODE=direct` to expose all device tools directly in
`tools/list` instead of behind the meta-tools.

## Example usage

### With the MCP Inspector

The Inspector is the fastest way to try the server:

```bash
npx @modelcontextprotocol/inspector \
  docker run --rm -i \
  -e REOLINK_USERNAME=admin \
  -e REOLINK_PASSWORD='your_password' \
  -e REOLINK_HOST=192.168.1.10 \
  ghcr.io/lexiismadd/reolink-mcp:latest
```

Then in the Inspector UI: **Connect → Tools → list_devices**.

#### Inspector over HTTP

To try the HTTP transport instead, start the server on a published port and
point the Inspector at the URL:

```bash
# Terminal 1 — run the server
docker run --rm -p 8000:8000 \
  -e REOLINK_USERNAME=admin \
  -e REOLINK_PASSWORD='your_password' \
  -e REOLINK_HOST=192.168.1.10 \
  -e REOLINK_MCP_TRANSPORT=streamable-http \
  ghcr.io/lexiismadd/reolink-mcp:latest

# Terminal 2 — connect over HTTP
npx @modelcontextprotocol/inspector --transport http --server-url http://127.0.0.1:8000/mcp
```

### With Claude Desktop

Add to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "reolink": {
      "command": "docker",
      "args": [
        "run", "--rm", "-i",
        "-e", "REOLINK_USERNAME=admin",
        "-e", "REOLINK_PASSWORD=your_password",
        "-e", "REOLINK_HOSTS=192.168.1.10,192.168.1.11",
        "ghcr.io/lexiismadd/reolink-mcp:latest"
      ]
    }
  }
}
```

Or, over HTTP, using the URL form (no `command`/`args`):

```json
{
  "mcpServers": {
    "reolink": {
      "type": "http",
      "url": "http://127.0.0.1:8000/mcp"
    }
  }
}
```

### Meta mode (default) — progressive discovery

A typical client conversation, one JSON-RPC message per step:

```jsonc
// 1. Find relevant tools
{"method": "tools/call", "params": {"name": "search_tools",
 "arguments": {"query": "recording"}}}
// → [{ "name": "recording_search", ... }, { "name": "pull_recordings", ... }]

// 2. Read the exact input schema
{"method": "tools/call", "params": {"name": "get_tool_details",
 "arguments": {"name": "pull_recordings"}}}

// 3. Execute
{"method": "tools/call", "params": {"name": "call_tool", "arguments": {
  "tool_name": "pull_recordings",
  "arguments": {"host": "192.168.1.10", "channel": 0,
                "since": "2026-12-27T09:00:00", "until": "2026-12-27T10:00:00",
                "output_dir": "/tmp/clips"}}}}
// → { "ok": true, "file": "/tmp/clips/reolink_192.168.1.10_ch0.ts", "bytes": 482113 }
```

### Direct mode — calling a tool outright

With `REOLINK_MCP_TOOL_MODE=direct` every tool is listed, so a snapshot is a
single call:

```jsonc
{"method": "tools/call", "params": {"name": "camera_snapshot",
 "arguments": {"host": "192.168.1.10", "channel": 0}}}
// → { "mime": "image/jpeg", "data_b64": "...", "size_bytes": 84512 }
```

For scripted smoke-testing without a real device, `scripts/e2e_tools_check.py`
boots the real server and verifies the tool surface plus graceful errors
against unreachable hosts:

```bash
python scripts/e2e_tools_check.py   # prints "E2E PASS"
```

## Security

- **Passwords live only in the environment.** They are never logged, cached on
  disk, or baked into the image. Pass them at `docker run` time via `-e` or,
  preferably, `--env-file .env`, and keep that file out of version control
  (`.env` is already git-ignored).
- **Unprivileged container.** The Docker image runs as a dedicated non-root
  `reolink` user.
- **Local network only.** Reolink's local API should never be exposed to the
  internet. Run the server on a trusted LAN segment; for the `sse` /
  `streamable-http` transports, publish the port only to networks that need it.
  The HTTP transports carry **no authentication** — anyone who can reach the
  published port can drive your cameras. Bind with
  `REOLINK_MCP_HOST=127.0.0.1` or firewall the port; do not port-forward it.
- **Tool mode and blast radius.** The default `meta` mode means the client
  model sees a small search/dispatch surface and must look up each tool's
  schema before acting — helpful against both context bloat and accidental
  destructive calls. Destructive actions (`device_control` reboot, firmware
  update, siren) still require an explicit tool call, so gate your client's
  approvals accordingly.
- If you need finer-grained access, create a dedicated Reolink **user account**
  for the MCP server rather than sharing the admin credential.

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `Tools will report the configuration problem` warning at start-up | One of `REOLINK_USERNAME`, `REOLINK_PASSWORD`, `REOLINK_HOST(S)` is missing or empty. Call the `server_status` tool — it lists exactly which variables are missing. |
| `Could not reach <host>` on every tool call | Wrong IP, device powered off, or server not on the same network/VLAN. Ping the camera from the same host running the container. Inside Docker, remember the container's network must reach the device (use `--network host` if in doubt). |
| `Invalid credentials for <host>` | Wrong username/password. Reolink passwords are case-sensitive; check for quoting issues in the shell (`'your_password'` with special characters). |
| Connection times out intermittently | Raise `REOLINK_TIMEOUT` (default 30 s). Wi-Fi/battery cameras that are asleep take longer to answer — see `channel_status` for sleeping channels. |
| Port/HTTPS auto-discovery picks the wrong scheme | Set `REOLINK_HTTPS=true` (or `false`) explicitly, and/or pin the port with `host:port` in `REOLINK_HOSTS`. |
| Battery camera channels unreachable through a hub | Check `REOLINK_BC_PORT` matches your hub's Baichuan port (default 9000). |
| No recordings found on an NVR | Confirm the channel number (`list_devices` / `channel_status`) and widen the search window. NVR downloads require `start_time`/`end_time` ISO timestamps — run `recording_search` first to see what exists. |
| `Unknown tool` from `call_tool` | Tool names are exact — use `search_tools` to get the right spelling, `get_tool_details` for the schema. |
| Client shows too many tools / context bloat | Stay on the default `meta` mode instead of `REOLINK_MCP_TOOL_MODE=direct`. |
| HTTP client can't connect to a published port | The container binds `0.0.0.0:8000` by default — check you published it (`-p 8000:8000`) and used the right path: `/mcp` for `streamable-http`, `/sse` for `sse`. If you set `REOLINK_MCP_HOST=127.0.0.1`, the port is unreachable from outside the container by design; switch back to `0.0.0.0` or use `--network host`. |
| Logs go where? | Everything is logged to stderr; stdout is reserved for the stdio transport. Set `REOLINK_MCP_LOG_LEVEL=DEBUG` for connection detail. |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the development workflow, test
layout and how CI builds the GHCR image.

## Licence

MIT — see `pyproject.toml`.
