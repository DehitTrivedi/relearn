"""Local SQLite index of what has been found."""

import sqlite3
from pathlib import Path

from relearn.models import SourceItem

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS topic_items (
    position INTEGER PRIMARY KEY,
    topic TEXT NOT NULL,
    item_id TEXT NOT NULL REFERENCES items(id),
    UNIQUE (topic, item_id)
);
"""


def clean_topic(topic: str) -> str:
    """Make "Machine  Learning" and "machine learning" the same topic."""
    return " ".join(topic.split()).casefold()


class Store:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(SCHEMA)

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._db.close()

    def save(self, item: SourceItem, topic: str) -> bool:
        """Save an item under a topic. Return True if the item is new.

        Saving an item again updates the one copy. An item found under a
        second topic is linked to it, not copied.
        """
        with self._db:
            is_new = (
                self._db.execute("SELECT 1 FROM items WHERE id = ?", (item.id,)).fetchone()
                is None
            )
            self._db.execute(
                """
                INSERT INTO items (id, source, kind, title, url, fetched_at, data)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (id) DO UPDATE SET
                    source = excluded.source, kind = excluded.kind,
                    title = excluded.title, url = excluded.url,
                    fetched_at = excluded.fetched_at, data = excluded.data
                """,
                (
                    item.id,
                    item.source,
                    item.kind,
                    item.title,
                    item.url,
                    item.fetched_at.isoformat(),
                    item.model_dump_json(),
                ),
            )
            self._db.execute(
                "INSERT INTO topic_items (topic, item_id) VALUES (?, ?) "
                "ON CONFLICT (topic, item_id) DO NOTHING",
                (clean_topic(topic), item.id),
            )
        return is_new

    def items(self, topic: str) -> list[SourceItem]:
        """Items for a topic, in the order they were first found."""
        rows = self._db.execute(
            "SELECT items.data FROM topic_items JOIN items ON items.id = topic_items.item_id "
            "WHERE topic_items.topic = ? ORDER BY topic_items.position",
            (clean_topic(topic),),
        )
        return [SourceItem.model_validate_json(data) for (data,) in rows]

    def topics(self) -> list[str]:
        return [t for (t,) in self._db.execute("SELECT DISTINCT topic FROM topic_items ORDER BY topic")]
