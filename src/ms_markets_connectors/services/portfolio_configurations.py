"""Validation, persistence and bounded lifecycle queries for account-owned portfolios and rebalance rules."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from typing import Any, Literal

from msm.api.base import operation_result_rows
from msm.base import new_markets_uid

from ms_markets_connectors.services.markets import read_in_batches, write_in_batches

RebalanceStrategy = Literal["calendar_event_signal", "immediate_signal"]

RebalanceEvent = Literal["market_open", "market_close"]

RebalanceCadence = Literal["every_session", "weekly"]

REBALANCE_STRATEGIES: tuple[RebalanceStrategy, ...] = (
    "calendar_event_signal",
    "immediate_signal",
)

REBALANCE_EVENTS: tuple[RebalanceEvent, ...] = ("market_open", "market_close")

REBALANCE_CADENCES: tuple[RebalanceCadence, ...] = ("every_session", "weekly")

_UNSET = object()


def _name(value: str, *, label: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{label} must not be empty.")
    if len(normalized) > 255:
        raise ValueError(f"{label} must be at most 255 characters.")
    return normalized


def _description(value: str | None) -> str | None:
    normalized = str(value or "").strip()
    return normalized or None


def _nonempty(value: str, *, label: str, maximum: int) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{label} must not be empty.")
    if len(normalized) > maximum:
        raise ValueError(f"{label} must be at most {maximum} characters.")
    return normalized


def valuation_column_value(value: str) -> str:
    """The valuation column, refused when ms-markets could not trade at it.

    A trade's price must be observed at its row's time, as a close or a mark is (ms-markets ADR
    0058); ms-markets' own rule (``require_observed_price_column``) decides which columns, and its
    ``ValueError`` is the refusal. A stored configuration that already holds such a column fails
    at its run with the same message.
    """
    from msm_portfolios.rebalance_strategy.base import require_observed_price_column

    normalized = _nonempty(value, label="valuation_column", maximum=64)
    require_observed_price_column(normalized)
    return normalized


def _phase_one_value(value: str, *, label: str, expected: str, maximum: int) -> str:
    normalized = _nonempty(value, label=label, maximum=maximum)
    if normalized != expected:
        raise ValueError(f"Phase 1 requires {label}={expected!r}.")
    return normalized


def normalize_rebalance_strategy(value: str) -> RebalanceStrategy:
    normalized = str(value or "").strip().lower()
    if normalized not in REBALANCE_STRATEGIES:
        raise ValueError(
            "The rebalance strategy must be calendar_event_signal or immediate_signal."
        )
    return normalized  # type: ignore[return-value]


def normalize_rebalance_event(value: str) -> RebalanceEvent:
    normalized = str(value or "").strip().lower()
    if normalized not in REBALANCE_EVENTS:
        raise ValueError("rebalance_event must be market_open or market_close.")
    return normalized  # type: ignore[return-value]


def normalize_rebalance_cadence(value: str) -> RebalanceCadence:
    normalized = str(value or "").strip().lower()
    if normalized not in REBALANCE_CADENCES:
        raise ValueError("rebalance_cadence must be every_session or weekly.")
    return normalized  # type: ignore[return-value]


def _rebalance_weekday(value: int) -> int:
    normalized = int(value)
    if normalized < 0 or normalized > 6:
        raise ValueError("rebalance_weekday must be between 0 (Monday) and 6 (Sunday).")
    return normalized


def _positive_seconds(value: int, *, label: str) -> int:
    normalized = int(value)
    if normalized <= 0:
        raise ValueError(f"{label} must be positive.")
    return normalized


def create_rebalance_configuration(
    *,
    name: str,
    strategy: str = "calendar_event_signal",
    description: str | None = None,
    calendar_identifier: str,
    session_label: str = "regular",
    rebalance_event: str = "market_close",
    event_offset_seconds: int = 0,
    rebalance_cadence: str = "every_session",
    rebalance_weekday: int = 0,
    uid: uuid.UUID | str | None = None,
    portfolio_configuration_uid: uuid.UUID | str | None = None,
    PortfolioRebalanceConfigurationType: type[Any],
    PortfolioRebalanceConfigurationTableType: type[Any],
    start_runtime: Callable[..., Any],
    provider_utc_now: Callable[..., Any],
) -> Any:
    """Store a rebalance rule; ``portfolio_configuration_uid`` names the portfolio it is created
    with, inline, and goes with. A rule created on its own is shared and has none."""
    from msm.bootstrap import resolve_runtime
    from msm.repositories.crud import create_model

    start_runtime()
    now = provider_utc_now()
    runtime = resolve_runtime(
        models=[PortfolioRebalanceConfigurationTableType],
        row_model_name="PortfolioRebalanceConfiguration",
    )
    result = create_model(
        runtime.context,
        model=PortfolioRebalanceConfigurationTableType,
        values={
            "uid": uuid.UUID(str(uid)) if uid is not None else new_markets_uid(),
            "name": _name(name, label="Rebalance configuration name"),
            "description": _description(description),
            "strategy": normalize_rebalance_strategy(strategy),
            "calendar_identifier": _nonempty(
                calendar_identifier,
                label="calendar_identifier",
                maximum=255,
            ),
            "session_label": _nonempty(
                session_label,
                label="session_label",
                maximum=64,
            ),
            "rebalance_event": normalize_rebalance_event(rebalance_event),
            "event_offset_seconds": int(event_offset_seconds),
            "rebalance_cadence": normalize_rebalance_cadence(rebalance_cadence),
            "rebalance_weekday": _rebalance_weekday(rebalance_weekday),
            "portfolio_configuration_uid": (
                uuid.UUID(str(portfolio_configuration_uid))
                if portfolio_configuration_uid is not None
                else None
            ),
            "created_at": now,
            "updated_at": now,
        },
    )
    rows = operation_result_rows(result)
    if not rows:
        raise RuntimeError("Rebalance configuration create returned no row.")
    return PortfolioRebalanceConfigurationType.model_validate(rows[0])


def get_rebalance_configuration(
    configuration_uid: uuid.UUID | str,
    *,
    PortfolioRebalanceConfigurationType: type[Any],
    start_runtime: Callable[..., Any],
) -> Any | None:
    start_runtime()
    return PortfolioRebalanceConfigurationType.get_by_uid(configuration_uid)


def rebalance_configurations_by_uids(
    configuration_uids: Sequence[uuid.UUID | str],
    *,
    PortfolioRebalanceConfigurationType: type[Any],
    PortfolioRebalanceConfigurationTableType: type[Any],
    start_runtime: Callable[..., Any],
) -> dict[str, Any]:
    """Load a rebalance configuration UID set with one governed backend query."""
    from msm.bootstrap import resolve_runtime
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import select

    normalized_uids = list(
        dict.fromkeys(uuid.UUID(str(configuration_uid)) for configuration_uid in configuration_uids)
    )
    if not normalized_uids:
        return {}
    start_runtime()
    runtime = resolve_runtime(
        models=[PortfolioRebalanceConfigurationTableType],
        row_model_name="PortfolioRebalanceConfiguration",
    )
    operation = compile_markets_statement(
        select(PortfolioRebalanceConfigurationTableType).where(
            PortfolioRebalanceConfigurationTableType.uid.in_(normalized_uids)
        ),
        context=runtime.context,
        operation="select",
    )
    rows = [
        PortfolioRebalanceConfigurationType.model_validate(row)
        for row in operation_result_rows(
            execute_markets_operation(operation, context=runtime.context)
        )
    ]
    return {str(row.uid): row for row in rows}


def list_rebalance_configurations(
    *,
    limit: int = 25,
    offset: int = 0,
    search: str | None = None,
    ordering: str = "name",
    uids: Sequence[uuid.UUID | str] | None = None,
    PortfolioRebalanceConfigurationType: type[Any],
    PortfolioRebalanceConfigurationTableType: type[Any],
    start_runtime: Callable[..., Any],
) -> tuple[list[Any], int]:
    """A page of rebalance configurations; ``uids`` keeps only those."""
    from msm.bootstrap import resolve_runtime
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import func, or_, select

    start_runtime()
    runtime = resolve_runtime(
        models=[PortfolioRebalanceConfigurationTableType],
        row_model_name="PortfolioRebalanceConfiguration",
    )
    statement = select(PortfolioRebalanceConfigurationTableType)
    if uids is not None:
        statement = statement.where(
            PortfolioRebalanceConfigurationTableType.uid.in_([uuid.UUID(str(uid)) for uid in uids])
        )
    if search:
        pattern = f"%{search.strip()}%"
        statement = statement.where(
            or_(
                PortfolioRebalanceConfigurationTableType.name.ilike(pattern),
                PortfolioRebalanceConfigurationTableType.description.ilike(pattern),
            )
        )
    count_statement = select(func.count().label("count")).select_from(
        statement.order_by(None).subquery()
    )
    descending = ordering.startswith("-")
    key = ordering.removeprefix("-")
    columns = {
        "name": PortfolioRebalanceConfigurationTableType.name,
        "updated_at": PortfolioRebalanceConfigurationTableType.updated_at,
    }
    if key not in columns:
        raise ValueError(f"Unsupported rebalance configuration ordering {ordering!r}.")
    order = columns[key].desc() if descending else columns[key].asc()
    statement = statement.order_by(order, PortfolioRebalanceConfigurationTableType.uid.asc())
    page = compile_markets_statement(
        statement.limit(limit).offset(offset),
        context=runtime.context,
        operation="select",
    )
    count = compile_markets_statement(
        count_statement,
        context=runtime.context,
        operation="select",
    )
    rows = [
        PortfolioRebalanceConfigurationType.model_validate(row)
        for row in operation_result_rows(execute_markets_operation(page, context=runtime.context))
    ]
    count_rows = operation_result_rows(execute_markets_operation(count, context=runtime.context))
    return rows, int(count_rows[0].get("count", 0)) if count_rows else 0


def update_rebalance_configuration(
    configuration_uid: uuid.UUID | str,
    *,
    name: str | None = None,
    description: str | None | object = _UNSET,
    strategy: str | None = None,
    calendar_identifier: str | None = None,
    session_label: str | None = None,
    rebalance_event: str | None = None,
    event_offset_seconds: int | None = None,
    rebalance_cadence: str | None = None,
    rebalance_weekday: int | None = None,
    PortfolioRebalanceConfigurationType: type[Any],
    provider_utc_now: Callable[..., Any],
    provider_get_rebalance_configuration: Callable[..., Any],
) -> Any:
    current = provider_get_rebalance_configuration(configuration_uid)
    if current is None:
        raise LookupError(f"Rebalance configuration {configuration_uid!s} does not exist.")
    values: dict[str, Any] = {"updated_at": provider_utc_now()}
    if name is not None:
        values["name"] = _name(name, label="Rebalance configuration name")
    if description is not _UNSET:
        values["description"] = _description(description if isinstance(description, str) else None)
    if strategy is not None:
        values["strategy"] = normalize_rebalance_strategy(strategy)
    if calendar_identifier is not None:
        values["calendar_identifier"] = _nonempty(
            calendar_identifier,
            label="calendar_identifier",
            maximum=255,
        )
    if session_label is not None:
        values["session_label"] = _nonempty(
            session_label,
            label="session_label",
            maximum=64,
        )
    if rebalance_event is not None:
        values["rebalance_event"] = normalize_rebalance_event(rebalance_event)
    if event_offset_seconds is not None:
        values["event_offset_seconds"] = int(event_offset_seconds)
    if rebalance_cadence is not None:
        values["rebalance_cadence"] = normalize_rebalance_cadence(rebalance_cadence)
    if rebalance_weekday is not None:
        values["rebalance_weekday"] = _rebalance_weekday(rebalance_weekday)
    return PortfolioRebalanceConfigurationType.update(configuration_uid, values)


def delete_rebalance_configuration(
    configuration_uid: uuid.UUID | str,
    *,
    PortfolioRebalanceConfigurationType: type[Any],
    provider_get_rebalance_configuration: Callable[..., Any],
) -> dict[str, Any]:
    if provider_get_rebalance_configuration(configuration_uid) is None:
        raise LookupError(f"Rebalance configuration {configuration_uid!s} does not exist.")
    return PortfolioRebalanceConfigurationType.delete(configuration_uid)


def validate_portfolio_references(
    *,
    rebalance_configuration_uid: uuid.UUID,
    provider_get_rebalance_configuration: Callable[..., Any],
) -> Any:
    """Resolve the rebalance configuration a portfolio names.

    Rebalance configurations stay independent rules that any portfolio may name (ADR 0028,
    decision 6); the portfolio's bars configuration is its own and names it instead.
    """
    rebalance = provider_get_rebalance_configuration(rebalance_configuration_uid)
    if rebalance is None:
        raise LookupError(
            f"Rebalance configuration {rebalance_configuration_uid!s} does not exist."
        )
    normalize_rebalance_strategy(rebalance.strategy)
    return rebalance


def portfolio_configuration_values(
    *,
    name: str,
    account_uid: uuid.UUID | str,
    signal_definition_uid: uuid.UUID | str | None,
    rebalance_configuration_uid: uuid.UUID | str,
    owner_gateway_uid: str,
    owner_user_uid: str,
    description: str | None = None,
    upsample_frequency_id: str = "1d",
    intraday_bar_interpolation_rule: str = "ffill",
    valuation_column: str = "close",
    valuation_maximum_staleness_seconds: int = 86_400,
    fail_on_missing_prices: bool = True,
    commission_fee: float = 0.00018,
    scheduled: bool = True,
    uid: uuid.UUID | str | None = None,
    provider_utc_now: Callable[..., Any],
    legacy_feed_column: bool,
) -> dict[str, Any]:
    """The validated row of one portfolio configuration, without storing it or reading anything.

    ``create_portfolio_configuration_row`` stores it; the provided-weights create validates it
    before it writes anything and stores it last, in one transaction with its own bars
    configuration. Its ``portfolio_uid`` is ``None``.
    """
    if not owner_gateway_uid or not owner_user_uid:
        raise ValueError("A portfolio requires its owner.")
    rebalance_uid = uuid.UUID(str(rebalance_configuration_uid))
    if commission_fee < 0:
        raise ValueError("commission_fee must be greater than or equal to zero.")
    now = provider_utc_now()
    return {
        "uid": uuid.UUID(str(uid)) if uid is not None else new_markets_uid(),
        "name": _name(name, label="Portfolio configuration name"),
        "description": _description(description),
        "owner_gateway_uid": owner_gateway_uid,
        "owner_user_uid": owner_user_uid,
        "account_uid": uuid.UUID(str(account_uid)),
        "signal_definition_uid": (
            uuid.UUID(str(signal_definition_uid)) if signal_definition_uid is not None else None
        ),
        **({"bars_configuration_uid": None} if legacy_feed_column else {}),
        "rebalance_configuration_uid": rebalance_uid,
        "portfolio_uid": None,
        "scheduled": bool(scheduled),
        "upsample_frequency_id": _phase_one_value(
            upsample_frequency_id,
            label="upsample_frequency_id",
            expected="1d",
            maximum=16,
        ),
        "intraday_bar_interpolation_rule": _phase_one_value(
            intraday_bar_interpolation_rule,
            label="intraday_bar_interpolation_rule",
            expected="ffill",
            maximum=16,
        ),
        "valuation_column": valuation_column_value(valuation_column),
        "valuation_maximum_staleness_seconds": _positive_seconds(
            valuation_maximum_staleness_seconds,
            label="valuation_maximum_staleness_seconds",
        ),
        "fail_on_missing_prices": bool(fail_on_missing_prices),
        "commission_fee": float(commission_fee),
        "created_at": now,
        "updated_at": now,
    }


def create_portfolio_configuration_row(
    *,
    name: str,
    account_uid: uuid.UUID | str,
    signal_definition_uid: uuid.UUID | str | None,
    rebalance_configuration_uid: uuid.UUID | str,
    owner_gateway_uid: str,
    owner_user_uid: str,
    description: str | None = None,
    upsample_frequency_id: str = "1d",
    intraday_bar_interpolation_rule: str = "ffill",
    valuation_column: str = "close",
    valuation_maximum_staleness_seconds: int = 86_400,
    fail_on_missing_prices: bool = True,
    commission_fee: float = 0.00018,
    scheduled: bool = True,
    uid: uuid.UUID | str | None = None,
    rebalance: Any | None = None,
    PortfolioConfigurationType: type[Any],
    PortfolioConfigurationTableType: type[Any],
    start_runtime: Callable[..., Any],
    provider_portfolio_configuration_values: Callable[..., Any],
    provider_validate_portfolio_references: Callable[..., Any],
) -> Any:
    """Store one portfolio configuration of an account, and its owner; it touches no platform Job.

    The account's owner owns its portfolios (ADR 0028, decision 3): the caller has checked that
    the owner given here owns ``account_uid``. ``rebalance`` is the named rule when the caller
    already holds it (it resolved it, or just created it), so it is not read again.
    """
    from msm.bootstrap import resolve_runtime
    from msm.repositories.crud import create_model

    values = provider_portfolio_configuration_values(
        name=name,
        account_uid=account_uid,
        signal_definition_uid=signal_definition_uid,
        rebalance_configuration_uid=rebalance_configuration_uid,
        owner_gateway_uid=owner_gateway_uid,
        owner_user_uid=owner_user_uid,
        description=description,
        upsample_frequency_id=upsample_frequency_id,
        intraday_bar_interpolation_rule=intraday_bar_interpolation_rule,
        valuation_column=valuation_column,
        valuation_maximum_staleness_seconds=valuation_maximum_staleness_seconds,
        fail_on_missing_prices=fail_on_missing_prices,
        commission_fee=commission_fee,
        scheduled=scheduled,
        uid=uid,
    )
    start_runtime()
    if rebalance is None:
        provider_validate_portfolio_references(
            rebalance_configuration_uid=values["rebalance_configuration_uid"]
        )
    runtime = resolve_runtime(
        models=[PortfolioConfigurationTableType],
        row_model_name=PortfolioConfigurationTableType.__markets_base_identifier__,
    )
    result = create_model(
        runtime.context,
        model=PortfolioConfigurationTableType,
        values=values,
    )
    rows = operation_result_rows(result)
    if not rows:
        raise RuntimeError("Portfolio configuration create returned no row.")
    return PortfolioConfigurationType.model_validate(rows[0])


def update_portfolio_configuration_row(
    configuration_uid: uuid.UUID | str,
    *,
    values: dict[str, Any],
    PortfolioConfigurationType: type[Any],
    start_runtime: Callable[..., Any],
    provider_utc_now: Callable[..., Any],
) -> Any:
    """Write ``values`` to one row in one statement; its ``RETURNING`` row is the answer.

    No read first: an update that returns no row finds no configuration.
    """
    start_runtime()
    try:
        return PortfolioConfigurationType.update(
            configuration_uid,
            {**values, "updated_at": provider_utc_now()},
        )
    except LookupError as exc:
        raise LookupError(f"Portfolio configuration {configuration_uid!s} does not exist.") from exc


def update_portfolio_configuration(
    configuration_uid: uuid.UUID | str,
    *,
    name: str | None = None,
    description: str | None | object = _UNSET,
    rebalance_configuration_uid: uuid.UUID | str | None = None,
    upsample_frequency_id: str | None = None,
    intraday_bar_interpolation_rule: str | None = None,
    valuation_column: str | None = None,
    valuation_maximum_staleness_seconds: int | None = None,
    fail_on_missing_prices: bool | None = None,
    commission_fee: float | None = None,
    scheduled: bool | None = None,
    provider_get_portfolio_configuration: Callable[..., Any],
    provider_update_portfolio_configuration_row: Callable[..., Any],
    provider_validate_portfolio_references: Callable[..., Any],
) -> Any:
    """Update calculation fields, the scheduled flag, or both.

    Changing only ``scheduled`` (pause or resume) skips the reference validation. The account and
    the signal definition never change; the bars profile is changed on the portfolio's own bars
    configuration.
    """
    current = provider_get_portfolio_configuration(configuration_uid)
    if current is None:
        raise LookupError(f"Portfolio configuration {configuration_uid!s} does not exist.")
    calculation_values = (
        name,
        rebalance_configuration_uid,
        upsample_frequency_id,
        intraday_bar_interpolation_rule,
        valuation_column,
        valuation_maximum_staleness_seconds,
        fail_on_missing_prices,
        commission_fee,
    )
    if description is _UNSET and all(value is None for value in calculation_values):
        if scheduled is None:
            raise ValueError("At least one portfolio configuration field must be provided.")
        return provider_update_portfolio_configuration_row(
            configuration_uid,
            values={"scheduled": bool(scheduled)},
        )
    rebalance_uid = uuid.UUID(
        str(rebalance_configuration_uid or current.rebalance_configuration_uid)
    )
    provider_validate_portfolio_references(rebalance_configuration_uid=rebalance_uid)
    values: dict[str, Any] = {"rebalance_configuration_uid": rebalance_uid}
    if name is not None:
        values["name"] = _name(name, label="Portfolio configuration name")
    if description is not _UNSET:
        values["description"] = _description(description if isinstance(description, str) else None)
    if upsample_frequency_id is not None:
        values["upsample_frequency_id"] = _phase_one_value(
            upsample_frequency_id,
            label="upsample_frequency_id",
            expected="1d",
            maximum=16,
        )
    if intraday_bar_interpolation_rule is not None:
        values["intraday_bar_interpolation_rule"] = _phase_one_value(
            intraday_bar_interpolation_rule,
            label="intraday_bar_interpolation_rule",
            expected="ffill",
            maximum=16,
        )
    if valuation_column is not None:
        values["valuation_column"] = valuation_column_value(valuation_column)
    if valuation_maximum_staleness_seconds is not None:
        values["valuation_maximum_staleness_seconds"] = _positive_seconds(
            valuation_maximum_staleness_seconds,
            label="valuation_maximum_staleness_seconds",
        )
    if fail_on_missing_prices is not None:
        values["fail_on_missing_prices"] = bool(fail_on_missing_prices)
    if commission_fee is not None:
        if commission_fee < 0:
            raise ValueError("commission_fee must be greater than or equal to zero.")
        values["commission_fee"] = float(commission_fee)
    if scheduled is not None:
        values["scheduled"] = bool(scheduled)
    return provider_update_portfolio_configuration_row(configuration_uid, values=values)


def delete_portfolio_configuration_row(
    configuration_uid: uuid.UUID | str,
    *,
    PortfolioConfigurationType: type[Any],
    provider_get_portfolio_configuration: Callable[..., Any],
) -> dict[str, Any]:
    if provider_get_portfolio_configuration(configuration_uid) is None:
        raise LookupError(f"Portfolio configuration {configuration_uid!s} does not exist.")
    return PortfolioConfigurationType.delete(configuration_uid)


def _uuid_list(values: Sequence[Any]) -> list[uuid.UUID]:
    return list(dict.fromkeys(uuid.UUID(str(value)) for value in values if value is not None))


def delete_rows_in(
    table: type[Any],
    column: str,
    values: Sequence[Any],
    *,
    start_runtime: Callable[..., Any],
) -> None:
    """Delete the rows whose ``column`` is one of ``values``: one statement per batch (#46)."""
    from msm.bootstrap import resolve_runtime
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import delete

    if not values:
        return
    start_runtime()
    runtime = resolve_runtime(models=[table], row_model_name=table.__markets_base_identifier__)

    def write(batch: list[Any]) -> None:
        operation = compile_markets_statement(
            delete(table).where(getattr(table, column).in_(batch)),
            context=runtime.context,
            operation="delete",
        )
        execute_markets_operation(operation, context=runtime.context)

    write_in_batches(write, values)


def delete_portfolio_configuration_rows(
    configuration_uids: Sequence[uuid.UUID | str],
    *,
    PortfolioConfigurationTableType: type[Any],
    provider_delete_rows_in: Callable[..., Any],
) -> None:
    """Delete several portfolio configurations in one statement; their own bars go with them."""
    provider_delete_rows_in(PortfolioConfigurationTableType, "uid", _uuid_list(configuration_uids))


def inline_rebalance_configurations(
    portfolio_configuration_uids: Sequence[uuid.UUID | str],
    *,
    PortfolioRebalanceConfigurationType: type[Any],
    PortfolioRebalanceConfigurationTableType: type[Any],
    select_rows: Callable[..., Any],
) -> dict[str, Any]:
    """The rules created inline with these portfolios, by portfolio, in one read."""
    from sqlalchemy import select

    table = PortfolioRebalanceConfigurationTableType
    rows = read_in_batches(
        lambda batch: select_rows(
            table, select(table).where(table.portfolio_configuration_uid.in_(batch))
        ),
        _uuid_list(portfolio_configuration_uids),
    )
    return {
        str(uuid.UUID(str(row["portfolio_configuration_uid"]))): (
            PortfolioRebalanceConfigurationType.model_validate(row)
        )
        for row in rows
    }


def rebalance_configuration_uids_named(
    rebalance_configuration_uids: Sequence[uuid.UUID | str],
    *,
    excluding: Sequence[uuid.UUID | str] = (),
    PortfolioConfigurationTableType: type[Any],
    select_rows: Callable[..., Any],
) -> set[str]:
    """Which of these rules a portfolio configuration names, in one read.

    ``excluding`` leaves those portfolio configurations out: the ones a write about to be sent
    deletes.
    """
    from sqlalchemy import select

    table = PortfolioConfigurationTableType
    left_out = _uuid_list(excluding)

    def read(batch: list[Any]) -> list[dict[str, Any]]:
        statement = select(table.rebalance_configuration_uid).where(
            table.rebalance_configuration_uid.in_(batch)
        )
        if left_out:
            statement = statement.where(table.uid.notin_(left_out))
        return select_rows(table, statement.distinct())

    rows = read_in_batches(read, _uuid_list(rebalance_configuration_uids))
    return {str(uuid.UUID(str(row["rebalance_configuration_uid"]))) for row in rows}


def delete_rebalance_configuration_rows(
    configuration_uids: Sequence[uuid.UUID | str],
    *,
    PortfolioRebalanceConfigurationTableType: type[Any],
    provider_delete_rows_in: Callable[..., Any],
) -> None:
    """Delete several rebalance configurations in one statement."""
    provider_delete_rows_in(
        PortfolioRebalanceConfigurationTableType, "uid", _uuid_list(configuration_uids)
    )


def portfolio_configurations_of_account(
    account_uid: uuid.UUID | str,
    *,
    markets_batch_size: int,
    provider_list_portfolio_configurations: Callable[..., Any],
) -> list[Any]:
    """Every portfolio configuration of the account, in pages (ADR 0028, decision 8)."""
    rows: list[Any] = []
    while True:
        page, total = provider_list_portfolio_configurations(
            limit=markets_batch_size, offset=len(rows), account_uids=[account_uid]
        )
        rows.extend(page)
        if not page or len(rows) >= total:
            return rows


def portfolio_counts_by_definition(
    signal_definition_uids: Sequence[uuid.UUID | str],
    *,
    excluding: Sequence[uuid.UUID | str] = (),
    PortfolioConfigurationTableType: type[Any],
    start_runtime: Callable[..., Any],
) -> dict[str, int]:
    """How many portfolios follow each signal definition, in one grouped read.

    ``excluding`` leaves those portfolio configurations out: the ones a write about to be sent
    deletes, so the count can be read before it.
    """
    from msm.bootstrap import resolve_runtime
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import func, select

    uids = sorted({uuid.UUID(str(uid)) for uid in signal_definition_uids if uid is not None})
    if not uids:
        return {}
    table = PortfolioConfigurationTableType
    start_runtime()
    runtime = resolve_runtime(models=[table], row_model_name=table.__markets_base_identifier__)
    statement = select(table.signal_definition_uid, func.count().label("count")).where(
        table.signal_definition_uid.in_(uids)
    )
    if excluding:
        statement = statement.where(table.uid.notin_(_uuid_list(excluding)))
    operation = compile_markets_statement(
        statement.group_by(table.signal_definition_uid),
        context=runtime.context,
        operation="select",
    )
    return {
        str(uuid.UUID(str(row["signal_definition_uid"]))): int(row["count"])
        for row in operation_result_rows(
            execute_markets_operation(operation, context=runtime.context)
        )
    }


def record_ended_portfolio(
    *,
    account_uid: uuid.UUID | str,
    portfolio_uid: uuid.UUID | str,
    portfolio_configuration_uid: uuid.UUID | str,
    signal_uid: str,
    provider_record_ended_portfolios: Callable[..., Any],
) -> Any:
    """Record a retired ``Portfolio`` and its signal under the account it belonged to.

    The record has no key to the account, so it never blocks ms-markets' account delete, which
    reads it to delete them (ADR 0028, decision 8). Recording the same portfolio again returns
    the record already stored.
    """
    return provider_record_ended_portfolios(
        [
            {
                "account_uid": account_uid,
                "portfolio_uid": portfolio_uid,
                "portfolio_configuration_uid": portfolio_configuration_uid,
                "signal_uid": signal_uid,
            }
        ]
    )[0]


def ended_portfolio_rows(
    records: Sequence[dict[str, Any]], *, provider_utc_now: Callable[..., Any]
) -> list[dict[str, Any]]:
    """The ``EndedPortfolioTable`` rows of these records, each with a new uid, ended now.

    Each record names ``account_uid``, ``portfolio_uid``, ``portfolio_configuration_uid`` and
    ``signal_uid``. ``OwnTableWrites.insert_missing`` inserts them in a caller's transaction,
    keyed by ``portfolio_uid``.
    """
    now = provider_utc_now()
    return [
        {
            "uid": new_markets_uid(),
            "account_uid": uuid.UUID(str(record["account_uid"])),
            "portfolio_uid": uuid.UUID(str(record["portfolio_uid"])),
            "portfolio_configuration_uid": uuid.UUID(str(record["portfolio_configuration_uid"])),
            "signal_uid": str(record["signal_uid"]),
            "ended_at": now,
        }
        for record in records
    ]


def record_ended_portfolios(
    records: Sequence[dict[str, Any]],
    *,
    EndedPortfolioType: type[Any],
    EndedPortfolioTableType: type[Any],
    select_rows: Callable[..., Any],
    provider_ended_portfolio_rows: Callable[..., Any],
) -> list[Any]:
    """Record several retired ``Portfolio`` rows and their signals: one read, one insert (#46).

    Each record names ``account_uid``, ``portfolio_uid``, ``portfolio_configuration_uid`` and
    ``signal_uid``. A portfolio recorded already keeps the record stored; the answer is each
    portfolio's record, in the order given.
    """
    from msm.bootstrap import resolve_runtime
    from msm.repositories.crud import bulk_upsert_model
    from sqlalchemy import select

    if not records:
        return []
    table = EndedPortfolioTableType
    portfolio_uids = _uuid_list([record["portfolio_uid"] for record in records])
    stored = {
        str(row.portfolio_uid): row
        for row in (
            EndedPortfolioType.model_validate(row)
            for row in read_in_batches(
                lambda batch: select_rows(
                    table, select(table).where(table.portfolio_uid.in_(batch))
                ),
                portfolio_uids,
            )
        )
    }
    missing = {
        str(row["portfolio_uid"]): row
        for row in provider_ended_portfolio_rows(records)
        if str(row["portfolio_uid"]) not in stored
    }
    if missing:
        runtime = resolve_runtime(models=[table], row_model_name=table.__markets_base_identifier__)
        result = bulk_upsert_model(
            runtime.context,
            model=table,
            values=list(missing.values()),
            conflict_columns=("portfolio_uid",),
        )
        for row in operation_result_rows(result):
            created = EndedPortfolioType.model_validate(row)
            stored[str(created.portfolio_uid)] = created
    return [stored[str(uuid.UUID(str(record["portfolio_uid"])))] for record in records]


def ended_portfolios_of_account(
    account_uid: uuid.UUID | str,
    *,
    markets_batch_size: int,
    EndedPortfolioType: type[Any],
    start_runtime: Callable[..., Any],
) -> list[Any]:
    """The account's ended portfolios whose retired ``Portfolio`` or signal still exist."""
    start_runtime()
    rows: list[Any] = []
    while True:
        page = EndedPortfolioType.filter(
            account_uid=uuid.UUID(str(account_uid)),
            limit=markets_batch_size,
            offset=len(rows),
        )
        rows.extend(page)
        if len(page) < markets_batch_size:
            return rows


def forget_ended_portfolio(
    record: Any, *, provider_forget_ended_portfolios: Callable[..., Any]
) -> None:
    """Delete the record once its ``Portfolio`` is deleted."""
    provider_forget_ended_portfolios([record])


def forget_ended_portfolios(
    records: Sequence[Any],
    *,
    EndedPortfolioTableType: type[Any],
    provider_delete_rows_in: Callable[..., Any],
) -> None:
    """Delete several records, once their ``Portfolio`` rows are deleted, in one statement."""
    provider_delete_rows_in(
        EndedPortfolioTableType, "uid", _uuid_list([record.uid for record in records])
    )


def ended_signal_uids(
    signal_uids: Sequence[str],
    *,
    excluding_portfolio_uids: Sequence[uuid.UUID | str] = (),
    EndedPortfolioTableType: type[Any],
    select_rows: Callable[..., Any],
) -> set[str]:
    """Which of these signals a recorded, retired ``Portfolio`` still follows, in one read.

    ``excluding_portfolio_uids`` leaves those records out: the ones a write about to be sent
    forgets, so the answer can be read before it.
    """
    from sqlalchemy import select

    table = EndedPortfolioTableType
    values = list(dict.fromkeys(str(uid) for uid in signal_uids))
    left_out = _uuid_list(excluding_portfolio_uids)

    def read(batch: list[str]) -> list[dict[str, Any]]:
        statement = select(table.signal_uid).where(table.signal_uid.in_(batch))
        if left_out:
            statement = statement.where(table.portfolio_uid.notin_(left_out))
        return select_rows(table, statement.distinct())

    rows = read_in_batches(read, values)
    return {str(row["signal_uid"]) for row in rows}
