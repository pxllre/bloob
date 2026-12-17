"""Helpers for building SQL from keyword arguments without trusting the keys."""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

# Column names per table, read once from the live schema. Auto-sync runs before
# any model call, so the first lookup already sees every column scheme.sql adds.
_COLUMN_CACHE: dict[str, frozenset[str]] = {}


def quote_ident(name: str) -> str:
    """Quote a SQL identifier."""
    return '"' + name.replace('"', '""') + '"'


async def table_columns(pg, table: str) -> frozenset[str]:
    """Return the column names of ``table`` (cached after the first lookup)."""
    cols = _COLUMN_CACHE.get(table)
    if cols is None:
        rows = await pg.fetch(
            """SELECT column_name FROM information_schema.columns
               WHERE table_schema = current_schema() AND table_name = $1""",
            table,
        )
        cols = frozenset(r["column_name"] for r in rows)
        if cols:
            _COLUMN_CACHE[table] = cols
    return cols


async def checked_columns(pg, table: str, keys: Iterable[str], protected: Iterable[str] = ()) -> list[str]:
    """Validate ``keys`` against ``table``'s real columns and return them quoted.

    Raises ``ValueError`` for an unknown or protected column, so a bad key never
    reaches the SQL text. ``protected`` lists key columns callers may not set
    (``id``, ``guild_id`` ...).
    """
    keys = list(keys)
    allowed = await table_columns(pg, table) - frozenset(protected)
    bad = [k for k in keys if not isinstance(k, str) or k not in allowed]
    if bad:
        raise ValueError(f"Invalid column(s) for {table}: {', '.join(map(repr, bad))}")
    return [quote_ident(k) for k in keys]


def decode_json(value: Any, default: Any = None) -> Any:
    """Return a JSON(B) value as a Python object.

    Rows written before the double-encoding fix hold a JSON *string* that
    contains the real document; asyncpg's codec hands those back as ``str``.
    """
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return default
    return default if value is None else value
