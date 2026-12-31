"""Set-based holdings for connector-owned accounts on the Markets remote API."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from .sync_context import counted


@dataclass(frozen=True)
class Snapshot:
    account_uid: UUID
    holdings_set_uid: UUID
    time_index: datetime
    holdings: list[dict[str, Any]]


def _utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("An aware observation time is required.")
    return value.astimezone(UTC)


def validate_report(snapshot: Any) -> None:
    """An incomplete cash or position response cannot establish a flat account."""

    def validate_amount(value: Any) -> None:
        try:
            number = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError):
            raise ValueError("Missing or invalid holdings amount.") from None
        if not number.is_finite():
            raise ValueError("A finite holdings amount is required.")

    if not isinstance(getattr(snapshot, "positions", None), (list, tuple)):
        raise TypeError("A complete list of positions is required.")
    validate_amount(getattr(snapshot.account, "cash", None))
    for position in snapshot.positions:
        validate_amount(getattr(position, "qty", None))


def read_snapshot(account_uid: UUID | str, at: datetime | None = None) -> Snapshot | None:
    """Read an exact or latest set, including an explicitly published zero-row set.

    Use for an authorized, connector-owned account where a header with no rows
    signifies a complete flat observation. A missing set returns None. Never use
    a row-only latest read since that can select a position from an older set.
    """
    from msm.api.accounts import AccountHoldingsSet, AccountHoldingsSnapshots

    account = UUID(str(account_uid))
    filters = {} if at is None else {"time_index": _utc(at)}
    headers = counted(
        "markets",
        AccountHoldingsSet.filter,
        account_uid=account,
        order_by="-time_index",
        limit=2,
        **filters,
    )
    if not headers:
        return None
    header = headers[0]
    when = _utc(header.time_index)
    if (
        header.account_uid != account
        or (at is not None and when != at)
        or (len(headers) > 1 and (at is not None or headers[1].time_index >= when))
    ):
        raise ValueError("Ambiguous or conflicting Markets holdings set.")
    found = counted(
        "markets",
        AccountHoldingsSnapshots.get,
        account_uid=account,
        holdings_date=when,
        include_asset_detail=True,
    )
    if found is None:
        raise ValueError("Markets account unavailable.")
    rows = found["holdings"]
    if found == {"holdings_set_uid": None, "holdings_date": None, "holdings": []}:
        # Markets 6.6.3 returns this for a time without position rows. Only the
        # independently verified header above establishes a flat observation.
        if header.source_storage_table_uid is not None:
            raise ValueError("Missing holdings from an external storage table.")
    elif (
        not isinstance(rows, list)
        or (not rows and header.source_storage_table_uid is not None)
        or UUID(str(found["holdings_set_uid"])) != header.uid
        or datetime.fromisoformat(str(found["holdings_date"])) != when
        or any(datetime.fromisoformat(str(row["time_index"])) != when for row in rows)
    ):
        raise ValueError("Conflicting Markets holdings.")
    return Snapshot(account, header.uid, when, rows)


def publish_flat(account_uid: UUID | str, at: datetime) -> UUID:
    """Record a verified flat observation at an immutable account and observation time.

    The unique (account_uid, time_index) insert claims this observation.
    All concurrent publishers must also refuse to overwrite that key.
    Reconcile a lost response or competing insert by exact key.
    Never overwrite a nonempty snapshot or invent a zero-quantity position.
    """
    from msm.api.accounts import AccountHoldingsSet

    account, when = UUID(str(account_uid)), _utc(at)

    def verify():
        snapshot = read_snapshot(account, when)
        if snapshot is not None and snapshot.holdings:
            raise ValueError("Conflicting Markets holdings.")
        return snapshot

    if existing := verify():
        return existing.holdings_set_uid
    try:
        receipt = counted(
            "markets", AccountHoldingsSet.create, account_uid=account, time_index=when
        )
    except PermissionError:
        raise
    except Exception:
        if existing := verify():
            return existing.holdings_set_uid
        raise
    saved = verify()
    if (
        saved is None
        or saved.holdings_set_uid != receipt.uid
        or receipt.account_uid != account
        or receipt.time_index != when
    ):
        raise ValueError("Invalid flat holdings receipt.")
    return saved.holdings_set_uid
