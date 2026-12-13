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
    "UUIDList": [],
})

_CREDENTIAL_FIELDS = frozenset({"password", "pass", "username", "userName"})


def _strip_account_credentials(account: Any) -> Any:
    if not isinstance(account, dict):
        return account
    return {
        key: value
        for key, value in account.items()
        if str(key) not in _CREDENTIAL_FIELDS and str(key).lower() not in ("password", "pass", "username")
    }


def list_accounts(device) -> List[Dict[str, Any]]:
    accounts = device.accounts.list_accounts([dict(ACCOUNT_LIST_QUERY)])
    if not isinstance(accounts, list):
        raise ServiceError("JDownloader returned an invalid account list")
    return [_strip_account_credentials(account) for account in accounts]


def apply_account_action(device, action: str, account_ids: Iterable[Any]) -> List[int]:
    if action not in ("refresh", "enable", "disable"):
        raise ValueError(f"Unsupported account action: {action}")
    ids = list(dict.fromkeys(download_id(value) for value in account_ids))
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
