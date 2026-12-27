# Reolink MCP Server

An MCP (Model Context Protocol) server for Reolink devices (cameras, Home Hubs, NVRs) built with `reolink-aio`.

Supports progressive tool disclosure to keep context windows clean.

## Features

- On-demand connection (no polling/push)
- Progressive tool discovery via meta-tools
- Support for Home Hub, NVR, and standalone cameras
- Video recording search and download
- PTZ and camera control (siren, spotlight, etc.)

## Installation

### Local
```bash
pip install .
```

### Docker
```bash
docker pull ghcr.io/lexiismadd/reolink-mcp:latest
docker run -e REOLINK_USERNAME=admin -e REOLINK_PASSWORD=your_password -e REOLINK_HOST=192.168.1.10 ghcr.io/lexiismadd/reolink-mcp:latest
```

## Environment Variables

| Variable | Description | Default |
|---|---|---|
| `REOLINK_USERNAME` | Device username | Required |
| `REOLINK_PASSWORD` | Device password | Required |
| `REOLINK_HOST` | IP or `host:port` | Required |
| `REOLINK_HOSTS` / `REOLINK_IPS` | Single IP, JSON array, or comma-separated list | |
| `REOLINK_PORT` | Default port for all hosts | |
| `REOLINK_HTTP_PORT` | HTTP/web-API port; fallback default when no explicit port is given | |
| `REOLINK_BC_PORT` | Baichuan port | 9000 |
| `REOLINK_STREAM` | Default stream (`main` or `sub`) | `sub` |
| `REOLINK_MCP_TOOL_MODE` | `meta` or `direct` | `meta` |
| `REOLINK_MCP_TRANSPORT` | `stdio`, `sse`, or `streamable-http` | `stdio` |
