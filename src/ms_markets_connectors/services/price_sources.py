"""Resolve migrated bar storage in one lookup and validate portfolio price coverage."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from typing import Any

from ms_markets_connectors.providers.identity import Venue
from ms_markets_connectors.services.weights import ProvidedWeightsError

Profile = tuple[str, str, str]


def resolve_bars_tables(
    profiles: Sequence[Profile], *, storage_for: Callable[..., Any], venue: Venue
) -> dict[Profile, Any]:
    """Preserve each profile's failure. Share the catalog read across all valid profiles."""
    from metatables import TimeIndexMetaTable

    answers: dict[Profile, Any] = {}
    names: dict[Profile, str] = {}
    for profile in dict.fromkeys(profiles):
        try:
            names[profile] = storage_for(*profile).__table__.name
        except ValueError as exc:
            answers[profile] = exc
    if not names:
        return answers
    physical_names = sorted(set(names.values()))
    by_name = defaultdict(list)
    for table in TimeIndexMetaTable.filter_by_body(
        physical_table_name__in=physical_names, limit=2 * len(physical_names)
    ):
        by_name[table.physical_table_name].append(table)
    for profile, name in names.items():
        matches = by_name[name]
        if len(matches) == 1:
            answers[profile] = matches[0]
        else:
            answers[profile] = RuntimeError(
                f"Expected exactly one registered {venue.title} bars TimeIndexMetaTable for "
                f"{name}; found {len(matches)}. Run and verify the project markets migration "
                f"before building a portfolio price source for {venue.title}."
            )
    return answers


def require_priced_assets(
    asset_identifiers: Sequence[str],
    *,
    venue: Venue,
    details_by_identifier: Callable[..., Any],
    parse_identifier: Callable[[str], Any],
    reference_types: Sequence[str] = (),
) -> list[str]:
    """Reject reference-only and foreign instruments without disclosing any identifiers."""
    identifiers = sorted(set(asset_identifiers))
    if not identifiers:
        return []
    details = details_by_identifier(identifiers)
    if reference_types and any(
        isinstance(row, dict) and row.get("asset_class") in reference_types
        for row in details.values()
    ):
        raise ProvidedWeightsError(
            "unsupported_instrument", "A reference-only instrument cannot be priced."
        )
    missing = set(identifiers) - set(details)
    if not missing:
        return identifiers
    for identifier in missing:
        try:
            parse_identifier(identifier)
        except (TypeError, ValueError):
            continue
        raise ProvidedWeightsError(
            "unknown_asset", "An asset identifier is not a registered Main Sequence asset."
        )
    raise ProvidedWeightsError(
        f"asset_not_{venue.name}",
        f"An asset is not a registered {venue.title} asset, so it has no bars.",
    )


def interpolated_prices(
    *,
    source: Any,
    output_table: Any,
    upsample_frequency_id: str,
    intraday_bar_interpolation_rule: str,
) -> Any:
    """Let the upstream account bars supply the assets and trading sessions."""
    from msm_portfolios.contrib.prices.updaters import InterpolatedPrices, InterpolatedPricesConfig

    return InterpolatedPrices(
        interpolation_config=InterpolatedPricesConfig(
            source_price_instance=source,
            upsample_frequency_id=upsample_frequency_id,
            intraday_bar_interpolation_rule=intraday_bar_interpolation_rule,
        ),
        output_table=output_table,
    )
