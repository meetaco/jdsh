"""URL credential redaction for diagnostic and detail output."""

import re
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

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
        redacted: dict = {}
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


# An apostrophe is legal inside a URL, including its password, so it cannot end one.
_EMBEDDED_URL_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9+.\-]*://[^\s<>\"]+")


def redact_text_urls(text: str) -> str:
    """Redact credentials in URLs embedded in free text such as a comment."""
    def redact(match):
        # Keep surrounding punctuation, such as a closing quote, out of the URL.
        url = match.group(0).rstrip("'.,;:!?)]}")
        return redact_url_credentials(url) + match.group(0)[len(url):]

    return _EMBEDDED_URL_RE.sub(redact, text)


def redact_link_record(link: Any) -> Any:
    """Return a link or package dict with credentials in url and comment redacted."""
    if not isinstance(link, dict):
        return link
    changes = {}
    for key, redact in (("url", redact_url_credentials), ("comment", redact_text_urls)):
        value = link.get(key)
        if isinstance(value, str) and (redacted := redact(value)) != value:
            changes[key] = redacted
    return {**link, **changes} if changes else link
