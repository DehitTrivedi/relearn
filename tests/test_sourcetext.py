import time

import pytest

from relearn.sourcetext import Prepared, prepare


def plain(text):
    return prepare(text, is_transcript=False).text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("See ![a cat](https://e.com/c.png) here", "See here"),
        ('A [red pan](https://e.com/pan "Pan") is hot', "A red pan is hot"),
        ("A [pan](https://e.com/Pan_(tool)) is hot", "A pan is hot"),
        ("[![logo](https://e.com/a.svg)](https://e.com) Hello", "Hello"),
        ("Bread rises.[\\[6\\]](https://e.com#cite-6) Then bake.", "Bread rises. Then bake."),
        ("Go to https://e.com/a?b=c now", "Go to now"),
        ("Go to <https://e.com/a> now", "Go to now"),
        ('<p align="center">Warm <b>bre</b>ad</p>', "Warm bread"),
        ("one<br>two", "one two"),
        ("<td>one</td><td>two</td>", "one two"),
        ("a <!-- hidden <b> --> b", "a b"),
        ("a <script>let x = 1</script> b", "a b"),
        ("if a < b and c > d", "if a < b and c > d"),
        ("a list of List<String> kind", "a list of List<String> kind"),
        ("Mix **flour** and _warm water_ and *salt*", "Mix flour and warm water and salt"),
        ("keep snake_case_name and 2**3 and 4 * 5 * 6", "keep snake_case_name and 2**3 and 4 * 5 * 6"),
        ("salt &amp; pepper", "salt & pepper"),
        ("one\n\n\n\n\ntwo  \nthree", "one\n\ntwo\nthree"),
        ("a <!-- never closed", "a <!-- never closed"),
    ],
)
def test_only_the_words_are_kept(text, expected):
    assert plain(text) == expected


@pytest.mark.parametrize("part", ["[", "[a](", "<!--", "<script>", "![", "<b ", "[a](b(", "**a", "[a]( ", "\\[", "[\\]"])
def test_hostile_text_is_quick(part):
    start = time.perf_counter()
    plain(part * (20_000 // len(part)))
    assert time.perf_counter() - start < 0.5


def test_many_spaces_are_quick():
    start = time.perf_counter()
    plain("[a](" + " " * 20_000)
    assert time.perf_counter() - start < 0.5


TALK = "[0:00] Bread needs time. Leave the\n[0:30] dough in a warm place.\n[1:02:05] Now bake it."


def test_transcript_times_are_taken_out():
    prepared = prepare(TALK, is_transcript=True)
    assert prepared.text == "Bread needs time. Leave the\ndough in a warm place.\nNow bake it."
    assert [seconds for _, seconds in prepared.times] == [0, 30, 3725]


def test_passage_in_a_transcript_has_the_time_of_its_first_line():
    prepared = prepare(TALK, is_transcript=True)
    assert prepared.find("Leave the dough in a warm place").seconds == 0
    assert prepared.find("dough in a warm place.").seconds == 30
    assert prepared.find("Bread needs time. Leave the").seconds == 0


def test_times_in_other_text_are_kept():
    prepared = prepare("At [12:30] we eat lunch together", is_transcript=False)
    assert prepared.text == "At [12:30] we eat lunch together"
    assert prepared.find("we eat lunch together") is None  # Only 4 words.
    assert prepared.find("At [12:30] we eat lunch").seconds is None


def test_passage_comes_from_the_source():
    prepared = Prepared("Leave the dough\n  in a warm place (over 20 C).", ())
    assert prepared.find(" Leave the dough in  a warm\tplace ").text == "Leave the dough\n  in a warm place"
    assert prepared.find("in a warm place (over 20 C).").text == "in a warm place (over 20 C)."


@pytest.mark.parametrize(
    "passage",
    [
        "Leave the dough in a cold place",
        "leave the dough in a warm place",
        "ave the dough in a warm place",
        "Leave the dough in a war",
        "in a warm place",
        "- . - . - .",
        "",
    ],
)
def test_passage_that_is_not_there(passage):
    assert Prepared("Leave the dough in a warm place - . - . - . end", ()).find(passage) is None


def test_short_text_is_one_piece():
    assert Prepared("Hello there", ()).pieces() == ["Hello there"]
    assert Prepared("  \n", ()).pieces() == []


@pytest.mark.parametrize("gap", ["\n\n", "\n", " ", ""])
def test_pieces_keep_every_word(gap):
    text = gap.join(f"word{n}" for n in range(500))
    pieces = Prepared(text, ()).pieces(300)
    assert max(map(len, pieces)) <= 300
    assert "".join("".join(pieces).split()) == "".join(text.split())


def test_pieces_start_at_headings():
    text = "# One\n\n" + "a b. " * 30 + "\n\nmore\n\n## Two\n\n" + "c d. " * 30
    first, second = Prepared(text, ()).pieces(250)
    assert first.endswith("more")
    assert second.startswith("## Two")


NOTE = "\n\n- **Graphs and Hypergraphs**\n\n  C. Berge.\n\n  Elsevier. 1976.\n\n\\[36\\]\n\n"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (f"A hypergraph{NOTE}, where edges join many nodes.", "A hypergraph, where edges join many nodes."),
        (f"Known{NOTE}or context vector.", "Known or context vector."),
        (f"One{NOTE.rstrip()}{NOTE}. Two.", "One. Two."),
        (f"One.{NOTE}## Two", "One.\n\n## Two"),
        (f"One.{NOTE}Two.", "One.\n\nTwo."),
        ("Steps\n\n- Mix\n\n  Slowly.\n\n- Bake", "Steps\n\n- Mix\n\n  Slowly.\n\n- Bake"),
    ],
)
def test_footnote_inside_a_sentence_is_taken_out(text, expected):
    assert prepare(text, False).text == expected


@pytest.mark.parametrize(
    ("source", "passage"),
    [
        ("To feed the baker’s “old” starter, add flour.", "feed the baker's \"old\" starter, add flour."),
        ("To feed the baker's \"old\" starter, add flour.", "feed the baker’s “old” starter, add flour."),
    ],
)
def test_style_of_quote_marks_may_differ(source, passage):
    found = prepare(source, False).find(passage)
    assert found and found.text == source.removeprefix("To ")


def test_missing_quote_mark_is_not_a_match():
    assert prepare("Feed the bakers old starter every day.", False).find("Feed the baker's old starter every day.") is None
