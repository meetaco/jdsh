"""Selected or marked link/package action shortcuts for the TUI, backed by shared CLI services."""

from typing import Optional, Tuple

from . import services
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


def describe_marked_action(key: Optional[str], rows) -> Optional[Tuple[str, str]]:
    """Like ``describe_action`` for the listed rows covered by the marks.

    Disabled links mostly drop out of the panes, so with nothing listed ``e``
    means enable.
    """
    if key == "e":
        enable = not rows or any(row.get("enabled") is False for row in rows)
        return describe_action(key, {"enabled": not enable})
    return describe_action(key, {})


def execute_link_action(device, action_name: str, link_id) -> None:
    """Execute one non-destructive action for the selected download link."""
    execute_action(device, action_name, [link_id])


def execute_action(device, action_name: str, link_ids, package_ids=()) -> None:
    """Execute one non-destructive action for explicit links and packages."""
    try:
        if action_name in ("enable", "disable", "resume", "force"):
            services.apply_download_action(device, action_name, link_ids, package_ids)
            return
        if action_name == "check":
            services.request_online_check(device, link_ids, package_ids)
            return
        raise ServiceError(f"Unsupported TUI action: {action_name}")
    except ServiceError:
        raise
    except Exception as error:
        parts = [f"link {value}" for value in link_ids] + [f"package {value}" for value in package_ids]
        raise ServiceError(f"Failed to {action_name} {', '.join(parts)}: {error}") from error
