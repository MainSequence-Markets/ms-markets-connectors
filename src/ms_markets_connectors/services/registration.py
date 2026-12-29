"""One authorized registration. Provider adapters own instrument and credential details."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .ownership import is_claim_by_external_person


def register_snapshot(
    *,
    existing,
    owner,
    identifier,
    check_owner,
    in_use,
    conflict,
    resolve,
    account_values,
    register,
    upsert_empty,
    observed_at,
    publish_flat=None,
):
    """Enforce ownership before resolving positions or publishing anything."""
    if owner is not None:
        check_owner(existing, owner)
    if is_claim_by_external_person(existing, owner) and in_use(existing, identifier):
        raise conflict()
    holdings = resolve()
    if holdings.positions:
        account = register(
            account=account_values, holdings=holdings, holdings_date=observed_at
        ).account
    else:
        account = upsert_empty(**account_values)
        if publish_flat is not None:
            if account.unique_identifier != identifier:
                raise ValueError("The registered account does not match the requested account.")
            publish_flat(account.uid, observed_at)
    return account, holdings


def run_registration(
    operation_uid,
    *,
    action: str,
    request: Any,
    read: Callable,
    advance: Callable,
    plan: Callable,
    execute: Callable,
    public_error_for: Callable,
    fail: Callable,
    complete: Callable,
) -> None:
    operation = read(operation_uid)
    if operation is None:
        raise LookupError(f"Asset registration operation {operation_uid!s} does not exist.")
    current_step = "prepare_scope"

    def progress(step_key: str, status: str, message: str | None) -> None:
        nonlocal current_step, operation
        current_step = step_key
        operation = advance(
            operation,
            step_key=step_key,
            status=status,
            message=message,
        )

    try:
        if action == "plan":
            result = plan(request, progress=progress)
        elif action == "execute":
            result = execute(request, progress=progress)
        else:
            raise ValueError("Unknown registration action")
    except Exception as exc:  # noqa: BLE001 - record provider failures at the workflow boundary
        public_error = public_error_for(
            exc,
            step_key=current_step,
            timeout=request.timeout,
        )
        fail(
            operation,
            step_key=current_step,
            error=public_error,
        )
        return

    complete(
        operation,
        result=result.model_dump(mode="json"),
    )
