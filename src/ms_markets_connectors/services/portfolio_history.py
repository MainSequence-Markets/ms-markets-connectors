"""Join portfolio values, calendar and metadata before computing performance."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ms_markets_connectors.services.performance import (
    PortfolioHistory,
    _normalize_limit,
)


def read_portfolio_history(
    *,
    configuration_uid: Any,
    observation_limit: int = 100,
    portfolio_values: Callable[..., Any],
    portfolio_unique_identifier: Callable[..., Any],
    start_markets_engine: Callable[..., Any],
    history_from_rows: Callable[..., Any],
) -> PortfolioHistory:
    """Read one portfolio's canonical metadata and latest value observations.

    The Portfolio, its metadata and its Calendar are Markets rows read through the Markets API;
    the values are Markets' published series, read with the ms-markets recipe
    ``portfolio_history`` by the stable configuration-derived portfolio identifier. The
    performance figures are this application's, calculated here.
    """
    from msm.api.calendars import Calendar
    from msm.api.portfolios import Portfolio
    from msm_portfolios.api import PortfolioMetadata

    normalized_limit = _normalize_limit(observation_limit)
    portfolio_identifier = portfolio_unique_identifier(configuration_uid)
    start_markets_engine()
    portfolio = Portfolio.get_by_unique_identifier(portfolio_identifier)
    if portfolio is None:
        return history_from_rows(portfolio_identifier=portfolio_identifier, rows=[])
    calendar = Calendar.get_by_uid(portfolio.calendar_uid)
    metadata = PortfolioMetadata.filter(unique_identifier=portfolio_identifier, limit=1)
    values = portfolio_values(portfolio_identifier, limit=normalized_limit)
    header = {
        "portfolio_identifier": portfolio.unique_identifier,
        "backtest_price_column": portfolio.backtest_table_price_column_name,
        "portfolio_description": metadata[0].description if metadata else None,
        "calendar_name": getattr(calendar, "display_name", None),
        "calendar_type": getattr(calendar, "calendar_type", None),
        "calendar_timezone": getattr(calendar, "timezone", None),
        "calendar_valid_from": getattr(calendar, "valid_from", None),
        "calendar_valid_to": getattr(calendar, "valid_to", None),
        "total_observation_count": values.total_count,
    }
    # A portfolio without observations keeps its metadata.
    rows = [{**header, **row} for row in values.rows] or [header]
    return history_from_rows(portfolio_identifier=portfolio_identifier, rows=rows)
