"""Persist registration progress, sanitized failure and completion."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any, Literal

from mainsequence_command_center import OperationError
from mainsequence_command_center import OperationStepStatus as StepStatus
from msm.api.base import operation_result_rows
from msm.base import new_markets_uid

from ms_markets_connectors.operations.steps import (
    registration_steps as update_registration_steps,
)

OperationAction = Literal["plan", "execute"]


def create_asset_registration_operation(
    *,
    action: OperationAction,
    request: dict[str, Any],
    owner_uid: str | None,
    start_markets_engine: Callable[..., Any],
    AssetRegistrationOperationType: type[Any],
    AssetRegistrationOperationTableType: type[Any],
    provider_registration_steps: Callable[..., Any],
    provider_utc_now: Callable[..., Any],
) -> Any:
    from msm.bootstrap import resolve_runtime
    from msm.repositories.crud import create_model

    now = provider_utc_now()
    values = {
        "uid": new_markets_uid(),
        "owner_uid": owner_uid,
        "action": action,
        "status": "queued",
        "current_step": None,
        "steps": provider_registration_steps(action),
        "request": request,
        "result": None,
        "error": None,
        "created_at": now,
        "started_at": None,
        "updated_at": now,
        "completed_at": None,
    }
    start_markets_engine()
    runtime = resolve_runtime(
        models=[AssetRegistrationOperationTableType],
        row_model_name="AssetRegistrationOperation",
    )
    result = create_model(runtime.context, model=AssetRegistrationOperationTableType, values=values)
    rows = operation_result_rows(result)
    if not rows:
        raise RuntimeError("Asset registration operation create returned no row.")
    return AssetRegistrationOperationType.model_validate(rows[0])


def get_asset_registration_operation(
    operation_uid: uuid.UUID | str,
    *,
    start_markets_engine: Callable[..., Any],
    AssetRegistrationOperationType: type[Any],
) -> Any | None:
    start_markets_engine()
    return AssetRegistrationOperationType.get_by_uid(operation_uid)


def set_asset_registration_step(
    operation: Any,
    *,
    step_key: str,
    status: StepStatus,
    message: str | None = None,
    AssetRegistrationOperationType: type[Any],
    provider_utc_now: Callable[..., Any],
) -> Any:
    """Record one step's status on the operation in hand, and answer the row the update returns.

    The run that holds the operation is its only writer, so nothing is read first: each write
    starts from the row the previous one answered. The same holds for
    ``complete_asset_registration_operation`` and ``fail_asset_registration_operation``.
    """
    now = provider_utc_now()
    return AssetRegistrationOperationType.update(
        operation.uid,
        {
            "status": "running" if status in {"running", "succeeded"} else operation.status,
            "current_step": step_key if status == "running" else None,
            "steps": update_registration_steps(
                operation,
                now=provider_utc_now().isoformat(),
                step_key=step_key,
                status=status,
                message=message,
            ),
            "started_at": operation.started_at or now,
            "updated_at": now,
        },
    )


def complete_asset_registration_operation(
    operation: Any,
    *,
    result: dict[str, Any],
    AssetRegistrationOperationType: type[Any],
    provider_utc_now: Callable[..., Any],
) -> Any:
    now = provider_utc_now()
    return AssetRegistrationOperationType.update(
        operation.uid,
        {
            "status": "succeeded",
            "current_step": None,
            "result": result,
            "error": None,
            "updated_at": now,
            "completed_at": now,
        },
    )


def fail_asset_registration_operation(
    operation: Any,
    *,
    step_key: str,
    error: dict[str, Any],
    AssetRegistrationOperationType: type[Any],
    provider_utc_now: Callable[..., Any],
) -> Any:
    now = provider_utc_now()
    validated_error = OperationError.model_validate(error)
    failed_steps = update_registration_steps(
        operation,
        now=provider_utc_now().isoformat(),
        step_key=step_key,
        status="failed",
        message=validated_error.message,
    )
    for step in failed_steps:
        if step["status"] == "pending":
            step["status"] = "skipped"
            step["message"] = "Not run because a previous step failed."
            step["completed_at"] = now.isoformat()
    return AssetRegistrationOperationType.update(
        operation.uid,
        {
            "status": "failed",
            "current_step": step_key,
            "steps": failed_steps,
            "error": validated_error.model_dump(mode="json"),
            "updated_at": now,
            "completed_at": now,
        },
    )
