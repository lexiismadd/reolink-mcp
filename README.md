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

## Tools

Discovery & status: `list_devices`, `device_info`, `storage_status`, `channel_status`, `device_system_info`, `device_onvif_info`.

Live view: `view_camera_live` (snapshot or stream URL), `camera_snapshot`, `camera_stream_url`.

Camera control: `control_camera` (ptz/ir/whiteled/siren/motion/recording/privacy dispatcher), `camera_ptz_control`, `camera_ptz_presets`, `camera_ptz_guard`, `camera_auto_tracking`, `camera_ir_lights`, `camera_whiteled`, `camera_spotlight`, `camera_siren`, `camera_image_settings`, `camera_privacy_mask`.

Detection: `camera_motion_detection`, `camera_motion_sensitivity`, `camera_ai_state`, `camera_ai_sensitivity`, `camera_notifications` (push/email/ftp/buzzer/audio_alarm).

Hub & system: `control_hub` (reboot/hub_audio/ntp_sync dispatcher), `hub_settings` (hub audio volumes/tones), `device_control` (reboot), `device_time_ntp`, `device_firmware`.

Recordings: `pull_recordings` (download to local file), `recording_search`, `recording_download` (NVR/hub via time window; standalone cameras via `file_name` or auto-search).

Meta-tools (progressive disclosure, default mode): `search_tools`, `get_tool_details`, `call_tool`, `list_tool_categories`. Set `REOLINK_MCP_TOOL_MODE=direct` to expose all tools directly.

All tools run strictly on demand — the server never polls devices.

