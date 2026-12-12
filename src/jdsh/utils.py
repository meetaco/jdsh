from datetime import datetime
from typing import Any, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .stats import Number, known_nonnegative

_SENSITIVE_QUERY_KEYS = frozenset({
    "access_token",
    "api_key",
    "apikey",
    "auth",
    "authorization",
    "bearer",
    "cookie",
    "id_token",
    "jwt",
    "key",
    "pass",
    "passphrase",
    "passwd",
    "password",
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
})


def redact_url_credentials(url: str) -> str:
    """Redact userinfo credentials and sensitive query parameters from a URL."""
    if not isinstance(url, str) or not url:
        return url
    try:
        parsed = urlsplit(url)
    except ValueError:
        return url
    if not parsed.scheme or not parsed.netloc:
        return url

    netloc = parsed.netloc
    if parsed.username is not None or parsed.password is not None:
        _, _, hostport = netloc.rpartition("@")
        mask = "***:***" if parsed.password is not None else "***"
        netloc = f"{mask}@{hostport}"

    query = parsed.query
    if query:
        pairs = parse_qsl(query, keep_blank_values=True)
        if any(k.lower() in _SENSITIVE_QUERY_KEYS for k, _ in pairs):
            redacted_pairs = [
                (k, "***" if k.lower() in _SENSITIVE_QUERY_KEYS else v)
                for k, v in pairs
            ]
            query = urlencode(redacted_pairs, doseq=True)

    if netloc == parsed.netloc and query == parsed.query:
        return url
    return urlunsplit((parsed.scheme, netloc, parsed.path, query, parsed.fragment))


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
            if new_k in redacted and isinstance(redacted[new_k], list) and isinstance(new_v, list):
                redacted[new_k] = redacted[new_k] + [item for item in new_v if item not in redacted[new_k]]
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
