"""Tell when two records are the same paper."""

import re
import unicodedata

from relearn.models import SourceItem

ARXIV_ID = re.compile(
    r"^(?:https?://(?:www\.|export\.)?arxiv\.org/(?:abs|pdf|html)/|arxiv:)?"
    r"(\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})(?:v\d+)?(?:\.pdf)?/?$",
    re.IGNORECASE,
)
DOI = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:)?(10\.\d{4,9}/\S+)$", re.IGNORECASE)
ARXIV_DOI = "10.48550/arxiv."


def arxiv_key(value: str) -> str | None:
    """Read an arXiv ID or link, without its version."""
    match = ARXIV_ID.match(value.strip())
    return f"arxiv:{match[1].lower()}" if match else None


def doi_key(value: str) -> str | None:
    """Read a DOI or DOI link. A DOI that arXiv gave out counts as an arXiv ID."""
    match = DOI.match(value.strip())
    if not match:
        return None
    doi = match[1].lower()
    if doi.startswith(ARXIV_DOI):
        return arxiv_key(doi.removeprefix(ARXIV_DOI))
    return f"doi:{doi}"


def title_key(title: str, authors: list[str]) -> str | None:
    """Give the same text for one title and first author, however they are written."""
    words = _words(title)
    first = authors[0] if authors else ""
    names = _words(first.split(",")[0]).split()
    return f"title:{words}|{names[-1]}" if words and names else None


def combine(kept: SourceItem, new: SourceItem) -> SourceItem:
    """Fill in what the kept copy is missing. Its title, URL and source stay."""
    extra = new.extra | kept.extra
    for name in ("pages", "found_by"):
        if name in extra:
            extra[name] = _union(kept.extra.get(name, []), new.extra.get(name, []))
    metrics = dict(kept.metrics)
    for name, value in new.metrics.items():
        metrics[name] = max(value, metrics.get(name, value))
    return kept.model_copy(
        update={
            "summary": kept.summary or new.summary,
            "text": kept.text or new.text,
            "authors": kept.authors or new.authors,
            "published": kept.published or new.published,
            "license": kept.license or new.license,
            "links": kept.links or new.links,
            "ids": _union(kept.ids, new.ids),
            "metrics": metrics,
            "extra": extra,
            "fetched_at": max(kept.fetched_at, new.fetched_at),
        }
    )


def _words(text: str) -> str:
    plain = "".join(
        c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)
    )
    return " ".join(re.findall(r"[^\W_]+", plain.casefold()))


def _union(first: list[str], second: list[str]) -> list[str]:
    return list(dict.fromkeys([*first, *second]))
