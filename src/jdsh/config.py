"""Explicit settings loading; importing this module does not read config files."""

import configparser
import ipaddress
import math
import os
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Optional, Tuple

from .errors import ConfigError

APP_KEY = "jd_shell_cli"
CONFIG_ENV = "JDSH_CONFIG"

try:
    VERSION = version("jdsh")
except PackageNotFoundError:
    VERSION = "0.0.0"


def is_loopback_host(host: str) -> bool:
    """Return True only when host is an explicit loopback address or localhost.

    Does not perform DNS resolution (intentional, to avoid DNS-rebinding/TOCTOU);
    rejects IPv6 zone/scope IDs (e.g. ``::1%...``) to prevent URL parser confusion.
    """
    candidate = host.strip()
    if not candidate or "%" in candidate:
        return False
    bracketed = candidate.startswith("[") and candidate.endswith("]")
    if bracketed:
        candidate = candidate[1:-1]
        if not candidate or "%" in candidate:
            return False
        try:
            addr = ipaddress.ip_address(candidate)
        except ValueError:
            return False
        return isinstance(addr, ipaddress.IPv6Address) and addr.is_loopback
    if candidate.lower() in ("localhost", "localhost."):
        return True
    try:
        addr = ipaddress.ip_address(candidate)
    except ValueError:
        return False
    return addr.is_loopback


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 3128
    refresh_rate: float = 1.0
    allow_insecure_remote: bool = False
    timeout: float = 3.0

    def __post_init__(self):
        if not self.host.strip():
            raise ConfigError("HOST must not be empty")
        if not 1 <= self.port <= 65535:
            raise ConfigError("PORT must be between 1 and 65535")
        if not math.isfinite(self.refresh_rate) or self.refresh_rate <= 0:
            raise ConfigError("REFRESH_RATE must be a finite positive number")
        if not isinstance(self.allow_insecure_remote, bool):
            raise ConfigError("ALLOW_INSECURE_REMOTE must be a boolean")
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ConfigError("TIMEOUT must be a finite positive number")


def load_settings_with_source(path: Optional[Path] = None) -> Tuple[Settings, Optional[Path]]:
    """Load settings and return ``(settings, loaded_path)`` using one resolution path.

    ``path`` wins over the ``JDSH_CONFIG`` environment variable; either one is
    treated as an explicit request.
    Missing default files return ``(Settings(), None)``. An explicitly requested
    missing file, unreadable file or invalid preferred file raises ``ConfigError``.
    """
    if path is None and os.environ.get(CONFIG_ENV):
        path = Path(os.environ[CONFIG_ENV]).expanduser()
    if path is None:
        directory = Path.home() / ".config" / "jdsh"
        paths = [directory / "jdsh.conf", directory / "jdsh.config"]
    else:
        paths = [Path(path)]
    for candidate in paths:
        parser = configparser.ConfigParser()
        try:
            with candidate.open(encoding="utf-8-sig") as stream:
                parser.read_file(stream)
        except FileNotFoundError as e:
            if path is not None:
                raise ConfigError(f"Cannot read settings file {candidate}: {e}") from e
            continue
        except (OSError, UnicodeError, configparser.Error) as e:
            raise ConfigError(f"Cannot read settings file {candidate}: {e}") from e
        try:
            if not parser.has_section("settings"):
                raise ConfigError("Missing [settings] section")
            return (
                Settings(
                    host=parser.get("settings", "host", fallback="127.0.0.1").strip(),
                    port=parser.getint("settings", "port", fallback=3128),
                    refresh_rate=parser.getfloat("settings", "refresh_rate", fallback=1.0),
                    allow_insecure_remote=parser.getboolean(
                        "settings", "allow_insecure_remote", fallback=False
                    ),
                    timeout=parser.getfloat("settings", "timeout", fallback=3.0),
                ),
                candidate,
            )
        except (ValueError, configparser.Error, ConfigError) as e:
            raise ConfigError(f"Invalid settings in {candidate}: {e}") from e
    return Settings(), None


def load_settings(path: Optional[Path] = None) -> Settings:
    """Prefer jdsh.conf; use the documented jdsh.config alias if it is absent.

    Missing default files use defaults. An explicitly requested missing file,
    unreadable file or invalid preferred file is an error, without fallback.
    """
    return load_settings_with_source(path)[0]
