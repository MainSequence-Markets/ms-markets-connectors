"""Index every published instrument before publishing its signal. Reads are bounded by key lists."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Iterable, Sequence
from typing import Any

from ms_markets_connectors.services.markets import write_in_batches


def _normalized(values: Iterable[Any]) -> list[str]:
    return sorted({str(value).strip() for value in values if str(value or "").strip()})


def record_signal_assets(
    signal_uid: str,
    asset_identifiers: Iterable[str],
    *,
    at: dt.datetime | None = None,
    new_signal: bool = False,
    SignalAssetTableType: type[Any],
    start_runtime: Callable[..., Any],
    provider_utc_now: Callable[..., Any],
) -> list[str]:
    """Record the assets a signal is about to publish; return the ones it had not published.

    One primary-key read of the given pairs, then one insert of the missing ones. A recorded
    pair keeps its ``first_published_at``. A ``new_signal`` (a create's, whose key that call
    made) has no recorded pair, so the read is skipped and every asset is inserted.
    """
    from msm.api.base import operation_result_rows
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from msm.repositories.crud import bulk_upsert_model
    from sqlalchemy import select

    identifiers = _normalized(asset_identifiers)
    normalized_signal = str(signal_uid).strip()
    if not normalized_signal:
        raise ValueError("signal_uid must not be empty.")
    if not identifiers:
        return []
    runtime = start_runtime()
    table = SignalAssetTableType
    existing: set[str] = set()
    if not new_signal:
        existing_operation = compile_markets_statement(
            select(table.asset_identifier).where(
                table.signal_uid == normalized_signal,
                table.asset_identifier.in_(identifiers),
            ),
            context=runtime.context,
            operation="select",
        )
        existing = {
            str(row["asset_identifier"])
            for row in operation_result_rows(
                execute_markets_operation(existing_operation, context=runtime.context)
            )
        }
    missing = [identifier for identifier in identifiers if identifier not in existing]
    if missing:
        recorded_at = at or provider_utc_now()
        bulk_upsert_model(
            runtime.context,
            model=table,
            values=[
                {
                    "signal_uid": normalized_signal,
                    "asset_identifier": identifier,
                    "first_published_at": recorded_at,
                }
                for identifier in missing
            ],
            conflict_columns=("signal_uid", "asset_identifier"),
        )
    return missing


def assets_by_signal(
    signal_uids: Sequence[str],
    *,
    SignalAssetTableType: type[Any],
    start_runtime: Callable[..., Any],
) -> dict[str, list[str]]:
    """Every asset each of these signals has published, keyed by signal UID, in one read.

    The grouped form of ``assets_for_signals``, for a run of several portfolios. A signal that
    has published nothing is absent from the answer.
    """
    from msm.api.base import operation_result_rows
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import select

    normalized = _normalized(signal_uids)
    if not normalized:
        return {}
    runtime = start_runtime()
    table = SignalAssetTableType
    operation = compile_markets_statement(
        select(table.signal_uid, table.asset_identifier)
        .where(table.signal_uid.in_(normalized))
        .order_by(table.signal_uid.asc(), table.asset_identifier.asc()),
        context=runtime.context,
        operation="select",
    )
    answer: dict[str, list[str]] = {}
    for row in operation_result_rows(execute_markets_operation(operation, context=runtime.context)):
        answer.setdefault(str(row["signal_uid"]), []).append(str(row["asset_identifier"]))
    return answer


def assets_for_signals(
    signal_uids: Sequence[str],
    *,
    SignalAssetTableType: type[Any],
    start_runtime: Callable[..., Any],
) -> list[str]:
    """Every asset any of these signals has published, in one primary-key read."""
    from msm.api.base import operation_result_rows
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import select

    normalized = _normalized(signal_uids)
    if not normalized:
        return []
    runtime = start_runtime()
    table = SignalAssetTableType
    operation = compile_markets_statement(
        select(table.asset_identifier)
        .where(table.signal_uid.in_(normalized))
        .distinct()
        .order_by(table.asset_identifier.asc()),
        context=runtime.context,
        operation="select",
    )
    return [
        str(row["asset_identifier"])
        for row in operation_result_rows(
            execute_markets_operation(operation, context=runtime.context)
        )
    ]


def forget_signal_assets(
    signal_uid: str, *, provider_forget_signals_assets: Callable[..., Any]
) -> None:
    """Delete one signal's rows, once nothing names its portfolio any more."""
    if not str(signal_uid).strip():
        raise ValueError("signal_uid must not be empty.")
    provider_forget_signals_assets([signal_uid])


def forget_signals_assets(
    signal_uids: Iterable[str],
    *,
    SignalAssetTableType: type[Any],
    start_runtime: Callable[..., Any],
) -> None:
    """Delete several signals' rows, one statement per ``MARKETS_BATCH_SIZE`` signals (#46)."""
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import delete

    normalized = _normalized(signal_uids)
    if not normalized:
        return
    runtime = start_runtime()

    def write(batch: list[str]) -> None:
        operation = compile_markets_statement(
            delete(SignalAssetTableType).where(SignalAssetTableType.signal_uid.in_(batch)),
            context=runtime.context,
            operation="delete",
        )
        execute_markets_operation(operation, context=runtime.context)

    write_in_batches(write, normalized)
