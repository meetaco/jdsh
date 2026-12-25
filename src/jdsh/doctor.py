"""Connection and configuration diagnostics for `jd doctor`."""

import logging
from pathlib import Path
from typing import Any, Dict, Optional

from . import config, services
from .client import JDClient
from .errors import ConfigError


def _error_message(error: Exception) -> str:
    return str(error) or type(error).__name__


def _json_safe_scalar(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def run_doctor(*, client_factory=JDClient, settings_path: Optional[Path] = None) -> Dict[str, Any]:
    """Inspect local settings and test connectivity to JDownloader."""
    report: Dict[str, Any] = {
        "ok": False,
        "version": config.VERSION,
        "configPath": str(settings_path) if settings_path is not None else None,
        "configSource": "default",
        "configError": None,
        "settings": None,
        "connected": False,
        "connectionError": None,
        "coreRevision": None,
        "controllerState": None,
    }

    try:
        settings, loaded_path = config.load_settings_with_source(settings_path)
    except (ConfigError, OSError, UnicodeError, ValueError) as error:
        report["configSource"] = "error"
        report["configError"] = _error_message(error)
        return report

    report["configPath"] = str(loaded_path) if loaded_path is not None else None
    report["configSource"] = "file" if loaded_path is not None else "default"
    report["settings"] = {
        "host": settings.host,
        "port": settings.port,
        "refreshRate": settings.refresh_rate,
        "allowInsecureRemote": settings.allow_insecure_remote,
        "timeout": settings.timeout,
        "isLoopback": config.is_loopback_host(settings.host),
    }

    try:
        client = client_factory(settings)
        device = client.connect()
    except Exception as error:
        logging.getLogger(__name__).debug("Doctor connection check failed", exc_info=True)
        report["connectionError"] = _error_message(error)
        return report

    probe_succeeded = False
    probe_errors = []
    try:
        report["coreRevision"] = _json_safe_scalar(services.core_revision(device))
        probe_succeeded = True
    except Exception as error:
        logging.getLogger(__name__).debug("Doctor core revision check failed", exc_info=True)
        probe_errors.append(f"coreRevision: {_error_message(error)}")
    try:
        state = device.downloadcontroller.get_current_state()
        report["controllerState"] = None if state is None else str(state)
        probe_succeeded = True
    except Exception as error:
        logging.getLogger(__name__).debug("Doctor controller state check failed", exc_info=True)
        probe_errors.append(f"controllerState: {_error_message(error)}")

    if not probe_succeeded:
        report["connected"] = False
        report["connectionError"] = "; ".join(probe_errors) or "JDownloader API probes failed"
        return report

    report["connected"] = True
    report["ok"] = True
    return report
