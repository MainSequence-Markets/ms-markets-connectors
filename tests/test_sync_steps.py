"""Measure one sync directly, independent of HTTP requests and storage."""

import datetime as dt
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from mainsequence_command_center import OperationStep

from ms_markets_connectors.operations.steps import finished_steps
from ms_markets_connectors.services.sync import ALLOCATE_STEP, CAPTURE_STEP, SIZE_STEP, synchronize

STEPS = (CAPTURE_STEP, SIZE_STEP, ALLOCATE_STEP)


@pytest.mark.parametrize("failure", [None, CAPTURE_STEP, SIZE_STEP, ALLOCATE_STEP])
def test_sync_closes_measured_steps_and_never_starts_skipped_work(failure):
    at = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
    clock = [at + dt.timedelta(seconds=n) for n in (0, 1, 3, 7)]
    operation = SimpleNamespace(
        steps=[OperationStep(key=k, label=k, status="pending") for k in STEPS]
    )
    capture = Mock(return_value={"time_index": at, "holdings_set_uid": "snapshot"})
    size = Mock(return_value="units")
    allocate = Mock(return_value="allocation")
    actions = dict(zip(STEPS, (capture, size, allocate), strict=True))
    if failure:
        actions[failure].side_effect = ValueError("private")
    saved = Mock()
    log = Mock()
    synchronize(
        "account",
        owner="owner",
        start=Mock(return_value=operation),
        credentials_or_error=Mock(),
        build_client=Mock(),
        capture=capture,
        target_or_error=Mock(),
        prices=Mock(),
        size=size,
        allocate=allocate,
        deferred_type=LookupError,
        format_result=Mock(),
        success=saved,
        failure=saved,
        public_error=lambda exc: "failed",
        respond=lambda row: row,
        log_timings=log,
        now=iter(clock).__next__,
    )
    saved.assert_called_once()
    values = saved.call_args.kwargs
    assert values.get("step") == failure
    measured = values["times"]
    stop = STEPS.index(failure) + 1 if failure else len(STEPS)
    assert measured == {k: (clock[i], clock[i + 1]) for i, k in enumerate(STEPS[:stop])}
    assert [k for k, action in actions.items() if action.called] == list(STEPS[:stop])
    assert log.call_args.args[1:3] == ("failed" if failure else "succeeded", measured)
    rows = finished_steps(
        operation,
        failed_step=failure,
        skipped=(),
        message="failed",
        now=clock[-1],
        skipped_message="skipped",
        times=measured,
    )
    for i, step in enumerate(rows):
        if i >= stop:
            assert step["status"] == "skipped" and step["started_at"] is None
        else:
            assert step["status"] == ("failed" if step["key"] == failure else "succeeded")
            assert (step["started_at"], step["completed_at"]) == (
                clock[i].isoformat(),
                clock[i + 1].isoformat(),
            )
