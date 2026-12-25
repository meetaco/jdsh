"""Read and change JDownloader's global download speed limit."""

import re

from .diagnostics import is_controller_paused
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
    # Check the float first: an enormous number becomes inf, which int() rejects
    # with an error argparse does not turn into a usage message.
    result = float(match.group(1)) * _UNITS[match.group(2) or ""]
    if not 1 <= result < MAX_LIMIT + 1:
        raise ValueError(f"speed limit must be between 1 and {MAX_LIMIT} bytes per second")
    return int(result)


def _entries(device):
    entries = _query_config_entries(device, GENERAL_SETTINGS_INTERFACE)
    limit, enabled = _find_entry(entries, LIMIT_KEY), _find_entry(entries, ENABLED_KEY)
    if limit is None or enabled is None:
        raise ServiceError("JDownloader did not report its speed limit settings")
    return limit, enabled


def _is_paused(device):
    return is_controller_paused(device.downloadcontroller.get_current_state())


def get_speed_limit(device):
    """While paused, the values are JDownloader's temporary pause speed."""
    limit, enabled = _entries(device)
    value, switch = limit.get("value"), enabled.get("value")
    if not isinstance(switch, bool) or not (value is None or type(value) is int):
        raise ServiceError("JDownloader reported unreadable speed limit settings")
    return {"enabled": switch, "bytesPerSecond": value, "paused": _is_paused(device)}


def set_speed_limit(device, value):
    """Apply "off" (the stored limit is kept) or a limit in bytes per second."""
    # Pausing stores a temporary speed in these settings and restores the old
    # ones afterwards, so a change now would be lost or would undo the pause.
    if _is_paused(device):
        raise ServiceError("Cannot change the speed limit while paused; run 'jd pause off' first")
    limit, enabled = _entries(device)
    if value != "off":
        _set_config_entry(device, limit, value, "download speed limit")
    _set_config_entry(device, enabled, value != "off", "speed limit switch")
    return get_speed_limit(device)
