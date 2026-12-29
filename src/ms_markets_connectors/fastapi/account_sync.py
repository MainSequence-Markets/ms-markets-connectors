"""Map sync operations to safe responses and deferred allocations."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from mainsequence_command_center import OperationError
from pydantic import ValidationError

from ms_markets_connectors.contracts.account_sync import (
    AccountSyncOperation as AccountSyncOperationResponse,
)
from ms_markets_connectors.contracts.account_sync import AccountSyncResult
from ms_markets_connectors.services.allocation import FundAllocationResult
from ms_markets_connectors.services.ownership import AccountOwner
from ms_markets_connectors.services.sizing import PortfolioRebalancePending


def operation_response(operation: Any) -> AccountSyncOperationResponse:
    return AccountSyncOperationResponse(
        operation_uid=str(operation.uid),
        action=operation.action,
        status=operation.status,
        current_step=operation.current_step,
        steps=[step.model_dump(mode="json") for step in operation.steps],
        request=operation.request,
        result=operation.result,
        error=operation.error.model_dump(mode="json") if operation.error else None,
        created_at=operation.created_at,
        started_at=operation.started_at,
        updated_at=operation.updated_at,
        completed_at=operation.completed_at,
    )


def sync_error(
    exc: Exception, *, sync_failed: OperationError, api_http_error: Callable[..., Any]
) -> OperationError:
    """The public error of a capture that failed, as the account routes would answer it.

    The API's error mapping already keeps exception internals and key values out of its
    messages; any detail without that shape becomes the generic retryable failure.
    """
    detail = api_http_error(exc).detail
    if isinstance(detail, dict):
        try:
            return OperationError(
                code=detail["code"],
                message=detail["message"],
                retryable=bool(detail.get("retryable", False)),
            )
        except (KeyError, ValidationError):
            pass
    return sync_failed


def deferred_allocation(pending: PortfolioRebalancePending) -> dict[str, Any]:
    """The result's ``allocation_deferred``: the portfolios the allocation waits for."""
    return {
        "code": pending.code,
        "message": str(pending),
        "portfolios": [
            {
                "portfolio_uid": portfolio.portfolio_uid,
                "first_rebalance_at": portfolio.first_rebalance_at,
                "recorded": portfolio.recorded,
            }
            for portfolio in pending.portfolios
        ],
    }


def sync_result(
    captured: dict[str, Any],
    allocation: FundAllocationResult | None = None,
    *,
    deferred: PortfolioRebalancePending | None = None,
    FundAllocationResult: type[Any],
) -> AccountSyncResult:
    allocation = allocation or FundAllocationResult()
    return AccountSyncResult(
        account_uid=str(captured["account_uid"]),
        holdings_set_uid=(
            str(captured["holdings_set_uid"])
            if captured.get("holdings_set_uid") is not None
            else None
        ),
        time_index=captured["time_index"],
        holdings_rows=int(captured["holdings_rows"]),
        position_set_uid=allocation.position_set_uid,
        allocation_applied=allocation.allocation_applied,
        lines=list(allocation.lines),
        allocation_deferred=deferred_allocation(deferred) if deferred is not None else None,
        extra={"unresolved_symbols": list(captured.get("unresolved_symbols") or [])},
    )


def _target_or_error(
    account_uid: str,
    *,
    markets_refusal: Callable[..., Any],
    account_target_positions: Callable[..., Any],
) -> Any:
    """The account's target in force, read alongside the capture; the error, as Markets refused
    it, is raised at the size step, so a capture that publishes nothing never meets it."""
    try:
        return account_target_positions(account_uid)
    except Exception as exc:  # noqa: BLE001 - raised at the size step
        return markets_refusal(exc)


def get_sync_operation(
    operation_uid: str,
    *,
    owner: AccountOwner,
    get_account_sync_operation: Callable[..., Any],
) -> AccountSyncOperationResponse | None:
    """Return the operation to the owner it ran for; anyone else gets None, as for a missing one."""
    try:
        uid = uuid.UUID(operation_uid)
    except ValueError:
        return None
    operation = get_account_sync_operation(uid)
    if operation is None or operation.owner != owner:
        return None
    return operation_response(operation)
