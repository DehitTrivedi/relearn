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
    if not match:
        return None
    # arXiv treats math.GT/0309136 and math/0309136 as one paper.
    return "arxiv:" + re.sub(r"^([a-z-]+)\.[a-z]{2}/", r"\1/", match[1].lower())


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
    """Give the same text for one title and first author's surname, however they are written.

    Two people can share a surname, so check same_first_author as well.
    """
    words = _words(title)
    surname, _ = _first_author(authors)
    return f"title:{words}|{surname}" if words and surname else None


def same_first_author(one: list[str], two: list[str]) -> bool:
    """Compare surnames, and given names as far as both are written out."""
    surname, given = _first_author(one)
    other_surname, other_given = _first_author(two)
    if surname != other_surname:
        return False
    if not given or not other_given:
        return True
    if len(given) == 1 or len(other_given) == 1:
        return given[0] == other_given[0]
    return given == other_given


def _first_author(authors: list[str]) -> tuple[str, str]:
    """The surname and first given name, from "Thomas N. Kipf" or "Kipf, Thomas N."."""
    before, comma, after = (authors[0] if authors else "").partition(",")
    names, given = _words(before).split(), _words(after).split()
    if not comma:
        given = names[:-1]
    return names[-1] if names else "", given[0] if given else ""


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
