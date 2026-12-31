from datetime import UTC, datetime
from decimal import Decimal
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from msm.api.accounts import AccountHoldingsSnapshots, AccountRegistrationPosition

from ms_markets_connectors.services import publication
from ms_markets_connectors.services.instrument_resolver import InstrumentResolver
from ms_markets_connectors.services.sync_context import SyncContext, current_sync


def test_request_context_and_concurrent_lookup():
    with SyncContext().activate() as ctx:
        start = Barrier(2)
        read = Mock(return_value=4)

        def query():
            start.wait(timeout=3)
            assert current_sync() is ctx
            return ctx.once("calendar", read)

        assert ctx.parallel(query, query) == [4, 4]
        read.assert_called_once()
        with pytest.raises(ValueError):
            ctx.once("uid", Mock(side_effect=ValueError))
        assert ctx.once("uid", lambda: 5) == 5
        assert ctx.metrics()["counts"] == {"lookup_reuse": 1}
    assert current_sync() is None
    with pytest.raises(TimeoutError):
        SyncContext(timeout=0).parallel(read)
    read.assert_called_once()


def test_cache_versions_expiry_eviction_and_invalidation():
    time = [0]
    cache = InstrumentResolver(capacity=2, ttl=10, clock=lambda: time[0])
    read = Mock(side_effect=lambda keys: {k: uuid4() for k in keys})

    def go(v, **kwargs):
        return cache.resolve(v, load_verified=read, **kwargs)

    first = go({"A": 1, "B": 2})
    assert go({"B": 2, "A": 1}) == first
    assert go({"B": 3, "A": 1})["A"] == first["A"]
    read.assert_called_with(["B"])
    time[0] = 10
    second = go({"A": 1})
    assert second != {"A": first["A"]}
    go({"C": 1, "D": 1})
    assert go({"A": 1}) != second
    with pytest.raises(ValueError):
        go({"A": 1}, check_cached=Mock(side_effect=ValueError))
    go({"A": 1})
    assert read.call_count == 6
    with pytest.raises(ValueError):
        cache.resolve({"A": 1, "B": 1}, load_verified=lambda _: {})
    assert set(cache._cache) == {"D"} and not cache._locks


def test_coordinated_concurrent_registration():
    cache = InstrumentResolver()
    fetch = Mock(side_effect=lambda keys: {k: uuid4() for k in keys})
    start = Barrier(2)

    def resolve():
        start.wait(timeout=3)
        return cache.resolve({"A": 1, "B": 1}, load_verified=fetch)

    with SyncContext().activate() as ctx:
        a, b = ctx.parallel(resolve, resolve)
        assert a == b
        fetch.assert_called_once()
        assert ctx.metrics()["counts"] == {"instrument_hits": 2, "instrument_misses": 2}


def test_publish_verified(monkeypatch):
    account = SimpleNamespace(
        uid=uuid4(), unique_identifier="sample", account_name="sample", is_paper=True
    )
    asset, header = uuid4(), uuid4()
    at = datetime.now(UTC)
    row = {
        "time_index": at,
        "asset": {"uid": asset},
        "quantity": "2",
        "direction": -1,
        "asset_identifier": "A",
    }
    tx = Mock()
    receipt = SimpleNamespace(
        account=account, asset_uids={"A": asset}, holdings_date=at, holdings_set_uid=header
    )
    tx.register_account.return_value = receipt
    direct = Mock(return_value={"holdings_date": at, "holdings_set_uid": header, "holdings": [row]})
    monkeypatch.setattr(AccountHoldingsSnapshots, "get", direct)
    recovery = Mock(return_value=SimpleNamespace(holdings_set_uid=header, holdings=[row]))
    monkeypatch.setattr(publication, "read_snapshot", recovery)

    def publish(fresh=True):
        return publication.HoldingsPublisher(tx).publish(
            account=account,
            at=at,
            asset_uids={"A": asset},
            positions=[
                AccountRegistrationPosition(asset_identifier="A", quantity=Decimal(2), direction=-1)
            ],
            fresh=fresh,
        )

    assert publish() == header
    assert tx.register_account.call_args.args[0]["overwrite"] is False
    recovery.assert_not_called()
    direct.assert_called_once()
    assert publish(False) == header
    tx.register_account.assert_called_once()
    row["direction"] = 1
    with pytest.raises(ValueError):
        publish()
    row["direction"] = -1
    tx.register_account.side_effect = TimeoutError
    assert publish() == header
    tx.register_account.side_effect = PermissionError
    with pytest.raises(PermissionError):
        publish()
