"""Scheduling decisions are independent of provider job discovery or persistence."""

from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest

from ms_markets_connectors.operations.jobs import dispatch_bars, dispatch_portfolios

JOB = SimpleNamespace(uid="worker")
A, B, C, D = (str(UUID(int=n)) for n in range(1, 5))
ROWS = [SimpleNamespace(uid=UUID(value)) for value in (A, B, C, D)]
READY = SimpleNamespace(allowed=True)


def schedule(preflight, start):
    return dispatch_portfolios(
        kind="portfolio",
        job=JOB,
        configurations=ROWS,
        active={B},
        preflight_many=preflight,
        start_run=start,
    )


def test_portfolio_tick_is_bulk_and_reports_per_configuration_outcomes():
    blocked = SimpleNamespace(allowed=False, blockers=["No observations"])
    check = Mock(return_value={A: READY, C: blocked, D: ConnectionError("private")})
    start = Mock(return_value=("tick", None))
    result = schedule(check, start)

    check.assert_called_once_with([ROWS[0], ROWS[2], ROWS[3]])
    start.assert_called_once_with(JOB, [A])
    assert result["launched"] == [{"configuration_uid": A, "job_run_uid": "tick"}]
    assert result["skipped"] == [
        {"configuration_uid": B, "reason": "pending or running JobRun"},
        {"configuration_uid": C, "reason": "Portfolio preflight is blocked: No observations"},
    ]
    assert result["failed"] == [{"configuration_uid": D, "error": "Preflight failed."}]


@pytest.mark.parametrize(
    "fail_at,reason", [("check", "Preflight failed."), ("start", "Job submission failed.")]
)
def test_failure_covers_every_affected_row_without_exposing_provider_errors(fail_at, reason):
    check = Mock(return_value={uid: READY for uid in (A, C, D)})
    start = Mock()
    (check if fail_at == "check" else start).side_effect = RuntimeError("private")
    result = schedule(check, start)
    if fail_at == "check":
        start.assert_not_called()
    else:
        start.assert_called_once_with(JOB, [A, C, D])
    assert result["failed"] == [{"configuration_uid": uid, "error": reason} for uid in (A, C, D)]
    assert result["launched"] == []


def test_a_failed_bars_submission_does_not_block_independent_runs():
    start = Mock(side_effect=[RuntimeError("private"), SimpleNamespace(job_run_uid="run")])
    result = dispatch_bars(job=JOB, selected=[A, B, C], active={B}, start_run=start)
    assert [call.args for call in start.call_args_list] == [(JOB, A), (JOB, C)]
    assert result["failed"] == [{"configuration_uid": A, "error": "Job submission failed."}]
    assert result["launched"] == [{"configuration_uid": C, "job_run_uid": "run"}]
