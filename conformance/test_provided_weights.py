"""Portfolios built from provided weights (ADR 0024), the connector's one kind (ADR 0027).

Each belongs to one account and follows one of its account's signal definitions (ADR 0028).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import threading
import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, call, patch

import pytest
from adapter import provider

AccountOwner = provider.module("account.ownership").AccountOwner
provided_weights = provider.module("portfolios.provided_weights")
PortfolioConfiguration = provider.symbol(
    "portfolios.configurations", "{title}PortfolioConfiguration"
)
OwnTableWrites = provider.module("portfolios.configurations").OwnTableWrites
create_portfolio_configuration_row = provider.module(
    "portfolios.configurations"
).create_portfolio_configuration_row
portfolio_unique_identifier = provider.module("portfolios.execution").portfolio_unique_identifier
PortfolioOwnedByAnotherError = provider.module(
    "portfolios.provided_weights"
).PortfolioOwnedByAnotherError
ProvidedWeightsError = provider.module("portfolios.provided_weights").ProvidedWeightsError
provided_signal_uid = provider.module("portfolios.provided_weights").provided_signal_uid
publish_definition_weights = provider.module(
    "portfolios.provided_weights"
).publish_definition_weights
require_portfolio_owner = provider.module("portfolios.provided_weights").require_portfolio_owner
SignalDefinition = provider.module("portfolios.signal_definitions").SignalDefinition
account_signal_key = provider.module("portfolios.signal_definitions").account_signal_key
signal_uid_for_key = provider.module("portfolios.signal_definitions").signal_uid_for_key

CONFIGURATION_UID = uuid.UUID("11111111-1111-4111-8111-111111111111")
BARS_UID = uuid.UUID("33333333-3333-4333-8333-333333333333")
REBALANCE_UID = uuid.UUID("44444444-4444-4444-8444-444444444444")
ACCOUNT_UID = uuid.UUID("55555555-5555-4555-8555-555555555555")
DEFINITION_UID = uuid.UUID("66666666-6666-4666-8666-666666666666")
OWNER = AccountOwner.main_sequence_user("owner-uid")
EXTERNAL_OWNER = AccountOwner(gateway_uid="gateway-uid", user_uid="person-17")
# Canonical Connector identifiers (ADR 0004), in the order of their tickers.
AAPL = f"{provider.prefix}::{uuid.UUID(int=1)}"
JPM = f"{provider.prefix}::{uuid.UUID(int=2)}"
NVDA = f"{provider.prefix}::{uuid.UUID(int=3)}"
# Registered nowhere, and an identifier that is not a provider one.
UNREGISTERED = f"{provider.prefix}::{uuid.UUID(int=9)}"
NOT_ALPACA = "FIGI::BBG000BLNNH6"
MONDAY = dt.datetime(2026, 11, 16, 14, tzinfo=dt.UTC)
WEDNESDAY = dt.datetime(2026, 11, 18, 14, tzinfo=dt.UTC)
# The session close after each of them: when weights observed then take effect.


@pytest.fixture(autouse=True)
def calendar(monkeypatch) -> list[tuple]:
    """The stored calendar as ``first_rebalance_at`` reads it: the close of the weights' day.
    Answers the rules and times it was asked about."""
    rebalance_schedule = provider.module("portfolios.rebalance_schedule")

    asked: list[tuple] = []

    def rebalance_after(rebalance, *, starts_at):
        asked.append((rebalance, starts_at))
        return starts_at.replace(hour=21, minute=0)

    monkeypatch.setattr(rebalance_schedule, "first_rebalance_at", rebalance_after)
    return asked


def provided_configuration(**overrides) -> PortfolioConfiguration:
    values = {
        "uid": CONFIGURATION_UID,
        "name": "Thesis basket",
        "description": None,
        "owner_gateway_uid": OWNER.gateway_uid,
        "owner_user_uid": OWNER.user_uid,
        "account_uid": ACCOUNT_UID,
        "signal_definition_uid": DEFINITION_UID,
        "bars_configuration_uid": None,
        "rebalance_configuration_uid": REBALANCE_UID,
        "portfolio_uid": None,
        "scheduled": True,
        "upsample_frequency_id": "1d",
        "intraday_bar_interpolation_rule": "ffill",
        "valuation_column": "close",
        "valuation_maximum_staleness_seconds": 86_400,
        "fail_on_missing_prices": True,
        "commission_fee": 0.00018,
        "created_at": MONDAY,
        "updated_at": MONDAY,
    }
    values.update(overrides)
    return PortfolioConfiguration.model_validate(values)


def definition(**overrides) -> SignalDefinition:
    """The definition revision 0029 gave the portfolio: its key is still its configuration UID."""
    values = {
        "uid": DEFINITION_UID,
        "account_uid": ACCOUNT_UID,
        "key": str(CONFIGURATION_UID),
        "signal_key": str(CONFIGURATION_UID),
        "name": "Thesis basket",
        "description": None,
        "created_at": MONDAY,
        "updated_at": MONDAY,
    }
    values.update(overrides)
    return SignalDefinition.model_validate(values)


def test_a_signal_key_belongs_to_its_account() -> None:
    other_account = uuid.UUID(int=99)
    assert account_signal_key(ACCOUNT_UID, "momentum") == f"{ACCOUNT_UID}/momentum"
    # Two accounts' applications may use the same key: they never share a signal.
    assert signal_uid_for_key(account_signal_key(ACCOUNT_UID, "momentum")) != signal_uid_for_key(
        account_signal_key(other_account, "momentum")
    )


def test_portfolios_have_their_own_portfolio_identifier() -> None:
    assert portfolio_unique_identifier(CONFIGURATION_UID) == (
        f"{provider.prefix}_PORTFOLIO__11111111111141118111111111111111"
    )


def _publish_patches(*, registered=None):
    """Replace the provider details read; Markets is reached only through the recipe fake.

    ``registered`` are the identifiers with provider details; the default is every test asset.
    """
    known = registered if registered is not None else [NVDA, JPM, AAPL]
    return (
        patch(
            f"{provider.package}.assets.resolution.{provider.name}_details_by_identifier",
            side_effect=lambda identifiers: {
                identifier: {"asset_uid": str(uuid.uuid5(uuid.NAMESPACE_URL, identifier))}
                for identifier in identifiers
                if identifier in known
            },
        ),
        # Markets is never asked: a details row is a registered asset.
        patch(
            f"{provider.package}.markets_api.assets_by_identifier",
            side_effect=AssertionError("Markets read"),
        ),
    )


def _stored_last(*times):
    """``signal_history`` answers, one per read: the signal's last stored time (None: none)."""
    from msm_portfolios.recipes import SignalHistory
    from msm_portfolios.services.series import SeriesBounds

    pending = list(times)

    def answer(signal_uids, *, latest=0):
        last = pending.pop(0)
        return SignalHistory(
            bounds={
                uid: SeriesBounds(
                    key=uid, first_time=last, last_time=last, row_count=int(bool(last))
                )
                for uid in signal_uids
            }
        )

    return answer


def _publication(signal_uid):
    from msm_portfolios.recipes import SignalPublication

    return SignalPublication(
        signal_uid=signal_uid,
        written=2,
        skipped=0,
        assets=(AAPL, NVDA),
        first_time=MONDAY,
        last_time=WEDNESDAY,
        row_count=4,
        created_metadata=False,
    )


def test_publish_checks_the_last_time_records_the_assets_then_publishes(recipes) -> None:
    signal_uid = signal_uid_for_key(str(CONFIGURATION_UID))
    order = MagicMock()
    recipes.answer("signal_history", _stored_last(MONDAY))

    def publish(signal_uid, observations, *, description=None):
        order.publish()
        return _publication(signal_uid)

    recipes.answer("publish_signal_weights", publish)
    details, markets = _publish_patches()
    with (
        details as read_details,
        markets,
        patch(
            f"{provider.package}.portfolios.signal_assets.record_signal_assets",
            side_effect=lambda *args, **kwargs: order.record(*args),
        ),
    ):
        published = publish_definition_weights(
            definition(),
            [{"observed_at": WEDNESDAY, "weights": {NVDA: 0.5, AAPL: 0.5}}],
        )

    # The assets are validated with one read of this application's provider details.
    read_details.assert_called_once_with([AAPL, NVDA])
    # Recorded first, so they stay a superset of what is published; nothing is registered or
    # bound (ADR 0031): Markets creates the signal's metadata on its first publication.
    assert order.mock_calls == [call.record(signal_uid, [AAPL, NVDA]), call.publish()]
    assert recipes.calls == [
        ("signal_history", {"signal_uids": [signal_uid]}),
        (
            "publish_signal_weights",
            {
                "signal_uid": signal_uid,
                "observations": {WEDNESDAY: {NVDA: 0.5, AAPL: 0.5}},
                "description": "Weights the application provides for the signal 'Thesis basket'.",
            },
        ),
    ]
    assert published.signal_uid == signal_uid
    assert (published.observation_count, published.asset_count) == (1, 2)
    assert published.last_observed_at == WEDNESDAY


@pytest.mark.parametrize(
    ("asset", "kwargs", "code", "status"),
    [
        # A provider identifier with no details row is not registered.
        (UNREGISTERED, {}, "unknown_asset", 422),
        (AAPL, {"registered": [NVDA]}, "unknown_asset", 422),
        # One that is not a provider identifier can have no bars.
        (NOT_ALPACA, {}, f"asset_not_{provider.name}", 422),
        # At or before the last published observation, even one equal to it, which Markets
        # would skip: published observations are never restated.
        (AAPL, {"last_stored": WEDNESDAY}, "observation_not_after_last", 409),
    ],
)
def test_publish_refuses_before_writing_anything(recipes, asset, kwargs, code, status) -> None:
    recipes.answer("signal_history", _stored_last(kwargs.pop("last_stored", None)))
    details, markets = _publish_patches(**kwargs)
    with (
        details,
        markets,
        patch(f"{provider.package}.portfolios.signal_assets.record_signal_assets") as record,
        pytest.raises(ProvidedWeightsError) as raised,
    ):
        publish_definition_weights(
            definition(),
            [{"observed_at": WEDNESDAY, "weights": {NVDA: 0.5, asset: 0.5}}],
        )

    assert (raised.value.code, raised.value.status_code) == (code, status)
    record.assert_not_called()
    assert "publish_signal_weights" not in [name for name, _ in recipes.calls]
    assert f"{provider.prefix}::" not in str(raised.value) and "FIGI" not in str(raised.value)


@pytest.mark.parametrize(
    ("error", "stored_after", "code", "status"),
    [
        (
            LookupError(f"Unknown asset unique identifiers: ['{provider.prefix}::nvda']."),
            None,
            "unknown_asset",
            422,
        ),
        # Another call published first: the stored last time, not the message, decides.
        (ValueError("any wording"), MONDAY, "observation_not_after_last", 409),
        ("conflict", MONDAY, "observation_not_after_last", 409),
        (ValueError("Observation at 2026 is at or before ..."), None, "invalid_observation", 422),
        (TypeError(f"{provider.prefix}::nvda weight"), None, "invalid_observation", 422),
    ],
)
def test_markets_refusals_become_codes_that_quote_nothing(
    recipes, error, stored_after, code, status
) -> None:
    from msm.api.remote import MarketsConflictError

    if error == "conflict":
        error = MarketsConflictError(
            f"{provider.prefix}::nvda at 2026-11-16 is not after 2026-11-18"
        )
    recipes.answer("signal_history", _stored_last(None, stored_after))
    recipes.answer("publish_signal_weights", error)
    details, markets = _publish_patches()
    with (
        details,
        markets,
        patch(f"{provider.package}.portfolios.signal_assets.record_signal_assets"),
        pytest.raises(ProvidedWeightsError) as raised,
    ):
        publish_definition_weights(definition(), [{"observed_at": MONDAY, "weights": {NVDA: 1.0}}])

    assert (raised.value.code, raised.value.status_code) == (code, status)
    assert f"{provider.prefix}::" not in str(raised.value)


def test_any_other_markets_failure_propagates(recipes) -> None:
    # signal_not_registered no longer exists (ADR 0031): nothing is bound before a publication.
    # Markets refuses a signal this application does not manage (ms-markets ADR 0060).
    from msm.api.remote import MarketsAccessError

    recipes.answer("signal_history", _stored_last(None))
    recipes.answer("publish_signal_weights", MarketsAccessError("not the manager"))
    details, markets = _publish_patches()
    with (
        details,
        markets,
        patch(f"{provider.package}.portfolios.signal_assets.record_signal_assets"),
        pytest.raises(MarketsAccessError),
    ):
        publish_definition_weights(definition(), [{"observed_at": MONDAY, "weights": {NVDA: 1.0}}])


def test_only_the_owner_changes_a_portfolio() -> None:
    require_portfolio_owner(provided_configuration(), OWNER)
    external = provided_configuration(
        owner_gateway_uid=EXTERNAL_OWNER.gateway_uid,
        owner_user_uid=EXTERNAL_OWNER.user_uid,
    )
    require_portfolio_owner(external, EXTERNAL_OWNER)

    for configuration, caller in (
        (provided_configuration(), AccountOwner.main_sequence_user("someone-else")),
        (external, AccountOwner(gateway_uid="gateway-uid", user_uid="person-18")),
        (external, AccountOwner.main_sequence_user("gateway-uid")),
    ):
        with pytest.raises(PortfolioOwnedByAnotherError) as raised:
            require_portfolio_owner(configuration, caller)
        assert (raised.value.code, raised.value.status_code) == ("portfolio_owned_by_another", 403)
        assert "person" not in str(raised.value) and "owner-uid" not in str(raised.value)


def test_every_portfolio_has_its_owner() -> None:
    for owner in ({}, {"owner_gateway_uid": "a", "owner_user_uid": ""}):
        with pytest.raises(ValueError, match="requires its owner"):
            create_portfolio_configuration_row(
                name="x",
                account_uid=ACCOUNT_UID,
                signal_definition_uid=DEFINITION_UID,
                rebalance_configuration_uid=REBALANCE_UID,
                **{"owner_gateway_uid": "", "owner_user_uid": "", **owner},
            )


def _create(**overrides):
    values = {
        "owner": OWNER,
        "name": "Thesis basket",
        "rebalance_configuration_uid": REBALANCE_UID,
        "observations": [{"observed_at": MONDAY, "weights": {NVDA: 0.6, JPM: 0.4}}],
        "bars_configuration": {
            "name": "Thesis prices",
            "account_uid": ACCOUNT_UID,
            "frequency_id": "1d",
            "feed": provider.feed,
            "adjustment": provider.adjustment,
        },
    }
    values.update(overrides)
    return provided_weights.create_provided_weights_portfolio(**values)


CONFIGURATIONS = f"{provider.package}.portfolios.configurations"
DEFINITIONS = f"{provider.package}.portfolios.signal_definitions"
NAMED_REBALANCE = SimpleNamespace(uid=REBALANCE_UID, calendar_identifier=provider.calendar)


PORTFOLIO_ROW = SimpleNamespace(
    uid=uuid.UUID(int=7), unique_identifier=f"{provider.prefix}_PORTFOLIO__X"
)
PUBLISHED = provided_weights.PublishedWeights("signal-a", 1, 2, MONDAY, MONDAY)
INLINE_REBALANCE = SimpleNamespace(uid=REBALANCE_UID, calendar_identifier=provider.calendar)
IMMEDIATE = {"name": "Thesis immediate", "strategy": "immediate_signal"}


@contextlib.contextmanager
def _creating(order: MagicMock | None = None, **answers: dict[str, Any]):
    """Patch every call a create makes. ``order`` records the transaction and the deletes;
    ``answers`` replaces a call's default answer with patch keywords (``side_effect``...)."""
    order = order if order is not None else MagicMock()
    written: list[list[tuple[str, str, str, list[Any]]]] = []
    failure = answers.pop("transaction", None)

    def run(writes: OwnTableWrites) -> None:
        written.append(list(writes.entries))
        order.transaction([entry[1] for entry in writes.entries])
        if failure is not None:
            raise failure

    def answer(name: str, **default: Any) -> dict[str, Any]:
        return answers.get(name, default)

    with contextlib.ExitStack() as stack:
        mocks = SimpleNamespace(
            order=order,
            written=written,
            assets=stack.enter_context(
                patch.object(
                    provided_weights, f"require_{provider.name}_assets", **answer("assets")
                )
            ),
            named=stack.enter_context(
                patch(
                    f"{CONFIGURATIONS}.validate_portfolio_references",
                    **answer("named", return_value=NAMED_REBALANCE),
                )
            ),
            create_rebalance=stack.enter_context(
                patch(
                    f"{CONFIGURATIONS}.create_rebalance_configuration",
                    **answer("create_rebalance", return_value=INLINE_REBALANCE),
                )
            ),
            create_definition=stack.enter_context(
                patch(
                    f"{DEFINITIONS}.create_signal_definition",
                    **answer("create_definition", return_value=definition()),
                )
            ),
            publish=stack.enter_context(
                patch.object(
                    provided_weights,
                    "_publish_validated",
                    **answer("publish", return_value=PUBLISHED),
                )
            ),
            upsert=stack.enter_context(
                patch.object(
                    provided_weights,
                    "_upsert_portfolio_row",
                    **answer("upsert", return_value=PORTFOLIO_ROW),
                )
            ),
        )
        stack.enter_context(
            patch.object(
                provided_weights, "new_markets_uid", side_effect=[CONFIGURATION_UID, REBALANCE_UID]
            )
        )
        stack.enter_context(
            patch(
                f"{provider.package}.market_data.configurations.new_markets_uid",
                return_value=BARS_UID,
            )
        )
        stack.enter_context(patch.object(OwnTableWrites, "run", autospec=True, side_effect=run))
        stack.enter_context(
            patch(f"{CONFIGURATIONS}.delete_rebalance_configuration", order.delete_rebalance)
        )
        stack.enter_context(patch(f"{DEFINITIONS}.delete_signal_rows", order.delete_signal))
        stack.enter_context(patch.object(SignalDefinition, "delete", order.delete_definition))
        stack.enter_context(
            patch(f"{provider.package}.markets_api.delete_portfolio", order.delete_portfolio)
        )
        yield mocks


def _recording(order: MagicMock, name: str, answer: Any, barrier: threading.Barrier | None):
    """A side effect that records ``name`` in ``order`` and answers ``answer``. With a barrier,
    it answers only once every other call that shares it is running too: had the create made
    them one after another, the barrier would time out."""

    def call_it(*args: Any, **kwargs: Any) -> Any:
        if barrier is not None:
            barrier.wait()
        getattr(order, name)()
        return answer

    return {"side_effect": call_it}


def _steps(order: MagicMock) -> list[str]:
    return [name for name, *_ in order.mock_calls]


def test_a_creates_independent_calls_go_together_and_each_step_waits_for_the_last() -> None:
    """Issue #46: the reads together, the definition, the publication with the `Portfolio`, then
    the configuration's transaction."""
    order = MagicMock()
    reads, publication = threading.Barrier(2, timeout=5), threading.Barrier(2, timeout=5)
    with _creating(
        order,
        assets=_recording(order, "assets", None, reads),
        named=_recording(order, "named", NAMED_REBALANCE, reads),
        create_definition=_recording(order, "definition", definition(), None),
        publish=_recording(order, "publish", PUBLISHED, publication),
        upsert=_recording(order, "upsert", PORTFOLIO_ROW, publication),
    ):
        _create()

    steps = _steps(order)
    assert sorted(steps[:2]) == ["assets", "named"]
    assert steps[2] == "definition"
    assert sorted(steps[3:5]) == ["publish", "upsert"]
    assert steps[5:] == ["transaction"]


def test_an_inline_rule_is_written_alongside_the_definition(calendar) -> None:
    order = MagicMock()
    writes, publication = threading.Barrier(2, timeout=5), threading.Barrier(2, timeout=5)
    with _creating(
        order,
        assets=_recording(order, "assets", None, None),
        create_definition=_recording(order, "definition", definition(), writes),
        create_rebalance=_recording(order, "rebalance", INLINE_REBALANCE, writes),
        publish=_recording(order, "publish", PUBLISHED, publication),
        upsert=_recording(order, "upsert", PORTFOLIO_ROW, publication),
    ):
        created = _create(rebalance_configuration_uid=None, rebalance_configuration=IMMEDIATE)

    steps = _steps(order)
    assert steps[0] == "assets"
    assert sorted(steps[1:3]) == ["definition", "rebalance"]
    assert sorted(steps[3:5]) == ["publish", "upsert"]
    assert steps[5:] == ["transaction"]
    assert created.rebalance_configuration_created is True
    # Its first rebalance is read by the inline rule it created.
    assert calendar == [(INLINE_REBALANCE, MONDAY)]


def test_a_refused_publication_leaves_no_row_behind() -> None:
    order = MagicMock()
    refused = ProvidedWeightsError("unknown_asset", "refused")
    with _creating(order, publish={"side_effect": refused}), pytest.raises(ProvidedWeightsError):
        _create()

    # No configuration was written. The `Portfolio` made alongside the publication goes, then its
    # signal's rows, which a publication may have started, and its definition.
    assert order.mock_calls == [
        call.delete_portfolio(str(uuid.UUID(int=7))),
        call.delete_signal(signal_uid_for_key(str(CONFIGURATION_UID))),
        call.delete_definition(DEFINITION_UID),
    ]


def test_an_inline_rebalance_configuration_is_created_with_the_portfolio() -> None:
    with _creating() as made:
        created = _create(rebalance_configuration_uid=None, rebalance_configuration=IMMEDIATE)

    # Created with the definition, as POST /v1/portfolio-rebalance-configurations would, recording
    # the portfolio it goes with, and the portfolio names it.
    made.create_rebalance.assert_called_once_with(
        **IMMEDIATE, uid=REBALANCE_UID, portfolio_configuration_uid=CONFIGURATION_UID
    )
    made.named.assert_not_called()
    ((configuration_write, _),) = made.written
    assert configuration_write[3][0]["rebalance_configuration_uid"] == REBALANCE_UID
    assert made.upsert.call_args.args == (CONFIGURATION_UID, INLINE_REBALANCE)
    assert created.rebalance_configuration_created is True
    assert created.rebalance_configuration is INLINE_REBALANCE


def test_a_failed_create_deletes_the_inline_rebalance_configuration_too() -> None:
    order = MagicMock()
    with (
        _creating(order, publish={"side_effect": ProvidedWeightsError("unknown_asset", "refused")}),
        pytest.raises(ProvidedWeightsError),
    ):
        _create(rebalance_configuration_uid=None, rebalance_configuration=IMMEDIATE)

    # First, as nothing names it; then the `Portfolio` and the signal's rows.
    assert order.mock_calls == [
        call.delete_rebalance(REBALANCE_UID),
        call.delete_portfolio(str(uuid.UUID(int=7))),
        call.delete_signal(signal_uid_for_key(str(CONFIGURATION_UID))),
        call.delete_definition(DEFINITION_UID),
    ]


@pytest.mark.parametrize(
    "rebalance",
    [
        {"rebalance_configuration_uid": None},
        {"rebalance_configuration_uid": REBALANCE_UID, "rebalance_configuration": IMMEDIATE},
    ],
)
def test_a_create_names_one_rebalance_configuration(rebalance) -> None:
    with pytest.raises(ProvidedWeightsError) as raised:
        _create(**rebalance)
    assert raised.value.code == "invalid_rebalance_configuration"


def test_a_create_whose_last_write_fails_deletes_everything() -> None:
    order = MagicMock()
    order.delete_portfolio.side_effect = RuntimeError("storage unavailable")
    with (
        _creating(order, transaction=RuntimeError("the last write failed")),
        pytest.raises(RuntimeError, match="the last write failed"),
    ):
        _create()

    # The transaction stored nothing. A step that fails is logged and the next still runs; the
    # create's own error is raised.
    assert order.mock_calls == [
        call.transaction(
            [
                f"{provider.title}PortfolioConfigurationTable",
                f"{provider.title}BarsConfigurationTable",
            ]
        ),
        call.delete_portfolio(str(uuid.UUID(int=7))),
        call.delete_signal(signal_uid_for_key(str(CONFIGURATION_UID))),
        call.delete_definition(DEFINITION_UID),
    ]


def test_an_invalid_configuration_is_refused_before_anything_is_written() -> None:
    order = MagicMock()
    with (
        _creating(order) as made,
        pytest.raises(ValueError, match="commission_fee"),
    ):
        _create(commission_fee=-1)

    made.create_definition.assert_not_called()
    made.publish.assert_not_called()
    made.upsert.assert_not_called()
    assert order.mock_calls == []


def test_create_names_exactly_one_bars_configuration() -> None:
    for overrides in ({"bars_configuration_uid": BARS_UID}, {"bars_configuration": None}):
        with pytest.raises(ProvidedWeightsError) as raised:
            _create(**overrides)
        assert raised.value.code == "invalid_bars_configuration"


SERVICES = f"{provider.package}.api.app.services.portfolio_configurations"


def _owned_by(uid: str) -> dict:
    return {"account_uid": str(ACCOUNT_UID), "owner_gateway_uid": uid, "owner_user_uid": uid}


def test_create_route_makes_the_caller_the_owner(api_client, local_caller) -> None:
    with (
        patch(
            f"{provider.package}.market_data.configurations.get_bar_configuration",
            return_value=SimpleNamespace(account_uid=ACCOUNT_UID),
        ),
        patch(
            f"{provider.package}.api.app.services.accounts.get_account_registration",
            return_value=_owned_by(local_caller.uid),
        ),
        patch(
            f"{SERVICES}.create_provided_weights_portfolio", side_effect=LookupError("stop")
        ) as create,
    ):
        response = api_client.post(
            "/v1/portfolio-configurations/provided-weights",
            json={
                "name": "Thesis basket",
                "bars_configuration_uid": str(BARS_UID),
                "rebalance_configuration_uid": str(REBALANCE_UID),
                "observations": [{"observed_at": MONDAY.isoformat(), "weights": {NVDA: 1.0}}],
            },
        )

    assert response.status_code == 404
    kwargs = create.call_args.kwargs
    assert kwargs["owner"] == AccountOwner.main_sequence_user(local_caller.uid)
    assert kwargs["bars_configuration_uid"] == str(BARS_UID)
    assert kwargs["observations"] == [{"observed_at": MONDAY, "weights": {NVDA: 1.0}}]


def test_create_route_needs_exactly_one_bars_configuration(api_client) -> None:
    response = api_client.post(
        "/v1/portfolio-configurations/provided-weights",
        json={
            "name": "Thesis basket",
            "rebalance_configuration_uid": str(REBALANCE_UID),
            "observations": [{"observed_at": MONDAY.isoformat(), "weights": {NVDA: 1.0}}],
        },
    )
    assert response.status_code == 422


def _create_with(api_client, bars: dict) -> object:
    return api_client.post(
        "/v1/portfolio-configurations/provided-weights",
        json={
            "name": "Thesis basket",
            **bars,
            "rebalance_configuration_uid": str(REBALANCE_UID),
            "observations": [{"observed_at": MONDAY.isoformat(), "weights": {NVDA: 1.0}}],
        },
    )


def test_inline_bars_need_an_account_the_caller_may_configure(api_client) -> None:
    # ADR 0022, unchanged by ADR 0028: another owner's account is refused, one without an owner
    # stays open to every caller.
    registration = f"{provider.package}.api.app.services.accounts.get_account_registration"
    inline = {"bars_configuration": {"name": "Prices", "account_uid": str(ACCOUNT_UID)}}
    with (
        patch(registration, return_value=_owned_by("someone-else")),
        patch(f"{SERVICES}.create_provided_weights_portfolio") as create,
    ):
        refused = _create_with(api_client, inline)
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "account_owned_by_another"
    create.assert_not_called()

    ownerless = {**_owned_by("x"), "owner_gateway_uid": None, "owner_user_uid": None}
    with (
        patch(registration, return_value=ownerless),
        patch(
            f"{SERVICES}.create_provided_weights_portfolio", side_effect=LookupError("stop")
        ) as create,
    ):
        assert _create_with(api_client, inline).status_code == 404
    create.assert_called_once()


def test_another_caller_cannot_give_weights_pause_or_delete(api_client, local_caller) -> None:
    owned = provided_configuration(
        owner_gateway_uid=local_caller.uid, owner_user_uid=local_caller.uid
    )
    observation = {"observations": [{"observed_at": WEDNESDAY.isoformat(), "weights": {NVDA: 1.0}}]}
    with (
        patch(
            f"{provider.package}.portfolios.configurations.get_portfolio_configuration",
            return_value=owned,
        ),
        patch(f"{SERVICES}.get_portfolio_configuration", return_value=owned),
        patch.object(provided_weights, "publish_provided_weights") as publish,
        patch(f"{SERVICES}.update_portfolio_configuration") as update,
        patch(f"{SERVICES}.end_portfolio_configuration") as delete,
    ):
        other = local_caller.other_headers
        responses = [
            api_client.post(
                f"/v1/portfolio-configurations/{CONFIGURATION_UID}/weights",
                json=observation,
                headers=other,
            ),
            api_client.patch(
                f"/v1/portfolio-configurations/{CONFIGURATION_UID}",
                json={"scheduled": False},
                headers=other,
            ),
            api_client.delete(f"/v1/portfolio-configurations/{CONFIGURATION_UID}", headers=other),
        ]

    for response in responses:
        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "portfolio_owned_by_another"
        assert local_caller.uid not in response.text
    publish.assert_not_called()
    update.assert_not_called()
    delete.assert_not_called()


def test_responses_carry_the_signal_but_not_the_owner() -> None:
    service = provider.module("api.app.services.portfolio_configurations")
    ConfigurationJobState = provider.module("operations").ConfigurationJobState

    row = provided_configuration()
    state = ConfigurationJobState(job=None, dispatcher=None, latest_runs={})
    with (
        patch.object(service, "configuration_job_state", return_value=state),
        patch.object(
            service,
            "rebalance_configurations_by_uids",
            return_value={str(REBALANCE_UID): SimpleNamespace(strategy="calendar_event_signal")},
        ),
        patch(
            f"{DEFINITIONS}.signal_definitions_by_uids",
            return_value={str(DEFINITION_UID): definition()},
        ),
        patch(
            f"{provider.package}.market_data.configurations.portfolio_bar_configurations",
            return_value={str(CONFIGURATION_UID): SimpleNamespace(uid=BARS_UID)},
        ),
    ):
        [response] = service._responses([row])

    assert response.signal_uid == provided_signal_uid(CONFIGURATION_UID)
    assert (response.account_uid, response.signal_definition_uid) == (
        str(ACCOUNT_UID),
        str(DEFINITION_UID),
    )
    assert response.bars_configuration_uid == str(BARS_UID)
    assert response.adopted is True
    assert "owner" not in response.model_dump_json()


def test_recording_inserts_only_the_pairs_not_yet_recorded() -> None:
    signal_assets = provider.module("portfolios.signal_assets")

    statements = []
    with (
        patch.object(signal_assets, "_start_runtime", return_value=SimpleNamespace(context="ctx")),
        patch(
            "msm.repositories.base.compile_markets_statement",
            side_effect=lambda statement, **kwargs: statements.append(statement) or statement,
        ),
        patch(
            "msm.repositories.base.execute_markets_operation",
            return_value={"rows": [{"asset_identifier": NVDA}]},
        ),
        patch("msm.repositories.crud.bulk_upsert_model") as upsert,
    ):
        missing = signal_assets.record_signal_assets("signal-a", [NVDA, AAPL, NVDA], at=WEDNESDAY)

    assert missing == [AAPL]
    # One primary-key read of the given pairs, then one insert of the new ones.
    assert len(statements) == 1
    assert "signal_asset" in str(statements[0])
    assert upsert.call_args.kwargs["values"] == [
        {"signal_uid": "signal-a", "asset_identifier": AAPL, "first_published_at": WEDNESDAY}
    ]
    assert upsert.call_args.kwargs["conflict_columns"] == ("signal_uid", "asset_identifier")


def test_a_new_signal_records_its_assets_without_reading_them_first() -> None:
    # A create's signal is new (its key is the configuration UID it made): nothing to read.
    signal_assets = provider.module("portfolios.signal_assets")

    with (
        patch.object(signal_assets, "_start_runtime", return_value=SimpleNamespace(context="ctx")),
        patch("msm.repositories.base.execute_markets_operation") as execute,
        patch("msm.repositories.crud.bulk_upsert_model") as upsert,
    ):
        missing = signal_assets.record_signal_assets(
            "signal-a", [NVDA, AAPL], at=WEDNESDAY, new_signal=True
        )

    assert missing == [AAPL, NVDA]
    execute.assert_not_called()
    upsert.assert_called_once()


def test_a_new_key_is_the_portfolio_s_definition_key() -> None:
    with (
        patch(f"{DEFINITIONS}.account_signal_definition", return_value=None) as read,
        _creating() as made,
    ):
        created = _create(key="hunch-portfolio-17")

    # Read once, alongside the assets and the rule: the inline bars name the account.
    read.assert_called_once_with(ACCOUNT_UID, "hunch-portfolio-17")
    # The definition takes the caller's key; its signal keeps the configuration UID as its key.
    assert made.create_definition.call_args.kwargs["key"] == "hunch-portfolio-17"
    assert made.create_definition.call_args.kwargs["signal_key"] == str(CONFIGURATION_UID)
    assert created.created is True


def _existing(**overrides):
    return provided_configuration(portfolio_uid=uuid.UUID(int=7), **overrides)


def test_a_used_key_answers_its_portfolio_and_creates_nothing() -> None:
    with (
        patch(f"{DEFINITIONS}.account_signal_definition", return_value=definition()) as read,
        patch(
            f"{CONFIGURATIONS}.list_portfolio_configurations", return_value=([_existing()], 1)
        ) as listed,
        patch(
            f"{provider.package}.market_data.configurations.portfolio_bar_configurations",
            return_value={str(CONFIGURATION_UID): SimpleNamespace(uid=BARS_UID)},
        ),
        patch.object(provided_weights, f"require_{provider.name}_assets"),
        patch(f"{CONFIGURATIONS}.create_portfolio_configuration_row") as create_row,
        patch(f"{CONFIGURATIONS}.create_rebalance_configuration") as create_rebalance,
        patch.object(provided_weights, "_publish_validated") as publish,
    ):
        created = _create(key="hunch-portfolio-17")

    read.assert_called_once_with(ACCOUNT_UID, "hunch-portfolio-17")
    assert listed.call_args.kwargs["signal_definition_uid"] == DEFINITION_UID
    # Nothing is created or published; the repeated observations are ignored.
    create_row.assert_not_called()
    create_rebalance.assert_not_called()
    publish.assert_not_called()
    assert created.created is False
    assert created.published is None
    assert (created.bars_configuration_created, created.rebalance_configuration_created) == (
        False,
        False,
    )
    assert created.portfolio_uid == str(uuid.UUID(int=7))
    assert created.bars_configuration_uid == str(BARS_UID)


def test_a_used_key_of_another_owner_s_portfolio_is_refused() -> None:
    other = _existing(owner_gateway_uid="someone-else", owner_user_uid="someone-else")
    with (
        patch(f"{DEFINITIONS}.account_signal_definition", return_value=definition()),
        patch(f"{CONFIGURATIONS}.list_portfolio_configurations", return_value=([other], 1)),
        patch.object(provided_weights, f"require_{provider.name}_assets"),
        pytest.raises(PortfolioOwnedByAnotherError),
    ):
        _create(key="hunch-portfolio-17")


@pytest.mark.parametrize("rows", [[], [provided_configuration(portfolio_uid=None)]])
def test_a_key_no_finished_portfolio_follows_is_refused(rows) -> None:
    with (
        patch(f"{DEFINITIONS}.account_signal_definition", return_value=definition()),
        patch(f"{CONFIGURATIONS}.list_portfolio_configurations", return_value=(rows, len(rows))),
        patch.object(provided_weights, f"require_{provider.name}_assets"),
        pytest.raises(ProvidedWeightsError) as raised,
    ):
        _create(key="hunch-portfolio-17")
    assert (raised.value.code, raised.value.status_code) == ("signal_key_exists", 409)


def test_two_creates_with_one_key_make_one_portfolio() -> None:
    """The create that loses the account's unique key discards its rows and answers the other's."""
    order = MagicMock()
    unique = RuntimeError("duplicate key value violates unique constraint")
    with (
        # Not there when this create looked; there once the other create wrote it. The create
        # itself reads the key once: its definition's insert meets the account's unique key.
        patch(
            f"{DEFINITIONS}.account_signal_definition",
            side_effect=[None, definition(), definition()],
        ),
        patch(f"{CONFIGURATIONS}.list_portfolio_configurations", return_value=([_existing()], 1)),
        patch(
            f"{provider.package}.market_data.configurations.portfolio_bar_configurations",
            return_value={str(CONFIGURATION_UID): SimpleNamespace(uid=BARS_UID)},
        ),
        _creating(order, create_definition={"side_effect": unique}) as made,
    ):
        created = _create(key="hunch-portfolio-17")

    # It lost before its signal or its `Portfolio` existed: nothing to delete, nothing published.
    assert order.mock_calls == []
    made.publish.assert_not_called()
    made.upsert.assert_not_called()
    assert created.created is False
    assert created.portfolio_uid == str(uuid.UUID(int=7))


def test_a_used_key_answers_its_portfolio_even_when_the_rule_is_gone() -> None:
    """The rule is read with the key, but its error waits: a used key answers first (#43)."""
    with (
        patch(f"{DEFINITIONS}.account_signal_definition", return_value=definition()),
        patch(f"{CONFIGURATIONS}.list_portfolio_configurations", return_value=([_existing()], 1)),
        patch(
            f"{provider.package}.market_data.configurations.portfolio_bar_configurations",
            return_value={str(CONFIGURATION_UID): SimpleNamespace(uid=BARS_UID)},
        ),
        _creating(named={"side_effect": LookupError("no such rule")}) as made,
    ):
        created = _create(key="hunch-portfolio-17")

    assert created.created is False
    made.create_definition.assert_not_called()
