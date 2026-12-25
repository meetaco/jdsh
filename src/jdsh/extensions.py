"""Inspect and request installation of JDownloader extensions."""

import re
from typing import Any, Dict

from .errors import ServiceError

# JDownloader extension IDs are short lowercase names such as "eventscripter" or
# "folderwatch". Keep validation permissive but free of whitespace/URL syntax.
_EXTENSION_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def extension_id(value: Any) -> str:
    """Validate one JDownloader extension ID such as ``eventscripter``."""
    if not isinstance(value, str):
        raise ValueError(f"Invalid extension ID {value!r}: expected text")
    text = value.strip()
    if not _EXTENSION_ID_PATTERN.fullmatch(text):
        raise ValueError(
            f"Invalid extension ID {value!r}: use letters, digits, '.', '_' or '-' (for example eventscripter)"
        )
    return text


def _is_installed(device, ext_id: str) -> bool:
    ext_id = extension_id(ext_id)
    result = device.action("/extensions/isInstalled", [ext_id])
    if not isinstance(result, bool):
        raise ServiceError(f"JDownloader returned an invalid install status for extension {ext_id!r}")
    return result


def get_extension_status(device, ext_id: str) -> Dict[str, Any]:
    """Report whether one extension is installed."""
    ext_id = extension_id(ext_id)
    return {"id": ext_id, "installed": _is_installed(device, ext_id)}


def describe_extension(device, ext_id: str) -> Dict[str, Any]:
    """Return the install status plus ``enabled`` (``None`` when unknown)."""
    payload = get_extension_status(device, ext_id)
    payload["enabled"] = None
    if payload["installed"]:
        try:
            payload["enabled"] = get_extension_enabled(device, ext_id)
        except Exception:
            pass  # unknown: do not fail the install check
    return payload


def install_extension(device, ext_id: str, *, restart: bool = False) -> Dict[str, Any]:
    """Request installation of one extension, optionally restarting to apply it.

    JDownloader only queues the request; the updater installs the extension on its
    next update run, which ``update/restartAndUpdate`` triggers. The API accepts
    unknown IDs too, so callers should confirm with ``get_extension_status``.
    """
    ext_id = extension_id(ext_id)
    if _is_installed(device, ext_id):
        return {"id": ext_id, "installed": True, "action": "already-installed", "restartRequired": False}

    accepted = device.action("/extensions/install", [ext_id])
    if accepted is not True:
        raise ServiceError(f"JDownloader did not accept the install request for extension {ext_id!r}")

    payload = {"id": ext_id, "installed": False, "action": "requested", "restartRequired": True}
    if restart:
        try:
            device.action("/update/restartAndUpdate", [])
        except Exception as error:
            # The install request is already queued. JDownloader may drop the
            # connection while restarting, so do not claim the whole command failed.
            raise ServiceError(
                f"Install request for extension {ext_id!r} was accepted, but the restart request failed or the "
                f"connection dropped ({error}). JDownloader may be restarting; wait a few minutes, then run "
                f"'jd extensions status {ext_id}'. Do not repeat --restart unless the extension is still missing."
            ) from error
        payload["action"] = "restarting"
        payload["restartRequired"] = False
    return payload


def _api_extension_key(device, ext_id: str) -> str:
    """Resolve the identifier ``/extensions/isEnabled`` and ``setEnabled`` expect.

    ``install`` and ``isInstalled`` take the short ID (``eventscripter``), but the
    enabled/setEnabled calls may be keyed by the extension's class name as listed
    by ``/extensions/list`` (for example
    ``org.jdownloader.extensions.eventscripter.EventScripterExtension``). Use the
    listed ID when exactly one entry matches, otherwise fall back to the short ID.
    """
    try:
        listed = device.action("/extensions/list", [{}])
    except Exception:
        return ext_id
    if not isinstance(listed, list):
        return ext_id
    wanted = ext_id.casefold()
    matches = []
    for item in listed:
        key = item.get("id") if isinstance(item, dict) else None
        if isinstance(key, str) and (key.casefold() == wanted or wanted in key.casefold().split(".")):
            matches.append(key)
    return matches[0] if len(matches) == 1 else ext_id


def get_extension_enabled(device, ext_id: str) -> bool:
    """Report whether one installed extension is enabled (``/extensions/isEnabled``)."""
    ext_id = extension_id(ext_id)
    result = device.action("/extensions/isEnabled", [_api_extension_key(device, ext_id)])
    if not isinstance(result, bool):
        raise ServiceError(f"JDownloader returned an invalid enabled status for extension {ext_id!r}")
    return result


def set_extension_enabled(device, ext_id: str, enabled: bool) -> Dict[str, Any]:
    """Enable or disable one installed extension.

    The extension must already be installed (``jd extensions install``). The state
    is read back afterwards. JDownloader may apply the change only after a restart,
    so a state that has not changed yet is reported as ``pending`` with
    ``restartRequired`` instead of being treated as a failure.
    """
    ext_id = extension_id(ext_id)
    enabled = bool(enabled)
    if not _is_installed(device, ext_id):
        raise ServiceError(
            f"Extension {ext_id!r} is not installed; run 'jd extensions install {ext_id}' first"
        )
    if get_extension_enabled(device, ext_id) == enabled:
        return {"id": ext_id, "installed": True, "enabled": enabled, "action": "unchanged", "restartRequired": False}

    device.action("/extensions/setEnabled", [_api_extension_key(device, ext_id), enabled])
    if get_extension_enabled(device, ext_id) == enabled:
        return {
            "id": ext_id, "installed": True, "enabled": enabled,
            "action": "enabled" if enabled else "disabled", "restartRequired": False,
        }
    return {"id": ext_id, "installed": True, "enabled": not enabled, "action": "pending", "restartRequired": True}
