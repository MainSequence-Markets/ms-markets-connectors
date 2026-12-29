"""Link only missing trading calendars, in one bulk operation per calendar."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ms_markets_connectors.providers.identity import Venue

_PAGE_ROWS = 1000

_UNLINKED_PAGE = 500


def identifiers_by_calendar(
    *,
    AssetDetailsTable: type[Any],
    build_unique_identifier: Callable[..., Any],
    trading_calendar_from_class: Callable[..., Any],
    start_markets_engine: Callable[..., Any],
    venue: Venue,
) -> dict[str, list[str]]:
    """Every asset this project's details table describes, by the calendar of its class."""
    from msm.api.base import operation_result_rows
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import select

    context = start_markets_engine().context
    identifiers: dict[str, set[str]] = {}
    offset = 0
    while True:
        statement = (
            select(
                getattr(AssetDetailsTable, venue.asset_id_field),
                AssetDetailsTable.asset_class,
            )
            .order_by(getattr(AssetDetailsTable, venue.asset_id_field))
            .limit(_PAGE_ROWS)
            .offset(offset)
        )
        rows = operation_result_rows(
            execute_markets_operation(
                compile_markets_statement(statement, context=context, operation="select"),
                context=context,
            )
        )
        for row in rows:
            identifiers.setdefault(trading_calendar_from_class(row["asset_class"]), set()).add(
                build_unique_identifier(row[venue.asset_id_field])
            )
        if len(rows) < _PAGE_ROWS:
            break
        offset += _PAGE_ROWS
    return {calendar: sorted(values) for calendar, values in sorted(identifiers.items())}


def _unlinked_identifiers() -> set[str]:
    """Every Markets asset that has no trading calendar, whatever its asset type."""
    from msm.api.assets import AssetCalendar

    unlinked: set[str] = set()
    offset = 0
    while True:
        page = AssetCalendar.unlinked_assets(limit=_UNLINKED_PAGE, offset=offset)
        unlinked.update(str(asset.unique_identifier) for asset in page)
        if len(page) < _UNLINKED_PAGE:
            return unlinked
        offset += _UNLINKED_PAGE


def link_asset_calendars(
    *,
    execute: bool = False,
    ensure_trading_calendars_stored: Callable[..., Any],
    load_calendars: Callable[..., Any],
    unlinked_identifiers: Callable[..., Any],
) -> dict[str, Any]:
    """Report, and with ``execute`` write, the links of this project's assets with no calendar.

    Reads the details table and the assets Markets lists without a trading calendar. The dry run
    writes nothing. ``execute`` stores each calendar that is missing and makes one
    ``AssetCalendar.link_many`` call per calendar with only its unlinked assets.
    """
    from msm.api.assets import AssetCalendar

    identifiers_by_calendar = load_calendars()
    unlinked = unlinked_identifiers()
    targets_by_calendar = {
        calendar: sorted(unlinked.intersection(identifiers))
        for calendar, identifiers in identifiers_by_calendar.items()
    }
    calendars: dict[str, dict[str, Any]] = {
        calendar: {
            "assets": len(identifiers_by_calendar[calendar]),
            "unlinked": len(targets),
        }
        for calendar, targets in targets_by_calendar.items()
    }
    if not execute:
        return {"execute": False, "calendars": calendars, "succeeded": True}

    ensure_trading_calendars_stored(
        calendar for calendar, targets in targets_by_calendar.items() if targets
    )
    for calendar, targets in targets_by_calendar.items():
        if not targets:
            calendars[calendar]["linked"] = 0
            continue
        # One link call per calendar: Markets links a set of assets to one calendar at a time.
        result = AssetCalendar.link_many(targets, calendar_identifier=calendar, relink=False)
        calendars[calendar].update(
            linked=len(result.linked),
            kept=len(result.kept),
            unknown=sorted(result.unknown),
        )
    return {"execute": True, "calendars": calendars, "succeeded": True}
