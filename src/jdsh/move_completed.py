"""Configure JDownloader incomplete/completed download directory automation."""

import json
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Dict, List, Optional, Tuple

from .download_values import directory_value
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


def _is_windows_path(path: str) -> bool:
    return PureWindowsPath(path).is_absolute() and not PurePosixPath(path).is_absolute()


def _normalize_path_key(path: str) -> Tuple[bool, str]:
    is_win = _is_windows_path(path)
    if is_win:
        return True, str(PureWindowsPath(path)).casefold()
    return False, str(PurePosixPath(path))


def validate_directory_pair(incomplete: str, completed: str) -> Tuple[str, str]:
    """Validate incomplete/completed directories without inspecting the local filesystem."""
    incomplete = directory_value(incomplete)
    completed = directory_value(completed)

    inc_win, inc_key = _normalize_path_key(incomplete)
    comp_win, comp_key = _normalize_path_key(completed)
    if inc_win != comp_win:
        raise ValueError("incomplete and completed directories must use the same path style (POSIX or Windows)")
    if inc_key == comp_key:
        raise ValueError("incomplete and completed directories must be different")
    return incomplete, completed


def build_event_script(incomplete: str, completed: str, *, include_archives: bool = False) -> str:
    """Build the JDownloader Event Scripter JS snippet for ON_PACKAGE_FINISHED."""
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
        "    if (!includeArchives) {",
        "        var links = package.getDownloadLinks();",
        "        for (var i = 0; i < links.length; i++) {",
        "            if (links[i].getArchive() != null) {",
        "                return;",
        "            }",
        "        }",
        "    }",
        "",
        "    function normalizePath(p) {",
        '        var s = String(p || "").replace(/\\\\/g, "/");',
        '        while (s.length > 1 && s.charAt(s.length - 1) === "/") {',
        '            if (/^[A-Za-z]:\\/$/.test(s)) {',
        "                break;",
        "            }",
        "            s = s.slice(0, -1);",
        "        }",
        "        return s;",
        "    }",
        "",
        "    function isWindowsPath(p) {",
        "        return /^[A-Za-z]:[\\\\/]/.test(p) || /^\\\\\\\\/.test(p);",
        "    }",
        "",
        "    var useWin = isWindowsPath(incompleteDir) || isWindowsPath(completedDir);",
        '    var sep = useWin ? "\\\\" : "/";',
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
        '        if (b === "/" || /^[a-z]:\\/$/.test(b)) {',
        "            return p.indexOf(b) === 0;",
        "        }",
        '        return p.indexOf(b + "/") === 0;',
        "    }",
        "",
        "    var srcRaw = package.getDownloadFolder();",
        "    if (!srcRaw) {",
        "        return;",
        "    }",
        "    if (!isSameOrChild(srcRaw, incompleteDir)) {",
        "        return;",
        "    }",
        "    if (isSameOrChild(srcRaw, completedDir)) {",
        "        return;",
        "    }",
        "",
        "    var srcNorm = normalizePath(srcRaw);",
        "    var incNorm = normalizePath(incompleteDir);",
        '    var rel = "";',
        "    if (srcNorm.length > incNorm.length) {",
        '        var incEndsSlash = incNorm.charAt(incNorm.length - 1) === "/";',
        "        rel = incEndsSlash ? srcNorm.slice(incNorm.length) : srcNorm.slice(incNorm.length + 1);",
        "    }",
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
        "    var moved = false;",
        "",
        "    if (rel) {",
        "        var srcPath = getPath(srcRaw);",
        "        var destPath = getPath(targetDir);",
        "        if (!srcPath.exists() || destPath.exists()) {",
        "            return;",
        "        }",
        '        var lastSlash = rel.lastIndexOf("/");',
        '        var parentRel = lastSlash >= 0 ? rel.slice(0, lastSlash) : "";',
        "        var destParent = joinOut(completedDir, parentRel);",
        "        var destParentPath = getPath(destParent);",
        "        if (!destParentPath.exists()) {",
        "            destParentPath.mkdirs();",
        "        }",
        "        moved = srcPath.moveTo(destParent);",
        "    } else {",
        "        var compPath = getPath(completedDir);",
        "        if (!compPath.exists()) {",
        "            compPath.mkdirs();",
        "        }",
        "        var pkgLinks = package.getDownloadLinks();",
        "        for (var j = 0; j < pkgLinks.length; j++) {",
        "            var lp = getPath(pkgLinks[j].getDownloadPath());",
        "            if (lp.exists()) {",
        "                var destFile = getPath(joinOut(completedDir, lp.getName()));",
        "                if (!destFile.exists()) {",
        "                    if (lp.moveTo(completedDir)) {",
        "                        moved = true;",
        "                    }",
        "                }",
        "            }",
        "        }",
        "    }",
        "",
        "    if (moved) {",
        '        callAPI("downloadsV2", "setDownloadDirectory", targetDir, [package.getUUID()]);',
        "    }",
        "})();",
    ])


def _is_managed_script(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    if entry.get("name") == MANAGED_SCRIPT_NAME:
        return True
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
    storage_param = storage if isinstance(storage, str) and storage else "null"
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

    managed_entry = None
    if scripts_entry is not None:
        for item in _extract_scripts(scripts_entry):
            if _is_managed_script(item):
                managed_entry = item
                break

    parsed = parse_managed_script_config(managed_entry.get("script")) if managed_entry else None
    configured = managed_entry is not None and bool(managed_entry.get("enabled", False))

    return {
        "configured": configured,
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
            "install/enable Event Scripter in JDownloader before configuring move-completed"
        )

    existing_scripts = _extract_scripts(scripts_entry)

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

    if set_default_folder:
        _set_config_entry(device, default_folder_entry, incomplete, "DefaultDownloadFolder")
    if preserve_history:
        _set_config_entry(device, cleanup_entry, CLEANUP_NEVER, "CleanupAfterDownloadAction")
    if enabled_entry is not None and not bool(enabled_entry.get("value")):
        _set_config_entry(device, enabled_entry, True, "EventScripter.Enabled")
    _set_config_entry(device, scripts_entry, updated_scripts, "EventScripter.Scripts")

    return {
        "action": "configured",
        "configured": True,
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
        "eventScripterEnabled": True if enabled_entry is not None else None,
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
        "eventScripterInstalled": True,
        "eventScripterEnabled": bool(enabled_entry.get("value")) if enabled_entry is not None else None,
        "scriptName": MANAGED_SCRIPT_NAME,
    }
