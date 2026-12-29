from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from adapter import provider

bar_updates = provider.module("operations.bar_updates")
BARS_UPDATE_EXECUTION_PATH = provider.symbol(
    "operations.bar_updates", "{prefix}_BARS_UPDATE_EXECUTION_PATH"
)
BARS_UPDATE_JOB_NAME = provider.symbol("operations.bar_updates", "{prefix}_BARS_UPDATE_JOB_NAME")
BARS_WORKFLOW_PATH = provider.symbol("operations.bar_updates", "{prefix}_BARS_WORKFLOW_PATH")
get_bars_update_job_run = provider.symbol(
    "operations.bar_updates", "get_{name}_bars_update_job_run"
)
launch_bars_update = provider.symbol("operations.bar_updates", "launch_{name}_bars_update")
RUN_SCAN_LIMIT = provider.module("operations.configuration_jobs").RUN_SCAN_LIMIT

CONFIGURATION_UID = "11111111-1111-4111-8111-111111111111"
JOB_UID = "22222222-2222-4222-8222-222222222222"
JOB_RUN_UID = "33333333-3333-4333-8333-333333333333"
A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
C = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"


def _ready_job() -> SimpleNamespace:
    return SimpleNamespace(
        uid=JOB_UID,
        name=BARS_UPDATE_JOB_NAME,
        execution_path=BARS_UPDATE_EXECUTION_PATH,
        image_status="READY",
        run_job=Mock(return_value={"uid": JOB_RUN_UID, "status": "PENDING"}),
    )


def test_launch_preflights_and_enqueues_only_configuration_uid() -> None:
    job = _ready_job()
    with (
        patch(f"{provider.package}.market_data.resolve_market_data_update") as resolve,
        patch("mainsequence.client.Job.filter", return_value=[job]) as job_filter,
    ):
        submission = launch_bars_update(CONFIGURATION_UID)

    resolve.assert_called_once_with(configuration_uid=CONFIGURATION_UID)
    job_filter.assert_called_once_with(name=BARS_UPDATE_JOB_NAME, timeout=60)
    job.run_job.assert_called_once_with(
        timeout=60,
        command_args=["--configuration-uid", CONFIGURATION_UID],
    )
    assert submission.configuration_uid == CONFIGURATION_UID
    assert submission.job_uid == JOB_UID
    assert submission.job_run_uid == JOB_RUN_UID
    assert submission.status == "PENDING"


@pytest.mark.parametrize(
    ("jobs", "message"),
    [
        ([], "has not been deployed"),
        ([_ready_job(), _ready_job()], "More than one branch Job"),
    ],
)
def test_launch_requires_exactly_one_branch_job(jobs: list, message: str) -> None:
    with (
        patch(f"{provider.package}.market_data.resolve_market_data_update"),
        patch("mainsequence.client.Job.filter", return_value=jobs),
        pytest.raises((ValueError, RuntimeError), match=message),
    ):
        launch_bars_update(CONFIGURATION_UID)


def test_launch_rejects_non_ready_job() -> None:
    job = _ready_job()
    job.image_status = "BUILDING"
    with (
        patch(f"{provider.package}.market_data.resolve_market_data_update"),
        patch("mainsequence.client.Job.filter", return_value=[job]),
        pytest.raises(ValueError, match="image is not ready"),
    ):
        launch_bars_update(CONFIGURATION_UID)

    job.run_job.assert_not_called()


def test_launch_rejects_unreviewed_execution_path() -> None:
    job = _ready_job()
    job.execution_path = "src/jobs/something_else.py"
    with (
        patch(f"{provider.package}.market_data.resolve_market_data_update"),
        patch("mainsequence.client.Job.filter", return_value=[job]),
        pytest.raises(RuntimeError, match="reviewed launcher"),
    ):
        launch_bars_update(CONFIGURATION_UID)

    job.run_job.assert_not_called()


def test_job_run_projection_is_pollable_and_sanitized() -> None:
    now = datetime.now(UTC)
    run = SimpleNamespace(
        uid=JOB_RUN_UID,
        job_uid=JOB_UID,
        job_name=BARS_UPDATE_JOB_NAME,
        command_args=["--configuration-uid", CONFIGURATION_UID],
        status="ERRORED",
        execution_start=now,
        execution_end=now,
        commit_hash="abc123",
        runtime_image_uid="44444444-4444-4444-8444-444444444444",
        runtime_image_digest="sha256:123",
        observability=SimpleNamespace(application_logs_url="https://logs.example/run"),
        response_error={"message": "private provider exception"},
    )
    with patch("mainsequence.client.JobRun.filter", return_value=[run]) as job_run_filter:
        result = get_bars_update_job_run(JOB_RUN_UID)

    job_run_filter.assert_called_once_with(uid=JOB_RUN_UID, timeout=60)
    assert result is not None
    assert result.configuration_uid == CONFIGURATION_UID
    assert result.status == "FAILED"
    assert result.logs_url == "https://logs.example/run"
    assert result.failure_message == f"The {provider.title} bars update failed."
    assert "private provider exception" not in repr(result)


def test_job_run_projection_hides_unrelated_jobs() -> None:
    run = SimpleNamespace(job_name="Some Other Job")
    with patch("mainsequence.client.JobRun.filter", return_value=[run]):
        assert get_bars_update_job_run(JOB_RUN_UID) is None


class FakeBarsJob:
    def __init__(self, *, image_status: str = "READY", failing: set[str] | None = None) -> None:
        self.uid = JOB_UID
        self.name = BARS_UPDATE_JOB_NAME
        self.execution_path = BARS_UPDATE_EXECUTION_PATH
        self.image_status = image_status
        self.failing = failing or set()
        self.calls: list[list[str]] = []

    def run_job(self, *, timeout=None, command_args=None):
        if command_args[1] in self.failing:
            raise RuntimeError("Job 'x' did not start.")
        self.calls.append(list(command_args))
        return {"job_run_uid": f"run-{len(self.calls)}", "status": "PENDING"}


def _bars_run(configuration_uid: str | None, *, status: str = "SUCCEEDED") -> SimpleNamespace:
    command_args = ["--configuration-uid", configuration_uid] if configuration_uid else []
    return SimpleNamespace(job_uid=JOB_UID, status=status, command_args=command_args)


@pytest.fixture
def bars_platform(monkeypatch):
    """Fake `Job` and `JobRun` clients and the enabled configurations, newest runs first."""
    state = SimpleNamespace(jobs=[], runs=[], enabled=[], reads=0)

    class Job:
        @classmethod
        def filter(cls, *, name, timeout):
            return [job for job in state.jobs if job.name == name]

    class JobRun:
        @classmethod
        def iter_filter(cls, *, job__uid, max_items, timeout):
            assert max_items == RUN_SCAN_LIMIT
            yield from (run for run in state.runs if run.job_uid == job__uid)

    def enabled_configurations():
        state.reads += 1
        return [uuid.UUID(value) for value in state.enabled]

    monkeypatch.setattr("mainsequence.client.Job", Job)
    monkeypatch.setattr("mainsequence.client.JobRun", JobRun)
    monkeypatch.setattr(
        f"{provider.package}.market_data.scheduled_bar_configuration_uids", enabled_configurations
    )
    return state


def test_scheduled_run_starts_one_bars_run_per_enabled_configuration(bars_platform) -> None:
    job = FakeBarsJob(failing={C})
    bars_platform.jobs = [job]
    bars_platform.enabled = [A, B, C]
    bars_platform.runs = [_bars_run(B, status="QUEUED"), _bars_run(None), _bars_run(A)]

    summary = bar_updates.dispatch_scheduled_bar_updates()

    # No preflight: every enabled configuration without an active run is started.
    assert job.calls == [["--configuration-uid", A]]
    assert summary["kind"] == "bars"
    assert summary["job_uid"] == JOB_UID
    assert summary["scheduled_configurations"] == 3
    assert summary["launched"] == [{"configuration_uid": A, "job_run_uid": "run-1"}]
    assert summary["skipped"] == [{"configuration_uid": B, "reason": "pending or running JobRun"}]
    assert [item["configuration_uid"] for item in summary["failed"]] == [C]


@pytest.mark.parametrize(
    ("jobs", "message"),
    [([], BARS_WORKFLOW_PATH), ([FakeBarsJob(image_status="BUILDING")], "not ready")],
)
def test_scheduled_run_needs_the_declared_bars_job_before_reading_configurations(
    bars_platform, jobs, message
) -> None:
    bars_platform.jobs = jobs
    bars_platform.enabled = [A]

    with pytest.raises(ValueError, match=message):
        bar_updates.dispatch_scheduled_bar_updates()

    assert bars_platform.reads == 0
    assert all(job.calls == [] for job in jobs)


def test_enabled_and_scheduled_bar_configurations_are_dispatched() -> None:
    BarsConfigurationTable = provider.symbol(
        "market_data.configurations", "{title}BarsConfigurationTable"
    )
    scheduled_bar_configuration_uids = provider.module(
        "market_data.configurations"
    ).scheduled_bar_configuration_uids

    context = object()
    with (
        patch(f"{provider.package}.runtime.account_runtime_models", return_value=[]),
        patch(f"{provider.package}.runtime.start_markets_engine") as start,
        patch("msm.bootstrap.resolve_runtime", return_value=SimpleNamespace(context=context)),
        patch(
            "msm.repositories.base.compile_markets_statement", return_value="select-enabled"
        ) as compile_statement,
        patch(
            "msm.repositories.base.execute_markets_operation",
            return_value={"rows": [{"uid": B}, {"uid": A}]},
        ) as execute_operation,
    ):
        assert scheduled_bar_configuration_uids() == [uuid.UUID(B), uuid.UUID(A)]

    start.assert_called_once()
    execute_operation.assert_called_once_with("select-enabled", context=context)
    statement = compile_statement.call_args.args[0]
    table = BarsConfigurationTable.__table__.name
    sql = " ".join(str(statement.compile(compile_kwargs={"literal_binds": True})).split())
    # Both flags decide: an unscheduled configuration still runs on demand (revision 0024). A
    # `portfolios` feed keeps pricing the portfolios not yet adopted that name it (ADR 0028).
    # Each Binance installation dispatches only its own family.
    scope = ""
    if provider.name == "binance":
        family = provider.module("settings").FAMILY
        scope = f"{table}.feed = '{family}' AND "
    assert sql == (
        f"SELECT {table}.uid FROM {table} WHERE {scope}{table}.enabled IS true "
        f"AND {table}.scheduled IS true "
        f"ORDER BY {table}.name ASC, {table}.uid ASC"
    )


@pytest.mark.parametrize(
    "argv",
    [[], ["--configuration-uid", A], ["--scheduled", "--configuration-uid", A]],
)
def test_bars_dispatcher_takes_only_the_scheduled_argument(argv) -> None:
    with pytest.raises(SystemExit):
        bar_updates.build_bars_dispatcher_argument_parser().parse_args(argv)
    assert bar_updates.build_bars_dispatcher_argument_parser().parse_args(["--scheduled"]).scheduled


def test_bars_dispatcher_job_runs_the_scheduled_dispatch(monkeypatch) -> None:
    dispatched = []
    monkeypatch.setattr(
        bar_updates,
        "dispatch_scheduled_bar_updates",
        lambda: dispatched.append("bars") or {"kind": "bars", "failed": []},
    )

    assert bar_updates.run_bars_dispatcher_job(["--scheduled"])["kind"] == "bars"
    assert dispatched == ["bars"]
    with pytest.raises(SystemExit):
        bar_updates.run_bars_dispatcher_job([])
    assert dispatched == ["bars"]
