import pytest

from relearn.concepts import ConceptList, Found, Support, name_key


def support(item="page", passage="bread needs time to rise", is_transcript=False):
    return Support(item, passage, 5 if is_transcript else None, is_transcript)


def found(name, meaning="", other_names=(), needs=(), **more):
    return Found(name, meaning, tuple(other_names), tuple(needs), support(**more))


@pytest.fixture
def concepts():
    return ConceptList()


@pytest.mark.parametrize(
    ("one", "two"),
    [("Sour  Dough", "sour dough"), ("Sour-dough", "sour dough"), ("Yeast cells", "yeast cell"), ("C++", "c++")],
)
def test_names_that_are_the_same(one, two):
    assert name_key(one) == name_key(two)


@pytest.mark.parametrize(("one", "two"), [("C++", "C"), ("C#", "C"), ("Yeast", "Dough"), ("∇", "∂")])
def test_names_that_differ(one, two):
    assert name_key(one) != name_key(two)


def test_add(concepts):
    concept = concepts.add(found("Proofing", "Letting dough rise", ["rising"], ["Yeast"]), ["too big"])
    assert concepts.concepts == {concept.id: concept}
    assert (concept.name, concept.meaning, concept.other_names) == ("Proofing", "Letting dough rise", ["rising"])
    assert (concept.supports, concept.wanted, concept.unsure) == ([support()], ["Yeast"], ["too big"])


def test_join_keeps_the_first_name_and_every_source(concepts):
    first = concepts.add(found("Proofing", "First", ["rising"]))
    concepts.join(first.id, found("Final rise", "Second", ["Rising", "proofing"], ["Yeast"], item="other"))
    concepts.join(first.id, found("Final rise", "Second", item="other"))
    assert (first.name, first.meaning) == ("Proofing", "First")
    assert first.other_names == ["rising", "Final rise"]
    assert [s.item_id for s in first.supports] == ["page", "other"]
    assert first.wanted == ["Yeast"]


def test_transcripts_alone_are_unsure(concepts):
    concept = concepts.add(found("Proofing", "Heard", item="video", is_transcript=True))
    concepts.join(concept.id, found("Proofing", "Heard again", item="video 2", is_transcript=True))
    assert concept.unsure == ["only found in transcripts"]
    assert concept.meaning == "Heard"
    concepts.join(concept.id, found("Proofing", "Written"))
    assert concept.unsure == []
    assert concept.meaning == "Written"
    concepts.join(concept.id, found("Proofing", "Written later", item="other"))
    assert concept.meaning == "Written"


def test_likely_matches(concepts):
    names = ["Oven spring", "Warm dough", "Dough rise in a warm oven", "Salt"]
    spring, warm, rise, _ = [concepts.add(found(name)) for name in names]
    exact = concepts.add(found("Rest", other_names=["bulk rise"]))
    likely = concepts.likely(found("Bulk rise", "Dough left warm in the oven"))
    assert likely == [exact, rise, warm, spring]
    assert concepts.likely(found("Bulk rise", "Dough left warm in the oven"), limit=2) == [exact, rise]
    assert concepts.likely(found("Pepper", "the and with")) == []


@pytest.mark.parametrize("kind", ["needs", "part of"])
@pytest.mark.parametrize("size", [1, 2, 3])
def test_loops_are_refused(concepts, kind, size):
    ids = [concepts.add(found(f"Step {n}")).id for n in range(size)]
    for one, two in zip(ids, ids[1:]):
        assert concepts.link(kind, one, two)
    before = set(concepts.links)
    assert not concepts.link(kind, ids[-1], ids[0])
    assert concepts.links == before


def test_two_ways_to_the_same_concept_are_not_a_loop(concepts):
    a, b, c, d = (concepts.add(found(name)).id for name in "abcd")
    assert all(concepts.link("needs", *pair) for pair in [(a, b), (a, c), (b, d), (c, d), (a, d)])


def test_related_goes_both_ways(concepts):
    a, b = (concepts.add(found(name)).id for name in "ab")
    assert concepts.link("related", b, a)
    assert concepts.link("related", a, b)
    assert concepts.links == {("related", a, b)}
    assert not concepts.link("related", a, a)


def test_needs_wait_for_their_concept(concepts):
    bread = concepts.add(found("Bread", needs=["Yeasts", "Bread", "Flour"]))
    assert concepts.link_needs() == []
    assert bread.wanted == ["Yeasts", "Flour"]
    yeast = concepts.add(found("Leaven", other_names=["yeast"]))
    assert concepts.link_needs() == []
    assert concepts.links == {("needs", bread.id, yeast.id)}
    assert bread.wanted == ["Flour"]


def test_needs_that_fit_two_concepts_wait(concepts):
    bread = concepts.add(found("Bread", needs=["rest"]))
    for name in ("Bulk rest", "Final rest"):
        concepts.add(found(name, other_names=["rest"]))
    concepts.link_needs()
    assert bread.wanted == ["rest"]


def test_needs_that_would_loop_are_reported_once(concepts):
    bread = concepts.add(found("Bread", needs=["Starter"]))
    concepts.add(found("Starter", needs=["Flour"]))
    flour = concepts.add(found("Flour"))
    assert concepts.link_needs() == []
    concepts.join(flour.id, found("Flour", needs=["Bread"], item="other"))
    assert concepts.link_needs() == ['"Flour" needs "Bread"']
    assert concepts.link_needs() == []
    assert len(concepts.links) == 2
    assert bread.wanted == []


def test_a_need_waits_again_when_its_concept_goes(concepts):
    yeast = concepts.add(found("Yeast", item="a"))
    dough = concepts.add(found("Dough", needs=["Yeast"], item="b"))
    concepts.link_needs()
    concepts.start_again("a")
    concepts.drop_unsupported()
    assert (concepts.links, dough.wanted) == (set(), ["Yeast"])
    again = concepts.add(found("Yeast", item="c"))
    concepts.link_needs()
    assert concepts.links == {("needs", dough.id, again.id)}
    assert again.id != yeast.id


def test_join_adds_new_reasons(concepts):
    bread = concepts.add(found("Bread"), ["too big"])
    concepts.join(bread.id, found("Bread", item="other"), ["too big", "too small"])
    assert bread.reasons == ["too big", "too small"]
