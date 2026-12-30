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
    for number, line in lines:
        line = line.strip().removeprefix("- ").strip()
        if not line:
            continue
        name, _, rest = line.partition(":")
        name = name.strip()
        if name.lower() == "also called":
            if not labels:
                raise LabelError(f'{path.name}, line {number}: "also called" must come after a concept.')
            others = (other.strip() for other in rest.split(","))
            labels[-1] = Label(labels[-1].name, (*labels[-1].names, *filter(None, others)))
            continue
        if not name or name_key(name) in {name_key(label.name) for label in labels}:
            raise LabelError(f"{path.name}, line {number}: this concept has no name or is listed twice.")
        labels.append(Label(name, (name,)))
    return tuple(labels)


def read_marks(path: Path) -> dict[str, Mark]:
    """The marks given so far, by the key of each concept's name."""
    marks = {}
    for name, _, mark, number in _read_entries(path):
        if mark:
            marks[name_key(name)] = _read_mark(mark, f"{path.name}, line {number}")
    return marks


def write_marks(path: Path, concepts: Iterable[Shown]) -> None:
    """Add concepts to the file, to be marked by hand. What is there already is kept."""
    entries = [(name, meaning, mark) for name, meaning, mark, _ in _read_entries(path)]
    known = {name_key(name) for name, *_ in entries}
    for concept in concepts:
        if name_key(concept.name) not in known:
            known.add(name_key(concept.name))
            # The first colon ends the name when this is read again.
            entries.append((re.sub(r"\s*:\s*", " - ", concept.name), concept.meaning, ""))
    text = "\n".join(f"{name}: {meaning}\n  mark: {mark}\n" for name, meaning, mark in entries)
    path.write_text(f"{MARKS_HELP}\n{text}", encoding="utf-8")


def _read_entries(path: Path) -> list[tuple[str, str, str, int]]:
    """Each concept's name, meaning and mark, and the line that the mark is on."""
    entries: list[tuple[str, str, str, int]] = []
    if not path.is_file():
        return entries
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip() or line.startswith("# "):
            continue
        name, _, rest = line.partition(":")
        if line[0].isspace() and name.strip().lower() == "mark":
            if not entries:
                raise LabelError(f"{path.name}, line {number}: this mark has no concept above it.")
            entries[-1] = (*entries[-1][:2], rest.strip(), number)
        else:
            entries.append((name.strip(), rest.strip(), "", number))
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


class _Groups:
    """Puts names that mean the same thing into one group."""

    def __init__(self) -> None:
        self._parents: dict[str, str] = {}

    def of(self, key: str) -> str:
        while (parent := self._parents.get(key, key)) != key:
            key = parent
        return key

    def join(self, one: str, two: str) -> None:
        self._parents[self.of(one)] = self.of(two)


def judge(files: list[LabelFile], runs: list[list[Shown]], marks: dict[str, Mark]) -> Result:
    """Score the first run, and compare it with the second if there is one."""
    labels: dict[str, str] = {}  # Every name of a label, and the key of its main name.
    for file in files:
        for label in file.labels:
            for name in label.names:
                labels.setdefault(name_key(name), name_key(label.name))
    shown = {name_key(concept.name): concept for run in runs for concept in run}

    groups = _Groups()
    good, unmarked = set(), []
    for key, concept in shown.items():
        mark = marks.get(key)
        if mark:
            wanted = []
            for name in mark.labels:
                if name_key(name) not in labels:
                    raise LabelError(f'{mark.where}: "{name}" is not one of your labels.')
                wanted.append(labels[name_key(name)])
            for name in mark.repeats:
                if name_key(name) not in shown:
                    raise LabelError(f'{mark.where}: no concept called "{name}" was found.')
                groups.join(_concept(key), _concept(name_key(name)))
            if mark.is_kept:
                good.add(_concept(key))
        else:
            names = [key] if key in labels else map(name_key, concept.names)
            wanted = list(dict.fromkeys(labels[k] for k in names if k in labels))
            if not wanted:
                unmarked.append(concept)
        for label in wanted:
            groups.join(_concept(key), _label(label))
            good.add(_label(label))

    def group(concept: Shown) -> str:
        return groups.of(_concept(name_key(concept.name)))

    run = runs[0]
    found_in = {(item, group(concept)) for concept in run for item in concept.items}
    missed = [
        (file.source, label.name)
        for file in files
        for label in file.labels
        if (file.item_id, groups.of(_label(labels[name_key(label.name)]))) not in found_in
    ]
    first: dict[str, Shown] = {}
    repeated = []
    for concept in run:
        if (kept := first.setdefault(group(concept), concept)) is not concept:
            repeated.append((concept.name, kept.name))
    if unmarked:
        return Result(unmarked, missed, repeated, None)
    count = sum(len(file.labels) for file in files)
    scores = Scores(
        found=len(run),
        kept=len(first.keys() & set(map(groups.of, good))),
        repeats=len(repeated),
        unsure=sum(concept.unsure for concept in run),
        labels=count,
        labels_found=count - len(missed),
        same=_same(runs[0], runs[1], group) if len(runs) > 1 else None,
    )
    return Result([], missed, repeated, scores)


def _concept(key: str) -> str:
    return f"concept {key}"


def _label(key: str) -> str:
    return f"label {key}"


def _same(first: list[Shown], second: list[Shown], group) -> float:
    def share(ones: list[Shown], others: list[Shown]) -> float:
        groups = set(map(group, others))
        names = {name_key(other.name) for other in others}
        all_names = {name_key(name) for other in others for name in other.names}
        matched = sum(
            group(one) in groups
            or name_key(one.name) in all_names
            or not names.isdisjoint(map(name_key, one.names))
            for one in ones
        )
        return _share(matched, len(ones))

    return min(share(first, second), share(second, first))


def _share(part: int, whole: int) -> float:
    return part / whole if whole else 0.0
