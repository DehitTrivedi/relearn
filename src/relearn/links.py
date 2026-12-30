"""Find links to papers, videos and courses in fetched text.

Links are only ever read out of the text. Nothing here opens them.
"""

import html
import re
from urllib.parse import parse_qs, urlsplit

from relearn.models import Link

URL = re.compile(r"https?://[^\s<>\"'`\\|\[\](){}]+", re.IGNORECASE)
ARXIV = re.compile(
    r"^/(?:abs|pdf|html)/(\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})(?:v\d+)?(?:\.pdf)?/?$",
    re.IGNORECASE,
)
COURSERA_SECTIONS = {"learn", "specializations", "professional-certificates", "projects", "degrees"}
YOUTUBE_CHANNELS = {"c", "channel", "user"}


def extract_links(text: str) -> list[Link]:
    """Return known links in the order they appear, each one once."""
    found: dict[str, Link] = {}
    for match in URL.finditer(html.unescape(text)):
        link = classify(match.group().rstrip(".,;:!?*_~"))
        if link:
            found.setdefault(link.url, link)
    return list(found.values())


def classify(url: str) -> Link | None:
    """Return a tidy link if the URL is from a site we collect, or None."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").removeprefix("www.")
    except ValueError:
        return None
    path = parts.path
    query = parse_qs(parts.query)
    segments = [s for s in path.split("/") if s]

    if host in ("arxiv.org", "export.arxiv.org"):
        match = ARXIV.match(path)
        return Link(kind="arxiv", url=f"https://arxiv.org/abs/{match[1]}") if match else None

    if host == "openreview.net":
        if path in ("/forum", "/pdf") and "id" in query:
            return Link(kind="openreview", url=f"https://openreview.net/forum?id={query['id'][0]}")
        return None

    if host in ("youtube.com", "m.youtube.com", "youtu.be", "youtube-nocookie.com"):
        clean = _youtube(host, segments, query)
        return Link(kind="youtube", url=clean) if clean else None

    if host == "ocw.mit.edu" and segments:
        return Link(kind="mit_ocw", url=f"https://ocw.mit.edu/{'/'.join(segments)}")

    if host == "coursera.org" and len(segments) >= 2 and segments[0] in COURSERA_SECTIONS:
        return Link(kind="coursera", url=f"https://www.coursera.org/{segments[0]}/{segments[1]}")

    return None


def _youtube(host: str, segments: list[str], query: dict[str, list[str]]) -> str | None:
    base = "https://www.youtube.com"
    if not segments:
        return None
    first = segments[0]
    second = segments[1] if len(segments) > 1 else None

    if host == "youtu.be":
        return f"{base}/watch?v={first}"
    if first == "watch" and "v" in query:
        return f"{base}/watch?v={query['v'][0]}"
    if (first == "playlist" or second == "videoseries") and "list" in query:
        return f"{base}/playlist?list={query['list'][0]}"
    if first in ("embed", "shorts", "live", "v") and second and second != "videoseries":
        return f"{base}/watch?v={second}"
    if first.startswith("@"):
        return f"{base}/{first}"
    if first in YOUTUBE_CHANNELS and second:
        return f"{base}/{first}/{second}"
    return None
