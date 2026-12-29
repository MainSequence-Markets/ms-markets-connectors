"""Dispatch workflow-defined portfolio jobs and map their immutable run arguments."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Sequence
from typing import Any, Literal

from ms_markets_connectors.operations.jobs import (
    ConfigurationJobRun,
    ConfigurationJobState,
    ConfigurationJobSubmission,
    _canonical_uid,
    _image_ready,
    _shape_run,
    _status,
    configuration_command_args,
    configuration_uids_from_command_args,
)

ConfigurationKind = Literal["portfolio"]

RUN_SCAN_LIMIT = 500

RUNNING_JOB_STATUSES = frozenset({"PENDING", "QUEUED", "RUNNING", "STARTED"})

SCHEDULED_ARGUMENT = "--scheduled"


def _resolve_declared_job(name: str, execution_path: str, *, PlatformJob: type[Any]) -> Any | None:
    jobs = list(PlatformJob.filter(name=name, timeout=60))
    if not jobs:
        return None
    if len(jobs) > 1:
        raise RuntimeError(f"More than one branch Job is named {name!r}.")
    job = jobs[0]
    if job.execution_path != execution_path:
        raise RuntimeError(f"The {name!r} Job does not run {execution_path!r}.")
    return job


def resolve_configuration_job(
    kind: ConfigurationKind, *, job_specs: Any, resolve_declared_job: Callable[..., Any]
) -> Any | None:
    """Return this branch's declared Job for ``kind``, or None until a push creates it."""
    spec = job_specs[kind]
    return resolve_declared_job(spec.name, spec.execution_path)


def resolve_dispatcher_job(
    kind: ConfigurationKind, *, job_specs: Any, resolve_declared_job: Callable[..., Any]
) -> Any | None:
    """Return the dispatcher that holds the schedule of ``kind``, or None until a push creates it."""
    spec = job_specs[kind]
    return resolve_declared_job(spec.dispatcher_name, spec.dispatcher_execution_path)


def require_configuration_job(
    kind: ConfigurationKind,
    *,
    job_specs: Any,
    workflow_path: Any,
    provider_resolve_configuration_job: Callable[..., Any],
) -> Any:
    """Return the declared Job for ``kind`` once it exists and its image is ready."""
    spec = job_specs[kind]
    job = provider_resolve_configuration_job(kind)
    if job is None:
        raise ValueError(
            f"The {spec.name!r} Job does not exist on this branch yet; a push of "
            f"{workflow_path} creates it."
        )
    if not _image_ready(job):
        raise ValueError(f"The {spec.name!r} Job image is not ready.")
    return job


def _recent_job_runs(job_uid: Any) -> Iterator[Any]:
    from mainsequence.client import JobRun

    return JobRun.iter_filter(job__uid=str(job_uid), max_items=RUN_SCAN_LIMIT, timeout=60)


def _latest_runs(
    job: Any, wanted: set[str], kind: ConfigurationKind
) -> dict[str, ConfigurationJobRun]:
    latest: dict[str, ConfigurationJobRun] = {}
    if not wanted:
        return latest
    for run in _recent_job_runs(job.uid):
        for configuration_uid in configuration_uids_from_command_args(run.command_args):
            if configuration_uid in wanted and configuration_uid not in latest:
                latest[configuration_uid] = _shape_run(
                    run, kind, for_configuration=configuration_uid
                )
        if len(latest) == len(wanted):
            break
    return latest


def configuration_job_state(
    kind: ConfigurationKind,
    configuration_uids: Iterable[Any],
    *,
    provider_resolve_configuration_job: Callable[..., Any],
    provider_resolve_dispatcher_job: Callable[..., Any],
) -> ConfigurationJobState:
    """Resolve the kind's Job, its dispatcher and the newest run of each listed configuration."""
    wanted = {_canonical_uid(value, label="Configuration UID") for value in configuration_uids}
    job = provider_resolve_configuration_job(kind)
    latest = _latest_runs(job, wanted, kind) if job is not None else {}
    return ConfigurationJobState(
        job=job, latest_runs=latest, dispatcher=provider_resolve_dispatcher_job(kind)
    )


def list_configuration_runs(
    configuration: Any,
    *,
    kind: ConfigurationKind,
    limit: int = 25,
    provider_resolve_configuration_job: Callable[..., Any],
) -> list[ConfigurationJobRun]:
    """Return the configuration's newest runs, newest first."""
    job = provider_resolve_configuration_job(kind)
    if job is None:
        return []
    target = _canonical_uid(configuration.uid, label="Configuration UID")
    result: list[ConfigurationJobRun] = []
    for run in _recent_job_runs(job.uid):
        if target in configuration_uids_from_command_args(run.command_args):
            result.append(_shape_run(run, kind, for_configuration=target))
            if len(result) >= limit:
                break
    return result


def list_portfolio_job_runs(
    configuration_uid: Any,
    *,
    limit: int = 25,
    get_portfolio_configuration: Callable[..., Any],
    provider_list_configuration_runs: Callable[..., Any],
) -> list[ConfigurationJobRun]:
    configuration = get_portfolio_configuration(configuration_uid)
    if configuration is None:
        raise LookupError(f"Portfolio configuration {configuration_uid!s} does not exist.")
    return provider_list_configuration_runs(configuration, kind="portfolio", limit=limit)


def get_configuration_job_run(
    job_run_uid: Any,
    *,
    job_specs: Any,
    provider_resolve_configuration_job: Callable[..., Any],
) -> ConfigurationJobRun | None:
    """Return a run of this branch's portfolio Job, or None for any other run."""
    from mainsequence.client import JobRun

    rows = list(JobRun.filter(uid=_canonical_uid(job_run_uid, label="JobRun UID"), timeout=60))
    if not rows:
        return None
    if len(rows) > 1:
        raise RuntimeError(f"JobRun {job_run_uid!s} resolved more than once.")
    run = rows[0]
    spec = next((value for value in job_specs.values() if value.name == run.job_name), None)
    if spec is None or not run.job_uid:
        return None
    job = provider_resolve_configuration_job(spec.kind)
    if job is None or str(job.uid) != str(run.job_uid):
        return None
    return _shape_run(run, spec.kind)


def _start_job_run(job: Any, configuration_uids: Sequence[str]) -> tuple[str, str]:
    """Start one run of ``job`` for these configurations; answer its UID and status."""
    payload = job.run_job(timeout=60, command_args=configuration_command_args(*configuration_uids))
    run_uid = payload.get("uid") or payload.get("job_run_uid")
    if not run_uid:
        raise RuntimeError("Main Sequence accepted the Job without returning a JobRun UID.")
    return str(run_uid), _status(payload.get("status"))


def _start_run(job: Any, configuration_uid: str) -> ConfigurationJobSubmission:
    run_uid, status = _start_job_run(job, [configuration_uid])
    return ConfigurationJobSubmission(configuration_uid, str(job.uid), run_uid, status)


def launch_configuration_job(
    configuration: Any,
    *,
    kind: ConfigurationKind,
    provider_require_configuration_job: Callable[..., Any],
) -> ConfigurationJobSubmission:
    """Start one run of the kind's Job for ``configuration``."""
    job = provider_require_configuration_job(kind)
    configuration_uid = _canonical_uid(configuration.uid, label="Configuration UID")
    latest = _latest_runs(job, {configuration_uid}, kind).get(configuration_uid)
    if latest is not None and latest.status in RUNNING_JOB_STATUSES:
        raise ValueError(f"{kind.title()} configuration already has a pending or running JobRun.")
    return _start_run(job, configuration_uid)


def _blocked(preflight: Any) -> ValueError:
    return ValueError("Portfolio preflight is blocked: " + "; ".join(preflight.blockers))


def require_portfolio_preflight(
    configuration_uid: Any,
    *,
    configuration: Any = None,
    held: Any = None,
    preflight_portfolio_configuration: Callable[..., Any],
) -> None:
    """Raise ValueError naming the blockers when the portfolio cannot run.

    A caller that holds the configuration, or inputs it just wrote (``HeldPortfolioInputs``),
    passes them and they are not read again.
    """
    preflight = preflight_portfolio_configuration(
        configuration_uid, configuration=configuration, held=held
    )
    if not preflight.allowed:
        raise _blocked(preflight)


def launch_portfolio_job(
    configuration_uid: Any,
    *,
    configuration: Any = None,
    held: Any = None,
    get_portfolio_configuration: Callable[..., Any],
    provider_require_portfolio_preflight: Callable[..., Any],
    provider_launch_configuration_job: Callable[..., Any],
) -> ConfigurationJobSubmission:
    """Start one portfolio run once its preflight allows it.

    The configuration is read once, unless the caller holds it (a create that starts its first
    run passes it and what it wrote, ``held``).
    """
    if configuration is None:
        configuration = get_portfolio_configuration(configuration_uid)
    if configuration is None:
        raise LookupError(f"Portfolio configuration {configuration_uid!s} does not exist.")
    provider_require_portfolio_preflight(configuration.uid, configuration=configuration, held=held)
    return provider_launch_configuration_job(configuration, kind="portfolio")


def _active_configuration_uids(job: Any) -> set[str]:
    active: set[str] = set()
    for run in _recent_job_runs(job.uid):
        if _status(run.status) in RUNNING_JOB_STATUSES:
            active.update(configuration_uids_from_command_args(run.command_args))
    return active


def dispatch_scheduled_configurations(
    kind: ConfigurationKind,
    *,
    preflight_portfolio_configurations: Callable[..., Any],
    scheduled_portfolio_configurations: Callable[..., Any],
    provider_require_configuration_job: Callable[..., Any],
) -> dict[str, Any]:
    """Start one run of the kind's Job for the whole tick: all the dispatcher does.

    The dispatcher's scheduled run calls this; it holds ``runner`` on the kind's Job. A
    configuration with a pending or running run is skipped, and so is a portfolio whose
    preflight is blocked. The preflights of all the others read their inputs together, one read
    per kind, and every configuration they allow goes in one JobRun, which runs them in one
    ``run_portfolios`` call (ADR 0013, as amended): one start and one drain for the tick, and no
    run waits for another's update. When that start fails, every one of them is failed.
    """
    job = provider_require_configuration_job(kind)
    configurations = scheduled_portfolio_configurations()
    active = _active_configuration_uids(job)
    from ms_markets_connectors.operations.jobs import dispatch_portfolios

    return dispatch_portfolios(
        kind=kind,
        job=job,
        configurations=configurations,
        active=active,
        preflight_many=preflight_portfolio_configurations,
        start_run=_start_job_run,
    )
