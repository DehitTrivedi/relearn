"""Find web pages with Exa, and turn them into text with Firecrawl.

Both cost money. Each call sends one request, and nothing here tries again.
"""

import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from relearn.links import extract_links
from relearn.models import SourceItem

EXA_API = "https://api.exa.ai/search"
FIRECRAWL_API = "https://api.firecrawl.dev/v2/scrape"
PAGE_TIMEOUT = 60  # Seconds that Firecrawl may spend on one page.
EXTRACT_LENGTH = 300
# These sites have sources of their own.
OTHER_SOURCES = [
    "github.com",
    "youtube.com",
    "youtu.be",
    "arxiv.org",
    "doi.org",
    "semanticscholar.org",
    "openalex.org",
]
EXA_COPIES = "exa.ai/library"  # Exa's own pages about papers, which are not the original.
GONE = (404, 410)
NOT_CHARGED = (401, 403, 429)  # Firecrawl does not charge when the page answers with these.


class WebError(Exception):
    """A service could not answer. The message is safe to show."""


class PageError(WebError):
    """Only this page failed, so other pages can still be read."""

    def __init__(self, message: str, final_url: str | None = None) -> None:
        super().__init__(message)
        self.final_url = final_url
        """Where the page had moved to, if it did."""


def make_client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    # Redirects are not followed, so a key is never sent to another site.
    # Firecrawl gives up on a page before this timeout does.
    return httpx.Client(
        headers={"User-Agent": "relearn"},
        timeout=PAGE_TIMEOUT + 30,
        follow_redirects=False,
        transport=transport,
    )


def exact_link(item: SourceItem) -> str:
    """The link as the source gave it. `url` is tidied, so it may not open the same page."""
    return (item.extra.get("pages") or [item.url])[0]


def can_read(item: SourceItem) -> bool:
    """Whether a saved item is a web page that still needs its text."""
    return (
        item.kind == "page"
        and not item.text
        and not item.extra.get("unreadable")
        and not urlsplit(item.url).path.lower().endswith(".pdf")
    )


class ExaSource:
    name = "Exa"
    key_name = "EXA_API_KEY"

    def __init__(self, client: httpx.Client, key: str) -> None:
        self._client = client
        self._key = key
        self.cost: float | None = None
        """Dollars for the last search, if Exa said."""
        self.left_out = 0
        """Results of the last search that had no link to an original page."""

    def search(self, topic: str, limit: int) -> list[SourceItem]:
        body = {
            "query": " ".join(topic.split()),
            "type": "auto",
            "numResults": limit,
            "contents": {"highlights": True},
            "excludeDomains": [*OTHER_SOURCES, EXA_COPIES],
        }
        _check_key(self.name, self.key_name, self._key)
        try:
            response = self._client.post(EXA_API, json=body, headers={"x-api-key": self._key})
        except httpx.HTTPError as error:
            raise _unreachable(self.name, error) from error
        _check_status(self.name, self.key_name, response.status_code)
        if response.status_code != 200:
            raise WebError(f"{self.name} answered with status {response.status_code}.")
        data = _json(response)
        results = data.get("results")
        if not isinstance(results, list):
            raise WebError(f"{self.name} gave an answer that could not be read.")
        cost = data.get("costDollars")
        total = cost.get("total") if isinstance(cost, dict) else None
        self.cost = total if isinstance(total, int | float) else None
        # The search is already paid for, so a bad result is left out and the rest are kept.
        items = [item for item in map(self._read, results) if item]
        self.left_out = len(results) - len(items)
        return items

    def _read(self, result: Any) -> SourceItem | None:
        try:
            link = result["url"].strip()
            if re.match(rf"https?://(www\.)?{re.escape(EXA_COPIES)}(/|$)", link, re.IGNORECASE):
                return None
            highlights = result.get("highlights")
            parts = map(_tidy, highlights if isinstance(highlights, list) else [])
            return SourceItem(
                source="exa",
                kind="page",
                title=_tidy(result.get("title")) or link,
                url=link,
                summary=_shorten(" ".join(part for part in parts if part)),
                authors=[author] if (author := _tidy(result.get("author"))) else [],
                published=_date(result.get("publishedDate")),
                extra={"pages": [link], "found_by": ["Exa search"]},
            )
        except (AttributeError, KeyError, TypeError, ValueError):
            return None


class FirecrawlReader:
    name = "Firecrawl"
    key_name = "FIRECRAWL_API_KEY"

    def __init__(self, client: httpx.Client, key: str) -> None:
        self._client = client
        self._key = key
        self.credits = 0
        """Credits these reads should have used. Firecrawl does not say."""

    def read(self, item: SourceItem) -> SourceItem:
        """Return the item with its text, or with the reason it can never be read."""
        link = exact_link(item)
        data = self._scrape(link)
        page = data.get("metadata")
        page = page if isinstance(page, dict) else {}
        is_pdf = bool(page.get("numPages"))
        status = page.get("statusCode")
        if status not in NOT_CHARGED:
            self.credits += 2 if is_pdf else 1
        final = page.get("url")
        moved = _savable(final) if isinstance(final, str) and final and final != link else None
        notes: dict[str, Any] = {"final_url": moved} if moved else {}

        # Firecrawl reports success even when the page itself failed.
        if status in GONE:
            return _add(item, unreadable=f"the page is gone (status {status})", **notes)
        if status is not None and not isinstance(status, int):
            raise PageError("Firecrawl gave an answer that could not be read.", moved)
        if status is not None and status != 304 and not 200 <= status < 300:
            raise PageError(f"The page answered with status {status}.", moved)
        markdown = data.get("markdown")
        text = _savable(markdown).strip() if isinstance(markdown, str) else ""
        if not text:
            return _add(item, unreadable="the page has no text", **notes)

        notes["read_at"] = datetime.now(UTC).isoformat()
        if is_pdf and page.get("totalPages") != 1:
            notes["first_page_only"] = True
        # Markdown may put a backslash before a mark such as _, which would cut a link short.
        links = extract_links(re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", text))
        return _add(item, **notes).model_copy(update={"text": text, "links": links})

    def _scrape(self, link: str) -> dict[str, Any]:
        _check_key(self.name, self.key_name, self._key)
        body = {
            "url": link,
            "formats": ["markdown"],
            "onlyMainContent": True,
            "timeout": PAGE_TIMEOUT * 1000,
            # Each PDF page costs a credit, so a link that turns out to be a PDF is cut short.
            "parsers": [{"type": "pdf", "mode": "fast", "maxPages": 1}],
        }
        try:
            response = self._client.post(
                FIRECRAWL_API, json=body, headers={"Authorization": f"Bearer {self._key}"}
            )
        except (httpx.ConnectError, httpx.ConnectTimeout) as error:
            raise _unreachable(self.name, error) from error
        except httpx.HTTPError as error:
            raise PageError(f"Lost contact with Firecrawl ({type(error).__name__}).") from error
        _check_status(self.name, self.key_name, response.status_code)
        if response.status_code == 408:
            raise PageError("The page took too long to load.")
        if response.status_code != 200:
            raise PageError(f"Firecrawl answered with status {response.status_code}.")
        answer = _json(response)
        data = answer.get("data")
        if not answer.get("success") or not isinstance(data, dict):
            raise PageError("Firecrawl gave an answer that could not be read.")
        return data


def _add(item: SourceItem, **notes: Any) -> SourceItem:
    return item.model_copy(update={"extra": item.extra | notes})


def _check_key(name: str, key_name: str, key: str) -> None:
    # A key that cannot go in a header would show up in the error that httpx raises.
    if not re.fullmatch(r"[!-~]+", key):
        raise _refused(name, key_name)


def _check_status(name: str, key_name: str, status: int) -> None:
    if status == 401:
        raise _refused(name, key_name)
    if status == 402:
        raise WebError(f"{name} is out of credit. Check your account there.")
    if status == 429:
        raise WebError(f"{name} limit reached. Try again later.")


def _refused(name: str, key_name: str) -> WebError:
    return WebError(f"{name} did not accept {key_name}. Check it in .env.")


def _unreachable(name: str, error: Exception) -> WebError:
    return WebError(f"Could not reach {name} ({type(error).__name__}).")


def _json(response: httpx.Response) -> dict[str, Any]:
    """The answer, or nothing if it is not a JSON object."""
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _date(value: Any) -> datetime | None:
    try:
        date = datetime.fromisoformat(value if isinstance(value, str) else "")
    except ValueError:
        return None
    return date if date.tzinfo else date.replace(tzinfo=UTC)


def _savable(text: str) -> str:
    # Half of a split character cannot be saved, so it becomes a question mark.
    return text.encode("utf-8", "replace").decode()


def _tidy(text: Any) -> str:
    """Tidy the text, or give nothing if it is missing or not text."""
    return " ".join(_savable(text).split()) if isinstance(text, str) else ""


def _shorten(text: str) -> str:
    if len(text) <= EXTRACT_LENGTH:
        return text
    return text[:EXTRACT_LENGTH].rsplit(" ", 1)[0] + "..."
