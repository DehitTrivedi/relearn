from datetime import UTC, datetime

import httpx
import pytest
from conftest import make_video

from relearn.sources.youtube import YouTubeError, YouTubeSource, gone, make_client

KEY = "secret-key"


class Fake:
    """Gives the answers in order and records what was asked."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []
        self.source = YouTubeSource(make_client(httpx.MockTransport(self.handle)), KEY)

    def handle(self, request):
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def found(*ids):
    return httpx.Response(200, json={"items": [{"id": {"videoId": i}} for i in ids]})


def videos(*items):
    return httpx.Response(200, json={"items": list(items)})


def test_search():
    video = make_video("abc", description="Paper:\nhttps://arxiv.org/abs/1609.02907")
    fake = Fake(found("abc"), videos(video))
    [item] = fake.source.search("graph  networks", 5)

    search, details = fake.requests
    assert str(search.url).startswith("https://www.googleapis.com/youtube/v3/search?")
    assert dict(search.url.params) == {
        "part": "id",
        "type": "video",
        "q": "graph networks",
        "maxResults": "5",
    }
    assert str(details.url).startswith("https://www.googleapis.com/youtube/v3/videos?")
    assert details.url.params["id"] == "abc"
    assert details.url.params["part"] == "snippet,contentDetails,statistics,status"
    for request in fake.requests:
        assert request.headers["x-goog-api-key"] == KEY
        assert KEY not in str(request.url)

    assert (item.source, item.kind, item.title) == ("youtube", "video", "Video abc")
    assert item.url == "https://www.youtube.com/watch?v=abc"
    assert (item.authors, item.license) == (["A channel"], None)
    assert item.published == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert item.metrics == {"views": 1234}
    assert (item.text, item.summary) == ("", "Paper: https://arxiv.org/abs/1609.02907")
    assert [link.kind for link in item.links] == ["arxiv"]
    assert item.extra == {
        "pages": ["https://www.youtube.com/watch?v=abc"],
        "found_by": ["YouTube search"],
        "video_id": "abc",
        "seconds": 754,
        "is_live": False,
        "description": "Paper:\nhttps://arxiv.org/abs/1609.02907",
    }


def test_search_order_is_kept_and_missing_videos_are_left_out():
    fake = Fake(found("a", "b", "c"), videos(make_video("c"), make_video("a"), {"id": "b"}))
    assert [i.extra["video_id"] for i in fake.source.search("graphs", 3)] == ["a", "c"]


def test_search_with_no_results_asks_once():
    fake = Fake(found())
    assert fake.source.search("graphs", 3) == []
    assert len(fake.requests) == 1


def test_hidden_views_and_open_license():
    video = make_video("a", statistics={}, status={"license": "creativeCommon"})
    item = Fake(videos(video)).source.details(["a"])["a"]
    assert (item.metrics, item.license) == ({}, "Creative Commons")


@pytest.mark.parametrize(
    ("length", "seconds"),
    [("PT45S", 45), ("PT1H2M3S", 3723), ("P1DT1S", 86401), ("P0D", 0), ("odd", 0), (None, 0)],
)
def test_length(length, seconds):
    video = make_video("a", contentDetails={"duration": length})
    item = Fake(videos(video)).source.details(["a"])["a"]
    assert item.extra["seconds"] == seconds


def test_unreadable_details_are_not_the_same_as_gone():
    odd = make_video("odd", statistics={"viewCount": "n/a"})
    details = Fake(videos(make_video("a"), odd)).source.details(["a", "odd", "gone"])
    assert list(details) == ["a", "odd"]
    assert details["odd"] is None


def test_search_result_with_an_odd_id_is_left_out():
    fake = Fake(found(5, "a"), videos(make_video("a")))
    assert len(fake.source.search("graphs", 3)) == 1


def test_gone_keeps_only_the_link():
    item = Fake(videos(make_video("a", description="Text"))).source.details(["a"])["a"]
    left = gone(item)
    assert (left.id, left.url) == (item.id, item.url)
    assert (left.title, left.summary, left.authors, left.metrics) == ("YouTube video", "", [], {})
    assert left.published is None
    assert left.extra == {"pages": [item.url], "video_id": "a", "unavailable": True}


def error(status, reason):
    return httpx.Response(status, json={"error": {"message": KEY, "errors": [{"reason": reason}]}})


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (error(400, "keyInvalid"), "did not accept YOUTUBE_API_KEY"),
        (httpx.Response(400, json={"error": {"message": "API key not valid."}}), "did not accept"),
        (error(401, "x"), "did not accept YOUTUBE_API_KEY"),
        (error(403, "quotaExceeded"), "limit reached"),
        (error(403, "rateLimitExceeded"), "limit reached"),
        (error(429, "x"), "limit reached"),
        (error(403, "accessNotConfigured"), "YouTube Data API v3 is turned on"),
        (error(500, "x"), "status 500"),
        (httpx.Response(200, text="<html>"), "could not be read"),
        (httpx.Response(200, json=[]), "could not be read"),
        (httpx.Response(200, json={}), "could not be read"),
        (httpx.Response(200, json={"items": None}), "could not be read"),
        (httpx.ConnectError(KEY), "Could not reach YouTube"),
    ],
)
def test_errors(answer, message):
    with pytest.raises(YouTubeError, match=message) as caught:
        Fake(answer).source.search("graphs", 3)
    assert KEY not in str(caught.value)


def test_key_that_cannot_go_in_a_header_is_not_sent():
    fake = Fake()
    fake.source._key = "bad\u201dkey"
    with pytest.raises(YouTubeError, match="did not accept YOUTUBE_API_KEY"):
        fake.source.search("graphs", 3)
