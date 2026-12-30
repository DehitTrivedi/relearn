"""Find videos through the official YouTube Data API.

Only details are read. Nothing here downloads a video or its captions.
"""

import re
from typing import Any

import httpx

from relearn.links import extract_links
from relearn.models import SourceItem

API = "https://www.googleapis.com/youtube/v3"
MAX_IDS = 50  # The most videos that one details request may name.
SUMMARY_LENGTH = 300
LENGTH = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?")
KEY_NAME = "YOUTUBE_API_KEY"


class YouTubeError(Exception):
    """YouTube could not answer. The message is safe to show."""


def make_client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    # Redirects are not followed, so a key is never sent to another site.
    return httpx.Client(headers={"User-Agent": "relearn"}, timeout=30, transport=transport)


def is_bad_key(response: httpx.Response) -> bool:
    """Whether Google refused the key. It often says so with status 400."""
    if response.status_code == 401:
        return True
    text = response.text
    signs = ("keyInvalid", "API_KEY_INVALID", "API key not valid")
    return response.status_code in (400, 403) and any(sign in text for sign in signs)


class YouTubeSource:
    def __init__(self, client: httpx.Client, key: str) -> None:
        self._client = client
        self._key = key

    def search(self, topic: str, limit: int) -> list[SourceItem]:
        """Find videos, in YouTube's order. Uses one of the day's 100 searches."""
        query = " ".join(topic.split())
        found = self._get("search", {"part": "id", "type": "video", "q": query, "maxResults": limit})
        ids = [i["id"].get("videoId") for i in found if isinstance(i.get("id"), dict)]
        return self.details([i for i in ids if i])

    def details(self, ids: list[str]) -> list[SourceItem]:
        """Read videos by ID, in the order asked. Videos that are gone are left out."""
        found: dict[str, SourceItem] = {}
        for start in range(0, len(ids), MAX_IDS):
            params = {
                "part": "snippet,contentDetails,statistics,status",
                "id": ",".join(ids[start : start + MAX_IDS]),
                "maxResults": MAX_IDS,
            }
            for video in self._get("videos", params):
                if item := _read(video):
                    found[item.extra["video_id"]] = item
        return [found[i] for i in dict.fromkeys(ids) if i in found]

    def _get(self, path: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        # A key that cannot go in a header would show up in the error that httpx raises.
        if not re.fullmatch(r"[!-~]+", self._key):
            raise _refused()
        try:
            response = self._client.get(
                f"{API}/{path}", params=params, headers={"X-Goog-Api-Key": self._key}
            )
        except httpx.HTTPError as error:
            raise YouTubeError(f"Could not reach YouTube ({type(error).__name__}).") from error
        status = response.status_code
        if is_bad_key(response):
            raise _refused()
        if status == 429 or (status == 403 and re.search("quota|rateLimit", response.text, re.I)):
            raise YouTubeError(
                "YouTube's limit reached. Daily limits start again at midnight Pacific time."
            )
        if status == 403:
            raise YouTubeError(
                "YouTube refused this request (status 403). "
                "Check that YouTube Data API v3 is turned on for your key's Google project."
            )
        if status != 200:
            raise YouTubeError(f"YouTube answered with status {status}.")
        try:
            items = response.json().get("items") or []
            return [item for item in items if isinstance(item, dict)]
        except (AttributeError, TypeError, ValueError) as error:
            raise YouTubeError("YouTube gave an answer that could not be read.") from error


def gone(item: SourceItem) -> SourceItem:
    """What is left of a video that YouTube no longer has: only its link."""
    return SourceItem(
        source=item.source,
        kind=item.kind,
        title="YouTube video",
        url=item.url,
        extra={
            "pages": item.extra["pages"],
            "video_id": item.extra["video_id"],
            "unavailable": True,
        },
    )


def _read(video: dict[str, Any]) -> SourceItem | None:
    try:
        video_id, snippet = video["id"], video["snippet"]
        link = f"https://www.youtube.com/watch?v={video_id}"
        description = _savable(snippet.get("description") or "").strip()
        views = (video.get("statistics") or {}).get("viewCount")
        is_open = (video.get("status") or {}).get("license") == "creativeCommon"
        return SourceItem(
            source="youtube",
            kind="video",
            title=_tidy(snippet["title"]),
            url=link,
            summary=_shorten(_tidy(description)),
            authors=[name] if (name := _tidy(snippet.get("channelTitle"))) else [],
            published=snippet.get("publishedAt"),
            license="Creative Commons" if is_open else None,
            metrics={} if views is None else {"views": int(views)},
            links=extract_links(description),
            extra={
                "pages": [link],
                "found_by": ["YouTube search"],
                "video_id": video_id,
                "seconds": _seconds((video.get("contentDetails") or {}).get("duration")),
                "is_live": snippet.get("liveBroadcastContent", "none") != "none",
                "description": description,
            },
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def _seconds(length: str | None) -> int:
    """Read a length such as PT1H2M3S. A live video has none, so it gives 0."""
    match = LENGTH.fullmatch(length or "")
    if not match:
        return 0
    days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return ((days * 24 + hours) * 60 + minutes) * 60 + seconds


def _refused() -> YouTubeError:
    return YouTubeError(f"YouTube did not accept {KEY_NAME}. Check it in .env.")


def _savable(text: str) -> str:
    # Half of a split character cannot be saved, so it becomes a question mark.
    return text.encode("utf-8", "replace").decode()


def _tidy(text: str | None) -> str:
    return " ".join(_savable(text or "").split())


def _shorten(text: str) -> str:
    if len(text) <= SUMMARY_LENGTH:
        return text
    return text[:SUMMARY_LENGTH].rsplit(" ", 1)[0] + "..."
