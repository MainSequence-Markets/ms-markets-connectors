"""Selection rules for explicit assets, holdings and portfolio-sourced bars."""

from __future__ import annotations

import uuid
from typing import Literal

AssetSource = Literal["assets", "account_holdings", "portfolios"]
ASSET_SOURCES: tuple[AssetSource, ...] = ("assets", "account_holdings", "portfolios")


def validate_configuration_scope(
    *,
    asset_source: str,
    asset_uids: list[uuid.UUID | str] | None,
    portfolio_owned: bool = False,
    allow_legacy_portfolios: bool = False,
) -> tuple[AssetSource, list[uuid.UUID]]:
    """Normalize and validate the mutually exclusive source shapes.

    A portfolio's own configuration prices that portfolio's assets, the ``portfolios`` source
    (ADR 0028). A bars feed of an account prices explicit assets, the account's holdings, or, as
    before ADR 0028, the portfolios not yet adopted that name it.
    """
    normalized_source = asset_source.strip().lower()
    if normalized_source not in ASSET_SOURCES:
        raise ValueError(
            f"Unsupported asset_source {asset_source!r}. Expected one of {list(ASSET_SOURCES)!r}."
        )
    if not portfolio_owned and not allow_legacy_portfolios and normalized_source == "portfolios":
        raise ValueError("Only portfolio-owned bars may use the portfolios source.")
    if portfolio_owned and normalized_source != "portfolios":
        raise ValueError("A portfolio's own bars configuration prices its portfolio's assets.")
    normalized_asset_uids = list(
        dict.fromkeys(uuid.UUID(str(asset_uid)) for asset_uid in (asset_uids or []))
    )
    if normalized_source == "assets":
        if not normalized_asset_uids:
            raise ValueError("assets source requires asset_uids.")
    elif normalized_asset_uids:
        raise ValueError(f"{normalized_source} source forbids asset_uids.")
    return normalized_source, normalized_asset_uids  # type: ignore[return-value]
