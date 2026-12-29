"""Reuse the provider calendar cache. Resolve all missing calendars in one Markets read."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any


def ensure_trading_calendars_stored(
    calendar_keys: Iterable[str],
    *,
    stored_calendars: dict[str, Any],
    create_calendar: Callable[..., Any],
) -> dict[str, Any]:
    """Return the stored ms-markets Calendar of each key, writing a missing one once.

    The keys this process has not seen yet are read in one `Calendar.filter`
    (`unique_identifier__in`); a key already seen costs nothing. A missing calendar is written with
    `Calendar.create_from_pandas_calendar`: from the library calendar of the same name, or from the
    library's `24/7` calendar for `ALWAYS_OPEN_CALENDAR_KEYS`. An existing calendar is never
    written again: taking it to a newer library release is the Markets deployment's
    `resync-calendars` Job.
    """
    from msm.api.calendars import Calendar

    keys = list(dict.fromkeys(str(key) for key in calendar_keys))
    unseen = [key for key in keys if key not in stored_calendars]
    if unseen:
        for row in Calendar.filter(unique_identifier__in=unseen, limit=len(unseen)):
            stored_calendars[str(row.unique_identifier)] = row
        for key in unseen:
            if key not in stored_calendars:
                stored_calendars[key] = create_calendar(key)
    return {key: stored_calendars[key] for key in keys}


def ensure_trading_calendar(
    calendar_key: str, *, provider_ensure_trading_calendars_stored: Callable[..., Any]
) -> Any:
    """Return the stored ms-markets Calendar whose `unique_identifier` is `calendar_key`."""
    return provider_ensure_trading_calendars_stored([calendar_key])[str(calendar_key)]
