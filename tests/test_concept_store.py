import pytest

from relearn.concepts import Found, Support
from relearn.models import SourceItem
from relearn.store import Store

TOPIC = "baking"


def page(name="one", text="Bread needs time.", **more):
    return SourceItem(source="exa", kind="page", title=name, url=f"https://e.com/{name}", text=text, **more)


def found(name, item, needs=(), seconds=None):
    support = Support(item.id, f"{name} passage", seconds, seconds is not None)
    return Found(name, f"{name} meaning", (f"{name} too",), tuple(needs), support)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "test.db"


@pytest.fixture
def store(path):
    with Store(path) as store:
        yield store


def test_round_trip(store, path):
    one, two = page("one"), page("two")
    store.save(one, TOPIC)
    store.save(two, TOPIC)
    concepts = store.concepts()
    assert concepts.concepts == {}
    bread = concepts.add(found("Bread", one, ["Yeast", "Salt"]), ["too big"])
    concepts.join(bread.id, found("Loaf", two, seconds=65))
    concepts.add(found("Yeast", one))
    concepts.link_needs()
    concepts.link("related", 1, 2)
    assert store.save_concepts(concepts, one)
    with Store(path) as other:
        saved = other.concepts()
    assert saved.concepts == concepts.concepts
    assert saved.links == {("needs", 1, 2), ("related", 1, 2)}
    assert saved.concepts[1].wanted == ["Salt"]


def test_done_until_the_text_changes(store):
    one = page()
    store.save(one, TOPIC)
    assert not store.is_done(one)
    store.save_concepts(store.concepts(), one)
    assert store.is_done(one)
    assert not store.is_done(one.model_copy(update={"text": "New text"}))


def test_new_text_replaces_old_passages(store):
    one, two = page("one"), page("two")
    store.save(one, TOPIC)
    store.save(two, TOPIC)
    concepts = store.concepts()
    concepts.add(found("Bread", one))
    old = concepts.add(found("Old", one))
    concepts.join(1, found("Bread", two))
    concepts.link("related", 1, old.id)
    store.save_concepts(concepts, one)

    changed = one.model_copy(update={"text": "Newer text"})
    concepts = store.concepts()
    concepts.start_again(one.id)
    kept = concepts.add(found("Salt", one))
    assert store.save_concepts(concepts, changed)
    saved = store.concepts()
    assert [c.name for c in saved.concepts.values()] == ["Bread", "Salt"]
    assert [s.item_id for s in saved.concepts[1].supports] == [two.id]
    assert saved.links == set()
    assert kept.id != old.id


def test_concept_that_is_found_again_keeps_its_number(store):
    one = page()
    store.save(one, TOPIC)
    concepts = store.concepts()
    concepts.add(found("Bread", one))
    store.save_concepts(concepts, one)
    concepts = store.concepts()
    concepts.start_again(one.id)
    concepts.join(1, found("Bread", one))
    store.save_concepts(concepts, one)
    assert list(store.concepts().concepts) == [1]


def test_second_of_two_runs_is_refused(store, path):
    one, two = page("one"), page("two")
    store.save(one, TOPIC)
    store.save(two, TOPIC)
    with Store(path) as other:
        mine, theirs = store.concepts(), other.concepts()
        mine.add(found("Bread", one))
        theirs.add(found("Salt", two))
        assert store.save_concepts(mine, one)
        assert not other.save_concepts(theirs, two)
        assert not other.is_done(two)
        assert [c.name for c in other.concepts().concepts.values()] == ["Bread"]


def test_concepts_follow_a_paper_that_is_joined(store):
    def paper(name, *ids):
        return SourceItem(
            source="x", kind="paper", title=name, url=f"https://e.com/{name}", ids=list(ids), text=name
        )

    first, second = paper("first", "arxiv:1"), paper("second", "doi:2")
    store.save_paper(first, TOPIC)
    store.save_paper(second, TOPIC)
    concepts = store.concepts()
    concepts.add(found("Bread", first))
    concepts.join(1, found("Bread", second))
    concepts.add(found("Salt", second))
    store.save_concepts(concepts, second)
    result = store.save_paper(paper("third", "arxiv:1", "doi:2"), TOPIC)
    assert result.replaced == (second.id,)
    bread, salt = store.concepts().concepts.values()
    assert {s.item_id for s in (*bread.supports, *salt.supports)} == {first.id}
    assert store.item(first.id).url == "https://e.com/first"


def test_ids_are_never_used_again(store):
    one = page()
    store.save(one, TOPIC)
    concepts = store.concepts()
    concepts.add(found("Bread", one))
    concepts.add(found("Salt", one))
    store.save_concepts(concepts, one)
    concepts = store.concepts()
    concepts.start_again(one.id)
    concepts.join(1, found("Bread", one))
    store.save_concepts(concepts, one)
    assert store.concepts().add(found("Rye", one)).id == 3
