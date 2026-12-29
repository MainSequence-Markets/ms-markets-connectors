"""Resolve the portfolio workspace with batched references, job state, observed weights and performance."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from ms_markets_connectors.contracts.resources import (
    PortfolioJobRunAcceptedResponse,
    PortfolioJobRunResponse,
    PortfolioRebalanceConfigurationResponse,
    PublishedWeightsResponse,
    SignalObservationAssetResponse,
    SignalObservationsResponse,
)
from ms_markets_connectors.providers.identity import Venue
from ms_markets_connectors.services.markets import all_together

logger = logging.getLogger(__name__)


def _responses(
    rows: list[Any],
    *,
    rebalance_configurations: Mapping[str, Any] | None = None,
    definitions: Mapping[str, Any] | None = None,
    own_bars: Mapping[str, Any] | None = None,
    portfolio_bar_configurations: Callable[..., Any],
    signal_definitions_by_uids: Callable[..., Any],
    PortfolioConfigurationResponse: type[Any],
    configuration_job_state: Callable[..., Any],
    job_fields: Callable[..., Any],
    portfolio_signal_uid: Callable[..., Any],
    rebalance_configurations_by_uids: Callable[..., Any],
) -> list[Any]:
    """Shape configuration rows, with one read per kind of what they name.

    A caller that already holds a kind (a create, which just wrote them) passes it, keyed by UID
    (``own_bars`` by configuration UID), and that kind is not read.
    """
    if not rows:
        return []
    state = configuration_job_state("portfolio", [row.uid for row in rows])
    if rebalance_configurations is None:
        rebalance_uids = list(dict.fromkeys(str(row.rebalance_configuration_uid) for row in rows))
        rebalance_configurations = rebalance_configurations_by_uids(rebalance_uids)
    if definitions is None:
        definitions = signal_definitions_by_uids(row.signal_definition_uid for row in rows)
    if own_bars is None:
        own_bars = portfolio_bar_configurations([row.uid for row in rows])
    responses: list[Any] = []
    for row in rows:
        rebalance_configuration = rebalance_configurations.get(str(row.rebalance_configuration_uid))
        if rebalance_configuration is None:
            raise RuntimeError(
                f"Portfolio configuration {row.uid!s} has an unresolved required relationship."
            )
        # The owner pair stays internal: it can name a gateway's person.
        values = row.model_dump(mode="json", exclude={"owner_gateway_uid", "owner_user_uid"})
        bars = own_bars.get(str(row.uid))
        definition = definitions.get(str(row.signal_definition_uid))
        responses.append(
            PortfolioConfigurationResponse.model_validate(
                {
                    **values,
                    "adopted": row.adopted,
                    "bars_configuration_uid": (
                        str(bars.uid) if bars is not None else values.get("bars_configuration_uid")
                    ),
                    "signal_uid": portfolio_signal_uid(row, definitions=definitions),
                    "key": definition.key if definition is not None else None,
                    "rebalance_strategy": rebalance_configuration.strategy,
                    **job_fields(
                        state.job,
                        state.latest_runs.get(str(row.uid)),
                        dispatcher=state.dispatcher,
                    ),
                }
            )
        )
    return responses


@dataclass(frozen=True, slots=True, kw_only=True)
class GetConfigurationDetailPorts:
    """Dependencies of get_configuration_detail. The provider supplies its own storage and policies."""

    get_account_registration: Callable[..., Any]
    get_bar_configuration: Callable | None
    portfolio_bar_configuration: Callable[..., Any]
    ended_portfolio_account_uid: Callable[..., Any]
    provided_portfolio_unique_identifier: Callable[..., Any]
    portfolio_rebalance_times: Callable[..., Any]
    assets_for_signals: Callable[..., Any]
    read_signal_observation_bounds: Callable[..., Any]
    PortfolioConfigurationDetailResponse: type[Any]
    get_portfolio_configuration: Callable[..., Any]
    get_rebalance_configuration: Callable[..., Any]
    read_portfolio_history: Callable[..., Any]
    responses: Callable[..., Any]
    venue: Venue


def get_configuration_detail(
    configuration_uid: str, *, observation_limit: int, ports: GetConfigurationDetailPorts
) -> Any | None:
    """Resolve all business-facing portfolio detail and its latest value history."""
    row = ports.get_portfolio_configuration(configuration_uid)
    if row is None:
        return None
    base = ports.responses([row])[0]
    rebalance_configuration = ports.get_rebalance_configuration(row.rebalance_configuration_uid)
    bars_configuration = (
        ports.portfolio_bar_configuration(row.uid)
        if ports.get_bar_configuration is None or row.adopted
        else ports.get_bar_configuration(row.bars_configuration_uid)
    )
    if rebalance_configuration is None or bars_configuration is None:
        raise RuntimeError(
            f"Portfolio configuration {configuration_uid!s} has an unresolved required relationship."
        )

    bounds = ports.read_signal_observation_bounds(signal_uid=base.signal_uid)
    provided_weights = {
        "signal_uid": base.signal_uid,
        "first_observation_at": bounds.first_observation_at,
        "last_observation_at": bounds.last_observation_at,
        "asset_count": len(ports.assets_for_signals([base.signal_uid])),
    }
    # The portfolio's account runs its bars; before adoption, its former feed's did.
    account_uid = ports.ended_portfolio_account_uid(row)
    bars_account = ports.get_account_registration(str(account_uid)) if account_uid else None
    if bars_account is None:
        raise RuntimeError(
            f"Portfolio detail references missing {ports.venue.title} account {account_uid}."
        )
    asset_count: int | None
    if bars_configuration.asset_source == "assets":
        asset_count = len(bars_configuration.asset_uids)
        asset_source_name = f"{asset_count} explicitly selected registered assets"
    elif bars_configuration.asset_source == "portfolios":
        asset_count = None
        asset_source_name = "Every asset the portfolio's signal has published"
    else:
        asset_count = None
        asset_source_name = (
            f"Latest holdings for {bars_account['account_name']} within the trailing 30 days"
        )

    # When its weights take effect, read while the value history is.
    history, times = all_together(
        lambda: ports.read_portfolio_history(
            configuration_uid=configuration_uid,
            observation_limit=observation_limit,
        ),
        lambda: ports.portfolio_rebalance_times(
            rebalance_configuration,
            first_observation_at=bounds.first_observation_at,
            last_observation_at=bounds.last_observation_at,
            portfolio_identifier=(
                ports.provided_portfolio_unique_identifier(row.uid)
                if row.portfolio_uid is not None
                else None
            ),
        ),
    )
    observations = [
        {
            "time_index": observation.time_index,
            "close": observation.close,
            "period_return": observation.period_return,
            "calculated_close": observation.calculated_close,
            "close_time": observation.close_time,
            "cumulative_return": observation.cumulative_return,
            "drawdown": observation.drawdown,
        }
        for observation in history.observations
    ]
    performance = history.performance
    if performance is None:
        raise RuntimeError("Portfolio history did not include performance statistics.")
    latest_observation = history.observations[-1] if history.observations else None
    latest_close = (
        latest_observation.close
        if latest_observation is not None and latest_observation.close is not None
        else (latest_observation.calculated_close if latest_observation is not None else None)
    )
    return ports.PortfolioConfigurationDetailResponse.model_validate(
        {
            **base.model_dump(mode="json"),
            "first_rebalance_at": times.first_rebalance_at,
            "first_rebalance_recorded": times.first_rebalance_recorded,
            "weights_effective_at": times.weights_effective_at,
            "weights_effective_recorded": times.weights_effective_recorded,
            "provided_weights": provided_weights,
            "linked_bars": {
                "name": bars_configuration.name,
                "description": bars_configuration.description,
                "enabled": bars_configuration.enabled,
                "scheduled": bars_configuration.scheduled,
                "account_name": bars_account["account_name"],
                "account_environment": "paper" if bars_account["is_paper"] else "live",
                "asset_source": bars_configuration.asset_source,
                "asset_source_name": asset_source_name,
                "asset_count": asset_count,
                "frequency_id": bars_configuration.frequency_id,
                "feed": bars_configuration.feed,
                "adjustment": bars_configuration.adjustment,
            },
            "linked_rebalance": {
                "name": rebalance_configuration.name,
                "description": rebalance_configuration.description,
                "strategy": rebalance_configuration.strategy,
                "calendar_identifier": rebalance_configuration.calendar_identifier,
                "session_label": rebalance_configuration.session_label,
                "rebalance_event": rebalance_configuration.rebalance_event,
                "event_offset_seconds": rebalance_configuration.event_offset_seconds,
                "rebalance_cadence": rebalance_configuration.rebalance_cadence,
                "rebalance_weekday": rebalance_configuration.rebalance_weekday,
            },
            "canonical_portfolio": {
                "materialized": history.materialized,
                "description": history.description,
                "calendar_name": history.calendar_name,
                "calendar_type": history.calendar_type,
                "calendar_timezone": history.calendar_timezone,
                "calendar_valid_from": history.calendar_valid_from,
                "calendar_valid_to": history.calendar_valid_to,
                "backtest_price_column": history.backtest_price_column,
                "observation_count": len(observations),
                "total_observation_count": history.total_observation_count,
                "history_window_truncated": (history.total_observation_count > len(observations)),
                "latest_observation_at": (
                    latest_observation.time_index if latest_observation is not None else None
                ),
                "latest_close": latest_close,
                "latest_period_return": (
                    latest_observation.period_return if latest_observation is not None else None
                ),
                "performance": {
                    "methodology": performance.methodology,
                    "frequency": performance.frequency,
                    "annualization_factor": performance.annualization_factor,
                    "risk_free_rate": performance.risk_free_rate,
                    "observation_count": performance.observation_count,
                    "return_observation_count": performance.return_observation_count,
                    "period_start": performance.period_start,
                    "period_end": performance.period_end,
                    "total_return": performance.total_return,
                    "annualized_return": performance.annualized_return,
                    "annualized_volatility": performance.annualized_volatility,
                    "sharpe_ratio": performance.sharpe_ratio,
                    "sortino_ratio": performance.sortino_ratio,
                    "max_drawdown": performance.max_drawdown,
                    "calmar_ratio": performance.calmar_ratio,
                    "best_period_return": performance.best_period_return,
                    "worst_period_return": performance.worst_period_return,
                    "positive_period_ratio": performance.positive_period_ratio,
                },
                "observations": observations,
            },
        }
    )


def _first_rebalance(
    created: Any, *, configuration_rebalance_times: Callable[..., Any]
) -> tuple[Any, bool]:
    """A create's first rebalance and whether it is recorded.

    A create that created computed it with its publication, and no run can have recorded it yet.
    One that answered the portfolio a key already made reads it, with what Markets holds.
    """
    if created.created:
        return created.first_rebalance_at, False

    times = configuration_rebalance_times(
        created.configuration,
        rebalance=created.rebalance_configuration,
        weights_effective=False,
    )
    return times.first_rebalance_at, times.first_rebalance_recorded


def _created_response(created: Any, *, responses: Callable[..., Any]) -> Any:
    """A create's configuration, answered from what it wrote: only the Job state is read."""
    configuration = created.configuration
    rebalance = created.rebalance_configuration
    bars = created.bars_configuration
    return responses(
        [configuration],
        rebalance_configurations=(
            {str(rebalance.uid): rebalance} if rebalance is not None else None
        ),
        definitions={str(created.signal_definition.uid): created.signal_definition},
        own_bars={str(configuration.uid): bars} if bars is not None else None,
    )[0]


def _held_inputs(
    created: Any, *, HeldPortfolioInputs: type[Any], SignalObservationBounds: type[Any]
) -> Any:
    """What a create wrote, which its first run's preflight does not read again."""
    published = created.published
    return HeldPortfolioInputs(
        rebalance_configurations={
            str(created.rebalance_configuration.uid): created.rebalance_configuration
        },
        bars_configurations={str(created.configuration.uid): created.bars_configuration},
        definitions={str(created.signal_definition.uid): created.signal_definition},
        # The signal is the create's own, so what it published is all it holds.
        signal_bounds={
            published.signal_uid: SignalObservationBounds(
                signal_uid=published.signal_uid,
                first_observation_at=published.first_observed_at,
                last_observation_at=published.last_observed_at,
            )
        },
    )


def _start_first_run(
    created: Any,
    *,
    accepted_run: Callable[..., Any],
    launch_portfolio_job: Callable[..., Any],
    held_inputs: Callable[..., Any],
) -> tuple[PortfolioJobRunAcceptedResponse | None, str | None]:
    """Start a new portfolio's first run, as actions/run does.

    The portfolio already exists, so a run that does not start never fails the create: the answer
    says why, in the connector's own words, and the scheduled run covers it. Its preflight uses
    what the create wrote and reads none of it back.
    """
    try:
        return (
            PortfolioJobRunAcceptedResponse.model_validate(
                accepted_run(
                    launch_portfolio_job(
                        created.configuration.uid,
                        configuration=created.configuration,
                        held=held_inputs(created),
                    )
                )
            ),
            None,
        )
    except (LookupError, ValueError) as exc:
        reason = str(exc)
    except Exception as exc:  # noqa: BLE001 - the portfolio exists; the answer says why
        reason = f"The portfolio Job could not be started ({type(exc).__name__})."
    logger.warning("A created portfolio's first run did not start: %s", reason)
    return None, f"{reason} The scheduled run covers it."


def _published_response(configuration_uid: Any, published: Any) -> PublishedWeightsResponse:
    return PublishedWeightsResponse(
        configuration_uid=str(configuration_uid),
        signal_uid=published.signal_uid,
        observation_count=published.observation_count,
        asset_count=published.asset_count,
        first_observed_at=published.first_observed_at,
        last_observed_at=published.last_observed_at,
    )


def observations_response(configuration_uid: Any, matrix: Any) -> SignalObservationsResponse:
    """A portfolio's signal observation matrix as the API answers it."""
    assets = [
        SignalObservationAssetResponse(
            asset_identifier=asset.asset_identifier,
            symbol=asset.symbol,
            name=asset.name,
            weights=list(asset.weights),
        )
        for asset in matrix.assets
    ]
    return SignalObservationsResponse(
        configuration_uid=str(configuration_uid),
        signal_uid=matrix.signal_uid,
        observation_count=len(matrix.time_indexes),
        asset_count=len(assets),
        time_indexes=list(matrix.time_indexes),
        assets=assets,
    )


def configuration_weights(
    configuration_uid: str,
    *,
    limit: int,
    read_signal_observation_matrix: Callable[..., Any],
    get_portfolio_configuration: Callable[..., Any],
    portfolio_signal_uid: Callable[..., Any],
) -> SignalObservationsResponse:
    """The stored observations of a portfolio's provided weights, newest first."""
    row = get_portfolio_configuration(configuration_uid)
    if row is None:
        raise LookupError(f"Portfolio configuration {configuration_uid!s} does not exist.")
    matrix = read_signal_observation_matrix(
        signal_uid=portfolio_signal_uid(row),
        observation_limit=limit,
    )
    return observations_response(row.uid, matrix)


def configuration_runs(
    configuration_uid: str,
    *,
    limit: int,
    provided_portfolio_unique_identifier: Callable[..., Any],
    portfolio_rebalance_times: Callable[..., Any],
    run_first_rebalance: Callable[..., Any],
    read_signal_observation_bounds: Callable[..., Any],
    get_portfolio_configuration: Callable[..., Any],
    get_rebalance_configuration: Callable[..., Any],
    list_configuration_runs: Callable[..., Any],
    portfolio_signal_uid: Callable[..., Any],
) -> list[PortfolioJobRunResponse]:
    """The configuration's newest runs, each with the first rebalance as it saw it.

    The runs, the portfolio's rebalance configuration and its signal's bounds are read together;
    the first rebalance and what Markets holds of it are read only when a run succeeded. A run
    that succeeded says whether it started at or after that rebalance and whether Markets holds
    its weights, as the run's summary says; any other run has none.
    """
    row = get_portfolio_configuration(configuration_uid)
    if row is None:
        raise LookupError(f"Portfolio configuration {configuration_uid!s} does not exist.")
    runs, rebalance, bounds = all_together(
        lambda: list_configuration_runs(row, kind="portfolio", limit=limit),
        lambda: get_rebalance_configuration(row.rebalance_configuration_uid),
        lambda: read_signal_observation_bounds(signal_uid=portfolio_signal_uid(row)),
    )
    times = None
    if rebalance is not None and any(run.status == "SUCCEEDED" for run in runs):
        times = portfolio_rebalance_times(
            rebalance,
            first_observation_at=bounds.first_observation_at,
            last_observation_at=bounds.last_observation_at,
            portfolio_identifier=(
                provided_portfolio_unique_identifier(row.uid)
                if row.portfolio_uid is not None
                else None
            ),
            weights_effective=False,
        )
    responses: list[PortfolioJobRunResponse] = []
    for run in runs:
        # A tick's run carries every configuration in ``command_args``; ``configuration_uids``
        # stays internal.
        values = {key: value for key, value in asdict(run).items() if key != "configuration_uids"}
        first_rebalance = (
            run_first_rebalance(
                rebalance,
                times=times,
                status=run.status,
                started_at=run.execution_start,
            )
            if times is not None
            else None
        )
        responses.append(
            PortfolioJobRunResponse.model_validate({**values, "first_rebalance": first_rebalance})
        )
    return responses


def _rebalance_response(
    row: Any,
) -> PortfolioRebalanceConfigurationResponse:
    """Convert the storage-domain model into the API response contract."""
    return PortfolioRebalanceConfigurationResponse.model_validate(row.model_dump(mode="json"))
