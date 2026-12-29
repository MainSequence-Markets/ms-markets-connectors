"""Capability ports are independent of deployment and persistence."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol


@dataclass(frozen=True)
class Instrument:
    identifier: str
    native_id: str
    price_identifier: str | None = None
    trading_identifier: str | None = None
    currency: str | None = None
    unit: str | None = None
    calendar: str | None = None


class InstrumentCatalog(Protocol):
    def resolve(self, identifiers: Sequence[str]) -> Mapping[str, Instrument]: ...


class AccountReader(Protocol):
    def snapshot(self, account_uid: str) -> Mapping[str, Any]: ...


class PriceSource(Protocol):
    def bars(
        self, instruments: Sequence[Instrument], *, start: datetime, end: datetime
    ) -> Iterable[Mapping[str, Any]]: ...


class PortfolioPolicy(Protocol):
    calendar: str
    annualization: int

    def build_configuration(self, configuration_uid: str) -> Any: ...


class ExecutionHistory(Protocol):
    def fills(self, account_uid: str) -> Iterable[Mapping[str, Any]]: ...


class ExecutionVenue(Protocol):
    def lookup(self, account_uid: str, client_order_id: str) -> Any: ...
    def submit(self, account_uid: str, order: Any) -> Any: ...
    def cancel(self, account_uid: str, client_order_id: str) -> Any: ...


@dataclass(frozen=True)
class Provider:
    catalog: InstrumentCatalog
    accounts: AccountReader | None = None
    prices: PriceSource | None = None
    portfolios: PortfolioPolicy | None = None
    history: ExecutionHistory | None = None
    execution: ExecutionVenue | None = None

    def capabilities(self) -> tuple[str, ...]:
        return tuple(
            key
            for key in ("catalog", "accounts", "prices", "portfolios", "history", "execution")
            if getattr(self, key) is not None
        )

    def import_history(self, account_uid: str, *, insert_once) -> int:
        """The provider store enforces uniqueness across calls on account and native fill ID."""
        if self.history is None:
            raise ValueError("Execution history is unavailable")
        count = 0
        for fill in self.history.fills(account_uid):
            if fill["account_uid"] != account_uid or not fill["fill_id"]:
                raise ValueError("Invalid execution history row")
            count += bool(insert_once(account_uid, fill["fill_id"], fill))
        return count
