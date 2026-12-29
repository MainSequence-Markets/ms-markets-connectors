from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from adapter import provider

read_portfolio_history = provider.module("portfolios.portfolio_history").read_portfolio_history


def _markets_rows(*, portfolio_exists: bool = True):
    """Patches for the Markets Portfolio, Calendar and PortfolioMetadata row reads."""
    from msm.api.calendars import Calendar
    from msm.api.portfolios import Portfolio
    from msm_portfolios.api import PortfolioMetadata

    portfolio = SimpleNamespace(
        unique_identifier=f"{provider.prefix}_PORTFOLIO__ABC",
        calendar_uid="calendar-uid",
        backtest_table_price_column_name="close",
    )
    calendar = SimpleNamespace(
        display_name="US equities",
        calendar_type="exchange",
        timezone="America/New_York",
        valid_from=dt.date(2018, 1, 1),
        valid_to=dt.date(2027, 1, 1),
    )
    return (
        patch.object(
            Portfolio,
            "get_by_unique_identifier",
            classmethod(lambda cls, value: portfolio if portfolio_exists else None),
        ),
        patch.object(Calendar, "get_by_uid", classmethod(lambda cls, uid: calendar)),
        patch.object(
            PortfolioMetadata,
            "filter",
            classmethod(
                lambda cls, **kw: [SimpleNamespace(description="Daily analytical portfolio.")]
            ),
        ),
    )


def test_portfolio_history_reports_an_unmaterialized_portfolio(recipes) -> None:
    portfolio_patch, calendar_patch, metadata_patch = _markets_rows(portfolio_exists=False)
    with (
        patch(f"{provider.package}.runtime.start_markets_engine"),
        patch(
            f"{provider.package}.portfolios.execution.portfolio_unique_identifier",
            return_value=f"{provider.prefix}_PORTFOLIO__ABC",
        ),
        portfolio_patch,
        calendar_patch,
        metadata_patch,
    ):
        history = read_portfolio_history(configuration_uid="config-uid")

    assert history.materialized is False
    assert history.observations == ()
    # No Portfolio, so no values are asked for.
    assert recipes.calls == []


@pytest.mark.parametrize("limit", [0, 5_001, True])
def test_portfolio_history_rejects_invalid_limits(limit: int) -> None:
    with pytest.raises(ValueError, match="observation_limit"):
        read_portfolio_history(configuration_uid="config-uid", observation_limit=limit)
