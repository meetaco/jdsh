"""Connection and configuration diagnostics for `jd doctor`."""

import logging
from pathlib import Path
from typing import Any, Dict, Optional

from . import config, services
from .client import JDClient
from .errors import ConfigError


def _resolve_config_candidate(settings_path: Optional[Path] = None) -> Optional[Path]:
    if settings_path is not None:
        return Path(settings_path)
    directory = Path.home() / ".config" / "jdsh"
    for name in ("jdsh.conf", "jdsh.config"):
        candidate = directory / name
        if candidate.exists():
            return candidate
    return None


def run_doctor(*, client_factory=JDClient, settings_path: Optional[Path] = None) -> Dict[str, Any]:
    """Inspect local settings and test connectivity to JDownloader."""
    candidate = _resolve_config_candidate(settings_path)
    report: Dict[str, Any] = {
        "ok": False,
        "version": config.VERSION,
        "configPath": str(candidate) if candidate is not None else None,
        "configSource": "default" if candidate is None else "file",
        "configError": None,
        "settings": None,
        "connected": False,
        "connectionError": None,
        "coreRevision": None,
        "controllerState": None,
    }

    try:
        settings = config.load_settings(settings_path)
    except ConfigError as error:
        report["configSource"] = "error"
        report["configError"] = str(error)
        return report

    report["settings"] = {
        "host": settings.host,
        "port": settings.port,
        "refreshRate": settings.refresh_rate,
        "allowInsecureRemote": settings.allow_insecure_remote,
        "isLoopback": config.is_loopback_host(settings.host),
    }

    try:
        client = client_factory(settings)
        device = client.connect()
    except Exception as error:
        logging.getLogger(__name__).debug("Doctor connection check failed", exc_info=True)
        report["connectionError"] = str(error)
        return report

    report["connected"] = True
    try:
        report["coreRevision"] = services.core_revision(device)
    except Exception:
        logging.getLogger(__name__).debug("Doctor core revision check failed", exc_info=True)
    try:
        report["controllerState"] = device.downloadcontroller.get_current_state()
    except Exception:
        logging.getLogger(__name__).debug("Doctor controller state check failed", exc_info=True)

    report["ok"] = True
    return report
