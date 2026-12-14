"""Small SQL helpers shared by node implementations."""

from __future__ import annotations

__all__ = ["quote_ident", "sql_lit"]


def quote_ident(name: str) -> str:
    """Quote a SQL identifier, escaping embedded double quotes."""
    return '"' + name.replace('"', '""') + '"'


def sql_lit(text: str) -> str:
    """Quote a SQL string literal, escaping embedded single quotes."""
    return "'" + text.replace("'", "''") + "'"
