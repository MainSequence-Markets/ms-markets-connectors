"""Resolve the instruments in a frozen observation before publishing any holdings."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID


@dataclass(frozen=True)
class Perpetual:
    """One exact native symbol in an ordered, network-specific venue response."""

    symbol: str
    native_id: int
    size_decimals: int
    delisted: bool


def perpetual_universe(rows: Iterable[tuple[str, int, bool]]) -> dict[str, Perpetual]:
    """Preserve ordinals, including delisted rows. Symbols are case sensitive."""
    result = {}
    for ordinal, (symbol, precision, delisted) in enumerate(rows):
        if (
            not isinstance(symbol, str)
            or not symbol
            or symbol.strip() != symbol
            or symbol in result
            or type(precision) is not int
            or not 0 <= precision <= 38
            or type(delisted) is not bool
        ):
            raise ValueError("Invalid or ambiguous perpetual universe")
        result[symbol] = Perpetual(symbol, ordinal, precision, delisted)
    if not result:
        raise ValueError("Empty perpetual universe")
    return result


def held_perpetuals(
    universe: Mapping[str, Perpetual], positions: Mapping[str, str]
) -> dict[str, Perpetual]:
    """Validate the entire nonzero book before allowing any catalog writes."""
    required = {}
    for symbol, raw in positions.items():
        size = Decimal(raw)
        if not size.is_finite():
            raise ValueError("Non-finite position")
        if not size:
            continue
        contract = universe.get(symbol)
        if contract is None or contract.symbol != symbol or contract.delisted:
            raise ValueError("Unknown or delisted perpetual")
        # Inspect the decimal tuple directly so context rounding cannot hide extra digits.
        digits = size.as_tuple()
        places = -int(digits.exponent) - contract.size_decimals
        if places > 0 and any(digits.digits[-places:]):
            raise ValueError("Position violates native size increment")
        required[symbol] = contract
    return required


def ensure_catalog_rows(
    identifiers: Iterable[str],
    *,
    read_verified: Callable[[list[str]], Mapping[str, UUID]],
    create_missing: Callable[[list[str]], Mapping[str, UUID]],
) -> dict[str, UUID]:
    """Resolve just the required rows under the provider's registration guard.

    The reader must validate stored terms and omit only absent rows. The writer
    must use deterministic identities, write only missing rows and return their
    UIDs. Reconcile concurrent creation or a lost receipt by exact readback.
    """
    keys = list(dict.fromkeys(identifiers))
    if not keys:
        return {}

    def read() -> dict[str, UUID]:
        rows = dict(read_verified(keys))
        if not rows.keys() <= set(keys) or any(not isinstance(uid, UUID) for uid in rows.values()):
            raise ValueError("Unexpected catalog identity")
        if len(set(rows.values())) != len(rows):
            raise ValueError("Duplicate catalog identity")
        return rows

    existing = read()
    missing = [key for key in keys if key not in existing]
    if not missing:
        return existing
    try:
        written = dict(create_missing(missing))
    except PermissionError:
        raise
    except Exception:
        verified = read()
        if len(verified) != len(keys) or not existing.items() <= verified.items():
            raise
        return verified
    verified = read()
    if written.keys() != set(missing) or verified != existing | written:
        raise ValueError("Catalog readback does not match the registration receipt")
    return verified
