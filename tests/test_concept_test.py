import pytest

from relearn.concept_test import (
    LabelError,
    Shown,
    judge,
    read_labels,
    read_marks,
    write_marks,
)
from relearn.models import url_id

HEAD = "source: Bread\nlink: https://e.com/{}\nuse: {}\n---\n"


@pytest.fixture
def folder(tmp_path):
    return tmp_path


def write(folder, number, text, use="tuning"):
    path = folder / f"{number:02}-page.txt"
    path.write_text(HEAD.format(number, use) + text, encoding="utf-8")
    return path


def shown(name, *numbers, also=(), unsure=False):
    items = frozenset(url_id(f"https://e.com/{n}") for n in numbers or (1,))
    return Shown(name, (name, *also), f"{name} meaning", items, unsure)


def test_read_labels(folder):
    write(folder, 1, "\nCompound interest: interest on interest: twice\n  also called: Growth,  snowball \n- Rule of 72\n")
    write(folder, 2, "Secret: x", use="kept aside")
    (folder / "marks-tuning.txt").write_text("not a label file")
    [file] = read_labels(folder, "tuning")
    assert (file.source, file.link, file.item_id) == ("Bread", "https://e.com/1", url_id("https://e.com/1"))
    first, second = file.labels
    assert (first.name, first.names) == ("Compound interest", ("Compound interest", "Growth", "snowball"))
    assert second.names == ("Rule of 72",)
    assert [f.path.name for f in read_labels(folder, "kept aside")] == ["02-page.txt"]


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("source: Bread\n---\nYeast", "link"),
        (HEAD.format(1, "tuning").replace("tuning", "maybe"), "use"),
        ("source: Bread\nlink: https://e.com/1\nuse: tuning\nYeast", "---"),
        (HEAD.format(1, "tuning") + "also called: x", "line 5"),
        (HEAD.format(1, "tuning") + "Yeast: a\nyeast: b", "line 6"),
        (HEAD.format("1", "tuning").replace("https://", ""), "link"),
    ],
)
def test_bad_label_files_say_where(folder, text, line):
    (folder / "01-page.txt").write_text(text)
    with pytest.raises(LabelError, match="01-page.txt") as error:
        read_labels(folder, "tuning")
    assert line in str(error.value)


def test_marks_are_kept(folder):
    path = folder / "marks.txt"
    assert read_marks(path) == {}
    write_marks(path, [shown("Yeast"), shown("Dough: wet")])
    text = path.read_text()
    assert "Yeast: Yeast meaning\n  mark: \n" in text
    path.write_text(text.replace("Yeast meaning\n  mark: ", "Yeast meaning\n  mark: Keep"))
    write_marks(path, [shown("yeast"), shown("Salt")])
    marks = read_marks(path)
    assert {name: mark.is_kept for name, mark in marks.items()} == {"yeast": True}
    assert [line for line in path.read_text().splitlines() if line and line[0] not in "# "] == [
        "Yeast: Yeast meaning",
        "Dough - wet: Dough: wet meaning",
        "Salt: Salt meaning",
    ]


@pytest.mark.parametrize("mark", ["maybe", "label:", "repeats: ", "keep; drop"])
def test_bad_marks_say_where(folder, mark):
    path = folder / "marks.txt"
    path.write_text(f"Yeast: x\n  mark: {mark}\n")
    with pytest.raises(LabelError, match="marks.txt, line 2"):
        read_marks(path)


def marks(folder, **given):
    path = folder / "marks.txt"
    lines = (f"{name.replace('_', ' ')}: x\n  mark: {mark}\n" for name, mark in given.items())
    path.write_text("".join(lines))
    return read_marks(path)


def test_scores(folder):
    write(folder, 1, "Yeast\nProofing\n also called: rising\nSalt\nOven spring")
    files = read_labels(folder, "tuning")
    run = [
        shown("yeasts"),
        shown("Final rise", also=["Rising"]),
        shown("Sodium"),
        shown("Leaven"),
        shown("Flour"),
        shown("Poem", unsure=True),
    ]
    given = marks(folder, Sodium="label: salt", Leaven="repeats: yeasts", Flour="keep", Poem="drop")
    result = judge(files, [run], given)
    assert result.unmarked == []
    scores = result.scores
    assert (scores.found, scores.kept, scores.repeats, scores.unsure) == (6, 4, 1, 1)
    assert (scores.labels, scores.labels_found, scores.same) == (4, 3, None)
    assert result.missed == [("Bread", "Oven spring")]


def test_no_scores_until_everything_is_marked(folder):
    write(folder, 1, "Yeast")
    result = judge(read_labels(folder, "tuning"), [[shown("Yeast"), shown("Salt")]], {})
    assert [c.name for c in result.unmarked] == ["Salt"]
    assert result.scores is None


def test_label_counts_only_for_its_own_source(folder):
    write(folder, 1, "Yeast")
    write(folder, 2, "Yeast")
    result = judge(read_labels(folder, "tuning"), [[shown("Yeast", 2)]], {})
    assert (result.scores.kept, result.scores.labels, result.scores.labels_found) == (1, 2, 1)


def test_two_concepts_for_one_label_are_a_repeat(folder):
    write(folder, 1, "Yeast")
    run = [shown("Yeast"), shown("Leaven")]
    result = judge(read_labels(folder, "tuning"), [run], marks(folder, Leaven="label: Yeast"))
    assert (result.scores.kept, result.scores.repeats) == (1, 1)


def test_one_concept_can_match_two_labels(folder):
    write(folder, 1, "Yeast\nLeaven")
    result = judge(
        read_labels(folder, "tuning"), [[shown("Raiser")]], marks(folder, Raiser="label: Yeast; label: Leaven")
    )
    assert (result.scores.labels_found, result.scores.repeats) == (2, 0)


def test_a_mark_wins_over_a_match_by_name(folder):
    write(folder, 1, "Yeast")
    run = [shown("Beer", also=["yeast"])]
    result = judge(read_labels(folder, "tuning"), [run], marks(folder, Beer="drop"))
    assert (result.scores.kept, result.scores.labels_found) == (0, 0)


def test_marks_that_point_nowhere(folder):
    write(folder, 1, "Yeast")
    files = read_labels(folder, "tuning")
    for mark in ("label: Rye", "repeats: Rye"):
        with pytest.raises(LabelError, match="Rye"):
            judge(files, [[shown("Salt")]], marks(folder, Salt=mark))


def test_second_run(folder):
    write(folder, 1, "Yeast")
    first = [shown("Yeast"), shown("Salt"), shown("Flour"), shown("Water", also=["H2O"])]
    second = [shown("Leaven"), shown("Sodium"), shown("H2O"), shown("Sugar"), shown("Rye")]
    given = marks(
        folder,
        Leaven="label: yeast",
        Salt="keep",
        Sodium="repeats: Salt",
        Flour="keep",
        Water="keep",
        H2O="keep",
        Sugar="keep",
        Rye="drop",
    )
    result = judge(read_labels(folder, "tuning"), [first, second], given)
    assert result.scores.same == pytest.approx(3 / 5)
    assert (result.scores.found, result.scores.repeats) == (4, 0)


def test_nothing_found(folder):
    write(folder, 1, "Yeast")
    scores = judge(read_labels(folder, "tuning"), [[], []], {}).scores
    assert (scores.found, scores.labels_found, scores.same) == (0, 0, 0)
    assert not any(row.is_met for row in scores.rows())


@pytest.mark.parametrize(
    ("counts", "met"),
    [
        ({"found": 10, "kept": 9, "repeats": 0, "labels": 10, "labels_found": 8, "same": 0.9}, [True] * 4),
        ({"found": 20, "kept": 17, "repeats": 1, "labels": 10, "labels_found": 7, "same": 0.89}, [False] * 4),
    ],
)
def test_targets(counts, met):
    from relearn.concept_test import Scores

    assert [row.is_met for row in Scores(unsure=0, **counts).rows()] == met


def test_main_name_comes_before_other_names(folder):
    write(folder, 1, "Yeast\nLeaven")
    run = [shown("Yeast", also=["leaven"]), shown("Leaven")]
    result = judge(read_labels(folder, "tuning"), [run], {})
    assert (result.scores.labels_found, result.scores.repeats, result.repeated) == (2, 0, [])


def test_repeats_are_named(folder):
    write(folder, 1, "Yeast")
    run = [shown("Yeast"), shown("Salt"), shown("Leaven")]
    given = marks(folder, Leaven="label: Yeast", Salt="keep")
    assert judge(read_labels(folder, "tuning"), [run], given).repeated == [("Leaven", "Yeast")]


def test_a_mark_still_works_when_its_target_is_not_found_again(folder):
    write(folder, 1, "Yeast")
    files = read_labels(folder, "tuning")
    given = marks(folder, Leaven="keep", Raiser="repeats: Leaven", Riser="repeats: Yeast", Old="label: gone")
    assert judge(files, [[shown("Raiser")]], given).scores.kept == 1
    result = judge(files, [[shown("Riser")]], given)
    assert (result.scores.kept, result.scores.labels_found) == (1, 1)


def test_a_concept_with_two_labels_does_not_join_them(folder):
    write(folder, 1, "One\nTwo")
    files = read_labels(folder, "tuning")
    given = marks(folder, Both="label: One; label: Two")
    scores = judge(files, [[shown("One"), shown("Two")], [shown("Both")]], given).scores
    assert (scores.kept, scores.repeats, scores.labels_found, scores.same) == (2, 0, 2, 1)
    scores = judge(files, [[shown("One")], [shown("Both")]], given).scores
    assert (scores.kept, scores.labels_found) == (1, 1)


@pytest.mark.parametrize("order", [("One", "Two", "Both"), ("Both", "Two", "One")])
def test_a_concept_that_adds_nothing_is_a_repeat(folder, order):
    write(folder, 1, "One\nTwo")
    given = marks(folder, Both="label: One; label: Two")
    result = judge(read_labels(folder, "tuning"), [[shown(name) for name in order]], given)
    assert (result.scores.kept, result.scores.repeats) == (2, 1)
    assert [name for name, _ in result.repeated] == ["Both"]


def test_other_names_do_not_take_over_a_label(folder):
    write(folder, 1, "One\n  also called: Two\nTwo")
    result = judge(read_labels(folder, "tuning"), [[shown("One")]], {})
    assert result.missed == [("Bread", "Two")]


@pytest.mark.parametrize(
    "typed",
    ["mark: keep", "  mark: keep\n  mark: ", "  mark: \n  mark: keep", "\tMark : keep", "# my note\n  mark: keep"],
)
def test_marks_typed_a_little_differently(folder, typed):
    path = folder / "marks.txt"
    path.write_text(f"Yeast: x\n{typed}\n")
    write_marks(path, [shown("Salt")])
    assert read_marks(path)["yeast"].is_kept
    assert path.read_text().startswith(f"Yeast: x\n{typed}\n")


@pytest.mark.parametrize("typed", ["  mark:\nkeep", "  mark:\n  keep", "mark keep", "  mark: keep\n  mark: drop"])
def test_marks_that_cannot_be_read_say_where(folder, typed):
    path = folder / "marks.txt"
    path.write_text(f"Yeast: x\n{typed}\n")
    with pytest.raises(LabelError, match=r"marks.txt, line \d"):
        read_marks(path)


def test_labels_typed_a_little_differently(folder):
    write(folder, 1, "1. Yeast: alive\n* Salt\n# a note\n2) Oats\n  Also called: Avena; porridge\n")
    [file] = read_labels(folder, "tuning")
    assert [label.names for label in file.labels] == [("Yeast",), ("Salt",), ("Oats", "Avena", "porridge")]


def test_a_wrapped_label_line_says_where(folder):
    write(folder, 1, "Yeast: it is\n  alive\n")
    with pytest.raises(LabelError, match="line 6"):
        read_labels(folder, "tuning")
