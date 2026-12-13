"""Selected-link action shortcuts for the TUI, backed by shared CLI services."""

from typing import Optional, Tuple

from . import services
from .client import start_online_status_check
from .errors import ServiceError

TUI_ACTION_KEYS = frozenset({"e", "r", "f", "c"})


def describe_action(key: Optional[str], link: Optional[dict]) -> Optional[Tuple[str, str]]:
    """Map a TUI action key and selected link row to (action_name, feedback_label)."""
    if key not in TUI_ACTION_KEYS or not isinstance(link, dict):
        return None
    if key == "e":
        enabled = link.get("enabled")
        if enabled is False:
            return "enable", "Enabling..."
        if enabled is True:
            return "disable", "Disabling..."
        return None
    if key == "r":
        return "resume", "Resuming..."
    if key == "f":
        return "force", "Forcing..."
    return "check", "Checking..."


def execute_link_action(device, action_name: str, link_id) -> None:
    """Execute one non-destructive action for the selected download link."""
    try:
        if action_name in ("enable", "disable", "resume", "force"):
            services.apply_download_action(device, action_name, [link_id])
            return
        if action_name == "check":
            result = start_online_status_check(device, [link_id])
            if result is False:
                raise ServiceError("JDownloader did not accept the check request")
            return
        raise ServiceError(f"Unsupported TUI action: {action_name}")
    except ServiceError:
        raise
    except Exception as error:
        raise ServiceError(f"Failed to {action_name} link {link_id}: {error}") from error
