"""Score found concepts against labels that were written by hand."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from relearn.concepts import name_key
from relearn.models import url_id

TUNING, KEPT_ASIDE = "tuning", "kept aside"
MARKS_HELP = """\
# Mark each concept that was found. Write one of these after "mark:".
#   keep                   it is worth learning, but is not one of my labels
#   drop                   it is not worth keeping
#   label: <my label>      it is the same as this label of mine
#   repeats: <concept>     it is the same as this other found concept, in this run or the other one
# If it covers two labels, write both: label: One; label: Two
# To correct a concept that was matched by its name, add it here in the same way.
"""

BULLET = re.compile(r"(?:[-*\u2022]|\d+[.)])\s+")


class LabelError(Exception):
    """A label or mark cannot be used. The message says where it is."""


@dataclass(frozen=True)
class Label:
    name: str
    names: tuple[str, ...]


@dataclass(frozen=True)
class LabelFile:
    path: Path
    source: str
    link: str
    item_id: str
    labels: tuple[Label, ...]


@dataclass(frozen=True)
class Mark:
    where: str
    is_kept: bool = False
    labels: tuple[str, ...] = ()
    repeats: tuple[str, ...] = ()


@dataclass(frozen=True)
class Shown:
    """A concept that a test run found."""

    name: str
    names: tuple[str, ...]
    meaning: str
    items: frozenset[str]
    unsure: bool


@dataclass(frozen=True)
class Row:
    name: str
    share: float
    detail: str
    target: str
    is_met: bool


@dataclass(frozen=True)
class Scores:
    found: int
    kept: int
    repeats: int
    unsure: int
    labels: int
    labels_found: int
    same: float | None
    """The share found in both of two runs, or None after one run."""

    def rows(self) -> list[Row]:
        kept, labels = _share(self.kept, self.found), _share(self.labels_found, self.labels)
        # With nothing found there is nothing to be good about.
        repeats = _share(self.repeats, self.found) if self.found else 1.0
        rows = [
            Row("Worth keeping", kept, f"{self.kept} of {self.found}", "at least 90%", kept >= 0.9),
            Row("Labels found", labels, f"{self.labels_found} of {self.labels}", "at least 80%", labels >= 0.8),
            Row("Duplicates", repeats, f"{self.repeats} of {self.found}", "under 5%", repeats < 0.05),
        ]
        if self.same is not None:
            rows.append(Row("Same on a second run", self.same, "", "at least 90%", self.same >= 0.9))
        return rows


@dataclass(frozen=True)
class Result:
    unmarked: list[Shown]
    missed: list[tuple[str, str]]
    """The source and name of each label that was not found."""
    repeated: list[tuple[str, str]]
    """Each concept that repeats another one, and that other one."""
    scores: Scores | None
    """None until everything is marked."""


def read_labels(folder: Path, use: str) -> list[LabelFile]:
    """Read the label files for one use. Of the others, only the lines at the top are read."""
    files = []
    for path in sorted(folder.glob("[0-9][0-9]-*.txt")):
        with path.open(encoding="utf-8") as lines:
            head: dict[str, str] = {}
            size = 0
            for line in lines:
                size += 1
                if line.strip() == "---":
                    break
                name, _, value = line.partition(":")
                head[name.strip().lower()] = value.strip()
            else:
                raise LabelError(f"{path.name} has no --- line under the source, link and use.")
            for name in ("source", "link", "use"):
                if not head.get(name):
                    raise LabelError(f'{path.name} has no "{name}:" line at the top.')
            if head["use"] not in (TUNING, KEPT_ASIDE):
                raise LabelError(f'{path.name}: use must be "{TUNING}" or "{KEPT_ASIDE}".')
            if head["use"] != use:
                continue
            try:
                item_id = url_id(head["link"])
            except ValueError as error:
                raise LabelError(f"{path.name}: the link is not a web address.") from error
            labels = _read_names(path, enumerate(lines, start=size + 1))
        files.append(LabelFile(path, head["source"], head["link"], item_id, labels))
    return files


def _read_names(path: Path, lines: Iterable[tuple[int, str]]) -> tuple[Label, ...]:
    labels: list[Label] = []
    for number, raw in lines:
        line = BULLET.sub("", raw.strip())
        if not line or line.startswith("#"):
            continue
        name, _, rest = line.partition(":")
        name = name.strip()
        if name.lower() == "also called":
            if not labels:
                raise LabelError(f'{path.name}, line {number}: "also called" must come after a concept.')
            others = (other.strip() for other in re.split("[,;]", rest))
            labels[-1] = Label(labels[-1].name, (*labels[-1].names, *filter(None, others)))
            continue
        if labels and raw[0].isspace() and line == raw.strip():
            raise LabelError(
                f"{path.name}, line {number}: only \"also called:\" can start with spaces. "
                "Keep each concept and its meaning on one line."
            )
        if not name or name_key(name) in {name_key(label.name) for label in labels}:
            raise LabelError(f"{path.name}, line {number}: this concept has no name or is listed twice.")
        labels.append(Label(name, (name,)))
    return tuple(labels)


def read_marks(path: Path) -> dict[str, Mark]:
    """The marks given so far, by the key of each concept's name."""
    marks = {}
    for name, mark, number in _read_entries(path):
        if mark:
            marks[name_key(name)] = _read_mark(mark, f"{path.name}, line {number}")
    return marks


def write_marks(path: Path, concepts: Iterable[Shown]) -> None:
    """Add concepts to the end of the file, to be marked by hand. The rest is not touched."""
    known = {name_key(name) for name, *_ in _read_entries(path)}
    text = "" if path.is_file() else MARKS_HELP
    for concept in concepts:
        if name_key(concept.name) not in known:
            known.add(name_key(concept.name))
            # The first colon ends the name when this is read again.
            name = re.sub(r"\s*:\s*", " - ", concept.name).lstrip("#")
            text += f"\n{name}: {concept.meaning}\n  mark: \n"
    with path.open("a", encoding="utf-8") as file:
        file.write(text)


def _read_entries(path: Path) -> list[tuple[str, str, int]]:
    """Each concept's name and mark, and the line that the mark is on."""
    entries: list[tuple[str, str, int]] = []
    if not path.is_file():
        return entries
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, colon, rest = (part.strip() for part in line.partition(":"))
        where = f"{path.name}, line {number}"
        if colon and name.lower() == "mark":
            if not entries:
                raise LabelError(f"{where}: this mark has no concept above it.")
            if rest and entries[-1][1]:
                raise LabelError(f"{where}: this concept already has a mark.")
            if rest:
                entries[-1] = (entries[-1][0], rest, number)
        elif not colon or not name or line[0].isspace():
            raise LabelError(f'{where}: this line was not understood. Write marks after "mark:".')
        else:
            entries.append((name, "", number))
    return entries


def _read_mark(text: str, where: str) -> Mark:
    if text.lower() in ("keep", "drop"):
        return Mark(where, is_kept=text.lower() == "keep")
    found: dict[str, list[str]] = {"label": [], "repeats": []}
    for part in text.split(";"):
        kind, _, name = part.partition(":")
        if kind.strip().lower() not in found or not name.strip():
            raise LabelError(f'{where}: "{text}" is not a mark. Use keep, drop, label: ... or repeats: ...')
        found[kind.strip().lower()].append(name.strip())
    return Mark(where, labels=tuple(found["label"]), repeats=tuple(found["repeats"]))


class _Meanings:
    """Says which found concepts mean the same, and which labels each one covers."""

    def __init__(
        self, files: list[LabelFile], shown: dict[str, Shown], marks: dict[str, Mark]
    ) -> None:
        self._files = files
        self._same_as: dict[str, str] = {}
        self._labels: dict[str, set[str]] = {}
        self._kept: set[str] = set()
        self.unmarked: list[Shown] = []
        found: dict[str, set[str]] = {}
        left = list(reversed(shown))
        while left:
            key = left.pop()
            if key in found:
                continue
            found[key] = set()
            if mark := marks.get(key):
                for name in mark.labels:
                    if not (matches := self._match([name])):
                        raise LabelError(f'{mark.where}: "{name}" is not one of your labels.')
                    found[key] |= matches
                for name in mark.repeats:
                    other = name_key(name)
                    # The other one may be from an earlier run. Its own mark still says what it is.
                    if other in shown or other in marks:
                        self._same_as[self.group(key)] = self.group(other)
                        left.append(other)
                    elif matches := self._match([name]):
                        found[key] |= matches
                    else:
                        raise LabelError(f'{mark.where}: no concept called "{name}" was found.')
            else:
                found[key] = self._match(shown[key].names)
                if not found[key]:
                    self.unmarked.append(shown[key])
        for key, labels in found.items():
            self._labels.setdefault(self.group(key), set()).update(labels)
            if key in marks and marks[key].is_kept:
                self._kept.add(self.group(key))

    def _match(self, names: Iterable[str]) -> set[str]:
        """The labels with this name, at most one kind of match for each file.

        The main names are tried first, because a short form can fit several concepts.
        """
        main, *others = map(name_key, names)
        matches = set()
        for file in self._files:
            by_main = {name_key(label.name) for label in file.labels}
            by_any = [(name_key(label.name), set(map(name_key, label.names))) for label in file.labels]
            matches |= (
                {main} & by_main
                or {key for key, all_names in by_any if main in all_names}
                or {key for key, all_names in by_any if not all_names.isdisjoint(others)}
            )
        return matches

    def group(self, key: str) -> str:
        while (other := self._same_as.get(key, key)) != key:
            key = other
        return key

    def of(self, concept: Shown) -> str:
        return self.group(name_key(concept.name))

    def labels(self, concept: Shown) -> set[str]:
        return self._labels[self.of(concept)]

    def is_good(self, concept: Shown) -> bool:
        return bool(self.labels(concept)) or self.of(concept) in self._kept


def judge(files: list[LabelFile], runs: list[list[Shown]], marks: dict[str, Mark]) -> Result:
    """Score the first run, and compare it with the second if there is one."""
    shown = {name_key(concept.name): concept for run in runs for concept in run}
    meanings = _Meanings(files, shown, marks)
    run = runs[0]
    covered = {(item, label) for one in run for item in one.items for label in meanings.labels(one)}
    missed = [
        (file.source, label.name)
        for file in files
        for label in file.labels
        if (file.item_id, name_key(label.name)) not in covered
    ]
    repeated = _repeats(run, meanings)
    if meanings.unmarked:
        return Result(meanings.unmarked, missed, _names(repeated), None)
    count = sum(len(file.labels) for file in files)
    good = sum(map(meanings.is_good, run))
    scores = Scores(
        found=len(run),
        kept=good - sum(meanings.is_good(one) for one, _ in repeated),
        repeats=len(repeated),
        unsure=sum(concept.unsure for concept in run),
        labels=count,
        labels_found=count - len(missed),
        same=_same(runs[0], runs[1], meanings) if len(runs) > 1 else None,
    )
    return Result([], missed, _names(repeated), scores)


def _names(pairs: list[tuple[Shown, Shown]]) -> list[tuple[str, str]]:
    return [(one.name, other.name) for one, other in pairs]


def _repeats(run: list[Shown], meanings: _Meanings) -> list[tuple[Shown, Shown]]:
    """Each concept that adds nothing to the others, and one that it repeats.

    Concepts that cover the fewest labels go first, so one that only sums up two
    others is the repeat, whatever order they were found in.
    """
    groups: dict[str, Shown] = {}
    covered: dict[str, Shown] = {}
    repeated = []
    for concept in sorted(run, key=lambda one: len(meanings.labels(one))):
        labels = sorted(meanings.labels(concept))
        if other := groups.get(meanings.of(concept)):
            repeated.append((concept, other))
        elif labels and all(label in covered for label in labels):
            repeated.append((concept, covered[labels[0]]))
        groups.setdefault(meanings.of(concept), concept)
        for label in labels:
            covered.setdefault(label, concept)
    return repeated


def _same(first: list[Shown], second: list[Shown], meanings: _Meanings) -> float:
    """The share of each run that is in the other one too, using the lower share."""

    def is_match(one: Shown, other: Shown) -> bool:
        return (
            meanings.of(one) == meanings.of(other)
            or not meanings.labels(one).isdisjoint(meanings.labels(other))
            or name_key(one.name) in map(name_key, other.names)
            or name_key(other.name) in map(name_key, one.names)
        )

    def share(ones: list[Shown], others: list[Shown]) -> float:
        return _share(sum(any(is_match(one, other) for other in others) for one in ones), len(ones))

    return min(share(first, second), share(second, first))


def _share(part: int, whole: int) -> float:
    return part / whole if whole else 0.0
