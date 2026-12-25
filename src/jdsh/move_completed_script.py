"""Directory validation and Event Scripter JavaScript for move-completed; no API calls."""

import json
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Tuple

from .download_values import directory_value

MANAGED_SCRIPT_MARKER = "// jdsh-managed: move-completed"
CONFIG_COMMENT_PREFIX = "// jdsh-move-completed-config: "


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
