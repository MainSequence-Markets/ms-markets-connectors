"""One durable capture, target sizing and allocation, with injected provider I/O."""

from __future__ import annotations

import datetime as dt
import time
from collections.abc import Callable
from typing import Any

from .markets import all_together

CAPTURE_STEP = "capture_holdings"
SIZE_STEP = "size_targets"
ALLOCATE_STEP = "allocate_funds"
NO_TARGET_MESSAGE = "Not run: the account has no target, or the capture published no snapshot."
DEFERRED_MESSAGE = (
    "Deferred: a portfolio of the account target has not had its first rebalance; the result's "
    "allocation_deferred says which and when."
)


class VenueTime:
    """Seconds spent in venue calls during one sync, for the sync's timing log line."""

    def __init__(self) -> None:
        self.seconds = 0.0

    def timed(self, call: Callable[..., Any]) -> Callable[..., Any]:
        def run(*args: Any, **kwargs: Any) -> Any:
            started = time.monotonic()
            try:
                return call(*args, **kwargs)
            finally:
                self.seconds += time.monotonic() - started

        return run


class TimedClient:
    """A venue trading client whose calls add to ``VenueTime``."""

    def __init__(self, client: Any, venue: VenueTime) -> None:
        self._client = client
        self._venue = venue

    def __getattr__(self, name: str) -> Any:
        value = getattr(self._client, name)
        return self._venue.timed(value) if callable(value) else value


def synchronize(
    account_uid: str,
    *,
    owner: Any,
    start: Callable,
    credentials_or_error: Callable,
    build_client: Callable,
    capture: Callable,
    target_or_error: Callable,
    prices: Callable,
    size: Callable,
    allocate: Callable,
    deferred_type: type[Exception],
    format_result: Callable,
    success: Callable,
    failure: Callable,
    public_error: Callable,
    respond: Callable,
    log_timings: Callable,
    now: Callable[[], dt.datetime],
):
    """Resolve keys once. A published snapshot survives a later sizing or allocation error."""
    operation, credentials = all_together(
        lambda: start(account_uid=account_uid, owner=owner),
        lambda: credentials_or_error(),
    )
    step = CAPTURE_STEP
    timer = VenueTime()
    times: dict[str, tuple[dt.datetime, dt.datetime]] = {}
    started = now()

    def finish_step(next_step: str) -> None:
        nonlocal step, started
        completed = now()
        times[step] = (started, completed)
        step, started = next_step, completed

    try:
        if isinstance(credentials, Exception):
            raise credentials
        client = TimedClient(build_client(credentials), timer)
        captured, target = all_together(
            lambda: capture(client),
            lambda: target_or_error(),
        )
        allocation = None
        deferred = None
        if captured.get("holdings_set_uid") is not None:
            finish_step(SIZE_STEP)
            if isinstance(target, Exception):
                raise target
            try:
                sized = size(
                    account_uid,
                    valuation_time=captured["time_index"],
                    equity=captured.get("equity"),
                    price_reader=timer.timed(prices(credentials)),
                    target=target,
                )
            except deferred_type as pending:
                sized, deferred = None, pending
            if sized is not None:
                finish_step(ALLOCATE_STEP)
                allocation = allocate(account_uid, sized)
        result = format_result(captured, allocation, deferred=deferred)
    except Exception as exc:  # noqa: BLE001 - record provider failures at the workflow boundary
        finish_step(step)
        log_timings(account_uid, "failed", times, timer.seconds)
        return respond(failure(operation, error=public_error(exc), step=step, times=times))
    finish_step(step)
    log_timings(account_uid, "succeeded", times, timer.seconds)
    return respond(
        success(
            operation,
            result=result.model_dump(mode="json"),
            skipped=() if allocation is not None else (SIZE_STEP, ALLOCATE_STEP),
            skipped_message=DEFERRED_MESSAGE if deferred is not None else NO_TARGET_MESSAGE,
            times=times,
        )
    )
