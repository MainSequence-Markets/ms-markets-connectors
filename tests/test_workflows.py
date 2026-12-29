import contextvars
from types import SimpleNamespace
from uuid import uuid4

import pytest

from ms_markets_connectors.agent_tools.schema import _confirm_delete
from ms_markets_connectors.operations.jobs import (
    configuration_command_args,
    configuration_uids_from_command_args,
)
from ms_markets_connectors.providers import Instrument, Provider
from ms_markets_connectors.services.bars import validate_configuration_scope
from ms_markets_connectors.services.execution import (
    PreTradeCheckError,
    order_identity,
    reconcile,
    verify_reservation,
)
from ms_markets_connectors.services.markets import all_together, batches
from ms_markets_connectors.services.registration import register_snapshot


class Report:
    def resolve(self, identifiers):
        return {key: Instrument(key, "native:" + key, unit="units") for key in identifiers}

    def snapshot(self, account_uid):
        return {"account_uid": account_uid, "positions": [{"identifier": "item", "quantity": 1}]}

    def fills(self, account_uid):
        yield {"account_uid": account_uid, "fill_id": "F1", "identifier": "item"}


def test_report_only_provider():
    report = Report()
    provider = Provider(catalog=report, accounts=report, history=report)
    assert provider.capabilities() == ("catalog", "accounts", "history")
    snapshot = provider.accounts.snapshot("one")
    assert snapshot["account_uid"] == "one"
    assert snapshot["positions"] == [{"identifier": "item", "quantity": 1}]
    assert provider.catalog.resolve(["item"])["item"].trading_identifier is None
    assert provider.execution is provider.prices is provider.portfolios is None
    seen = set()

    def insert(account, fill_id, row):
        if (account, fill_id) in seen:
            return False
        seen.add((account, fill_id))
        return True

    assert [provider.import_history("one", insert_once=insert) for _ in range(2)] == [1, 0]
    assert provider.import_history("two", insert_once=insert) == 1


def test_batching_and_caller_propagation():
    assert list(map(len, batches([*range(1001), 1, 2]))) == [500, 500, 1]
    with pytest.raises(ValueError):
        batches([1], 0)
    caller = contextvars.ContextVar("caller")
    caller.set("a")
    assert all_together(caller.get, caller.get) == ["a", "a"]


def test_job_arguments_and_operation_confirmations():
    first, second = str(uuid4()), str(uuid4())
    args = configuration_command_args(first, second)
    assert args == ["--configuration-uid", first, "--configuration-uid", second]
    assert configuration_uids_from_command_args(args) == (first, second)
    with pytest.raises(ValueError):
        _confirm_delete({"confirmation": "DELETE " + first}, second)
    _confirm_delete({"confirmation": "DELETE " + first}, first)
    with pytest.raises(ValueError):
        validate_configuration_scope(asset_source="account_holdings", asset_uids=[first])


def test_registration_denies_before_any_venue_or_store_call():
    def deny(*args):
        raise PermissionError

    with pytest.raises(PermissionError):
        register_snapshot(
            existing={},
            owner=object(),
            identifier="item",
            check_owner=deny,
            in_use=pytest.fail,
            conflict=pytest.fail,
            resolve=pytest.fail,
            account_values={},
            register=pytest.fail,
            upsert_empty=pytest.fail,
            observed_at=None,
        )


def test_identity_and_reservation():
    account = str(uuid4())
    uid = order_identity(account, "id")
    assert uid == order_identity(account, "id") != order_identity(str(uuid4()), "id")
    record = SimpleNamespace(client_order_id="id", order_uid=uid)
    with pytest.raises(PreTradeCheckError):
        verify_reservation(
            [record],
            "batch",
            [SimpleNamespace(client_order_id="id", uid=uid, order_manager_identifier="other")],
        )


def test_stale_broker_read_cannot_reverse_a_fill():
    record = SimpleNamespace(
        client_order_id="id",
        asset_identifier="asset",
        symbol="A",
        venue_symbol=None,
        side="buy",
        quantity=2,
        filled_quantity=1,
        terminal=False,
        order_type="market",
        time_in_force="day",
        broker_order_id="b",
    )
    remote = SimpleNamespace(id="b", qty="2.00", side="buy", symbol="A")
    assert (
        reconcile(record, record, remote, translate=lambda *_: SimpleNamespace(filled_quantity=0))
        is record
    )
    remote.qty = "3"
    with pytest.raises(PreTradeCheckError):
        reconcile(record, record, remote, translate=pytest.fail)


def test_markets_reservation_inserts_before_lookup_and_uses_one_set_filter(monkeypatch):
    from datetime import UTC, datetime
    from unittest.mock import Mock

    from msm.api.execution import Order, OrderManager

    from ms_markets_connectors.services.execution import MarketsOrderReservations

    now = datetime.now(UTC)
    uid = str(uuid4())
    create, read = Mock(), Mock(return_value=[])
    monkeypatch.setattr(OrderManager, "create", create)
    monkeypatch.setattr(Order, "filter", read)
    ledger = MarketsOrderReservations()
    ledger.claim_batch(batch_id="batch", account_uid=uid, when=now, metadata={})
    create.assert_called_once_with(
        unique_identifier="batch",
        target_account_uid=uid,
        target_time=now,
        order_received_time=now,
        status="submitting",
        metadata_json={},
    )
    assert ledger.reserved_orders("account", ["one", "two"]) == []
    read.assert_called_once_with(
        account_identifier="account", client_order_id__in=["one", "two"], limit=3
    )
