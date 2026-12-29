"""Publication and reads through the public Markets portfolio recipes."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .markets import batches


def _utc(value: Any) -> dt.datetime | None:
    """A timezone-aware time in UTC, or None for a missing one (``None``, ``NaT``)."""
    import pandas as pd

    if value is None or value is pd.NaT:
        return None
    if isinstance(value, pd.Timestamp):
        value = value.to_pydatetime()
    if not isinstance(value, dt.datetime):
        text = str(value).strip()
        if not text:
            return None
        value = dt.datetime.fromisoformat(text)
    if value.tzinfo is None or value.utcoffset() is None:
        raise RuntimeError("Markets returned a series time without a timezone.")
    return value.astimezone(dt.UTC)


def _number(value: Any) -> float | None:
    """A float, or None for a missing one (``None``, ``NaN``)."""
    import math

    if value is None:
        return None
    number = float(value)
    return None if math.isnan(number) else number


class SignalWeightsRefused(Exception):
    """Markets refused a publication of signal weights; nothing was written.

    ``reason`` is ``unknown_asset`` (an asset Markets has not registered) or ``refused`` (any
    other refusal of the observations: a time at or before the signal's last stored one, a
    different row at a stored time, a value the series cannot store). ms-markets refuses all of
    those with ``ValueError`` (or ``TypeError``), so the caller tells a time conflict apart by
    the signal's stored last time, never by the wording. Markets' message, which can quote
    values, is kept only as the cause.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def publish_signal_weights(
    signal_uid: str,
    observations: Mapping[dt.datetime, Mapping[str, float]],
    *,
    description: str | None,
) -> None:
    """Publish one or more observations of one signal (``recipes.publish_signal_weights``).

    Calls ``publish_signal_weights(signal_uid, {UTC datetime: {asset_identifier: weight}},
    description=description)``. Markets creates the signal's ``SignalMetadata`` with
    ``description`` on its first publication (its manager is the caller, ms-markets ADR 0060
    decision 4) and updates the description when it differs, writes an asset dropped since the
    last observation at 0, and refuses the whole call, writing nothing, for an observation at or
    before the last stored one that differs from it. Its ``SignalPublication`` answer is not
    read: the caller answers what it validated and sent.

    Refusals: ``LookupError`` (an unknown asset, ``services/series.py``
    ``_require_registered_assets``) is ``SignalWeightsRefused("unknown_asset")``; ``ValueError``
    and ``TypeError`` (``MarketsConflictError`` included) are ``SignalWeightsRefused("refused")``.
    ``PermissionError`` (``MarketsAccessError``: this application is not the signal's manager)
    and any other error propagate unchanged.
    """
    from msm_portfolios.recipes import publish_signal_weights as recipe

    try:
        recipe(
            str(signal_uid),
            {time: dict(weights) for time, weights in observations.items()},
            description=description,
        )
    except PermissionError:
        raise
    except LookupError as exc:
        raise SignalWeightsRefused("unknown_asset") from exc
    except (TypeError, ValueError) as exc:
        raise SignalWeightsRefused("refused") from exc


@dataclass(frozen=True, slots=True)
class SignalObservationBounds:
    """The first and last stored observation times of one signal; None before its first."""

    signal_uid: str
    first_observation_at: dt.datetime | None
    last_observation_at: dt.datetime | None


def signal_bounds(signal_uids: Iterable[str]) -> dict[str, SignalObservationBounds]:
    """First and last observation of several signals (``recipes.signal_history``).

    Calls ``signal_history(batch)`` once per ``MARKETS_BATCH_SIZE`` signals; its answer's
    ``bounds`` maps each signal to a ``SeriesBounds`` (``first_time``, ``last_time``,
    ``row_count``). Every signal asked for is answered, with no bounds when Markets has none.
    Refusals propagate.
    """
    from msm_portfolios.recipes import signal_history

    values = list(dict.fromkeys(str(uid) for uid in signal_uids))
    bounds = {
        uid: SignalObservationBounds(uid, first_observation_at=None, last_observation_at=None)
        for uid in values
    }
    for batch in batches(values):
        for uid, item in signal_history(batch).bounds.items():
            if str(uid) in bounds:
                bounds[str(uid)] = SignalObservationBounds(
                    signal_uid=str(uid),
                    first_observation_at=_utc(item.first_time),
                    last_observation_at=_utc(item.last_time),
                )
    return bounds


@dataclass(frozen=True, slots=True)
class LatestSignalObservations:
    """A signal's latest observations: times oldest first, each asset's weights aligned to them."""

    signal_uid: str
    time_indexes: tuple[dt.datetime, ...]
    weights: dict[str, tuple[float, ...]]


def latest_signal_observations(signal_uid: str, *, limit: int) -> LatestSignalObservations:
    """The latest ``limit`` observations of one signal, every asset of each (``signal_history``).

    Calls ``signal_history([signal_uid], latest=limit)``; its answer's ``latest[signal_uid]`` is a
    time (rows, UTC) by asset (columns) ``DataFrame``, oldest first, empty when the signal has
    no observation. An observation is one distinct time and is never cut short by its number of
    assets. A weight missing at a time (an asset before its first observation) is NaN and is
    answered here as 0, as an asset the signal leaves out is held at zero. Refusals propagate.
    """
    from msm_portfolios.recipes import signal_history

    uid = str(signal_uid)
    frame = signal_history([uid], latest=int(limit)).latest.get(uid)
    if frame is None or frame.empty:
        return LatestSignalObservations(signal_uid=uid, time_indexes=(), weights={})
    frame = frame.sort_index()
    return LatestSignalObservations(
        signal_uid=uid,
        time_indexes=tuple(_utc(value) for value in frame.index),
        weights={
            str(asset): tuple(_number(value) or 0.0 for value in frame[asset].tolist())
            for asset in frame.columns
        },
    )


@dataclass(frozen=True, slots=True)
class PortfolioValuesPage:
    """A portfolio's latest values, newest first, and how many it has in all."""

    rows: list[dict[str, Any]]
    total_count: int


def portfolio_values(portfolio_identifier: str, *, limit: int) -> PortfolioValuesPage:
    """A portfolio's latest ``limit`` values, newest first (``recipes.portfolio_history``).

    Calls ``portfolio_history(portfolio_identifier, limit=limit)``, by the portfolio's
    ``unique_identifier``. Its answer's ``values`` is a ``DataFrame`` newest first, indexed by
    ``time_index`` and ``portfolio_identifier``, with ``close``, ``return``,
    ``calculated_close`` and ``close_time``; ``count`` is every value the portfolio has. Answered
    here as rows with ``period_return`` for ``return`` and None for a missing value. Refusals
    propagate.
    """
    from msm_portfolios.recipes import portfolio_history

    answer = portfolio_history(str(portfolio_identifier), limit=int(limit))
    frame = answer.values.reset_index() if not answer.values.empty else None
    rows = [
        {
            "time_index": _utc(row.get("time_index")),
            "close": _number(row.get("close")),
            "period_return": _number(row.get("return")),
            "calculated_close": _number(row.get("calculated_close")),
            "close_time": _utc(row.get("close_time")),
        }
        for row in ([] if frame is None else frame.to_dict(orient="records"))
    ]
    return PortfolioValuesPage(rows=rows, total_count=int(answer.count or 0))


def portfolio_weights_as_of(
    portfolio_identifiers: Iterable[str], *, at: dt.datetime
) -> dict[str, dict[str, float]]:
    """Each portfolio's latest weights at or before ``at`` (``recipes.weights_as_of``).

    Calls ``weights_as_of(batch, at=at)`` once per ``MARKETS_BATCH_SIZE`` portfolios, by
    ``unique_identifier``. Its answer is a ``DataFrame`` indexed by ``time_index``,
    ``portfolio_identifier`` and ``asset_identifier`` with a ``weight`` column; a portfolio with
    no weights by then has no rows and is absent here. A missing weight is left out. Refusals
    propagate.
    """
    from msm_portfolios.recipes import weights_as_of

    weights: dict[str, dict[str, float]] = {}
    for batch in batches(str(identifier) for identifier in portfolio_identifiers):
        frame = weights_as_of(batch, at=at)
        if frame is None or frame.empty:
            continue
        for row in frame.reset_index().to_dict(orient="records"):
            weight = _number(row.get("weight"))
            if weight is not None:
                legs = weights.setdefault(str(row["portfolio_identifier"]), {})
                legs[str(row["asset_identifier"])] = weight
    return weights


def portfolio_weights_bounds(portfolio_identifier: str) -> Any:
    """The first and last time and row count of the portfolio's weights in Markets
    (``PortfolioWeightsSeries.bounds``); the times are None without rows."""
    from msm_portfolios.api import PortfolioWeightsSeries

    (bounds,) = PortfolioWeightsSeries.bounds([str(portfolio_identifier)])
    return bounds


def portfolio_weights_recorded(portfolio_identifier: str) -> bool:
    """Whether Markets holds any weights of the portfolio (``PortfolioWeightsSeries.bounds``)."""
    return int(portfolio_weights_bounds(portfolio_identifier).row_count or 0) > 0


def publish_portfolio_weights(portfolio_identifier: str, rows: list[dict[str, Any]]) -> Any:
    """Publish fixed weights of one portfolio (``PortfolioWeightsSeries.publish``).

    Each row has ``time_index``, ``portfolio_identifier``, ``asset_identifier`` and ``weight``.
    The lifecycle check publishes its fixed-weight portfolios this way (ADR 0031); Markets'
    answer is returned as it is. Refusals propagate.
    """
    from msm_portfolios.api import PortfolioWeightsSeries

    return PortfolioWeightsSeries.publish(str(portfolio_identifier), rows)


def portfolio_series_bounds(
    portfolio_identifiers: Iterable[str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Each portfolio's weights and values bounds, keyed by ``unique_identifier``.

    Calls ``PortfolioWeightsSeries.bounds`` and ``PortfolioValuesSeries.bounds`` once each; every
    bound carries ``row_count`` and ``first_time``. Refusals propagate.
    """
    from msm_portfolios.api import PortfolioValuesSeries, PortfolioWeightsSeries

    identifiers = [str(identifier) for identifier in portfolio_identifiers]
    weights = {str(bounds.key): bounds for bounds in PortfolioWeightsSeries.bounds(identifiers)}
    values = {str(bounds.key): bounds for bounds in PortfolioValuesSeries.bounds(identifiers)}
    return weights, values


@dataclass(frozen=True, slots=True)
class PortfolioRunAnswer:
    """What a portfolio run wrote, as Markets answered it."""

    portfolio_uid: str
    portfolio_unique_identifier: str
    # Rows published per series: ``weights`` and ``values``.
    written: dict[str, int]
    first_rebalance: bool


class _ConfigurationPortfolio:
    """The ``portfolio_resolver`` ``run_portfolio`` asks for the run's ``Portfolio`` row.

    ms-markets calls ``get_or_create_from_configuration_hash`` with the configuration's hash
    (``time_index/portfolio_identity.py``); this application's portfolio is identified by its
    configuration UID, not by that hash, so the row is ``Portfolio.upsert`` of the given
    ``unique_identifier`` on the given calendar, created when it does not exist.
    """

    def __init__(self, unique_identifier: str, calendar_uid: Any) -> None:
        self.unique_identifier = unique_identifier
        self.calendar_uid = calendar_uid

    def get_or_create_from_configuration_hash(self, **_: Any) -> Any:
        from msm.api.portfolios import Portfolio

        return Portfolio.upsert(
            unique_identifier=self.unique_identifier, calendar_uid=self.calendar_uid
        )


def run_portfolio(
    portfolio_configuration: Any,
    *,
    unique_identifier: str,
    calendar_uid: Any,
    portfolio_description: str,
    rebalance_output_table: Any,
    event_ledger_output_table: Any,
) -> PortfolioRunAnswer:
    """Run one portfolio's chain and publish it (``recipes.run_portfolio``).

    Calls ``run_portfolio(portfolio_configuration, rebalance_output_table=...,
    event_ledger_output_table=..., portfolio_resolver=..., portfolio_description=...)``.
    ms-markets refuses, with ``ValueError``, a portfolio its ``portfolio_preflight`` finds not
    ready; runs the ledger's graph in one MetaTables invocation: the valuation source (this
    application's interpolated prices) and the rebalance strategy's declared inputs (calendar
    events), then the rebalance state and the ledger (both into this application's private
    tables); publishes the weights and the values the ledger projects (ms-markets ADR 0065);
    reads the signal's weights by its ``signal_uid`` only; and records the signal on the
    ``Portfolio`` row. The row itself is this application's ``unique_identifier`` on
    ``calendar_uid`` (``_ConfigurationPortfolio``).

    Its ``PortfolioRun`` answer gives the ``portfolio`` row, the ``SeriesPublication`` of the
    weights and of the values (None when nothing was new) and ``first_rebalance`` (this run made
    the first). Refusals propagate.
    """
    from msm_portfolios.recipes import run_portfolio as recipe

    answer = recipe(
        portfolio_configuration,
        rebalance_output_table=rebalance_output_table,
        event_ledger_output_table=event_ledger_output_table,
        portfolio_resolver=_ConfigurationPortfolio(unique_identifier, calendar_uid),
        portfolio_description=portfolio_description,
    )
    return _answer(answer, unique_identifier)


def _answer(run: Any, unique_identifier: str) -> PortfolioRunAnswer:
    return PortfolioRunAnswer(
        portfolio_uid=str(run.portfolio.uid),
        portfolio_unique_identifier=str(run.portfolio.unique_identifier or unique_identifier),
        written={
            "weights": 0 if run.weights is None else int(run.weights.written),
            "values": 0 if run.values is None else int(run.values.written),
        },
        first_rebalance=bool(run.first_rebalance),
    )


@dataclass(frozen=True, slots=True)
class PortfolioRunEntry:
    """One portfolio of a ``run_portfolios`` call: its configuration and its ``Portfolio`` row."""

    portfolio_configuration: Any
    unique_identifier: str
    calendar_uid: Any


class _ConfigurationPortfolios:
    """The one ``portfolio_resolver`` ``run_portfolios`` asks for each run's ``Portfolio`` row.

    ms-markets passes each configuration's hash (``time_index/portfolio_identity.py``); each hash
    names one entry, whose row is ``Portfolio.upsert`` of its ``unique_identifier`` on its
    ``calendar_uid``, as ``_ConfigurationPortfolio`` does for one run.
    """

    def __init__(self, by_hash: Mapping[str, PortfolioRunEntry]) -> None:
        self._by_hash = dict(by_hash)

    def get_or_create_from_configuration_hash(
        self, *, portfolio_configuration_hash: str, **_: Any
    ) -> Any:
        from msm.api.portfolios import Portfolio

        entry = self._by_hash.get(str(portfolio_configuration_hash))
        if entry is None:
            raise LookupError("The run asked for a portfolio it was not given.")
        return Portfolio.upsert(
            unique_identifier=entry.unique_identifier, calendar_uid=entry.calendar_uid
        )


def run_portfolios(
    entries: Sequence[PortfolioRunEntry],
    *,
    rebalance_output_table: Any,
    event_ledger_output_table: Any,
) -> list[PortfolioRunAnswer | BaseException]:
    """Run several portfolios in one MetaTables invocation and publish each (``recipes.run_portfolios``).

    Calls ``run_portfolios(configurations, rebalance_output_table=...,
    event_ledger_output_table=..., portfolio_resolver=...)``: every portfolio's ledger is a head
    of one joined graph, so a node several of them share runs once, and the run never waits for
    another process. Each portfolio is answered in the order given, with its
    ``PortfolioRunAnswer`` or with what stopped it: its preflight's refusal, its own node's error,
    a dependency's or its publication's. One portfolio's failure never stops the others.

    Two entries whose configurations hash the same ask the resolver the same question, so they
    go in separate calls; every other entry shares the first.
    """
    from msm_portfolios.recipes import run_portfolios as recipe
    from msm_portfolios.time_index.portfolio_identity import compute_portfolio_configuration_hash

    hashes = [compute_portfolio_configuration_hash(e.portfolio_configuration) for e in entries]
    rounds: list[dict[str, int]] = []
    for position, configuration_hash in enumerate(hashes):
        target = next((r for r in rounds if configuration_hash not in r), None)
        if target is None:
            target = {}
            rounds.append(target)
        target[configuration_hash] = position
    answers: list[PortfolioRunAnswer | BaseException | None] = [None] * len(entries)
    for positions in rounds:
        ordered = list(positions.values())
        runs = recipe(
            [entries[position].portfolio_configuration for position in ordered],
            rebalance_output_table=rebalance_output_table,
            event_ledger_output_table=event_ledger_output_table,
            portfolio_resolver=_ConfigurationPortfolios(
                {hashes[position]: entries[position] for position in ordered}
            ),
        )
        for failure in runs.failed:
            answers[ordered[failure.position]] = failure.error
        by_identifier = {str(run.portfolio.unique_identifier): run for run in runs.ran}
        for position in ordered:
            if answers[position] is not None:
                continue
            identifier = entries[position].unique_identifier
            run = by_identifier.get(identifier)
            answers[position] = (
                _answer(run, identifier)
                if run is not None
                else RuntimeError("The run answered nothing for this portfolio.")
            )
    return answers  # type: ignore[return-value]


class SignalsNotEnded(RuntimeError):
    """Markets refused to end some signals; the others were ended. ``refused`` gives each
    refused signal's reason: its manager is another, or a ``Portfolio`` still names it."""

    def __init__(self, refused: Mapping[str, str]) -> None:
        self.refused = dict(refused)
        super().__init__("Markets did not end these signals: " + "; ".join(self.refused.values()))


def end_signals(signal_uids: Iterable[str]) -> dict[str, Any]:
    """Delete signals' weights and metadata in Markets: one ``recipes.end_signals`` call per
    batch (MainSequenceMarkets#126).

    Markets ends every signal that may go in one transaction and lists each other one in
    ``failed`` with the reason. A signal Markets never registered (nothing was ever published to
    it) has nothing to end and is left out. Any other refusal, from a signal another manager
    manages or a ``Portfolio`` still names, raises ``SignalsNotEnded`` once the others are ended.
    Answers each ended signal's result, by signal uid.
    """
    from msm_portfolios.recipes import end_signals as end_many

    ended: dict[str, Any] = {}
    refused: dict[str, str] = {}
    for batch in batches(str(uid) for uid in signal_uids):
        answer = end_many(batch) or {}
        for item in answer.get("ended") or []:
            ended[str(item["signal_uid"])] = item
        for item in answer.get("failed") or []:
            uid, detail = str(item["signal_uid"]), str(item["detail"])
            if detail != f"No SignalMetadata row has signal_uid {uid!r}.":
                refused[uid] = detail
    if refused:
        raise SignalsNotEnded(refused)
    return ended


def delete_private_series(*, tables: Sequence[Any], portfolio_identifiers: Iterable[str]) -> None:
    """Delete this application's private rows of portfolios (``recipes.delete_private_series``).

    Calls ``delete_private_series(tables, portfolios=batch)`` once per ``MARKETS_BATCH_SIZE``
    portfolios. ms-markets deletes, in one transaction per call and on this process's own runtime
    (never the Markets API), the rows of each table whose ``portfolio_identifier`` is one of
    them, a table before the tables it references. It runs before the ``Portfolio`` rows are
    deleted, which those rows' ``RESTRICT`` keys would refuse. Refusals propagate.
    """
    from msm_portfolios.recipes import delete_private_series as recipe

    for batch in batches(str(identifier) for identifier in portfolio_identifiers):
        recipe(list(tables), portfolios=batch)
