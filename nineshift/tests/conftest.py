"""Shared pytest fixtures."""

from __future__ import annotations

import pathlib

import pytest

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


@pytest.fixture
def addresses_csv() -> pathlib.Path:
    """Path to the 10-row sample CSV used across tests."""
    return FIXTURES / "addresses.csv"
