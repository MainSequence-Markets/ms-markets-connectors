"""Check batch identity and replay evidence, aggregate states and calculate post-fill receipts."""

from __future__ import annotations

import datetime as dt
import json
import logging
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from ms_markets_connectors.providers.identity import Venue
from ms_markets_connectors.services.execution import (
    OrderBatchSubmission,
    PreTradeCheck,
)
from ms_markets_connectors.services.markets import all_together
from ms_markets_connectors.services.order_rows import StoredOrder

logger = logging.getLogger(__name__)
PriceReader = Callable[[Sequence[str]], Mapping[str, float]]


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.UTC).replace(microsecond=0)


class ExecutionLedger(Protocol):
    """The ms-markets rows the execution keeps; an in-memory double stands in for tests."""

    def get_batch(self, batch_id: str) -> Any | None: ...

    def list_batches(self, account_uid: str, *, limit: int = 500) -> list[Any]: ...

    def claim_batch(
        self,
        *,
        batch_id: str,
        account_uid: str,
        when: dt.datetime,
        metadata: dict[str, Any],
    ) -> Any: ...

    def reserved_orders(self, account_identifier: str, client_ids: list[str]) -> list[Any]: ...

    def create_batch(
        self,
        *,
        batch_id: str,
        account_uid: str,
        target_time: dt.datetime,
        received_time: dt.datetime,
        status: str,
        metadata: dict[str, Any],
        orders: list[dict[str, Any]],
    ) -> Any: ...

    def update_batch(self, batch_uid: Any, **values: Any) -> None: ...

    def registered_asset_identifiers(self, identifiers: Sequence[str]) -> set[str]: ...

    def ensure_cash_asset(self) -> str: ...

    def write_execution(self, entries: list[dict[str, Any]]) -> None: ...


@dataclass(slots=True)
class ExecutionDependencies:
    """Everything the execution touches outside its own logic."""

    client: Any
    ledger: ExecutionLedger
    price_reader: PriceReader
    capture_holdings: Callable[[], Any]
    # Sizes the account's target and allocates the snapshot a capture just published;
    # the second argument is the target ``read_target`` answered, or ``UNREAD`` to read it there.
    allocate_holdings: Callable[[Any, Any], Any] | None = None
    # Reads the account's target in force; it runs alongside the capture after fills.
    read_target: Callable[[], Any] | None = None
    now: Callable[[], dt.datetime] = _utc_now
    sleep: Callable[[float], None] = time.sleep
    # Sells are placed before buys; when a batch has both, the buys wait this long for the sells to
    # settle so a cash account's buying power reflects them. provider decides the buys after that.
    settle_timeout_seconds: float = 10.0
    poll_interval_seconds: float = 0.5


PREFLIGHT_CONTRACT = "command-center.bulk_action_preflight@v1"


def _enum_str(value: Any) -> str | None:
    if value is None:
        return None
    return str(value.value if hasattr(value, "value") else value)


def _float(value: Any) -> float | None:
    try:
        return None if value in (None, "") else float(value)
    except (TypeError, ValueError):
        return None


def _same_uid(left: Any, right: Any) -> bool:
    try:
        return uuid.UUID(str(left)) == uuid.UUID(str(right))
    except (TypeError, ValueError):
        return str(left) == str(right)


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def _settled(call: Callable[[], Any]) -> Any:
    """``call``'s answer, or the exception it raised: a read made ahead, alongside others, whose
    failure is raised where the read used to be made."""
    try:
        return call()
    except Exception as exc:  # noqa: BLE001 - raised where the answer is used
        return exc


def _answer(value: Any) -> Any:
    """A ``_settled`` answer, raising the exception it holds."""
    if isinstance(value, Exception):
        raise value
    return value


def _start(
    account_uid: str,
    batch_id: str,
    deps: ExecutionDependencies | None,
    asset_identifiers: Sequence[str] | None = None,
    *,
    markets_ledger: Callable[..., Any],
    provider_build_dependencies: Callable[..., Any],
    provider_load_account_registration: Callable[..., Any],
) -> tuple[dict[str, Any], ExecutionDependencies, Any, Any]:
    """The registration, the order batch and, for a submission, its registered assets.

    None of the three needs another, so they are read together; the registration's
    failure is raised first, then the batch's, as when they were read in turn. The registered
    assets answer as ``_settled``: the pre-trade checks raise a failed read where they use it.
    The dependencies are then opened with the registration's keys.
    """
    ledger = deps.ledger if deps is not None else markets_ledger()
    registration, batch, registered = all_together(
        lambda: provider_load_account_registration(account_uid),
        lambda: ledger.get_batch(batch_id),
        lambda: (
            None
            if asset_identifiers is None
            else _settled(lambda: ledger.registered_asset_identifiers(list(asset_identifiers)))
        ),
    )
    deps = deps or provider_build_dependencies(account_uid, registration, ledger=ledger)
    return registration, deps, batch, registered


@dataclass(slots=True)
class OrderBatchPreflight:
    batch_id: str
    account_uid: str
    orders: list[StoredOrder]
    blockers: list[PreTradeCheck] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def allowed(self) -> bool:
        return not self.blockers

    def as_payload(self) -> dict[str, Any]:
        return {
            "contract": PREFLIGHT_CONTRACT,
            "allowed": self.allowed,
            "detail": (
                "The batch passes every pre-trade check."
                if self.allowed
                else "One or more pre-trade checks refuse the batch."
            ),
            "matched_count": len(self.orders),
            "blockers": [check.message for check in self.blockers],
            "warnings": list(self.warnings),
            "checks": [check.as_payload() for check in self.blockers],
            "batch_id": self.batch_id,
            "account_uid": self.account_uid,
        }


@dataclass(slots=True)
class OrderBatchResult:
    batch_id: str
    account_uid: str
    status: str
    orders: list[StoredOrder]
    accepted: bool = True
    message: str | None = None
    warnings: list[str] = field(default_factory=list)
    holdings_set_uid: str | None = None
    # The time of that snapshot: an allocation in Markets is addressed by it.
    holdings_time: dt.datetime | None = None

    def as_payload(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "account_uid": self.account_uid,
            "status": self.status,
            "accepted": self.accepted,
            "message": self.message,
            "warnings": list(self.warnings),
            "holdings_set_uid": self.holdings_set_uid,
            "holdings_time": self.holdings_time,
            "orders": [record.to_payload() for record in self.orders],
        }


def _validate_legs(
    submission: OrderBatchSubmission,
    *,
    PreTradeCheck: type[Any],
    supported_order_types: Sequence[str],
    supported_time_in_force: Sequence[str],
) -> list[PreTradeCheck]:
    checks: list[PreTradeCheck] = []
    seen: set[str] = set()
    for leg in submission.legs:
        if leg.client_order_id in seen:
            checks.append(
                PreTradeCheck(
                    "duplicate_client_order_id",
                    "Every order in a batch needs its own client_order_id.",
                    leg.client_order_id,
                )
            )
        seen.add(leg.client_order_id)
        if leg.order_type not in supported_order_types:
            checks.append(
                PreTradeCheck(
                    "unsupported_order_type",
                    "Only market orders are supported.",
                    leg.client_order_id,
                )
            )
        if leg.time_in_force not in supported_time_in_force:
            checks.append(
                PreTradeCheck(
                    "unsupported_time_in_force",
                    "Only day orders are supported.",
                    leg.client_order_id,
                )
            )
        if not leg.quantity or leg.quantity <= 0:
            checks.append(
                PreTradeCheck(
                    "invalid_quantity",
                    "The order quantity must be greater than zero.",
                    leg.client_order_id,
                )
            )
    return checks


def _registration_checks(
    registration: dict[str, Any], *, PreTradeCheck: type[Any]
) -> list[PreTradeCheck]:
    """This connector's own rule on the account, which provider cannot enforce."""
    if not bool(registration.get("account_is_active", True)):
        return [PreTradeCheck("account_inactive", "The account registration is not active.")]
    return []


def _account_checks(account: Any, *, PreTradeCheck: type[Any], venue: Venue) -> list[PreTradeCheck]:
    """What provider refuses an order for on the account's own state."""
    checks: list[PreTradeCheck] = []
    status = (_enum_str(getattr(account, "status", None)) or "").upper()
    if status != "ACTIVE":
        checks.append(
            PreTradeCheck(
                "account_not_tradable",
                f"The {venue.title} account status is {status or 'unknown'}.",
            )
        )
    for flag, reason in (
        ("trading_blocked", f"trading is blocked on the {venue.title} account"),
        ("account_blocked", f"the {venue.title} account is blocked"),
        ("trade_suspended_by_user", "the account holder suspended trading"),
    ):
        if bool(getattr(account, flag, False)):
            checks.append(PreTradeCheck("account_not_tradable", f"Orders are refused: {reason}."))
    return checks


def _readable_identifiers(
    submission: OrderBatchSubmission, *, parse_asset_identifier: Callable[..., Any]
) -> dict[str, uuid.UUID]:
    """The batch's provider asset identifiers and their asset ids, in leg order."""
    asset_ids = {
        leg.asset_identifier: parse_asset_identifier(leg.asset_identifier)
        for leg in submission.legs
    }
    return {identifier: asset_id for identifier, asset_id in asset_ids.items() if asset_id}


def _market_hours_check(
    deps: ExecutionDependencies,
    submission: OrderBatchSubmission,
    *,
    PreTradeCheck: type[Any],
) -> list[PreTradeCheck]:
    clock = deps.client.get_clock()
    if bool(getattr(clock, "is_open", False)) or submission.queue_when_closed:
        return []
    next_open = getattr(clock, "next_open", None)
    opens = f" It next opens at {next_open.isoformat()}." if next_open is not None else ""
    return [
        PreTradeCheck(
            "market_closed",
            "The market is closed." + opens + " Set queue_when_closed to queue the orders for "
            "the next session.",
        )
    ]


def _wait_for_terminal(
    deps: ExecutionDependencies,
    records: list[StoredOrder],
    *,
    refresh: Callable[..., Any],
) -> list[StoredOrder]:
    waited = 0.0
    current = records
    while True:
        current = refresh(deps, current)
        if all(record.terminal for record in current) or waited >= deps.settle_timeout_seconds:
            return current
        deps.sleep(deps.poll_interval_seconds)
        waited += deps.poll_interval_seconds


def _records_from_batch(batch: Any, *, OrderRecord: type[Any]) -> list[StoredOrder]:
    metadata = getattr(batch, "metadata_json", None) or {}
    return [OrderRecord.from_payload(payload) for payload in metadata.get("orders") or []]


def _require_batch(batch: Any | None, account_uid: str, batch_id: str) -> Any:
    """The batch read for ``batch_id``, or ``LookupError`` when it is not this account's."""
    if batch is None or not _same_uid(batch.target_account_uid, account_uid):
        raise LookupError(f"Order batch {batch_id!s} does not exist for this account.")
    return batch


def _stored_time(value: Any) -> dt.datetime | None:
    """A snapshot time kept in the batch metadata, read back as a datetime."""
    if isinstance(value, dt.datetime):
        return value
    try:
        return dt.datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _batch_metadata(
    registration: dict[str, Any],
    records: list[StoredOrder],
    *,
    warnings: list[str],
    now: dt.datetime,
    holdings_set_uid: str | None,
    previous: dict[str, Any] | None,
    holdings_time: dt.datetime | None = None,
    ledger_source: str,
    venue: Venue,
) -> dict[str, Any]:
    metadata = dict(previous or {})
    metadata.update(
        {
            "source": ledger_source,
            "venue": venue.name,
            "account_uid": str(registration["account_uid"]),
            "account_identifier": str(registration["unique_identifier"]),
            "is_paper": bool(registration["is_paper"]),
            "orders": [record.to_payload() for record in records],
            "warnings": list(warnings),
            "last_sync_at": now.isoformat(),
        }
    )
    if holdings_set_uid is not None:
        metadata["holdings_set_uid"] = holdings_set_uid
    if holdings_time is not None:
        metadata["holdings_time"] = holdings_time.isoformat()
    return _json_safe(metadata)


def _publish_after_fills(
    deps: ExecutionDependencies,
    account_uid: str,
    *,
    unread_target: Any,
) -> tuple[Any | None, list[str]]:
    """Publish a holdings snapshot after fills and allocate it like a sync's.

    The capture and the target read run together. A failure of either step is a
    warning, never an error. Answers the capture (None when it failed, which keeps the batch's
    earlier snapshot) and the warnings.
    """
    read_target = deps.read_target
    capture, target = all_together(
        lambda: _settled(deps.capture_holdings),
        lambda: _settled(read_target) if read_target is not None else unread_target,
    )
    if isinstance(capture, Exception):
        logger.error(
            "Holdings snapshot after fills failed for account %s",
            account_uid,
            exc_info=capture,
        )
        warning = "The holdings snapshot after the fills could not be published; capture holdings."
        return None, [warning]
    warnings: list[str] = []
    if getattr(capture, "holdings_set_uid", None) and deps.allocate_holdings is not None:
        try:
            deps.allocate_holdings(capture, _answer(target))
        except Exception:
            logger.exception("Fund allocation after fills failed for account %s", account_uid)
            warnings.append(
                "The holdings snapshot after the fills was published but could not be "
                "allocated to the account's funds; sync the account."
            )
    return capture, warnings


@dataclass(frozen=True, slots=True, kw_only=True)
class PersistPorts:
    """Dependencies of _persist. The provider supplies its own storage and policies."""

    write_entries: Callable
    update_batch: Callable
    cash_identifier: str
    batch_status: Callable[..., Any]
    execution_rows: Callable[..., Any]
    new_fills: Callable[..., Any]
    batch_metadata: Callable[..., Any]
    publish_after_fills: Callable[..., Any]


def _persist(
    deps: ExecutionDependencies,
    registration: dict[str, Any],
    *,
    batch_id: str,
    batch: Any | None,
    previous: list[StoredOrder],
    records: list[StoredOrder],
    now: dt.datetime,
    warnings: list[str],
    message: str | None = None,
    ports: PersistPorts,
) -> OrderBatchResult:
    """Write the batch, its orders, their states and trades, publish holdings after fills, and
    return the result.

    Order rows were reserved before placement. Record states and trades alongside
    post-fill holdings capture, then store the final status and receipt.
    """
    account_uid = str(registration["account_uid"])
    account_identifier = str(registration["unique_identifier"])
    status = ports.batch_status(records)
    terminal = bool(records) and all(record.terminal for record in records)
    previous_metadata = dict(getattr(batch, "metadata_json", None) or {}) if batch else None
    entries = ports.execution_rows(
        records,
        account_identifier=account_identifier,
        batch_id=batch_id,
        cash_asset_identifier=ports.cash_identifier,
    )

    def write_ledger() -> Any:
        ports.write_entries(deps, entries)
        return batch

    fills = ports.new_fills(previous, records)
    batch, published = all_together(
        write_ledger,
        (lambda: ports.publish_after_fills(deps, account_uid)) if fills else (lambda: None),
    )
    holdings_set_uid = (previous_metadata or {}).get("holdings_set_uid")
    holdings_time = _stored_time((previous_metadata or {}).get("holdings_time"))
    if published is not None:
        capture, fill_warnings = published
        warnings = [*warnings, *fill_warnings]
        if capture is not None:
            holdings_set_uid = str(getattr(capture, "holdings_set_uid", None) or "") or None
            holdings_time = getattr(capture, "time_index", None) if holdings_set_uid else None
    ports.update_batch(
        batch.uid,
        status=status,
        execution_end=now if terminal else None,
        metadata_json=ports.batch_metadata(
            registration,
            records,
            warnings=warnings,
            now=now,
            holdings_set_uid=holdings_set_uid,
            previous=previous_metadata,
            holdings_time=holdings_time,
        ),
    )
    return OrderBatchResult(
        batch_id=batch_id,
        account_uid=account_uid,
        status=status,
        orders=records,
        message=message,
        warnings=list(warnings),
        holdings_set_uid=holdings_set_uid,
        holdings_time=holdings_time,
    )


def preflight_order_batch(
    account_uid: str,
    submission: OrderBatchSubmission,
    *,
    deps: ExecutionDependencies | None = None,
    PreTradeCheck: type[Any],
    check_batch: Callable[..., Any],
    readable_identifiers: Callable[..., Any],
    start: Callable[..., Any],
) -> OrderBatchPreflight:
    """Run every pre-trade check without placing an order or writing a row."""
    registration, deps, existing, registered = start(
        account_uid, submission.batch_id, deps, list(readable_identifiers(submission))
    )
    blockers: list[PreTradeCheck] = []
    if existing is not None and not _same_uid(existing.target_account_uid, account_uid):
        blockers.append(
            PreTradeCheck("batch_id_in_use", "The batch_id already belongs to another account.")
        )
    records, checks, warnings = check_batch(deps, registration, submission, registered)
    return OrderBatchPreflight(
        batch_id=submission.batch_id,
        account_uid=str(registration["account_uid"]),
        orders=records,
        blockers=[*blockers, *checks],
        warnings=warnings,
    )


def sync_order_batch(
    account_uid: str,
    batch_id: str,
    *,
    deps: ExecutionDependencies | None = None,
    refresh: Callable[..., Any],
    persist: Callable[..., Any],
    records_from_batch: Callable[..., Any],
    start: Callable[..., Any],
) -> OrderBatchResult:
    """Re-read the batch's orders from provider, record fills and publish holdings after new ones."""
    registration, deps, batch, _ = start(account_uid, batch_id, deps)
    batch = _require_batch(batch, account_uid, batch_id)
    previous = records_from_batch(batch)
    records = refresh(deps, previous)
    return persist(
        deps,
        registration,
        batch_id=batch_id,
        batch=batch,
        previous=previous,
        records=records,
        now=deps.now(),
        warnings=[],
    )


def list_account_orders(
    account_uid: str,
    *,
    batch_id: str | None = None,
    limit: int = 25,
    offset: int = 0,
    ledger: ExecutionLedger | None = None,
    markets_ledger: Callable[..., Any],
    provider_load_account_registration: Callable[..., Any],
    records_from_batch: Callable[..., Any],
) -> tuple[list[dict[str, Any]], int]:
    """The orders recorded for the account, newest batch first, as last synced; no provider call.

    The registration and the batches are read together; an unknown account is
    refused first, as when the registration was read alone.
    """
    ledger = ledger or markets_ledger()
    _, found = all_together(
        lambda: provider_load_account_registration(account_uid),
        (lambda: [ledger.get_batch(batch_id)])
        if batch_id is not None
        else (lambda: ledger.list_batches(account_uid)),
    )
    if batch_id is not None:
        batches = [
            batch
            for batch in found
            if batch is not None and _same_uid(batch.target_account_uid, account_uid)
        ]
    else:
        batches = sorted(
            found,
            key=lambda row: (str(row.target_time), str(row.unique_identifier)),
            reverse=True,
        )
    items: list[dict[str, Any]] = []
    for batch in batches:
        for record in records_from_batch(batch):
            items.append(
                {
                    **record.to_payload(),
                    "batch_id": str(batch.unique_identifier),
                    "batch_status": batch.status,
                }
            )
    return items[offset : offset + limit], len(items)


def cash_buying_power_check(
    deps: ExecutionDependencies,
    account: Any,
    records: list[StoredOrder],
    *,
    venue: Venue,
    tolerance: float,
) -> tuple[list[PreTradeCheck], list[str]]:
    """Estimate net buys using one price read. Margin venues supply their own policy."""
    buys = [record for record in records if record.side == "buy"]
    if not buys:
        return [], []

    def symbol(record: StoredOrder) -> str:
        return record.venue_symbol or record.symbol

    try:
        prices = dict(deps.price_reader([symbol(record) for record in records]))
    except Exception:  # noqa: BLE001 - price readers are optional across broker SDKs
        logger.warning("Latest trade prices are unavailable; buying power is not estimated.")
        prices = {}
    unpriced = [record.client_order_id for record in buys if symbol(record) not in prices]
    if unpriced:
        return [], [
            "Buying power was not estimated for "
            + ", ".join(unpriced)
            + f": no latest trade price. {venue.title} decides at submission."
        ]
    required = sum(record.quantity * prices[symbol(record)] for record in buys) - sum(
        record.quantity * prices.get(symbol(record), 0.0)
        for record in records
        if record.side == "sell"
    )
    available = _float(getattr(account, "buying_power", None))
    if available is None:
        available = _float(getattr(account, "cash", None))
    if available is None:
        return [], [f"{venue.title} reported no buying power; {venue.title} decides at submission."]
    if required > available + tolerance:
        return [
            PreTradeCheck(
                "insufficient_buying_power",
                f"The buys need about {required:,.2f} net of the sells; the account's buying power is {available:,.2f}.",
            )
        ], []
    return [], []


def resolve_order_assets(
    submission: OrderBatchSubmission,
    *,
    venue: Venue,
    readable: dict[str, Any],
    registered: Any,
    live_assets: Mapping[str, Any],
    record_type: type[StoredOrder],
    venue_rules: bool,
    invalid_identifier_message: str,
    validate: Callable[..., None] | None = None,
) -> tuple[list[StoredOrder], list[PreTradeCheck], list[str]]:
    from ms_markets_connectors.services.order_rows import is_whole_quantity

    records = []
    checks = []
    warnings = []
    for leg in submission.legs:
        record = record_type.from_leg(leg)
        records.append(record)
        asset_id = readable.get(leg.asset_identifier)
        if asset_id is None:
            checks.append(
                PreTradeCheck("unknown_asset", invalid_identifier_message, leg.client_order_id)
            )
            continue
        if leg.asset_identifier not in registered:
            checks.append(
                PreTradeCheck(
                    "asset_not_registered",
                    "The asset is not registered in this connector; register it first.",
                    leg.client_order_id,
                )
            )
        asset = live_assets.get(leg.asset_identifier)
        if asset is None:
            checks.append(
                PreTradeCheck(
                    "unknown_asset", f"{venue.title} does not know this asset.", leg.client_order_id
                )
            )
            continue
        symbol = str(getattr(asset, "symbol", "") or "").upper() or leg.symbol
        if symbol != leg.symbol.upper():
            warnings.append(
                f"{leg.client_order_id}: {venue.title} lists the asset as {symbol}; the order is placed under that symbol."
            )
        if validate is not None:
            try:
                validate(leg, asset, symbol)
            except ValueError as exc:
                checks.append(PreTradeCheck("invalid_order", str(exc), leg.client_order_id))
        record.venue_symbol = symbol
        setattr(record, venue.asset_id_field, str(asset_id))
        if not venue_rules:
            continue
        status = (_enum_str(getattr(asset, "status", None)) or "active").lower()
        if not getattr(asset, "tradable", False) or status != "active":
            checks.append(
                PreTradeCheck(
                    "asset_not_tradable",
                    f"{symbol} is not tradable at {venue.title}.",
                    leg.client_order_id,
                )
            )
        if not is_whole_quantity(leg.quantity) and not getattr(asset, "fractionable", False):
            checks.append(
                PreTradeCheck(
                    "fractional_quantity_not_allowed",
                    f"{symbol} trades in whole shares only.",
                    leg.client_order_id,
                )
            )
    return records, checks, warnings


def check_batch(
    *,
    validate_legs: Callable[[], list[PreTradeCheck]],
    read_account: Callable[[], Any],
    resolve_assets: Callable[[], Any],
    registration_checks: Callable[[], list[PreTradeCheck]],
    account_checks: Callable[..., list[PreTradeCheck]] | None,
    market_hours: Callable[[], list[PreTradeCheck]] | None,
    buying_power: Callable[..., Any] | None,
) -> tuple[list[StoredOrder], list[PreTradeCheck], list[str]]:
    """Collect independent reads, applying only the policies explicitly selected by the venue."""
    checks = validate_legs()
    reads = [read_account, resolve_assets]
    if market_hours is not None:
        reads.append(market_hours)
    account, (records, asset_checks, warnings), *hours_checks = all_together(*reads)
    checks.extend(registration_checks())
    if account_checks is not None:
        checks.extend(account_checks(account))
    checks.extend(asset_checks)
    for found in hours_checks:
        checks.extend(found)
    if buying_power is not None and not checks:
        power_checks, power_warnings = buying_power(account, records)
        checks.extend(power_checks)
        warnings.extend(power_warnings)
    return records, checks, warnings


@dataclass(frozen=True, slots=True)
class SubmissionPlan:
    """A reconciled batch. No order placement or ledger mutation happens during planning."""

    records: list[StoredOrder]
    placed: dict[str, StoredOrder]
    pending: list[StoredOrder]
    previous: list[StoredOrder]
    warnings: list[str]
    now: dt.datetime

    def ordered_results(
        self,
        *,
        batch_id: str,
        submitting: bool,
        reservations: Callable[[list[str]], list[Any]],
        place_group: Callable[..., list[StoredOrder]],
        wait_for_sells: Callable[..., list[StoredOrder]],
    ) -> list[StoredOrder]:
        """Run each pending side once, wait between sides, return the original order."""
        from ms_markets_connectors.services.execution import verify_reservation

        if self.pending or submitting:
            reserved = reservations([record.client_order_id for record in self.records])
            verify_reservation(self.records, batch_id, reserved)
        placed = dict(self.placed)
        sells = [record for record in self.pending if record.side == "sell"]
        buys = [record for record in self.pending if record.side == "buy"]
        if sells:
            for record in place_group(sells):
                placed[record.client_order_id] = record
            if buys:
                for record in wait_for_sells([placed[r.client_order_id] for r in sells]):
                    placed[record.client_order_id] = record
        if buys:
            for record in place_group(buys):
                placed[record.client_order_id] = record
        return [placed[r.client_order_id] for r in self.records]


def plan_submission(
    *,
    account_uid: str,
    batch: Any,
    check: Callable[..., Any],
    records_from_batch: Callable[..., Any],
    lookup: Callable[..., Any],
    translate: Callable[..., Any],
    now: Callable[[], dt.datetime],
) -> SubmissionPlan:
    from ms_markets_connectors.services.execution import PreTradeCheckError, prepare_submission

    if batch is not None and not _same_uid(batch.target_account_uid, account_uid):
        raise PreTradeCheckError(
            [PreTradeCheck("batch_id_in_use", "The batch_id already belongs to another account.")]
        )
    records, checks, warnings = check()
    if checks:
        raise PreTradeCheckError(checks)
    when = now()
    previous = records_from_batch(batch) if batch is not None else []
    records, placed, pending = prepare_submission(
        records,
        account_uid=account_uid,
        previous=previous,
        retry=batch is not None,
        translate=translate,
        lookup=lookup,
    )
    return SubmissionPlan(records, placed, pending, previous, warnings, when)


def submission_message(records: Sequence[StoredOrder], venue: Venue) -> str | None:
    refused = sum(1 for record in records if record.terminal and not record.broker_order_id)
    if refused:
        return f"{refused} of {len(records)} orders were refused by {venue.title} at submission."
    return None


def cancellation_outcome(
    current: list[StoredOrder],
    *,
    cancel_group: Callable[..., list[str | None]],
    refresh: Callable[..., list[StoredOrder]],
) -> tuple[list[StoredOrder], list[str], str | None]:
    """Cancel only open remote orders. Read again only after an accepted request."""
    open_orders = [record for record in current if not record.terminal and record.broker_order_id]
    refusals = cancel_group(open_orders) if open_orders else []
    warnings = [refusal for refusal in refusals if refusal is not None]
    requested = len(refusals) - len(warnings)
    if not requested:
        return current, warnings, None
    return refresh(current), warnings, f"Cancellation requested for {requested} orders."
