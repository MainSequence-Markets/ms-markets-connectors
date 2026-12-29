"""Independent provider examples exercise the shared workflows without either broker SDK."""

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, call

import pandas as pd
import pytest
from msm.api.assets import Asset, AssetCalendar, AssetSnapshots, AssetType
from msm.api.calendars import Calendar

from ms_markets_connectors.operations import asset_calendars
from ms_markets_connectors.providers.identity import Venue
from ms_markets_connectors.services import asset_registration, calendars, ingestion
from ms_markets_connectors.services.positions import build_account_holdings_rows
from ms_markets_connectors.services.rebalance_schedule import first_trade_at
from ms_markets_connectors.services.sizing import (
    AssetTerms,
    Exposure,
    FundAllocationError,
    size_targets,
)

VENUE = Venue("example", "Example")
START = dt.datetime(2026, 3, 10, 10, tzinfo=dt.UTC)


@pytest.mark.parametrize("execute", [False, True])
def test_calendar_plan_reads_every_page_and_links_only_owned_unlinked_assets(monkeypatch, execute):
    monkeypatch.setattr(asset_calendars, "_UNLINKED_PAGE", 2)
    items = [SimpleNamespace(unique_identifier=name) for name in ("X", "OTHER", "Y")]
    pages = Mock(side_effect=lambda *, limit, offset: items[offset : offset + limit])
    link = Mock(return_value=SimpleNamespace(linked=["X"], kept=["Y"], unknown=[]))
    monkeypatch.setattr(AssetCalendar, "unlinked_assets", pages)
    monkeypatch.setattr(AssetCalendar, "link_many", link)
    ensured = []
    result = asset_calendars.link_asset_calendars(
        execute=execute,
        load_calendars=lambda: {"OPEN": ["Y", "X", "Z"], "CLOSED": ["Z"]},
        unlinked_identifiers=asset_calendars._unlinked_identifiers,
        ensure_trading_calendars_stored=ensured.extend,
    )
    assert pages.call_args_list == [call(limit=2, offset=0), call(limit=2, offset=2)]
    assert result["calendars"]["CLOSED"]["unlinked"] == 0
    assert result["calendars"]["OPEN"]["unlinked"] == 2
    if execute:
        link.assert_called_once_with(["X", "Y"], calendar_identifier="OPEN", relink=False)
        assert ensured == ["OPEN"]
        assert result["calendars"]["OPEN"]["kept"] == 1
    else:
        link.assert_not_called()
        assert ensured == []


def test_calendar_cache_loads_unseen_keys_once_and_only_creates_missing(monkeypatch):
    known = SimpleNamespace(unique_identifier="OPEN")
    existing = Mock(return_value=[known])
    monkeypatch.setattr(Calendar, "filter", existing)
    create = Mock(return_value=SimpleNamespace(unique_identifier="NEW"))
    cache = {}
    for keys in (["OPEN", "NEW", "OPEN"], ["NEW", "OPEN"]):
        rows = calendars.ensure_trading_calendars_stored(
            keys, stored_calendars=cache, create_calendar=create
        )
        assert rows["OPEN"] is known and rows["NEW"] is create.return_value
    existing.assert_called_once_with(unique_identifier__in=["OPEN", "NEW"], limit=2)
    create.assert_called_once_with("NEW")


@pytest.mark.parametrize("complete", [True, False])
def test_registration_bounds_writes_and_blocks_partial_identity_responses(monkeypatch, complete):
    records = [SimpleNamespace(symbol=str(i)) for i in range(504)]
    types = Mock()
    rows = Mock(
        return_value=[
            SimpleNamespace(unique_identifier=r.symbol, uid=r.symbol)
            for r in (records if complete else records[:-1])
        ]
    )
    publish = Mock()
    details = Mock()
    enrich = Mock()
    monkeypatch.setattr(AssetType, "upsert_many", types)
    monkeypatch.setattr(Asset, "upsert_many", rows)
    monkeypatch.setattr(AssetSnapshots, "publish", publish)

    def register():
        return asset_registration.register_batch(
            records,
            venue=VENUE,
            identifier=lambda r: r.symbol,
            asset_type=lambda r: {"asset_type": "equity"},
            ensure_calendars=Mock(),
            calendar=lambda r: "OPEN",
            details=details,
            enrichment=enrich,
            snapshot=lambda r, time_index: (r.symbol, time_index),
        )

    if complete:
        assert len(register()) == len(records)
        details.assert_called_once()
        enrich.assert_called_once()
        publish.assert_called_once()
        payload = publish.call_args.args[0]
        assert len(payload) == len(records)
        assert len({stamp for _, stamp in payload}) == 1
    else:
        with pytest.raises(RuntimeError, match="503"):
            register()
        details.assert_not_called()
        enrich.assert_not_called()
        publish.assert_not_called()
    rows.assert_called_once()
    types.assert_called_once_with([{"asset_type": "equity"}])


def test_sizing_uses_venue_lots_and_excludes_settlement_before_looking_up_prices():
    target = Exposure("portfolio", "p", "strategy", 1)
    args = {
        "equity": 237.0,
        "weights": {"strategy": {"ABC": -1.0, "SETTLE": 1.0, "OLD": 0}},
        "assets": {"ABC": AssetTerms("a", 10, False, Decimal("0.5"), Decimal(10))},
        "venue": VENUE,
    }
    result = size_targets([target], cash_identifier="SETTLE", **args)
    assert result[0]["positions"] == [{"asset_uid": "a", "quantity": 2.0, "direction": -1}]
    with pytest.raises(FundAllocationError, match="Example"):
        size_targets([target], cash_identifier=None, **args)


def test_native_identity_and_negative_cash_are_distinct():
    position = SimpleNamespace(qty="2", asset_id="native-id", side="short")
    rows, missing = build_account_holdings_rows(
        positions=[position],
        cash="-4.2",
        currency_identifier="EUR",
        resolve_asset=lambda p: "instrument",
        asset_id_field=VENUE.asset_id_field,
    )
    assert not missing
    assert rows[0]["extra_details"]["example_asset_id"] == "native-id"
    assert rows[0]["direction"] == -1
    assert (rows[1]["asset_identifier"], rows[1]["quantity"], rows[1]["direction"]) == (
        "EUR",
        Decimal("4.2"),
        -1,
    )


def test_session_generator_survives_event_and_close_resolution():
    session = SimpleNamespace(opens_at=START, closes_at=START + dt.timedelta(hours=6))
    policy = SimpleNamespace(
        strategy="calendar_event_signal",
        rebalance_event="market_open",
        rebalance_cadence="every_session",
        event_offset_seconds=0,
    )
    assert first_trade_at(iter([session]), starts_at=START, rebalance=policy) == session.closes_at


def test_frequency_aliases_and_utc_cutoff():
    assert [
        ingestion.normalize_frequency_id(alias, venue=VENUE, supported=["1d", "1h", "15m"])
        for alias in ("1day", "1hour", "15min")
    ] == ["1d", "1h", "15m"]
    assert ingestion.current_period_start(
        START.replace(minute=17, second=45), "5m"
    ) == START.replace(minute=15)
    with pytest.raises(ValueError, match="Example"):
        ingestion.normalize_frequency_id("1hour", venue=VENUE, supported=["1d"])


def test_ingestion_groups_by_physical_progress_and_never_fetches_an_open_period():
    end = START + dt.timedelta(days=2)
    later = START + dt.timedelta(days=1)
    node = SimpleNamespace(
        frequency_id="1d",
        feed="feed",
        adjustment="raw",
        _resolve_asset_bindings=lambda: [SimpleNamespace(unique_identifier=s) for s in "ABCDE"],
        _get_historical_client=lambda: object(),
        get_offset_start=lambda: START,
        get_asset_update_range_map_great_or_equal=lambda: {
            "D": {"start_date": later},
            "E": {"start_date": end},
        },
    )
    calls = []

    def fetch(**kw):
        calls.append((kw["symbol_batch"], kw["start"], kw["end"]))
        return pd.DataFrame({"n": [len(calls)]}, index=[START])

    frame = ingestion.ingest(
        node,
        cutoff=lambda *args: end,
        symbol=lambda b: b.unique_identifier,
        fetch=fetch,
        normalize=lambda frame, **kwargs: frame,
        batch_size=2,
    )
    assert calls == [(["A", "B"], START, end), (["C"], START, end), (["D"], later, end)]
    assert frame["n"].tolist() == [3]
