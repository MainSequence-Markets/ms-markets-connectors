"""Publish complete observations, provision portfolios idempotently and retire them in dependency order."""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from ms_markets_connectors.services.markets import all_together
from ms_markets_connectors.services.ownership import AccountOwner
from ms_markets_connectors.services.weights import (
    PortfolioOwnedByAnotherError,
    ProvidedWeightsError,
    PublishedWeights,
    _invalid,
    normalize_observations,
)

logger = logging.getLogger(__name__)
OWN_BARS_SOURCE = "portfolios"

OWN_BARS_SUFFIX = " prices"

UTC = dt.UTC


@dataclass(frozen=True, slots=True)
class ProvidedPortfolioCreation:
    configuration: Any
    published: PublishedWeights | None
    portfolio_uid: str
    portfolio_unique_identifier: str
    bars_configuration_created: bool
    bars_configuration_uid: str
    signal_definition: Any
    rebalance_configuration_created: bool = False
    # False when a create named a key the account already used: the portfolio created with it
    # is answered and nothing is created or published.
    created: bool = True
    # What the create wrote or resolved, so its answer and its first run read none of it again
    # ; None when it was not in hand.
    rebalance_configuration: Any = None
    bars_configuration: Any = None
    # The portfolio's first rebalance, after its first weights; computed with the
    # publication by a create that created, None for one that did not or when the calendar has
    # no rebalance in the search window.
    first_rebalance_at: dt.datetime | None = None


def provided_portfolio_unique_identifier(
    configuration_uid: Any, *, provided_portfolio_prefix: Any
) -> str:
    return f"{provided_portfolio_prefix}{str(configuration_uid).replace('-', '').upper()}"


def configuration_uid_from_portfolio_identifier(
    unique_identifier: str, *, provided_portfolio_prefix: Any
) -> uuid.UUID | None:
    """The configuration UID a portfolio's ``unique_identifier`` was made from, or None."""
    value = str(unique_identifier or "")
    if not value.startswith(provided_portfolio_prefix):
        return None
    try:
        return uuid.UUID(hex=value[len(provided_portfolio_prefix) :])
    except ValueError:
        return None


def provided_signal_uid(
    configuration_uid: Any,
    *,
    legacy_signal_key: Callable[..., Any],
    signal_uid_for_key: Callable[..., Any],
) -> str:
    """The UID of the signal a portfolio created before ADR 0028 published to (its own UID)."""
    return signal_uid_for_key(legacy_signal_key(configuration_uid))


def portfolio_signal_uid(
    configuration: Any,
    *,
    definitions: Mapping[str, Any] | None = None,
    provider_portfolio_signal_key: Callable[..., Any],
    signal_uid_for_key: Callable[..., Any],
) -> str:
    """The UID of the signal the portfolio follows."""
    return signal_uid_for_key(provider_portfolio_signal_key(configuration, definitions=definitions))


def is_owner(configuration: Any, owner: AccountOwner) -> bool:
    return (
        configuration.owner_gateway_uid == owner.gateway_uid
        and configuration.owner_user_uid == owner.user_uid
    )


def require_portfolio_owner(
    configuration: Any,
    owner: AccountOwner,
) -> None:
    """Refuse a change to a portfolio by anyone but its owner (ADR 0024, decision 6)."""
    if not is_owner(configuration, owner):
        raise PortfolioOwnedByAnotherError()


def _not_after_last() -> ProvidedWeightsError:
    return ProvidedWeightsError(
        "observation_not_after_last",
        "An observation is at or before the signal's last stored observation; "
        "published observations are never restated.",
        status_code=409,
    )


def _signal_description(definition: Any) -> str:
    return f"Weights the application provides for the signal {definition.name!r}."


def _observation_assets(
    normalized: Mapping[dt.datetime, Mapping[str, float]],
) -> list[str]:
    return sorted({asset for weights in normalized.values() for asset in weights})


def publish_definition_weights(
    definition: Any,
    observations: Sequence[Mapping[str, Any]],
    *,
    require_assets: Callable[..., Any],
    publish_validated: Callable[..., Any],
) -> PublishedWeights:
    """Validate and publish one or more observations of the definition's signal, in one write."""
    normalized = normalize_observations(observations)
    assets = _observation_assets(normalized)
    require_assets(assets)
    return publish_validated(
        definition.signal_key,
        normalized,
        assets,
        description=definition.description,
        metadata_description=_signal_description(definition),
    )


def _last_observed_at(
    signal_uid: str, *, read_signal_observation_bounds: Callable[..., Any]
) -> dt.datetime | None:
    """The signal's last published observation time, read from Markets (``signal_history``)."""
    return read_signal_observation_bounds(signal_uid=signal_uid).last_observation_at


def _publish_validated(
    signal_key: str,
    normalized: Mapping[dt.datetime, Mapping[str, float]],
    assets: Sequence[str],
    *,
    description: str | None,
    metadata_description: str,
    new_signal: bool = False,
    SignalWeightsRefused: type[Any],
    publish_signal_weights: Callable[..., Any],
    record_signal_assets: Callable[..., Any],
    signal_uid_for_key: Callable[..., Any],
    last_observed_at: Callable[..., Any],
) -> PublishedWeights:
    """Publish observations whose shape and assets were already validated.

    Refuse an observation at or before the signal's last published one, record the assets
    (ADR 0024 decision 5), then publish with the ms-markets recipe ``publish_signal_weights``
    (ADR 0031, decision 4), which creates the signal's ``SignalMetadata`` on its first
    publication and writes an asset dropped since the last observation at 0. Nothing is
    registered or bound.

    The not-after-last rule is checked here first, with one Markets read: the recipe refuses an
    earlier observation only when it differs from what is stored, and silently skips one equal
    to it, while this application refuses both (``409 observation_not_after_last``). The recipe
    refuses every other bad observation with the same exception type, so which refusal is a
    time conflict (another call published first) is decided from the stored last time, never
    from the wording of Markets' message.

    ``new_signal`` is the create's: its signal's key comes from the configuration UID that call
    made, so it has no observation and no recorded asset, and neither is read.
    """
    signal_uid = signal_uid_for_key(signal_key)
    first_time = next(iter(normalized))
    last_stored = None if new_signal else last_observed_at(signal_uid)
    if last_stored is not None and first_time <= last_stored:
        raise _not_after_last()
    # First, so the recorded assets stay a superset of the published ones.
    record_signal_assets(signal_uid, assets, new_signal=new_signal)
    try:
        # The signal's own description, or on its first publication the connector's words for
        # it, as the signal's metadata described it before.
        publish_signal_weights(
            signal_uid, normalized, description=description or metadata_description
        )
    except SignalWeightsRefused as exc:
        if exc.reason == "unknown_asset":
            raise ProvidedWeightsError(
                "unknown_asset",
                "An asset identifier is not a registered Main Sequence asset.",
            ) from exc
        last_stored = None if new_signal else last_observed_at(signal_uid)
        if last_stored is not None and first_time <= last_stored:
            raise _not_after_last() from exc
        raise _invalid(
            "The observations were refused: an empty set with nothing to close, or a value the "
            "signal cannot store."
        ) from exc
    times = list(normalized)
    return PublishedWeights(
        signal_uid=signal_uid,
        observation_count=len(times),
        asset_count=len(assets),
        first_observed_at=times[0],
        last_observed_at=times[-1],
    )


@dataclass(frozen=True, slots=True)
class PortfolioRemoval:
    configuration_uid: str
    portfolio_uid: str | None
    portfolio_unique_identifier: str
    portfolio_state: str
    retired_at: dt.datetime | None
    # The definition it followed: ``deleted`` with it, or ``followed`` by another portfolio.
    signal_definition_uid: str | None = None
    signal_definition_state: str | None = None
    # Its signal's rows, when the definition went: ``deleted``, or ``kept`` while a retired
    # `Portfolio` still follows the signal.
    signal: dict[str, Any] | None = None
    # The rebalance configuration created inline with it: ``deleted`` with it, or
    # ``followed`` while another portfolio names it. None for a shared rule.
    rebalance_configuration_uid: str | None = None
    rebalance_configuration_state: str | None = None
    # The signal recorded with its retired `Portfolio` under the account, which the
    # account's delete deletes; None when nothing was recorded. Not part of the answer.
    recorded_signal_uid: str | None = None

    def summary(self) -> dict[str, Any]:
        return {
            "configuration_uid": self.configuration_uid,
            "deleted": True,
            "portfolio": {
                "uid": self.portfolio_uid,
                "unique_identifier": self.portfolio_unique_identifier,
                "state": self.portfolio_state,
                "retired_at": self.retired_at,
            },
            "signal_definition": (
                {
                    "uid": self.signal_definition_uid,
                    "state": self.signal_definition_state,
                }
                if self.signal_definition_uid is not None
                else None
            ),
            "signal": self.signal,
            "rebalance_configuration": (
                {
                    "uid": self.rebalance_configuration_uid,
                    "state": self.rebalance_configuration_state,
                }
                if self.rebalance_configuration_uid is not None
                else None
            ),
        }


def _in_account_target(exc: Exception) -> ProvidedWeightsError:
    # Never names the accounts: they are the account owners' business.
    error = ProvidedWeightsError(
        "portfolio_in_account_target",
        "An account's current target names this portfolio. Remove it from that target, "
        "then delete the portfolio.",
        status_code=409,
    )
    error.__cause__ = exc
    return error


def end_portfolio_configuration(
    configuration: Any, *, provider_end_portfolio_configurations: Callable[..., Any]
) -> PortfolioRemoval:
    """End a portfolio: retire its `Portfolio`, then record it and delete what it was made of.

    Every delete ends a portfolio this way (ADR 0027 decision 4, ADR 0028). Retiring comes first
    (ms-markets ADR 0049), so a portfolio an account's current target names is refused with
    ``409 portfolio_in_account_target`` and nothing changes. A configuration whose `Portfolio` no
    longer exists answers ``absent``. Then one transaction:

    - records the retired `Portfolio` and the signal it followed under the account, which deletes
      them when it is deleted;
    - deletes the configuration row, and its own bars configuration with it;
    - deletes the signal definition it followed, once no other portfolio follows it;
    - deletes a rebalance configuration created inline with it, once no other portfolio names it


    The `Portfolio`, its series, its signal's rows and account history stay. Retiring a retired
    portfolio does nothing and a record already stored is kept, so a retry after a failure is
    safe. It checks no owner: its callers do.
    """
    return provider_end_portfolio_configurations([configuration])[0]


@dataclass(frozen=True, slots=True, kw_only=True)
class EndPortfolioConfigurationsPorts:
    """Dependencies of end_portfolio_configurations. The provider supplies its own storage and policies."""

    retire_portfolios: Callable[..., Any]
    PortfolioConfigurationTable: type[Any]
    EndedPortfolioTable: type[Any]
    PortfolioRebalanceConfigurationTable: type[Any]
    ended_portfolio_rows: Callable[..., Any]
    inline_rebalance_configurations: Callable[..., Any]
    portfolio_counts_by_definition: Callable[..., Any]
    rebalance_configuration_uids_named: Callable[..., Any]
    SignalDefinitionTable: type[Any]
    definition_signal_uid: Callable[..., Any]
    delete_signals_rows: Callable[..., Any]
    signal_definitions_by_uids: Callable[..., Any]
    OwnTableWrites: type[Any]
    ended_accounts: Callable[..., Any]
    provider_portfolio_signal_uid: Callable[..., Any]
    provider_provided_portfolio_unique_identifier: Callable[..., Any]


def end_portfolio_configurations(
    configurations: Sequence[Any],
    *,
    definitions: Iterable[Any] | None = None,
    writes: Any | None = None,
    ports: EndPortfolioConfigurationsPorts,
) -> list[PortfolioRemoval]:
    """End several portfolios as ``end_portfolio_configuration`` ends one, in bulk (#46).

    1. **Retire.** The `Portfolio` rows are retired first, in one ms-markets call
       (``retire_portfolios``, MainSequenceMarkets#124). One Markets no longer has ends as
       ``absent``.
    2. **Read, in one step.** These reads run together:
       - the definitions they followed, unless the caller passes ``definitions`` (the account
         delete passes the account's own, already read);
       - the portfolios still following each definition and the rules created inline with them,
         both leaving out the configurations being deleted;
       - the former feeds of the portfolios not yet adopted.

       Only when there are inline rules, a second read asks which of them another portfolio
       names.
    3. **Write, in one transaction** (``OwnTableWrites``): their records, then the configurations,
       then the definitions no other portfolio follows and the inline rules no other portfolio
       names. The caller's own ``writes`` go first in the same transaction, when every portfolio
       was retired.
    4. **Signals.** The signals of the deleted definitions go as ``delete_signals_rows`` decides.
       The ones just recorded are known to be kept and are not read.

    When retiring one is refused, every other portfolio is ended all the same, without the
    caller's ``writes``, and then ``portfolio_in_account_target`` is raised: the refused
    portfolios are unchanged.
    """
    from msm.api.remote import MarketsConflictError

    retirement = ports.retire_portfolios(
        [row.portfolio_uid for row in configurations if row.portfolio_uid is not None]
    )
    ended: list[Any] = []
    retired: dict[str, Any] = {}
    refusal: ProvidedWeightsError | None = None
    for configuration in configurations:
        if configuration.portfolio_uid is not None:
            portfolio_uid = str(uuid.UUID(str(configuration.portfolio_uid)))
            if portfolio_uid in retirement.refused:
                refusal = refusal or _in_account_target(
                    MarketsConflictError(retirement.refused[portfolio_uid])
                )
                continue
            if portfolio_uid in retirement.retired:
                retired[str(configuration.uid)] = retirement.retired[portfolio_uid]
        ended.append(configuration)
    if not ended:
        if refusal is not None:
            raise refusal
        return []

    ended_uids = [row.uid for row in ended]
    definition_uids = list(
        dict.fromkeys(
            str(row.signal_definition_uid) for row in ended if row.signal_definition_uid is not None
        )
    )
    retired_rows = [row for row in ended if str(row.uid) in retired]
    given = None if definitions is None else {str(row.uid): row for row in definitions}
    followed_definitions, accounts, followers, inline = all_together(
        (lambda: given)
        if given is not None
        else (lambda: ports.signal_definitions_by_uids(definition_uids)),
        lambda: ports.ended_accounts(retired_rows),
        lambda: ports.portfolio_counts_by_definition(definition_uids, excluding=ended_uids),
        lambda: ports.inline_rebalance_configurations(ended_uids),
    )
    named = (
        ports.rebalance_configuration_uids_named(
            [rule.uid for rule in inline.values()], excluding=ended_uids
        )
        if inline
        else set()
    )
    records = [
        {
            "account_uid": accounts[str(row.uid)],
            "portfolio_uid": str(row.portfolio_uid),
            "portfolio_configuration_uid": row.uid,
            "signal_uid": ports.provider_portfolio_signal_uid(
                row, definitions=followed_definitions
            ),
        }
        for row in retired_rows
        if str(row.uid) in accounts
    ]
    free_definitions = [
        followed_definitions[uid]
        for uid in definition_uids
        if uid in followed_definitions and not followers.get(uid)
    ]
    free_rules = [rule.uid for rule in inline.values() if str(rule.uid) not in named]

    transaction = ports.OwnTableWrites()
    if writes is not None and refusal is None:
        transaction.extend(writes)
    if records:
        transaction.insert_missing(
            ports.EndedPortfolioTable,
            ports.ended_portfolio_rows(records),
            conflict_columns=("portfolio_uid",),
        )
    transaction.delete_in(ports.PortfolioConfigurationTable, "uid", ended_uids)
    transaction.delete_in(ports.SignalDefinitionTable, "uid", [row.uid for row in free_definitions])
    transaction.delete_in(ports.PortfolioRebalanceConfigurationTable, "uid", free_rules)
    transaction.run()

    recorded = {
        str(record["portfolio_configuration_uid"]): str(record["signal_uid"]) for record in records
    }
    signals = ports.delete_signals_rows(
        [ports.definition_signal_uid(row) for row in free_definitions],
        kept=list(recorded.values()),
    )
    # A definition no longer stored was deleted by an earlier, interrupted attempt.
    definition_answers: dict[str, dict[str, Any]] = {
        uid: (
            {"state": "followed", "signal": None}
            if followers.get(uid)
            else {"state": "deleted", "signal": None}
        )
        for uid in definition_uids
    }
    for row in free_definitions:
        signal_uid = ports.definition_signal_uid(row)
        definition_answers[str(row.uid)] = {
            "state": "deleted",
            "signal": {"uid": signal_uid, "state": signals[signal_uid]},
        }
    rebalances = {
        uid: (str(rule.uid), "followed" if str(rule.uid) in named else "deleted")
        for uid, rule in inline.items()
    }

    removals: list[PortfolioRemoval] = []
    for row in ended:
        portfolio = retired.get(str(row.uid))
        definition_uid = (
            str(row.signal_definition_uid) if row.signal_definition_uid is not None else None
        )
        definition_answer = definition_answers.get(definition_uid or "", {})
        rebalance_uid, rebalance_state = rebalances.get(str(row.uid), (None, None))
        removals.append(
            PortfolioRemoval(
                configuration_uid=str(row.uid),
                portfolio_uid=str(row.portfolio_uid) if row.portfolio_uid is not None else None,
                portfolio_unique_identifier=ports.provider_provided_portfolio_unique_identifier(
                    row.uid
                ),
                portfolio_state="retired" if str(row.uid) in retired else "absent",
                retired_at=getattr(portfolio, "retired_at", None),
                signal_definition_uid=definition_uid,
                signal_definition_state=definition_answer.get("state"),
                signal=definition_answer.get("signal"),
                rebalance_configuration_uid=rebalance_uid,
                rebalance_configuration_state=rebalance_state,
                recorded_signal_uid=recorded.get(str(row.uid)),
            )
        )
    if refusal is not None:
        raise refusal
    return removals


def delete_provided_weights_portfolio(
    configuration_uid: Any,
    *,
    owner: AccountOwner,
    get_portfolio_configuration: Callable[..., Any],
    provider_end_portfolio_configuration: Callable[..., Any],
) -> PortfolioRemoval:
    """End a portfolio for its owner (ADR 0024, decision 6).

    Anyone but its owner is refused before anything changes; then
    ``end_portfolio_configuration`` retires its `Portfolio` and deletes its configuration.
    """
    configuration = get_portfolio_configuration(configuration_uid)
    if configuration is None:
        raise LookupError(f"Portfolio configuration {configuration_uid!s} does not exist.")
    require_portfolio_owner(configuration, owner)
    return provider_end_portfolio_configuration(configuration)


def give_portfolio_weights(
    configuration_uid: Any,
    observations: Sequence[Mapping[str, Any]],
    *,
    owner: AccountOwner,
    get_portfolio_configuration: Callable[..., Any],
    provider_publish_provided_weights: Callable[..., Any],
    rebalance_after: Callable[..., Any],
) -> PublishedWeights:
    """Give the signal the portfolio follows one or more new observations (ADR 0024's route).

    The answer says when the last of them takes effect for the portfolio: the
    rebalance after it, computed while they are published.
    """
    configuration = get_portfolio_configuration(configuration_uid)
    if configuration is None:
        raise LookupError(f"Portfolio configuration {configuration_uid!s} does not exist.")
    require_portfolio_owner(configuration, owner)
    latest = list(normalize_observations(observations))[-1]
    published, effective = all_together(
        lambda: provider_publish_provided_weights(configuration, observations),
        lambda: rebalance_after(configuration.rebalance_configuration_uid, latest),
    )
    return replace(published, weights_effective_at=effective)


def _rebalance_after(
    rebalance_configuration_uid: Any,
    observed_at: dt.datetime,
    *,
    rebalance_schedule: Any,
    get_rebalance_configuration: Callable[..., Any],
) -> Any:
    """The rebalance after weights observed at ``observed_at``, by the portfolio's rule."""
    rebalance = get_rebalance_configuration(rebalance_configuration_uid)
    if rebalance is None:
        return None
    return rebalance_schedule.first_rebalance_at(rebalance, starts_at=observed_at)


def _upsert_portfolio_row(
    configuration_uid: Any,
    rebalance: Any,
    *,
    ensure_trading_calendar: Callable[..., Any],
    provider_provided_portfolio_unique_identifier: Callable[..., Any],
) -> Any:
    """The configuration's `Portfolio` row, on the calendar of ``rebalance``, the rule it names,
    which the create already holds."""
    from msm.api.portfolios import Portfolio

    calendar_row = ensure_trading_calendar(rebalance.calendar_identifier)
    return Portfolio.upsert(
        unique_identifier=provider_provided_portfolio_unique_identifier(configuration_uid),
        calendar_uid=calendar_row.uid,
    )


def _create_own_bars(
    configuration: Any,
    profile: Mapping[str, Any],
    *,
    create_portfolio_bar_configuration: Callable[..., Any],
    default_feed: str,
    default_adjustment: str,
) -> Any:
    """The portfolio's own bars configuration, which prices its signal's assets (decision 4)."""
    return create_portfolio_bar_configuration(
        portfolio_configuration_uid=configuration.uid,
        name=profile.get("name") or (configuration.name + OWN_BARS_SUFFIX)[:255],
        description=profile.get("description"),
        frequency_id=profile.get("frequency_id") or "1d",
        feed=profile.get("feed") or default_feed,
        adjustment=profile.get("adjustment") or default_adjustment,
        enabled=profile.get("enabled", True),
        scheduled=profile.get("scheduled", True),
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class CreatePortfolioPorts:
    """Dependencies of create_portfolio. The provider supplies its own storage and policies."""

    create_portfolio_configuration_row: Callable[..., Any]
    delete_portfolio_configuration_row: Callable[..., Any]
    update_portfolio_configuration_row: Callable[..., Any]
    validate_portfolio_references: Callable[..., Any]
    get_signal_definition: Callable[..., Any]
    create_own_bars: Callable[..., Any]
    upsert_portfolio_row: Callable[..., Any]


def create_portfolio(
    *,
    owner: AccountOwner,
    account_uid: Any,
    signal_definition_uid: Any,
    name: str,
    rebalance_configuration_uid: Any,
    bars: Mapping[str, Any] | None = None,
    description: str | None = None,
    upsample_frequency_id: str = "1d",
    intraday_bar_interpolation_rule: str = "ffill",
    valuation_column: str = "close",
    valuation_maximum_staleness_seconds: int = 86400,
    fail_on_missing_prices: bool = True,
    commission_fee: float = 0.00018,
    scheduled: bool = True,
    ports: CreatePortfolioPorts,
) -> ProvidedPortfolioCreation:
    """Create a portfolio of the account that follows one of the account's signal definitions.

    The caller has checked that ``owner`` owns the account (ADR 0028, decision 3). Order: the
    configuration row, its own bars configuration, then the `Portfolio` row. A failure after the
    row was stored deletes it, and its bars configuration with it. The rebalance configuration is
    read once and nothing this call writes is read back.
    """
    definition = ports.get_signal_definition(signal_definition_uid)
    if definition is None or str(definition.account_uid) != str(uuid.UUID(str(account_uid))):
        raise ProvidedWeightsError(
            "signal_of_another_account",
            "The portfolio must follow a signal definition of its own account.",
            status_code=409,
        )
    configuration: Any | None = None
    try:
        rebalance = ports.validate_portfolio_references(
            rebalance_configuration_uid=uuid.UUID(str(rebalance_configuration_uid))
        )
        configuration = ports.create_portfolio_configuration_row(
            name=name,
            description=description,
            account_uid=account_uid,
            signal_definition_uid=definition.uid,
            owner_gateway_uid=owner.gateway_uid,
            owner_user_uid=owner.user_uid,
            rebalance_configuration_uid=rebalance_configuration_uid,
            upsample_frequency_id=upsample_frequency_id,
            intraday_bar_interpolation_rule=intraday_bar_interpolation_rule,
            valuation_column=valuation_column,
            valuation_maximum_staleness_seconds=valuation_maximum_staleness_seconds,
            fail_on_missing_prices=fail_on_missing_prices,
            commission_fee=commission_fee,
            scheduled=scheduled,
            rebalance=rebalance,
        )
        own_bars = ports.create_own_bars(configuration, bars or {})
        portfolio_row = ports.upsert_portfolio_row(configuration.uid, rebalance)
        configuration = ports.update_portfolio_configuration_row(
            configuration.uid,
            values={"portfolio_uid": uuid.UUID(str(portfolio_row.uid))},
        )
    except Exception:
        if configuration is not None:
            ports.delete_portfolio_configuration_row(configuration.uid)
        raise
    return ProvidedPortfolioCreation(
        configuration=configuration,
        published=None,
        portfolio_uid=str(portfolio_row.uid),
        portfolio_unique_identifier=str(portfolio_row.unique_identifier),
        bars_configuration_created=True,
        bars_configuration_uid=str(own_bars.uid),
        signal_definition=definition,
        rebalance_configuration=rebalance,
        bars_configuration=own_bars,
    )


def _discard_failed_creation(
    definition: Any | None,
    portfolio_row: Any,
    rebalance: Any = None,
    *,
    delete_portfolio: Callable[..., Any],
    delete_rebalance_configuration: Callable[..., Any],
    delete_signal_rows: Callable[..., Any],
    SignalDefinition: type[Any],
    signal_uid_for_key: Callable[..., Any],
) -> None:
    """Delete what a failed create stored, so nothing of it stays.

    The configuration and its own bars configuration are the create's last write, one
    transaction, so a failed create never stored them. The rebalance configuration the request
    gave inline goes first; then the `Portfolio` row when it was created, which nothing references
    yet; then the signal's rows and its definition. The signal is this call's alone: its key is
    the new configuration UID. A step that fails is logged and the next still runs, so the caller
    gets the error that ended the create.
    """
    steps: list[Callable[[], Any]] = []
    if rebalance is not None:
        steps.append(lambda: delete_rebalance_configuration(rebalance.uid))
    if portfolio_row is not None:
        steps.append(lambda: delete_portfolio(str(portfolio_row.uid)))
    if definition is not None:
        steps.append(lambda: delete_signal_rows(signal_uid_for_key(definition.signal_key)))
        steps.append(lambda: SignalDefinition.delete(definition.uid))
    for step in steps:
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - the create's own error is the one raised
            logger.warning("A failed portfolio create left a row behind (%s).", type(exc).__name__)


def _portfolio_created_with_key(
    account_uid: Any,
    key: str,
    *,
    owner: AccountOwner,
    portfolio_bar_configurations: Callable[..., Any],
    list_portfolio_configurations: Callable[..., Any],
    account_signal_definition: Callable[..., Any],
    provider_provided_portfolio_unique_identifier: Callable[..., Any],
) -> ProvidedPortfolioCreation | None:
    """The portfolio an earlier create made with ``key`` in the account, or None.

    The key is its signal definition's, unique per account. A definition with the key that no
    finished portfolio follows (one made on its own, or a create still running) is refused; so is
    another owner's portfolio.
    """
    definition = account_signal_definition(account_uid, key)
    if definition is None:
        return None
    rows, _ = list_portfolio_configurations(limit=1, offset=0, signal_definition_uid=definition.uid)
    configuration = rows[0] if rows else None
    if configuration is None or configuration.portfolio_uid is None:
        raise ProvidedWeightsError(
            "signal_key_exists",
            "This account already has a signal with this key, and no finished portfolio follows "
            "it. If a create with this key is still running, ask again when it has ended.",
            status_code=409,
        )
    require_portfolio_owner(configuration, owner)
    # Its own bars configuration's row alone: the answer needs only its UID.
    bars = portfolio_bar_configurations([configuration.uid]).get(str(configuration.uid))
    return ProvidedPortfolioCreation(
        configuration=configuration,
        published=None,
        portfolio_uid=str(configuration.portfolio_uid),
        portfolio_unique_identifier=provider_provided_portfolio_unique_identifier(
            configuration.uid
        ),
        bars_configuration_created=False,
        bars_configuration_uid=str(bars.uid) if bars is not None else "",
        signal_definition=definition,
        created=False,
        bars_configuration=bars,
    )


def _outcome(call: Callable[[], Any]) -> Any:
    """What ``call`` answered, or the exception it raised, so calls run together can each be kept
    or undone before the first failure is raised."""
    try:
        return call()
    except Exception as exc:  # noqa: BLE001 - the caller raises it
        return exc


def _together(
    *calls: Callable[[], Any],
) -> list[Any]:
    """Run ``calls`` together (``all_together``) and answer each one's outcome."""
    return all_together(*(lambda call=call: _outcome(call) for call in calls))


def _kept(outcome: Any) -> Any:
    return None if isinstance(outcome, Exception) else outcome


def _raise_first(outcomes: Iterable[Any]) -> None:
    for outcome in outcomes:
        if isinstance(outcome, Exception):
            raise outcome


@dataclass(frozen=True, slots=True, kw_only=True)
class CreateProvidedWeightsPortfolioPorts:
    """Dependencies of create_provided_weights_portfolio. The provider supplies its own storage and policies."""

    BarsConfigurationTable: type[Any]
    get_bar_configuration: Callable[..., Any]
    portfolio_bar_configuration_values: Callable[..., Any]
    stored_portfolio_bar_configuration: Callable[..., Any]
    rebalance_schedule: Any
    PortfolioConfigurationTable: type[Any]
    create_rebalance_configuration: Callable[..., Any]
    portfolio_configuration_values: Callable[..., Any]
    validate_portfolio_references: Callable[..., Any]
    create_signal_definition: Callable[..., Any]
    normalize_key: Callable[..., Any]
    account_signal_definition: Callable[..., Any]
    PortfolioConfiguration: type[Any]
    OwnTableWrites: type[Any]
    legacy_signal_key: Callable[..., Any]
    new_markets_uid: Callable[..., Any]
    require_assets: Callable[..., Any]
    discard_failed_creation: Callable[..., Any]
    portfolio_created_with_key: Callable[..., Any]
    publish_validated: Callable[..., Any]
    together: Callable[..., Any]
    upsert_portfolio_row: Callable[..., Any]
    default_feed: str
    default_adjustment: str


def create_provided_weights_portfolio(
    *,
    owner: AccountOwner,
    name: str,
    observations: Sequence[Mapping[str, Any]],
    key: str | None = None,
    rebalance_configuration_uid: Any | None = None,
    rebalance_configuration: Mapping[str, Any] | None = None,
    bars_configuration_uid: Any | None = None,
    bars_configuration: Mapping[str, Any] | None = None,
    description: str | None = None,
    upsample_frequency_id: str = "1d",
    intraday_bar_interpolation_rule: str = "ffill",
    valuation_column: str = "close",
    valuation_maximum_staleness_seconds: int = 86400,
    fail_on_missing_prices: bool = True,
    commission_fee: float = 0.00018,
    scheduled: bool = True,
    ports: CreateProvidedWeightsPortfolioPorts,
) -> ProvidedPortfolioCreation:
    """Create a portfolio from its first observation or a history (ADR 0024's route).

    The portfolio belongs to the account of the bars configuration the request gives inline or
    names, which the caller has checked the owner owns; it gets its own bars configuration with
    that profile, and a signal definition of that account whose key is its configuration UID, as
    its signal's key was.

    Calls that do not depend on each other go together, in four steps:

    1. **Read.** The assets, the named bars configuration, the named rebalance rule and, once the
       account is known, the portfolio an earlier create made with ``key``. Their errors come in
       the order the create checks them: the assets, the bars configuration, the key, the rule.
       Then the configuration row and its own bars configuration are validated, before anything
       is written.
    2. **Definition.** The signal definition, alongside an inline rebalance rule. The account's
       unique key makes a concurrent create with the same key fail here, before the signal or the
       `Portfolio` exists.
    3. **Publish and `Portfolio`.** The observations are published and the `Portfolio` row is
       created together, while the first rebalance is read from the calendar.
    4. **Configuration.** The configuration row, naming its definition and its `Portfolio`, and
       its own bars configuration, in one transaction. Until then a create with the same key finds
       no finished portfolio.

    A failure deletes everything this call stored, its signal's rows included, so a
    retry starts clean. Nothing it wrote is read back.

    The rebalance configuration is named, or given inline and created with the definition, as the
    bars configuration is; an inline one goes with the portfolio.

    ``key`` makes the create repeatable: it is the portfolio's signal definition key,
    unique in the account. A key the account already used answers the portfolio created with it
    (``created`` false) and creates and publishes nothing: the repeated ``observations`` are
    ignored. Without a key, the definition's key is the configuration UID, as before.
    """
    if (bars_configuration_uid is None) == (bars_configuration is None):
        raise ProvidedWeightsError(
            "invalid_bars_configuration",
            "Give either bars_configuration_uid or bars_configuration, not both.",
        )
    if (rebalance_configuration_uid is None) == (rebalance_configuration is None):
        raise ProvidedWeightsError(
            "invalid_rebalance_configuration",
            "Give either rebalance_configuration_uid or rebalance_configuration, not both.",
        )
    normalized = normalize_observations(observations)
    assets = _observation_assets(normalized)
    if key is not None:
        key = ports.normalize_key(key)
    profile = dict(bars_configuration) if bars_configuration is not None else None
    account_uid = profile.get("account_uid") if profile is not None else None

    # 1. Read. The assets' and the named bars' errors are raised as they come; the key's answer
    # and the rule's error wait for the checks before them.
    replay_read = key is not None and account_uid is not None
    reads: list[Callable[[], Any]] = [lambda: ports.require_assets(assets)]
    if bars_configuration_uid is not None:
        reads.append(lambda: ports.get_bar_configuration(bars_configuration_uid))
    if replay_read:
        reads.append(lambda: ports.portfolio_created_with_key(account_uid, key, owner=owner))
    if rebalance_configuration_uid is not None:
        reads.append(
            lambda: ports.validate_portfolio_references(
                rebalance_configuration_uid=uuid.UUID(str(rebalance_configuration_uid))
            )
        )
    outcomes = ports.together(*reads)
    _raise_first(outcomes[: 2 if bars_configuration_uid is not None else 1])
    answers = iter(outcomes[1:])
    named = next(answers) if bars_configuration_uid is not None else None
    replayed = next(answers) if replay_read else None
    named_rebalance = next(answers) if rebalance_configuration_uid is not None else None

    if profile is None:
        if named is None:
            raise LookupError(f"Bars configuration {bars_configuration_uid!s} does not exist.")
        if named.account_uid is None:
            raise ProvidedWeightsError(
                "invalid_bars_configuration",
                "Name a bars feed of an account; a portfolio's own configuration is its alone.",
            )
        account_uid = named.account_uid
        profile = {
            "frequency_id": named.frequency_id,
            "feed": named.feed,
            "adjustment": named.adjustment,
            "enabled": named.enabled,
            "scheduled": named.scheduled,
        }
    if account_uid is None:
        raise ProvidedWeightsError(
            "invalid_bars_configuration",
            "The bars configuration must name its account.",
        )
    if key is not None:
        if not replay_read:
            replayed = ports.portfolio_created_with_key(account_uid, key, owner=owner)
        _raise_first([replayed])
        if replayed is not None:
            return replayed
    _raise_first([named_rebalance])

    configuration_uid = ports.new_markets_uid()
    rebalance_uid = named_rebalance.uid if named_rebalance is not None else ports.new_markets_uid()
    signal_key = ports.legacy_signal_key(configuration_uid)
    configuration_values = ports.portfolio_configuration_values(
        uid=configuration_uid,
        name=name,
        description=description,
        account_uid=account_uid,
        signal_definition_uid=None,
        owner_gateway_uid=owner.gateway_uid,
        owner_user_uid=owner.user_uid,
        rebalance_configuration_uid=rebalance_uid,
        upsample_frequency_id=upsample_frequency_id,
        intraday_bar_interpolation_rule=intraday_bar_interpolation_rule,
        valuation_column=valuation_column,
        valuation_maximum_staleness_seconds=valuation_maximum_staleness_seconds,
        fail_on_missing_prices=fail_on_missing_prices,
        commission_fee=commission_fee,
        scheduled=scheduled,
    )
    own_bars_values = ports.portfolio_bar_configuration_values(
        portfolio_configuration_uid=configuration_uid,
        name=profile.get("name") or (configuration_values["name"] + OWN_BARS_SUFFIX)[:255],
        description=profile.get("description"),
        frequency_id=profile.get("frequency_id") or "1d",
        feed=profile.get("feed") or ports.default_feed,
        adjustment=profile.get("adjustment") or ports.default_adjustment,
        enabled=profile.get("enabled", True),
        scheduled=profile.get("scheduled", True),
    )

    definition: Any | None = None
    portfolio_row: Any = None
    rebalance: Any = None
    try:
        # 2. Definition. The signal keeps the configuration UID as its key; the definition takes
        # the caller's key when one is given, which was read in step 1 or is new.
        writes: list[Callable[[], Any]] = [
            lambda: ports.create_signal_definition(
                account_uid=account_uid,
                key=key if key is not None else signal_key,
                name=configuration_values["name"],
                description=description,
                signal_key=signal_key,
                key_checked=True,
            )
        ]
        if rebalance_configuration is not None:
            writes.append(
                lambda: ports.create_rebalance_configuration(
                    **dict(rebalance_configuration),
                    uid=rebalance_uid,
                    portfolio_configuration_uid=configuration_uid,
                )
            )
        outcomes = ports.together(*writes)
        definition = _kept(outcomes[0])
        if rebalance_configuration is not None:
            rebalance = _kept(outcomes[1])
        _raise_first(outcomes)
        rule = named_rebalance if named_rebalance is not None else rebalance

        # 3. Publish and `Portfolio`. The first rebalance is read from the calendar alongside them,
        # and a failed read fails the create like any other step.
        outcomes = ports.together(
            lambda: ports.publish_validated(
                definition.signal_key,
                normalized,
                assets,
                description=description,
                metadata_description=_signal_description(definition),
                new_signal=True,
            ),
            lambda: ports.upsert_portfolio_row(configuration_uid, rule),
            lambda: ports.rebalance_schedule.first_rebalance_at(
                rule, starts_at=next(iter(normalized))
            ),
        )
        published, portfolio_row, first_rebalance = (_kept(outcome) for outcome in outcomes)
        _raise_first(outcomes)

        # 4. Configuration, with its own bars configuration, which names it.
        configuration_values.update(
            signal_definition_uid=definition.uid,
            portfolio_uid=uuid.UUID(str(portfolio_row.uid)),
        )
        ports.OwnTableWrites().insert(
            ports.PortfolioConfigurationTable, [configuration_values]
        ).insert(ports.BarsConfigurationTable, [own_bars_values]).run()
    except Exception:
        ports.discard_failed_creation(definition, portfolio_row, rebalance)
        # Two creates with one key. Only the loser of the definition insert may recover.
        if (
            key is not None
            and definition is None
            and ports.account_signal_definition(account_uid, key) is not None
        ):
            existing = ports.portfolio_created_with_key(account_uid, key, owner=owner)
            if existing is not None:
                return existing
        raise
    own_bars = ports.stored_portfolio_bar_configuration(own_bars_values)
    return ProvidedPortfolioCreation(
        configuration=ports.PortfolioConfiguration.model_validate(configuration_values),
        published=published,
        portfolio_uid=str(portfolio_row.uid),
        portfolio_unique_identifier=str(portfolio_row.unique_identifier),
        bars_configuration_created=True,
        bars_configuration_uid=str(own_bars.uid),
        signal_definition=definition,
        rebalance_configuration_created=rebalance is not None,
        rebalance_configuration=rule,
        bars_configuration=own_bars,
        first_rebalance_at=first_rebalance,
    )
