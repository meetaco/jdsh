"""Submission URL validation before sending links to JDownloader LinkGrabber."""

import ipaddress
import socket
from urllib.parse import urlsplit

from .errors import ServiceError
from .url_redaction import redact_url_credentials

_ALLOWED_URL_SCHEMES = frozenset({"http", "https"})


def _parse_ip_literal(host: str):
    """Parse canonical IPv4/IPv6 as well as inet_aton-style IPv4 shorthand/hex/octal."""
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    try:
        return ipaddress.IPv4Address(socket.inet_aton(host))
    except OSError:
        return None


def _is_blocked_ip(address) -> bool:
    if address.is_loopback or address.is_link_local or address.is_unspecified:
        return True
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        mapped = address.ipv4_mapped
        return mapped.is_loopback or mapped.is_link_local or mapped.is_unspecified
    return False


def validate_submission_url(url: str) -> str:
    """Validate a URL before submitting it to JDownloader LinkGrabber."""
    if not isinstance(url, str) or not url:
        raise ServiceError("URL must be a non-empty string")
    shown = redact_url_credentials(url)
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        raise ServiceError(f"Invalid URL (contains whitespace or control characters): {shown!r}")
    if "," in url:
        raise ServiceError(
            f"Invalid URL (contains unencoded comma delimiter; use %2C instead): {shown!r}"
        )
    try:
        parsed = urlsplit(url)
    except ValueError:
        parsed = None
    if parsed is None:
        # Raised outside the handler: the parser message can quote credentials,
        # and must not survive in __cause__ or __context__.
        raise ServiceError(f"Invalid URL {shown!r}")
    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_URL_SCHEMES:
        raise ServiceError(
            f"Unsupported URL scheme {parsed.scheme!r}; only http and https URLs are allowed"
        )
    hostname = parsed.hostname
    if not hostname:
        raise ServiceError(f"Invalid URL (missing hostname): {shown!r}")
    normalized_host = hostname.lower()
    if normalized_host.endswith("."):
        normalized_host = normalized_host[:-1]
    if not normalized_host or not normalized_host.strip("."):
        raise ServiceError(f"Invalid URL (empty hostname): {shown!r}")
    if normalized_host == "localhost" or normalized_host.endswith(".localhost"):
        raise ServiceError(f"Refusing loopback URL target: {shown!r}")
    address = _parse_ip_literal(normalized_host)
    if address is not None and _is_blocked_ip(address):
        raise ServiceError(f"Refusing loopback, link-local, or unspecified URL target: {shown!r}")
    return url
