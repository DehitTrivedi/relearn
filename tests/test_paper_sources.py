from datetime import UTC, datetime

import httpx
import pytest
from conftest import arxiv_entry, arxiv_feed

from relearn.sources.papers import (
    ArxivSource,
    OpenAlexSource,
    PaperSourceError,
    SemanticScholarSource,
)

KEY = "secret-key"


class Fake:
    """Gives the answers in order and records what was asked."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []
        self.client = httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, request):
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def arxiv_source(fake, sleep=lambda seconds: None):
    return ArxivSource(fake.client, sleep=sleep)


def json(data):
    return httpx.Response(200, json=data)


def test_arxiv_search():
    more = (
        "<summary>We study\n  graphs.</summary>"
        "<author><name>Thomas N. Kipf</name></author><author><name>Max Welling</name></author>"
        "<arxiv:doi>10.1000/ABC</arxiv:doi>"
    )
    fake = Fake(arxiv_feed(arxiv_entry("1609.02907", "Graph\n  Networks", more)))
    [paper] = arxiv_source(fake).search('"graph"  networks', 5)

    url = fake.requests[0].url
    assert str(url).startswith("https://export.arxiv.org/api/query?")
    assert url.params["search_query"] == 'all:"graph networks"'
    assert (url.params["max_results"], url.params["sortBy"]) == ("5", "relevance")

    assert (paper.source, paper.kind, paper.title) == ("arxiv", "paper", "Graph Networks")
    assert paper.url == "https://arxiv.org/abs/1609.02907"
    assert (paper.text, paper.summary) == ("We study graphs.", "")
    assert paper.authors == ["Thomas N. Kipf", "Max Welling"]
    assert paper.published == datetime(2016, 9, 9, 19, 48, 41, tzinfo=UTC)
    assert paper.ids == ["arxiv:1609.02907", "doi:10.1000/abc"]
    assert paper.extra == {
        "pages": ["https://arxiv.org/abs/1609.02907"],
        "found_by": ["arXiv search"],
    }


def test_arxiv_tries_all_words_when_phrase_finds_nothing():
    fake = Fake(arxiv_feed(), arxiv_feed(arxiv_entry("1609.02907")))
    assert len(arxiv_source(fake).search("graph networks", 5)) == 1
    assert fake.requests[1].url.params["search_query"] == "all:graph AND all:networks"


def test_arxiv_does_not_repeat_a_one_word_search():
    fake = Fake(arxiv_feed())
    assert arxiv_source(fake).search("graphs", 5) == []
    assert len(fake.requests) == 1


def test_arxiv_waits_between_requests():
    waits = []
    source = arxiv_source(Fake(arxiv_feed(), arxiv_feed()), waits.append)
    source.by_ids(["1609.02907"])
    assert waits == []
    source.by_ids(["1609.02907"])
    assert len(waits) == 1
    assert 2.5 < waits[0] <= 3


def test_arxiv_by_ids_keeps_asked_order():
    fake = Fake(arxiv_feed(arxiv_entry("1801.00001"), arxiv_entry("1801.00002")))
    papers = arxiv_source(fake).by_ids(["1801.00002", "9999.99999", "1801.00001"])
    params = fake.requests[0].url.params
    assert params["id_list"] == "1801.00002,9999.99999,1801.00001"
    assert params["max_results"] == "3"
    assert [p.ids[0] for p in papers] == ["arxiv:1801.00002", "arxiv:1801.00001"]
    assert papers[0].extra["found_by"] == ["most linked"]


def test_arxiv_by_no_ids_asks_nothing():
    assert arxiv_source(Fake()).by_ids([]) == []


def test_arxiv_error_entry():
    entry = (
        "<entry><id>http://arxiv.org/api/errors#x</id><title>Error</title>"
        "<summary>incorrect id format</summary></entry>"
    )
    with pytest.raises(PaperSourceError, match="incorrect id format"):
        arxiv_source(Fake(arxiv_feed(entry))).by_ids(["x"])


def test_semantic_scholar_search():
    fake = Fake(
        json(
            {
                "data": [
                    {
                        "paperId": "p1",
                        "url": "https://www.semanticscholar.org/paper/p1",
                        "title": "Graph Networks",
                        "abstract": "We study graphs.",
                        "authors": [{"authorId": "1", "name": "Thomas Kipf"}],
                        "publicationDate": "2016-09-09",
                        "year": 2016,
                        "citationCount": 12,
                        "externalIds": {"ArXiv": "1609.02907", "DOI": "10.1000/ABC", "CorpusId": 1},
                        "openAccessPdf": {"url": "", "license": "CCBY"},
                    }
                ]
            }
        )
    )
    [paper] = SemanticScholarSource(fake.client, KEY).search("semi-supervised graphs", 5)

    request = fake.requests[0]
    assert str(request.url).startswith("https://api.semanticscholar.org/graph/v1/paper/search?")
    assert request.url.params["query"] == "semi supervised graphs"
    assert request.url.params["limit"] == "5"
    assert request.headers["x-api-key"] == KEY
    assert KEY not in str(request.url)

    assert (paper.source, paper.kind, paper.title) == ("semantic_scholar", "paper", "Graph Networks")
    assert paper.url == "https://arxiv.org/abs/1609.02907"
    assert paper.text == "We study graphs."
    assert paper.authors == ["Thomas Kipf"]
    assert paper.published == datetime(2016, 9, 9, tzinfo=UTC)
    assert paper.license == "CCBY"
    assert paper.metrics == {"citations": 12}
    assert paper.ids == ["arxiv:1609.02907", "doi:10.1000/abc"]
    assert paper.extra == {
        "pages": ["https://www.semanticscholar.org/paper/p1"],
        "found_by": ["Semantic Scholar search"],
    }


def test_semantic_scholar_year_only():
    data = {"data": [{"paperId": "p1", "title": "T", "year": 1999, "publicationDate": None}]}
    [paper] = SemanticScholarSource(Fake(json(data)).client).search("graphs", 5)
    assert paper.published == datetime(1999, 1, 1, tzinfo=UTC)


def test_openalex_search():
    fake = Fake(
        json(
            {
                "results": [
                    {
                        "id": "https://openalex.org/W1",
                        "doi": "https://doi.org/10.1000/ABC",
                        "ids": {"openalex": "https://openalex.org/W1"},
                        "title": "Graph Networks",
                        "authorships": [{"author": {"display_name": "Thomas Kipf"}}],
                        "publication_date": "2016-09-09",
                        "cited_by_count": 12,
                        "abstract_inverted_index": {"Graphs": [0, 2], "are": [1]},
                        "primary_location": {"license": "cc-by"},
                    }
                ]
            }
        )
    )
    [paper] = OpenAlexSource(fake.client, KEY).search("Graphs AND Trees", 5)

    request = fake.requests[0]
    assert str(request.url).startswith("https://api.openalex.org/works?")
    assert request.url.params["search"] == "graphs and trees"
    assert request.url.params["per_page"] == "5"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert KEY not in str(request.url)

    assert (paper.source, paper.kind, paper.title) == ("openalex", "paper", "Graph Networks")
    assert paper.url == "https://doi.org/10.1000/abc"
    assert paper.text == "Graphs are Graphs"
    assert paper.authors == ["Thomas Kipf"]
    assert paper.published == datetime(2016, 9, 9, tzinfo=UTC)
    assert paper.license == "cc-by"
    assert paper.metrics == {"citations": 12}
    assert paper.ids == ["doi:10.1000/abc"]
    assert paper.extra == {"pages": ["https://openalex.org/W1"], "found_by": ["OpenAlex search"]}


def test_openalex_arxiv_id():
    ids = {"arxiv": "https://arxiv.org/abs/1609.02907"}
    data = {"results": [{"id": "https://openalex.org/W1", "title": "T", "ids": ids}]}
    [paper] = OpenAlexSource(Fake(json(data)).client, KEY).search("graphs", 5)
    assert paper.ids == ["arxiv:1609.02907"]
    assert paper.url == "https://arxiv.org/abs/1609.02907"


def test_missing_details():
    entry = "<entry><id>http://arxiv.org/abs/1609.02907v1</id><title>T</title></entry>"
    scholar = {"data": [{"paperId": "p1", "title": "T"}, {"paperId": "p2", "title": None}]}
    alex = {
        "results": [
            {
                "id": "https://openalex.org/W1",
                "title": "T",
                "doi": None,
                "authorships": [{"author": None}],
                "publication_date": None,
                "abstract_inverted_index": None,
                "primary_location": None,
            },
            {"id": "https://openalex.org/W2", "title": None},
        ]
    }
    found = [
        *arxiv_source(Fake(arxiv_feed(entry))).search("graphs", 5),
        *SemanticScholarSource(Fake(json(scholar)).client).search("graphs", 5),
        *OpenAlexSource(Fake(json(alex)).client, KEY).search("graphs", 5),
    ]
    assert [p.url for p in found] == [
        "https://arxiv.org/abs/1609.02907",
        "https://www.semanticscholar.org/paper/p1",
        "https://openalex.org/W1",
    ]
    for paper in found:
        assert (paper.text, paper.authors, paper.published, paper.metrics) == ("", [], None, {})


SOURCES = {
    "arXiv": arxiv_source,
    "Semantic Scholar": lambda fake: SemanticScholarSource(fake.client, KEY),
    "OpenAlex": lambda fake: OpenAlexSource(fake.client, KEY),
}
FAILURES = {
    "401": httpx.Response(401, text=KEY),
    "429": httpx.Response(429, text=KEY),
    "500": httpx.Response(500, text=KEY),
    "timeout": httpx.ReadTimeout(KEY),
    "unreadable": httpx.Response(200, text="<not json or xml"),
    "wrong shape": httpx.Response(200, json=["surprise"]),
}


@pytest.mark.parametrize("name", SOURCES)
@pytest.mark.parametrize("failure", FAILURES)
def test_failures(name, failure):
    with pytest.raises(PaperSourceError) as caught:
        SOURCES[name](Fake(FAILURES[failure])).search("graphs", 5)
    assert name in str(caught.value)
    assert KEY not in str(caught.value)


def test_rate_limit_without_a_key_names_the_key():
    with pytest.raises(PaperSourceError, match="SEMANTIC_SCHOLAR_API_KEY"):
        SemanticScholarSource(Fake(httpx.Response(429)).client).search("graphs", 5)


def test_refused_key_is_named():
    with pytest.raises(PaperSourceError, match="OPENALEX_API_KEY"):
        OpenAlexSource(Fake(httpx.Response(401)).client, KEY).search("graphs", 5)


def test_doi_link_keeps_special_characters():
    works = [{"id": f"https://openalex.org/W{n}", "title": "T", "doi": f"10.1000/a#{n}"} for n in (1, 2)]
    found = OpenAlexSource(Fake(json({"results": works})).client, KEY).search("graphs", 5)
    assert [p.url for p in found] == ["https://doi.org/10.1000/a%231", "https://doi.org/10.1000/a%232"]


def test_broken_characters_can_be_saved():
    body = b'{"data": [{"paperId": "p1", "title": "T \\ud835", "abstract": "\\ud835 bad"}]}'
    [paper] = SemanticScholarSource(Fake(httpx.Response(200, content=body)).client).search("graphs", 5)
    assert "bad" in paper.model_dump_json()


def test_key_with_curly_quotes_is_refused_clearly():
    with pytest.raises(PaperSourceError, match="did not accept OPENALEX_API_KEY"):
        OpenAlexSource(Fake().client, "“key”").search("graphs", 5)
