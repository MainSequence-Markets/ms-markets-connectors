"""Shared HTTP endpoint behavior with explicit provider identity and audit hooks."""

from __future__ import annotations

from mainsequence_command_center.fastapi import not_found

from ..contracts.account_sync import AccountSyncOperation


def sync_request(
    account_uid: str,
    *,
    owner,
    require_account_access,
    get_account_registration,
    sync_account,
    api_http_error,
    log_account_action,
) -> AccountSyncOperation:
    require_account_access(account_uid, owner)
    try:
        registration = get_account_registration(account_uid)
    except Exception as exc:
        raise api_http_error(exc) from exc
    if registration is None:
        raise not_found("Account registration not found.")
    try:
        # The registration read for the 404 serves the sync (issue #46).
        operation = sync_account(account_uid, owner=owner, registration=registration)
    except Exception as exc:
        raise api_http_error(exc) from exc
    log_account_action(
        "synced" if operation.status == "succeeded" else "sync failed",
        owner=owner,
        account_uid=account_uid,
        error_code=operation.error.code if operation.error else None,
    )
    return operation
