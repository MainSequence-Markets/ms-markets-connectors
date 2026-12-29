"""Workflow-declared configuration Jobs and their immutable selection arguments."""

from __future__ import annotations

import argparse
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

ConfigurationKind = Literal["portfolio"]
CONFIGURATION_UID_ARGUMENT = "--configuration-uid"


@dataclass(frozen=True, slots=True)
class ConfigurationJobSpec:
    """The kind's Job, which runs one configuration, and the dispatcher that schedules it."""

    kind: ConfigurationKind
    workflow_key: str
    name: str
    execution_path: str
    dispatcher_workflow_key: str
    dispatcher_name: str
    dispatcher_execution_path: str


@dataclass(frozen=True, slots=True)
class ConfigurationJobSubmission:
    configuration_uid: str
    job_uid: str
    job_run_uid: str
    status: str


@dataclass(frozen=True, slots=True)
class ConfigurationJobRun:
    uid: str
    job_uid: str
    job_name: str
    # The configuration the run is read for; a tick's run read by its UID alone carries several
    # (``configuration_uids``) and names none here.
    configuration_uid: str | None
    status: str
    execution_start: Any | None
    execution_end: Any | None
    commit_hash: str | None
    runtime_image_uid: str | None
    runtime_image_digest: str | None
    command_args: list[str]
    logs_url: str | None
    failure_message: str | None
    configuration_uids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ConfigurationJobState:
    """The kind's declared Job and dispatcher (None before a push creates them) and the latest
    run per configuration."""

    job: Any | None
    latest_runs: dict[str, ConfigurationJobRun]
    dispatcher: Any | None = None


def _canonical_uid(value: Any, *, label: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError as exc:
        raise ValueError(f"{label} must be a valid UUID.") from exc


def _status(value: Any) -> str:
    raw = getattr(value, "value", value)
    status = str(raw or "QUEUED").strip().upper()
    return {
        "COMPLETE": "SUCCEEDED",
        "COMPLETED": "SUCCEEDED",
        "SUCCESS": "SUCCEEDED",
        "SUCCESSFUL": "SUCCEEDED",
        "ERROR": "FAILED",
        "ERRORED": "FAILED",
    }.get(status, status)


def _image_ready(job: Any) -> bool:
    value = getattr(job.image_status, "value", job.image_status)
    return str(value or "").strip().lower() == "ready"


def configuration_command_args(*configuration_uids: Any) -> list[str]:
    """Return the per-run arguments that select these configurations, one flag each."""
    if not configuration_uids:
        raise ValueError("A run selects at least one configuration.")
    arguments: list[str] = []
    for configuration_uid in configuration_uids:
        arguments += [
            CONFIGURATION_UID_ARGUMENT,
            _canonical_uid(configuration_uid, label="Configuration UID"),
        ]
    return arguments


def configuration_uids_from_command_args(command_args: Sequence[Any] | None) -> tuple[str, ...]:
    """Return every configuration a JobRun's arguments select, in order."""
    values = [str(value) for value in (command_args or [])]
    selected: list[str] = []
    for position, value in enumerate(values[:-1]):
        if value != CONFIGURATION_UID_ARGUMENT:
            continue
        try:
            selected.append(str(uuid.UUID(values[position + 1])))
        except ValueError:
            continue
    return tuple(dict.fromkeys(selected))


def configuration_uid_from_command_args(command_args: Sequence[Any] | None) -> str | None:
    """Return the one configuration a JobRun's arguments select, or None: a tick's run selects
    several."""
    selected = configuration_uids_from_command_args(command_args)
    return selected[0] if len(selected) == 1 else None


def _shape_run(
    run: Any, kind: ConfigurationKind, *, for_configuration: str | None = None
) -> ConfigurationJobRun:
    command_args = [str(value) for value in (run.command_args or [])]
    configuration_uids = configuration_uids_from_command_args(command_args)
    configuration_uid = for_configuration or (
        configuration_uids[0] if len(configuration_uids) == 1 else None
    )
    observability = run.observability
    status = _status(run.status)
    failure_message = None
    if status == "FAILED":
        if len(configuration_uids) > 1:
            # The tick's run fails when any of its portfolios does; its log names which.
            failure_message = f"The scheduled {kind} run failed for at least one {kind}."
        elif configuration_uids:
            failure_message = f"The {kind} update failed."
        else:
            failure_message = f"The scheduled {kind} run failed."
    return ConfigurationJobRun(
        uid=str(run.uid),
        job_uid=str(run.job_uid),
        job_name=str(run.job_name or ""),
        configuration_uid=configuration_uid,
        status=status,
        execution_start=run.execution_start,
        execution_end=run.execution_end,
        commit_hash=run.commit_hash,
        runtime_image_uid=str(run.runtime_image_uid) if run.runtime_image_uid else None,
        runtime_image_digest=run.runtime_image_digest,
        command_args=command_args,
        logs_url=observability.application_logs_url if observability else None,
        failure_message=failure_message,
        configuration_uids=configuration_uids,
    )


def _configuration_uid_argument(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("configuration UID must be a valid UUID") from exc


def _blocked(preflight: Any) -> ValueError:
    return ValueError("Portfolio preflight is blocked: " + "; ".join(preflight.blockers))


def dispatch_portfolios(
    *, kind: str, job, configurations, active: set[str], preflight_many, start_run
) -> dict[str, Any]:
    """Preflight in bulk and launch one tick for surviving configurations."""
    launched: list[dict[str, str]] = []
    skipped: list[dict[str, str]] = []
    failed: list[dict[str, str]] = []
    candidates = [
        configuration
        for configuration in configurations
        if _canonical_uid(configuration.uid, label="Configuration UID") not in active
    ]
    # Every candidate's preflight inputs at once, one read per kind (issue #46); the scheduled
    # rows above are not read again. A failed read fails each candidate, as before, unraised.
    preflights: dict[str, Any] = {}
    if candidates:
        try:
            preflights = preflight_many(candidates)
        except Exception as exc:  # noqa: BLE001 - record provider failures at the workflow boundary
            preflights = {str(configuration.uid): exc for configuration in candidates}
    allowed: list[str] = []
    for configuration in configurations:
        configuration_uid = _canonical_uid(configuration.uid, label="Configuration UID")
        if configuration_uid in active:
            skipped.append(
                {"configuration_uid": configuration_uid, "reason": "pending or running JobRun"}
            )
            continue
        # One configuration's failure must not stop the others.
        preflight = preflights[str(configuration.uid)]
        if isinstance(preflight, Exception):
            failed.append({"configuration_uid": configuration_uid, "error": "Preflight failed."})
            continue
        if not preflight.allowed:
            skipped.append(
                {"configuration_uid": configuration_uid, "reason": str(_blocked(preflight))}
            )
            continue
        allowed.append(configuration_uid)
    if allowed:
        try:
            run_uid, _ = start_run(job, allowed)
        except Exception:  # noqa: BLE001 - record provider failures at the workflow boundary
            failed += [
                {"configuration_uid": uid, "error": "Job submission failed."} for uid in allowed
            ]
        else:
            launched += [{"configuration_uid": uid, "job_run_uid": run_uid} for uid in allowed]
    return {
        "kind": kind,
        "job_uid": str(job.uid),
        "scheduled_configurations": len(configurations),
        "launched": launched,
        "skipped": skipped,
        "failed": failed,
    }


def dispatch_bars(*, job, selected, active: set[str], start_run) -> dict[str, Any]:
    """Each stored bars configuration owns its own run."""
    configuration_uids = [_canonical_uid(value, label="Configuration UID") for value in selected]
    launched: list[dict[str, str]] = []
    skipped: list[dict[str, str]] = []
    failed: list[dict[str, str]] = []
    for configuration_uid in configuration_uids:
        if configuration_uid in active:
            skipped.append(
                {"configuration_uid": configuration_uid, "reason": "pending or running JobRun"}
            )
            continue
        # One configuration's failure must not stop the others.
        try:
            submission = start_run(job, configuration_uid)
        except Exception:  # noqa: BLE001 - record provider failures at the workflow boundary
            failed.append(
                {"configuration_uid": configuration_uid, "error": "Job submission failed."}
            )
            continue
        launched.append(
            {"configuration_uid": configuration_uid, "job_run_uid": submission.job_run_uid}
        )
    return {
        "kind": "bars",
        "job_uid": str(job.uid),
        "scheduled_configurations": len(configuration_uids),
        "launched": launched,
        "skipped": skipped,
        "failed": failed,
    }
