"""The list of concepts, and the rules that need no model."""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

LIKELY = 8
NO_LOOPS = ("needs", "part of")
COMMON_WORDS = set(
    "about also and are been but can each for from has have how into its more not one other out "
    "some such than that the their them then there these they this use used using was when where "
    "which will with you your".split()
)


@dataclass(frozen=True)
class Support:
    """A passage in a saved source. The source keeps the original link."""

    item_id: str
    passage: str
    seconds: int | None
    is_transcript: bool


@dataclass(frozen=True)
class Found:
    """A concept from one source, before it is compared with the others."""

    name: str
    meaning: str
    other_names: tuple[str, ...]
    needs: tuple[str, ...]
    support: Support


@dataclass
class Concept:
    id: int
    name: str
    meaning: str
    other_names: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    """Why a person should look at it. See `unsure` for the full list."""
    supports: list[Support] = field(default_factory=list)
    wanted: list[str] = field(default_factory=list)
    """Names of concepts it needs that are not linked yet."""

    @property
    def names(self) -> list[str]:
        return [self.name, *self.other_names]

    @property
    def is_heard_only(self) -> bool:
        return all(support.is_transcript for support in self.supports)

    @property
    def unsure(self) -> list[str]:
        return [*self.reasons, *(["only found in transcripts"] if self.is_heard_only else [])]


def name_key(name: str) -> str:
    """Give the same text for names that differ only in case, spacing, marks or a plural s."""
    words = re.findall(r"[\w+#]+", name.casefold())
    return " ".join(map(_singular, words)) or name.strip()


def _singular(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


class ConceptList:
    def __init__(self) -> None:
        self.concepts: dict[int, Concept] = {}
        self.links: set[tuple[str, int, int]] = set()
        """The kind of link, the concept it is from and the one it is to."""
        self.next_id = 1  # Numbers are never used again.
        self.version = 0
        """Which saved list this came from, so two runs cannot overwrite each other."""

    def add(self, found: Found, reasons: list[str] | None = None) -> Concept:
        number = self.next_id
        self.next_id += 1
        concept = Concept(number, found.name, found.meaning, reasons=list(reasons or []))
        self.concepts[number] = concept
        self._take_in(concept, found)
        return concept

    def join(self, concept_id: int, found: Found, reasons: Iterable[str] = ()) -> None:
        """Add a source that has the same concept."""
        concept = self.concepts[concept_id]
        # Written text is trusted more than a transcript.
        if concept.is_heard_only and not found.support.is_transcript:
            concept.meaning = found.meaning
        self._take_in(concept, found)
        concept.reasons += [reason for reason in reasons if reason not in concept.reasons]

    def start_again(self, item_id: str) -> None:
        """Forget the passages from a source, because its text has changed.

        A concept left with none stays until `drop_unsupported`, so it can be found again.
        """
        for concept in self.concepts.values():
            concept.supports = [s for s in concept.supports if s.item_id != item_id]

    def drop_unsupported(self) -> None:
        """Remove concepts that no source supports, and the links to them.

        A concept that needs one of them waits for it again.
        """
        for kind, from_id, to_id in sorted(self.links):
            if kind == "needs" and not self.concepts[to_id].supports:
                self.concepts[from_id].wanted.append(self.concepts[to_id].name)
        self.concepts = {number: c for number, c in self.concepts.items() if c.supports}
        self.links = {link for link in self.links if {link[1], link[2]} <= self.concepts.keys()}

    def _take_in(self, concept: Concept, found: Found) -> None:
        known = set(map(name_key, concept.names))
        for name in (found.name, *found.other_names):
            if name_key(name) not in known:
                known.add(name_key(name))
                concept.other_names.append(name)
        if found.support not in concept.supports:
            concept.supports.append(found.support)
        concept.wanted += [name for name in found.needs if name not in concept.wanted]

    def named(self, name: str) -> list[Concept]:
        key = name_key(name)
        return [c for c in self.concepts.values() if key in map(name_key, c.names)]

    def likely(self, found: Found, limit: int = LIKELY) -> list[Concept]:
        """Concepts that could be the same or close, the best first."""
        keys = set(map(name_key, (found.name, *found.other_names)))
        words = _words(found.name, *found.other_names, found.meaning)
        ranked = []
        for concept in self.concepts.values():
            shared = len(words & _words(*concept.names, concept.meaning))
            is_named = not keys.isdisjoint(map(name_key, concept.names))
            if shared or is_named:
                ranked.append((not is_named, -shared, concept.id))
        return [self.concepts[number] for *_, number in sorted(ranked)[:limit]]

    def link(self, kind: str, from_id: int, to_id: int) -> bool:
        """Link two concepts. Return False if that would make a loop."""
        if from_id == to_id or (kind in NO_LOOPS and self._leads_to(kind, to_id, from_id)):
            return False
        if kind not in NO_LOOPS:
            from_id, to_id = sorted((from_id, to_id))
        self.links.add((kind, from_id, to_id))
        return True

    def _leads_to(self, kind: str, start: int, end: int) -> bool:
        seen, left = set(), [start]
        while left:
            here = left.pop()
            if here == end:
                return True
            if here not in seen:
                seen.add(here)
                left += [to for link, frm, to in self.links if (link, frm) == (kind, here)]
        return False

    def link_needs(self) -> list[str]:
        """Link each needed name to its concept, if there is one. Return the links refused."""
        refused = []
        for concept in self.concepts.values():
            waiting = []
            for name in concept.wanted:
                matches = self.named(name)
                if concept in matches:
                    continue  # Nothing needs itself.
                if len(matches) != 1:
                    waiting.append(name)
                elif not self.link("needs", concept.id, matches[0].id):
                    refused.append(f'"{concept.name}" needs "{matches[0].name}"')
            concept.wanted = waiting
        return refused


def _words(*texts: str) -> set[str]:
    words = re.findall(r"\w{3,}", " ".join(texts).casefold())
    return {_singular(word) for word in words if word not in COMMON_WORDS}
