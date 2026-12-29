"""Resolve a governed bar update and reconcile physical progress with the selected storage."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ms_markets_connectors.providers.identity import Venue
from ms_markets_connectors.services.markets import read_in_batches


@dataclass(frozen=True, slots=True)
class MarketDataDataset:
    uid: str
    key: str
    identifier: str
    physical_table: str
    frequency_id: str
    feed: str
    adjustment: str
    cadence: str
    columns: list[str]
    row_count: int
    earliest_observation: dt.datetime | None
    latest_observation: dt.datetime | None


def _dataset_coverage(
    storage: type,
    *,
    start_markets_engine: Callable[..., Any],
    operation_result_rows: Callable[..., Any],
) -> tuple[int, dt.datetime | None, dt.datetime | None]:
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import func, select

    runtime = start_markets_engine()
    statement = select(
        func.count().label("row_count"),
        func.min(storage.time_index).label("earliest_observation"),
        func.max(storage.time_index).label("latest_observation"),
    )
    operation = compile_markets_statement(
        statement,
        context=runtime.context,
        operation="select",
    )
    rows = operation_result_rows(execute_markets_operation(operation, context=runtime.context))
    row = rows[0] if rows else {}
    return (
        int(row.get("row_count", 0)),
        row.get("earliest_observation"),
        row.get("latest_observation"),
    )


def _physical_dataset_update_statistics(
    storage: type,
    *,
    start_markets_engine: Callable[..., Any],
    operation_result_rows: Callable[..., Any],
):
    """Build updater progress from the rows that physically exist in one bars table.

    A controlled bars-table rebuild can leave backend-cached updater statistics ahead of the
    physical table. Reading the table by asset keeps a resumed refill incremental and prevents
    stale metadata from skipping missing history.
    """
    from metatables import UpdateStatistics
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import func, select

    runtime = start_markets_engine()
    statement = (
        select(
            storage.asset_identifier.label("asset_identifier"),
            func.min(storage.time_index).label("earliest_observation"),
            func.max(storage.time_index).label("latest_observation"),
        )
        .group_by(storage.asset_identifier)
        .order_by(storage.asset_identifier.asc())
    )
    operation = compile_markets_statement(
        statement,
        context=runtime.context,
        operation="select",
    )
    rows = operation_result_rows(execute_markets_operation(operation, context=runtime.context))
    if not rows:
        return UpdateStatistics.return_empty()

    index_min = {str(row["asset_identifier"]): row["earliest_observation"] for row in rows}
    index_progress = {str(row["asset_identifier"]): row["latest_observation"] for row in rows}
    return UpdateStatistics(
        global_index_progress={
            "min": min(index_min.values()),
            "max": max(index_progress.values()),
        },
        index_progress=index_progress,
        index_min=index_min,
    )


def _dataset_from_storage(
    triple: tuple[str, str, str], storage: type, *, dataset_coverage: Callable[..., Any]
) -> MarketDataDataset:
    meta_table = storage.get_time_index_meta_table()
    frequency_id, feed, adjustment = triple
    row_count, earliest_observation, latest_observation = dataset_coverage(storage)
    return MarketDataDataset(
        uid=str(meta_table.uid),
        key="/".join(triple),
        identifier=str(getattr(meta_table, "identifier", storage.__metatable_identifier__)),
        physical_table=storage.__table__.name,
        frequency_id=frequency_id,
        feed=feed,
        adjustment=adjustment,
        cadence=str(storage.__cadence__),
        columns=[column.name for column in storage.__table__.columns],
        row_count=row_count,
        earliest_observation=earliest_observation,
        latest_observation=latest_observation,
    )


def list_market_data_datasets(
    *,
    start_markets_engine: Callable[..., Any],
    storage_by_profile: Mapping[tuple[str, str, str], type],
    dataset_from_storage: Callable[..., Any],
    feed: str | None,
) -> list[MarketDataDataset]:
    start_markets_engine()
    return [
        dataset_from_storage(triple, storage)
        for triple, storage in sorted(storage_by_profile.items())
        if feed is None or triple[1] == feed
    ]


def get_market_data_dataset(
    dataset_uid: uuid.UUID | str,
    *,
    provider_list_market_data_datasets: Callable[..., Any],
) -> MarketDataDataset | None:
    expected_uid = str(dataset_uid)
    return next(
        (
            dataset
            for dataset in provider_list_market_data_datasets()
            if dataset.uid == expected_uid
        ),
        None,
    )


def _storage_for_dataset_uid(
    dataset_uid: uuid.UUID | str,
    *,
    storage_by_profile: Mapping[tuple[str, str, str], type],
    provider_get_market_data_dataset: Callable[..., Any],
) -> tuple[type, MarketDataDataset]:
    dataset = provider_get_market_data_dataset(dataset_uid)
    if dataset is None:
        raise LookupError(f"Market-data dataset {dataset_uid!s} does not exist.")
    for triple, storage in storage_by_profile.items():
        if "/".join(triple) == dataset.key:
            return storage, dataset
    raise RuntimeError(f"No storage class is bound to dataset {dataset_uid!s}.")


def query_price_observations(
    dataset_uid: uuid.UUID | str,
    *,
    asset_uids: list[str] | None = None,
    asset_identifiers: list[str] | None = None,
    start: dt.datetime | None = None,
    end: dt.datetime | None = None,
    limit: int = 100,
    offset: int = 0,
    ordering: str = "-time_index",
    start_markets_engine: Callable[..., Any],
    assets_by_unique_identifiers: Callable[..., Any],
    operation_result_rows: Callable[..., Any],
    asset_identifiers_from_uids: Callable[..., Any],
    storage_for_dataset_uid: Callable[..., Any],
) -> tuple[list[dict[str, Any]], int]:
    """Execute a bounded, governed query; callers cannot supply SQL."""
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import func, select

    storage, _ = storage_for_dataset_uid(dataset_uid)
    runtime = start_markets_engine()
    statement = select(storage)
    if asset_uids:
        resolved_identifiers = asset_identifiers_from_uids(asset_uids)
        statement = statement.where(storage.asset_identifier.in_(resolved_identifiers))
    if asset_identifiers:
        statement = statement.where(storage.asset_identifier.in_(asset_identifiers))
    if start is not None:
        statement = statement.where(storage.time_index >= start)
    if end is not None:
        statement = statement.where(storage.time_index <= end)
    descending = ordering.startswith("-")
    ordering_key = ordering.removeprefix("-")
    ordering_columns = {
        "time_index": storage.time_index,
        "asset_identifier": storage.asset_identifier,
    }
    if ordering_key not in ordering_columns:
        raise ValueError(f"Unsupported price-observation ordering {ordering!r}.")
    ordering_column = ordering_columns[ordering_key]
    ordering_expression = ordering_column.desc() if descending else ordering_column.asc()
    statement = statement.order_by(
        ordering_expression,
        storage.time_index.desc(),
        storage.asset_identifier.asc(),
    )
    count_statement = select(func.count().label("count")).select_from(statement.subquery())
    page_operation = compile_markets_statement(
        statement.limit(limit).offset(offset),
        context=runtime.context,
        operation="select",
    )
    count_operation = compile_markets_statement(
        count_statement,
        context=runtime.context,
        operation="select",
    )
    rows = operation_result_rows(execute_markets_operation(page_operation, context=runtime.context))
    count_rows = operation_result_rows(
        execute_markets_operation(count_operation, context=runtime.context)
    )
    total = int(count_rows[0].get("count", 0)) if count_rows else 0

    identifiers = list(dict.fromkeys(str(row["asset_identifier"]) for row in rows))
    assets_by_identifier = assets_by_unique_identifiers(identifiers)
    for row in rows:
        identifier = str(row["asset_identifier"])
        asset = assets_by_identifier.get(identifier)
        row["asset_uid"] = str(asset.uid) if asset else None
    return rows, total


def _asset_identifiers_from_uids(
    asset_uids: list[str], *, assets_by_uids: Callable[..., Any]
) -> list[str]:
    assets = assets_by_uids(asset_uids)
    missing = [str(asset_uid) for asset_uid in asset_uids if str(asset_uid) not in assets]
    if missing:
        raise LookupError(f"These Asset UIDs do not exist: {sorted(missing)!r}")
    return [assets[str(asset_uid)].unique_identifier for asset_uid in asset_uids]


def _asset_uids_from_identifiers(
    asset_identifiers: list[str], *, assets_by_unique_identifiers: Callable[..., Any]
) -> list[str]:
    assets = assets_by_unique_identifiers(asset_identifiers)
    missing = [identifier for identifier in asset_identifiers if identifier not in assets]
    if missing:
        raise LookupError(f"These Asset identifiers do not exist: {sorted(missing)!r}")
    return [str(assets[identifier].uid) for identifier in asset_identifiers]


def daily_bars_current_through(
    profile: tuple[str, str, str],
    asset_identifiers: Sequence[str],
    *,
    now: dt.datetime | None = None,
    normalize_frequency_id: Callable[..., Any],
    storage_for: Callable[..., Any],
    start_markets_engine: Callable[..., Any],
    provider_last_final_daily_close: Callable[..., Any],
    operation_result_rows: Callable[..., Any],
) -> dt.datetime | None:
    """The last final session close when every asset already holds its bar, else None.

    One read of the profile's bars table: each asset's latest bar. A daily profile whose assets
    all hold the bar of ``last_final_daily_close`` has nothing for the bars update to fetch. Any
    other frequency, an asset without that bar, or no asset answers None: the update runs.
    """
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import func, select

    identifiers = sorted({str(identifier) for identifier in asset_identifiers})
    if normalize_frequency_id(profile[0]) != "1d" or not identifiers:
        return None
    close = provider_last_final_daily_close(now)
    storage = storage_for(*profile)
    runtime = start_markets_engine()

    def latest(batch: list[str]) -> list[dict[str, Any]]:
        statement = (
            select(
                storage.asset_identifier.label("asset_identifier"),
                func.max(storage.time_index).label("latest_observation"),
            )
            .where(storage.asset_identifier.in_(batch))
            .group_by(storage.asset_identifier)
        )
        operation = compile_markets_statement(
            statement, context=runtime.context, operation="select"
        )
        return operation_result_rows(execute_markets_operation(operation, context=runtime.context))

    held = {
        str(row["asset_identifier"]): _utc_time(row["latest_observation"])
        for row in read_in_batches(latest, identifiers)
    }
    if all(
        held.get(identifier) is not None and held[identifier] >= close for identifier in identifiers
    ):
        return close
    return None


def _utc_time(value: Any) -> dt.datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = dt.datetime.fromisoformat(value)
    to_pydatetime = getattr(value, "to_pydatetime", None)
    if to_pydatetime is not None:
        value = to_pydatetime()
    if value.tzinfo is None:
        return value.replace(tzinfo=dt.UTC)
    return value.astimezone(dt.UTC)


@dataclass(frozen=True, slots=True, kw_only=True)
class BuildMarketDataUpdatePorts:
    """Dependencies of build_market_data_update. The provider supplies its own storage and policies."""

    get_account_registration: Callable[..., Any]
    resolve_recent_account_holdings_assets: Callable[..., Any]
    AccountBars: type[Any]
    AccountBarsConfig: type[Any]
    BarsConfig: type[Any]
    BarsNode: type[Any]
    bar_configuration_account_uid: Callable[..., Any]
    get_bar_configuration: Callable[..., Any]
    storage_for: Callable[..., Any]
    account_runtime_models: Callable[..., Any]
    start_markets_engine: Callable[..., Any]
    asdict: Callable[..., Any]
    asset_identifiers_from_uids: Callable[..., Any]
    asset_uids_from_identifiers: Callable[..., Any]
    dataset_from_storage: Callable[..., Any]
    venue: Venue


def build_market_data_update(
    *,
    configuration_uid: uuid.UUID | str,
    hash_namespace: str | None = None,
    ports: BuildMarketDataUpdatePorts,
) -> tuple[Any, dict[str, Any]]:
    """Resolve one stored configuration into an updater without resolving Secrets.

    The resolver performs governed reads only. In particular it does not contact provider, an
    ``account_holdings`` source never captures a new snapshot, and a ``portfolios`` source reads
    no time series. A ``portfolios`` configuration runs as its account's
    ``AccountStockBars`` of its profile (ADR 0033, decision 5), the updater a portfolio run's graph
    builds, so the account's bars have one update record.
    """
    ports.start_markets_engine(models=ports.account_runtime_models())
    configuration = ports.get_bar_configuration(configuration_uid)
    if configuration is None:
        raise LookupError(f"Bar configuration {configuration_uid!s} does not exist.")
    if not configuration.enabled:
        raise ValueError(f"Bar configuration {configuration_uid!s} is disabled.")
    # A feed runs with its account's keys, a portfolio's own configuration with its
    # portfolio's account's (ADR 0028, decision 4).
    keys_account_uid = ports.bar_configuration_account_uid(configuration)
    registration = ports.get_account_registration(keys_account_uid)
    if registration is None:
        raise LookupError(
            f"{ports.venue.title} account registration {keys_account_uid!s} does not exist."
        )

    triple = (
        configuration.frequency_id,
        configuration.feed,
        configuration.adjustment,
    )
    storage = ports.storage_for(*triple)
    dataset = ports.dataset_from_storage(triple, storage)
    source_snapshot: dict[str, Any] | None = None
    node: Any = None
    runtime_config_values: dict[str, Any] = {
        "frequency_id": configuration.frequency_id,
        "feed": configuration.feed,
        "adjustment": configuration.adjustment,
        "asset_source": configuration.asset_source,
    }
    if configuration.asset_source == "assets":
        asset_uids = [str(asset_uid) for asset_uid in configuration.asset_uids]
        identifiers = ports.asset_identifiers_from_uids(asset_uids)
        runtime_config_values["asset_list"] = identifiers
    elif configuration.asset_source == "portfolios":
        node = ports.AccountBars(
            ports.AccountBarsConfig(
                account_uid=keys_account_uid,
                frequency_id=configuration.frequency_id,
                feed=configuration.feed,
                adjustment=configuration.adjustment,
            ),
            hash_namespace=hash_namespace,
        )
        account_scope = node.account_scope()
        identifiers = list(account_scope.asset_identifiers)
        asset_uids = ports.asset_uids_from_identifiers(identifiers) if identifiers else []
        source_snapshot = account_scope.snapshot()
    else:
        account_scope = ports.resolve_recent_account_holdings_assets(configuration.account_uid)
        identifiers = account_scope.asset_identifiers
        asset_uids = account_scope.asset_uids
        source_snapshot = {
            "holdings_set_uid": account_scope.holdings_set_uid,
            "snapshot_time": account_scope.snapshot_time,
            "max_age_days": 30,
        }
        runtime_config_values["account_uid"] = configuration.account_uid
    if not identifiers:
        raise ValueError("The stored bar configuration resolves to no assets.")

    if node is None:
        node = ports.BarsNode(
            config=ports.BarsConfig(**runtime_config_values),
            resolved_asset_identifiers=identifiers,
            hash_namespace=hash_namespace,
        )
    summary = {
        "configuration": configuration.model_dump(mode="json"),
        "dataset": ports.asdict(dataset),
        "account_uid": str(keys_account_uid),
        "asset_source": configuration.asset_source,
        "asset_count": len(identifiers),
        "asset_uids": asset_uids,
        "asset_identifiers": identifiers,
        "source_snapshot": source_snapshot,
        "update_hash": node.update_hash,
        "hash_namespace": hash_namespace,
    }
    return node, summary


def resolve_market_data_update(
    *,
    configuration_uid: uuid.UUID | str,
    hash_namespace: str | None = None,
    provider_build_market_data_update: Callable[..., Any],
) -> dict[str, Any]:
    """Return the current resolved source, output, and updater identity without executing."""
    _, summary = provider_build_market_data_update(
        configuration_uid=configuration_uid,
        hash_namespace=hash_namespace,
    )
    return summary


def execute_market_data_update(
    *,
    configuration_uid: uuid.UUID | str,
    hash_namespace: str | None = None,
    get_account_registration: Callable[..., Any],
    storage_for: Callable[..., Any],
    physical_dataset_update_statistics: Callable[..., Any],
    provider_build_market_data_update: Callable[..., Any],
    attach_clients: Callable[..., Any],
    venue: Venue,
) -> dict[str, Any]:
    node, summary = provider_build_market_data_update(
        configuration_uid=configuration_uid,
        hash_namespace=hash_namespace,
    )
    registration = get_account_registration(summary["account_uid"])
    if registration is None:
        raise LookupError(
            f"{venue.title} account registration {summary['account_uid']!s} does not exist."
        )
    attach_clients(node, registration)
    configuration = summary["configuration"]
    storage = storage_for(
        configuration["frequency_id"],
        configuration["feed"],
        configuration["adjustment"],
    )
    # Physical rows are authoritative for resumable source ingestion. This matters after a
    # deliberate schema rebuild: the platform can retain a previous successful TableUpdate's
    # progress even though the rebuilt table is empty or only partially refilled.
    override_update_stats = node.scope_update_statistics_to_assets(
        physical_dataset_update_statistics(storage)
    )
    error_on_last_update, result = node.run(override_update_stats=override_update_stats)
    if error_on_last_update:
        raise RuntimeError(f"{venue.title} market-data update reported an error.")
    return {
        **summary,
        "rows_persisted": 0 if result is None else len(result),
    }
