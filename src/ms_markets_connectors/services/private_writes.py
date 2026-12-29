"""Batched writes for connector-owned tables. Markets mutations go through the Markets API."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

STATEMENT_LIST_LIMIT = 32


def _delete_in_statement(table: type[Any], column: str, values: list[Any], dialect: str) -> Any:
    """``DELETE FROM table WHERE column IN (values)``, the same in every dialect."""
    from sqlalchemy import delete

    return delete(table).where(getattr(table, column).in_(values))


def _insert_statement(table: type[Any], rows: list[dict[str, Any]], dialect: str) -> Any:
    """``INSERT INTO table VALUES (rows)``, the same in every dialect."""
    from sqlalchemy import insert

    return insert(table).values(rows)


class OwnTableWrites:
    """Writes to this application's own tables, sent as one MetaTables transaction (#46).

    The deletes and inserts added here run in the order they were added, as one statement list
    (MetaTables ADR 0026): all of them, or none. A list longer than ``STATEMENT_LIST_LIMIT``
    goes as several transactions, in order. Each write is one statement per
    ``MARKETS_BATCH_SIZE`` keys or rows. ``entries`` names each one, ``(kind, table, column,
    values)``, for tests and logs.
    """

    def __init__(self, *, start_runtime: Callable[[], Any], name: str) -> None:
        self._start_runtime = start_runtime
        self._name = name
        self.entries: list[tuple[str, str, str, list[Any]]] = []
        self._builders: list[Any] = []
        self._tables: list[type[Any]] = []

    def __len__(self) -> int:
        return len(self._builders)

    def _remember(self, table: type[Any]) -> None:
        if table not in self._tables:
            self._tables.append(table)

    def delete_in(self, table: type[Any], column: str, values: Sequence[Any]) -> Any:
        """Delete the rows whose ``column`` is one of ``values``."""
        from functools import partial

        from ms_markets_connectors.services.markets import batches

        for batch in batches(values):
            self.entries.append(("delete", table.__name__, column, batch))
            self._builders.append(partial(_delete_in_statement, table, column, batch))
            self._remember(table)
        return self

    def insert_missing(
        self,
        table: type[Any],
        rows: Sequence[dict[str, Any]],
        *,
        conflict_columns: Sequence[str],
    ) -> Any:
        """Insert ``rows``, leaving a row whose ``conflict_columns`` are already stored as it is."""
        from ms_markets_connectors.services.markets import MARKETS_BATCH_SIZE

        rows = list(rows)
        for start in range(0, len(rows), MARKETS_BATCH_SIZE):
            chunk = rows[start : start + MARKETS_BATCH_SIZE]
            self.entries.append(("insert", table.__name__, ",".join(conflict_columns), chunk))

            def build(dialect: str, chunk: list[dict[str, Any]] = chunk) -> Any:
                from sqlalchemy.dialects.postgresql import insert as postgresql_insert
                from sqlalchemy.dialects.sqlite import insert as sqlite_insert

                insert = postgresql_insert if dialect == "postgresql" else sqlite_insert
                return (
                    insert(table)
                    .values(chunk)
                    .on_conflict_do_nothing(
                        index_elements=[table.__table__.c[name] for name in conflict_columns]
                    )
                )

            self._builders.append(build)
            self._remember(table)
        return self

    def insert(self, table: type[Any], rows: Sequence[dict[str, Any]]) -> Any:
        """Insert ``rows``; a row already stored fails the whole transaction."""
        from functools import partial

        from ms_markets_connectors.services.markets import MARKETS_BATCH_SIZE

        rows = list(rows)
        for start in range(0, len(rows), MARKETS_BATCH_SIZE):
            chunk = rows[start : start + MARKETS_BATCH_SIZE]
            self.entries.append(("insert", table.__name__, "", chunk))
            self._builders.append(partial(_insert_statement, table, chunk))
            self._remember(table)
        return self

    def extend(self, other: Any) -> Any:
        """Add ``other``'s writes after these, in their order."""
        self.entries.extend(other.entries)
        self._builders.extend(other._builders)
        for table in other._tables:
            self._remember(table)
        return self

    def run(self) -> None:
        """Send the writes, in order, as one transaction per ``STATEMENT_LIST_LIMIT``."""
        from msm.bootstrap import resolve_runtime
        from msm.repositories.base import (
            compile_markets_statements,
            execute_markets_write,
            resolve_markets_sql_target,
        )

        if not self._builders:
            return
        self._start_runtime()
        runtime = resolve_runtime(models=list(self._tables), row_model_name=self._name)
        data_source_uid, dialect = resolve_markets_sql_target(runtime.context)
        statements = [build(dialect) for build in self._builders]
        for start in range(0, len(statements), STATEMENT_LIST_LIMIT):
            execute_markets_write(
                compile_markets_statements(
                    statements[start : start + STATEMENT_LIST_LIMIT],
                    context=runtime.context,
                    operation="delete",
                    data_source_uid=data_source_uid,
                    dialect=dialect,
                ),
                context=runtime.context,
            )
