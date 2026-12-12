import json
import os
import re
import subprocess
import sys
from html.parser import HTMLParser
from typing import Iterable, List, Optional
from urllib.parse import urlsplit


from .errors import JDShError


_COMMAND_TIMEOUT_SECONDS = 5
_OSASCRIPT_PATH = "/usr/bin/osascript"
_PBPASTE_PATH = "/usr/bin/pbpaste"
_ALLOWED_SCHEMES = frozenset({"http", "https"})
_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_HIDDEN_STYLE_RE = re.compile(
    r"(?:^|;)\s*(?:"
    r"display\s*:\s*none"
    r"|visibility\s*:\s*hidden"
    r"|opacity\s*:\s*(?:0+(?:\.0*)?|\.0+)(?:\s*!important)?(?:\s*;|\s*$)"
    r"|font-size\s*:\s*(?:0+(?:\.0*)?|\.0+)(?:px|pt|em|rem|%)?(?:\s*!important)?(?:\s*;|\s*$)"
    r")",
    re.IGNORECASE,
)
_NON_VISIBLE_TAGS = frozenset({"template", "script", "style", "noscript"})
_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})


def _resolve_system_binary(path: str) -> Optional[str]:
    if os.path.isfile(path) and os.access(path, os.X_OK):
        return path
    return None


class ClipboardError(JDShError):
    """Raised when clipboard contents cannot be read or contain no links."""


def _is_hidden_attrs(tag: str, attrs) -> bool:
    if tag in _NON_VISIBLE_TAGS:
        return True
    for name, value in attrs:
        lowered = name.lower()
        if lowered == "hidden":
            return True
        if lowered == "style" and value:
            cleaned = _CSS_COMMENT_RE.sub("", value)
            if _HIDDEN_STYLE_RE.search(cleaned):
                return True
    return False


def _is_safe_http_href(value: str) -> bool:
    candidate = value.strip()
    if not candidate:
        return False
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in candidate):
        return False
    try:
        parsed = urlsplit(candidate)
    except ValueError:
        return False
    if parsed.scheme.lower() not in _ALLOWED_SCHEMES:
        return False
    hostname = parsed.hostname
    return bool(hostname and hostname.strip("."))


class _HrefParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: List[str] = []
        self._hidden_stack: List[tuple] = []

    def _is_in_hidden_ancestor(self) -> bool:
        return any(hidden for _, hidden in self._hidden_stack)

    def handle_starttag(self, tag, attrs) -> None:
        lowered_tag = tag.lower()
        hidden = _is_hidden_attrs(lowered_tag, attrs)
        if lowered_tag not in _VOID_TAGS:
            self._hidden_stack.append((lowered_tag, hidden))
        if lowered_tag != "a" or hidden or self._is_in_hidden_ancestor():
            return
        for name, value in attrs:
            if name.lower() == "href" and value:
                href = value.strip()
                if _is_safe_http_href(href):
                    self.links.append(href)
                break

    def handle_endtag(self, tag) -> None:
        lowered_tag = tag.lower()
        for idx in range(len(self._hidden_stack) - 1, -1, -1):
            if self._hidden_stack[idx][0] == lowered_tag:
                del self._hidden_stack[idx:]
                break

    # Be lenient if clipboard HTML contains the syntactic (though invalid) form <a .../>.
    def handle_startendtag(self, tag, attrs) -> None:
        lowered_tag = tag.lower()
        if lowered_tag != "a" or _is_hidden_attrs(lowered_tag, attrs) or self._is_in_hidden_ancestor():
            return
        for name, value in attrs:
            if name.lower() == "href" and value:
                href = value.strip()
                if _is_safe_http_href(href):
                    self.links.append(href)
                break


def dedupe_preserve_order(values: Iterable[str]) -> List[str]:
    seen = set()
    result = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def extract_links_from_html(html: str) -> List[str]:
    parser = _HrefParser()
    parser.feed(html)
    parser.close()
    return dedupe_preserve_order(parser.links)


def links_from_clipboard_data(html: Optional[str], plain_text: Optional[str]) -> List[str]:
    """Prefer anchor targets from HTML, falling back to whitespace-delimited text."""
    if html and html.strip():
        links = extract_links_from_html(html)
        if links:
            return links

    if not plain_text:
        return []
    return dedupe_preserve_order(plain_text.split())


def _run_command(command: List[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=_COMMAND_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        tool = command[0].rsplit("/", 1)[-1]
        raise ClipboardError(f"failed to read macOS clipboard: {tool} timed out") from exc


def _read_pasteboard_type(type_name: str) -> str:
    osascript = _resolve_system_binary(_OSASCRIPT_PATH)
    if not osascript:
        raise ClipboardError(f"failed to read macOS clipboard: {_OSASCRIPT_PATH} was not found")

    script = "\n".join(
        [
            "ObjC.import('AppKit');",
            "const pb = $.NSPasteboard.generalPasteboard;",
            f"const value = pb.stringForType({json.dumps(type_name)});",
            "value ? ObjC.unwrap(value) : '';",
        ]
    )
    completed = _run_command([osascript, "-l", "JavaScript", "-e", script])
    if completed.returncode != 0:
        detail = completed.stderr.strip() or f"osascript exited with {completed.returncode}"
        raise ClipboardError(f"failed to read macOS clipboard: {detail}")
    return completed.stdout


def _read_plain_text() -> str:
    pasteboard_error = None
    try:
        text = _read_pasteboard_type("public.utf8-plain-text")
        if text.strip():
            return text
    except ClipboardError as exc:
        pasteboard_error = exc

    pbpaste = _resolve_system_binary(_PBPASTE_PATH)
    if not pbpaste:
        if pasteboard_error:
            raise pasteboard_error
        return ""

    completed = _run_command([pbpaste])
    if completed.returncode != 0:
        detail = completed.stderr.strip() or f"pbpaste exited with {completed.returncode}"
        raise ClipboardError(f"failed to read macOS clipboard: {detail}") from pasteboard_error
    return completed.stdout


def read_clipboard_links() -> List[str]:
    if sys.platform != "darwin":
        raise ClipboardError("--clipboard is only supported on macOS")

    # A missing public.html representation is returned as an empty string. Actual reader
    # failures must propagate so visible anchor text is never mistaken for the href target.
    html = _read_pasteboard_type("public.html")

    if html.strip():
        links = extract_links_from_html(html)
        if links:
            return links

    plain_text = _read_plain_text()
    links = links_from_clipboard_data(None, plain_text)
    if not links:
        raise ClipboardError("clipboard does not contain HTML links or plain text")
    return links
