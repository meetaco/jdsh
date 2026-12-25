"""Read and change JDownloader's global download speed limit."""

import re

from .errors import ServiceError
from .move_completed import GENERAL_SETTINGS_INTERFACE, _find_entry, _query_config_entries, _set_config_entry

LIMIT_KEY = "DownloadSpeedLimit"
ENABLED_KEY = "DownloadSpeedLimitEnabled"
MAX_LIMIT = (1 << 31) - 1
_UNITS = {"": 1, "k": 1024, "m": 1024 ** 2, "g": 1024 ** 3}


def speed_value(value):
    """Return "off" or bytes per second from text such as 500k, 2M or 1.5MB/s."""
    text = value.strip().lower()
    if text == "off":
        return "off"
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*(?:([kmg])(?:i?b)?|b)?(?:/s)?", text)
    if match is None:
        raise ValueError("speed limit must be 'off' or a size such as 500k, 2M or 1.5G (per second)")
    result = int(float(match.group(1)) * _UNITS[match.group(2) or ""])
    if not 1 <= result <= MAX_LIMIT:
        raise ValueError(f"speed limit must be between 1 and {MAX_LIMIT} bytes per second")
    return result


def _entries(device):
    entries = _query_config_entries(device, GENERAL_SETTINGS_INTERFACE)
    limit, enabled = _find_entry(entries, LIMIT_KEY), _find_entry(entries, ENABLED_KEY)
    if limit is None or enabled is None:
        raise ServiceError("JDownloader did not report its speed limit settings")
    return limit, enabled


def get_speed_limit(device):
    limit, enabled = _entries(device)
    return {"enabled": bool(enabled.get("value")), "bytesPerSecond": limit.get("value")}


def set_speed_limit(device, value):
    """Apply "off" (the stored limit is kept) or a limit in bytes per second."""
    limit, enabled = _entries(device)
    if value != "off":
        _set_config_entry(device, limit, value, "download speed limit")
    _set_config_entry(device, enabled, value != "off", "speed limit switch")
    return get_speed_limit(device)
