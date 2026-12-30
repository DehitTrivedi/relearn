"""What models have cost, and the answers they gave.

Money is held in whole nanodollars, so sums are exact. This is kept apart from the
index, which can be deleted and rebuilt. The spending record cannot.
"""

import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

NANO = 1_000_000_000

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY,
    month TEXT NOT NULL,
    model TEXT NOT NULL,
    cost INTEGER NOT NULL,
    settled INTEGER NOT NULL DEFAULT 0,
    made_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS responses (
    key TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    text TEXT NOT NULL,
    saved_at TEXT NOT NULL
);
"""


class OverLimitError(Exception):
    """A call could take the month's cost over the limit, so it was not sent."""

    def __init__(self, most: int, spent: int, limit: int) -> None:
        super().__init__(
            f"Not sent. This request could cost up to ${most / NANO:.4f}. "
            f"${spent / NANO:.4f} of this month's ${limit / NANO:.2f} limit is already used."
        )


class ModelStore:
    def __init__(
        self,
        path: Path | str,
        limit: int,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.limit = limit
        self._now = now
        # Each statement is saved at once. The timeout lets two runs take turns.
        self._db = sqlite3.connect(path, timeout=30, isolation_level=None)
        self._db.executescript(SCHEMA)

    def __enter__(self) -> "ModelStore":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._db.close()

    def reserve(self, model: str, most: int) -> int:
        """Set aside the most a call could cost, and return a number for the call."""
        if most < 0:
            raise ValueError("cost must not be negative")
        # Taking the write lock first stops two runs from both seeing room for one call.
        self._db.execute("BEGIN IMMEDIATE")
        try:
            spent = self.spent()
            if spent + most > self.limit:
                raise OverLimitError(most, spent, self.limit)
            call = self._db.execute(
                "INSERT INTO calls (month, model, cost, made_at) VALUES (?, ?, ?, ?)",
                (self._month(), model, most, self._now().isoformat()),
            ).lastrowid
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")
        return call

    def settle(self, call: int, cost: int) -> None:
        """Replace the amount set aside with the real cost."""
        if cost < 0:
            raise ValueError("cost must not be negative")
        self._db.execute("UPDATE calls SET cost = ?, settled = 1 WHERE id = ?", (cost, call))

    def spent(self) -> int:
        """This month's cost, with the amounts still set aside."""
        query = "SELECT coalesce(sum(cost), 0) FROM calls WHERE month = ?"
        return self._db.execute(query, (self._month(),)).fetchone()[0]

    def saved(self, key: str) -> str | None:
        row = self._db.execute("SELECT text FROM responses WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def save(self, key: str, model: str, text: str) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO responses (key, model, text, saved_at) VALUES (?, ?, ?, ?)",
            (key, model, text, self._now().isoformat()),
        )

    def _month(self) -> str:
        return self._now().astimezone(UTC).strftime("%Y-%m")
