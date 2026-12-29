"""Shared invariants at the boundaries between provider adapters and workflows."""

import datetime as dt
import uuid
from types import SimpleNamespace as Row
from unittest.mock import Mock, call

import pytest
from sqlalchemy import Boolean, String, Uuid, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from ms_markets_connectors.providers.identity import Venue
from ms_markets_connectors.services.accounts import resolve_unknown_positions, update_registration
from ms_markets_connectors.services.configuration_queries import ConfigurationQuery
from ms_markets_connectors.services.execution import PreTradeCheckError
from ms_markets_connectors.services.order_batches import (
    SubmissionPlan,
    cancellation_outcome,
    cash_buying_power_check,
)
from ms_markets_connectors.services.order_rows import StoredOrder
from ms_markets_connectors.services.price_sources import require_priced_assets, resolve_bars_tables
from ms_markets_connectors.services.weights import ProvidedWeightsError

VENUE = Venue("demo", "Demo")


def test_scoped_paging_counts_dispatch_and_uid_lookup_share_the_same_boundary(monkeypatch):
    class Base(DeclarativeBase):
        pass

    class Config(Base):
        __tablename__ = "config"
        uid: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
        name: Mapped[str] = mapped_column(String)
        feed: Mapped[str] = mapped_column(String)
        enabled: Mapped[bool] = mapped_column(Boolean, default=True)
        scheduled: Mapped[bool] = mapped_column(Boolean, default=True)
        updated_at: Mapped[str] = mapped_column(String, default="today")
        frequency_id: Mapped[str] = mapped_column(String, default="daily")
        description: Mapped[str] = mapped_column(String, default="")
        key: Mapped[str] = mapped_column(String, default="test")

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    ids = [uuid.uuid4() for _ in range(3)]
    with engine.begin() as conn:
        conn.execute(
            Config.__table__.insert(),
            [
                {"uid": uid, "feed": feed, "name": name}
                for uid, feed, name in zip(
                    ids, ["A", "B", "A"], ["Beta", "Alpha", "Delta"], strict=True
                )
            ],
        )

        def read(self, statement):
            return [dict(row) for row in conn.execute(statement).mappings()]

        monkeypatch.setattr(ConfigurationQuery, "_read", read)
        query = ConfigurationQuery(
            table=Config,
            model=Row(model_validate=lambda data: Row(**data)),
            context=None,
            scope=(Config.feed == "A",),
        )
        page = {"limit": 1, "offset": 0, "search": None, "account_uids": None, "uids": None}
        bars = {
            "enabled": None,
            "scheduled": None,
            "asset_source": None,
            "portfolio_owned": None,
            "ordering": "name",
        }
        rows, count = query.bars(**page, **bars)
        assert count == 2 and rows[0].name == "Beta"
        assert query.scheduled_bars() == [ids[0], ids[2]]
        assert [row.uid for row in query.scheduled_portfolios()] == [ids[0], ids[2]]
        assert set(query.by_uids(ids)) == {str(ids[0]), str(ids[2])}
        assert query.signals(**{**page, "offset": 4}) == ([], 2)
        assert query.portfolios(
            **{**page, "account_uids": []},
            signal_definition_uid=None,
            key=None,
            definitions=Config,
            ordering="name",
        ) == ([], 0)
        with pytest.raises(ValueError, match="ordering"):
            query.bars(**page, **{**bars, "ordering": "invalid"})


def test_table_resolution_deduplicates_names_and_isolates_bad_profiles(monkeypatch):
    from metatables import TimeIndexMetaTable

    table = Row(physical_table_name="prices")

    def storage(frequency, feed, adjustment):
        if frequency == "bad":
            raise ValueError("invalid frequency")
        return Row(__table__=Row(name=feed))

    lookup = Mock(
        return_value=[table, Row(physical_table_name="dup"), Row(physical_table_name="dup")]
    )
    monkeypatch.setattr(TimeIndexMetaTable, "filter_by_body", lookup)
    good = ("daily", "prices", "raw")
    duplicate = ("daily", "dup", "raw")
    bad = ("bad", "missing", "raw")
    answers = resolve_bars_tables([good, good, bad, duplicate], storage_for=storage, venue=VENUE)
    lookup.assert_called_once_with(physical_table_name__in=["dup", "prices"], limit=4)
    assert answers[good] is table
    assert isinstance(answers[duplicate], RuntimeError)
    assert isinstance(answers[bad], ValueError)


def test_price_eligibility_does_not_depend_on_tradability():
    read = Mock(return_value={"A": {"tradable": False}})
    assert require_priced_assets(
        ["A", "A"], venue=VENUE, details_by_identifier=read, parse_identifier=str
    ) == ["A"]
    read.assert_called_once_with(["A"])
    read.return_value = {"A": {"asset_class": "index"}}
    with pytest.raises(ProvidedWeightsError) as error:
        require_priced_assets(
            ["A"],
            venue=VENUE,
            details_by_identifier=read,
            parse_identifier=str,
            reference_types=("index",),
        )
    assert error.value.code == "unsupported_instrument"


def test_positions_resolve_unknowns_once_without_dropping_duplicate_holdings():
    positions = [Row(symbol="A"), Row(symbol="A")]
    record = Row(demo_asset_id="1")
    read = Mock(return_value={"A": record})
    validate = Mock()
    ids, new = resolve_unknown_positions(
        positions,
        venue=VENUE,
        lookup_key=lambda p: p.symbol,
        read=read,
        validate=validate,
        identifier=lambda key: f"DEMO::{key}",
    )
    read.assert_called_once_with(["A"])
    assert new == [record] and ids == {id(p): "DEMO::1" for p in positions}
    assert validate.call_count == 2


def test_key_rotation_receives_only_provider_context_and_the_verified_registration():
    current = {"name": "Test"}
    registration = Mock(side_effect=[current, {"name": "updated"}])
    rotate = Mock()
    result = update_registration(
        "id",
        account_name=None,
        account_is_active=None,
        venue=VENUE,
        registration=registration,
        start=lambda: Row(context="local"),
        details=object,
        listing_values=Mock(),
        rotate=rotate,
    )
    rotate.assert_called_once_with("local", current)
    assert result == {"name": "updated"}


def test_preflight_considers_sales_and_reports_unpriced_buys():
    records = [StoredOrder("b", "D", "D", "buy", 5), StoredOrder("s", "E", "E", "sell", 3)]
    reader = Mock(return_value={"D": 4, "E": 5})
    deps = Row(price_reader=reader)

    def check():
        return cash_buying_power_check(deps, Row(cash=5), records, venue=VENUE, tolerance=0.01)

    assert check() == ([], [])
    reader.return_value = {"D": 4}
    assert check()[0][0].code == "insufficient_buying_power"
    reader.return_value = {}
    assert "no latest trade price" in check()[1][0]


def test_invalid_reservations_cannot_send_any_leg_and_reconciled_orders_are_not_resent():
    buy = StoredOrder("b", "D", "D", "buy", 1, order_uid="1")
    sell = StoredOrder("s", "E", "E", "sell", 1, order_uid="2")
    old = StoredOrder("existing", "F", "F", "buy", 2, order_uid="3")
    records = [buy, old, sell]
    plan = SubmissionPlan(records, {"existing": old}, [buy, sell], [], [], dt.datetime.now(dt.UTC))
    events = Mock()
    events.place.side_effect = lambda group: group
    events.wait.side_effect = lambda group: group
    reserved = Mock(return_value=[])

    def run():
        return plan.ordered_results(
            batch_id="B",
            submitting=True,
            reservations=reserved,
            place_group=events.place,
            wait_for_sells=events.wait,
        )

    with pytest.raises(PreTradeCheckError):
        run()
    assert not events.mock_calls
    reserved.return_value = [
        Row(client_order_id=r.client_order_id, uid=r.order_uid, order_manager_identifier="B")
        for r in records
    ]
    assert run() == records
    assert events.mock_calls == [call.place([sell]), call.wait([sell]), call.place([buy])]


def test_cancellation_filters_closed_and_unsubmitted_legs():
    records = [
        Row(terminal=False, broker_order_id="open"),
        Row(terminal=True, broker_order_id="closed"),
        Row(terminal=False, broker_order_id=None),
    ]
    cancel = Mock(return_value=["refused"])
    refresh = Mock()
    assert cancellation_outcome(records, cancel_group=cancel, refresh=refresh) == (
        records,
        ["refused"],
        None,
    )
    cancel.assert_called_once_with(records[:1])
    refresh.assert_not_called()
