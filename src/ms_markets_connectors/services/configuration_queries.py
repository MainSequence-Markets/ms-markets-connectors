"""Filter, count and page connector-owned configurations within the provider's scope."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, or_, select

from ms_markets_connectors.services.bars import ASSET_SOURCES


@dataclass(frozen=True, slots=True, kw_only=True)
class ConfigurationQuery:
    """Bind the concrete table and the mandatory installation predicate before any read."""

    table: type[Any]
    model: type[Any]
    context: Any
    scope: tuple[Any, ...]

    def _read(self, statement: Any) -> list[dict[str, Any]]:
        from msm.api.base import operation_result_rows
        from msm.repositories.base import compile_markets_statement, execute_markets_operation

        operation = compile_markets_statement(statement, context=self.context, operation="select")
        return operation_result_rows(execute_markets_operation(operation, context=self.context))

    def _models(self, statement: Any) -> list[Any]:
        return [self.model.model_validate(row) for row in self._read(statement)]

    def _ordered(self, statement: Any, ordering: str, *, bars: bool) -> Any:
        table = self.table
        columns = {"name": table.name, "updated_at": table.updated_at}
        if bars:
            columns["frequency_id"] = table.frequency_id
        column = columns.get(ordering.removeprefix("-"))
        if column is None:
            label = "bar-configuration" if bars else "portfolio configuration"
            raise ValueError(f"Unsupported {label} ordering {ordering!r}.")
        order = column.desc() if ordering.startswith("-") else column.asc()
        return statement.order_by(order, table.uid.asc())

    def _page(
        self,
        statement: Any,
        *,
        limit: int,
        offset: int,
        search: str | None,
        account_uids: Sequence[Any] | None,
        uids: Sequence[Any] | None,
        search_column: Any,
        ordering: str | None,
        bars: bool = False,
    ) -> tuple[list[Any], int]:
        table = self.table
        statement = statement.where(*self.scope)
        if account_uids is not None:
            accounts = [uuid.UUID(str(uid)) for uid in account_uids]
            if not accounts:
                return [], 0
            statement = statement.where(table.account_uid.in_(accounts))
        if uids is not None:
            statement = statement.where(table.uid.in_([uuid.UUID(str(uid)) for uid in uids]))
        if search:
            pattern = f"%{search.strip()}%"
            statement = statement.where(
                or_(table.name.ilike(pattern), search_column.ilike(pattern))
            )
        ordered = (
            self._ordered(statement, ordering, bars=bars)
            if ordering is not None
            else statement.order_by(table.name.asc(), table.uid.asc())
        )
        rows = self._models(ordered.limit(limit).offset(offset))
        if len(rows) < limit and (rows or offset == 0):
            return rows, offset + len(rows)
        count = self._read(select(func.count().label("count")).select_from(statement.subquery()))
        return rows, int(count[0].get("count", 0)) if count else 0

    def bars(
        self,
        *,
        enabled: bool | None,
        scheduled: bool | None,
        asset_source: str | None,
        portfolio_owned: bool | None,
        ordering: str,
        **page: Any,
    ) -> tuple[list[Any], int]:
        table = self.table
        statement = select(table)
        if enabled is not None:
            statement = statement.where(table.enabled == enabled)
        if scheduled is not None:
            statement = statement.where(table.scheduled == scheduled)
        if asset_source is not None:
            source = asset_source.strip().lower()
            if source not in ASSET_SOURCES:
                raise ValueError(f"Unsupported asset_source filter {asset_source!r}.")
            statement = statement.where(table.asset_source == source)
        if portfolio_owned is not None:
            column = table.portfolio_configuration_uid
            statement = statement.where(
                column.is_not(None) if portfolio_owned else column.is_(None)
            )
        return self._page(
            statement, search_column=table.description, ordering=ordering, bars=True, **page
        )

    def portfolios(
        self,
        *,
        signal_definition_uid: Any,
        key: str | None,
        definitions: type[Any],
        ordering: str,
        **page: Any,
    ) -> tuple[list[Any], int]:
        table = self.table
        statement = select(table)
        if signal_definition_uid is not None:
            statement = statement.where(
                table.signal_definition_uid == uuid.UUID(str(signal_definition_uid))
            )
        if key is not None:
            statement = statement.where(
                table.signal_definition_uid.in_(
                    select(definitions.uid).where(definitions.key == key)
                )
            )
        return self._page(statement, search_column=table.description, ordering=ordering, **page)

    def signals(self, **page: Any) -> tuple[list[Any], int]:
        return self._page(select(self.table), search_column=self.table.key, ordering=None, **page)

    def scheduled_bars(self) -> list[uuid.UUID]:
        table = self.table
        statement = (
            select(table.uid)
            .where(*self.scope, table.enabled.is_(True), table.scheduled.is_(True))
            .order_by(table.name.asc(), table.uid.asc())
        )
        return [uuid.UUID(str(row["uid"])) for row in self._read(statement)]

    def scheduled_portfolios(self) -> list[Any]:
        table = self.table
        statement = (
            select(table)
            .where(table.scheduled.is_(True), *self.scope)
            .order_by(table.name.asc(), table.uid.asc())
        )
        return self._models(statement)

    def by_uids(self, uids: Sequence[Any]) -> dict[str, Any]:
        from ms_markets_connectors.services.markets import read_in_batches

        table = self.table

        def read(batch: list[Any]) -> list[Any]:
            return self._models(
                select(table).where(
                    table.uid.in_([uuid.UUID(str(uid)) for uid in batch]), *self.scope
                )
            )

        keys = list(dict.fromkeys(str(uid) for uid in uids if uid is not None))
        return {str(row.uid): row for row in read_in_batches(read, keys)}
