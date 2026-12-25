"""Read and change how many downloads and connections JDownloader opens."""

from .errors import ServiceError
from .move_completed import (GENERAL_SETTINGS_INTERFACE, _apply_config_updates,
                             _find_entry, _query_config_entries)

# JDownloader's own upper bound for all three settings.
MAX_COUNT = 20
KEYS = {
    "maxDownloads": "MaxSimultaneDownloads",
    "maxPerHost": "MaxSimultaneDownloadsPerHost",
    "perHostEnabled": "MaxDownloadsPerHostEnabled",
    "chunksPerFile": "MaxChunksPerFile",
}


def count_value(value):
    if not (value.isascii() and value.isdecimal()) or not 1 <= int(value) <= MAX_COUNT:
        raise ValueError(f"must be a whole number from 1 to {MAX_COUNT}")
    return int(value)


def per_host_value(value):
    text = value.strip().lower()
    return "off" if text == "off" else count_value(text)


def _entries(device):
    entries = _query_config_entries(device, GENERAL_SETTINGS_INTERFACE)
    found = {name: _find_entry(entries, key) for name, key in KEYS.items()}
    if any(entry is None for entry in found.values()):
        raise ServiceError("JDownloader did not report its connection settings")
    return found


def get_connection_limits(device):
    return {name: entry.get("value") for name, entry in _entries(device).items()}


def set_connection_limits(device, *, max_downloads=None, per_host=None, chunks=None):
    """Change only the given settings; ``per_host`` "off" keeps the stored number."""
    entries = _entries(device)
    wanted = {"maxDownloads": max_downloads, "chunksPerFile": chunks}
    if per_host == "off":
        wanted["perHostEnabled"] = False
    elif per_host is not None:
        wanted.update(maxPerHost=per_host, perHostEnabled=True)
    _apply_config_updates(device, [
        (entries[name], entries[name].get("value"), value, KEYS[name])
        for name, value in wanted.items() if value is not None
    ])
    return get_connection_limits(device)
