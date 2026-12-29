"""Resolve exposure, defer a pending rebalance and publish one complete allocation."""

from __future__ import annotations

import datetime as dt
import logging
import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ms_markets_connectors.services.markets import each_together, read_in_batches
from ms_markets_connectors.services.sizing import (
    Exposure,
)

logger = logging.getLogger(__name__)
PriceReader = Callable[[Sequence[str]], Mapping[str, float]]

MARKETS_REFUSALS: dict[str, str] = {
    "not_found": (
        "Markets has no target or no holdings snapshot at the sync's time for this account."
    ),
    "target_after_snapshot": (
        "The account target was written after this holdings snapshot; sync again."
    ),
    "invalid_sized_targets": "Markets refused the sized targets of this sync.",
    "plan_changed": "The target or the holdings changed while the sync ran; sync again.",
    "allocation_exists": "This holdings snapshot already has a different allocation.",
    "policy_version_mismatch": "The allocation policy changed while the sync ran; sync again.",
    "portfolio_retired": "The account target names a retired portfolio.",
}

RETRYABLE_REFUSALS = frozenset({"target_after_snapshot", "plan_changed", "policy_version_mismatch"})

_REFUSAL_CODE = re.compile(r"""['"]code['"]\s*:\s*['"]([a-z_]+)['"]""")

UNREAD: Any = object()


@dataclass(frozen=True, slots=True)
class SizedAccountTarget:
    """The account's target in force and its exposures in units, for one snapshot time."""

    position_set_uid: str
    valuation_time: dt.datetime
    sized_targets: list[dict[str, Any]]


@dataclass(frozen=True, slots=True)
class FundAllocationResult:
    """What a sync's allocation left in Markets, as Markets answered it."""

    position_set_uid: str | None = None
    allocation_applied: bool = False
    lines: list[dict[str, Any]] = field(default_factory=list)


def _get(row: Any, name: str) -> Any:
    return row.get(name) if isinstance(row, Mapping) else getattr(row, name, None)


def _number(value: Any) -> float | None:
    if value in (None, ""):
        return None
    return float(value)


def markets_refusal(exc: Exception, *, FundAllocationError: type[Any]) -> Exception:
    """The public error of a Markets refusal, or ``exc`` itself when it is not one."""
    if isinstance(exc, FundAllocationError):
        return exc
    match = _REFUSAL_CODE.search(str(exc))
    code = match.group(1) if match else None
    if code not in MARKETS_REFUSALS:
        if not isinstance(exc, LookupError):
            return exc
        code = "not_found"
    error = FundAllocationError(code, MARKETS_REFUSALS[code])
    error.__cause__ = exc
    return error


def account_exposures(
    positions: Sequence[Any], *, Exposure: type[Any], FundAllocationError: type[Any]
) -> list[Exposure]:
    """The rows of an account target that have to be sized.

    A portfolio row states a share of NAV (``weight_notional_exposure``); an account target states
    no amount since ms-markets 5.3.0 (its ADR 0061). An asset row stated as a share is sized too;
    one stated as ``single_asset_quantity`` is already in units and is left out.
    """
    exposures: list[Exposure] = []
    for row in positions:
        target_type = str(_get(row, "target_type"))
        weight = _number(_get(row, "weight_notional_exposure"))
        if weight is None:
            if target_type == "asset" and _get(row, "single_asset_quantity") not in (
                None,
                "",
            ):
                continue
            raise FundAllocationError(
                "invalid_account_target",
                "A row of the account target states no share of NAV.",
            )
        reference = _get(row, "portfolio" if target_type == "portfolio" else "asset")
        identifier = str(_get(reference, "unique_identifier") or "").strip()
        if not identifier:
            raise FundAllocationError(
                "invalid_account_target",
                "A row of the account target names a portfolio or an asset Markets cannot read.",
            )
        exposures.append(
            Exposure(
                target_type="portfolio" if target_type == "portfolio" else "asset",
                target_uid=str(_get(row, "target_uid")),
                identifier=identifier,
                weight=weight,
            )
        )
    return exposures


def read_portfolio_weights(
    portfolio_identifiers: Sequence[str],
    *,
    at: dt.datetime,
    portfolio_weights_as_of: Callable[..., Any],
) -> dict[str, dict[str, float]]:
    """Each portfolio's latest published weights at or before ``at``, by asset identifier.

    Markets' published series, read with the ms-markets recipe ``weights_as_of`` for
    all the portfolios at once. A portfolio with no weights by then is absent from the answer.
    """
    identifiers = list(dict.fromkeys(identifier for identifier in portfolio_identifiers))
    if not identifiers:
        return {}
    return portfolio_weights_as_of(identifiers, at=at)


def read_details(
    asset_uids: Sequence[str],
    *,
    AssetDetailsTable: type[Any],
    start_markets_engine: Callable[..., Any],
) -> dict[str, tuple[str, bool]]:
    """provider symbol and ``fractionable`` flag per asset uid, read in batches.

    Only the two columns the sizing needs are selected, so a detail row is never validated as a
    whole for them.
    """
    from msm.api.base import operation_result_rows
    from msm.repositories.base import (
        compile_markets_statement,
        execute_markets_operation,
    )
    from sqlalchemy import select

    uids = [str(uid) for uid in asset_uids]
    if not uids:
        return {}
    runtime = start_markets_engine()
    rows = AssetDetailsTable.__table__.c

    def read(batch: list[str]) -> list[dict[str, Any]]:
        statement = select(
            rows.asset_uid.label("asset_uid"),
            rows.symbol.label("symbol"),
            rows.fractionable.label("fractionable"),
        ).where(rows.asset_uid.in_([uuid.UUID(uid) for uid in batch]))
        operation = compile_markets_statement(
            statement, context=runtime.context, operation="select"
        )
        return operation_result_rows(execute_markets_operation(operation, context=runtime.context))

    return {
        str(uuid.UUID(str(row["asset_uid"]))): (
            str(row["symbol"]),
            bool(row["fractionable"]),
        )
        for row in read_in_batches(read, uids)
    }


@dataclass(frozen=True, slots=True, kw_only=True)
class SizeAccountTargetPorts:
    """Dependencies of size_account_target. The provider supplies its own storage and policies."""

    account_target_positions: Callable[..., Any]
    pending_first_rebalance: Callable[..., Any]
    PortfolioRebalancePending: type[Any]
    provider_read_asset_terms: Callable[..., Any]
    size_targets: Callable[..., Any]
    provider_account_exposures: Callable[..., Any]
    provider_markets_refusal: Callable[..., Any]
    provider_read_portfolio_weights: Callable[..., Any]
    convert_units: Callable | None


def size_account_target(
    account_uid: Any,
    *,
    valuation_time: dt.datetime,
    equity: float | None,
    price_reader: PriceReader,
    target: Any = UNREAD,
    ports: SizeAccountTargetPorts,
) -> SizedAccountTarget | None:
    """Read the account's target in force and size every exposure of it into units.

    Returns None when the account has no target, so there is nothing to allocate. The latest
    target is the one in force at a snapshot just captured; Markets refuses one written after it.
    ``target`` is that target (None for none) when the caller read it already, alongside the
    capture; it is read here only when left ``UNREAD``. When every portfolio of the target
    without weights only waits for its first rebalance, it raises ``PortfolioRebalancePending``
    with them; another portfolio without weights fails ``portfolio_weights_missing``.
    """
    if target is UNREAD:
        try:
            target = ports.account_target_positions(account_uid)
        except Exception as exc:
            raise ports.provider_markets_refusal(exc) from exc
    position_set_uid = _get(target, "position_set_uid") if target is not None else None
    positions = list(_get(target, "positions") or []) if target is not None else []
    if not position_set_uid or not positions:
        return None
    exposures = ports.provider_account_exposures(positions)
    portfolio_identifiers = [e.identifier for e in exposures if e.target_type == "portfolio"]
    weights = ports.provider_read_portfolio_weights(portfolio_identifiers, at=valuation_time)
    missing = {
        exposure.identifier: exposure
        for exposure in exposures
        if exposure.target_type == "portfolio" and not weights.get(exposure.identifier)
    }
    if missing:
        # Issue #48: portfolios that only wait for their first rebalance defer the allocation;
        # any other portfolio without weights fails it below (``portfolio_weights_missing``).
        pending = each_together(
            lambda exposure: ports.pending_first_rebalance(
                exposure.identifier, portfolio_uid=exposure.target_uid
            ),
            missing.values(),
        )
        if all(item is not None for item in pending):
            raise ports.PortfolioRebalancePending(pending)
    asset_identifiers = sorted(
        {e.identifier for e in exposures if e.target_type == "asset"}
        | {identifier for legs in weights.values() for identifier in legs}
    )
    assets = (
        ports.provider_read_asset_terms(asset_identifiers, price_reader=price_reader)
        if asset_identifiers
        else {}
    )
    if ports.convert_units is not None:
        ports.convert_units(weights, assets)
    return SizedAccountTarget(
        position_set_uid=str(position_set_uid),
        valuation_time=valuation_time,
        sized_targets=ports.size_targets(exposures, equity=equity, weights=weights, assets=assets),
    )


def _line(line: Any) -> dict[str, Any]:
    return {
        "owner": _get(line, "owner"),
        "target_portfolio_uid": _get(line, "target_portfolio_uid"),
        "asset_uid": _get(line, "asset_uid"),
        "asset_identifier": _get(line, "asset_identifier"),
        "target": _get(line, "target"),
        "assigned": _get(line, "assigned"),
        "delta": _get(line, "delta"),
    }


def allocate_sized_target(
    account_uid: Any,
    sized: SizedAccountTarget,
    *,
    allocate_account_virtual_funds: Callable[..., Any],
    provider_markets_refusal: Callable[..., Any],
) -> FundAllocationResult:
    """Allocate the snapshot against the sized target in one Markets call.

    Markets plans the allocation from these inputs and writes it in one transaction, so no
    separate plan is read first. A shortfall is not refused: the allocation is written and its
    deltas recorded. The same sync again writes nothing (``already_applied``). A target that
    names a retired portfolio is refused (``portfolio_retired``) and nothing is written.
    """
    try:
        allocation = allocate_account_virtual_funds(
            account_uid,
            position_set_uid=sized.position_set_uid,
            valuation_time=sized.valuation_time,
            sized_targets=sized.sized_targets,
        )
    except Exception as exc:
        raise provider_markets_refusal(exc) from exc
    return FundAllocationResult(
        position_set_uid=sized.position_set_uid,
        allocation_applied=bool(_get(allocation, "applied")),
        lines=[_line(line) for line in _get(allocation, "lines") or []],
    )


def size_and_allocate(
    account_uid: Any,
    *,
    valuation_time: dt.datetime,
    equity: float | None,
    price_reader: PriceReader | None = None,
    target: Any = UNREAD,
    provider_registered_account_price_reader: Callable[..., Any],
    provider_allocate_sized_target: Callable[..., Any],
    provider_size_account_target: Callable[..., Any],
) -> FundAllocationResult:
    """Both steps for one published snapshot; an account with no target allocates nothing.

    ``target`` is the account's target when the caller read it already (``size_account_target``).
    """
    sized = provider_size_account_target(
        account_uid,
        valuation_time=valuation_time,
        equity=equity,
        price_reader=price_reader or provider_registered_account_price_reader(account_uid),
        target=target,
    )
    if sized is None:
        return FundAllocationResult()
    return provider_allocate_sized_target(account_uid, sized)
