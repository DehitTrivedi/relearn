"""Find papers through the arXiv, Semantic Scholar and OpenAlex APIs.

Only details and abstracts are read. Nothing here downloads a paper.
"""

import re
import time
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime
from itertools import zip_longest
from typing import Any
from urllib.parse import quote
from xml.etree import ElementTree

import httpx

from relearn.models import SourceItem
from relearn.papers import arxiv_key, doi_key

ARXIV_API = "https://export.arxiv.org/api/query"
ARXIV_WAIT = 3.0  # arXiv's terms allow one request every three seconds.
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV = "{http://arxiv.org/schemas/atom}"
SCHOLAR_API = "https://api.semanticscholar.org/graph/v1/paper/search"
SCHOLAR_FIELDS = (
    "title,abstract,url,authors,year,publicationDate,citationCount,externalIds,openAccessPdf"
)
OPENALEX_API = "https://api.openalex.org/works"
OPENALEX_FIELDS = (
    "id,doi,ids,title,authorships,publication_date,cited_by_count,"
    "abstract_inverted_index,primary_location"
)


class PaperSourceError(Exception):
    """A source could not answer. The message is safe to show."""


def make_client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    # Redirects are not followed, so a key is never sent to another site.
    return httpx.Client(headers={"User-Agent": "relearn"}, timeout=30, transport=transport)


class ArxivSource:
    name = "arXiv"

    def __init__(self, client: httpx.Client, sleep: Callable[[float], None] = time.sleep) -> None:
        self._client = client
        self._sleep = sleep
        self._last: float | None = None

    def search(self, topic: str, limit: int) -> list[SourceItem]:
        """Look for the topic as a phrase, then for all of its words if there is no match."""
        phrase = " ".join(topic.replace('"', " ").split())
        words = re.findall(r"\w+", phrase.lower())
        found = self._search(f'all:"{phrase}"', limit)
        if not found and len(words) > 1:
            found = self._search(" AND ".join(f"all:{word}" for word in words), limit)
        return found

    def by_ids(self, ids: list[str]) -> list[SourceItem]:
        """Read papers by arXiv ID, in the order asked. IDs that arXiv does not know are left out."""
        if not ids:
            return []
        params = {"id_list": ",".join(ids), "max_results": len(ids)}
        found = {p.ids[0]: p for p in self._ask(params, "most linked")}
        return [found[key] for key in map(arxiv_key, ids) if key in found]

    def _search(self, query: str, limit: int) -> list[SourceItem]:
        params = {"search_query": query, "max_results": limit, "sortBy": "relevance"}
        return self._ask(params, "arXiv search")

    def _ask(self, params: dict[str, Any], found_by: str) -> list[SourceItem]:
        if self._last is not None:
            wait = ARXIV_WAIT - (time.monotonic() - self._last)
            if wait > 0:
                self._sleep(wait)
        try:
            # No key is sent here, so following a redirect is safe.
            response = _get(self._client, self.name, ARXIV_API, params, follow_redirects=True)
        finally:
            self._last = time.monotonic()
        try:
            feed = ElementTree.fromstring(response.content)
            if feed.tag != f"{ATOM}feed":
                raise ValueError("not a feed")
            papers = [self._read(entry, found_by) for entry in feed.iter(f"{ATOM}entry")]
        except (ElementTree.ParseError, ValueError) as error:
            raise _unreadable(self.name) from error
        return [paper for paper in papers if paper]

    def _read(self, entry: ElementTree.Element, found_by: str) -> SourceItem | None:
        def text(tag: str) -> str:
            return entry.findtext(tag) or ""

        if "/api/errors" in text(f"{ATOM}id"):
            raise PaperSourceError(f"arXiv answered: {_tidy(text(f'{ATOM}summary'))}")
        key = arxiv_key(text(f"{ATOM}id"))
        if not key:
            return None
        return _paper(
            source="arxiv",
            found_by=found_by,
            page=f"https://arxiv.org/abs/{key.removeprefix('arxiv:')}",
            title=text(f"{ATOM}title"),
            abstract=text(f"{ATOM}summary"),
            authors=[a.findtext(f"{ATOM}name") for a in entry.iter(f"{ATOM}author")],
            published=text(f"{ATOM}published"),
            ids=[key, doi_key(text(f"{ARXIV}doi"))],
        )


class SemanticScholarSource:
    name = "Semantic Scholar"
    key_name = "SEMANTIC_SCHOLAR_API_KEY"

    def __init__(self, client: httpx.Client, key: str | None = None) -> None:
        self._client = client
        self._key = key

    def search(self, topic: str, limit: int) -> list[SourceItem]:
        # Its docs say that words with hyphens match nothing.
        query = " ".join(topic.replace("-", " ").split())
        params = {"query": query, "limit": limit, "fields": SCHOLAR_FIELDS}
        headers = {"x-api-key": self._key} if self._key else {}
        response = _get(
            self._client, self.name, SCHOLAR_API, params, headers, self.key_name, bool(self._key)
        )
        return _read_all(self.name, response, "data", self._read)

    def _read(self, paper: dict[str, Any]) -> SourceItem | None:
        ids = paper.get("externalIds") or {}
        year = paper.get("year")
        return _paper(
            source="semantic_scholar",
            found_by="Semantic Scholar search",
            page=paper.get("url") or f"https://www.semanticscholar.org/paper/{paper['paperId']}",
            title=paper.get("title"),
            abstract=paper.get("abstract"),
            authors=[a.get("name") for a in paper.get("authors") or []],
            published=paper.get("publicationDate") or (f"{year:04d}-01-01" if year else None),
            ids=[arxiv_key(ids.get("ArXiv") or ""), doi_key(ids.get("DOI") or "")],
            license=(paper.get("openAccessPdf") or {}).get("license"),
            citations=paper.get("citationCount"),
        )


class OpenAlexSource:
    name = "OpenAlex"
    key_name = "OPENALEX_API_KEY"

    def __init__(self, client: httpx.Client, key: str) -> None:
        self._client = client
        self._key = key

    def search(self, topic: str, limit: int) -> list[SourceItem]:
        # Upper case AND, OR and NOT would be read as commands.
        query = " ".join(topic.replace('"', " ").lower().split())
        params = {"search": query, "per_page": limit, "select": OPENALEX_FIELDS}
        headers = {"Authorization": f"Bearer {self._key}"}
        response = _get(self._client, self.name, OPENALEX_API, params, headers, self.key_name, True)
        return _read_all(self.name, response, "results", self._read)

    def _read(self, work: dict[str, Any]) -> SourceItem | None:
        ids = work.get("ids") or {}
        places = (work.get("abstract_inverted_index") or {}).items()
        words = sorted((place, word) for word, found in places for place in found)
        return _paper(
            source="openalex",
            found_by="OpenAlex search",
            page=work["id"],
            title=work.get("title"),
            abstract=" ".join(word for _, word in words),
            authors=[(a.get("author") or {}).get("display_name") for a in work.get("authorships") or []],
            published=work.get("publication_date"),
            ids=[arxiv_key(ids.get("arxiv") or ""), doi_key(work.get("doi") or "")],
            license=(work.get("primary_location") or {}).get("license"),
            citations=work.get("cited_by_count"),
        )


def find_papers(
    searches: dict[str, Callable[[], list[SourceItem]]],
    failed: Callable[[str, PaperSourceError], None],
) -> Iterator[SourceItem]:
    """Run every search, then take a result from each in turn. A failed search is reported."""
    results = []
    for name, search in searches.items():
        try:
            results.append(search())
        except PaperSourceError as error:
            failed(name, error)
    for row in zip_longest(*results):
        yield from (paper for paper in row if paper)


def _paper(
    *,
    source: str,
    found_by: str,
    page: str,
    title: str | None,
    abstract: str | None,
    authors: Iterable[str | None],
    published: str | None,
    ids: Iterable[str | None],
    license: str | None = None,
    citations: int | None = None,
) -> SourceItem | None:
    title = _tidy(title)
    if not title:
        return None
    known = list(dict.fromkeys(key for key in ids if key))
    return SourceItem(
        source=source,
        kind="paper",
        title=title,
        url=_link(known) or page,
        text=_tidy(abstract),
        authors=[name for name in map(_tidy, authors) if name],
        published=_date(published),
        license=license,
        metrics={} if citations is None else {"citations": citations},
        ids=known,
        extra={"pages": [page], "found_by": [found_by]},
    )


def _link(ids: list[str]) -> str | None:
    """The arXiv page if there is one, else the DOI link."""
    for start, site in (("arxiv:", "https://arxiv.org/abs/"), ("doi:", "https://doi.org/")):
        for key in ids:
            if key.startswith(start):
                # Some DOIs hold # or ?, which would otherwise be cut off.
                return site + quote(key.removeprefix(start), safe="/:;()")
    return None


def _date(value: str | None) -> datetime | None:
    try:
        date = datetime.fromisoformat(value or "")
    except ValueError:
        return None
    return date if date.tzinfo else date.replace(tzinfo=UTC)


def _tidy(text: str | None) -> str:
    # Half of a split character cannot be saved, so it becomes a question mark.
    return " ".join((text or "").encode("utf-8", "replace").decode().split())


def _read_all(
    name: str,
    response: httpx.Response,
    field: str,
    read: Callable[[dict[str, Any]], SourceItem | None],
) -> list[SourceItem]:
    try:
        papers = [read(record) for record in response.json().get(field) or []]
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise _unreadable(name) from error
    return [paper for paper in papers if paper]


def _unreadable(name: str) -> PaperSourceError:
    return PaperSourceError(f"{name} gave an answer that could not be read.")


def _refused(name: str, key_name: str) -> PaperSourceError:
    return PaperSourceError(f"{name} did not accept {key_name}. Check it in .env.")


def _get(
    client: httpx.Client,
    name: str,
    url: str,
    params: dict[str, Any],
    headers: dict[str, str] | None = None,
    key_name: str = "",
    has_key: bool = False,
    follow_redirects: bool = False,
) -> httpx.Response:
    try:
        response = client.get(url, params=params, headers=headers, follow_redirects=follow_redirects)
    except httpx.HTTPError as error:
        raise PaperSourceError(f"Could not reach {name} ({type(error).__name__}).") from error
    except UnicodeEncodeError:
        # The key holds a character that no key has, such as a curly quote.
        raise _refused(name, key_name) from None
    status = response.status_code
    if status == 200:
        return response
    if status in (401, 403) and has_key:
        raise _refused(name, key_name)
    if status == 429:
        tip = f" Set {key_name} in .env to get your own limit." if key_name and not has_key else ""
        raise PaperSourceError(f"{name} limit reached. Try again later.{tip}")
    raise PaperSourceError(f"{name} answered with status {status}.")
