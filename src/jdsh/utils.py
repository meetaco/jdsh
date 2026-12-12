from datetime import datetime
import re
import unicodedata
from typing import Any, Optional
from urllib.parse import unquote, urlsplit, urlunsplit

from .stats import Number, known_nonnegative

_SENSITIVE_QUERY_KEYS = frozenset({
    "access-token",
    "access_token",
    "api-key",
    "api_key",
    "apikey",
    "auth",
    "authorization",
    "bearer",
    "client_secret",
    "cookie",
    "id_token",
    "jwt",
    "key",
    "key-pair-id",
    "pass",
    "passphrase",
    "passwd",
    "password",
    "policy",
    "private_token",
    "pwd",
    "refresh_token",
    "secret",
    "session",
    "session_id",
    "sessionid",
    "sig",
    "signature",
    "token",
    "x-amz-credential",
    "x-amz-security-token",
    "x-amz-signature",
    "x-goog-credential",
    "x-goog-signature",
})

_FALLBACK_USERINFO_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.-]*://|//)([^/?#@]+)@")


def _redact_query_segment(segment: str, *, _depth: int = 0) -> str:
    """Redact sensitive key=value pairs in a query or fragment while preserving formatting."""
    if not segment or "=" not in segment:
        return segment
    parts = segment.split("&")
    changed = False
    out = []
    for part in parts:
        if "=" not in part:
            out.append(part)
            continue
        key, val = part.split("=", 1)
        if unquote(key).lower() in _SENSITIVE_QUERY_KEYS:
            out.append(f"{key}=***")
            changed = True
        elif _depth < 2 and ("://" in val or "%3a%2f%2f" in val.lower() or val.startswith("//")):
            decoded = unquote(val)
            redacted = redact_url_credentials(decoded, _depth=_depth + 1)
            if redacted != decoded:
                out.append(f"{key}={redacted}")
                changed = True
            else:
                out.append(part)
        else:
            out.append(part)
    return "&".join(out) if changed else segment


def _redact_url_fallback(url: str, *, _depth: int = 0) -> str:
    """Best-effort redaction when urlsplit raises ValueError (e.g. '[' in password)."""
    match = _FALLBACK_USERINFO_RE.match(url)
    redacted = url
    if match:
        prefix, userinfo = match.group(1), match.group(2)
        mask = "***:***" if ":" in userinfo else "***"
        redacted = f"{prefix}{mask}@{redacted[match.end():]}"
    base, hash_sep, fragment = redacted.partition("#")
    path, q_sep, query = base.partition("?")
    if q_sep:
        query = _redact_query_segment(query, _depth=_depth)
    if hash_sep:
        fragment = _redact_query_segment(fragment, _depth=_depth)
    return f"{path}{q_sep}{query}{hash_sep}{fragment}"


def redact_url_credentials(url: str, *, _depth: int = 0) -> str:
    """Redact userinfo credentials and sensitive query/fragment parameters from a URL."""
    if not isinstance(url, str) or not url:
        return url
    try:
        parsed = urlsplit(url)
    except ValueError:
        return _redact_url_fallback(url, _depth=_depth)
    if not parsed.netloc:
        return url

    netloc = parsed.netloc
    if parsed.username is not None or parsed.password is not None:
        _, _, hostport = netloc.rpartition("@")
        mask = "***:***" if parsed.password is not None else "***"
        netloc = f"{mask}@{hostport}"

    query = _redact_query_segment(parsed.query, _depth=_depth)
    fragment = _redact_query_segment(parsed.fragment, _depth=_depth)

    if netloc == parsed.netloc and query == parsed.query and fragment == parsed.fragment:
        return url
    return urlunsplit((parsed.scheme, netloc, parsed.path, query, fragment))


def redact_url_values(value: Any) -> Any:
    """Recursively redact credentials in URL strings within a dict/list structure."""
    if isinstance(value, str):
        return redact_url_credentials(value)
    if isinstance(value, list):
        return [redact_url_values(item) for item in value]
    if isinstance(value, dict):
        redacted = {}
        for k, v in value.items():
            new_k = redact_url_credentials(k) if isinstance(k, str) else k
            new_v = redact_url_values(v)
            if new_k in redacted:
                existing = redacted[new_k]
                if isinstance(existing, list) and isinstance(new_v, list):
                    redacted[new_k] = existing + [item for item in new_v if item not in existing]
                elif isinstance(existing, list):
                    redacted[new_k] = existing + ([new_v] if new_v not in existing else [])
                elif existing != new_v:
                    redacted[new_k] = [existing, new_v]
            else:
                redacted[new_k] = new_v
        return redacted
    return value


def redact_link_record(link: Any) -> Any:
    """Return a shallow copy of a link dict with its url field redacted."""
    if not isinstance(link, dict) or not isinstance(link.get("url"), str):
        return link
    redacted_url = redact_url_credentials(link["url"])
    if redacted_url == link["url"]:
        return link
    copy = dict(link)
    copy["url"] = redacted_url
    return copy


# Match 7-bit and 8-bit ANSI/VT escape sequences:
# OSC (BEL, 7-bit ST ESC\, or 8-bit ST \x9c), CSI, DCS/SOS/PM/APC, and 2-byte ESC.
_ANSI_ESCAPE_RE = re.compile(
    r"(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)?"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|(?:\x1b[PX^_]|[\x90\x98\x9e\x9f])[^\x1b\x9c]*(?:\x1b\\|\x9c)?"
    r"|\x1b[@-Z\\-_]"
)


def _is_unsafe_char(ch: str) -> bool:
    code = ord(ch)
    if code < 32 or 127 <= code <= 159:
        return True
    return unicodedata.category(ch) == "Cf"


def sanitize_terminal_text(value: object, *, keep_newlines: bool = True) -> str:
    """Strip ANSI/OSC/CSI escape sequences, C0/C1 controls, and BiDi/format chars."""
    text = _ANSI_ESCAPE_RE.sub("", str(value))
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if keep_newlines:
        out = []
        for ch in text:
            if ch == "\n":
                out.append("\n")
            elif ch == "\t":
                out.append(" ")
            elif not _is_unsafe_char(ch):
                out.append(ch)
        return "".join(out)
    out = []
    for ch in text:
        if ch in ("\n", "\t"):
            out.append(" ")
        elif not _is_unsafe_char(ch):
            out.append(ch)
    return "".join(out)


def human_size(bytes_val: Optional[Number]) -> str:
    bytes_val = known_nonnegative(bytes_val)
    if bytes_val is None:
        return "null"
    if bytes_val == 0:
        return "0 B"
    for unit in ["B", "KB", "MB", "GB"]:
        if bytes_val < 1024:
            return f"{bytes_val:.2f} {unit}"
        bytes_val /= 1024
    return f"{bytes_val:.2f} TB"

def human_eta(seconds: Optional[Number]) -> str:
    """Preserve the existing dash for zero or unknown ETA; bytes retain zero."""
    seconds = known_nonnegative(seconds)
    if seconds is None or seconds == 0:
        return "-"
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h}h {m}m"
    if m > 0:
        return f"{m}m {s}s"
    return f"{s}s"


def human_percent(percent: Optional[float], precision: int = 0) -> str:
    if percent is None:
        return "-"
    if percent < 100:
        percent = min(percent, 100 - 10 ** -precision)
    return f"{percent:.{precision}f}%"


def human_timestamp(timestamp: Optional[Number]) -> str:
    """Format JD's epoch milliseconds in local time, including its UTC offset."""
    timestamp = known_nonnegative(timestamp)
    if timestamp is None or timestamp == 0:
        return "-"
    try:
        date = datetime.fromtimestamp(timestamp / 1000).astimezone()
    except (OverflowError, OSError, ValueError):
        return "-"
    return date.isoformat(sep=" ", timespec="seconds")
