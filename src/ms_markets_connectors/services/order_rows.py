"""Build immutable execution state and fill records for a provider batch."""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from decimal import Decimal, InvalidOperation
from typing import Any

from ms_markets_connectors.services.execution import (
    QUANTITY_TOLERANCE,
    OrderLegSpec,
    Side,
)

ORDER_SIDE_SIGN: dict[str, int] = {"buy": 1, "sell": -1}

ORDER_STATUSES: tuple[str, ...] = (
    "submitted",
    "partially_filled",
    "filled",
    "cancelled",
    "rejected",
    "expired",
    "failed",
)

TERMINAL_ORDER_STATUSES: frozenset[str] = frozenset(
    {"filled", "cancelled", "rejected", "expired", "failed"}
)


def _enum_str(value: Any) -> str | None:
    if value is None:
        return None
    return str(value.value if hasattr(value, "value") else value)


def _float(value: Any, default: float | None = None) -> float | None:
    if value is None or value == "":
        return default
    try:
        return float(Decimal(str(value)))
    except (InvalidOperation, ValueError, TypeError):
        return default


def _utc(value: Any) -> dt.datetime | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        parsed = value
    else:
        parsed = dt.datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.UTC)
    return parsed.astimezone(dt.UTC)


def _iso(value: dt.datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def is_whole_quantity(quantity: float) -> bool:
    return math.isclose(quantity, round(quantity), abs_tol=QUANTITY_TOLERANCE)


@dataclass(slots=True)
class StoredOrder:
    """The connector's view of one order in a batch, as stored on the ``OrderManager`` row."""

    client_order_id: str
    asset_identifier: str
    symbol: str
    side: Side
    quantity: float
    status: str = "submitted"
    broker_order_id: str | None = None
    venue_status: str | None = None
    filled_quantity: float = 0.0
    average_fill_price: float | None = None
    submitted_at: dt.datetime | None = None
    updated_at: dt.datetime | None = None
    # When the order reached its terminal state (filled, cancelled, expired...). Stable once set,
    # so the ``TradesTS`` row it keys is written once.
    terminal_at: dt.datetime | None = None
    message: str | None = None
    order_type: str = "market"
    time_in_force: str = "day"
    venue_symbol: str | None = None
    # The order's Markets ``Order`` uid (ms-markets ADR 0064): minted when the order is first
    # placed, kept on the batch, and the key of its state rows and trades.
    order_uid: str | None = None

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL_ORDER_STATUSES

    @property
    def side_sign(self) -> int:
        return ORDER_SIDE_SIGN[self.side]

    def to_payload(self) -> dict[str, Any]:
        payload = asdict(self)
        for key in ("submitted_at", "updated_at", "terminal_at"):
            payload[key] = _iso(payload[key])
        return payload

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> StoredOrder:
        values = dict(payload)
        for key in ("submitted_at", "updated_at", "terminal_at"):
            values[key] = _utc(values.get(key))
        if not values.get("order_uid") and values.get("client_order_id"):
            # Recorded before ms-markets 6.0.0: revision 0036 gave the order this uid.
            from msm.time_index.execution.upgrade import order_uid_for_identifier

            values["order_uid"] = str(order_uid_for_identifier(str(values["client_order_id"])))
        known = {name for name in cls.__dataclass_fields__}
        return cls(**{key: value for key, value in values.items() if key in known})

    @classmethod
    def from_leg(cls, leg: OrderLegSpec) -> StoredOrder:
        return cls(
            client_order_id=leg.client_order_id,
            asset_identifier=leg.asset_identifier,
            symbol=leg.symbol,
            side=leg.side,
            quantity=float(leg.quantity),
            order_type=leg.order_type,
            time_in_force=leg.time_in_force,
        )


def _terminal_time(order: Any, status: str) -> dt.datetime | None:
    if status not in TERMINAL_ORDER_STATUSES:
        return None
    for name in ("filled_at", "canceled_at", "expired_at", "failed_at", "updated_at"):
        when = _utc(getattr(order, name, None))
        if when is not None:
            return when
    return None


def rejected_record(
    record: StoredOrder, *, message: str, when: dt.datetime, status: str = "rejected"
) -> StoredOrder:
    """Return ``record`` as refused by provider at submission (no broker order exists)."""
    return replace(
        record,
        status=status,
        message=message,
        submitted_at=record.submitted_at or when,
        updated_at=when,
        terminal_at=when,
    )


def _order_state(record: StoredOrder, *, venue: str) -> dict[str, Any] | None:
    """The order's ``OrdersTS`` row, keyed by its submission time so re-syncs update it in place."""
    order_time = record.submitted_at or record.updated_at
    if order_time is None:
        return None
    return {
        "order_time": order_time,
        "order_remote_id": record.broker_order_id,
        "status": record.status,
        "filled_quantity": float(record.filled_quantity),
        "filled_price": record.average_fill_price,
        "comments": record.message,
        "venue_metadata": {
            "venue": venue,
            "symbol": record.venue_symbol or record.symbol,
            "venue_status": record.venue_status,
            f"{venue}_asset_id": getattr(record, f"{venue}_asset_id"),
        },
    }


def _order_fill(
    record: StoredOrder, *, batch_id: str, cash_asset_identifier: str, venue: str
) -> dict[str, Any] | None:
    """The order's ``TradesTS`` row once it is terminal with a fill: provider reports cumulative
    fills only. It takes the order's uid, account and asset from the order it is written under."""
    if not record.terminal or record.filled_quantity <= 0 or record.terminal_at is None:
        return None
    price = float(record.average_fill_price or 0.0)
    return {
        "trade_time": record.terminal_at,
        "trade_identifier": f"{record.client_order_id}:fill",
        "trade_side": record.side_sign,
        "quantity": float(record.filled_quantity),
        "price": price,
        "commission": 0.0,
        "commission_asset_identifier": cash_asset_identifier,
        "settlement_cost": float(record.filled_quantity) * price,
        "settlement_asset_identifier": cash_asset_identifier,
        "comments": batch_id,
        "venue_metadata": {
            "venue": venue,
            "symbol": record.venue_symbol or record.symbol,
            "broker_order_id": record.broker_order_id,
        },
    }


def execution_rows(
    records: list[StoredOrder],
    *,
    account_identifier: str,
    batch_id: str,
    cash_asset_identifier: str,
    order_fill: Callable[..., Any],
    order_state: Callable[..., Any],
) -> list[dict[str, Any]]:
    """Each order with its state row and fill, as ``write_execution`` takes them: one entry per
    order that has a row to write, under the order's uid, account and asset."""
    entries: list[dict[str, Any]] = []
    for record in records:
        state = order_state(record)
        fill = order_fill(record, batch_id=batch_id, cash_asset_identifier=cash_asset_identifier)
        if state is None and fill is None:
            continue
        entries.append(
            {
                "order": {
                    "uid": record.order_uid,
                    "account_identifier": account_identifier,
                    "asset_identifier": record.asset_identifier,
                },
                "states": [state] if state is not None else [],
                "trades": [fill] if fill is not None else [],
            }
        )
    return entries
