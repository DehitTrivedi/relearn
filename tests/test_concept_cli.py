import json
import re
from pathlib import Path

import httpx
import pytest
from conftest import concept

from relearn.cli import main
from relearn.config import CONCEPT_MODEL, CONCEPT_MODELS, MODELS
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
    assert "up to 3 requests" in out
    assert MODELS[CONCEPT_MODEL].id in out
    assert "at most $0." in out
    assert "This month: $0.0000 of $10.00." in out
    assert "Nothing was sent. Add --yes to run it." in out
    assert finder_model.requests == []


def sent_models(finder_model):
    return {json.loads(request.content)["model"] for request in finder_model.requests}


@pytest.mark.parametrize("name", CONCEPT_MODELS)
def test_model_can_be_chosen(finder_model, capsys, name):
    save()
    finder_model.found = [[concept("Yeast", YEAST)]]
    assert main(["concepts", LINK, "--model", name], finder_model.transport) == 0
    assert f"requests to {MODELS[name].id}," in capsys.readouterr().out
    assert main(["concepts", LINK, "--model", name, "--yes"], finder_model.transport) == 0
    assert sent_models(finder_model) == {MODELS[name].id}


def test_cost_shown_is_for_the_chosen_model(finder_model, capsys):
    save()
    shown = []
    for name in ("deepseek", "sonnet"):
        main(["concepts", LINK, "--model", name], finder_model.transport)
        shown.append(float(re.search(r"at most \$(\d+\.\d+)", capsys.readouterr().out)[1]))
    assert shown[1] > 10 * shown[0]


def test_preview_names_the_other_models(finder_model, capsys):
    save()
    main(["concepts", LINK], finder_model.transport)
    assert "To use another model, add --model sonnet." in capsys.readouterr().out


def test_other_models_are_refused(finder_model, capsys):
    with pytest.raises(SystemExit):
        main(["concepts", LINK, "--model", "haiku"], finder_model.transport)
    assert "--model" in capsys.readouterr().err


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


LABELS = Path("labels")
TEXTS = Path("data/label-texts")


@pytest.fixture
def labelled():
    """Two tuning sources and one kept aside."""
    LABELS.mkdir()
    TEXTS.mkdir(parents=True)
    sources = [
        ("01-bread", LINK, "tuning", YEAST, "Yeast: alive"),
        ("02-video", VIDEO, "tuning", f"[0:00] {PROOFING}", "Proofing"),
        ("03-secret", "https://e.com/salt", "kept aside", "Salt slows the yeast right down.", "Salt"),
    ]
    for name, link, use, text, label in sources:
        (LABELS / f"{name}.txt").write_text(f"source: {name}\nlink: {link}\nuse: {use}\n---\n{label}\n")
        (TEXTS / f"{name}.txt").write_text(text)


def mark(path, **marks):
    text = path.read_text()
    for name, given in marks.items():
        before, after = text.split(f"\n{name}:", 1)
        text = f"{before}\n{name}:{after.replace('  mark: ', f'  mark: {given}', 1)}"
    path.write_text(text)


def test_concept_test_shows_the_cost_first(finder_model, labelled, capsys):
    assert main(["concept-test"], finder_model.transport) == 0
    out = capsys.readouterr().out
    assert "2 sources" in out
    assert "up to 5 requests" in out
    assert "Add --yes" in out
    assert finder_model.requests == []


def test_concept_test_on_tuning_sources(finder_model, labelled, capsys):
    (TEXTS / "03-secret.txt").unlink()  # Reading it would fail.
    finder_model.found = [[concept("Yeast", YEAST), concept("Life", YEAST)], [concept("Proofing", PROOFING)]]
    assert main(["concept-test", "--yes"], finder_model.transport) == 0
    out = capsys.readouterr().out
    assert "1 concept needs a mark in labels/marks-tuning.txt" in out
    assert "Worth keeping" not in out
    assert "Salt" not in "".join(finder_model.sent("concepts"))
    assert not Path("data/relearn.db").exists()

    sent = len(finder_model.requests)
    mark(LABELS / "marks-tuning.txt", Life="drop")
    assert main(["concept-test", "--score"], finder_model.transport) == 0
    out = capsys.readouterr().out
    assert len(finder_model.requests) == sent
    lines = [" ".join(line.split()) for line in out.splitlines()]
    assert "Worth keeping: 67% (2 of 3), target at least 90%: missed" in lines
    assert "Labels found: 100% (2 of 2), target at least 80%: met" in lines
    assert "Duplicates: 0% (0 of 3), target under 5%: met" in lines
    assert "1 of the 3 concepts is marked unsure." in lines
    assert "second run" not in out


def test_scoring_needs_a_run_but_no_key(finder_model, labelled, capsys, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    assert main(["concept-test", "--score"], finder_model.transport) == 1
    assert "no saved run" in capsys.readouterr().err


def test_twice_adds_a_second_fresh_run(finder_model, labelled, capsys):
    finder_model.found = [[concept("Yeast", YEAST)], [concept("Proofing", PROOFING)], [concept("Yeast", YEAST)]]
    assert main(["concept-test", "--twice", "--yes"], finder_model.transport) == 0
    assert len(finder_model.sent("concepts")) == 4
    assert "Same on a second run: 50%, target" in " ".join(capsys.readouterr().out.split())


def test_concept_test_with_a_chosen_model(finder_model, labelled, capsys):
    main(["concept-test", "--model", "sonnet", "--yes"], finder_model.transport)
    assert sent_models(finder_model) == {MODELS["sonnet"].id}
    saved = json.loads(Path("data/concept-test/tuning.json").read_text(encoding="utf-8"))
    assert saved["model"] == MODELS["sonnet"].id


def test_final(finder_model, labelled, capsys):
    salt = [concept("Salt", "Salt slows the yeast right down.")]
    finder_model.found = [salt, salt]
    main(["concept-test", "--final"], finder_model.transport)
    assert "up to 6 requests" in capsys.readouterr().out
    assert not (LABELS / "final-runs.txt").exists()
    assert main(["concept-test", "--final", "--yes"], finder_model.transport) == 0
    out = capsys.readouterr().out
    assert "Same on a second run: 100%" in " ".join(out.split())
    assert YEAST not in "".join(finder_model.sent("concepts"))
    log = (LABELS / "final-runs.txt").read_text().splitlines()
    assert len(log) == 2
    assert log[0].endswith(f"started with {MODELS[CONCEPT_MODEL].id}")
    assert "Labels found 100%" in log[1]

    main(["concept-test", "--final", "--score"], finder_model.transport)
    assert len((LABELS / "final-runs.txt").read_text().splitlines()) == 2
    capsys.readouterr()
    main(["concept-test", "--final"], finder_model.transport)
    assert "1 final run has been started before" in capsys.readouterr().out


def test_failed_test_keeps_the_last_result(finder_model, labelled, capsys):
    finder_model.found = [[concept("Yeast", YEAST)], [concept("Proofing", PROOFING)]]
    main(["concept-test", "--yes"], finder_model.transport)
    before = Path("data/concept-test/tuning.json").read_text()
    finder_model.found = [httpx.Response(500)]
    assert main(["concept-test", "--twice", "--yes"], finder_model.transport) == 1
    assert Path("data/concept-test/tuning.json").read_text() == before


def test_unlabelled_sources_are_refused(finder_model, labelled, capsys):
    path = LABELS / "02-video.txt"
    path.write_text(path.read_text().replace("Proofing\n", ""))
    assert main(["concept-test", "--yes"], finder_model.transport) == 1
    assert "02-video.txt has no labels yet" in capsys.readouterr().err
    assert finder_model.requests == []


def test_missing_label_text(finder_model, labelled, capsys):
    (TEXTS / "02-video.txt").unlink()
    assert main(["concept-test", "--yes"], finder_model.transport) == 1
    assert "data/label-texts/02-video.txt" in capsys.readouterr().err


def test_no_label_files(finder_model, capsys):
    assert main(["concept-test"], finder_model.transport) == 1
    assert "labels" in capsys.readouterr().err


def test_kept_aside_sources_are_not_read_before_the_final_test(finder_model, labelled, capsys):
    save(url="https://e.com/salt", text="Salt slows the yeast right down.")
    assert main(["concepts", "https://e.com/salt", "--yes"], finder_model.transport) == 1
    assert "kept aside" in capsys.readouterr().err
    assert finder_model.requests == []
    (LABELS / "final-runs.txt").write_text("2026-01-01: started with x\n")
    assert main(["concepts", "https://e.com/salt", "--yes"], finder_model.transport) == 0


def test_concept_test_shows_how_many_labels_were_read(finder_model, labelled, capsys):
    main(["concept-test"], finder_model.transport)
    assert "01-bread.txt: 1 label" in capsys.readouterr().out


def test_two_runs_at_once(finder_model, capsys):
    save()
    save(url="https://e.com/rye", title="Rye", text=f"{PROOFING} More.")
    finder_model.found = [[concept("Yeast", YEAST)], [concept("Proofing", PROOFING)]]
    handle, started = finder_model.handle, []

    def handle_with_another_run(request):
        answer = handle(request)
        if not started:
            started.append(True)
            assert main(["concepts", "https://e.com/rye", "--yes"], finder_model.transport) == 0
        return answer

    transport = httpx.MockTransport(handle_with_another_run)
    assert main(["concepts", LINK, "--yes"], transport) == 1
    assert "Another run changed the concepts" in capsys.readouterr().err
    assert saved_names() == ["Proofing"]
