from datetime import UTC, datetime

import pytest

from relearn.models import SourceItem
from relearn.papers import arxiv_key, combine, doi_key, same_first_author, title_key


@pytest.mark.parametrize(
    "value",
    [
        "1609.02907",
        "1609.02907v4",
        "http://arxiv.org/abs/1609.02907v4",
        "https://arxiv.org/pdf/1609.02907",
    ],
)
def test_arxiv_key(value):
    assert arxiv_key(value) == "arxiv:1609.02907"


def test_keys():
    assert arxiv_key("cs/0112017v1") == "arxiv:cs/0112017"
    assert arxiv_key("math.GT/0309136") == arxiv_key("math/0309136") == "arxiv:math/0309136"
    assert arxiv_key("nonsense") is None
    assert doi_key("https://doi.org/10.1109/TNN.2008.2005605") == "doi:10.1109/tnn.2008.2005605"
    assert doi_key("10.48550/arXiv.1609.02907") == "arxiv:1609.02907"
    assert doi_key("nonsense") is None


def test_title_key():
    key = title_key("Graph  Networks: A Réview", ["Thomas N. Kipf", "Max Welling"])
    assert key == title_key("graph networks - a review", ["T. Kipf"])
    assert key == title_key("Graph Networks: A Review", ["Kipf, Thomas"])
    assert key != title_key("Graph Networks: A Review", ["Max Welling"])
    assert title_key("", ["T. Kipf"]) is None
    assert title_key("Graph Networks", []) is None


def test_title_key_keeps_other_scripts():
    assert title_key("图神经网络", ["王伟"]) != title_key("深度学习", ["王伟"])


def test_combine():
    early, late = datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 2, 1, tzinfo=UTC)
    kept = SourceItem(
        source="arxiv",
        kind="paper",
        title="Kept",
        url="https://arxiv.org/abs/1609.02907",
        ids=["arxiv:1609.02907"],
        metrics={"citations": 9},
        extra={"pages": ["https://a.org/1"], "found_by": ["arXiv"]},
        fetched_at=late,
    )
    new = SourceItem(
        source="openalex",
        kind="paper",
        title="New",
        url="https://doi.org/10.1/x",
        text="Abstract",
        authors=["T. Kipf"],
        published=early,
        license="cc-by",
        ids=["doi:10.1/x", "arxiv:1609.02907"],
        metrics={"citations": 5, "other": 1},
        extra={"pages": ["https://a.org/1", "https://b.org/2"], "found_by": ["OpenAlex"]},
        fetched_at=early,
    )
    result = combine(kept, new)
    assert (result.source, result.title, result.url, result.id) == ("arxiv", "Kept", kept.url, kept.id)
    assert (result.text, result.authors, result.published) == ("Abstract", ["T. Kipf"], early)
    assert result.license == "cc-by"
    assert result.ids == ["arxiv:1609.02907", "doi:10.1/x"]
    assert result.metrics == {"citations": 9, "other": 1}
    assert result.extra == {
        "pages": ["https://a.org/1", "https://b.org/2"],
        "found_by": ["arXiv", "OpenAlex"],
    }
    assert result.fetched_at == late
    assert combine(result, new.model_copy(update={"text": "Other"})).text == "Abstract"


@pytest.mark.parametrize("other", ["T. Kipf", "Kipf, Thomas", "Kipf, T. N.", "Kipf", "THOMAS KIPF"])
def test_same_first_author(other):
    assert same_first_author(["Thomas N. Kipf"], [other])
    assert same_first_author([other], ["Thomas N. Kipf"])


@pytest.mark.parametrize("other", ["Yu Zhang", "Wen Zhang", "Y. Zhang", "Wei Li"])
def test_different_first_author(other):
    assert not same_first_author(["Wei Zhang"], [other])
    assert not same_first_author([other], ["Wei Zhang"])
