"""Set identity, idempotency and ambiguity on the Markets 6.6.3 wire contract."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from msm.api.accounts import AccountHoldingsSet, AccountHoldingsSnapshots

from ms_markets_connectors.providers.identity import Venue
from ms_markets_connectors.services.account_holdings import capture_account_holdings
from ms_markets_connectors.services.holdings import publish_flat, read_snapshot

AT = datetime(2026, 8, 24, 12, 0, 3, 123000, tzinfo=UTC)
EMPTY = {"holdings_set_uid": None, "holdings_date": None, "holdings": []}


@pytest.fixture
def peer(monkeypatch):
    header = AccountHoldingsSet(uid=uuid4(), account_uid=uuid4(), time_index=AT)
    api = SimpleNamespace(
        header=header,
        account=header.account_uid,
        create=Mock(return_value=header),
        find=Mock(return_value=[header]),
        get=Mock(return_value=EMPTY),
    )
    monkeypatch.setattr(AccountHoldingsSet, "create", api.create)
    monkeypatch.setattr(AccountHoldingsSet, "filter", api.find)
    monkeypatch.setattr(AccountHoldingsSnapshots, "get", api.get)
    return api


def test_latest_includes_flat_even_after_a_short(peer):
    earlier = peer.header.model_copy(update={"uid": uuid4(), "time_index": AT - timedelta(days=1)})
    peer.find.return_value = [peer.header, earlier]
    snapshot = read_snapshot(str(peer.account))
    assert snapshot.holdings == [] and snapshot.holdings_set_uid == peer.header.uid
    peer.find.assert_called_once_with(account_uid=peer.account, order_by="-time_index", limit=2)
    peer.get.assert_called_once_with(
        account_uid=peer.account, holdings_date=AT, include_asset_detail=True
    )


def test_never_observed_is_distinct_from_flat(peer):
    peer.find.return_value = []
    assert read_snapshot(peer.account) is None
    peer.get.assert_not_called()
    with pytest.raises(ValueError, match="aware"):
        publish_flat(peer.account, AT.replace(tzinfo=None))
    peer.create.assert_not_called()


@pytest.mark.parametrize("lost", [False, True])
def test_create_then_replay_by_exact_key(peer, lost):
    peer.find.side_effect = [[], [peer.header], [peer.header]]
    if lost:
        peer.create.side_effect = TimeoutError
    for _ in range(2):
        assert publish_flat(peer.account, AT) == peer.header.uid
    peer.create.assert_called_once_with(account_uid=peer.account, time_index=AT)
    assert all(c.kwargs["time_index"] == AT for c in peer.find.call_args_list)


@pytest.mark.parametrize("exc", [PermissionError, TimeoutError])
def test_failed_create_does_not_claim_success(peer, exc):
    peer.find.return_value = []
    peer.create.side_effect = exc
    with pytest.raises(exc):
        publish_flat(peer.account, AT)
    assert peer.find.call_count == (1 if exc is PermissionError else 2)


def test_refuse_nonempty_at_same_instant(peer):
    peer.get.return_value = {
        "holdings_set_uid": str(peer.header.uid),
        "holdings_date": AT.isoformat(),
        "holdings": [{"time_index": AT.isoformat(), "quantity": "1"}],
    }
    assert read_snapshot(peer.account, AT).holdings[0]["quantity"] == "1"
    with pytest.raises(ValueError, match="Conflicting"):
        publish_flat(peer.account, AT)
    peer.create.assert_not_called()


@pytest.mark.parametrize("field", ["uid", "account_uid", "time_index"])
def test_verify_receipt_after_creation(peer, field):
    peer.find.side_effect = [[], [peer.header]]
    peer.create.return_value = peer.header.model_copy(
        update={field: AT + timedelta(seconds=1) if field == "time_index" else uuid4()}
    )
    with pytest.raises(ValueError, match="receipt"):
        publish_flat(peer.account, AT)


def test_conflicting_or_unavailable_is_never_flat(peer):
    for response in [
        None,
        dict(EMPTY, holdings_set_uid=str(uuid4()), holdings_date=AT.isoformat()),
    ]:
        peer.get.return_value = response
        with pytest.raises(ValueError):
            publish_flat(peer.account, AT)
    peer.get.return_value = EMPTY
    for headers in [
        [peer.header, peer.header],
        [peer.header.model_copy(update={"source_storage_table_uid": uuid4()})],
        [peer.header.model_copy(update={"account_uid": uuid4()})],
        [peer.header.model_copy(update={"time_index": AT + timedelta(milliseconds=1)})],
    ]:
        peer.find.return_value = headers
        with pytest.raises(ValueError):
            publish_flat(peer.account, AT)
    peer.create.assert_not_called()


def test_shared_capture_only_publishes_flat_when_provider_opts_in(peer):
    account = SimpleNamespace(id="fixture", cash="0", equity="12")
    register = Mock()
    args = {
        "venue": Venue("demo", "Demo"),
        "registration": {"demo_account_id": "fixture"},
        "snapshot_time": AT,
        "read_account": Mock(return_value=SimpleNamespace(account=account, positions=[])),
        "build_registered_account_client": Mock(),
        "get_account_registration": Mock(),
        "account_runtime_models": Mock(),
        "start_markets_engine": Mock(),
        "provider_resolve_account_registration_holdings": Mock(
            return_value=SimpleNamespace(positions=[])
        ),
        "provider_register_account_holdings": register,
    }
    assert capture_account_holdings(peer.account, **args).holdings_set_uid is None
    peer.find.assert_not_called()
    peer.find.side_effect = [[], [peer.header]]
    result = capture_account_holdings(peer.account, publish_flat=publish_flat, **args)
    assert result.holdings_set_uid == str(peer.header.uid)
    assert result.holdings_rows == 0 and result.equity == 12
    register.assert_not_called()
    with pytest.raises(ValueError):
        capture_account_holdings(peer.account, publish_flat=lambda *_: None, **args)
    account.id = "different"
    with pytest.raises(ValueError, match="different"):
        capture_account_holdings(peer.account, publish_flat=publish_flat, **args)
    peer.create.assert_called_once()


@pytest.mark.parametrize("bad", [None, "", "garbage", "NaN", "Infinity"])
def test_missing_or_invalid_amounts_never_close_positions(bad):
    from ms_markets_connectors.services.holdings import validate_report

    for cash, positions in [(bad, []), ("0", [SimpleNamespace(qty=bad)])]:
        with pytest.raises(ValueError, match="amount"):
            validate_report(
                SimpleNamespace(account=SimpleNamespace(cash=cash), positions=positions)
            )


def test_empty_registration_publishes_only_for_the_verified_account(peer):
    from ms_markets_connectors.services.registration import register_snapshot

    account = SimpleNamespace(uid=peer.account, unique_identifier="account")
    write = Mock(return_value=peer.header.uid)
    params = {
        "existing": None,
        "owner": None,
        "identifier": "account",
        "check_owner": pytest.fail,
        "in_use": pytest.fail,
        "conflict": pytest.fail,
        "account_values": {"unique_identifier": "account"},
        "resolve": lambda: SimpleNamespace(positions=[]),
        "register": pytest.fail,
        "upsert_empty": Mock(return_value=account),
        "observed_at": AT,
    }
    register_snapshot(**params)
    write.assert_not_called()
    register_snapshot(**params, publish_flat=write)
    write.assert_called_once_with(peer.account, AT)
    account.unique_identifier = "another"
    with pytest.raises(ValueError, match="registered account"):
        register_snapshot(**params, publish_flat=write)
    write.assert_called_once()


def test_zero_rows_latest_keeps_history_and_rejects_unavailable_account(peer, monkeypatch):
    from ms_markets_connectors.services.account_holdings import _rows_of_sets, list_account_holdings

    earlier = peer.header.model_copy(update={"uid": uuid4(), "time_index": AT - timedelta(days=1)})

    def sets(account_uid, *, as_of, limit=None):
        assert account_uid == peer.account
        return [s for s in (peer.header, earlier) if as_of is None or s.time_index <= as_of][:limit]

    def read(*, account_uid, holdings_dates, limit):
        assert account_uid == str(peer.account)
        if earlier.time_index not in holdings_dates:
            return []
        return [
            {
                "holdings_set_uid": str(earlier.uid),
                "holdings": [
                    {
                        "asset_identifier": "a",
                        "quantity": "1",
                        "direction": -1,
                        "time_index": earlier.time_index,
                    }
                ],
            }
        ]

    fetch = Mock(side_effect=read)
    monkeypatch.setattr(AccountHoldingsSnapshots, "get_many", fetch)
    lookup = Mock(return_value={})
    params = {
        "holdings_sets": sets,
        "rows_of_sets": _rows_of_sets,
        "assets_by_unique_identifiers": lookup,
        "account_runtime_models": Mock(),
        "start_markets_engine": Mock(),
    }
    assert list_account_holdings(peer.account, latest_only=True, **params) == ([], 0)
    lookup.assert_not_called()
    fetch.assert_called_once_with(account_uid=str(peer.account), holdings_dates=[AT], limit=1)
    rows, total = list_account_holdings(
        peer.account, as_of=earlier.time_index, latest_only=True, **params
    )
    assert total == 1 and rows[0]["direction"] == -1
    assert list_account_holdings(peer.account, **params) == (rows, 1)
    external = peer.header.model_copy(update={"source_storage_table_uid": uuid4()})
    with pytest.raises(ValueError, match="external"):
        _rows_of_sets(peer.account, [external])
    fetch.side_effect = None
    fetch.return_value = None
    with pytest.raises(ValueError, match="unavailable"):
        list_account_holdings(peer.account, latest_only=True, **params)
