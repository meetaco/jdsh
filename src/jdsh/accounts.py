"""Hoster account inspection and management without exposing credentials."""

from types import MappingProxyType
from typing import Any, Dict, Iterable, List

from .download_selection import download_id
from .errors import ServiceError

# Never request usernames or credentials from accountsV2; treat credentials as
# write-only and omit them from both table output and diagnostic JSON.
ACCOUNT_LIST_QUERY = MappingProxyType({
    "startAt": 0,
    "maxResults": -1,
    "userName": False,
    "validUntil": True,
    "trafficLeft": True,
    "trafficMax": True,
    "enabled": True,
    "valid": True,
    "error": True,
    "UUIDList": (),
})

# Project only known non-credential fields into table and JSON output so
# unexpected or nested server fields (tokens, cookies, passwords, logins)
# can never leak through `jd accounts --json`.
_SAFE_ACCOUNT_FIELDS = (
    "uuid",
    "hostname",
    "enabled",
    "valid",
    "trafficLeft",
    "trafficMax",
    "validUntil",
    "errorType",
    "errorString",
    "error",
    "status",
    "createTime",
    "tmpDisabledTimeout",
)


def account_id(value: Any) -> int:
    """Validate one JDownloader accountsV2 numeric account ID (Java long)."""
    try:
        return download_id(value)
    except ValueError as error:
        raise ValueError(f"Invalid account ID {value!r}: expected a numeric JDownloader account ID") from error


def _build_account_list_query() -> Dict[str, Any]:
    query = dict(ACCOUNT_LIST_QUERY)
    query["UUIDList"] = []
    return query


def _project_safe_account(account: Dict[str, Any]) -> Dict[str, Any]:
    return {
        key: account[key]
        for key in _SAFE_ACCOUNT_FIELDS
        if key in account and not isinstance(account[key], (dict, list))
    }


def list_accounts(device) -> List[Dict[str, Any]]:
    accounts = device.accounts.list_accounts([_build_account_list_query()])
    if not isinstance(accounts, list):
        raise ServiceError("JDownloader returned an invalid account list")
    if any(not isinstance(account, dict) for account in accounts):
        raise ServiceError("JDownloader returned an invalid account entry")
    return [_project_safe_account(account) for account in accounts]


def apply_account_action(device, action: str, account_ids: Iterable[Any]) -> List[int]:
    if action not in ("refresh", "enable", "disable"):
        raise ValueError(f"Unsupported account action: {action}")
    ids = list(dict.fromkeys(account_id(value) for value in account_ids))
    if not ids:
        raise ValueError(f"accounts --{action} requires at least one account ID")

    if action == "refresh":
        result = device.accounts.refresh_accounts(ids)
    elif action == "enable":
        result = device.accounts.enable_accounts(ids)
    else:
        result = device.accounts.disable_accounts(ids)

    if result is False:
        raise ServiceError(f"JDownloader did not accept the account {action} request")
    return ids
