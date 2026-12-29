"""Order terms, replay policy and Markets ledger payloads. No broker submission."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, Protocol
from uuid import UUID, uuid5

Side = Literal["buy", "sell"]
QUANTITY_TOLERANCE = 1e-9


class OrderRecord(Protocol):
    client_order_id: str
    asset_identifier: str
    symbol: str
    venue_symbol: str | None
    side: str
    quantity: float
    order_type: str
    time_in_force: str
    broker_order_id: str | None
    order_uid: str | None
    filled_quantity: float
    status: str
    terminal: bool
    side_sign: int


@dataclass(frozen=True, slots=True)
class PreTradeCheck:
    """One failed pre-trade check, reported to the caller as structured data."""

    code: str
    message: str
    client_order_id: str | None = None

    def as_payload(self) -> dict[str, Any]:
        return {key: value for key, value in asdict(self).items() if value is not None}


class PreTradeCheckError(ValueError):
    """The batch was refused before any order reached the venue.

    The HTTP layer maps it to ``409`` with ``code`` (the single failed check's code, or
    ``pre_trade_checks_failed`` when several failed) and the list of ``checks``.
    """

    def __init__(self, checks: list[PreTradeCheck]) -> None:
        if not checks:
            raise ValueError("PreTradeCheckError needs at least one failed check.")
        self.checks = list(checks)
        super().__init__(" ".join(check.message for check in self.checks))

    @property
    def code(self) -> str:
        return self.checks[0].code if len(self.checks) == 1 else "pre_trade_checks_failed"


@dataclass(frozen=True, slots=True)
class OrderLegSpec:
    """One requested order: the wire contract of ``POST .../orders/actions/submit``."""

    client_order_id: str
    asset_identifier: str
    symbol: str
    side: Side
    quantity: float
    order_type: str = "market"
    time_in_force: str = "day"


@dataclass(frozen=True, slots=True)
class OrderBatchSubmission:
    batch_id: str
    legs: tuple[OrderLegSpec, ...]
    # A ``day`` market order placed while the market is closed is queued by the venue for the next
    # open. The preflight refuses such a batch by default (``market_closed``); a caller that wants
    # the queue says so explicitly. Submit leaves the market hours to the venue either way.
    queue_when_closed: bool = False


def batch_status(records: list[OrderRecord]) -> str:
    """The batch outcome in the order vocabulary: ``submitted`` until every order is terminal."""
    if not records:
        return "failed"
    if not all(record.terminal for record in records):
        return "partially_filled" if any(r.filled_quantity > 0 for r in records) else "submitted"
    statuses = {record.status for record in records}
    if statuses == {"filled"}:
        return "filled"
    if any(record.filled_quantity > 0 for record in records):
        return "partially_filled"
    if len(statuses) == 1:
        return statuses.pop()
    return "failed"


def new_fills(before: list[OrderRecord], after: list[OrderRecord]) -> bool:
    """Whether ``after`` carries a fill quantity that ``before`` did not."""
    previous = {record.client_order_id: record.filled_quantity for record in before}
    return any(
        record.filled_quantity > previous.get(record.client_order_id, 0.0) + QUANTITY_TOLERANCE
        for record in after
    )


def order_rows(records: list[OrderRecord], *, account_identifier: str) -> list[dict[str, Any]]:
    """One Markets ``Order`` row per order, as ``OrderManager.create_batch`` takes it: the order's
    uid, account, asset and the terms it was placed with, which never change (ADR 0064)."""
    return [
        {
            "uid": record.order_uid,
            "account_identifier": account_identifier,
            "asset_identifier": record.asset_identifier,
            "order_side": record.side_sign,
            "order_type": record.order_type,
            "quantity": float(record.quantity),
            "time_in_force": record.time_in_force,
            "client_order_id": record.client_order_id,
        }
        for record in records
    ]


def _enum(value: Any) -> str:
    return str(getattr(value, "value", value)).lower()


def _same_amount(left: Any, right: Any) -> bool:
    try:
        return Decimal(str(left)) == Decimal(str(right))
    except InvalidOperation:
        return False


def verify_intent(record: OrderRecord, prior: OrderRecord | None, remote: Any | None) -> None:
    """Refuse an ID collision before any leg of the batch is sent."""

    def refuse() -> None:
        raise PreTradeCheckError(
            [
                PreTradeCheck(
                    "client_order_id_in_use",
                    "A recorded order has different terms.",
                    record.client_order_id,
                )
            ]
        )

    if prior and (
        (prior.asset_identifier, prior.symbol, prior.side, prior.order_type, prior.time_in_force)
        != (
            record.asset_identifier,
            record.symbol,
            record.side,
            record.order_type,
            record.time_in_force,
        )
        or not _same_amount(prior.quantity, record.quantity)
    ):
        refuse()
    if remote is None:
        return
    order_type = getattr(remote, "order_type", None) or getattr(remote, "type", None)
    if order_type and _enum(order_type) != record.order_type:
        refuse()
    if (
        not _same_amount(getattr(remote, "qty", None), record.quantity)
        or (getattr(remote, "side", None) and _enum(remote.side) != record.side)
        or (
            getattr(remote, "symbol", None)
            and remote.symbol != (record.venue_symbol or record.symbol)
        )
        or (
            getattr(remote, "client_order_id", None)
            and remote.client_order_id != record.client_order_id
        )
        or (
            prior
            and prior.broker_order_id
            and str(getattr(remote, "id", None)) != str(prior.broker_order_id)
        )
    ):
        refuse()


def reconcile(record: OrderRecord, prior: OrderRecord | None, remote: Any | None, *, translate):
    """Return existing evidence or None if this is a fresh, unacknowledged request."""
    verify_intent(record, prior, remote)
    if remote is None:
        if (
            prior
            and prior.status == "submitted"
            and not prior.broker_order_id
            and not prior.filled_quantity
        ):
            raise PreTradeCheckError(
                [
                    PreTradeCheck(
                        "order_outcome_unknown",
                        "Placement is unconfirmed. Reconcile this batch with the venue before continuing.",
                        record.client_order_id,
                    )
                ]
            )
        if prior and (prior.status != "rejected" or prior.broker_order_id or prior.filled_quantity):
            return prior
        return None
    observed = translate(prior or record, remote)
    if prior and (
        observed.filled_quantity < prior.filled_quantity
        or (prior.terminal and not observed.terminal)
    ):
        return prior
    return observed


def order_identity(account_uid: str, client_order_id: str) -> str:
    """A stable primary key for a new order. Historical orders retain their recorded UID."""
    return str(uuid5(UUID(str(account_uid)), "ms-markets-connectors/order/" + client_order_id))


def verify_batch(previous: Sequence[OrderRecord], requested: Sequence[OrderRecord]) -> None:
    if {r.client_order_id for r in previous} != {r.client_order_id for r in requested}:
        raise PreTradeCheckError(
            [
                PreTradeCheck(
                    "batch_id_in_use", "A batch ID cannot be reused for a different set of orders."
                )
            ]
        )


def verify_reservation(
    records: Sequence[OrderRecord], batch_id: str, stored: Sequence[Any]
) -> None:
    """Verify ownership after the unique Order.uid insert. Markets skips duplicate UIDs."""
    expected = {r.client_order_id: str(r.order_uid) for r in records}
    if (
        len(stored) != len(expected)
        or {row.client_order_id for row in stored} != set(expected)
        or any(
            row.order_manager_identifier != batch_id
            or expected.get(row.client_order_id) != str(row.uid)
            for row in stored
        )
    ):
        raise PreTradeCheckError(
            [
                PreTradeCheck(
                    "client_order_id_in_use",
                    "The order reservation is missing or belongs to a different batch.",
                )
            ]
        )


class MarketsOrderReservations:
    """Reserve a batch with a create-only insert, then check every account-scoped ID in one read."""

    def claim_batch(
        self, *, batch_id: str, account_uid: str, when: Any, metadata: dict[str, Any]
    ) -> Any:
        from msm.api.execution import OrderManager

        return OrderManager.create(
            unique_identifier=batch_id,
            target_account_uid=account_uid,
            target_time=when,
            order_received_time=when,
            status="submitting",
            metadata_json=metadata,
        )

    def reserved_orders(self, account_identifier: str, client_ids: list[str]) -> list[Any]:
        from msm.api.execution import Order

        return Order.filter(
            account_identifier=account_identifier,
            client_order_id__in=client_ids,
            limit=len(client_ids) + 1,
        )


def prepare_submission[T: OrderRecord](
    records: Sequence[T],
    *,
    account_uid: str,
    previous: Sequence[T],
    retry: bool,
    lookup: Callable[[T], Any],
    translate: Callable[..., T],
) -> tuple[list[T], dict[str, T], list[T]]:
    """Bind immutable order identities and reconcile all remote evidence before reservation.

    This step performs reads only. A venue receives only the pending records after a
    successful reservation. A mismatch aborts the whole batch before a broker write.
    """
    from dataclasses import replace

    from ms_markets_connectors.services.markets import each_together

    # Each order's Markets uid: the one its batch already holds for it on a retry, else a new one.
    known = {record.client_order_id: record.order_uid for record in previous}
    records = [
        replace(
            record,
            order_uid=known.get(record.client_order_id)
            or order_identity(account_uid, record.client_order_id),
        )
        for record in records
    ]
    if retry:
        verify_batch(previous, records)
    placed: dict[str, T] = {}
    pending: list[T] = []
    held = each_together(lookup, records)
    previous_by_id = {item.client_order_id: item for item in previous}
    for record, existing_order in zip(records, held, strict=True):
        known_order = reconcile(
            record,
            previous_by_id.get(record.client_order_id),
            existing_order,
            translate=translate,
        )
        if known_order is None:
            pending.append(record)
        else:
            placed[record.client_order_id] = known_order

    return records, placed, pending
