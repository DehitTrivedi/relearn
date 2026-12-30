import sqlite3
from datetime import UTC, datetime

import pytest

from relearn.models import Link, SourceItem
from relearn.store import Store


def item(name="page", **changes):
    fields = {"source": "test", "kind": "article", "title": name, "url": f"https://example.com/{name}"}
    return SourceItem(**(fields | changes))


def test_saving_twice_keeps_one_updated_copy(tmp_path):
    path = tmp_path / "new" / "relearn.db"
    with Store(path) as store:
        assert store.save(item(title="Old"), "maths") is True
        assert store.save(item(title="New"), "maths") is False
        assert [i.title for i in store.items("maths")] == ["New"]
    db = sqlite3.connect(path)
    assert db.execute("SELECT count(*) FROM items").fetchone() == (1,)
    db.close()


def test_second_topic_links_to_the_same_copy(tmp_path):
    path = tmp_path / "relearn.db"
    with Store(path) as store:
        store.save(item(), "maths")
        assert store.save(item(), "physics") is False
        assert store.items("maths") == store.items("physics")
        assert store.topics() == ["maths", "physics"]
    db = sqlite3.connect(path)
    assert db.execute("SELECT count(*) FROM items").fetchone() == (1,)
    db.close()


def test_items_survive_reopening_and_keep_order(tmp_path):
    path = tmp_path / "relearn.db"
    with Store(path) as store:
        for name in ("b", "a", "c", "b"):
            store.save(item(name), "Machine  Learning")
    with Store(path) as store:
        assert [i.title for i in store.items("machine learning")] == ["b", "a", "c"]
        assert store.items("something else") == []


def paper(url, title="Graph Networks", **changes):
    fields = {"source": "test", "kind": "paper", "title": title, "url": url}
    return SourceItem(**(fields | changes))


def arxiv(number, **changes):
    return paper(f"https://arxiv.org/abs/{number}", **({"ids": [f"arxiv:{number}"]} | changes))


def doi(name, **changes):
    return paper(f"https://doi.org/{name}", **({"ids": [f"doi:{name}"]} | changes))


@pytest.fixture
def store():
    with Store(":memory:") as store:
        yield store


def urls(store, topic="maths"):
    return [i.url for i in store.items(topic)]


def test_same_arxiv_id_is_one_paper(store):
    first = store.save_paper(arxiv("1609.02907"), "maths")
    again = store.save_paper(doi("10.1000/a", ids=["doi:10.1000/a", "arxiv:1609.02907"]), "maths")
    assert (first.is_new, again.is_new) == (True, False)
    assert first.id == again.id
    assert urls(store) == ["https://arxiv.org/abs/1609.02907"]
    assert store.items("maths")[0].ids == ["arxiv:1609.02907", "doi:10.1000/a"]


def test_same_doi_is_one_paper(store):
    store.save_paper(doi("10.1000/a", title="One"), "maths")
    other = paper("https://example.com/a", title="Two", ids=["doi:10.1000/a"])
    assert store.save_paper(other, "maths").is_new is False
    assert urls(store) == ["https://doi.org/10.1000/a"]


def test_title_and_first_author_match_when_ids_do_not(store):
    store.save_paper(arxiv("1609.02907", authors=["Thomas Kipf"]), "maths")
    assert store.save_paper(doi("10.1000/a", authors=["T. Kipf"]), "maths").is_new is False
    assert store.save_paper(doi("10.1000/b", authors=["M. Welling"]), "maths").is_new is True
    assert len(urls(store)) == 2


def test_different_arxiv_ids_are_never_merged(store):
    for number in ("1609.02907", "1706.03762"):
        saved = store.save_paper(arxiv(number, authors=["T. Kipf"]), "same title")
        assert saved.is_new
    for number in ("1801.00001", "1801.00002"):
        ids = [f"arxiv:{number}", "doi:10.1000/a"]
        assert store.save_paper(arxiv(number, ids=ids), "same doi").is_new
    assert len(urls(store, "same title")) == len(urls(store, "same doi")) == 2


def test_linking_result_combines_two_saved_papers(store):
    a = store.save_paper(arxiv("1609.02907", title="A"), "maths")
    b = store.save_paper(doi("10.1000/a", title="B"), "physics")
    both = ["doi:10.1000/a", "arxiv:1609.02907"]
    c = store.save_paper(doi("10.1000/a", title="C", ids=both), "physics")
    assert (c.id, c.is_new, c.replaced) == (a.id, False, (b.id,))
    assert urls(store, "maths") == urls(store, "physics") == ["https://arxiv.org/abs/1609.02907"]


def test_combined_paper_is_found_by_every_id(store):
    test_linking_result_combines_two_saved_papers(store)
    assert store.save_paper(arxiv("1609.02907", title="D"), "maths").is_new is False
    assert store.save_paper(doi("10.1000/a", title="E"), "maths").is_new is False
    assert len(urls(store)) == 1


def test_old_database_opens(tmp_path):
    path = tmp_path / "relearn.db"
    with Store(path) as store:
        store.save(item(), "maths")
    db = sqlite3.connect(path)
    db.execute("DROP TABLE paper_keys")
    data = db.execute("SELECT data FROM items").fetchone()[0]
    db.execute("UPDATE items SET data = json_remove(?, '$.ids')", (data,))
    db.commit()
    db.close()
    with Store(path) as store:
        assert store.save_paper(arxiv("1609.02907"), "maths").is_new
        assert len(store.items("maths")) == 2


def test_most_linked(store):
    def repo(name, *numbers):
        links = [{"kind": "arxiv", "url": f"https://arxiv.org/abs/{n}"} for n in numbers]
        return item(name, kind="repo", links=links)

    x, y, z = "1801.00001", "1801.00002", "1801.00003"
    store.save(repo("one", z, y, x), "maths")
    store.save(repo("two", x, y), "maths")
    store.save(repo("three", x), "maths")
    store.save(repo("four", z), "physics")
    store.save(repo("five", z), "physics")
    assert store.most_linked("maths", 10) == [x, y]
    assert store.most_linked("maths", 1) == [x]
    assert store.most_linked("nothing", 10) == []


def test_shared_surname_is_not_the_same_author(store):
    store.save_paper(doi("10.1000/a", authors=["Wei Zhang"]), "maths")
    assert store.save_paper(doi("10.1000/b", authors=["Yu Zhang"]), "maths").is_new
    assert len(urls(store)) == 2


def test_title_that_fits_two_arxiv_papers_is_kept_apart(store):
    for number in ("1801.00001", "1801.00002"):
        store.save_paper(arxiv(number, authors=["T. Kipf"]), "maths")
    assert store.save_paper(doi("10.1000/a", authors=["T. Kipf"]), "maths").is_new
    assert len(urls(store)) == 3


def page(link="https://example.com/a/", **changes):
    fields = {"source": "exa", "kind": "page", "title": "A page", "url": link}
    return SourceItem(**fields | {"extra": {"pages": [link]}} | changes)


def test_page_found_again_keeps_its_text(store):
    first = page(summary="Old", authors=["Ann"])
    assert store.save_page(first, "maths") is True
    link = Link(kind="arxiv", url="https://arxiv.org/abs/1609.02907")
    read = first.model_copy(
        update={"text": "Body", "links": [link], "extra": first.extra | {"read_at": "now"}}
    )
    store.save(read, "maths")

    again = page("https://example.com/a?utm_source=x", title="New title", summary="New")
    assert store.save_page(again, "Physics") is False
    [saved] = store.items("physics")
    assert (saved.title, saved.summary, saved.authors) == ("New title", "New", ["Ann"])
    assert (saved.text, saved.links) == ("Body", [link])
    assert saved.extra == {
        "pages": ["https://example.com/a/", "https://example.com/a?utm_source=x"],
        "read_at": "now",
    }


def test_page_never_replaces_another_kind(store):
    repo = SourceItem(source="github", kind="repo", title="Repo", url="https://example.com/a", text="README")
    store.save(repo, "maths")
    assert store.save_page(page(), "physics") is False
    assert store.items("physics") == store.items("maths") == [repo]


def test_page_keeps_its_title_when_a_new_one_is_missing(store):
    store.save_page(page(title="Good title"), "maths")
    store.save_page(page(title="https://example.com/a/"), "maths")
    assert store.items("maths")[0].title == "Good title"


def test_reading_does_not_undo_changes_made_meanwhile(store):
    old = page()
    store.save_page(old, "maths")
    store.save_page(page("https://example.com/a?utm_source=z", title="New title"), "maths")
    store.save_reading(old.model_copy(update={"text": "Body", "extra": old.extra | {"read_at": "now"}}), "maths")
    [saved] = store.items("maths")
    assert (saved.title, saved.text, saved.extra["read_at"]) == ("New title", "Body", "now")
    assert saved.extra["pages"] == ["https://example.com/a/", "https://example.com/a?utm_source=z"]


def test_reading_updates_old_notes(store):
    first = page()
    store.save_page(first, "maths")
    for count in (1, 2):
        store.save_reading(first.model_copy(update={"extra": first.extra | {"read_failures": count}}), "maths")
    assert store.items("maths")[0].extra["read_failures"] == 2


def video(**changes):
    link = "https://www.youtube.com/watch?v=a"
    fields = {"source": "youtube", "kind": "video", "title": "A video", "url": link, "extra": {"pages": [link]}}
    return SourceItem(**fields | changes)


def test_video_details_are_replaced_but_the_transcript_stays(store):
    first = video(summary="Old", metrics={"views": 1})
    assert store.save_video(first, "maths") is True
    assert store.add_transcript(first.id, 0, 60, "[0:00] Hi", "a-model", done=True) is True

    assert store.save_video(video(title="New"), "physics") is False
    [saved] = store.items("physics")
    assert (saved.title, saved.summary, saved.metrics) == ("New", "", {})
    assert saved.text == "[0:00] Hi"
    assert saved.extra["transcript"]["done"] is True
    assert store.items("maths") == [saved]

    store.save_video(video(title="Newer"), None)
    assert store.item(first.id).title == "Newer"
    assert store.topics() == ["maths", "physics"]


def test_transcript_pieces_are_added_in_order_and_once(store):
    first = video()
    store.save_video(first, "maths")
    assert store.add_transcript(first.id, 0, 10, "One", "a-model", done=False)
    assert not store.add_transcript(first.id, 0, 10, "Again", "a-model", done=False)
    assert store.item(first.id).extra["transcript"]["next"] == 10
    assert store.add_transcript(first.id, 10, 20, "", "a-model", done=False)
    assert store.add_transcript(first.id, 20, 30, "Two", "a-model", done=True)
    saved = store.item(first.id)
    assert saved.text == "One\nTwo"
    assert saved.fetched_at == first.fetched_at
    note = saved.extra["transcript"]
    assert (note["model"], note["next"], note["done"]) == ("a-model", 30, True)
    assert not store.add_transcript(first.id, 30, 40, "More", "a-model", done=True)


def test_videos_before(store):
    old = video(fetched_at=datetime(2026, 1, 1, tzinfo=UTC))
    store.save_video(old, "maths")
    store.save(item(fetched_at=datetime(2026, 1, 1, tzinfo=UTC)), "maths")
    assert store.videos_before(datetime(2026, 1, 1, tzinfo=UTC)) == []
    assert store.videos_before(datetime(2026, 1, 2, tzinfo=UTC)) == [old]
