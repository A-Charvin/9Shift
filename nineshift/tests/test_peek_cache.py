"""Tests for the CSV peek cache: identity on hit, invalidation on change."""

from __future__ import annotations

import os
import pathlib
import time

from nineshift.engine.peek_cache import clear_peek_cache, peek_csv


def test_peek_returns_columns(addresses_csv: pathlib.Path) -> None:
    clear_peek_cache()
    result = peek_csv(str(addresses_csv))
    names = result.column_names()
    assert names == [
        "ADDRESS_ID",
        "HOUSE_NUM",
        "STREET_NAME",
        "CITY",
        "STATE",
        "LATITUDE",
        "LONGITUDE",
    ]
    # Delimiter detected as comma.
    assert result.delimiter == ","


def test_peek_cache_hit_returns_same_object(addresses_csv: pathlib.Path) -> None:
    clear_peek_cache()
    first = peek_csv(str(addresses_csv))
    second = peek_csv(str(addresses_csv))
    assert first is second


def test_peek_invalidates_on_mtime_change(
    addresses_csv: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    clear_peek_cache()
    target = tmp_path / "data.csv"
    target.write_text("A,B\n1,2\n", encoding="utf-8")
    first = peek_csv(str(target))
    # Bump mtime forward to force a re-peek.
    time.sleep(0.02)
    os.utime(target, (time.time() + 5, time.time() + 5))
    second = peek_csv(str(target))
    assert first is not second


def test_peek_reflects_content_change(tmp_path: pathlib.Path) -> None:
    clear_peek_cache()
    target = tmp_path / "data.csv"
    target.write_text("A,B\n1,2\n", encoding="utf-8")
    first = peek_csv(str(target))
    assert first.column_names() == ["A", "B"]
    time.sleep(0.02)
    os.utime(target, (time.time() + 10, time.time() + 10))
    target.write_text("X,Y,Z\n1,2,3\n", encoding="utf-8")
    second = peek_csv(str(target))
    assert second.column_names() == ["X", "Y", "Z"]


def test_peek_detects_semicolon_delimiter(tmp_path: pathlib.Path) -> None:
    clear_peek_cache()
    target = tmp_path / "semi.csv"
    target.write_text("A;B;C\n1;2;3\n4;5;6\n", encoding="utf-8")
    result = peek_csv(str(target))
    assert result.delimiter == ";"
    assert result.column_names() == ["A", "B", "C"]
