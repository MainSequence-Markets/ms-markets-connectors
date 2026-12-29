"""Validate the immutable parent identity before persisting a venue detail record."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from ms_markets_connectors.providers.identity import Venue


def upsert_asset_details(
    *,
    asset_uid: uuid.UUID | str,
    values: dict[str, Any],
    AssetDetailsType: type[Any],
    AssetDetailsTableType: type[Any],
    build_unique_identifier: Callable[..., Any],
    normalize_asset_id: Callable[..., Any],
    operation_result_rows: Callable[..., Any],
    venue: Venue,
) -> Any:
    """Create or refresh the required provider sidecar for an Asset."""
    from msm.api.assets import Asset
    from msm.bootstrap import resolve_runtime
    from msm.repositories.crud import upsert_model

    asset_id = normalize_asset_id(values[venue.asset_id_field])
    asset = Asset.get_by_uid(asset_uid)
    if asset is None:
        raise LookupError(f"Main Sequence Asset {asset_uid!s} does not exist.")
    expected_identifier = build_unique_identifier(asset_id)
    if asset.unique_identifier != expected_identifier:
        raise ValueError(
            f"{venue.title} asset detail identity does not match its parent Asset: "
            f"expected {expected_identifier!r}, got {asset.unique_identifier!r}."
        )

    runtime = resolve_runtime(
        models=[AssetDetailsTableType],
        row_model_name=AssetDetailsTableType.__markets_base_identifier__,
    )
    result = upsert_model(
        runtime.context,
        model=AssetDetailsTableType,
        values={"asset_uid": asset_uid, **values, venue.asset_id_field: asset_id},
        conflict_columns=("asset_uid",),
    )
    rows = operation_result_rows(result)
    if not rows:
        raise RuntimeError(f"{venue.title} asset detail upsert returned no row.")
    return AssetDetailsType.model_validate(rows[0])
