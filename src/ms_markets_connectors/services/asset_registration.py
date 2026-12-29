"""Bulk asset registration and private detail writes with optional reference enrichment."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ms_markets_connectors.providers.identity import Venue


def write_details(
    records: Sequence[Any],
    *,
    asset_uids_by_identifier: Mapping[str, Any],
    table: type,
    venue: Venue,
    identifier: Callable[[Any], str],
    values: Callable[..., dict[str, Any]],
) -> None:
    if not records:
        return
    from msm.bootstrap import resolve_runtime
    from msm.repositories.crud import bulk_upsert_model

    observed_at = dt.datetime.now(dt.UTC).replace(microsecond=0)
    runtime = resolve_runtime(
        models=[table], row_model_name=f"{venue.title} asset registration batch"
    )
    bulk_upsert_model(
        runtime.context,
        model=table,
        values=[
            values(
                record,
                asset_uid=str(asset_uids_by_identifier[identifier(record)]),
                refreshed_at=observed_at,
            )
            for record in records
        ],
        conflict_columns=("asset_uid",),
    )


def register_batch(
    records: Sequence[Any],
    *,
    venue: Venue,
    identifier: Callable[[Any], str],
    asset_type: Callable[[Any], dict[str, Any]],
    ensure_calendars: Callable,
    calendar: Callable,
    details: Callable,
    snapshot: Callable,
    enrichment: Callable | None = None,
) -> dict[str, str]:
    """Publish a complete batch. Never publish snapshots for an incomplete identity response."""
    if not records:
        return {}
    from msm.api.assets import Asset, AssetSnapshots, AssetType

    types = {}
    payload = []
    for record in records:
        definition = asset_type(record)
        key = definition["asset_type"]
        types[key] = definition
        payload.append(
            {
                "unique_identifier": identifier(record),
                "asset_type": key,
                "calendar_identifier": calendar(record),
            }
        )
    AssetType.upsert_many(list(types.values()))
    ensure_calendars(records)
    uids = {str(row.unique_identifier): str(row.uid) for row in Asset.upsert_many(payload)}
    missing = sorted({row["unique_identifier"] for row in payload} - uids.keys())
    if missing:
        raise RuntimeError(
            f"Bulk {venue.title} Asset upsert returned an incomplete result for: "
            + ", ".join(missing)
        )

    observed_at = dt.datetime.now(dt.UTC)
    snapshots = [snapshot(record, time_index=observed_at) for record in records]
    details(records, asset_uids_by_identifier=uids)
    if enrichment is not None:
        enrichment(records, uids)
    AssetSnapshots.publish(snapshots)
    return {record.symbol: uids[identifier(record)] for record in records}
