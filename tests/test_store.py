import sqlite3

from relearn.models import SourceItem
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
