"""Store bar profiles, maintain memberships in batches and resolve ownership."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from msm.api.base import operation_result_rows
from sqlalchemy import (
    delete,
)

from ms_markets_connectors.providers.identity import Venue

_UNSET = object()


def _normalize_name(value: str) -> str:
    normalized = (value or "").strip()
    if not normalized:
        raise ValueError("Bar configuration name must not be empty.")
    if len(normalized) > 255:
        raise ValueError("Bar configuration name must be at most 255 characters.")
    return normalized


def _normalize_description(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    return normalized or None


def _validate_references(
    *,
    account_uid: uuid.UUID,
    asset_uids: list[uuid.UUID],
    get_account_registration: Callable[..., Any],
    assets_by_uids: Callable[..., Any],
    venue: Venue,
) -> None:
    if get_account_registration(account_uid) is None:
        raise LookupError(f"{venue.title} account registration {account_uid!s} does not exist.")
    existing_assets = assets_by_uids(asset_uids)
    missing_assets = [
        str(asset_uid) for asset_uid in asset_uids if str(asset_uid) not in existing_assets
    ]
    if missing_assets:
        raise LookupError(f"These Asset UIDs do not exist: {sorted(missing_assets)!r}")


def bar_configuration_account_uid(
    configuration: Any, *, get_portfolio_configuration: Callable[..., Any]
) -> uuid.UUID:
    """The account whose keys run the configuration: a feed's own, or its portfolio's account."""
    if configuration.account_uid is not None:
        return uuid.UUID(str(configuration.account_uid))

    portfolio = get_portfolio_configuration(configuration.portfolio_configuration_uid)
    if portfolio is None or portfolio.account_uid is None:
        raise LookupError(
            f"Bar configuration {configuration.uid!s} belongs to a portfolio without an account."
        )
    return uuid.UUID(str(portfolio.account_uid))


def disable_bar_configuration(
    configuration_uid: uuid.UUID | str,
    *,
    BarsConfigurationType: type[Any],
    provider_utc_now: Callable[..., Any],
) -> Any:
    """Stop every run of the configuration, writing only ``enabled``.

    The removal of the account it runs with calls this, so nothing the configuration references
    is validated.
    """
    return BarsConfigurationType.update(
        configuration_uid,
        {"enabled": False, "updated_at": provider_utc_now()},
    )


def _configuration_asset_uids(
    configuration_uid: uuid.UUID | str,
    *,
    configuration_asset_uids_by_configuration: Callable[..., Any],
) -> list[uuid.UUID]:
    return configuration_asset_uids_by_configuration([configuration_uid]).get(
        str(configuration_uid),
        [],
    )


def _configuration_asset_uids_by_configuration(
    configuration_uids: list[uuid.UUID | str],
    *,
    BarsConfigurationAssetTableType: type[Any],
) -> dict[str, list[uuid.UUID]]:
    from msm.bootstrap import resolve_runtime
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import select

    normalized_configuration_uids = list(
        dict.fromkeys(uuid.UUID(str(configuration_uid)) for configuration_uid in configuration_uids)
    )
    if not normalized_configuration_uids:
        return {}
    runtime = resolve_runtime(
        models=[BarsConfigurationAssetTableType],
        row_model_name=BarsConfigurationAssetTableType.__markets_base_identifier__,
    )
    statement = (
        select(
            BarsConfigurationAssetTableType.configuration_uid,
            BarsConfigurationAssetTableType.asset_uid,
        )
        .where(BarsConfigurationAssetTableType.configuration_uid.in_(normalized_configuration_uids))
        .order_by(
            BarsConfigurationAssetTableType.configuration_uid.asc(),
            BarsConfigurationAssetTableType.asset_uid.asc(),
        )
    )
    operation = compile_markets_statement(
        statement,
        context=runtime.context,
        operation="select",
    )
    rows = operation_result_rows(execute_markets_operation(operation, context=runtime.context))
    memberships = {
        str(configuration_uid): [] for configuration_uid in normalized_configuration_uids
    }
    for row in rows:
        memberships[str(row["configuration_uid"])].append(uuid.UUID(str(row["asset_uid"])))
    return memberships


def _with_memberships(
    row: Any,
    *,
    asset_uids: list[uuid.UUID] | None = None,
    configuration_asset_uids: Callable[..., Any],
) -> Any:
    return row.model_copy(
        update={
            "asset_uids": (configuration_asset_uids(row.uid) if asset_uids is None else asset_uids)
        }
    )


def _replace_memberships(
    configuration_uid: uuid.UUID | str,
    asset_uids: list[uuid.UUID],
    *,
    BarsConfigurationAssetTableType: type[Any],
) -> None:
    from msm.api.base import operation_result_rows
    from msm.bootstrap import resolve_runtime
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from msm.repositories.crud import bulk_upsert_model

    normalized_configuration_uid = uuid.UUID(str(configuration_uid))
    normalized_asset_uids = list(dict.fromkeys(asset_uids))
    runtime = resolve_runtime(
        models=[BarsConfigurationAssetTableType],
        row_model_name=BarsConfigurationAssetTableType.__markets_base_identifier__,
    )
    if normalized_asset_uids:
        upsert_result = bulk_upsert_model(
            runtime.context,
            model=BarsConfigurationAssetTableType,
            values=[
                {
                    "configuration_uid": normalized_configuration_uid,
                    "asset_uid": asset_uid,
                }
                for asset_uid in normalized_asset_uids
            ],
            conflict_columns=("configuration_uid", "asset_uid"),
        )
        returned_asset_uids = {
            uuid.UUID(str(row["asset_uid"]))
            for row in operation_result_rows(upsert_result)
            if row.get("asset_uid") is not None
        }
        missing_asset_uids = set(normalized_asset_uids) - returned_asset_uids
        if missing_asset_uids:
            missing = ", ".join(str(asset_uid) for asset_uid in sorted(missing_asset_uids))
            raise RuntimeError(
                "Bulk bar-configuration membership upsert returned an incomplete result for: "
                f"{missing}. Existing memberships were not removed."
            )

    stale_memberships = delete(BarsConfigurationAssetTableType).where(
        BarsConfigurationAssetTableType.configuration_uid == normalized_configuration_uid
    )
    if normalized_asset_uids:
        stale_memberships = stale_memberships.where(
            BarsConfigurationAssetTableType.asset_uid.notin_(normalized_asset_uids)
        )
    delete_operation = compile_markets_statement(
        stale_memberships,
        context=runtime.context,
        operation="delete",
    )
    execute_markets_operation(delete_operation, context=runtime.context)


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateBarConfigurationPorts:
    """Dependencies of create_bar_configuration. The provider supplies its own storage and policies."""

    normalize_adjustment: Callable[..., Any]
    normalize_feed: Callable[..., Any]
    normalize_frequency_id: Callable[..., Any]
    storage_for: Callable[..., Any]
    account_runtime_models: Callable[..., Any]
    start_markets_engine: Callable[..., Any]
    BarsConfigurationType: type[Any]
    BarsConfigurationAssetTableType: type[Any]
    BarsConfigurationTableType: type[Any]
    new_markets_uid: Callable[..., Any]
    provider_utc_now: Callable[..., Any]
    provider_validate_configuration_scope: Callable[..., Any]
    replace_memberships: Callable[..., Any]
    validate_references: Callable[..., Any]
    with_memberships: Callable[..., Any]


def create_bar_configuration(
    *,
    name: str,
    account_uid: uuid.UUID | str,
    asset_source: str,
    frequency_id: str,
    feed: str,
    adjustment: str,
    asset_uids: list[uuid.UUID | str] | None = None,
    description: str | None = None,
    enabled: bool = True,
    scheduled: bool = True,
    uid: uuid.UUID | str | None = None,
    ports: CreateBarConfigurationPorts,
) -> Any:
    from msm.bootstrap import resolve_runtime
    from msm.repositories.crud import create_model

    source, normalized_asset_uids = ports.provider_validate_configuration_scope(
        asset_source=asset_source,
        asset_uids=asset_uids,
    )
    normalized_account_uid = uuid.UUID(str(account_uid))
    normalized_frequency = ports.normalize_frequency_id(frequency_id)
    normalized_feed = ports.normalize_feed(feed)
    normalized_adjustment = ports.normalize_adjustment(adjustment)
    ports.storage_for(normalized_frequency, normalized_feed, normalized_adjustment)
    ports.start_markets_engine(models=ports.account_runtime_models())
    ports.validate_references(account_uid=normalized_account_uid, asset_uids=normalized_asset_uids)
    now = ports.provider_utc_now()
    values: dict[str, Any] = {
        "uid": uuid.UUID(str(uid)) if uid is not None else ports.new_markets_uid(),
        "name": _normalize_name(name),
        "description": _normalize_description(description),
        "enabled": bool(enabled),
        "scheduled": bool(scheduled),
        "account_uid": normalized_account_uid,
        "asset_source": source,
        "frequency_id": normalized_frequency,
        "feed": normalized_feed,
        "adjustment": normalized_adjustment,
        "created_at": now,
        "updated_at": now,
    }
    runtime = resolve_runtime(
        models=[ports.BarsConfigurationTableType, ports.BarsConfigurationAssetTableType],
        row_model_name=ports.BarsConfigurationTableType.__markets_base_identifier__,
    )
    result = create_model(runtime.context, model=ports.BarsConfigurationTableType, values=values)
    rows = operation_result_rows(result)
    if not rows:
        raise RuntimeError("Bar configuration create returned no row.")
    row = ports.BarsConfigurationType.model_validate(rows[0])
    ports.replace_memberships(row.uid, normalized_asset_uids)
    return ports.with_memberships(row)


@dataclass(frozen=True, slots=True, kw_only=True)
class PortfolioBarConfigurationValuesPorts:
    """Dependencies of portfolio_bar_configuration_values. The provider supplies its own storage and policies."""

    normalize_adjustment: Callable[..., Any]
    normalize_feed: Callable[..., Any]
    normalize_frequency_id: Callable[..., Any]
    storage_for: Callable[..., Any]
    new_markets_uid: Callable[..., Any]
    provider_utc_now: Callable[..., Any]


def portfolio_bar_configuration_values(
    *,
    portfolio_configuration_uid: uuid.UUID | str,
    name: str,
    frequency_id: str,
    feed: str,
    adjustment: str,
    description: str | None = None,
    enabled: bool = True,
    scheduled: bool = True,
    ports: PortfolioBarConfigurationValuesPorts,
) -> dict[str, Any]:
    """The validated row of a portfolio's own bars configuration, without storing it.

    ``create_portfolio_bar_configuration`` stores it; the provided-weights create stores it in one
    transaction with its portfolio configuration, and answers it with
    ``stored_portfolio_bar_configuration``.
    """
    normalized_frequency = ports.normalize_frequency_id(frequency_id)
    normalized_feed = ports.normalize_feed(feed)
    normalized_adjustment = ports.normalize_adjustment(adjustment)
    ports.storage_for(normalized_frequency, normalized_feed, normalized_adjustment)
    now = ports.provider_utc_now()
    return {
        "uid": ports.new_markets_uid(),
        "name": _normalize_name(name),
        "description": _normalize_description(description),
        "enabled": bool(enabled),
        "scheduled": bool(scheduled),
        "account_uid": None,
        "portfolio_configuration_uid": uuid.UUID(str(portfolio_configuration_uid)),
        "asset_source": "portfolios",
        "frequency_id": normalized_frequency,
        "feed": normalized_feed,
        "adjustment": normalized_adjustment,
        "created_at": now,
        "updated_at": now,
    }


def stored_portfolio_bar_configuration(
    values: Mapping[str, Any],
    *,
    BarsConfigurationType: type[Any],
    with_memberships: Callable[..., Any],
) -> Any:
    """The configuration a transaction stored from ``values``; nothing is read back."""
    return with_memberships(BarsConfigurationType.model_validate(dict(values)), asset_uids=[])


@dataclass(frozen=True, slots=True, kw_only=True)
class CreatePortfolioBarConfigurationPorts:
    """Dependencies of create_portfolio_bar_configuration. The provider supplies its own storage and policies."""

    account_runtime_models: Callable[..., Any]
    start_markets_engine: Callable[..., Any]
    BarsConfigurationType: type[Any]
    BarsConfigurationAssetTableType: type[Any]
    BarsConfigurationTableType: type[Any]
    provider_portfolio_bar_configuration_values: Callable[..., Any]
    with_memberships: Callable[..., Any]


def create_portfolio_bar_configuration(
    *,
    portfolio_configuration_uid: uuid.UUID | str,
    name: str,
    frequency_id: str,
    feed: str,
    adjustment: str,
    description: str | None = None,
    enabled: bool = True,
    scheduled: bool = True,
    ports: CreatePortfolioBarConfigurationPorts,
) -> Any:
    """Store a portfolio's own bars configuration (ADR 0028, decision 4).

    It names the portfolio configuration, not an account: its runs use the portfolio's account's
    keys, and it is deleted with the portfolio. It prices every asset the portfolio's signal has
    published, into the shared table of its bar profile.
    """
    from msm.bootstrap import resolve_runtime
    from msm.repositories.crud import create_model

    values = ports.provider_portfolio_bar_configuration_values(
        portfolio_configuration_uid=portfolio_configuration_uid,
        name=name,
        frequency_id=frequency_id,
        feed=feed,
        adjustment=adjustment,
        description=description,
        enabled=enabled,
        scheduled=scheduled,
    )
    ports.start_markets_engine(models=ports.account_runtime_models())
    runtime = resolve_runtime(
        models=[ports.BarsConfigurationTableType, ports.BarsConfigurationAssetTableType],
        row_model_name=ports.BarsConfigurationTableType.__markets_base_identifier__,
    )
    result = create_model(runtime.context, model=ports.BarsConfigurationTableType, values=values)
    rows = operation_result_rows(result)
    if not rows:
        raise RuntimeError("Bar configuration create returned no row.")
    return ports.with_memberships(
        ports.BarsConfigurationType.model_validate(rows[0]), asset_uids=[]
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class UpdateBarConfigurationPorts:
    """Dependencies of update_bar_configuration. The provider supplies its own storage and policies."""

    normalize_adjustment: Callable[..., Any]
    normalize_feed: Callable[..., Any]
    normalize_frequency_id: Callable[..., Any]
    storage_for: Callable[..., Any]
    BarsConfigurationType: type[Any]
    provider_get_bar_configuration: Callable[..., Any]
    provider_utc_now: Callable[..., Any]
    provider_validate_configuration_scope: Callable[..., Any]
    replace_memberships: Callable[..., Any]
    validate_references: Callable[..., Any]
    with_memberships: Callable[..., Any]


def update_bar_configuration(
    configuration_uid: uuid.UUID | str,
    *,
    name: str | None = None,
    description: str | None | object = _UNSET,
    enabled: bool | None = None,
    scheduled: bool | None = None,
    account_uid: uuid.UUID | str | None = None,
    asset_source: str | None = None,
    asset_uids: list[uuid.UUID | str] | None | object = _UNSET,
    frequency_id: str | None = None,
    feed: str | None = None,
    adjustment: str | None = None,
    ports: UpdateBarConfigurationPorts,
) -> Any:
    """Update the configuration's fields, its flags, or both.

    Changing only ``scheduled`` skips the scope and reference validation, so a configuration
    whose account is gone can still be left out of the daily run (as for portfolios). A
    portfolio's own configuration keeps its portfolio and its ``portfolios`` source; only its
    name, description, flags and bar profile change.
    """
    current = ports.provider_get_bar_configuration(configuration_uid)
    if current is None:
        raise LookupError(f"Bar configuration {configuration_uid!s} does not exist.")
    other_fields = (
        name,
        enabled,
        account_uid,
        asset_source,
        frequency_id,
        feed,
        adjustment,
    )
    if (
        scheduled is not None
        and all(value is None for value in other_fields)
        and description is _UNSET
        and asset_uids is _UNSET
    ):
        row = ports.BarsConfigurationType.update(
            configuration_uid,
            {"scheduled": bool(scheduled), "updated_at": ports.provider_utc_now()},
        )
        return ports.with_memberships(row, asset_uids=list(current.asset_uids))
    portfolio_owned = current.portfolio_configuration_uid is not None
    if portfolio_owned and account_uid is not None:
        raise ValueError("A portfolio's own bars configuration uses its portfolio's account.")
    requested_source = asset_source if asset_source is not None else current.asset_source
    if asset_source is None and asset_uids is _UNSET:
        requested_asset_uids = list(current.asset_uids)
    else:
        requested_asset_uids = None if asset_uids is _UNSET else asset_uids
    source, normalized_asset_uids = ports.provider_validate_configuration_scope(
        asset_source=requested_source,
        asset_uids=requested_asset_uids,
        portfolio_owned=portfolio_owned,
    )
    normalized_frequency = ports.normalize_frequency_id(frequency_id or current.frequency_id)
    normalized_feed = ports.normalize_feed(feed or current.feed)
    normalized_adjustment = ports.normalize_adjustment(adjustment or current.adjustment)
    ports.storage_for(normalized_frequency, normalized_feed, normalized_adjustment)
    values: dict[str, Any] = {}
    if not portfolio_owned:
        normalized_account_uid = uuid.UUID(str(account_uid or current.account_uid))
        ports.validate_references(
            account_uid=normalized_account_uid, asset_uids=normalized_asset_uids
        )
        values["account_uid"] = normalized_account_uid
    values |= {
        "asset_source": source,
        "frequency_id": normalized_frequency,
        "feed": normalized_feed,
        "adjustment": normalized_adjustment,
        "updated_at": ports.provider_utc_now(),
    }
    if name is not None:
        values["name"] = _normalize_name(name)
    if description is not _UNSET:
        values["description"] = _normalize_description(
            description if isinstance(description, str) else None
        )
    if enabled is not None:
        values["enabled"] = bool(enabled)
    if scheduled is not None:
        values["scheduled"] = bool(scheduled)
    row = ports.BarsConfigurationType.update(configuration_uid, values)
    ports.replace_memberships(configuration_uid, normalized_asset_uids)
    return ports.with_memberships(row)
