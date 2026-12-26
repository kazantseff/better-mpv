"""Viewing records, ledger import and reporting."""

from datetime import date

# Local samples and retained cards only replace older progress. Ledger events
# can carry a correction with the same second-resolution timestamp.
SAVE_PROGRESS = """INSERT INTO progress VALUES (?,?,?,?,?)
    ON CONFLICT(path) DO UPDATE SET updated=excluded.updated, position=excluded.position,
    duration=excluded.duration, finished=excluded.finished
    WHERE progress.updated < excluded.updated"""


def parse_day(value):
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None
