"""Signal weights, portfolio weights and portfolio values are Markets' published series (ADR 0031).

This application reaches them only through the ``markets_api`` composites over the ms-markets
recipes (ms-markets ADR 0060), faked here at that boundary, and never through a table of its own.
"""

from __future__ import annotations

import datetime as dt

import pandas as pd
from adapter import provider

AT = dt.datetime(2026, 11, 18, 21, tzinfo=dt.UTC)


def _weights_frame(rows):
    """``weights_as_of``'s answer: indexed by time, portfolio and asset, a ``weight`` column."""
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(
        rows, columns=["time_index", "portfolio_identifier", "asset_identifier", "weight"]
    ).set_index(["time_index", "portfolio_identifier", "asset_identifier"])


def test_the_sync_sizes_with_the_weights_markets_answers(recipes) -> None:
    read_portfolio_weights = provider.module("holdings.allocation").read_portfolio_weights

    recipes.answer("weights_as_of", _weights_frame([(AT, "P1", f"{provider.prefix}::a", 1.0)]))
    assert read_portfolio_weights(["P1", "P1", "P2"], at=AT) == {
        "P1": {f"{provider.prefix}::a": 1.0}
    }
    assert recipes.calls == [("weights_as_of", {"portfolio_identifiers": ["P1", "P2"], "at": AT})]
    # Nothing to read, no call.
    assert read_portfolio_weights([], at=AT) == {}
    assert len(recipes.calls) == 1


def test_an_account_delete_removes_only_the_private_ledger_and_rebalance_state(recipes) -> None:
    delete_portfolio_series = provider.module("account.deletion").delete_portfolio_series
    PortfolioEventLedgerStorage = provider.symbol("instances", "{title}PortfolioEventLedgerStorage")
    PortfolioRebalanceStateStorage = provider.symbol(
        "instances", "{title}PortfolioRebalanceStateStorage"
    )

    recipes.answer("delete_private_series", {})
    delete_portfolio_series([f"{provider.prefix}_PORTFOLIO__A"])
    # Markets deletes the portfolio's weights and values with the Portfolio (ADR 0031).
    assert recipes.calls == [
        (
            "delete_private_series",
            {
                # The ledger first: it and the rebalance state reference the Portfolio.
                "tables": [PortfolioEventLedgerStorage, PortfolioRebalanceStateStorage],
                "portfolios": [f"{provider.prefix}_PORTFOLIO__A"],
            },
        )
    ]
