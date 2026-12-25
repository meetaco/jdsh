"""Directory validation and Event Scripter JavaScript for move-completed; no API calls."""

import json
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Tuple

from .download_values import directory_value

MANAGED_SCRIPT_MARKER = "// jdsh-managed: move-completed"
# Contains MANAGED_SCRIPT_MARKER, so both entries count as managed.
EXTRACTION_SCRIPT_MARKER = f"{MANAGED_SCRIPT_MARKER}-extracted"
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


# Path, notice and move helpers shared by both event scripts.
_HELPERS = [
    "    var noticePkg = null;",
    "    function hasNotice() {",
    '        return !!noticePkg && String(noticePkg.getComment() || "").indexOf("[jdsh] move-completed: ") >= 0;',
    "    }",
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
    "    // Failures go to the JDownloader log and the package comment (jd show ID),",
    "    // because an event script has no other way to report them.",
    "    var noticePrefix = \"[jdsh] move-completed: \";",
    "    function setNotice(message) {",
    "        if (message) {",
    "            log(noticePrefix + message);",
    "        }",
    "        if (!noticePkg) {",
    "            return;",
    "        }",
    "        try {",
    '            var lines = String(noticePkg.getComment() || "").split("\\n");',
    "            var kept = [];",
    "            for (var n = 0; n < lines.length; n++) {",
    "                if (lines[n].indexOf(noticePrefix) !== 0) {",
    "                    kept.push(lines[n]);",
    "                }",
    "            }",
    "            if (message) {",
    '                if (kept.length === 1 && kept[0] === "") {',
    "                    kept.pop();",
    "                }",
    "                kept.push(noticePrefix + message);",
    "            }",
    '            var comment = kept.join("\\n");',
    '            if (comment !== String(noticePkg.getComment() || "")) {',
    "                noticePkg.setComment(comment);",
    "            }",
    "        } catch (e) {",
    '            log(noticePrefix + "could not update the package comment: " + e);',
    "        }",
    "    }",
    "",
    "    // Move every planned file, or put back the moved ones and report why.",
    "    function moveAll(files) {",
    "    var moved = [];",
    "    var failed = null;",
    "    for (var m = 0; m < files.length; m++) {",
    "        if (!files[m].file.moveTo(files[m].targetDir)) {",
    "            failed = files[m];",
    "            break;",
    "        }",
    "        moved.push(files[m]);",
    "    }",
    "",
    "    if (failed) {",
    "        // Put earlier files back so the package stays where JDownloader expects it.",
    "        var stranded = [];",
    "        for (var r = moved.length - 1; r >= 0; r--) {",
    "            if (!getPath(moved[r].dest).moveTo(moved[r].sourceDir)) {",
    "                stranded.push(moved[r].dest);",
    "            }",
    "        }",
    '        setNotice("moving to " + failed.targetDir + " failed (it must be writable and on the same filesystem)" +',
    '            (stranded.length ? "; files left in the destination: " + stranded.join(", ") : "; no files were moved"));',
    "        return false;",
    "    }",
    "    return true;",
    "    }",
]


def _script(marker, incomplete, completed, include_archives, after_extraction, body):
    config_meta = {
        "incomplete": incomplete,
        "completed": completed,
        "includeArchives": bool(include_archives),
        "afterExtraction": bool(after_extraction),
    }
    return "\n".join([
        marker,
        f"{CONFIG_COMMENT_PREFIX}{json.dumps(config_meta, sort_keys=True, ensure_ascii=True)}",
        "(function() {",
        f"    var incompleteDir = {json.dumps(incomplete, ensure_ascii=True)};",
        f"    var completedDir = {json.dumps(completed, ensure_ascii=True)};",
        *_HELPERS,
        *body,
        "})();",
    ])


def build_event_script(incomplete: str, completed: str, *, include_archives: bool = False,
                       after_extraction: bool = False) -> str:
    """Build the JDownloader Event Scripter JS snippet for ON_PACKAGE_FINISHED."""
    incomplete, completed = validate_directory_pair(incomplete, completed)
    archives_literal = "true" if include_archives else "false"
    extraction_literal = "true" if after_extraction else "false"
    return _script(MANAGED_SCRIPT_MARKER, incomplete, completed, include_archives, after_extraction, [
        f"    var includeArchives = {archives_literal};",
        f"    var afterExtraction = {extraction_literal};",
        "    noticePkg = package;",
        "    if (!package || !package.isFinished()) {",
        "        return;",
        "    }",
        "    var pkgLinks = package.getDownloadLinks();",
        "    if (!pkgLinks || pkgLinks.length === 0) {",
        "        return;",
        "    }",
        "    if (!includeArchives) {",
        "        for (var i = 0; i < pkgLinks.length; i++) {",
        "            if (pkgLinks[i].getArchive() == null) {",
        "                continue;",
        "            }",
        "            // A package can finish after its archives were extracted, and",
        "            // then no further extraction event moves its downloads.",
        '            if (!afterExtraction || String(pkgLinks[i].getExtractionStatus()) !== "SUCCESSFUL" || hasNotice()) {',
        "                return;",
        "            }",
        "        }",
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
        "    var targetDir = joinOut(completedDir, rel);",
        "    var files = [];",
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
        '            setNotice("nothing was moved; destination already exists: " + destFileStr);',
        "            return;",
        "        }",
        "        seenDest[destKey] = true;",
        "        // String() first: Rhino may hand back Java strings, whose length is a method.",
        "        var sourceDir = String(dlPath).slice(0, String(dlPath).length - String(lp.getName()).length - 1);",
        '        if (sourceDir === "" || /^[A-Za-z]:$/.test(sourceDir)) {',
        "            sourceDir += sep;",
        "        }",
        "        files.push({ file: lp, dest: destFileStr, sourceDir: sourceDir, targetDir: targetDir });",
        "    }",
        "",
        "    if (files.length === 0) {",
        "        return;",
        "    }",
        "",
        "    var targetDirPath = getPath(targetDir);",
        "    if (!targetDirPath.exists()) {",
        "        targetDirPath.mkdirs();",
        "    }",
        "",
        "    if (!moveAll(files)) {",
        "        return;",
        "    }",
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
        "    try {",
        '        callAPI("downloadsV2", "setDownloadDirectory", targetDir, [package.getUUID()]);',
        "    } catch (e) {",
        '        setNotice("files were moved to " + targetDir + " but JDownloader could not update the package folder: " + e);',
        "        return;",
        "    }",
        '    setNotice("");',
    ])


def build_extraction_script(incomplete: str, completed: str) -> str:
    """Build the ON_ARCHIVE_EXTRACTED snippet that moves extracted files.

    Each archive's output is moved as soon as it is extracted. The downloaded
    files follow once the whole package is finished and extracted.
    """
    incomplete, completed = validate_directory_pair(incomplete, completed)
    return _script(EXTRACTION_SCRIPT_MARKER, incomplete, completed, False, True, [
        "    // A nested archive is left where its parent put it.",
        "    if (!archive || archive.getParentArchive() != null) {",
        "        return;",
        "    }",
        "    var archiveLinks = archive.getDownloadLinks();",
        "    if (archiveLinks && archiveLinks.length > 0) {",
        "        noticePkg = archiveLinks[0].getPackage();",
        "    }",
        "    var earlierFailure = hasNotice();",
        "    var archiveID = String(archive.getArchiveID());",
        "    var extracted = archive.getExtractedFiles() || [];",
        "    for (var i = 0; i < extracted.length; i++) {",
        "        // JDownloader may still have to extract this one.",
        "        if (/\\.(rar|zip|7z|tar|gz|bz2|xz|001|r\\d\\d|z\\d\\d)$/i.test(String(extracted[i]))) {",
        '            setNotice("nothing was moved; the archive contains another archive");',
        "            return;",
        "        }",
        "    }",
        "",
        "    var files = [];",
        "    var sourceDirs = [];",
        "    var seenDest = {};",
        "    var conflict = null;",
        "    function plan(rawPath) {",
        '        var path = String(rawPath || "");',
        "        var file = path ? getPath(path) : null;",
        "        if (!file || !file.exists()) {",
        "            return;",
        "        }",
        "        var sourceDir = path.slice(0, path.length - String(file.getName()).length - 1);",
        '        if (sourceDir === "" || /^[A-Za-z]:$/.test(sourceDir)) {',
        "            sourceDir += sep;",
        "        }",
        "        if (hasParentRef(normalizePath(sourceDir)) || !isSameOrChild(sourceDir, incompleteDir) ||",
        "                isSameOrChild(sourceDir, completedDir)) {",
        "            return;",
        "        }",
        '        var rest = normalizePath(sourceDir).slice(normalizePath(incompleteDir).length + 1);',
        "        var targetDir = joinOut(completedDir, rest);",
        "        var dest = joinOut(targetDir, file.getName());",
        "        var key = useWin ? dest.toLowerCase() : dest;",
        "        if (seenDest[key] || getPath(dest).exists()) {",
        "            conflict = dest;",
        "            return;",
        "        }",
        "        seenDest[key] = true;",
        "        sourceDirs.push(sourceDir);",
        "        files.push({ file: file, dest: dest, sourceDir: sourceDir, targetDir: targetDir });",
        "    }",
        "    for (var e = 0; e < extracted.length; e++) {",
        "        plan(extracted[e]);",
        "    }",
        "",
        "    var done = !earlierFailure && !!noticePkg && noticePkg.isFinished();",
        "    var pkgLinks = done ? noticePkg.getDownloadLinks() || [] : [];",
        "    for (var j = 0; j < pkgLinks.length; j++) {",
        "        var linkArchive = pkgLinks[j].getArchive();",
        "        // This archive just succeeded; its status may not be stored yet.",
        "        if (linkArchive != null && String(linkArchive.getArchiveID()) !== archiveID &&",
        '                String(pkgLinks[j].getExtractionStatus()) !== "SUCCESSFUL") {',
        "            done = false;",
        "        }",
        "    }",
        "    for (var k = 0; done && k < pkgLinks.length; k++) {",
        "        if (pkgLinks[k].isFinished()) {",
        "            plan(pkgLinks[k].getDownloadPath());",
        "        }",
        "    }",
        "    if (conflict) {",
        '        setNotice("nothing was moved; destination already exists: " + conflict);',
        "        return;",
        "    }",
        "    if (!moveAll(files)) {",
        "        return;",
        "    }",
        "",
        "    // Remove emptied directories below the incomplete directory, deepest first.",
        "    sourceDirs.sort(function(a, b) { return b.length - a.length; });",
        "    for (var s = 0; s < sourceDirs.length; s++) {",
        "        var dir = getPath(sourceDirs[s]);",
        "        if (keyOf(sourceDirs[s]) !== keyOf(incompleteDir) && dir.exists()) {",
        "            var remaining = dir.getChildren();",
        "            if (remaining && remaining.length === 0) {",
        "                dir.delete();",
        "            }",
        "        }",
        "    }",
        "",
        "    if (!done) {",
        "        return;",
        "    }",
        "    var folder = noticePkg.getDownloadFolder();",
        "    if (folder && isSameOrChild(folder, incompleteDir) && !isSameOrChild(folder, completedDir)) {",
        '        var tail = normalizePath(folder).slice(normalizePath(incompleteDir).length + 1);',
        "        // Nothing moved now or earlier: leave the package where it is.",
        "        if (files.length === 0 && !getPath(joinOut(completedDir, tail)).exists()) {",
        "            return;",
        "        }",
        "        try {",
        '            callAPI("downloadsV2", "setDownloadDirectory", joinOut(completedDir, tail), [noticePkg.getUUID()]);',
        "        } catch (e2) {",
        '            setNotice("files were moved but JDownloader could not update the package folder: " + e2);',
        "            return;",
        "        }",
        "    }",
        '    setNotice("");',
    ])
