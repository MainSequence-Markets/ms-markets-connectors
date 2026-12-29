from __future__ import annotations

import datetime as dt
import uuid
from unittest.mock import patch

import pytest
from adapter import provider

configurations = provider.module("portfolios.configurations")
execution = provider.module("portfolios.execution")
PortfolioConfiguration = provider.symbol(
    "portfolios.configurations", "{title}PortfolioConfiguration"
)
normalize_rebalance_strategy = provider.module(
    "portfolios.configurations"
).normalize_rebalance_strategy
update_portfolio_configuration = provider.module(
    "portfolios.configurations"
).update_portfolio_configuration
PortfolioPreflight = provider.module("portfolios.execution").PortfolioPreflight
preflight_portfolio_configuration = provider.module(
    "portfolios.execution"
).preflight_portfolio_configuration

CONFIGURATION_UID = uuid.UUID("11111111-1111-4111-8111-111111111111")
REBALANCE_CONFIGURATION_UID = uuid.UUID("44444444-4444-4444-8444-444444444444")
ACCOUNT_UID = uuid.UUID("66666666-6666-4666-8666-666666666666")
DEFINITION_UID = uuid.UUID("77777777-7777-4777-8777-777777777777")


def portfolio_configuration(**overrides) -> PortfolioConfiguration:
    now = dt.datetime(2026, 9, 5, 9, tzinfo=dt.UTC)
    values = {
        "uid": CONFIGURATION_UID,
        "name": "Daily analytical portfolio",
        "description": "Session-close portfolio backtest.",
        "owner_gateway_uid": "owner-uid",
        "owner_user_uid": "owner-uid",
        "account_uid": ACCOUNT_UID,
        "signal_definition_uid": DEFINITION_UID,
        "bars_configuration_uid": None,
        "rebalance_configuration_uid": REBALANCE_CONFIGURATION_UID,
        "portfolio_uid": None,
        "scheduled": True,
        "upsample_frequency_id": "1d",
        "intraday_bar_interpolation_rule": "ffill",
        "valuation_column": "close",
        "valuation_maximum_staleness_seconds": 86_400,
        "fail_on_missing_prices": True,
        "commission_fee": 0.00018,
        "created_at": now,
        "updated_at": now,
    }
    values.update(overrides)
    return PortfolioConfiguration.model_validate(values)


def test_rebalance_accepts_only_calendar_event_signal() -> None:
    assert normalize_rebalance_strategy("CALENDAR_EVENT_SIGNAL") == "calendar_event_signal"
    with pytest.raises(ValueError, match="calendar_event_signal"):
        normalize_rebalance_strategy("time_weighted")


def test_pausing_a_portfolio_writes_only_the_scheduled_flag() -> None:
    with (
        patch.object(
            configurations, "get_portfolio_configuration", return_value=portfolio_configuration()
        ),
        patch.object(configurations, "validate_portfolio_references") as validate,
        patch.object(configurations, "update_portfolio_configuration_row") as update_row,
    ):
        update_portfolio_configuration(CONFIGURATION_UID, scheduled=False)

    # A disabled bars configuration must not stop a portfolio from being paused.
    validate.assert_not_called()
    update_row.assert_called_once_with(CONFIGURATION_UID, values={"scheduled": False})


def test_calculation_updates_still_validate_their_references() -> None:
    with (
        patch.object(
            configurations, "get_portfolio_configuration", return_value=portfolio_configuration()
        ),
        patch.object(
            configurations,
            "validate_portfolio_references",
            side_effect=ValueError("Bars configuration x is disabled."),
        ) as validate,
        patch.object(configurations, "update_portfolio_configuration_row") as update_row,
        pytest.raises(ValueError, match="is disabled"),
    ):
        update_portfolio_configuration(CONFIGURATION_UID, commission_fee=0.0, scheduled=True)

    validate.assert_called_once()
    update_row.assert_not_called()


def test_preflight_reports_resolution_blockers_without_writing() -> None:
    row = portfolio_configuration()
    with (
        patch.object(execution, "get_portfolio_configuration", return_value=row) as read,
        patch.object(
            execution,
            "_resolve_inputs",
            return_value={
                str(CONFIGURATION_UID): ValueError("Signal x has no published observations.")
            },
        ) as resolve,
    ):
        blocked = preflight_portfolio_configuration(CONFIGURATION_UID)
    with (
        patch.object(execution, "get_portfolio_configuration", return_value=row),
        patch.object(
            execution, "_resolve_inputs", return_value={str(CONFIGURATION_UID): object()}
        ) as resolve_allowed,
    ):
        allowed = preflight_portfolio_configuration(CONFIGURATION_UID)

    # The configuration is read once, and its inputs resolved from that row.
    read.assert_called_once_with(CONFIGURATION_UID)
    resolve.assert_called_once_with([row], held=None)
    resolve_allowed.assert_called_once_with([row], held=None)
    assert blocked == PortfolioPreflight(
        configuration_uid=str(CONFIGURATION_UID),
        blockers=("Signal x has no published observations.",),
    )
    assert not blocked.allowed
    assert allowed.allowed


def test_a_configuration_row_update_is_one_statement() -> None:
    # No read first: the update's RETURNING row answers, and none means none exists.
    row = portfolio_configuration()
    with (
        patch.object(configurations, "_start_runtime"),
        patch.object(PortfolioConfiguration, "get_by_uid") as read,
        patch.object(PortfolioConfiguration, "update", return_value=row) as update,
    ):
        assert (
            configurations.update_portfolio_configuration_row(
                CONFIGURATION_UID, values={"scheduled": False}
            )
            is row
        )
        update.side_effect = LookupError("no row")
        with pytest.raises(LookupError, match=f"Portfolio configuration {CONFIGURATION_UID}"):
            configurations.update_portfolio_configuration_row(
                CONFIGURATION_UID, values={"scheduled": False}
            )
    read.assert_not_called()
    assert update.call_args.args[1]["scheduled"] is False


def test_preflight_of_a_missing_configuration_is_not_found() -> None:
    with (
        patch.object(execution, "get_portfolio_configuration", return_value=None),
        pytest.raises(LookupError, match="does not exist"),
    ):
        preflight_portfolio_configuration(CONFIGURATION_UID)


def test_both_rebalance_strategies_are_accepted() -> None:
    assert normalize_rebalance_strategy("immediate_signal") == "immediate_signal"
    assert normalize_rebalance_strategy("calendar_event_signal") == "calendar_event_signal"
    with pytest.raises(ValueError, match="calendar_event_signal or immediate_signal"):
        normalize_rebalance_strategy("time_weighted")
