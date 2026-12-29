"""Bounded access to the Markets row and transaction clients."""

from contextvars import ContextVar
from threading import Barrier, Lock
from types import SimpleNamespace
from unittest.mock import Mock, call
from uuid import UUID, uuid4

import pytest
from msm.api.assets import Asset, AssetCategoryMembership

from ms_markets_connectors.services import markets
from ms_markets_connectors.services.transactions import MarketsTransactions


def test_parallel_results_keep_caller_context_and_input_order(monkeypatch):
    caller = ContextVar("caller")
    caller.set("requester")
    monkeypatch.setattr(markets, "MARKETS_CONCURRENT_CALLS", 2)
    barrier = Barrier(2, timeout=5)
    lock = Lock()
    active = set()

    def lookup(i):
        with lock:
            active.add(i)
            assert len(active) <= 2
        barrier.wait()
        with lock:
            active.remove(i)
        original = caller.get()
        caller.set(str(i))
        return original, i

    assert markets.each_together(lookup, range(6)) == [("requester", i) for i in range(6)]
    assert caller.get() == "requester"


def test_parallel_failure_waits_for_other_calls_and_preserves_input_priority():
    completed = set()

    def lookup(i):
        completed.add(i)
        if i < 2:
            raise ValueError(f"failure {i}")

    with pytest.raises(ValueError, match="failure 0"):
        markets.each_together(lookup, range(3))
    assert completed == {0, 1, 2}


def test_asset_lookup_deduplicates_before_bounded_reads(monkeypatch):
    ids = [str(UUID(int=n)) for n in range(1, 504)]
    read = Mock(side_effect=lambda **kw: [SimpleNamespace(uid=i) for i in kw["uid__in"]])
    monkeypatch.setattr(Asset, "filter", read)
    assert list(markets.assets_by_uid([*ids, ids[0]])) == ids
    assert read.call_args_list == [
        call(uid__in=ids[:500], limit=500),
        call(uid__in=ids[500:], limit=3),
    ]


def test_category_members_are_read_in_asset_order_across_pages(monkeypatch):
    ids = [str(UUID(int=n)) for n in range(1, 502)]
    category = str(uuid4())
    rows = [SimpleNamespace(asset_uid=i) for i in ids]
    members = Mock(side_effect=lambda *, offset, limit, **kw: rows[offset : offset + limit])
    monkeypatch.setattr(AssetCategoryMembership, "count", Mock(return_value=len(ids)))
    monkeypatch.setattr(AssetCategoryMembership, "filter", members)
    assert markets.category_member_asset_uids(category) == ids
    assert members.call_args_list == [
        call(category_uid=category, order_by="asset_uid", limit=500, offset=n) for n in (0, 500)
    ]


@pytest.fixture
def transactions():
    client = Mock()
    return MarketsTransactions(lambda: client), client


def test_bulk_preflight_scopes_refusals_and_forwards_explicit_selection(transactions):
    api, client = transactions
    allowed, held, missing = ids = [str(uuid4()) for _ in range(3)]
    not_found = f"Portfolio {missing} was not found."
    client.request.return_value = {
        "portfolios": [
            {"uid": allowed, "unique_identifier": "one", "blockers": []},
            {"uid": held, "unique_identifier": "two", "blockers": ["held"]},
        ],
        "blockers": ["Portfolio 'two': held", not_found],
    }
    assert api.portfolios_delete_blockers([*ids, held]) == {
        allowed: [],
        held: ["held"],
        missing: [not_found],
    }
    client.request.assert_called_once_with(
        "POST",
        "/api/v1/portfolio/bulk-delete/preflight/",
        json={"selection": {"mode": "explicit", "uids": ids}, "options": {}},
    )
    client.request.return_value = {"blockers": ["access denied"]}
    assert api.portfolios_delete_blockers(ids) == {uid: ["access denied"] for uid in ids}
    client.bulk_delete_portfolios.return_value = SimpleNamespace(
        deleted=[SimpleNamespace(uid=allowed)], failed=[]
    )
    assert api.delete_portfolios([allowed]).deleted == [allowed]
    client.bulk_delete_portfolios.assert_called_once_with([allowed])
    api.delete_portfolio(allowed)
    client.delete_portfolio.assert_called_once_with(UUID(allowed))


def test_account_preflight_scopes_selection_to_one_account(transactions):
    api, client = transactions
    first = uuid4()
    api.account_delete_preflight(first)
    client.request.assert_called_once_with(
        "POST",
        "/api/v1/account/bulk-delete/preflight/",
        json={"selection": {"mode": "explicit", "uids": [str(first)]}, "options": {}},
    )


def test_current_targets_follow_the_next_page_flag(transactions):
    api, client = transactions
    first, second = uuid4(), uuid4()
    client.portfolio_account_targets.side_effect = [
        SimpleNamespace(
            items=[SimpleNamespace(account_uid=uid)], page_info=SimpleNamespace(has_next_page=more)
        )
        for uid, more in [(first, True), (second, False)]
    ]
    assert api.current_target_account_uids("p") == [str(first), str(second)]
    assert client.portfolio_account_targets.call_args_list == [
        call("p", limit=500, offset=n) for n in (0, 500)
    ]


def test_retirement_keeps_missing_and_refused_portfolios_distinct(transactions):
    api, client = transactions
    ok, missing, held = ids = [str(uuid4()) for _ in range(3)]
    client.bulk_retire_portfolios.return_value = SimpleNamespace(
        retired=[SimpleNamespace(uid=ok)],
        failed=[
            SimpleNamespace(uid=missing, detail=f"Portfolio {missing} was not found."),
            SimpleNamespace(uid=held, detail="still in use"),
        ],
    )
    result = api.retire_portfolios(ids)
    client.bulk_retire_portfolios.assert_called_once_with(ids)
    assert list(result.retired) == [ok]
    assert result.missing == {missing}
    assert result.refused == {held: "still in use"}
