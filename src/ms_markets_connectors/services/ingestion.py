"""Finalized bars, incremental windows, bounded symbol requests and stable merge order."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from ms_markets_connectors.providers.identity import Venue

if TYPE_CHECKING:
    import pandas as pd


def normalize_frequency_id(frequency_id: str, *, venue: Venue, supported: Sequence[str]) -> str:
    normalized_frequency = frequency_id.strip().lower()
    aliases = {
        "1min": "1m",
        "1mins": "1m",
        "5min": "5m",
        "5mins": "5m",
        "15min": "15m",
        "15mins": "15m",
        "30min": "30m",
        "30mins": "30m",
        "60m": "1h",
        "1hr": "1h",
        "1hour": "1h",
        "1day": "1d",
        "1days": "1d",
    }
    normalized_frequency = aliases.get(normalized_frequency, normalized_frequency)
    if normalized_frequency not in supported:
        raise ValueError(
            f"Unsupported {venue.title} bar frequency {frequency_id!r}. Supported values: "
            f"{', '.join(supported)}."
        )
    return normalized_frequency


def current_period_start(now_utc: dt.datetime, normalized_frequency: str) -> dt.datetime:
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=dt.UTC)
    else:
        now_utc = now_utc.astimezone(dt.UTC)

    if normalized_frequency == "1d":
        return now_utc.replace(hour=0, minute=0, second=0, microsecond=0)
    if normalized_frequency == "1h":
        return now_utc.replace(minute=0, second=0, microsecond=0)

    minutes = {
        "1m": 1,
        "5m": 5,
        "15m": 15,
        "30m": 30,
    }[normalized_frequency]
    floored_minute = (now_utc.minute // minutes) * minutes
    return now_utc.replace(minute=floored_minute, second=0, microsecond=0)


def group_bindings_by_last_update[T](
    *, bindings: Sequence[T], last_update_by_asset_identifier: dict[str, dt.datetime]
) -> dict[dt.datetime, list[T]]:
    groups = defaultdict(list)
    for binding in bindings:
        groups[last_update_by_asset_identifier[binding.unique_identifier]].append(binding)
    return dict(sorted(groups.items()))


def range_start(asset_range_map, asset_identifier: str, offset_start: dt.datetime) -> dt.datetime:
    return (asset_range_map.get(asset_identifier) or {}).get("start_date") or offset_start


def read_bindings(
    identifiers: Sequence[str],
    *,
    lookup: Callable,
    record: Callable,
    resolve: Callable,
    client: Any,
):
    details = lookup(identifiers)
    assets = []
    for identifier in identifiers:
        symbol, figi = details.get(identifier, (None, None))
        assets.append(record(unique_identifier=identifier, ticker=symbol, figi=figi))
    return resolve(assets=assets, trading_client=client)


def ingest(
    node: Any,
    *,
    cutoff: Callable,
    symbol: Callable,
    fetch: Callable,
    normalize: Callable,
    batch_size: int,
) -> pd.DataFrame:
    """Group by physical progress and then chunk by the venue's request limit."""
    import pandas as pd

    if batch_size <= 0:
        raise ValueError("A positive bar batch size is required.")
    bindings = node._resolve_asset_bindings()
    if not bindings:
        return pd.DataFrame()
    end = cutoff(dt.datetime.now(dt.UTC), node.frequency_id)
    offset = node.get_offset_start()
    if end <= offset:
        return pd.DataFrame()
    ranges = node.get_asset_update_range_map_great_or_equal()
    progress = {
        b.unique_identifier: range_start(ranges, b.unique_identifier, offset) for b in bindings
    }
    groups = group_bindings_by_last_update(
        bindings=bindings, last_update_by_asset_identifier=progress
    )
    identifiers = {symbol(b): b.unique_identifier for b in bindings}
    client = node._get_historical_client()
    frames = []
    for start, group in groups.items():
        if start >= end:
            continue
        for offset_index in range(0, len(group), batch_size):
            batch = [symbol(b) for b in group[offset_index : offset_index + batch_size]]
            raw = fetch(
                client=client,
                symbol_batch=batch,
                frequency_id=node.frequency_id,
                start=start,
                end=end,
                feed=node.feed,
                adjustment=node.adjustment,
            )
            frame = normalize(
                frame=raw,
                frequency_id=node.frequency_id,
                asset_identifier_by_symbol=identifiers,
                last_update_by_asset_identifier=progress,
                period_cutoff=end,
            )
            if not frame.empty:
                frames.append(frame)
    if not frames:
        return pd.DataFrame()
    result = pd.concat(frames).sort_index(kind="stable")
    return result[~result.index.duplicated(keep="last")]
