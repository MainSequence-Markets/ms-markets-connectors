"""Requester-owned key entry lifecycle. No secret values enter a request."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Sequence
from typing import Any, Literal

from msm.base import new_markets_uid

from ms_markets_connectors.services.keys import (
    _aware,
    effective_status,
)

KeyRequestAction = Literal["register", "rotate"]

KeyRequestStatus = Literal["pending", "completed", "cancelled", "expired"]

KEY_REQUEST_TTL = dt.timedelta(hours=1)

KEY_REQUEST_ACTIONS: tuple[KeyRequestAction, ...] = ("register", "rotate")


def create_account_key_request(
    *,
    requester_uid: str,
    action: KeyRequestAction,
    environment: str,
    account_name: str | None = None,
    account_uid: str | None = None,
    now: dt.datetime | None = None,
    environments: Sequence[str],
    AccountKeyRequestType: type[Any],
    start_engine: Callable[..., Any],
    provider_utc_now: Callable[..., Any],
) -> Any:
    """Store a pending request for ``requester_uid`` to enter keys on the provider site."""
    if not requester_uid:
        raise ValueError("A key request needs the person it belongs to.")
    if action not in KEY_REQUEST_ACTIONS:
        raise ValueError(f"action must be one of: {', '.join(KEY_REQUEST_ACTIONS)}.")
    if environment not in environments:
        raise ValueError(f"environment must be one of: {', '.join(environments)}.")
    if action == "rotate" and not account_uid:
        raise ValueError("A key rotation request needs the account whose keys it replaces.")
    if action == "register" and account_uid:
        raise ValueError("A registration request cannot name an existing account.")
    created_at = now or provider_utc_now()
    start_engine()
    return AccountKeyRequestType.create(
        {
            "uid": new_markets_uid(),
            "requester_uid": requester_uid,
            "action": action,
            "account_name": account_name,
            "environment": environment,
            "account_uid": account_uid,
            "status": "pending",
            "created_at": created_at,
            "expires_at": created_at + KEY_REQUEST_TTL,
            "completed_at": None,
        }
    )


def get_account_key_request(
    request_uid: uuid.UUID | str,
    *,
    AccountKeyRequestType: type[Any],
    start_engine: Callable[..., Any],
) -> Any | None:
    start_engine()
    return AccountKeyRequestType.get_by_uid(request_uid)


def get_own_account_key_request(
    request_uid: uuid.UUID | str,
    *,
    requester_uid: str,
    provider_get_account_key_request: Callable[..., Any],
) -> Any:
    """Return the request when it belongs to ``requester_uid``.

    Another person's request is reported exactly like a missing one, so a UID reveals nothing.
    """
    request = provider_get_account_key_request(request_uid)
    if request is None or request.requester_uid != requester_uid:
        raise LookupError(f"Account key request {request_uid!s} does not exist.")
    return request


def list_pending_account_key_requests(
    requester_uid: str,
    *,
    now: dt.datetime | None = None,
    AccountKeyRequestType: type[Any],
    start_engine: Callable[..., Any],
    provider_utc_now: Callable[..., Any],
) -> list[Any]:
    """The person's pending, unexpired requests, newest first."""
    start_engine()
    current = now or provider_utc_now()
    rows = AccountKeyRequestType.filter(requester_uid=requester_uid, status="pending")
    pending = [row for row in rows if effective_status(row, now=current) == "pending"]
    return sorted(pending, key=lambda row: _aware(row.created_at), reverse=True)


def require_pending_account_key_request(
    request_uid: uuid.UUID | str,
    *,
    requester_uid: str,
    action: KeyRequestAction,
    environment: str | None = None,
    account_uid: str | None = None,
    now: dt.datetime | None = None,
    provider_get_own_account_key_request: Callable[..., Any],
) -> Any:
    """Check that a submission may complete the request, before anything is written."""
    request = provider_get_own_account_key_request(request_uid, requester_uid=requester_uid)
    status = effective_status(request, now=now)
    if status != "pending":
        raise ValueError(f"Account key request {request_uid!s} is {status}.")
    if request.action != action:
        raise ValueError(f"Account key request {request_uid!s} is for {request.action}.")
    if environment is not None and request.environment != environment:
        raise ValueError(
            f"Account key request {request_uid!s} is for a {request.environment} account."
        )
    if action == "rotate" and request.account_uid != account_uid:
        raise ValueError(f"Account key request {request_uid!s} is for another account.")
    return request


def complete_account_key_request(
    request_uid: uuid.UUID | str,
    *,
    account_uid: str,
    now: dt.datetime | None = None,
    AccountKeyRequestType: type[Any],
    provider_utc_now: Callable[..., Any],
) -> Any:
    return AccountKeyRequestType.update(
        request_uid,
        {
            "status": "completed",
            "account_uid": account_uid,
            "completed_at": now or provider_utc_now(),
        },
    )


def cancel_account_key_request(
    request_uid: uuid.UUID | str,
    *,
    requester_uid: str,
    now: dt.datetime | None = None,
    AccountKeyRequestType: type[Any],
    provider_utc_now: Callable[..., Any],
    provider_get_own_account_key_request: Callable[..., Any],
) -> Any:
    """Cancel the person's own pending request; a finished request is left as it is."""
    request = provider_get_own_account_key_request(request_uid, requester_uid=requester_uid)
    status = effective_status(request, now=now)
    if status != "pending":
        raise ValueError(f"Account key request {request_uid!s} is {status}.")
    return AccountKeyRequestType.update(
        request_uid,
        {"status": "cancelled", "completed_at": now or provider_utc_now()},
    )
