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


def get_extension_enabled(device, ext_id: str) -> bool:
    """Report whether one installed extension is enabled (``/extensions/isEnabled``)."""
    ext_id = extension_id(ext_id)
    result = device.action("/extensions/isEnabled", [ext_id])
    if not isinstance(result, bool):
        raise ServiceError(f"JDownloader returned an invalid enabled status for extension {ext_id!r}")
    return result


def set_extension_enabled(device, ext_id: str, enabled: bool) -> Dict[str, Any]:
    """Enable or disable one installed extension and verify the result.

    The extension must already be installed (``jd extensions install``). The
    state is read back afterwards because JDownloader's reply to ``setEnabled``
    does not say whether the change took effect.
    """
    ext_id = extension_id(ext_id)
    if not _is_installed(device, ext_id):
        raise ServiceError(
            f"Extension {ext_id!r} is not installed; run 'jd extensions install {ext_id}' first"
        )
    if get_extension_enabled(device, ext_id) is enabled:
        return {"id": ext_id, "installed": True, "enabled": enabled, "action": "unchanged"}

    device.action("/extensions/setEnabled", [ext_id, enabled])
    if get_extension_enabled(device, ext_id) is not enabled:
        raise ServiceError(
            f"JDownloader did not {'enable' if enabled else 'disable'} extension {ext_id!r}; "
            "check the JDownloader logs"
        )
    return {"id": ext_id, "installed": True, "enabled": enabled, "action": "enabled" if enabled else "disabled"}
