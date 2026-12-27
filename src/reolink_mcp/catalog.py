"""Tool definitions, dispatch and keyword-search catalogue for the Reolink MCP server.

Tools are registered as ``(name, schema, handler)`` tuples in the ``TOOLS``
dictionary. The handler receives keyword arguments already validated against
the schema.

The default operational mode (``REOLINK_MCP_TOOL_MODE=meta``) keeps only a small
set of meta-tools in ``tools/list`` (the *catalog* layer); all real tools are
discovered via :func:`search_tools`, inspected via :func:`get_tool_details` and
executed via :func:`call_tool`.  Clients that prefer the full set directly can
set ``REOLINK_MCP_TOOL_MODE=direct``.
"""

from __future__ import annotations

import base64
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from reolink_aio.typings import VOD_file, VOD_search_status

from .config import Config
from .devices import DeviceManager, DeviceError, describe_error

_LOGGER = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Type aliases
# ---------------------------------------------------------------------------
Handler = Any  # async callable

# =========================================================================
# Helpers shared by several tools
# =========================================================================

_UTC = timezone.utc


def _ensure_stream(stream: str | None, default: str = "sub") -> str:
    return (stream or default).lower()


def _parse_time_window(
    since: str | None = None,
    until: str | None = None,
    minutes: int | None = None,
    hours: int | None = None,
    days: int | None = None,
) -> tuple[datetime, datetime]:
    end = datetime.now(_UTC)
    if until:
        end = datetime.fromisoformat(until)
        if end.tzinfo is None:
            end = end.replace(tzinfo=_UTC)
    if since:
        start = datetime.fromisoformat(since)
        if start.tzinfo is None:
            start = start.replace(tzinfo=_UTC)
    else:
        delta = timedelta(hours=1)
        if days:
            delta = timedelta(days=days)
        elif hours:
            delta = timedelta(hours=hours)
        elif minutes:
            delta = timedelta(minutes=minutes)
        start = end - delta
    if start >= end:
        end = start + timedelta(hours=1)
    return start, end


def _to_compact(time: datetime) -> str:
    """Format a datetime as 'YYYYmmddHHMMSS' for Reolink NVR download."""
    return time.strftime("%Y%m%d%H%M%S")


def _vod_file_dict(vod: VOD_file) -> dict[str, Any]:
    return {
        "file_name": vod.file_name,
        "start_time": vod.start_time.isoformat() if hasattr(vod, "start_time") and vod.start_time else None,
        "end_time": vod.end_time.isoformat() if hasattr(vod, "end_time") and vod.end_time else None,
        "duration_seconds": int(vod.duration.total_seconds()) if hasattr(vod, "duration") and vod.duration else None,
        "size_bytes": int(vod.size) if hasattr(vod, "size") and vod.size else 0,
        "type": getattr(vod, "type", "unknown") or "unknown",
    }


# =========================================================================
# Tool registry
# =========================================================================

TOOLS: dict[str, dict[str, Any]] = {}


def _register(
    name: str,
    description: str,
    input_schema: dict[str, Any],
    handler: Handler,
    category: str = "uncategorised",
):
    TOOLS[name] = {
        "name": name,
        "description": description,
        "inputSchema": input_schema,
        "handler": handler,
        "category": category,
    }


# ---------------------------------------------------------------------------
# Discovery & device info
# ---------------------------------------------------------------------------

async def _handle_list_devices(devmgr: DeviceManager, **_: Any) -> list[dict]:
    devices = await devmgr.list_devices()
    return [d.to_dict() for d in devices]


_register(
    "list_devices",
    "Discover and describe every configured Reolink device. Returns model, "
    "firmware version, channel count, MAC address and UID for each host.",
    {"type": "object", "properties": {}, "required": []},
    _handle_list_devices,
    category="discovery",
)


async def _handle_device_info(devmgr: DeviceManager, host: str, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        from .devices import _INTERESTING_CAPABILITIES
        info = {
            "host": host,
            "is_nvr": bool(h.is_nvr) if hasattr(h, "is_nvr") else None,
            "is_hub": bool(h.is_hub) if hasattr(h, "is_hub") else None,
            "model": h.model if hasattr(h, "model") else None,
            "name": h.nvr_name if hasattr(h, "nvr_name") else None,
            "mac_address": h.mac_address if hasattr(h, "mac_address") else None,
            "uid": h.uid if hasattr(h, "uid") else None,
            "sw_version": h.sw_version if hasattr(h, "sw_version") else None,
            "firmware_update_required": bool(h.sw_version_update_required) if hasattr(h, "sw_version_update_required") else None,
            "channels": sorted({int(c) for c in h.channels}) if hasattr(h, "channels") else [],
            "port": h.port if hasattr(h, "port") else None,
            "use_https": bool(h.use_https) if hasattr(h, "use_https") and h.use_https is not None else None,
        }
        caps = []
        for cap in _INTERESTING_CAPABILITIES:
            for ch in [None] + info["channels"]:
                try:
                    if h.supported(ch, cap):
                        caps.append(cap)
                        break
                except Exception:
                    continue
        info["capabilities"] = caps
        return info


_register(
    "device_info",
    "Detailed information about one device: model, firmware, capabilities, port, and channel list.",
    {"type": "object", "properties": {"host": {"type": "string", "description": "Device IP or host:port"}}, "required": ["host"]},
    _handle_device_info,
    category="discovery",
)


async def _handle_storage_status(devmgr: DeviceManager, host: str, **_: Any) -> list[dict]:
    async with devmgr.session(host) as h:
        results: list[dict] = []
        info_list = h.hdd_info if hasattr(h, "hdd_info") else []
        for idx in (h.hdd_list if hasattr(h, "hdd_list") and callable(h.hdd_list) else range(len(info_list))):
            if idx >= len(info_list):
                continue
            entry = info_list[idx]
            results.append({
                "index": int(idx),
                "type": h.hdd_type(idx) if hasattr(h, "hdd_type") else "unknown",
                "available": h.hdd_available(idx) if hasattr(h, "hdd_available") else False,
                "capacity_bytes": entry.get("capacity", 0),
                "used_bytes": entry.get("size", 0),
                "usage_pct": h.hdd_storage(idx) if hasattr(h, "hdd_storage") else 0,
            })
        return results


_register(
    "storage_status",
    "HDD or SD card storage information for a device (capacity, usage %, type).",
    {"type": "object", "properties": {"host": {"type": "string"}}, "required": ["host"]},
    _handle_storage_status,
    category="discovery",
)


async def _handle_channel_status(devmgr: DeviceManager, host: str, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        channels = sorted({int(c) for c in h.channels}) if hasattr(h, "channels") else []
        results: list[dict] = []
        for ch in channels:
            online = h.camera_online(ch) if hasattr(h, "camera_online") else None
            sleeping = h.sleeping(ch) if hasattr(h, "sleeping") else None
            results.append({
                "channel": ch,
                "online": bool(online) if online is not None else None,
                "sleeping": bool(sleeping) if sleeping is not None else None,
            })
        return {"host": host, "channels": results}


_register(
    "channel_status",
    "Check online/sleeping status of every channel on a hub, NVR, or multi-channel camera.",
    {"type": "object", "properties": {"host": {"type": "string"}}, "required": ["host"]},
    _handle_channel_status,
    category="discovery",
)


# ---------------------------------------------------------------------------
# Live view
# ---------------------------------------------------------------------------

async def _handle_snapshot(devmgr: DeviceManager, host: str, channel: int = 0, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        data = await h.get_snapshot(channel)
        if data is None:
            raise DeviceError(f"No snapshot data returned for {host}/ch{channel}.")
        encoded = base64.b64encode(data).decode("ascii")
        return {"mime": "image/jpeg", "data_b64": encoded, "size_bytes": len(data)}


_register(
    "camera_snapshot",
    "Take a JPEG snapshot from a camera channel. Returns the image as base64.",
    {
        "type": "object",
        "properties": {
            "host": {"type": "string"},
            "channel": {"type": "integer", "default": 0},
        },
        "required": ["host"],
    },
    _handle_snapshot,
    category="live_view",
)


async def _handle_stream_url(devmgr: DeviceManager, host: str, channel: int = 0, stream: str | None = None, kind: str = "rtsp", **_: Any) -> dict:
    async with devmgr.session(host) as h:
        st = _ensure_stream(stream, devmgr.config.stream)
        if kind == "rtmp":
            url = await h.get_rtmp_stream_source(channel, stream=st)
        elif kind == "flv":
            url = await h.get_flv_stream_source(channel, stream=st)
        else:
            url = await h.get_rtsp_stream_source(channel, stream=st)
        if url is None:
            raise DeviceError(f"No {kind} stream URL available for {host}/ch{channel}.")
        return {"url": url, "kind": kind, "host": host, "channel": channel, "stream": st}


_register(
    "camera_stream_url",
    "Get an RTSP, RTMP or FLV stream URL for live viewing with ffplay/VLC.",
    {
        "type": "object",
        "properties": {
            "host": {"type": "string"},
            "channel": {"type": "integer", "default": 0},
            "stream": {"type": "string", "enum": ["main", "sub"], "description": "Stream profile (default: env REOLINK_STREAM)"},
            "kind": {"type": "string", "enum": ["rtsp", "rtmp", "flv"], "default": "rtsp"},
        },
        "required": ["host"],
    },
    _handle_stream_url,
    category="live_view",
)


# ---------------------------------------------------------------------------
# PTZ
# ---------------------------------------------------------------------------

async def _handle_ptz_command(devmgr: DeviceManager, host: str, command: str, channel: int = 0, preset: int | str | None = None, speed: int | None = None, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        await h.set_ptz_command(channel, command=command, preset=preset, speed=speed)
        return {"ok": True, "host": host, "channel": channel, "command": command, "preset": preset}


_register(
    "camera_ptz_control",
    "Move a PTZ camera or recall a preset. Commands: up, down, left, right, "
    "upleft, upright, downleft, downright, zoominc, zoomdec, focusinc, focusdec,"
    " stop. Use preset=int to recall a stored preset.",
    {
        "type": "object",
        "properties": {
            "host": {"type": "string"},
            "channel": {"type": "integer", "default": 0},
            "command": {"type": "string", "description": "PTZ direction or action"},
            "preset": {"description": "Preset id (int) to recall"},
            "speed": {"type": "integer", "description": "Movement speed 1-100"},
        },
        "required": ["host", "command"],
    },
    _handle_ptz_command,
    category="ptz",
)


async def _handle_ptz_presets(devmgr: DeviceManager, host: str, channel: int = 0, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        presets = h.ptz_presets(channel)
        return {"host": host, "channel": channel, "presets": presets}


_register(
    "camera_ptz_presets",
    "List PTZ presets on a camera channel.",
    {"type": "object", "properties": {"host": {"type": "string"}, "channel": {"type": "integer", "default": 0}}, "required": ["host"]},
    _handle_ptz_presets,
    category="ptz",
)


async def _handle_ptz_guard(devmgr: DeviceManager, host: str, channel: int = 0, enable: bool | None = None, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        state = {
            "guard_enabled": bool(h.ptz_guard_enabled(channel)) if hasattr(h, "ptz_guard_enabled") else None,
            "return_time_s": h.ptz_guard_time(channel) if hasattr(h, "ptz_guard_time") else None,
        }
        if enable is not None:
            await h.set_ptz_guard(channel, enable=enable) if hasattr(h, "set_ptz_guard") else None
            state["ok"] = True
            state["action"] = "enabled" if enable else "disabled"
        return state


_register(
    "camera_ptz_guard",
    "Read or set PTZ guard (auto-return) state.",
    {"type": "object", "properties": {"host": {"type": "string"}, "channel": {"type": "integer", "default": 0}, "enable": {"type": "boolean"}}, "required": ["host"]},
    _handle_ptz_guard,
    category="ptz",
)


async def _handle_auto_tracking(devmgr: DeviceManager, host: str, channel: int = 0, enable: bool | None = None, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        if enable is None:
            return {
                "host": host, "channel": channel,
                "auto_track_enabled": bool(h.auto_track_enabled(channel)) if hasattr(h, "auto_track_enabled") else None,
                "disappear_time": h.auto_track_disappear_time(channel) if hasattr(h, "auto_track_disappear_time") else None,
                "stop_time": h.auto_track_stop_time(channel) if hasattr(h, "auto_track_stop_time") else None,
            }
        await h.set_auto_tracking(channel, enable=enable) if hasattr(h, "set_auto_tracking") else None
        return {"ok": True, "host": host, "channel": channel, "auto_track_enabled": enable}


_register(
    "camera_auto_tracking",
    "Read or configure auto-tracking on a PTZ camera that supports it.",
    {"type": "object", "properties": {"host": {"type": "string"}, "channel": {"type": "integer", "default": 0}, "enable": {"type": "boolean"}}, "required": ["host"]},
    _handle_auto_tracking,
    category="ptz",
)


# ---------------------------------------------------------------------------
# Lights & audio
# ---------------------------------------------------------------------------

async def _handle_ir_lights(devmgr: DeviceManager, host: str, channel: int = 0, enable: bool | None = None, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        if enable is None:
            state = h.ir_enabled(channel) if hasattr(h, "ir_enabled") else None
            return {"host": host, "channel": channel, "ir_enabled": bool(state) if state is not None else None}
        await h.set_ir_lights(channel, enable)
        return {"ok": True, "host": host, "channel": channel, "ir_enabled": enable}


_register(
    "camera_ir_lights",
    "Read or set infrared LED state on a camera channel.",
    {"type": "object", "properties": {"host": {"type": "string"}, "channel": {"type": "integer", "default": 0}, "enable": {"type": "boolean", "description": "Omit to read current state"}}, "required": ["host"]},
    _handle_ir_lights,
    category="lights_audio",
)


async def _handle_whiteled(devmgr: DeviceManager, host: str, channel: int = 0, enable: bool | None = None, brightness: int | None = None, mode: int | str | None = None, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        if enable is None and brightness is None and mode is None:
            return {
                "host": host, "channel": channel,
                "whiteled_state": bool(h.whiteled_state(channel)) if hasattr(h, "whiteled_state") else None,
                "whiteled_brightness": h.whiteled_brightness(channel) if hasattr(h, "whiteled_brightness") else None,
                "whiteled_mode": h.whiteled_mode(channel) if hasattr(h, "whiteled_mode") else None,
                "available_modes": h.whiteled_mode_list(channel) if hasattr(h, "whiteled_mode_list") else [],
            }
        await h.set_whiteled(channel, state=enable, brightness=brightness, mode=mode)
        return {"ok": True, "host": host, "channel": channel, "whiteled_on": enable}


_register(
    "camera_whiteled",
    "Read or set the white-LED spotlight (whiteled) on a camera channel. "
    "Supports brightness (0-255) and mode (0=off, 1=auto, 2=schedule).",
    {
        "type": "object",
        "properties": {
            "host": {"type": "string"},
            "channel": {"type": "integer", "default": 0},
            "enable": {"type": "boolean", "description": "On/off (omit to read)"},
            "brightness": {"type": "integer", "description": "0-255"},
            "mode": {"description": "Mode: 0 (off), 1 (auto), 2 (schedule), or string name"},
        },
        "required": ["host"],
    },
    _handle_whiteled,
    category="lights_audio",
)


async def _handle_spotlight(devmgr: DeviceManager, host: str, channel: int = 0, enable: bool | None = None, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        if enable is None:
            state = bool(h.whiteled_state(channel)) if hasattr(h, "whiteled_state") else None
            return {"host": host, "channel": channel, "spotlight_on": state}
        await h.set_spotlight(channel, enable)
        return {"ok": True, "host": host, "channel": channel, "spotlight_on": enable}


_register(
    "camera_spotlight",
    "Read or toggle the spotlight (alias for whiteled on/off).",
    {"type": "object", "properties": {"host": {"type": "string"}, "channel": {"type": "integer", "default": 0}, "enable": {"type": "boolean"}}, "required": ["host"]},
    _handle_spotlight,
    category="lights_audio",
)


async def _handle_siren(devmgr: DeviceManager, host: str, channel: int | None = None, enable: bool = True, duration: int = 2, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        await h.set_siren(channel, enable, duration)
        action = "activated" if enable else "deactivated"
        return {"ok": True, "host": host, "action": action, "duration": duration if enable else 0}


_register(
    "camera_siren",
    "Activate or deactivate the siren on a camera or hub.",
    {
        "type": "object",
        "properties": {
            "host": {"type": "string"},
            "channel": {"type": "integer", "description": "Omit for hub-level siren"},
            "enable": {"type": "boolean", "default": True},
            "duration": {"type": "integer", "default": 2},
        },
        "required": ["host"],
    },
    _handle_siren,
    category="lights_audio",
)


# ---------------------------------------------------------------------------
# Control
# ---------------------------------------------------------------------------

async def _handle_motion_detection(devmgr: DeviceManager, host: str, channel: int = 0, enable: bool | None = None, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        if enable is None:
            state = h.get_motion_state(channel) if hasattr(h, "get_motion_state") else None
            return {"host": host, "channel": channel, "motion_detected": bool(state) if state is not None else None}
        await h.set_motion_detection(channel, enable)
        return {"ok": True, "host": host, "channel": channel, "motion_detection": "enabled" if enable else "disabled"}


_register(
    "camera_motion_detection",
    "Read or toggle motion detection on a camera channel.",
    {"type": "object", "properties": {"host": {"type": "string"}, "channel": {"type": "integer", "default": 0}, "enable": {"type": "boolean"}}, "required": ["host"]},
    _handle_motion_detection,
    category="control",
)


async def _handle_recording(devmgr: DeviceManager, host: str, channel: int | None = None, enable: bool | None = None, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        if enable is None:
            state = h.recording_enabled(channel) if hasattr(h, "recording_enabled") else None
            return {"host": host, "channel": channel, "recording_enabled": bool(state) if state is not None else None}
        await h.set_recording(channel, enable)
        return {"ok": True, "host": host, "channel": channel, "recording": "enabled" if enable else "disabled"}


_register(
    "camera_recording",
    "Read or toggle recording on a camera channel. On a hub/NVR, omit channel for global setting.",
    {"type": "object", "properties": {"host": {"type": "string"}, "channel": {"type": "integer"}, "enable": {"type": "boolean"}}, "required": ["host"]},
    _handle_recording,
    category="control",
)


async def _handle_privacy_mask(devmgr: DeviceManager, host: str, channel: int = 0, enable: bool | None = None, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        if enable is None:
            state = h.privacy_mask_enabled(channel) if hasattr(h, "privacy_mask_enabled") else None
            return {"host": host, "channel": channel, "privacy_mask": bool(state) if state is not None else None}
        await h.set_privacy_mask(channel, enable)
        return {"ok": True, "host": host, "channel": channel, "privacy_mask_enabled": enable}


_register(
    "camera_privacy_mask",
    "Read or toggle privacy mask (lens cover) on a camera channel.",
    {"type": "object", "properties": {"host": {"type": "string"}, "channel": {"type": "integer", "default": 0}, "enable": {"type": "boolean"}}, "required": ["host"]},
    _handle_privacy_mask,
    category="control",
)


async def _handle_image_settings(devmgr: DeviceManager, host: str, channel: int = 0, brightness: int | None = None, contrast: int | None = None, saturation: int | None = None, hue: int | None = None, sharpness: int | None = None, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        current = {
            "brightness": h.image_brightness(channel) if hasattr(h, "image_brightness") else None,
            "contrast": h.image_contrast(channel) if hasattr(h, "image_contrast") else None,
            "saturation": h.image_saturation(channel) if hasattr(h, "image_saturation") else None,
            "hue": h.image_hue(channel) if hasattr(h, "image_hue") else None,
            "sharpness": h.image_sharpness(channel) if hasattr(h, "image_sharpness") else None,
        }
        if any(v is not None for v in [brightness, contrast, saturation, hue, sharpness]):
            await h.set_image(channel, bright=brightness, contrast=contrast, saturation=saturation, hue=hue, sharpen=sharpness)
            return {"ok": True, "host": host, "channel": channel, "updated": {
                "brightness": brightness, "contrast": contrast, "saturation": saturation, "hue": hue, "sharpness": sharpness,
            }}
        return {"host": host, "channel": channel, "current": current}


_register(
    "camera_image_settings",
    "Read or adjust image parameters (brightness, contrast, saturation, hue, sharpness). Values typically 0-255.",
    {"type": "object", "properties": {
        "host": {"type": "string"}, "channel": {"type": "integer", "default": 0},
        "brightness": {"type": "integer"}, "contrast": {"type": "integer"},
        "saturation": {"type": "integer"}, "hue": {"type": "integer"}, "sharpness": {"type": "integer"},
    }, "required": ["host"]},
    _handle_image_settings,
    category="control",
)


# ---------------------------------------------------------------------------
# Recordings (VOD)
# ---------------------------------------------------------------------------

async def _handle_search_recordings(devmgr: DeviceManager, host: str, channel: int = 0, since: str | None = None, until: str | None = None, days: int | None = None, hours: int | None = None, minutes: int | None = None, stream: str | None = None, **_: Any) -> dict:
    start, end = _parse_time_window(since, until, minutes, hours, days)
    st = _ensure_stream(stream, devmgr.config.stream)
    async with devmgr.session(host) as h:
        states, files = await h.request_vod_files(channel, start, end, stream=st)
        return {
            "host": host, "channel": channel,
            "window": {"start": start.isoformat(), "end": end.isoformat()},
            "recording_days": [
                {"year": s.year, "month": s.month, "days_with_recordings": list(s.days)} for s in states
            ],
            "recordings": [_vod_file_dict(f) for f in files],
            "count": len(files),
        }


_register(
    "recording_search",
    "Search recordings on a device channel by time window. "
    "Use 'days', 'hours' or 'minutes' for relative search, or 'since'/'until' ISO timestamps. "
    "For hub/NVR, specify the camera channel.",
    {
        "type": "object",
        "properties": {
            "host": {"type": "string"},
            "channel": {"type": "integer", "default": 0},
            "since": {"type": "string", "description": "ISO start timestamp"},
            "until": {"type": "string", "description": "ISO end timestamp"},
            "days": {"type": "integer"}, "hours": {"type": "integer"}, "minutes": {"type": "integer"},
            "stream": {"type": "string", "enum": ["main", "sub"]},
        },
        "required": ["host", "channel"],
    },
    _handle_search_recordings,
    category="recordings",
)


async def _handle_download_recording(devmgr: DeviceManager, host: str, file_name: str | None = None, channel: int | None = None, start_time: str | None = None, end_time: str | None = None, stream: str | None = None, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        ch = channel or 0
        st = _ensure_stream(stream, devmgr.config.stream)
        is_nvr = bool(h.is_nvr) if hasattr(h, "is_nvr") else False

        if is_nvr:
            if not start_time or not end_time:
                raise DeviceError(
                    "NVR/hub download requires start_time and end_time ISO timestamps. "
                    "Use recording_search first to see which clips exist."
                )
            start_dt = datetime.fromisoformat(start_time)
            if start_dt.tzinfo is None:
                start_dt = start_dt.replace(tzinfo=_UTC)
            end_dt = datetime.fromisoformat(end_time)
            if end_dt.tzinfo is None:
                end_dt = end_dt.replace(tzinfo=_UTC)
            if start_dt >= end_dt:
                raise DeviceError("start_time must be earlier than end_time.")
            # NVR download needs the compact 'YYYYmmddHHMMSS' format
            download = await h.download_vod(
                filename="", wanted_filename=f"reolink_{host}_ch{ch}.ts",
                start_time=_to_compact(start_dt), end_time=_to_compact(end_dt),
                channel=ch, stream=st,
            )
        else:
            if not file_name:
                # Time-based search, then download the first matching clip.
                start_dt, end_dt = _parse_time_window(since=start_time, until=end_time, hours=1)
                _, files = await h.request_vod_files(ch, start_dt, end_dt, stream=st)
                if not files:
                    raise DeviceError(
                        f"No recordings found on {host} channel {ch} between "
                        f"{start_dt.isoformat()} and {end_dt.isoformat()}."
                    )
                file_name = files[0].file_name

            download = await h.download_vod(
                filename=file_name, wanted_filename=f"reolink_{host}_ch{ch}_{file_name}".replace("/", "_"),
                stream=st,
            )

        try:
            data = await download.stream.read()
        finally:
            download.close()

        return {
            "host": host, "channel": ch,
            "file_name": download.filename,
            "content_length": len(data),
            "content_b64": base64.b64encode(data).decode("ascii"),
            "note": "Base64-encoded .ts video. Decode to a file for playback.",
        }


_register(
    "recording_download",
    "Download a recording from a device. Supply file_name from recording_search "
    "for standalone cameras. For NVR/hub, supply start_time/end_time ISO timestamps.",
    {
        "type": "object",
        "properties": {
            "host": {"type": "string"},
            "file_name": {"type": "string", "description": "Recording file name (from recording_search)"},
            "channel": {"type": "integer", "default": 0},
            "start_time": {"type": "string", "description": "ISO clip start (required for NVR)"},
            "end_time": {"type": "string", "description": "ISO clip end (required for NVR)"},
            "stream": {"type": "string", "enum": ["main", "sub"]},
        },
        "required": ["host"],
    },
    _handle_download_recording,
    category="recordings",
)


# ---------------------------------------------------------------------------
# Hub control
# ---------------------------------------------------------------------------

async def _handle_hub_settings(devmgr: DeviceManager, host: str, alarm_volume: int | None = None, message_volume: int | None = None, alarm_tone_id: int | None = None, visitor_tone_id: int | None = None, **_: Any) -> dict:
    """Read or set hub-level audio settings (volumes, tones)."""
    async with devmgr.session(host) as h:
        if not bool(h.is_hub):
            raise DeviceError(f"{host} is not a Home Hub; hub settings do not apply.")
        ch = h.channels[0] if h.channels else 0
        if all(v is None for v in (alarm_volume, message_volume, alarm_tone_id, visitor_tone_id)):
            return {
                "host": host,
                "alarm_volume": getattr(h, "alarm_volume", None),
                "message_volume": getattr(h, "message_volume", None),
                "alarm_tone_id": h.hub_alarm_tone_id(ch) if hasattr(h, "hub_alarm_tone_id") else None,
                "visitor_tone_id": h.hub_visitor_tone_id(ch) if hasattr(h, "hub_visitor_tone_id") else None,
                "chimes": [
                    {"id": getattr(c, "id", None), "name": getattr(c, "name", None)}
                    for c in (h.chime_list if hasattr(h, "chime_list") else [])
                ],
            }
        await h.set_hub_audio(
            channel=ch,
            alarm_volume=alarm_volume,
            message_volume=message_volume,
            alarm_tone_id=alarm_tone_id,
            visitor_tone_id=visitor_tone_id,
        )
        return {"ok": True, "host": host, "updated": {
            "alarm_volume": alarm_volume, "message_volume": message_volume,
            "alarm_tone_id": alarm_tone_id, "visitor_tone_id": visitor_tone_id,
        }}


_register(
    "hub_settings",
    "Read or configure Home Hub audio: alarm volume, message volume and ring tones "
    "(tone ids: -1=alarm, 0-9 named tones). Omit parameters to read the current state.",
    {
        "type": "object",
        "properties": {
            "host": {"type": "string"},
            "alarm_volume": {"type": "integer", "description": "0-100"},
            "message_volume": {"type": "integer", "description": "0-100"},
            "alarm_tone_id": {"type": "integer", "description": "Ring tone id (0-9, see reolink_aio HubToneEnum; -1 = alarm)"},
            "visitor_tone_id": {"type": "integer", "description": "Visitor ring tone id (doorbell only)"},
        },
        "required": ["host"],
    },
    _handle_hub_settings,
    category="hub",
)

async def _handle_hub_control(devmgr: DeviceManager, host: str, action: str, **_: Any) -> dict:
    """Reboot a device (hub/NVR/camera)."""
    async with devmgr.session(host) as h:
        if action == "reboot":
            await h.reboot()
            return {"ok": True, "host": host, "action": "reboot initiated", "note": "The device will drop offline for a minute or two."}
        raise DeviceError(f"Unknown action {action!r}. Supported: reboot.")


_register(
    "device_control",
    "Device-level system actions. Actions: reboot (works on hub, NVR or camera; channel omitted reboots the host itself).",
    {
        "type": "object",
        "properties": {
            "host": {"type": "string"},
            "action": {"type": "string", "enum": ["reboot"]},
        },
        "required": ["host", "action"],
    },
    _handle_hub_control,
    category="hub",
)


# ---------------------------------------------------------------------------
# Detection state & sensitivity
# ---------------------------------------------------------------------------

async def _handle_ai_state(devmgr: DeviceManager, host: str, channel: int = 0, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        state = None
        try:
            state = await h.get_ai_state(channel)
        except Exception:
            state = None
        try:
            types = h.ai_supported_types(channel)
        except Exception:
            types = []
        result: dict[str, Any] = {"host": host, "channel": channel, "ai_detected": state or {}}
        if types:
            result["supported_types"] = types
        try:
            result["motion_detected"] = bool(h.motion_detected(channel))
        except Exception:
            pass
        try:
            result["visitor_detected"] = bool(h.visitor_detected(channel))
        except Exception:
            pass
        return result


_register(
    "camera_ai_state",
    "Read the current AI detection state (person, vehicle, animal, etc.) and whether motion or a visitor is detected right now.",
    {"type": "object", "properties": {"host": {"type": "string"}, "channel": {"type": "integer", "default": 0}}, "required": ["host"]},
    _handle_ai_state,
    category="detection",
)

async def _handle_ai_sensitivity(devmgr: DeviceManager, host: str, channel: int = 0, ai_type: str | None = None, sensitivity: int | None = None, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        if ai_type is None:
            return {"host": host, "channel": channel, "error": "Provide ai_type (e.g. 'person', 'vehicle', 'animal'). Use camera_ai_state to list supported types."}
        if sensitivity is None:
            return {
                "host": host, "channel": channel, "ai_type": ai_type,
                "sensitivity": h.ai_sensitivity(channel, ai_type),
            }
        await h.set_ai_sensitivity(channel, ai_type, sensitivity)
        return {"ok": True, "host": host, "channel": channel, "ai_type": ai_type, "sensitivity": sensitivity}


_register(
    "camera_ai_sensitivity",
    "Read or set AI detection sensitivity (1-100) for one object type such as person, vehicle or animal.",
    {
        "type": "object",
        "properties": {
            "host": {"type": "string"},
            "channel": {"type": "integer", "default": 0},
            "ai_type": {"type": "string", "description": "Object type, e.g. person, vehicle, animal"},
            "sensitivity": {"type": "integer", "description": "1-100 (omit to read)"},
        },
        "required": ["host", "ai_type"],
    },
    _handle_ai_sensitivity,
    category="detection",
)

async def _handle_md_sensitivity(devmgr: DeviceManager, host: str, channel: int = 0, sensitivity: int | None = None, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        if sensitivity is None:
            return {"host": host, "channel": channel, "md_sensitivity": h.md_sensitivity(channel)}
        await h.set_md_sensitivity(channel, sensitivity)
        return {"ok": True, "host": host, "channel": channel, "md_sensitivity": sensitivity}


_register(
    "camera_motion_sensitivity",
    "Read or set classic motion-detection sensitivity (typically 1-100).",
    {
        "type": "object",
        "properties": {
            "host": {"type": "string"},
            "channel": {"type": "integer", "default": 0},
            "sensitivity": {"type": "integer", "description": "Omit to read current value"},
        },
        "required": ["host"],
    },
    _handle_md_sensitivity,
    category="detection",
)


# ---------------------------------------------------------------------------
# System: notifications, time, firmware
# ---------------------------------------------------------------------------

async def _handle_notification_channels(devmgr: DeviceManager, host: str, channel: int | None = None, kind: str = "push", enable: bool | None = None, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        target = f"{host}" + (f"/ch{channel}" if channel is not None else "")
        getters = {
            "push": lambda: h.push_enabled(channel),
            "email": lambda: h.email_enabled(channel),
            "ftp": lambda: h.ftp_enabled(channel),
            "buzzer": lambda: h.buzzer_enabled(channel),
            "audio_alarm": lambda: h.audio_alarm_enabled(channel) if channel is not None else None,
        }
        setters = {
            "push": h.set_push,
            "email": h.set_email,
            "ftp": h.set_ftp,
            "buzzer": h.set_buzzer,
            "audio_alarm": h.set_audio_alarm,
        }
        if kind not in getters:
            raise DeviceError(f"Unknown notification kind {kind!r}. Supported: {', '.join(getters)}.")
        if enable is None:
            current = getters[kind]()
            return {"host": host, "channel": channel, "kind": kind, "enabled": bool(current) if current is not None else None}
        if kind == "audio_alarm" and channel is None:
            raise DeviceError("audio_alarm requires a channel.")
        await setters[kind](channel, enable)
        return {"ok": True, "host": host, "channel": channel, "kind": kind, "enabled": enable}


_register(
    "camera_notifications",
    "Read or toggle notification outputs: push, email, ftp, buzzer or audio_alarm. Omit channel for device-level settings.",
    {
        "type": "object",
        "properties": {
            "host": {"type": "string"},
            "channel": {"type": "integer", "description": "Omit for device-level setting"},
            "kind": {"type": "string", "enum": ["push", "email", "ftp", "buzzer", "audio_alarm"], "default": "push"},
            "enable": {"type": "boolean", "description": "Omit to read current state"},
        },
        "required": ["host", "kind"],
    },
    _handle_notification_channels,
    category="system",
)

async def _handle_system_info(devmgr: DeviceManager, host: str, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        info: dict[str, Any] = {
            "host": host,
            "device_time": h.time().isoformat() if h.time() else None,
            "timezone": str(h.timezone()) if h.timezone() else None,
        }
        for attr, key in (("cpu_usage", "cpu_usage_pct"), ("hardware_version", "hardware_version"), ("onvif_enabled", "onvif_enabled"), ("onvif_port", "onvif_port"), ("rtsp_port", "rtsp_port")):
            try:
                value = getattr(h, attr)
                info[key] = value() if callable(value) else value
            except Exception:
                info[key] = None
        if h.is_battery:
            batteries = []
            for ch in sorted({int(c) for c in h.channels}):
                try:
                    batteries.append({
                        "channel": ch,
                        "battery_pct": h.battery_percentage(ch),
                        "status": h.battery_status(ch),
                        "wifi_signal": h.wifi_signal(ch),
                    })
                except Exception:
                    continue
            info["batteries"] = batteries
        return info


_register(
    "device_system_info",
    "Device time, CPU usage, ONVIF/RTSP ports and (for battery cameras) battery and Wi-Fi levels.",
    {"type": "object", "properties": {"host": {"type": "string"}}, "required": ["host"]},
    _handle_system_info,
    category="system",
)

async def _handle_ntp(devmgr: DeviceManager, host: str, sync: bool = False, server: str | None = None, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        if sync:
            await h.sync_ntp()
            return {"ok": True, "host": host, "action": "ntp sync"}
        if server is not None:
            await h.set_ntp(server=server)
            return {"ok": True, "host": host, "action": "ntp configured", "server": server}
        return {"host": host, "device_time": h.time().isoformat() if h.time() else None, "timezone": str(h.timezone()) if h.timezone() else None}


_register(
    "device_time_ntp",
    "Sync the device clock with NTP now (sync=true) or set the NTP server. Without parameters, reports device time/timezone.",
    {
        "type": "object",
        "properties": {
            "host": {"type": "string"},
            "sync": {"type": "boolean", "default": False},
            "server": {"type": "string", "description": "NTP server address to configure"},
        },
        "required": ["host"],
    },
    _handle_ntp,
    category="system",
)

async def _handle_firmware(devmgr: DeviceManager, host: str, update: bool = False, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        if update:
            await h.update_firmware()
            return {"ok": True, "host": host, "action": "firmware update started", "note": "Do not power off the device."}
        available = h.firmware_update_available()
        if hasattr(available, "firmware_version"):
            return {"host": host, "update_available": True, "new_version": str(available)}
        return {"host": host, "update_available": False, "detail": str(available) if available else None}


_register(
    "device_firmware",
    "Check for firmware updates (default) or start a firmware update (update=true).",
    {
        "type": "object",
        "properties": {"host": {"type": "string"}, "update": {"type": "boolean", "default": False}},
        "required": ["host"],
    },
    _handle_firmware,
    category="system",
)


# ---------------------------------------------------------------------------
# ONVIF / protocol endpoints
# ---------------------------------------------------------------------------

async def _handle_onvif_info(devmgr: DeviceManager, host: str, **_: Any) -> dict:
    async with devmgr.session(host) as h:
        return {
            "host": host,
            "onvif_enabled": bool(h.onvif_enabled) if h.onvif_enabled is not None else None,
            "onvif_port": h.onvif_port,
            "rtsp_enabled": bool(h.rtsp_enabled) if hasattr(h, "rtsp_enabled") and h.rtsp_enabled is not None else None,
            "rtsp_port": h.rtsp_port,
            "rtmp_port": h.rtmp_port,
            "onvif_url": f"http://{h.host}:{h.onvif_port}/onvif/device_service" if h.onvif_port else None,
            "rtsp_url_template": f"rtsp://{h.host}:{h.rtsp_port}/<channel>/<stream>" if h.rtsp_port else None,
        }


_register(
    "device_onvif_info",
    "Report ONVIF and RTSP endpoint configuration for a device (ports, service URL).",
    {"type": "object", "properties": {"host": {"type": "string"}}, "required": ["host"]},
    _handle_onvif_info,
    category="system",
)


# ---------------------------------------------------------------------------
# Explicit AC aliases: view_camera_live, control_camera
# ---------------------------------------------------------------------------

async def _handle_view_camera_live(devmgr: DeviceManager, host: str, channel: int = 0, kind: str = "snapshot", stream: str | None = None, **_: Any) -> dict:
    """Dispatch live-view requests: 'snapshot' (JPEG b64) or 'stream_url'."""
    from reolink_mcp.catalog import _handle_snapshot, _handle_stream_url
    if kind == "snapshot":
        return await _handle_snapshot(devmgr, host=host, channel=channel)
    if kind == "stream_url":
        return await _handle_stream_url(devmgr, host=host, channel=channel, stream=stream)
    return {"error": f"Unknown kind {kind!r}. Supported: snapshot, stream_url."}


_register(
    "view_camera_live",
    "Live view of a camera channel. kind=snapshot returns a base64 JPEG image; "
    "kind=stream_url returns an RTSP/RTMP/FLV URL for ffplay/VLC.",
    {
        "type": "object",
        "properties": {
            "host": {"type": "string"},
            "channel": {"type": "integer", "default": 0},
            "kind": {"type": "string", "enum": ["snapshot", "stream_url"], "default": "snapshot"},
            "stream": {"type": "string", "enum": ["main", "sub"], "description": "For kind=stream_url"},
        },
        "required": ["host"],
    },
    _handle_view_camera_live,
    category="live_view",
)


async def _handle_control_camera(devmgr: DeviceManager, host: str, action: str, channel: int = 0, **kw: Any) -> dict:
    """Dispatch common camera actions: ptz, ir, whiteled/spotlight, siren, motion, recording, privacy_mask."""
    from reolink_mcp.catalog import (
        _handle_ptz_command, _handle_ir_lights, _handle_whiteled, _handle_siren,
        _handle_motion_detection, _handle_recording, _handle_privacy_mask,
    )
    for key in ("_", "host", "action"):
        kw.pop(key, None)
    if "state" in kw:
        kw.setdefault("enable", kw.pop("state"))
    dispatch = {
        "ptz": _handle_ptz_command,
        "ir": _handle_ir_lights,
        "whiteled": _handle_whiteled,
        "spotlight": _handle_whiteled,
        "siren": _handle_siren,
        "motion_detection": _handle_motion_detection,
        "recording": _handle_recording,
        "privacy_mask": _handle_privacy_mask,
    }
    if action not in dispatch:
        return {"error": f"Unknown action {action!r}. Supported: {', '.join(sorted(dispatch))}."}
    return await dispatch[action](devmgr, host=host, channel=channel, **kw)


_register(
    "control_camera",
    "General camera control dispatcher. Actions: ptz (command/preset args), ir (state), "
    "whiteled/spotlight (state, brightness), siren (state), motion_detection (state), "
    "recording (state), privacy_mask (state).",
    {
        "type": "object",
        "properties": {
            "host": {"type": "string"},
            "action": {"type": "string", "enum": ["ptz", "ir", "whiteled", "spotlight", "siren", "motion_detection", "recording", "privacy_mask"]},
            "channel": {"type": "integer", "default": 0},
            "command": {"type": "string", "description": "For action=ptz: up/down/left/right/stop/zoominc/zoomdec..."},
            "preset": {"type": "integer", "description": "For action=ptz: preset number to recall"},
            "state": {"type": "boolean", "description": "On/off for ir, whiteled, spotlight, siren, motion_detection, recording, privacy_mask"},
            "brightness": {"type": "integer", "description": "For action=whiteled: 0-255"},
        },
        "required": ["host", "action"],
    },
    _handle_control_camera,
    category="control",
)


# ---------------------------------------------------------------------------
# Explicit AC aliases: pull_recordings, control_hub
# ---------------------------------------------------------------------------

async def _handle_pull_recordings(devmgr: DeviceManager, host: str, channel: int = 0, since: str | None = None, until: str | None = None, file_name: str | None = None, output_dir: str | None = None, stream: str | None = None, **_: Any) -> dict:
    """Download a recording clip and write it to a local file.

    Uses recording_download under the hood for both NVR (via time window) and
    standalone cameras (via file_name or auto-search). Saves the raw .ts file
    to *output_dir* (default: working directory) and returns the absolute path.
    """
    import base64
    # Reuse the download handler to get the bytes
    from reolink_mcp.catalog import _handle_download_recording
    args = {"host": host, "channel": channel, "stream": stream, "start_time": since, "end_time": until}
    if file_name:
        args["file_name"] = file_name
    result = await _handle_download_recording(devmgr, **args)
    if isinstance(result, dict) and "error" in result:
        return result
    b64 = result.get("content_b64", "")
    if not b64:
        return {"error": "No recording data returned by device.", "result": result}
    data = base64.b64decode(b64)
    out_dir = output_dir or os.getcwd()
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, result.get("file_name", f"recording_{host}_ch{channel}.ts"))
    with open(out_path, "wb") as f:
        f.write(data)
    return {"ok": True, "host": host, "channel": channel, "file": out_path, "bytes": len(data)}


_register(
    "pull_recordings",
    "Download a recording clip to a local file. On NVR/hub, provide since/until ISO timestamps. "
    "On standalone cameras, provide file_name from recording_search, or omit for auto-search (last hour). "
    "Use output_dir to control where the file lands.",
    {
        "type": "object",
        "properties": {
            "host": {"type": "string"},
            "channel": {"type": "integer", "default": 0},
            "since": {"type": "string", "description": "Start of time window as ISO timestamp (required for NVR/hub)"},
            "until": {"type": "string", "description": "End of time window as ISO timestamp (required for NVR/hub)"},
            "file_name": {"type": "string", "description": "Specific file_name from recording_search (standalone cameras)"},
            "output_dir": {"type": "string", "description": "Directory to save the file (default: CWD)"},
            "stream": {"type": "string", "enum": ["main", "sub"]},
        },
        "required": ["host"],
    },
    _handle_pull_recordings,
    category="recordings",
)


async def _handle_control_hub(devmgr: DeviceManager, host: str, action: str, **kw: Any) -> dict:
    """Dispatch hub-level actions: 'reboot', 'hub_audio', 'ntp_sync'."""
    for key in ("_", "host", "action"):
        kw.pop(key, None)
    if action == "reboot":
        from reolink_mcp.catalog import _handle_hub_control
        return await _handle_hub_control(devmgr, host=host, action="reboot")
    if action == "hub_audio":
        from reolink_mcp.catalog import _handle_hub_settings
        return await _handle_hub_settings(devmgr, host=host, **kw)
    if action == "ntp_sync":
        from reolink_mcp.catalog import _handle_ntp
        return await _handle_ntp(devmgr, host=host, sync=True)
    return {"error": f"Unknown action {action!r}. Supported: reboot, hub_audio, ntp_sync."}


_register(
    "control_hub",
    "Hub-level control actions: 'reboot' (restart the hub), 'hub_audio' (set volumes/tones — see hub_settings), "
    "'ntp_sync' (sync device clock via NTP).",
    {
        "type": "object",
        "properties": {
            "host": {"type": "string"},
            "action": {"type": "string", "enum": ["reboot", "hub_audio", "ntp_sync"]},
            "alarm_volume": {"type": "integer", "description": "For action=hub_audio: 0-100"},
            "message_volume": {"type": "integer", "description": "For action=hub_audio: 0-100"},
            "alarm_tone_id": {"type": "integer", "description": "For action=hub_audio"},
            "visitor_tone_id": {"type": "integer", "description": "For action=hub_audio (doorbell)"},
        },
        "required": ["host", "action"],
    },
    _handle_control_hub,
    category="hub",
)

CATEGORIES: list[str] = []
_CAT_INDEX: dict[str, list[str]] = {}
_CATEGORY_DESCRIPTIONS = {
    "discovery": "Enumerate hosts, inspect device capabilities and storage.",
    "live_view": "Capture snapshots and get stream URLs.",
    "ptz": "Pan/tilt/zoom control, presets, guard and auto-tracking.",
    "lights_audio": "IR, whiteled/spotlight, siren and audio controls.",
    "control": "Motion detection, recording, privacy mask and image settings.",
    "recordings": "Search and download stored recordings from HDD and SD cards.",
    "uncategorised": "Search, inspect and execute tools.",
}


def _build_index():
    global CATEGORIES, _CAT_INDEX
    CATEGORIES = []
    _CAT_INDEX = {}
    for name, tool in TOOLS.items():
        cat = tool.get("category", "uncategorised")
        if cat not in _CAT_INDEX:
            _CAT_INDEX[cat] = []
            CATEGORIES.append(cat)
        _CAT_INDEX[cat].append(name)


def _tool_card(name: str) -> dict[str, str | None]:
    t = TOOLS.get(name)
    if not t:
        return {"name": name, "description": "", "category": None}
    return {"name": t["name"], "description": t["description"], "category": t.get("category")}


def _tool_schema(name: str) -> dict[str, Any] | None:
    t = TOOLS.get(name)
    if not t:
        return None
    return {"name": t["name"], "description": t["description"], "category": t.get("category"), "inputSchema": t["inputSchema"]}


# Meta-tools always exposed in meta mode
META_TOOLS = ["search_tools", "get_tool_details", "list_tool_categories"]


def always_exposed_tools() -> list[dict]:
    return [_tool_card(n) for n in META_TOOLS]


def all_tool_cards() -> list[dict]:
    return [_tool_card(n) for n in TOOLS]


def all_tool_schemas() -> list[dict]:
    return [s for s in (_tool_schema(n) for n in TOOLS) if s is not None]


async def _handle_search_tools(query: str, **_: Any) -> list[dict]:
    """Keyword-search the tool catalogue by name, description and category."""
    if not _CAT_INDEX:
        _build_index()
    q = query.lower().strip()
    if not q:
        return [_tool_card(n) for n in TOOLS]
    words = [w for w in re.split(r"[\s,;]+", q) if w]
    results = []
    for name, tool in TOOLS.items():
        haystack = f"{name} {tool['description']} {tool.get('category','')}".lower()
        if all(word in haystack for word in words):
            results.append(_tool_card(name))
    return results


_register(
    "search_tools",
    "Search available Reolink tools by keyword. Returns names, descriptions and categories. Use get_tool_details to see the full input schema.",
    {"type": "object", "properties": {"query": {"type": "string", "description": "Keywords like 'recording', 'PTZ', 'snapshot'"}}, "required": ["query"]},
    _handle_search_tools,
    category="uncategorised",
)


async def _handle_get_tool_details(name: str, **_: Any) -> dict[str, Any]:
    schema = _tool_schema(name)
    if not schema:
        return {"error": f"Unknown tool: {name!r}. Use search_tools to find available tools."}
    return schema


_register(
    "get_tool_details",
    "Fetch the complete input schema for one tool by name.",
    {"type": "object", "properties": {"name": {"type": "string", "description": "Tool name from search_tools"}}, "required": ["name"]},
    _handle_get_tool_details,
    category="uncategorised",
)


async def _handle_list_tool_categories(**_: Any) -> list[dict]:
    if not _CAT_INDEX:
        _build_index()
    return [{"name": cat, "description": _CATEGORY_DESCRIPTIONS.get(cat, ""), "tools": _CAT_INDEX.get(cat, [])} for cat in CATEGORIES]


_register(
    "list_tool_categories",
    "Browse tool categories (discovery, live_view, ptz, recordings, etc.).",
    {"type": "object", "properties": {}, "required": []},
    _handle_list_tool_categories,
    category="uncategorised",
)


# =========================================================================
# Call-tool meta-tool
# =========================================================================

async def _handle_call_tool(devmgr: DeviceManager, tool_name: str, arguments: dict[str, Any] = {}, **_: Any) -> Any:
    """Execute any Reolink tool by name through the unified dispatcher."""
    tool = TOOLS.get(tool_name)
    if not tool:
        return {"error": f"Unknown tool: {tool_name!r}. Use search_tools first."}
    if "handler" not in tool:
        return {"error": f"Tool {tool_name!r} has no executable handler."}
    try:
        return await tool["handler"](devmgr=devmgr, **arguments)
    except DeviceError as exc:
        return {"error": str(exc)}
    except Exception as exc:
        _LOGGER.exception("Tool %s failed with arguments %s", tool_name, arguments)
        return {"error": describe_error(exc)}


_register(
    "call_tool",
    "Execute any Reolink tool by name. Use search_tools then get_tool_details then call_tool. "
    "Arguments must match the tool's inputSchema.",
    {
        "type": "object",
        "properties": {
            "tool_name": {"type": "string", "description": "Name of the tool to execute"},
            "arguments": {"type": "object", "description": "Arguments matching the tool's inputSchema", "additionalProperties": True},
        },
        "required": ["tool_name"],
    },
    _handle_call_tool,
    category="uncategorised",
)


# Build indexes once
_build_index()