"""Expiry and redacted projection of provider-owned key requests."""

from __future__ import annotations

import datetime as dt
from typing import Any

UTC = dt.UTC


def _aware(value: dt.datetime) -> dt.datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def effective_status(request: Any, *, now: dt.datetime | None = None) -> str:
    """The request's status, with a pending request past its expiry reported as expired."""
    if request.status == "pending" and _aware(request.expires_at) <= (now or dt.datetime.now(UTC)):
        return "expired"
    return request.status


def describe_account_key_request(
    request: Any,
    *,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Public view of a request for the Agent and the site; it holds no credential reference."""
    return {
        "uid": str(request.uid),
        "action": request.action,
        "account_name": request.account_name,
        "environment": request.environment,
        "account_uid": request.account_uid,
        "status": effective_status(request, now=now),
        "created_at": _aware(request.created_at).isoformat(),
        "expires_at": _aware(request.expires_at).isoformat(),
        "completed_at": _aware(request.completed_at).isoformat() if request.completed_at else None,
    }
