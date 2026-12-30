import json
from datetime import UTC, datetime

import httpx
import pytest
from conftest import scraped

from relearn.models import SourceItem
from relearn.sources.web import (
    ExaSource,
    FirecrawlReader,
    PageError,
    WebError,
    can_read,
    exact_link,
    make_client,
)

KEY = "secret-key"
LINK = "https://Example.com/Guide/?utm_source=x#part-2"


class Fake:
    """Gives one answer and records what was asked."""

    def __init__(self, answer):
        self.answer = answer
        self.requests = []
        self.client = make_client(httpx.MockTransport(self.handle))

    def handle(self, request):
        self.requests.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def found(*results, **more):
    return httpx.Response(200, json={"results": list(results)} | more)


def page(link=LINK, **changes):
    fields = {"source": "exa", "kind": "page", "title": "Guide", "url": link}
    return SourceItem(**fields | {"extra": {"pages": [link]}} | changes)


def test_search():
    result = {
        "url": LINK,
        "title": "A \n guide",
        "author": "Ann",
        "publishedDate": "2026-01-02T03:04:05.000Z",
        "highlights": ["First\nbit.", "Second bit."],
    }
    fake = Fake(found(result, costDollars={"total": 0.007}))
    exa = ExaSource(fake.client, KEY)
    [item] = exa.search("graph  networks", 5)

    [request] = fake.requests
    assert (request.method, str(request.url)) == ("POST", "https://api.exa.ai/search")
    assert request.headers["x-api-key"] == KEY
    body = json.loads(request.content)
    assert "github.com" in body.pop("excludeDomains")
    assert body == {
        "query": "graph networks",
        "type": "auto",
        "numResults": 5,
        "contents": {"highlights": True},
    }

    assert (item.source, item.kind, item.title) == ("exa", "page", "A guide")
    assert (item.summary, item.text, item.authors) == ("First bit. Second bit.", "", ["Ann"])
    assert item.published == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert item.url == "https://example.com/Guide"
    assert item.extra == {"pages": [LINK], "found_by": ["Exa search"]}
    assert exact_link(item) == LINK
    assert exa.cost == 0.007


def test_search_with_few_details_or_a_bad_result():
    good = {"url": "https://example.com/a", "title": None}
    fake = Fake(found({"url": "ftp://x"}, {"title": "No link"}, "odd", good))
    exa = ExaSource(fake.client, KEY)
    [item] = exa.search("graphs", 5)
    assert (item.title, item.authors, item.published) == ("https://example.com/a", [], None)
    assert exa.cost is None


def test_long_extract_is_cut():
    fake = Fake(found({"url": "https://example.com/a", "title": "A", "highlights": ["word " * 200]}))
    [item] = ExaSource(fake.client, KEY).search("graphs", 5)
    assert len(item.summary) <= 303
    assert item.summary.endswith("word...")


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (httpx.Response(401, text=KEY), "did not accept EXA_API_KEY"),
        (httpx.Response(402, text=KEY), "out of credit"),
        (httpx.Response(429), "limit reached"),
        (httpx.Response(500, text=KEY), "status 500"),
        (httpx.Response(302, headers={"location": "https://evil.example"}), "status 302"),
        (httpx.Response(200, text="<html>"), "could not be read"),
        (httpx.Response(200, json=[]), "could not be read"),
        (httpx.Response(200, json={}), "could not be read"),
        (httpx.ConnectError(KEY), "Could not reach Exa"),
        (httpx.ReadTimeout(KEY), "Could not reach Exa"),
    ],
)
def test_search_errors(answer, message):
    fake = Fake(answer)
    with pytest.raises(WebError, match=message) as caught:
        ExaSource(fake.client, KEY).search("graphs", 5)
    assert KEY not in str(caught.value)
    assert len(fake.requests) == 1


def test_key_that_cannot_go_in_a_header_is_not_sent():
    fake = Fake(found())
    with pytest.raises(WebError, match="did not accept EXA_API_KEY") as caught:
        ExaSource(fake.client, "bad\u201dkey").search("graphs", 5)
    with pytest.raises(WebError, match="did not accept FIRECRAWL_API_KEY"):
        FirecrawlReader(fake.client, "bad\nkey").read(page())
    assert "bad" not in str(caught.value)
    assert fake.requests == []


def test_read():
    text = "# Hello\n\nSee [a paper](https://arxiv.org/abs/1609.02907).\n"
    fake = Fake(scraped(text, url=LINK))
    reader = FirecrawlReader(fake.client, KEY)
    item = page(summary="Extract")
    read = reader.read(item)

    [request] = fake.requests
    assert (request.method, str(request.url)) == ("POST", "https://api.firecrawl.dev/v2/scrape")
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert json.loads(request.content) == {
        "url": LINK,
        "formats": ["markdown"],
        "onlyMainContent": True,
        "timeout": 60000,
        "parsers": [{"type": "pdf", "mode": "fast", "maxPages": 1}],
    }
    assert read.text == text.strip()
    assert [link.url for link in read.links] == ["https://arxiv.org/abs/1609.02907"]
    assert (read.id, read.url, read.summary) == (item.id, item.url, "Extract")
    assert read.extra["pages"] == [LINK]
    assert read.extra["read_at"]
    assert "final_url" not in read.extra
    assert not can_read(read)
    assert reader.credits == 1


def test_moved_page_keeps_both_links():
    fake = Fake(scraped(url="https://new.example/guide"))
    read = FirecrawlReader(fake.client, KEY).read(page())
    assert exact_link(read) == LINK
    assert read.extra["final_url"] == "https://new.example/guide"


def test_unexpected_pdf_is_marked_as_partial():
    fake = Fake(scraped(numPages=1, totalPages=30, contentType="application/pdf"))
    reader = FirecrawlReader(fake.client, KEY)
    assert reader.read(page()).extra["first_page_only"] is True
    assert reader.credits == 2


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (scraped("Not found", 404), "gone (status 404)"),
        (scraped("Gone", 410), "gone (status 410)"),
        (scraped(" \n"), "no text"),
        (scraped(None), "no text"),
    ],
)
def test_page_that_can_never_be_read(answer, reason):
    reader = FirecrawlReader(Fake(answer).client, KEY)
    read = reader.read(page())
    assert reason in read.extra["unreadable"]
    assert read.text == ""
    assert exact_link(read) == LINK
    assert not can_read(read)
    assert reader.credits == 1


@pytest.mark.parametrize(
    ("answer", "message", "credits"),
    [
        (scraped("Blocked", 403), "page answered with status 403", 0),
        (scraped("Slow down", 429), "page answered with status 429", 0),
        (scraped("Broken", 500), "page answered with status 500", 1),
        (httpx.Response(408, text=KEY), "took too long", 0),
        (httpx.Response(500, text=KEY), "Firecrawl answered with status 500", 0),
        (httpx.ReadTimeout(KEY), "Lost contact with Firecrawl", 0),
        (httpx.Response(200, text="<html>"), "could not be read", 0),
        (httpx.Response(200, json={"success": True, "data": None}), "could not be read", 0),
        (httpx.Response(200, json={"success": False, "error": KEY}), "could not be read", 0),
    ],
)
def test_one_page_failing(answer, message, credits):
    fake = Fake(answer)
    reader = FirecrawlReader(fake.client, KEY)
    with pytest.raises(PageError, match=message) as caught:
        reader.read(page())
    assert KEY not in str(caught.value)
    assert reader.credits == credits
    assert len(fake.requests) == 1


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (httpx.Response(401), "did not accept FIRECRAWL_API_KEY"),
        (httpx.Response(402), "out of credit"),
        (httpx.Response(429), "limit reached"),
        (httpx.ConnectError(KEY), "Could not reach Firecrawl"),
    ],
)
def test_errors_that_stop_reading(answer, message):
    with pytest.raises(WebError, match=message) as caught:
        FirecrawlReader(Fake(answer).client, KEY).read(page())
    assert not isinstance(caught.value, PageError)
    assert KEY not in str(caught.value)


def test_can_read():
    assert can_read(page())
    assert not can_read(page("https://example.com/paper.PDF?x=1"))
    assert not can_read(page(kind="repo"))
    assert not can_read(page(text="Body"))


def test_broken_characters_can_be_saved():
    answer = httpx.Response(
        200,
        content=rb'{"success": true, "data": {"markdown": "a \ud800 b", "metadata": {"statusCode": 200}}}',
    )
    read = FirecrawlReader(Fake(answer).client, KEY).read(page())
    assert read.text == "a ? b"
    read.model_dump_json()


def test_odd_details_do_not_lose_the_link():
    odd = {"url": LINK, "title": 5, "author": ["Ann"], "publishedDate": 2026, "highlights": [None, "Yes"]}
    exa = ExaSource(Fake(found(odd, {"title": "No link"})).client, KEY)
    [item] = exa.search("graphs", 5)
    assert (item.title, item.authors, item.published, item.summary) == (LINK, [], None, "Yes")
    assert exa.left_out == 1


def test_moved_page_that_is_gone_keeps_both_links():
    moved = "https://new.example/x"
    read = FirecrawlReader(Fake(scraped("", 404, url=moved)).client, KEY).read(page())
    assert (exact_link(read), read.extra["final_url"]) == (LINK, moved)
    with pytest.raises(PageError) as caught:
        FirecrawlReader(Fake(scraped("", 500, url=moved)).client, KEY).read(page())
    assert caught.value.final_url == moved


def test_status_that_is_not_a_number_is_not_trusted():
    with pytest.raises(PageError, match="could not be read"):
        FirecrawlReader(Fake(scraped("Not found", "404")).client, KEY).read(page())


def test_markdown_backslashes_do_not_cut_links_short():
    link = "https://www.youtube.com/watch?v=ab_cdefghij"
    text = f"[{link.replace('_', chr(92) + '_')}]({link})"
    read = FirecrawlReader(Fake(scraped(text)).client, KEY).read(page())
    assert [found.url for found in read.links] == [link]
    assert read.text == text


def test_exa_copies_of_papers_are_left_out():
    copy = {"url": "https://exa.ai/library/publication/n0nv", "title": "Copy"}
    fake = Fake(found(copy, {"url": "https://exa.ai/blog", "title": "Blog"}))
    exa = ExaSource(fake.client, KEY)
    assert [item.title for item in exa.search("graphs", 5)] == ["Blog"]
    assert exa.left_out == 1
    assert "exa.ai/library" in json.loads(fake.requests[0].content)["excludeDomains"]
