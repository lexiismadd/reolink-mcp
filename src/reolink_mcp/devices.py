"""Thin, strictly on-demand wrapper around :mod:`reolink_aio`.

Design rules enforced here:

* No background tasks, no timers, no event subscription, no TCP push.
* Every device interaction happens inside an ``async with`` block that opens the
  connection, performs the work and closes it again.
* Hosts are cached only as *capability metadata* (model, channels, ports) so
  repeated calls do not re-run discovery. Credentials are never cached.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass
from typing import Any

from reolink_aio.api import Host
from reolink_aio.exceptions import (
    CredentialsInvalidError,
    InvalidParameterError,
    LoginError,
    NotSupportedError,
    ReolinkConnectionError,
    ReolinkError,
    ReolinkTimeoutError,
    UnexpectedDataError,
)

from .config import Config, DeviceTarget

_LOGGER = logging.getLogger(__name__)

# Capabilities worth reporting back to an agent for a device.
_INTERESTING_CAPABILITIES = (
    "recording",
    "rec_enable",
    "siren",
    "spotlight",
    "floodlight",
    "ptz",
    "ptz_guard",
    "ptz_patrol",
    "ptz_preset",
    "hub_audio",
    "auto_track",
    "privacy_mask",
    "ir_light",
    "motion_detect",
    "ai_detect",
    "snapshot",
    "rtsp",
    "rtmp",
    "flv",
    "hdmi",
    "email",
    "ftp",
    "push",
    "wireless",
    "audio",
    "audio_alarm",
    "chime",
    "manual_record",
    "post_rec_time",
    "rec_packing_time",
    "hub_tone",
    "video",
    "isp",
    "system",
    "power",
    "alarm",
    "schedule",
)


class DeviceError(RuntimeError):
    """Raised when a device operation cannot be completed."""


async def _close_host(host: Host) -> None:
    """Release a Host's aiohttp session after a failed connection attempt.

    reolink-aio creates its aiohttp session eagerly in ``Host.__init__``, so a
    failed ``get_host_data()`` would otherwise leak one session per attempt.
    """
    try:
        await host.logout()
    except Exception:
        pass
    session = getattr(host, "_aiohttp_session", None)
    if session is not None and getattr(host, "_aiohttp_session_internall", True):
        try:
            await session.close()
        except Exception:
            pass


@dataclass(slots=True)
class DeviceContext:
    """Everything an agent needs to know about one configured device."""

    target: DeviceTarget
    host: Host
    is_nvr: bool
    is_hub: bool
    model: str | None
    name: str | None
    channels: list[int]
    mac_address: str | None
    uid: str | None
    sw_version: str | None
    firmware_update_required: bool
    port: int | None
    use_https: bool | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "host": self.target.host,
            "port": self.port,
            "label": self.target.label,
            "is_nvr": self.is_nvr,
            "is_hub": self.is_hub,
            "model": self.model,
            "name": self.name,
            "channels": self.channels,
            "mac_address": self.mac_address,
            "uid": self.uid,
            "sw_version": self.sw_version,
            "firmware_update_required": self.firmware_update_required,
            "use_https": self.use_https,
        }


class DeviceManager:
    """Owns the configured devices and mediates all device access."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.http_port = config.http_port
        self._cache: dict[str, DeviceContext] = {}

    # ------------------------------------------------------------------
    # Host construction
    # ------------------------------------------------------------------
    def _build_host(self, target: DeviceTarget) -> Host:
        return Host(
            host=target.host,
            username=self.config.username,
            password=self.config.password,
            port=target.port,
            use_https=self.config.use_https,
            timeout=self.config.timeout,
            bc_port=self.config.bc_port,
            stream=self.config.stream,
        )

    async def _describe(self, target: DeviceTarget, host: Host) -> DeviceContext:
        channels = sorted({int(ch) for ch in host.channels})
        return DeviceContext(
            target=target,
            host=host,
            is_nvr=bool(host.is_nvr),
            is_hub=bool(host.is_hub),
            model=host.model,
            name=host.nvr_name,
            channels=channels,
            mac_address=host.mac_address,
            uid=host.uid,
            sw_version=host.sw_version,
            firmware_update_required=bool(host.sw_version_update_required),
            port=host.port,
            use_https=host.use_https,
        )

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------
    @contextlib.asynccontextmanager
    async def connect(self, target: DeviceTarget):
        """Open a session with one device, always closing it afterwards."""

        host = self._build_host(target)
        try:
            await host.get_host_data()
        except CredentialsInvalidError as exc:
            await _close_host(host)
            raise DeviceError(
                f"Invalid credentials for {target.label}: {exc}"
            ) from exc
        except (ReolinkTimeoutError, ReolinkConnectionError) as exc:
            await _close_host(host)
            raise DeviceError(
                f"Could not reach {target.label}: {exc}. Check the address, "
                "the port and that the device is on the same network."
            ) from exc
        except LoginError as exc:
            await _close_host(host)
            raise DeviceError(f"Login failed for {target.label}: {exc}") from exc
        except ReolinkError as exc:
            await _close_host(host)
            raise DeviceError(f"Device error for {target.label}: {exc}") from exc
        except BaseException:
            # A failed login leaves the eagerly-created aiohttp session open.
            await _close_host(host)
            raise

        try:
            yield host
        finally:
            with contextlib.suppress(Exception):
                await host.logout()

    @contextlib.asynccontextmanager
    async def session(self, host_name: str):
        """Connect to the configured device identified by ``host_name``.

        ``host_name`` may be an IP address, ``host:port`` or the alias assigned
        by :meth:`list_devices`.
        """

        target = self._resolve(host_name)
        async with self.connect(target) as host:
            yield host

    def _resolve(self, host_name: str) -> DeviceTarget:
        wanted = (host_name or "").strip()
        if not wanted:
            raise DeviceError("A device host must be supplied.")
        for target in self.config.targets:
            if wanted in (target.host, target.label):
                return target
        # Fall back to treating the value as a direct address.
        from .config import _split_host_port  # local import to avoid a cycle

        target = _split_host_port(wanted)
        if not target.host:
            raise DeviceError(f"Unknown device: {host_name!r}")
        return target

    # ------------------------------------------------------------------
    # Metadata
    # ------------------------------------------------------------------
    async def list_devices(self) -> list[DeviceContext]:
        """Enumerate every configured device. Only reachable hosts are listed."""
        devices: list[DeviceContext] = []
        for target in self.config.targets:
            try:
                async with self.connect(target) as host:
                    context = await self._describe(target, host)
            except DeviceError as exc:
                _LOGGER.warning("Skipping %s: %s", target.label, exc)
                devices.append(
                    DeviceContext(
                        target=target,
                        host=None,  # type: ignore[arg-type]
                        is_nvr=False,
                        is_hub=False,
                        model=None,
                        name=None,
                        channels=[],
                        mac_address=None,
                        uid=None,
                        sw_version=None,
                        firmware_update_required=False,
                        port=target.port,
                        use_https=None,
                    )
                )
                continue
            self._cache[target.label] = context
            devices.append(context)
        return devices

    async def capabilities(self, host_name: str, channel: int | None = None) -> dict[str, Any]:
        """Report which features a device (or one of its channels) supports."""
        target = self._resolve(host_name)
        async with self.connect(target) as host:
            channels = sorted({int(ch) for ch in host.channels})
            if channel is None:
                probe: list[int | None] = [None]
            else:
                probe = [channel]

            results: dict[str, Any] = {
                "host": target.label,
                "is_nvr": bool(host.is_nvr),
                "is_hub": bool(host.is_hub),
                "model": host.model,
                "channels": channels,
            }
            for cap in _INTERESTING_CAPABILITIES:
                supported: list[int | None] = []
                for ch in probe:
                    try:
                        if host.supported(ch, cap):
                            supported.append(ch)
                    except (NotSupportedError, ReolinkError, KeyError):
                        continue
                if supported:
                    results[cap] = supported
            return results


# ----------------------------------------------------------------------
# Error translation
# ----------------------------------------------------------------------
def describe_error(exc: BaseException) -> str:
    """Turn a reolink-aio exception into an actionable message."""

    if isinstance(exc, NotSupportedError):
        return f"Not supported by this device or channel: {exc}"
    if isinstance(exc, InvalidParameterError):
        return f"Invalid parameter for this device: {exc}"
    if isinstance(exc, CredentialsInvalidError):
        return f"Invalid credentials: {exc}"
    if isinstance(exc, LoginError):
        return f"Login failed: {exc}"
    if isinstance(exc, ReolinkTimeoutError):
        return f"Device timed out: {exc}"
    if isinstance(exc, ReolinkConnectionError):
        return f"Connection failed: {exc}"
    if isinstance(exc, UnexpectedDataError):
        return f"Unexpected response from device: {exc}"
    if isinstance(exc, ReolinkError):
        return f"Device error: {exc}"
    if isinstance(exc, asyncio.TimeoutError):
        return "Timed out waiting for the device."
    return f"{type(exc).__name__}: {exc}"
