"""Origin of Guard events and gateway requests: device, host, OS, client.

Every value is computed locally, sanitized and length-capped before it
leaves the machine. Failures return None/empty so a hook never breaks.
"""
from __future__ import annotations

import platform
import re
from functools import lru_cache

from conduct_cli import origin_constants as C

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_NON_HEADER = re.compile(r"[^\x20-\x7e]")


def sanitize(value, limit: int) -> str | None:
    """Strip control characters and surrounding space; cap to ``limit``."""
    if not isinstance(value, str):
        return None
    cleaned = _CONTROL.sub("", value).strip()[:limit].strip()
    return cleaned or None


def header_value(value) -> str | None:
    """Printable ASCII only: HTTP clients reject other header bytes."""
    if not isinstance(value, str):
        return None
    cleaned = _NON_HEADER.sub("", value).strip()
    return cleaned or None


def _major_minor(release: str) -> str:
    match = re.match(r"(\d+)(?:\.(\d+))?", release or "")
    if not match:
        return release or ""
    return match[1] + (f".{match[2]}" if match[2] else "")


def format_os(system: str, release: str, machine: str, *,
              mac_release: str = "", win_version: str = "") -> str | None:
    """'macOS 15.5 arm64', 'Linux 6.8 x86_64', 'Windows 11'."""
    if system == "Darwin":
        text = " ".join(p for p in ("macOS", mac_release or release, machine) if p)
    elif system == "Linux":
        text = " ".join(p for p in ("Linux", _major_minor(release), machine) if p)
    elif system == "Windows":
        build = win_version.split(".")[-1] if win_version else ""
        name = "11" if release == "10" and build.isdigit() and int(build) >= C.WINDOWS_11_BUILD else release
        text = " ".join(p for p in ("Windows", name) if p)
    else:
        text = " ".join(p for p in (system, release, machine) if p)
    return sanitize(text, C.OS_INFO_MAX)


@lru_cache(maxsize=1)
def os_info() -> str | None:
    try:
        system = platform.system()
        return format_os(
            system, platform.release(), platform.machine(),
            mac_release=platform.mac_ver()[0] if system == "Darwin" else "",
            win_version=platform.version() if system == "Windows" else "",
        )
    except (OSError, ValueError):
        return None


def hostname() -> str | None:
    try:
        return sanitize(platform.node(), C.HOSTNAME_MAX)
    except OSError:
        return None


@lru_cache(maxsize=1)
def client_version() -> str | None:
    try:
        from importlib.metadata import PackageNotFoundError, version
        return sanitize(version(C.DIST_NAME), C.CLIENT_VERSION_MAX)
    except (ImportError, PackageNotFoundError, ValueError):
        return None


def device_id() -> str | None:
    """The discovery/scan-sync device id (~/.conduct/discovery-device-id)."""
    try:
        from conduct_cli.guard_commands.inventory import device_id as _device_id
        return _device_id()
    except (OSError, ValueError):
        return None


def event_fields() -> dict:
    """Contract fields for hook event payloads."""
    return {
        C.FIELD_HOSTNAME: hostname(),
        C.FIELD_OS_INFO: os_info(),
        C.FIELD_DEVICE_ID: device_id(),
        C.FIELD_CLIENT_VERSION: client_version(),
    }


def gateway_headers() -> dict[str, str]:
    """Origin headers for model requests; empty values are omitted."""
    values = {
        C.HEADER_DEVICE_ID: device_id(),
        C.HEADER_HOSTNAME: header_value(hostname()),
        C.HEADER_OS: header_value(os_info()),
    }
    return {name: value for name, value in values.items() if value}
