import pytest
from pydantic import ValidationError

from relearn.models import SourceItem


def item(url, **changes):
    return SourceItem(source="test", kind="article", title="A title", url=url, **changes)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/page/",
        "https://EXAMPLE.com/page",
        "https://example.com:443/page#part",
        "https://example.com/page?utm_source=x",
    ],
)
def test_same_page_has_same_id(url):
    assert item(url).id == item("https://example.com/page").id


@pytest.mark.parametrize(
    "url",
    ["https://example.com/Page", "https://example.com/page?id=2", "https://example.com:8080/page"],
)
def test_different_page_has_different_id(url):
    assert item(url).id != item("https://example.com/page").id


@pytest.mark.parametrize("url", ["", "example.com", "file:///etc/passwd", "javascript:alert(1)"])
def test_url_must_be_a_web_address(url):
    with pytest.raises(ValidationError):
        item(url)


def test_json_round_trip():
    original = item("https://example.com/page", metrics={"stars": 3}, extra={"a": [1]})
    copy = SourceItem.model_validate_json(original.model_dump_json())
    assert copy == original
    assert copy.id == original.id
