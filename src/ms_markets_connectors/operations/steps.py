"""Transitions on serialized operation records. Providers persist the results."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from typing import Any

from mainsequence_command_center import OperationStep
from mainsequence_command_center import OperationStepStatus as StepStatus

StepTimes = Mapping[str, tuple[dt.datetime, dt.datetime]]


def registration_steps(
    operation: Any,
    *,
    now: str,
    step_key: str,
    status: StepStatus,
    message: str | None,
) -> list[dict[str, Any]]:
    found = False
    updated: list[dict[str, Any]] = []
    for step in operation.steps:
        item = OperationStep.model_validate(step).model_dump(mode="json")
        if item["key"] == step_key:
            found = True
            item["status"] = status
            item["message"] = message
            if status == "running" and item.get("started_at") is None:
                item["started_at"] = now
            if status in {"succeeded", "failed", "skipped"}:
                item["completed_at"] = now
        updated.append(item)
    if not found:
        raise ValueError(f"Unknown registration operation step {step_key!r}.")
    return updated


def finished_steps(
    operation: Any,
    *,
    failed_step: str | None,
    skipped: tuple[str, ...],
    message: str | None,
    now: dt.datetime,
    skipped_message: str,
    times: StepTimes | None = None,
) -> list[dict[str, Any]]:
    """Every step in its terminal state.

    The sync runs inside one request and is written when it ends. Steps before the failed one
    succeeded, the failed one carries the error's message, and the ones after it did not run.
    Without a failure every step succeeded, except the ones named in ``skipped``, which carry
    ``skipped_message``.

    ``times`` holds the start and end of each step that ran, as the sync measured them (issue
    #46). A step it does not name runs from its recorded start, or ``now``, to ``now``.
    """
    times = times or {}
    finished: list[dict[str, Any]] = []
    failed_seen = False
    for step in operation.steps:
        item = step.model_dump(mode="json")
        if item["key"] == failed_step:
            failed_seen = True
            item.update(status="failed", message=message)
        elif failed_seen:
            item.update(status="skipped", message="Not run because a previous step failed.")
        elif item["key"] in skipped:
            item.update(status="skipped", message=skipped_message)
        else:
            item.update(status="succeeded", message=None)
        item["started_at"] = item.get("started_at") or now.isoformat()
        item["completed_at"] = now.isoformat()
        if item["status"] == "skipped":
            item["started_at"] = None
        elif item["key"] in times:
            started, completed = times[item["key"]]
            item["started_at"], item["completed_at"] = started.isoformat(), completed.isoformat()
        finished.append(item)
    return finished
