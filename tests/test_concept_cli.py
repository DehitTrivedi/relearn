from pathlib import Path

import httpx
import pytest
from conftest import concept

from relearn.cli import main
from relearn.model_store import NANO, ModelStore
from relearn.models import SourceItem
from relearn.store import Store

DB = Path("data/relearn.db")
TOPIC = "baking"
YEAST = "Yeast is a small living thing."
PROOFING = "Proofing lets the dough rise slowly."
LINK = "https://e.com/bread/"
VIDEO = "https://www.youtube.com/watch?v=abc"


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "key")


def save(**changes):
    item = {
        "source": "exa",
        "kind": "page",
        "title": "Bread",
        "url": LINK,
        "text": f"{YEAST} {PROOFING}",
        "extra": {"pages": [LINK]},
    }
    item = SourceItem(**(item | changes))
    with Store(DB) as store:
        store.save(item, TOPIC)
    return item


def save_video(done=True):
    transcript = {"model": "m", "made_at": "2026-01-01", "next": 60, "done": done}
    extra = {"pages": [VIDEO], "video_id": "abc", "seconds": 90, "transcript": transcript}
    text = f"[0:00] {YEAST}\n[1:05] {PROOFING}"
    return save(source="youtube", kind="video", title="Rise", url=VIDEO, text=text, extra=extra)


def saved_names():
    with Store(DB) as store:
        return [c.name for c in store.concepts().concepts.values()]


def test_cost_is_shown_and_nothing_is_sent(finder_model, capsys):
    save()
    assert main(["concepts", LINK], finder_model.transport) == 0
    out = capsys.readouterr().out
    assert "up to 2 requests" in out
    assert "anthropic/claude-haiku-5.5" in out
    assert "at most $0.0" in out
    assert "This month: $0.0000 of $10.00." in out
    assert "Nothing was sent. Add --yes to run it." in out
    assert finder_model.requests == []


def test_concepts_are_saved(finder_model, capsys):
    save()
    finder_model.found = [[concept("Yeast", YEAST), concept("Proofing", "Not in the text at all.")]]
    assert main(["concepts", LINK, "--yes"], finder_model.transport) == 0
    out = capsys.readouterr().out
    assert "1 new, 0 joined to concepts already saved." in out
    assert "Dropped 1 because the passage is not in the source." in out
    assert "Cost $0.0008. This month: $0.0008 of $10.00." in out
    assert saved_names() == ["Yeast"]


def test_a_source_is_done_once(finder_model, capsys):
    save()
    main(["concepts", LINK, "--yes"], finder_model.transport)
    sent = len(finder_model.requests)
    capsys.readouterr()
    assert main(["concepts", LINK, "--yes"], finder_model.transport) == 0
    assert "already been found" in capsys.readouterr().out
    assert len(finder_model.requests) == sent


def test_changed_text_replaces_the_old_concepts(finder_model):
    save()
    finder_model.found = [[concept("Yeast", YEAST)], [concept("Proofing", PROOFING)]]
    main(["concepts", LINK, "--yes"], finder_model.transport)
    save(text=PROOFING)
    main(["concepts", LINK, "--yes"], finder_model.transport)
    assert saved_names() == ["Proofing"]


def test_a_failed_piece_saves_nothing(finder_model, capsys):
    save(text=f"{YEAST}{' a' * 9_900}\n\n{PROOFING}{' b' * 9_900}")
    finder_model.found = [[concept("Yeast", YEAST)], httpx.Response(500)]
    assert main(["concepts", LINK, "--yes"], finder_model.transport) == 1
    err = capsys.readouterr().err
    assert "status 500" in err
    assert "No concepts were saved" in err
    assert saved_names() == []
    finder_model.found = [[concept("Proofing", PROOFING)]]
    sent = len(finder_model.requests)
    assert main(["concepts", LINK, "--yes"], finder_model.transport) == 0
    assert len(finder_model.requests) == sent + 2  # The first piece was not paid for again.
    assert saved_names() == ["Yeast", "Proofing"]


def test_another_run_saved_first(finder_model, capsys, monkeypatch):
    save()
    monkeypatch.setattr(Store, "save_concepts", lambda *args: False)
    assert main(["concepts", LINK, "--yes"], finder_model.transport) == 1
    assert "Run this again" in capsys.readouterr().err


def test_monthly_limit(finder_model, capsys):
    save()
    with ModelStore(Path("data/models.db"), 10 * NANO) as store:
        store.reserve("other", 10 * NANO)
    assert main(["concepts", LINK, "--yes"], finder_model.transport) == 1
    assert "limit is already used" in capsys.readouterr().err
    assert finder_model.requests == []


@pytest.mark.parametrize(
    ("prepare", "link", "message"),
    [
        (lambda: None, LINK, "not saved yet"),
        (save, "https://e.com/other", "not saved yet"),
        (save, "bread", "not saved yet"),
        (lambda: save(text=""), LINK, "no saved text"),
        (lambda: save(text="![](https://e.com/a.png)"), LINK, "no saved text"),
        (lambda: save_video(done=False), VIDEO, "not finished"),
    ],
)
def test_sources_that_cannot_be_used(finder_model, capsys, prepare, link, message):
    prepare()
    assert main(["concepts", link, "--yes"], finder_model.transport) == 1
    assert message in capsys.readouterr().err
    assert finder_model.requests == []


def test_without_key(finder_model, capsys, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    save()
    assert main(["concepts", LINK], finder_model.transport) == 1
    assert "OPENROUTER_API_KEY" in capsys.readouterr().err


def test_show_lists_concepts_with_their_links(finder_model, capsys):
    save()
    save_video()
    finder_model.found = [
        [concept("Yeast", YEAST, "It is\x1b[31m alive", ["leaven"]), concept("Rise", PROOFING, needs=["Yeast"])],
        [concept("Proofing", PROOFING, needs=["Oven"])],
    ]
    main(["concepts", LINK, "--yes"], finder_model.transport)
    main(["concepts", "https://youtu.be/abc", "--yes"], finder_model.transport)
    capsys.readouterr()
    assert main(["show", TOPIC]) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out
    listed = out[out.index("3 concepts, 1 unsure") :]
    assert listed.splitlines()[2:] == [
        "1. Yeast",
        "   Also called: leaven",
        "   It is [31m alive",
        f'   "{YEAST}"',
        f"   {LINK}",
        "",
        "2. Rise",
        "   A meaning",
        "   Needs: Yeast",
        f'   "{PROOFING}"',
        f"   {LINK}",
        "",
        "3. Proofing",
        "   Unsure: only found in transcripts",
        "   A meaning",
        "   Needs: Oven (not found yet)",
        f'   "{PROOFING}" (from a transcript, so it may contain mistakes)',
        f"   {VIDEO}&t=65s",
    ]


def test_show_leaves_out_concepts_of_other_topics(finder_model, capsys):
    save()
    finder_model.found = [[concept("Yeast", YEAST)]]
    main(["concepts", LINK, "--yes"], finder_model.transport)
    other = SourceItem(source="exa", kind="page", title="Tea", url="https://e.com/tea")
    with Store(DB) as store:
        store.save(other, "tea")
    capsys.readouterr()
    main(["show", "tea"])
    assert "Yeast" not in capsys.readouterr().out
