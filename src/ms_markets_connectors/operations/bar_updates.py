"""Dispatch the configured bars Job and validate run membership."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from ms_markets_connectors.operations.jobs import _canonical_uid
from ms_markets_connectors.operations.jobs import _image_ready as _job_image_is_ready
from ms_markets_connectors.operations.jobs import _status as _normalized_status
from ms_markets_connectors.providers.identity import Venue


@dataclass(frozen=True, slots=True)
class BarsUpdateSubmission:
    configuration_uid: str
    job_uid: str
    job_run_uid: str
    status: str


@dataclass(frozen=True, slots=True)
class BarsUpdateJobRun:
    uid: str
    job_uid: str
    job_name: str
    configuration_uid: str | None
    status: str
    execution_start: dt.datetime | None
    execution_end: dt.datetime | None
    commit_hash: str | None
    runtime_image_uid: str | None
    runtime_image_digest: str | None
    command_args: list[str]
    logs_url: str | None
    failure_message: str | None


def _resolve_update_job(
    *,
    bars_update_execution_path: str,
    bars_update_job_name: str,
    bars_workflow_path: Any,
) -> Any:
    from mainsequence.client import Job

    jobs = list(Job.filter(name=bars_update_job_name, timeout=60))
    if not jobs:
        raise ValueError(
            f"The {bars_update_job_name!r} Job has not been deployed for this branch; a "
            f"push of {bars_workflow_path} creates it."
        )
    if len(jobs) > 1:
        raise RuntimeError(f"More than one branch Job is named {bars_update_job_name!r}.")
    job = jobs[0]
    if job.execution_path != bars_update_execution_path:
        raise RuntimeError(f"The {bars_update_job_name!r} Job does not use the reviewed launcher.")
    if not _job_image_is_ready(job):
        raise ValueError(f"The {bars_update_job_name!r} Job image is not ready.")
    return job


def launch_bars_update(
    configuration_uid: uuid.UUID | str,
    *,
    resolve_market_data_update: Callable[..., Any],
    resolve_update_job: Callable[..., Any],
) -> BarsUpdateSubmission:
    """Preflight one stored configuration and enqueue the canonical branch Job."""
    canonical_configuration_uid = _canonical_uid(
        configuration_uid,
        label="Configuration UID",
    )
    resolve_market_data_update(configuration_uid=canonical_configuration_uid)
    return _start_update(resolve_update_job(), canonical_configuration_uid)


def _start_update(job: Any, configuration_uid: str) -> BarsUpdateSubmission:
    payload = job.run_job(
        timeout=60,
        command_args=["--configuration-uid", configuration_uid],
    )
    job_run_uid = payload.get("uid") or payload.get("job_run_uid")
    if not job_run_uid:
        raise RuntimeError("Main Sequence accepted the Job request without returning a JobRun UID.")
    return BarsUpdateSubmission(
        configuration_uid=configuration_uid,
        job_uid=str(job.uid),
        job_run_uid=str(job_run_uid),
        status=_normalized_status(payload.get("status")),
    )


def _configuration_uid_from_args(command_args: list[str]) -> str | None:
    try:
        option_index = command_args.index("--configuration-uid")
        value = command_args[option_index + 1]
    except (ValueError, IndexError):
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def get_bars_update_job_run(
    job_run_uid: uuid.UUID | str, *, bars_update_job_name: str, venue: Venue
) -> BarsUpdateJobRun | None:
    """Return a sanitized projection of one generic provider bars JobRun."""
    from mainsequence.client import JobRun

    canonical_job_run_uid = _canonical_uid(job_run_uid, label="JobRun UID")
    runs = list(JobRun.filter(uid=canonical_job_run_uid, timeout=60))
    if not runs:
        return None
    if len(runs) > 1:
        raise RuntimeError(f"More than one JobRun resolved for UID {canonical_job_run_uid!r}.")
    run = runs[0]
    if run.job_name != bars_update_job_name:
        return None
    command_args = [str(value) for value in (run.command_args or [])]
    observability = run.observability
    status = _normalized_status(run.status)
    return BarsUpdateJobRun(
        uid=str(run.uid),
        job_uid=str(run.job_uid),
        job_name=str(run.job_name),
        configuration_uid=_configuration_uid_from_args(command_args),
        status=status,
        execution_start=run.execution_start,
        execution_end=run.execution_end,
        commit_hash=run.commit_hash,
        runtime_image_uid=(str(run.runtime_image_uid) if run.runtime_image_uid else None),
        runtime_image_digest=run.runtime_image_digest,
        command_args=command_args,
        logs_url=(observability.application_logs_url if observability else None),
        failure_message=(f"The {venue.title} bars update failed." if status == "FAILED" else None),
    )


def _recent_update_runs(job_uid: Any, *, run_scan_limit: Any) -> Iterator[Any]:
    from mainsequence.client import JobRun

    return JobRun.iter_filter(job__uid=str(job_uid), max_items=run_scan_limit, timeout=60)


def _active_configuration_uids(
    job: Any,
    *,
    running_job_statuses: frozenset[str],
    configuration_uid_from_command_args: Callable[..., Any],
    recent_update_runs: Callable[..., Any],
) -> set[str]:
    active: set[str] = set()
    for run in recent_update_runs(job.uid):
        configuration_uid = configuration_uid_from_command_args(run.command_args)
        if configuration_uid is not None and _normalized_status(run.status) in (
            running_job_statuses
        ):
            active.add(configuration_uid)
    return active


def dispatch_scheduled_bar_updates(
    *,
    scheduled_bar_configuration_uids: Callable[..., Any],
    active_configuration_uids: Callable[..., Any],
    resolve_update_job: Callable[..., Any],
) -> dict[str, Any]:
    """Start one bars Job run per enabled, scheduled configuration.

    The dispatcher's scheduled run calls this; it holds ``runner`` on the bars Job. A
    configuration with a pending or running run is skipped. There is no preflight: each run
    resolves its configuration and records its own failure. One failed start does not stop the
    others.
    """
    job = resolve_update_job()
    from ms_markets_connectors.operations.jobs import dispatch_bars

    return dispatch_bars(
        job=job,
        selected=scheduled_bar_configuration_uids(),
        active=active_configuration_uids(job),
        start_run=_start_update,
    )
