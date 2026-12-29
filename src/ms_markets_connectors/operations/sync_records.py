"""Record completed, failed and deferred sync steps in the supplied operation store."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from mainsequence_command_center import OperationError, OperationStep
from msm.base import new_markets_uid

from ms_markets_connectors.contracts.account_sync import ACCOUNT_SYNC_ACTION
from ms_markets_connectors.operations.steps import finished_steps as _finished_steps
from ms_markets_connectors.services.ownership import AccountOwner
from ms_markets_connectors.services.sync import (
    CAPTURE_STEP,
    NO_TARGET_MESSAGE,
)

StepTimes = Mapping[str, tuple[dt.datetime, dt.datetime]]


def start_account_sync_operation(
    *,
    account_uid: str,
    owner: AccountOwner,
    account_sync_steps: Sequence[str],
    AccountSyncOperationType: type[Any],
    start_engine: Callable[..., Any],
    provider_utc_now: Callable[..., Any],
) -> Any:
    """Record a sync that starts now, with its first step running."""
    now = provider_utc_now()
    steps = [
        OperationStep(
            key=key,
            label=label,
            status="running" if key == CAPTURE_STEP else "pending",
            started_at=now if key == CAPTURE_STEP else None,
        ).model_dump(mode="json")
        for key, label in account_sync_steps
    ]
    start_engine()
    return AccountSyncOperationType.create(
        {
            "uid": new_markets_uid(),
            **owner.column_values(),
            "account_uid": account_uid,
            "action": ACCOUNT_SYNC_ACTION,
            "status": "running",
            "current_step": CAPTURE_STEP,
            "steps": steps,
            "request": {"account_uid": account_uid},
            "result": None,
            "error": None,
            "created_at": now,
            "started_at": now,
            "updated_at": now,
            "completed_at": None,
        }
    )


def succeed_account_sync_operation(
    operation: Any,
    *,
    result: dict[str, Any],
    skipped: tuple[str, ...] = (),
    skipped_message: str = NO_TARGET_MESSAGE,
    times: StepTimes | None = None,
    AccountSyncOperationType: type[Any],
    provider_utc_now: Callable[..., Any],
) -> Any:
    """End the sync as succeeded; the ``skipped`` steps say why with ``skipped_message``."""
    now = provider_utc_now()
    return AccountSyncOperationType.update(
        operation.uid,
        {
            "status": "succeeded",
            "current_step": None,
            "steps": _finished_steps(
                operation,
                failed_step=None,
                skipped=skipped,
                message=None,
                now=now,
                skipped_message=skipped_message,
                times=times,
            ),
            "result": result,
            "error": None,
            "updated_at": now,
            "completed_at": now,
        },
    )


def fail_account_sync_operation(
    operation: Any,
    *,
    error: OperationError,
    step: str | None = None,
    times: StepTimes | None = None,
    AccountSyncOperationType: type[Any],
    provider_utc_now: Callable[..., Any],
) -> Any:
    """End the sync as failed at ``step``, the capture when none is named."""
    now = provider_utc_now()
    failed_step = step or operation.current_step or CAPTURE_STEP
    return AccountSyncOperationType.update(
        operation.uid,
        {
            "status": "failed",
            "current_step": failed_step,
            "steps": _finished_steps(
                operation,
                skipped_message=NO_TARGET_MESSAGE,
                failed_step=failed_step,
                skipped=(),
                message=error.message,
                now=now,
                times=times,
            ),
            "error": error.model_dump(mode="json"),
            "updated_at": now,
            "completed_at": now,
        },
    )


def get_account_sync_operation(
    operation_uid: uuid.UUID | str,
    *,
    AccountSyncOperationType: type[Any],
    start_engine: Callable[..., Any],
) -> Any | None:
    start_engine()
    return AccountSyncOperationType.get_by_uid(operation_uid)
