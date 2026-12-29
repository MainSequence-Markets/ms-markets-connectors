"""Contracts at the Markets series boundary, independent of provider storage."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import call, patch

import pandas as pd
import pytest
from msm_portfolios import recipes

from ms_markets_connectors.services import series
from ms_markets_connectors.services.performance import (
    PortfolioValueObservation,
    calculate_portfolio_performance,
)
from ms_markets_connectors.services.weights import ProvidedWeightsError, normalize_observations

AT = datetime(2026, 1, 1, 15, tzinfo=UTC)
LATER = "2026-01-01T11:00:00-05:00"


def test_observations_are_ordered_by_instant_without_rescaling_positions():
    weights = normalize_observations(
        [
            {"observed_at": LATER, "weights": {"one": 0.5, "two": 0}},
            {"observed_at": AT.isoformat(), "weights": {"one": -0.25}},
        ]
    )
    assert list(weights.items()) == [
        (AT, {"one": -0.25}),
        (AT + timedelta(hours=1), {"one": 0.5, "two": 0}),
    ]
    assert all(t.tzinfo == UTC for t in weights)


@pytest.mark.parametrize(
    "observations",
    [
        [],
        [{"observed_at": AT.replace(tzinfo=None), "weights": {"item": 1}}],
        [{"observed_at": AT, "weights": {"item": float("nan")}}],
        [{"observed_at": AT, "weights": {"item": True}}],
        [{"observed_at": AT, "weights": {" ": 0.5}}],
        [{"observed_at": t, "weights": {"item": 1}} for t in (AT, "2026-01-01T10:00:00-05:00")],
    ],
)
def test_bad_observations_return_a_public_error(observations):
    with pytest.raises(ProvidedWeightsError) as exc:
        normalize_observations(observations)
    assert exc.value.code == ("invalid_observation" if observations else "empty_observations")
    assert exc.value.status_code == 422
    assert "item" not in str(exc.value)


def test_weights_batching_preserves_zero_and_omits_missing_values():
    ids = [str(i) for i in range(501)]
    frame = pd.DataFrame(
        {
            "time_index": [AT] * 3,
            "portfolio_identifier": ["0"] * 3,
            "asset_identifier": ["zero", "missing", "long"],
            "weight": [0, float("nan"), 0.6],
        }
    ).set_index(["time_index", "portfolio_identifier", "asset_identifier"])
    with patch.object(
        recipes, "weights_as_of", autospec=True, side_effect=[frame, pd.DataFrame()]
    ) as read:
        result = series.portfolio_weights_as_of(ids, at=AT)
    assert read.call_args_list == [call(ids[:500], at=AT), call(ids[500:], at=AT)]
    assert result == {"0": {"zero": 0, "long": 0.6}}


def test_signal_bounds_preserve_unpublished_signals_across_batches():
    ids = [str(i) for i in range(501)]
    history = SimpleNamespace(bounds={"0": SimpleNamespace(first_time=AT, last_time=AT)})
    with patch.object(
        recipes, "signal_history", autospec=True, side_effect=[history, SimpleNamespace(bounds={})]
    ) as read:
        bounds = series.signal_bounds(ids)
    assert read.call_args_list == [call(ids[:500]), call(ids[500:])]
    assert list(bounds) == ids
    assert bounds["0"].first_observation_at == AT
    assert bounds["500"].first_observation_at is None


def test_private_series_cleanup_keeps_table_order_in_every_batch():
    ids = [str(i) for i in range(501)]
    with patch.object(recipes, "delete_private_series", autospec=True) as delete:
        series.delete_private_series(tables=["events", "state"], portfolio_identifiers=ids)
    assert delete.call_args_list == [
        call(["events", "state"], portfolios=part) for part in (ids[:500], ids[500:])
    ]


def test_portfolio_history_maps_returns_and_missing_data():
    values = pd.DataFrame(
        [
            {
                "time_index": AT,
                "portfolio_identifier": "p",
                "close": 1.1,
                "return": 0.1,
                "calculated_close": float("nan"),
                "close_time": pd.NaT,
            }
        ]
    ).set_index(["time_index", "portfolio_identifier"])
    with patch.object(
        recipes,
        "portfolio_history",
        autospec=True,
        return_value=SimpleNamespace(count=9, values=values),
    ) as read:
        page = series.portfolio_values("p", limit=1)
    read.assert_called_once_with("p", limit=1)
    assert page.total_count == 9
    assert page.rows == [
        {
            "time_index": AT,
            "close": 1.1,
            "period_return": 0.1,
            "calculated_close": None,
            "close_time": None,
        }
    ]


def test_performance_compounds_prices_and_scales_risk_by_the_supplied_calendar():
    data = tuple(
        PortfolioValueObservation(AT + timedelta(days=i), price, None, price, None)
        for i, price in enumerate([100, 110, 99])
    )
    points, stats = calculate_portfolio_performance(250, data)
    assert stats.return_observation_count == 2
    assert stats.total_return == pytest.approx(-0.01)
    assert stats.max_drawdown == pytest.approx(-0.1)
    assert stats.positive_period_ratio == 0.5
    assert stats.best_period_return == pytest.approx(0.1)
    assert stats.worst_period_return == pytest.approx(-0.1)
    assert stats.annualized_volatility == pytest.approx((0.02 * 250) ** 0.5)
    assert stats.sharpe_ratio == pytest.approx(0)
    assert points[-1].cumulative_return == pytest.approx(-0.01)
    assert points[-1].drawdown == pytest.approx(-0.1)


def test_end_signals_ignores_absent_metadata_but_reports_protected_rows():
    missing = {"signal_uid": "unused", "detail": "No SignalMetadata row has signal_uid 'unused'."}
    answer = {"ended": [{"signal_uid": "old"}], "failed": [missing]}
    with patch.object(recipes, "end_signals", autospec=True, return_value=answer) as end:
        assert list(series.end_signals(["old", "unused"])) == ["old"]
        end.assert_called_once_with(["old", "unused"])
        answer["failed"].append({"signal_uid": "live", "detail": "still referenced"})
        with pytest.raises(series.SignalsNotEnded) as exc:
            series.end_signals(["old", "unused", "live"])
        assert exc.value.refused == {"live": "still referenced"}


def test_single_run_forwards_only_declared_outputs_and_reports_unwritten_weights():
    run = SimpleNamespace(
        portfolio=SimpleNamespace(uid="uid", unique_identifier="p"),
        values=SimpleNamespace(written=3),
        weights=None,
        first_rebalance=False,
    )
    with patch.object(recipes, "run_portfolio", autospec=True, return_value=run) as execute:
        result = series.run_portfolio(
            "config",
            unique_identifier="p",
            calendar_uid="calendar",
            portfolio_description="label",
            rebalance_output_table="state",
            event_ledger_output_table="events",
        )
    args, kwargs = execute.call_args
    assert args == ("config",)
    assert (
        kwargs["rebalance_output_table"] == "state"
        and kwargs["event_ledger_output_table"] == "events"
    )
    assert kwargs["portfolio_description"] == "label" and "namespace" not in kwargs
    assert result.portfolio_uid == "uid" and not result.first_rebalance
    assert result.written == {"weights": 0, "values": 3}


def test_duplicate_hashes_use_separate_runs_without_losing_identity_or_failure_order():
    entries = [
        series.PortfolioRunEntry(key, name, "cal-" + name)
        for key, name in [("same", "first"), ("same", "second"), ("other", "third")]
    ]
    failure = ValueError("rejected")

    def execute(configs, *, portfolio_resolver, **tables):
        assert tables == {"rebalance_output_table": "state", "event_ledger_output_table": "events"}
        rows = [
            portfolio_resolver.get_or_create_from_configuration_hash(
                portfolio_configuration_hash=key
            )
            for key in configs
        ]
        assert all(row.calendar_uid == "cal-" + row.unique_identifier for row in rows)
        ran = [
            SimpleNamespace(
                portfolio=row, weights=SimpleNamespace(written=2), values=None, first_rebalance=True
            )
            for row in reversed(rows)
            if row.unique_identifier != "third"
        ]
        failed = [
            SimpleNamespace(position=i, error=failure)
            for i, row in enumerate(rows)
            if row.unique_identifier == "third"
        ]
        return SimpleNamespace(ran=ran, failed=failed)

    with (
        patch(
            "msm_portfolios.time_index.portfolio_identity.compute_portfolio_configuration_hash",
            side_effect=str,
        ),
        patch(
            "msm.api.portfolios.Portfolio.upsert",
            side_effect=lambda **kw: SimpleNamespace(uid=kw["unique_identifier"], **kw),
        ),
        patch.object(recipes, "run_portfolios", autospec=True, side_effect=execute) as run,
    ):
        a, b, c = series.run_portfolios(
            entries, rebalance_output_table="state", event_ledger_output_table="events"
        )
    assert [args[0] for args, _ in run.call_args_list] == [["same", "other"], ["same"]]
    assert (a.portfolio_uid, b.portfolio_uid, c) == ("first", "second", failure)
    assert a.first_rebalance and a.written == {"weights": 2, "values": 0}
