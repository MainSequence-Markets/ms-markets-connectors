"""Writes to this application's own tables go as one MetaTables transaction."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import patch

from adapter import provider

configurations = provider.module("portfolios.configurations")
STATEMENT_LIST_LIMIT = provider.module("portfolios.configurations").STATEMENT_LIST_LIMIT
PortfolioConfigurationTable = provider.symbol(
    "portfolios.configurations", "{title}PortfolioConfigurationTable"
)
EndedPortfolioTable = provider.module("portfolios.configurations").EndedPortfolioTable
OwnTableWrites = provider.module("portfolios.configurations").OwnTableWrites


def _sent(writes: OwnTableWrites, dialect: str = "postgresql") -> list[list]:
    """Run the writes; answer each transaction's statements, as ``run`` sends them."""
    transactions: list[list] = []

    def compile_list(statements, **kwargs):
        assert kwargs["operation"] == "delete" and kwargs["dialect"] == dialect
        return list(statements)

    with (
        patch.object(configurations, "_start_runtime"),
        patch("msm.bootstrap.resolve_runtime", return_value=SimpleNamespace(context="c")),
        patch("msm.repositories.base.resolve_markets_sql_target", return_value=("source", dialect)),
        patch("msm.repositories.base.compile_markets_statements", side_effect=compile_list),
        patch(
            "msm.repositories.base.execute_markets_write",
            side_effect=lambda write, **kwargs: transactions.append(write),
        ),
    ):
        writes.run()
    return transactions


def test_nothing_to_write_sends_nothing() -> None:
    assert _sent(OwnTableWrites()) == []


def test_a_list_longer_than_a_transaction_holds_goes_as_several_in_order() -> None:
    writes = OwnTableWrites()
    for index in range(STATEMENT_LIST_LIMIT + 3):
        writes.delete_in(PortfolioConfigurationTable, "uid", [uuid.UUID(int=index)])

    transactions = _sent(writes)

    assert [len(statements) for statements in transactions] == [STATEMENT_LIST_LIMIT, 3]


def test_extend_adds_the_other_writes_after_these() -> None:
    first = OwnTableWrites().delete_in(PortfolioConfigurationTable, "uid", ["a"])
    second = OwnTableWrites().delete_in(EndedPortfolioTable, "portfolio_uid", ["b"])

    first.extend(second)

    assert [table for _, table, _, _ in first.entries] == [
        PortfolioConfigurationTable.__name__,
        "EndedPortfolioTable",
    ]
    assert len(first) == 2
