"""The one record type that every source produces."""

import hashlib
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import BaseModel, Field, computed_field, field_validator

TRACKING_PARAMS = {"fbclid", "gclid", "ref_src"}


def normalise_url(url: str) -> str:
    """Give the same text for URLs that differ only in ways that do not matter."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"not a web address: {url!r}")
    host = parts.hostname
    if parts.port and parts.port != {"http": 80, "https": 443}[scheme]:
        host = f"{host}:{parts.port}"
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key not in TRACKING_PARAMS and not key.startswith("utm_")
    ]
    # Most fragments point inside a page, but on some sites #/ and #! lead to other pages.
    fragment = parts.fragment if parts.fragment.startswith(("/", "!")) else ""
    return urlunsplit((scheme, host, parts.path.rstrip("/"), urlencode(query), fragment))


def url_id(url: str) -> str:
    return hashlib.sha256(normalise_url(url).encode()).hexdigest()[:16]


class Link(BaseModel):
    kind: str
    url: str


class SourceItem(BaseModel):
    source: str
    kind: str
    title: str
    url: str
    summary: str = ""
    text: str = ""
    authors: list[str] = Field(default_factory=list)
    ids: list[str] = Field(default_factory=list)
    published: datetime | None = None
    license: str | None = None
    metrics: dict[str, int | float] = Field(default_factory=dict)
    links: list[Link] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)
    fetched_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("url")
    @classmethod
    def clean_url(cls, value: str) -> str:
        return normalise_url(value)

    @computed_field
    @property
    def id(self) -> str:
        """Always worked out from the URL, so the two can never disagree."""
        return url_id(self.url)
