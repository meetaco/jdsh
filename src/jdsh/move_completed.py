"""Configure JDownloader incomplete/completed download directory automation."""

import json
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Dict, List, Optional, Tuple

from .download_values import directory_value
from . import extensions
from .errors import ServiceError

GENERAL_SETTINGS_INTERFACE = "org.jdownloader.settings.GeneralSettings"
EVENT_SCRIPTER_INTERFACE = "org.jdownloader.extensions.eventscripter.EventScripterConfig"

DEFAULT_DOWNLOAD_FOLDER_KEY = "DefaultDownloadFolder"
CLEANUP_AFTER_DOWNLOAD_KEY = "CleanupAfterDownloadAction"
CLEANUP_NEVER = "NEVER"

EVENT_SCRIPTER_ENABLED_KEY = "Enabled"
EVENT_SCRIPTER_SCRIPTS_KEY = "Scripts"

MANAGED_SCRIPT_NAME = "jdsh: move completed packages"
MANAGED_SCRIPT_MARKER = "// jdsh-managed: move-completed"
CONFIG_COMMENT_PREFIX = "// jdsh-move-completed-config: "
EVENT_TRIGGER_PACKAGE_FINISHED = "ON_PACKAGE_FINISHED"
EVENT_SCRIPTER_EXTENSION_ID = "eventscripter"


def _is_windows_path(path: str) -> bool:
    return PureWindowsPath(path).is_absolute() and not PurePosixPath(path).is_absolute()


def _parse_and_validate_directory(path: str, label: str) -> Tuple[bool, Any, str]:
    raw = directory_value(path)
    is_win = _is_windows_path(raw)
    parsed = PureWindowsPath(raw) if is_win else PurePosixPath(raw)
    if ".." in parsed.parts:
        raise ValueError(f"{label} directory must not contain '..' path segments")
    if len(parsed.parts) <= 1:
        raise ValueError(f"{label} directory must not be a filesystem root")
    normalized = str(parsed)
    return is_win, parsed, normalized


def _is_same_or_child(child_parts: Tuple[str, ...], parent_parts: Tuple[str, ...]) -> bool:
    return len(child_parts) >= len(parent_parts) and child_parts[:len(parent_parts)] == parent_parts


def validate_directory_pair(incomplete: str, completed: str) -> Tuple[str, str]:
    """Validate and normalize incomplete/completed directories without local FS checks."""
    inc_win, inc_parsed, inc_norm = _parse_and_validate_directory(incomplete, "incomplete")
    comp_win, comp_parsed, comp_norm = _parse_and_validate_directory(completed, "completed")

    if inc_win != comp_win:
        raise ValueError("incomplete and completed directories must use the same path style (POSIX or Windows)")

    if inc_win:
        inc_parts = tuple(part.casefold() for part in inc_parsed.parts)
        comp_parts = tuple(part.casefold() for part in comp_parsed.parts)
    else:
        inc_parts = inc_parsed.parts
        comp_parts = comp_parsed.parts

    if inc_parts == comp_parts:
        raise ValueError("incomplete and completed directories must be different")
    if _is_same_or_child(inc_parts, comp_parts) or _is_same_or_child(comp_parts, inc_parts):
        raise ValueError(
            "incomplete and completed directories must not overlap (neither may be inside the other)"
        )
    return inc_norm, comp_norm


def build_event_script(incomplete: str, completed: str, *, include_archives: bool = False) -> str:
    """Build the JDownloader Event Scripter JS snippet for ON_PACKAGE_FINISHED."""
    incomplete, completed = validate_directory_pair(incomplete, completed)
    config_meta = {
        "incomplete": incomplete,
        "completed": completed,
        "includeArchives": bool(include_archives),
    }
    meta_json = json.dumps(config_meta, sort_keys=True, ensure_ascii=True)
    inc_literal = json.dumps(incomplete, ensure_ascii=True)
    comp_literal = json.dumps(completed, ensure_ascii=True)
    archives_literal = "true" if include_archives else "false"

    return "\n".join([
        MANAGED_SCRIPT_MARKER,
        f"{CONFIG_COMMENT_PREFIX}{meta_json}",
        "(function() {",
        f"    var incompleteDir = {inc_literal};",
        f"    var completedDir = {comp_literal};",
        f"    var includeArchives = {archives_literal};",
        "",
        "    if (!package || !package.isFinished()) {",
        "        return;",
        "    }",
        "    var pkgLinks = package.getDownloadLinks();",
        "    if (!pkgLinks || pkgLinks.length === 0) {",
        "        return;",
        "    }",
        "    if (!includeArchives) {",
        "        for (var i = 0; i < pkgLinks.length; i++) {",
        "            if (pkgLinks[i].getArchive() != null) {",
        "                return;",
        "            }",
        "        }",
        "    }",
        "",
        "    function isWindowsPath(p) {",
        "        return /^[A-Za-z]:[\\\\/]/.test(p) || /^\\\\\\\\/.test(p);",
        "    }",
        "",
        "    var useWin = isWindowsPath(incompleteDir) || isWindowsPath(completedDir);",
        '    var sep = useWin ? "\\\\" : "/";',
        "",
        "    function normalizePath(p) {",
        '        var s = String(p || "").replace(/\\\\/g, "/");',
        '        var unc = useWin && s.indexOf("//") === 0;',
        '        s = s.replace(/\\/{2,}/g, "/");',
        "        if (unc) {",
        '            s = "/" + s;',
        "        }",
        '        while (s.length > 1 && s.charAt(s.length - 1) === "/") {',
        '            if (/^[A-Za-z]:\\/$/.test(s)) {',
        "                break;",
        "            }",
        "            s = s.slice(0, -1);",
        "        }",
        "        return s;",
        "    }",
        "",
        "    function hasParentRef(normPath) {",
        '        var segs = normPath.split("/");',
        "        for (var k = 0; k < segs.length; k++) {",
        '            if (segs[k] === "..") {',
        "                return true;",
        "            }",
        "        }",
        "        return false;",
        "    }",
        "",
        "    function keyOf(p) {",
        "        var n = normalizePath(p);",
        "        return useWin ? n.toLowerCase() : n;",
        "    }",
        "",
        "    function isSameOrChild(pathStr, baseStr) {",
        "        var p = keyOf(pathStr);",
        "        var b = keyOf(baseStr);",
        "        if (p === b) {",
        "            return true;",
        "        }",
        '        return p.indexOf(b + "/") === 0;',
        "    }",
        "",
        "    var srcRaw = package.getDownloadFolder();",
        "    if (!srcRaw) {",
        "        return;",
        "    }",
        "    var srcNorm = normalizePath(srcRaw);",
        "    if (hasParentRef(srcNorm)) {",
        "        return;",
        "    }",
        "    if (!isSameOrChild(srcRaw, incompleteDir)) {",
        "        return;",
        "    }",
        "    if (isSameOrChild(srcRaw, completedDir)) {",
        "        return;",
        "    }",
        "",
        "    var incNorm = normalizePath(incompleteDir);",
        '    var rel = srcNorm.length > incNorm.length ? srcNorm.slice(incNorm.length + 1) : "";',
        "",
        "    function joinOut(base, relative) {",
        "        var b = String(base);",
        '        while (b.length > 1 && (b.charAt(b.length - 1) === "/" || b.charAt(b.length - 1) === "\\\\")) {',
        "            if (/^[A-Za-z]:[\\\\/]$/.test(b)) {",
        "                break;",
        "            }",
        "            b = b.slice(0, -1);",
        "        }",
        "        if (!relative) {",
        "            return b;",
        "        }",
        '        var r = useWin ? relative.replace(/\\//g, "\\\\") : relative;',
        '        if (b.charAt(b.length - 1) === "/" || b.charAt(b.length - 1) === "\\\\") {',
        "            return b + r;",
        "        }",
        "        return b + sep + r;",
        "    }",
        "",
        "    var targetDir = joinOut(completedDir, rel);",
        "    var filesToMove = [];",
        "    var seenDest = {};",
        "",
        "    // Pre-flight check: collect only finished links belonging to this package",
        "    // and abort without moving anything if any destination file already exists.",
        "    for (var j = 0; j < pkgLinks.length; j++) {",
        "        var dl = pkgLinks[j];",
        "        if (!dl || (typeof dl.isFinished === \"function\" && !dl.isFinished())) {",
        "            continue;",
        "        }",
        "        var dlPath = dl.getDownloadPath();",
        "        if (!dlPath) {",
        "            continue;",
        "        }",
        "        var lp = getPath(dlPath);",
        "        if (!lp.exists()) {",
        "            continue;",
        "        }",
        "        var destFileStr = joinOut(targetDir, lp.getName());",
        "        var destKey = useWin ? destFileStr.toLowerCase() : destFileStr;",
        "        if (seenDest[destKey] || getPath(destFileStr).exists()) {",
        "            return;",
        "        }",
        "        seenDest[destKey] = true;",
        "        filesToMove.push(lp);",
        "    }",
        "",
        "    if (filesToMove.length === 0) {",
        "        return;",
        "    }",
        "",
        "    var targetDirPath = getPath(targetDir);",
        "    if (!targetDirPath.exists()) {",
        "        targetDirPath.mkdirs();",
        "    }",
        "",
        "    var allMoved = true;",
        "    for (var m = 0; m < filesToMove.length; m++) {",
        "        if (!filesToMove[m].moveTo(targetDir)) {",
        "            allMoved = false;",
        "        }",
        "    }",
        "",
        "    if (!allMoved) {",
        "        return;",
        "    }",
        "",
        "    // Remove the source subdirectory only if it is now empty (never touch shared folders).",
        "    if (rel) {",
        "        var srcPath = getPath(srcRaw);",
        "        if (srcPath.exists() && typeof srcPath.getChildren === \"function\") {",
        "            var remaining = srcPath.getChildren();",
        "            if (remaining && remaining.length === 0 && typeof srcPath.delete === \"function\") {",
        "                srcPath.delete();",
        "            }",
        "        }",
        "    }",
        "",
        '    callAPI("downloadsV2", "setDownloadDirectory", targetDir, [package.getUUID()]);',
        "})();",
    ])


def _is_managed_script(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    script = entry.get("script")
    return isinstance(script, str) and MANAGED_SCRIPT_MARKER in script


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


def get_move_completed_status(device) -> Dict[str, Any]:
    """Read current GeneralSettings and JDSH-managed Event Scripter move rule."""
    general_entries = _query_config_entries(device, GENERAL_SETTINGS_INTERFACE, include_extensions=False)
    default_folder_entry = _find_entry(general_entries, DEFAULT_DOWNLOAD_FOLDER_KEY)
    cleanup_entry = _find_entry(general_entries, CLEANUP_AFTER_DOWNLOAD_KEY)

    es_entries = _query_config_entries(device, EVENT_SCRIPTER_INTERFACE, include_extensions=True)
    scripts_entry = _find_entry(es_entries, EVENT_SCRIPTER_SCRIPTS_KEY)
    enabled_entry = _find_entry(es_entries, EVENT_SCRIPTER_ENABLED_KEY)

    event_scripter_installed = scripts_entry is not None
    event_scripter_enabled = bool(enabled_entry.get("value")) if enabled_entry is not None else None
    if enabled_entry is None and event_scripter_installed:
        event_scripter_enabled = _extension_enabled_fallback(device)

    managed_entry = None
    if scripts_entry is not None:
        for item in _extract_scripts(scripts_entry):
            if _is_managed_script(item):
                managed_entry = item
                break

    parsed = parse_managed_script_config(managed_entry.get("script")) if managed_entry else None
    script_enabled = bool(managed_entry.get("enabled", False)) if managed_entry else False
    trigger_matches = (
        managed_entry.get("eventTrigger") == EVENT_TRIGGER_PACKAGE_FINISHED
        if managed_entry is not None
        else False
    )
    configured = (
        managed_entry is not None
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

    return {
        "configured": configured,
        "inactiveReason": inactive_reason,
        "incompleteDirectory": parsed["incomplete"] if parsed else None,
        "completedDirectory": parsed["completed"] if parsed else None,
        "includeArchives": parsed["includeArchives"] if parsed else False,
        "defaultDownloadFolder": default_folder_entry.get("value") if default_folder_entry else None,
        "cleanupAfterDownload": cleanup_entry.get("value") if cleanup_entry else None,
        "eventScripterInstalled": event_scripter_installed,
        "eventScripterEnabled": event_scripter_enabled,
        "scriptName": MANAGED_SCRIPT_NAME if managed_entry is not None else None,
    }


def configure_move_completed(
    device,
    incomplete: str,
    completed: str,
    *,
    set_default_folder: bool = True,
    preserve_history: bool = True,
    include_archives: bool = False,
) -> Dict[str, Any]:
    """Configure incomplete/completed directories via GeneralSettings and Event Scripter."""
    incomplete, completed = validate_directory_pair(incomplete, completed)

    es_entries = _query_config_entries(device, EVENT_SCRIPTER_INTERFACE, include_extensions=True)
    scripts_entry = _find_entry(es_entries, EVENT_SCRIPTER_SCRIPTS_KEY)
    enabled_entry = _find_entry(es_entries, EVENT_SCRIPTER_ENABLED_KEY)
    if scripts_entry is None:
        raise ServiceError(
            "JDownloader Event Scripter extension is not installed or unavailable; "
            "install/enable Event Scripter in JDownloader (jd extensions install eventscripter) before configuring move-completed"
        )

    existing_scripts = _extract_scripts(scripts_entry)
    es_was_enabled = bool(enabled_entry.get("value")) if enabled_entry is not None else None

    general_entries = _query_config_entries(device, GENERAL_SETTINGS_INTERFACE, include_extensions=False)
    default_folder_entry = _find_entry(general_entries, DEFAULT_DOWNLOAD_FOLDER_KEY)
    cleanup_entry = _find_entry(general_entries, CLEANUP_AFTER_DOWNLOAD_KEY)

    if set_default_folder and default_folder_entry is None:
        raise ServiceError("JDownloader GeneralSettings.DefaultDownloadFolder setting was not found")
    if preserve_history and cleanup_entry is None:
        raise ServiceError("JDownloader GeneralSettings.CleanupAfterDownloadAction setting was not found")

    script_text = build_event_script(incomplete, completed, include_archives=include_archives)
    new_script_entry: Dict[str, Any] = {
        "name": MANAGED_SCRIPT_NAME,
        "enabled": True,
        "eventTrigger": EVENT_TRIGGER_PACKAGE_FINISHED,
        "eventTriggerSettings": {"isSynchronous": False},
        "script": script_text,
    }

    updated_scripts: List[Any] = []
    replaced = False
    for item in existing_scripts:
        if _is_managed_script(item):
            if not replaced:
                preserved_id = item.get("id")
                if preserved_id is not None:
                    new_script_entry["id"] = preserved_id
                updated_scripts.append(new_script_entry)
                replaced = True
        else:
            updated_scripts.append(item)
    if not replaced:
        updated_scripts.append(new_script_entry)

    # Apply the most failure-prone Event Scripter updates first and roll back
    # previously applied writes if a later /config/set fails.
    applied: List[Tuple[Dict[str, Any], Any, str]] = []
    updates: List[Tuple[Dict[str, Any], Any, Any, str]] = [
        (scripts_entry, existing_scripts, updated_scripts, "EventScripter.Scripts"),
    ]
    enable_es_changed = enabled_entry is not None and not bool(enabled_entry.get("value"))
    if enable_es_changed:
        updates.append((enabled_entry, enabled_entry.get("value"), True, "EventScripter.Enabled"))
    if preserve_history:
        updates.append((cleanup_entry, cleanup_entry.get("value"), CLEANUP_NEVER, "CleanupAfterDownloadAction"))
    if set_default_folder:
        updates.append((default_folder_entry, default_folder_entry.get("value"), incomplete, "DefaultDownloadFolder"))

    try:
        for entry, previous_value, new_value, description in updates:
            _set_config_entry(device, entry, new_value, description)
            applied.append((entry, previous_value, description))
    except Exception:
        for entry, previous_value, description in reversed(applied):
            try:
                _set_config_entry(device, entry, previous_value, f"rollback {description}")
            except Exception:
                pass
        raise

    # Builds without an ``Enabled`` config key: use the extensions API instead.
    # The config writes above are already applied and idempotent, so a failure
    # here is reported with the command that finishes the job. An unknown state
    # (``None``) is also acted on, so it cannot silently stay disabled.
    es_enabled_after: Optional[bool] = True if enabled_entry is not None else None
    if enabled_entry is None:
        es_was_enabled = _extension_enabled_fallback(device)
        es_enabled_after = es_was_enabled
        if es_was_enabled is not True:
            try:
                outcome = extensions.set_extension_enabled(device, EVENT_SCRIPTER_EXTENSION_ID, True)
            except Exception as error:
                raise ServiceError(
                    f"Move-completed settings were applied, but Event Scripter could not be enabled ({error}). "
                    f"Run 'jd extensions enable {EVENT_SCRIPTER_EXTENSION_ID}' and restart JDownloader."
                ) from error
            es_enabled_after = True if outcome["action"] in ("enabled", "unchanged") else None
            enable_es_changed = outcome["action"] in ("enabled", "pending")
            es_was_enabled = False if enable_es_changed else es_was_enabled

    return {
        "action": "configured",
        "configured": True,
        "inactiveReason": None,
        "incompleteDirectory": incomplete,
        "completedDirectory": completed,
        "includeArchives": bool(include_archives),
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
        "restartRecommended": bool(enable_es_changed and es_was_enabled is False),
        "scriptName": MANAGED_SCRIPT_NAME,
    }


def disable_move_completed(device) -> Dict[str, Any]:
    """Remove any JDSH-managed move-completed Event Scripter entry without touching user scripts."""
    es_entries = _query_config_entries(device, EVENT_SCRIPTER_INTERFACE, include_extensions=True)
    scripts_entry = _find_entry(es_entries, EVENT_SCRIPTER_SCRIPTS_KEY)
    enabled_entry = _find_entry(es_entries, EVENT_SCRIPTER_ENABLED_KEY)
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
        "eventScripterEnabled": bool(enabled_entry.get("value")) if enabled_entry is not None else None,
        "scriptName": MANAGED_SCRIPT_NAME,
    }
