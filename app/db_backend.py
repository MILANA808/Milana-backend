"""Shared SQLite/PostgreSQL connection layer for AKSI persistence."""
from __future__ import annotations

import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


def database_url() -> str | None:
    value = (os.getenv("AKSI_DATABASE_URL") or os.getenv("DATABASE_URL") or "").strip()
    if value.startswith("postgres://"):
        value = "postgresql://" + value[len("postgres://"):]
    return value or None


def is_postgres() -> bool:
    return database_url() is not None


def _postgres_sql(statement: str) -> str:
    # Current store queries use qmark parameters and one SQLite AUTOINCREMENT
    # declaration. Keep the compatibility translation narrow and test it.
    statement = re.sub(
        r"INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT",
        "BIGSERIAL PRIMARY KEY",
        statement,
        flags=re.IGNORECASE,
    )
    statement = re.sub(
        r"\\bexpires_at\\s+REAL\\b",
        "expires_at DOUBLE PRECISION",
        statement,
        flags=re.IGNORECASE,
    )
    return statement.replace("?", "%s")


class _HybridRow(dict):
    """Mapping row that also preserves sqlite3.Row-style integer indexing."""

    def __init__(self, columns: list[str], values: tuple[Any, ...]):
        super().__init__(zip(columns, values))
        self._values = values

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


class _Cursor:
    def __init__(self, cursor: Any):
        self._cursor = cursor

    def _row(self, row: Any) -> Any:
        if row is None:
            return None
        columns = [column.name for column in self._cursor.description]
        return _HybridRow(columns, tuple(row))

    def fetchone(self) -> Any:
        return self._row(self._cursor.fetchone())

    def fetchall(self) -> list[Any]:
        return [self._row(row) for row in self._cursor.fetchall()]

    @property
    def rowcount(self) -> int:
        return self._cursor.rowcount

    @property
    def description(self) -> Any:
        return self._cursor.description

    def __iter__(self):
        for row in self._cursor:
            yield self._row(row)


class _PostgresConnection:
    def __init__(self, connection: Any):
        self._connection = connection

    def execute(self, statement: str, parameters: Any = ()) -> _Cursor:
        return _Cursor(self._connection.execute(_postgres_sql(statement), parameters))

    def executemany(self, statement: str, parameters: Any) -> _Cursor:
        cursor = self._connection.cursor()
        cursor.executemany(_postgres_sql(statement), parameters)
        return _Cursor(cursor)


@contextmanager
def connect(path: str | Path | None = None, *, timeout: int = 30, wal: bool = False) -> Iterator[Any]:
    """Open one transaction and close its connection on exit.

    PostgreSQL is selected by AKSI_DATABASE_URL (preferred) or DATABASE_URL.
    Otherwise the caller's SQLite path is used, preserving isolated local tests.
    """
    url = database_url()
    if url:
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "PostgreSQL was selected but psycopg is not installed; install requirements.txt"
            ) from exc
        raw = psycopg.connect(url, connect_timeout=timeout)
        try:
            yield _PostgresConnection(raw)
            raw.commit()
        except Exception:
            raw.rollback()
            raise
        finally:
            raw.close()
        return

    if path is None:
        raise ValueError("a SQLite path is required when PostgreSQL is not configured")
    sqlite_path = str(path)
    Path(sqlite_path).parent.mkdir(parents=True, exist_ok=True)
    raw = sqlite3.connect(sqlite_path, timeout=timeout)
    raw.row_factory = sqlite3.Row
    try:
        if wal:
            raw.execute("PRAGMA busy_timeout=30000")
            raw.execute("PRAGMA journal_mode=WAL")
        yield raw
        raw.commit()
    except Exception:
        raw.rollback()
        raise
    finally:
        raw.close()


def is_unique_violation(error: BaseException) -> bool:
    if isinstance(error, sqlite3.IntegrityError):
        return True
    return getattr(error, "sqlstate", None) == "23505"
