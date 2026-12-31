"""Local SQLite index of what has been found."""

import hashlib
import json
import sqlite3
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from relearn.concepts import Concept, ConceptList, Support
from relearn.models import SourceItem
from relearn.papers import arxiv_key, combine, same_first_author, title_key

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
CREATE TABLE IF NOT EXISTS paper_keys (
    key TEXT NOT NULL,
    item_id TEXT NOT NULL REFERENCES items(id),
    PRIMARY KEY (key, item_id)
);
CREATE TABLE IF NOT EXISTS concepts (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS concept_passages (
    position INTEGER PRIMARY KEY,
    concept_id INTEGER NOT NULL REFERENCES concepts(id),
    item_id TEXT NOT NULL REFERENCES items(id),
    passage TEXT NOT NULL,
    seconds INTEGER,
    is_transcript INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS concept_links (
    kind TEXT NOT NULL,
    from_id INTEGER NOT NULL REFERENCES concepts(id),
    to_id INTEGER NOT NULL REFERENCES concepts(id),
    PRIMARY KEY (kind, from_id, to_id)
);
CREATE TABLE IF NOT EXISTS concept_reads (
    item_id TEXT PRIMARY KEY REFERENCES items(id),
    text_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS concept_state (
    name TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);
"""


@dataclass(frozen=True)
class SavedPaper:
    id: str
    is_new: bool
    replaced: tuple[str, ...] = ()
    """IDs of saved copies that turned out to be this paper."""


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
            self._write(item, topic)
        return is_new

    def save_paper(self, item: SourceItem, topic: str) -> SavedPaper:
        """Save a paper under a topic, joining it with any saved copy of the same paper.

        The copy that was saved first keeps its ID and URL.
        """
        with self._db:
            copies = self._copies(item)
            kept = copies[0] if copies else item
            for other in copies[1:]:
                kept = combine(kept, other)
            if copies:
                kept = combine(kept, item)
            self._write(kept, topic)

            titles = (title_key(p.title, p.authors) for p in (*copies, item, kept))
            self._db.executemany(
                "INSERT OR IGNORE INTO paper_keys (key, item_id) VALUES (?, ?)",
                [(key, kept.id) for key in (*kept.ids, *titles) if key],
            )
            replaced = tuple(p.id for p in copies[1:])
            for old in replaced:
                self._replace(old, kept.id)
        return SavedPaper(kept.id, not copies, replaced)

    def save_page(self, item: SourceItem, topic: str) -> bool:
        """Save a web page found by a search under a topic. Return True if it is new.

        What was read from the page before is kept. A saved item of another kind,
        such as a repo, is added to the topic but not changed.
        """
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")  # So another run cannot change it in between.
            saved = self.item(item.id)
            if saved is None:
                kept = item
            elif saved.kind != item.kind:
                kept = saved
            else:
                kept = _update_page(saved, item)
            self._write(kept, topic)
        return saved is None

    def save_reading(self, result: SourceItem, topic: str) -> None:
        """Add what was read from a page to its saved copy, which may have changed since."""
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            saved = self.item(result.id) or result
            changes = {
                "text": result.text or saved.text,
                "links": result.links or saved.links,
                "extra": result.extra | saved.extra | _reading_notes(result),
            }
            self._write(saved.model_copy(update=changes), topic)

    def save_video(self, item: SourceItem, topic: str | None) -> bool:
        """Save a video's details, under a topic if one is given. Return True if it is new.

        All old details are replaced, because YouTube does not allow keeping them.
        The transcript is kept, since it did not come from YouTube's API.
        """
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            saved = self.item(item.id)
            if saved and saved.kind != item.kind:
                item = saved
            elif saved and "transcript" in saved.extra:
                extra = item.extra | {"transcript": saved.extra["transcript"]}
                item = item.model_copy(update={"text": saved.text, "extra": extra})
            self._write(item, topic)
        return saved is None

    def add_transcript(
        self, item_id: str, start: int, end: int, text: str, model: str, done: bool
    ) -> bool:
        """Add the next piece of a transcript. Return False if it is not the next one."""
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            saved = self.item(item_id)
            if saved is None:
                return False
            old = saved.extra.get("transcript", {})
            if old.get("done") or old.get("next", 0) != start:
                return False
            made_at = datetime.now(UTC).isoformat()
            note = {"model": model, "made_at": made_at, "next": end, "done": done}
            changes = {
                "text": "\n".join(part for part in (saved.text, text) if part),
                "extra": saved.extra | {"transcript": note},
            }
            self._write(saved.model_copy(update=changes), None)
        return True

    def videos_before(self, cutoff: datetime) -> list[SourceItem]:
        """Videos whose details were fetched before a time."""
        rows = self._db.execute(
            "SELECT data FROM items WHERE kind = 'video' AND fetched_at < ? ORDER BY rowid",
            (cutoff.astimezone(UTC).isoformat(),),
        )
        return [SourceItem.model_validate_json(data) for (data,) in rows]

    def item(self, item_id: str) -> SourceItem | None:
        return next(iter(self._by_keys([], item_id)), None)

    def _copies(self, item: SourceItem) -> list[SourceItem]:
        """Saved copies of this paper, the one saved first at the front."""
        found = self._by_keys(item.ids, item.id)
        if not found:
            key = title_key(item.title, item.authors)
            found = [
                saved
                for saved in self._by_keys([key] if key else [])
                if same_first_author(saved.authors, item.authors)
            ]
            if not _arxiv_ids(item) and len(set().union(*map(_arxiv_ids, found))) > 1:
                return []  # The title fits several papers, and nothing says which one.
        # Different arXiv IDs always mean different papers.
        arxiv = _arxiv_ids(item)
        copies = []
        for saved in sorted(found, key=lambda p: p.id != item.id):
            ids = _arxiv_ids(saved)
            if saved.id == item.id or not arxiv or not ids or arxiv & ids:
                copies.append(saved)
                arxiv |= ids
        return [p for p in found if p in copies]

    def _by_keys(self, keys: list[str], item_id: str = "") -> list[SourceItem]:
        marks = ", ".join("?" * len(keys))
        rows = self._db.execute(
            "SELECT data FROM items WHERE id = ? OR id IN "
            f"(SELECT item_id FROM paper_keys WHERE key IN ({marks})) ORDER BY rowid",
            (item_id, *keys),
        )
        return [SourceItem.model_validate_json(data) for (data,) in rows]

    def _replace(self, old: str, new: str) -> None:
        for table in ("topic_items", "paper_keys", "concept_passages", "concept_reads"):
            # Rows that the new ID already has are left behind, then removed.
            self._db.execute(f"UPDATE OR IGNORE {table} SET item_id = ? WHERE item_id = ?", (new, old))
            self._db.execute(f"DELETE FROM {table} WHERE item_id = ?", (old,))
        self._db.execute("DELETE FROM items WHERE id = ?", (old,))
        # A run that is finding concepts now still has the old ID, so it must not save.
        self._set_state("version", self._state("version", 0) + 1)

    def _write(self, item: SourceItem, topic: str | None) -> None:
        """Save an item, and add it to a topic if one is given."""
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
        if topic is None:
            return
        self._db.execute(
            "INSERT INTO topic_items (topic, item_id) VALUES (?, ?) "
            "ON CONFLICT (topic, item_id) DO NOTHING",
            (clean_topic(topic), item.id),
        )

    def concepts(self) -> ConceptList:
        """Every saved concept, whatever its topic."""
        found = ConceptList()
        self._db.execute("BEGIN")  # So another run cannot save between these reads.
        try:
            found.version = self._state("version", 0)
            found.next_id = self._state("next_id", 1)
            for number, name, data in self._db.execute("SELECT id, name, data FROM concepts ORDER BY id"):
                found.concepts[number] = Concept(number, name, **json.loads(data))
            for number, item_id, passage, seconds, is_transcript in self._db.execute(
                "SELECT concept_id, item_id, passage, seconds, is_transcript "
                "FROM concept_passages ORDER BY position"
            ):
                support = Support(item_id, passage, seconds, bool(is_transcript))
                found.concepts[number].supports.append(support)
            found.links = set(self._db.execute("SELECT kind, from_id, to_id FROM concept_links"))
        finally:
            self._db.execute("COMMIT")
        return found

    def save_concepts(self, concepts: ConceptList, item: SourceItem) -> bool:
        """Save the whole list, and note that this item's text is done.

        Return False, and save nothing, if the saved list has changed since it was read.
        """
        concepts.drop_unsupported()
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            if self._state("version", 0) != concepts.version:
                return False
            for table in ("concept_links", "concept_passages", "concepts"):
                self._db.execute(f"DELETE FROM {table}")
            for concept in concepts.concepts.values():
                names = ("meaning", "other_names", "reasons", "wanted")
                data = json.dumps({name: getattr(concept, name) for name in names}, ensure_ascii=False)
                self._db.execute("INSERT INTO concepts VALUES (?, ?, ?)", (concept.id, concept.name, data))
                self._db.executemany(
                    "INSERT INTO concept_passages (concept_id, item_id, passage, seconds, is_transcript) "
                    "VALUES (?, ?, ?, ?, ?)",
                    [
                        (concept.id, s.item_id, s.passage, s.seconds, s.is_transcript)
                        for s in concept.supports
                    ],
                )
            self._db.executemany("INSERT INTO concept_links VALUES (?, ?, ?)", sorted(concepts.links))
            self._db.execute(
                "INSERT OR REPLACE INTO concept_reads VALUES (?, ?)", (item.id, _text_hash(item))
            )
            self._set_state("next_id", concepts.next_id)
            concepts.version += 1
            self._set_state("version", concepts.version)
        return True

    def is_done(self, item: SourceItem) -> bool:
        """If concepts were found in this item's text as it is now."""
        query = "SELECT 1 FROM concept_reads WHERE item_id = ? AND text_hash = ?"
        return self._db.execute(query, (item.id, _text_hash(item))).fetchone() is not None

    def _state(self, name: str, default: int) -> int:
        row = self._db.execute("SELECT value FROM concept_state WHERE name = ?", (name,)).fetchone()
        return row[0] if row else default

    def _set_state(self, name: str, value: int) -> None:
        self._db.execute("INSERT OR REPLACE INTO concept_state VALUES (?, ?)", (name, value))

    def most_linked(self, topic: str, limit: int) -> list[str]:
        """arXiv IDs that at least two saved repos for a topic link to, most linked first."""
        counts: Counter[str] = Counter()
        for item in self.items(topic):
            if item.kind == "repo":
                keys = (arxiv_key(link.url) for link in item.links if link.kind == "arxiv")
                counts.update(list(dict.fromkeys(key for key in keys if key)))
        # most_common keeps ties in the order they were first seen.
        ranked = [key.removeprefix("arxiv:") for key, count in counts.most_common() if count > 1]
        return ranked[:limit]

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


def _text_hash(item: SourceItem) -> str:
    return hashlib.sha256(item.text.encode("utf-8", "replace")).hexdigest()


def _arxiv_ids(item: SourceItem) -> set[str]:
    return {key for key in item.ids if key.startswith("arxiv:")}


def _reading_notes(item: SourceItem) -> dict[str, object]:
    return {name: value for name, value in item.extra.items() if name not in ("pages", "found_by")}


def _update_page(saved: SourceItem, new: SourceItem) -> SourceItem:
    """Take the new details where there are any, and keep the rest."""
    names = ("title", "summary", "text", "authors", "published", "links")
    changes = {name: value for name in names if (value := getattr(new, name))}
    if new.title in new.extra.get("pages", []):
        changes["title"] = saved.title  # The link only stands in for a missing title.
    links = dict.fromkeys([*saved.extra.get("pages", []), *new.extra.get("pages", [])])
    changes["extra"] = saved.extra | new.extra | {"pages": list(links)}
    return saved.model_copy(update=changes | {"fetched_at": new.fetched_at})
