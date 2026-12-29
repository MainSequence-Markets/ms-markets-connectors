"""Join Markets identifiers, native records, symbols and optional reference data in batches."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from typing import Any

from ms_markets_connectors.providers.identity import Venue
from ms_markets_connectors.services.markets import read_in_batches


def details_by_identifier(
    unique_identifiers: Sequence[str],
    *,
    AssetDetailsTable: type[Any],
    build_unique_identifier: Callable[..., Any],
    parse_unique_identifier: Callable[..., Any],
    start_markets_engine: Callable[..., Any],
    include_raw: bool,
    venue: Venue,
) -> dict[str, dict[str, Any]]:
    """This project's provider details of each registered asset, by its canonical identifier.

    The identifier is ``<prefix>::<native_id>`` by construction, so one read of
    this project's details table by ``provider_asset_id`` answers it, with no Markets call. A details
    row goes with its Markets asset (``ON DELETE CASCADE``), so a row found here is a registered
    asset. An identifier that is not a provider one, or has no details row, is absent.
    """
    from msm.api.base import operation_result_rows
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import select

    native_ids: list[uuid.UUID] = []
    for identifier in dict.fromkeys(str(value) for value in unique_identifiers):
        try:
            native_ids.append(parse_unique_identifier(identifier))
        except (TypeError, ValueError):
            continue
    if not native_ids:
        return {}
    runtime = start_markets_engine()
    details = AssetDetailsTable.__table__.c

    def read(batch: list[uuid.UUID]) -> list[dict[str, Any]]:
        statement = select(
            details.asset_uid,
            getattr(details, venue.asset_id_field),
            details.symbol,
            details.name,
            details.asset_class,
            details.tradable,
            details.fractionable,
            *([details.raw_payload] if include_raw else []),
        ).where(getattr(details, venue.asset_id_field).in_(batch))
        operation = compile_markets_statement(
            statement, context=runtime.context, operation="select"
        )
        return operation_result_rows(execute_markets_operation(operation, context=runtime.context))

    return {
        build_unique_identifier(row[venue.asset_id_field]): {
            **row,
            "asset_uid": str(uuid.UUID(str(row["asset_uid"]))),
            venue.asset_id_field: str(uuid.UUID(str(row[venue.asset_id_field]))),
        }
        for row in read_in_batches(read, native_ids)
    }


def ticker_and_optional_figi_by_unique_identifiers(
    unique_identifiers: Sequence[str],
    *,
    AssetDetailsTable: type[Any],
    assets_by_identifier: Callable[..., Any],
    openfigi_details_by_asset_uid: Callable | None,
    details_rows: Callable[..., Any],
) -> dict[str, tuple[str | None, str | None]]:
    """Resolve provider symbols and optional FIGIs for an Asset set.

    One batched Markets read for the Assets, one query of this project's details table and one
    batched Markets read for OpenFIGI details; every existing Asset gets an entry, ``(None, None)``
    when it has neither.
    """
    normalized_identifiers = list(
        dict.fromkeys(str(identifier) for identifier in unique_identifiers)
    )
    if not normalized_identifiers:
        return {}
    assets = assets_by_identifier(normalized_identifiers)
    if not assets:
        return {}
    asset_uids = [uuid.UUID(str(asset.uid)) for asset in assets.values()]
    symbols = {
        str(row["asset_uid"]): row.get("symbol")
        for row in details_rows(AssetDetailsTable.asset_uid.in_(asset_uids))
    }
    figis = (
        {}
        if openfigi_details_by_asset_uid is None
        else openfigi_details_by_asset_uid(str(uid) for uid in asset_uids)
    )
    return {
        identifier: (
            symbols.get(str(asset.uid)),
            getattr(figis.get(str(asset.uid)), "figi", None),
        )
        for identifier, asset in assets.items()
    }


def assets_for_ticker(
    ticker: str,
    *,
    AssetDetailsTable: type[Any],
    assets_by_uid: Callable[..., Any],
    details_rows: Callable[..., Any],
) -> list[Any]:
    """Return the typed ``Asset`` rows that a provider ticker resolves to.

    The current provider symbol is read only from required ``provider details``. Symbol is a
    lookup attribute, never the canonical identity. May return zero, one, or several assets.
    """
    normalized = (ticker or "").strip()
    if not normalized:
        return []
    rows = details_rows(AssetDetailsTable.symbol == normalized.upper())
    assets = assets_by_uid(row["asset_uid"] for row in rows)
    return [assets[uid] for uid in sorted(assets)]


def unique_identifiers_for_ticker(
    ticker: str, *, provider_assets_for_ticker: Callable[..., Any]
) -> list[str]:
    """Return canonical provider identifiers whose required detail symbol matches ``ticker``."""
    return [asset.unique_identifier for asset in provider_assets_for_ticker(ticker)]
