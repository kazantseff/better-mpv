"""Viewing records, ledger import and reporting."""

from __future__ import annotations

from datetime import date


def parse_day(value):
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None
