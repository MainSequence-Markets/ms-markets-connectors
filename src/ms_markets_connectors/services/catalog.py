"""Filter provider details before paging and enrich the page with bounded Markets reads."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from typing import Any

from ms_markets_connectors.providers.identity import Venue


def serialize_asset(
    asset,
    *,
    details_for_asset_uid: Callable[..., Any],
    openfigi_details_for_asset_uid: Callable | None,
    venue: Venue,
) -> dict[str, Any]:
    details = details_for_asset_uid(asset.uid)
    figi_details = (
        None
        if openfigi_details_for_asset_uid is None
        else openfigi_details_for_asset_uid(asset.uid)
    )
    if details is None:
        raise LookupError(f"Asset {asset.uid!s} is missing required {venue.title} asset details.")
    return {
        **asset.model_dump(mode="json"),
        "uid": str(asset.uid),
        venue.asset_id_field: str(venue.asset_id(details)),
        "ticker": details.symbol,
        "name": details.name,
        "exchange": details.exchange,
        "status": details.status,
        "tradable": details.tradable,
        "figi": getattr(figi_details, "figi", None),
        "composite_figi": getattr(figi_details, "composite", None),
    }


def get_asset(
    asset_uid: str,
    *,
    start_markets_engine: Callable[..., Any],
    provider_serialize_asset: Callable[..., Any],
) -> dict[str, Any] | None:
    from msm.api.assets import Asset

    start_markets_engine()
    asset = Asset.get_by_uid(asset_uid)
    return provider_serialize_asset(asset) if asset else None


def list_assets(
    *,
    limit: int = 25,
    offset: int = 0,
    search: str | None = None,
    ordering: str = "ticker",
    category_uid: uuid.UUID | str | None = None,
    uids: Sequence[uuid.UUID | str] | None = None,
    identifier_prefix: str,
    AssetDetailsTable: type[Any],
    assets_by_uid: Callable[..., Any],
    category_member_asset_uids: Callable[..., Any],
    openfigi_details_by_asset_uid: Callable | None,
    start_markets_engine: Callable[..., Any],
    venue: Venue,
) -> tuple[list[dict[str, Any]], int]:
    """Page this project's provider asset details and add each page's Markets fields.

    The page and the count are compiled statements on ``provider detailsTable`` alone; the
    canonical identifier is ``<prefix>::<native_id>`` by construction. A category
    filter reads the category's memberships from Markets first, and the page's Assets and
    OpenFIGI details come from Markets in one batched read each (ms-markets ADR 0047). ``uids``
    keeps only those assets, in the same statements.
    """
    from msm.api.base import operation_result_rows
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import String, cast, func, literal, or_, select

    runtime = start_markets_engine()
    details = AssetDetailsTable
    unique_identifier = func.concat(
        literal(identifier_prefix), cast(getattr(details, venue.asset_id_field), String)
    )
    statement = select(
        details.asset_uid,
        getattr(details, venue.asset_id_field),
        details.symbol.label("ticker"),
        details.name,
        details.exchange,
        details.status,
        details.tradable,
    )
    if category_uid is not None:
        member_uids = [uuid.UUID(value) for value in category_member_asset_uids(category_uid)]
        if not member_uids:
            return [], 0
        statement = statement.where(details.asset_uid.in_(member_uids))
    if uids is not None:
        statement = statement.where(details.asset_uid.in_([uuid.UUID(str(uid)) for uid in uids]))
    if search:
        pattern = f"%{search.strip()}%"
        statement = statement.where(
            or_(
                unique_identifier.ilike(pattern),
                details.symbol.ilike(pattern),
                details.name.ilike(pattern),
            )
        )
    count_statement = select(func.count().label("count")).select_from(statement.subquery())
    descending = ordering.startswith("-")
    ordering_key = ordering.removeprefix("-")
    ordering_columns = {
        "ticker": details.symbol,
        venue.asset_id_field: getattr(details, venue.asset_id_field),
    }
    if ordering_key not in ordering_columns:
        raise ValueError(f"Unsupported asset ordering {ordering!r}.")
    ordering_column = ordering_columns[ordering_key]
    ordering_expression = ordering_column.desc() if descending else ordering_column.asc()
    page_statement = statement.order_by(ordering_expression.nulls_last(), details.asset_uid.asc())
    page_statement = page_statement.limit(limit).offset(offset)
    page_operation = compile_markets_statement(
        page_statement,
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
    page_uids = [str(row["asset_uid"]) for row in rows]
    assets = assets_by_uid(page_uids)
    figis = (
        {} if openfigi_details_by_asset_uid is None else openfigi_details_by_asset_uid(page_uids)
    )
    items = []
    for row in rows:
        asset_uid = str(row["asset_uid"])
        asset = assets.get(asset_uid)
        figi = figis.get(asset_uid)
        values = {key: value for key, value in row.items() if key != "asset_uid"}
        items.append(
            {
                "uid": row["asset_uid"],
                "unique_identifier": (
                    asset.unique_identifier
                    if asset is not None
                    else f"{identifier_prefix}{row[venue.asset_id_field]}"
                ),
                "asset_type": getattr(asset, "asset_type", None),
                **values,
                "figi": getattr(figi, "figi", None),
                "composite_figi": getattr(figi, "composite", None),
            }
        )
    return items, total
