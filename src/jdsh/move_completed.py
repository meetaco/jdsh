"""Configure JDownloader incomplete/completed download directory automation."""

import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from . import extensions
from .errors import ServiceError
from .move_completed_script import (
    CONFIG_COMMENT_PREFIX,
    EXTRACTION_SCRIPT_MARKER,
    MANAGED_SCRIPT_MARKER,
    build_event_script,
    build_extraction_script,
    validate_directory_pair as validate_directory_pair,
)

GENERAL_SETTINGS_INTERFACE = "org.jdownloader.settings.GeneralSettings"
EVENT_SCRIPTER_INTERFACE = "org.jdownloader.extensions.eventscripter.EventScripterConfig"

DEFAULT_DOWNLOAD_FOLDER_KEY = "DefaultDownloadFolder"
CLEANUP_AFTER_DOWNLOAD_KEY = "CleanupAfterDownloadAction"
CLEANUP_NEVER = "NEVER"

EVENT_SCRIPTER_ENABLED_KEY = "Enabled"
EVENT_SCRIPTER_SCRIPTS_KEY = "Scripts"

MANAGED_SCRIPT_NAME = "jdsh: move completed packages"
EVENT_TRIGGER_PACKAGE_FINISHED = "ON_PACKAGE_FINISHED"
EXTRACTION_SCRIPT_NAME = "jdsh: move extracted files"
EVENT_TRIGGER_ARCHIVE_EXTRACTED = "ON_ARCHIVE_EXTRACTED"
EVENT_SCRIPTER_EXTENSION_ID = "eventscripter"


def _is_managed_script(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    script = entry.get("script")
    return isinstance(script, str) and MANAGED_SCRIPT_MARKER in script


def _is_extraction_script(entry: Any) -> bool:
    return _is_managed_script(entry) and EXTRACTION_SCRIPT_MARKER in entry["script"]


def parse_managed_script_config(script_text: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(script_text, str):
        return None
    for line in script_text.splitlines():
        if line.startswith(CONFIG_COMMENT_PREFIX):
            raw = line[len(CONFIG_COMMENT_PREFIX):].strip()
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                return None
            if isinstance(parsed, dict):
                return {
                    "incomplete": parsed.get("incomplete"),
                    "completed": parsed.get("completed"),
                    "includeArchives": bool(parsed.get("includeArchives", False)),
                    "afterExtraction": bool(parsed.get("afterExtraction", False)),
                }
            return None
    return None


def _query_config_entries(device, interface_name: str, *, include_extensions: bool = False) -> List[Dict[str, Any]]:
    result = device.action(
        "/config/query",
        [{
            "configInterface": interface_name,
            "defaultValues": False,
            "description": False,
            "enumInfo": False,
            "includeExtensions": include_extensions,
            "pattern": "",
            "values": True,
        }],
    )
    if not isinstance(result, list):
        raise ServiceError(f"JDownloader returned an invalid config query response for {interface_name}")
    if any(not isinstance(item, dict) for item in result):
        raise ServiceError(f"JDownloader returned a malformed config entry for {interface_name}")
    return result


def _find_entry(entries: List[Dict[str, Any]], key_name: str) -> Optional[Dict[str, Any]]:
    target = key_name.casefold()
    for entry in entries:
        key = entry.get("key")
        if isinstance(key, str) and key.casefold() == target:
            return entry
    return None


def _query_general_settings(device) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Return the (DefaultDownloadFolder, CleanupAfterDownloadAction) entries."""
    entries = _query_config_entries(device, GENERAL_SETTINGS_INTERFACE, include_extensions=False)
    return (
        _find_entry(entries, DEFAULT_DOWNLOAD_FOLDER_KEY),
        _find_entry(entries, CLEANUP_AFTER_DOWNLOAD_KEY),
    )


def _query_event_scripter(device) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Return the Event Scripter (Scripts, Enabled) entries."""
    entries = _query_config_entries(device, EVENT_SCRIPTER_INTERFACE, include_extensions=True)
    return (
        _find_entry(entries, EVENT_SCRIPTER_SCRIPTS_KEY),
        _find_entry(entries, EVENT_SCRIPTER_ENABLED_KEY),
    )


def _set_config_entry(device, entry: Dict[str, Any], value: Any, description: str) -> None:
    interface_name = entry.get("interfaceName")
    key = entry.get("key")
    storage = entry.get("storage")
    if not isinstance(interface_name, str) or not isinstance(key, str):
        raise ServiceError(f"JDownloader config entry for {description} is missing interface or key")
    storage_param = storage if isinstance(storage, str) and storage else None
    result = device.action("/config/set", [interface_name, storage_param, key, value])
    if result is False:
        raise ServiceError(f"JDownloader did not accept the config update for {description}")


def _extract_scripts(entry: Dict[str, Any]) -> List[Dict[str, Any]]:
    value = entry.get("value")
    if value is None:
        return []
    if not isinstance(value, list):
        raise ServiceError("JDownloader Event Scripter 'scripts' setting has an unexpected format")
    return [dict(item) if isinstance(item, dict) else item for item in value]


def _extension_enabled_fallback(device) -> Optional[bool]:
    """Read the Event Scripter enabled flag from the extensions API.

    Some JDownloader builds do not expose an ``Enabled`` config key for the
    extension, so the config query cannot tell whether it is switched on. Return
    ``None`` when the extensions API cannot answer either.
    """
    try:
        return extensions.get_extension_enabled(device, EVENT_SCRIPTER_EXTENSION_ID)
    except Exception:
        return None


def _event_scripter_enabled(device, scripts_entry, enabled_entry) -> Optional[bool]:
    """Read the enabled flag from the config key, else from the extensions API."""
    if enabled_entry is not None:
        return bool(enabled_entry.get("value"))
    if scripts_entry is None:
        return None
    return _extension_enabled_fallback(device)


def _upsert_managed_scripts(scripts: List[Any], new_entries: List[Dict[str, Any]]) -> List[Any]:
    """Return ``scripts`` with exactly ``new_entries`` as the managed entries.

    Each takes the position and ID of the first existing entry of its kind, or
    is appended. Other managed entries are dropped; user scripts are kept.
    """
    pending = {_is_extraction_script(entry): entry for entry in new_entries}
    updated: List[Any] = []
    for item in scripts:
        if not _is_managed_script(item):
            updated.append(item)
            continue
        entry = pending.pop(_is_extraction_script(item), None)
        if entry is not None:
            preserved_id = item.get("id")
            updated.append(entry if preserved_id is None else dict(entry, id=preserved_id))
    return updated + list(pending.values())


def _apply_config_updates(device, updates: List[Tuple[Dict[str, Any], Any, Any, str]]) -> None:
    """Write (entry, previous, new, description) updates; restore applied ones on failure.

    A write that fails without an answer from JDownloader may still have been
    applied, so it is restored too. Settings that cannot be restored are named
    in the raised error.
    """
    applied: List[Tuple[Dict[str, Any], Any, str]] = []
    try:
        for entry, previous_value, new_value, description in updates:
            try:
                _set_config_entry(device, entry, new_value, description)
            except ServiceError:
                raise  # Refused or invalid: nothing was written.
            except Exception:
                applied.append((entry, previous_value, description))
                raise
            applied.append((entry, previous_value, description))
    except Exception as error:
        unrestored = []
        for entry, previous_value, description in reversed(applied):
            try:
                _set_config_entry(device, entry, previous_value, f"rollback {description}")
            except Exception:
                logging.getLogger(__name__).debug("Rollback of %s failed", description, exc_info=True)
                unrestored.append(description)
        if unrestored:
            raise ServiceError(
                f"{error}. Rollback also failed, so these settings may still have their new values: "
                f"{', '.join(unrestored)}. Check them in JDownloader before retrying."
            ) from error
        raise


def get_move_completed_status(device) -> Dict[str, Any]:
    """Read current GeneralSettings and JDSH-managed Event Scripter move rule."""
    default_folder_entry, cleanup_entry = _query_general_settings(device)

    scripts_entry, enabled_entry = _query_event_scripter(device)

    event_scripter_installed = scripts_entry is not None
    event_scripter_enabled = _event_scripter_enabled(device, scripts_entry, enabled_entry)

    scripts = _extract_scripts(scripts_entry) if scripts_entry is not None else []
    managed_entry = next((item for item in scripts
                          if _is_managed_script(item) and not _is_extraction_script(item)), None)
    extraction_entry = next((item for item in scripts if _is_extraction_script(item)), None)

    parsed = parse_managed_script_config(managed_entry.get("script")) if managed_entry else None
    script_enabled = bool(managed_entry.get("enabled", False)) if managed_entry else False
    trigger_matches = (
        managed_entry.get("eventTrigger") == EVENT_TRIGGER_PACKAGE_FINISHED
        if managed_entry is not None
        else False
    )
    after_extraction = bool(parsed and parsed["afterExtraction"])
    extraction_active = not after_extraction or bool(
        extraction_entry is not None and extraction_entry.get("enabled")
        and extraction_entry.get("eventTrigger") == EVENT_TRIGGER_ARCHIVE_EXTRACTED
    )
    configured = (
        managed_entry is not None
        and extraction_active
        and script_enabled
        and trigger_matches
        and event_scripter_enabled is not False
    )

    inactive_reason = None
    if managed_entry is not None and not configured:
        if event_scripter_enabled is False:
            inactive_reason = "Event Scripter extension is disabled"
        elif not script_enabled:
            inactive_reason = "managed script is disabled"
        elif not trigger_matches:
            inactive_reason = f"unexpected eventTrigger ({managed_entry.get('eventTrigger')!r})"
        elif not extraction_active:
            inactive_reason = "after-extraction script is missing or disabled"

    return {
        "configured": configured,
        "inactiveReason": inactive_reason,
        "incompleteDirectory": parsed["incomplete"] if parsed else None,
        "completedDirectory": parsed["completed"] if parsed else None,
        "includeArchives": parsed["includeArchives"] if parsed else False,
        "afterExtraction": after_extraction,
        "defaultDownloadFolder": default_folder_entry.get("value") if default_folder_entry else None,
        "cleanupAfterDownload": cleanup_entry.get("value") if cleanup_entry else None,
        "eventScripterInstalled": event_scripter_installed,
        "eventScripterEnabled": event_scripter_enabled,
        "scriptName": MANAGED_SCRIPT_NAME if managed_entry is not None else None,
    }


def _build_config_updates(
    scripts_entry, existing_scripts, enabled_entry, default_folder_entry, cleanup_entry,
    incomplete: str, completed: str, *, set_default_folder: bool, preserve_history: bool,
    include_archives: bool, after_extraction: bool,
) -> List[Tuple[Dict[str, Any], Any, Any, str]]:
    """Return the (entry, previous, new, description) writes, riskiest first."""
    new_script_entry: Dict[str, Any] = {
        "name": MANAGED_SCRIPT_NAME,
        "enabled": True,
        "eventTrigger": EVENT_TRIGGER_PACKAGE_FINISHED,
        "eventTriggerSettings": {"isSynchronous": False},
        "script": build_event_script(incomplete, completed, include_archives=include_archives,
                                     after_extraction=after_extraction),
    }
    new_entries = [new_script_entry]
    if after_extraction:
        new_entries.append({
            "name": EXTRACTION_SCRIPT_NAME,
            "enabled": True,
            "eventTrigger": EVENT_TRIGGER_ARCHIVE_EXTRACTED,
            # Synchronous, so it runs before JDownloader cleans up the archive's links.
            "eventTriggerSettings": {"isSynchronous": True},
            "script": build_extraction_script(incomplete, completed),
        })
    updates: List[Tuple[Dict[str, Any], Any, Any, str]] = [
        (scripts_entry, existing_scripts, _upsert_managed_scripts(existing_scripts, new_entries),
         "EventScripter.Scripts"),
    ]
    if enabled_entry is not None and not bool(enabled_entry.get("value")):
        updates.append((enabled_entry, enabled_entry.get("value"), True, "EventScripter.Enabled"))
    if preserve_history:
        updates.append((cleanup_entry, cleanup_entry.get("value"), CLEANUP_NEVER, "CleanupAfterDownloadAction"))
    if set_default_folder:
        updates.append((default_folder_entry, default_folder_entry.get("value"), incomplete, "DefaultDownloadFolder"))
    return updates


def _enable_via_extensions_api(device) -> Tuple[Optional[bool], bool]:
    """Enable Event Scripter on builds without an ``Enabled`` config key.

    Returns (enabled state afterwards, whether a restart is recommended). An
    unknown state (``None``) is also acted on, so it cannot silently stay
    disabled. The config writes are already applied and idempotent, so a failure
    is reported with the command that finishes the job.
    """
    was_enabled = _extension_enabled_fallback(device)
    if was_enabled is True:
        return True, False
    try:
        outcome = extensions.set_extension_enabled(device, EVENT_SCRIPTER_EXTENSION_ID, True)
    except Exception as error:
        raise ServiceError(
            f"Move-completed settings were applied, but Event Scripter could not be enabled ({error}). "
            f"Run 'jd extensions enable {EVENT_SCRIPTER_EXTENSION_ID}' and restart JDownloader."
        ) from error
    enabled_after = True if outcome["action"] in ("enabled", "unchanged") else None
    return enabled_after, outcome["action"] in ("enabled", "pending")


def configure_move_completed(
    device,
    incomplete: str,
    completed: str,
    *,
    set_default_folder: bool = True,
    preserve_history: bool = True,
    include_archives: bool = False,
    after_extraction: bool = False,
) -> Dict[str, Any]:
    """Configure incomplete/completed directories via GeneralSettings and Event Scripter."""
    incomplete, completed = validate_directory_pair(incomplete, completed)
    if include_archives and after_extraction:
        raise ValueError("include_archives and after_extraction cannot be combined")

    scripts_entry, enabled_entry = _query_event_scripter(device)
    if scripts_entry is None:
        raise ServiceError(
            "JDownloader Event Scripter extension is not installed or unavailable; "
            "install/enable Event Scripter in JDownloader (jd extensions install eventscripter) before configuring move-completed"
        )

    existing_scripts = _extract_scripts(scripts_entry)
    default_folder_entry, cleanup_entry = _query_general_settings(device)

    if set_default_folder and default_folder_entry is None:
        raise ServiceError("JDownloader GeneralSettings.DefaultDownloadFolder setting was not found")
    if preserve_history and cleanup_entry is None:
        raise ServiceError("JDownloader GeneralSettings.CleanupAfterDownloadAction setting was not found")

    _apply_config_updates(device, _build_config_updates(
        scripts_entry, existing_scripts, enabled_entry, default_folder_entry, cleanup_entry,
        incomplete, completed, set_default_folder=set_default_folder,
        preserve_history=preserve_history, include_archives=include_archives, after_extraction=after_extraction,
    ))

    if enabled_entry is None:
        es_enabled_after, restart_recommended = _enable_via_extensions_api(device)
    else:
        es_enabled_after, restart_recommended = True, not bool(enabled_entry.get("value"))

    return {
        "action": "configured",
        "configured": True,
        "inactiveReason": None,
        "incompleteDirectory": incomplete,
        "completedDirectory": completed,
        "includeArchives": bool(include_archives),
        "afterExtraction": bool(after_extraction),
        "defaultDownloadFolder": incomplete if set_default_folder else (
            default_folder_entry.get("value") if default_folder_entry else None
        ),
        "defaultDownloadFolderUpdated": bool(set_default_folder),
        "cleanupAfterDownload": CLEANUP_NEVER if preserve_history else (
            cleanup_entry.get("value") if cleanup_entry else None
        ),
        "cleanupAfterDownloadUpdated": bool(preserve_history),
        "eventScripterInstalled": True,
        "eventScripterEnabled": es_enabled_after,
        "restartRecommended": restart_recommended,
        "scriptName": MANAGED_SCRIPT_NAME,
    }


def disable_move_completed(device) -> Dict[str, Any]:
    """Remove any JDSH-managed move-completed Event Scripter entry without touching user scripts."""
    scripts_entry, enabled_entry = _query_event_scripter(device)
    if scripts_entry is None:
        raise ServiceError("JDownloader Event Scripter extension is not installed or unavailable")

    existing_scripts = _extract_scripts(scripts_entry)
    remaining = [item for item in existing_scripts if not _is_managed_script(item)]
    removed = len(existing_scripts) - len(remaining)

    if removed > 0:
        _set_config_entry(device, scripts_entry, remaining, "EventScripter.Scripts")

    return {
        "action": "disabled",
        "configured": False,
        "removedScripts": removed,
        "generalSettingsUnchanged": True,
        "eventScripterInstalled": True,
        "eventScripterEnabled": _event_scripter_enabled(device, scripts_entry, enabled_entry),
        "scriptName": MANAGED_SCRIPT_NAME,
    }
