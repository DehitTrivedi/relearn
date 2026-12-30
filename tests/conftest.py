import json
import socket
from datetime import UTC, datetime

import httpx
import pytest

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """Keep every test away from the network, real keys and real data."""

    def blocked(*args, **kwargs):
        raise AssertionError("a test tried to use the network")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    # Set then delete, so a value loaded from .env in a test is also undone.
    for name in (
        "GITHUB_TOKEN",
        "SEMANTIC_SCHOLAR_API_KEY",
        "OPENALEX_API_KEY",
        "OPENROUTER_API_KEY",
        "EXA_API_KEY",
        "FIRECRAWL_API_KEY",
        "YOUTUBE_API_KEY",
        "GEMINI_API_KEY",
    ):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    # This path does not depend on the current folder, so it is replaced too.
    monkeypatch.setattr("relearn.cli.DEFAULT_MODEL_DB", tmp_path / "data/models.db")


def make_repo(number, name=None, **changes):
    name = name or f"owner/repo-{number}"
    repo = {
        "id": number,
        "full_name": name,
        "html_url": f"https://github.com/{name}",
        "description": f"Repo number {number}",
        "owner": {"login": name.split("/")[0]},
        "stargazers_count": 1000 + number,
        "forks_count": number,
        "created_at": "2024-01-02T03:04:05Z",
        "pushed_at": "2026-05-06T07:08:09Z",
        "default_branch": "main",
        "license": {"spdx_id": "MIT", "name": "MIT License"},
        "topics": ["learning"],
    }
    return repo | changes


class FakeGitHub:
    """Answers like the GitHub API and records what was asked."""

    def __init__(self):
        self.starred, self.recent, self.awesome = [], [], []
        self.readmes = {}
        self.trees = {}
        self.overrides = {}
        self.requests = []

    @property
    def transport(self):
        return httpx.MockTransport(self.handle)

    def handle(self, request):
        self.requests.append(request)
        path = request.url.path
        if path in self.overrides:
            answer = self.overrides[path]
            if isinstance(answer, Exception):
                raise answer
            return answer
        if path == "/search/repositories":
            query = request.url.params["q"]
            if "created:>=" in query:
                items = self.recent
            elif query.startswith("awesome "):
                items = self.awesome
            else:
                items = self.starred
            size = int(request.url.params["per_page"])
            return httpx.Response(200, json={"incomplete_results": False, "items": items[:size]})
        name = "/".join(path.split("/")[2:4])
        if path.endswith("/readme"):
            if name not in self.readmes:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(200, content=self.readmes[name].encode())
        if "/git/trees/" in path:
            tree = self.trees.get(name, {"tree": [], "truncated": False})
            if tree == "empty":
                return httpx.Response(409, json={"message": "Git Repository is empty."})
            return httpx.Response(200, json=tree)
        raise AssertionError(f"unexpected request: {request.url}")


def make_tree(*paths, truncated=False):
    return {"tree": [{"path": p, "type": "blob"} for p in paths], "truncated": truncated}


@pytest.fixture
def github():
    return FakeGitHub()


ATOM = (
    '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">'
    "<title>arXiv Query</title>{}</feed>"
)


def arxiv_entry(number, title="A paper", more=""):
    return (
        f"<entry><id>http://arxiv.org/abs/{number}v2</id><title>{title}</title>"
        f"<published>2016-09-09T19:48:41Z</published>{more}</entry>"
    )


def arxiv_feed(*entries):
    return httpx.Response(200, text=ATOM.format("".join(entries)))


class FakePapers:
    """Answers like the three paper APIs and records what was asked."""

    def __init__(self):
        self.arxiv, self.by_id, self.scholar, self.openalex = [], [], [], []
        self.overrides = {}
        self.requests = []

    @property
    def transport(self):
        return httpx.MockTransport(self.handle)

    def asked(self, host):
        return [r for r in self.requests if r.url.host == host]

    def handle(self, request):
        self.requests.append(request)
        host = request.url.host
        if host in self.overrides:
            return self.overrides[host]
        if host == "export.arxiv.org":
            return arxiv_feed(*(self.by_id if "id_list" in request.url.params else self.arxiv))
        if host == "api.semanticscholar.org":
            return httpx.Response(200, json={"data": self.scholar})
        if host == "api.openalex.org":
            return httpx.Response(200, json={"results": self.openalex})
        raise AssertionError(f"unexpected request: {request.url}")


@pytest.fixture
def papers(monkeypatch):
    monkeypatch.setattr("relearn.sources.papers.ARXIV_WAIT", 0)
    monkeypatch.setenv("OPENALEX_API_KEY", "key")
    return FakePapers()


def completion(text="An answer", cost=0.0004, reason="stop", **more):
    """An answer in the shape that OpenRouter gives."""
    choice = {"message": {"role": "assistant", "content": text}, "finish_reason": reason}
    return httpx.Response(200, json={"choices": [choice], "usage": {"cost": cost}} | more)


class FakeModels:
    """Answers like OpenRouter and records what was asked."""

    def __init__(self):
        self.answer = completion()
        self.requests = []

    @property
    def transport(self):
        return httpx.MockTransport(self.handle)

    def handle(self, request):
        self.requests.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def models():
    return FakeModels()


def scraped(markdown="# Hello", status=200, **metadata):
    """An answer in the shape that Firecrawl gives."""
    data = {"markdown": markdown, "metadata": {"statusCode": status} | metadata}
    return httpx.Response(200, json={"success": True, "data": data})


class FakeWeb:
    """Answers like Exa and Firecrawl, and records what was asked."""

    def __init__(self):
        self.found = []
        self.search_answer = None
        self.pages = {}
        self.searches = []
        self.read = []

    @property
    def transport(self):
        return httpx.MockTransport(self.handle)

    def find(self, *links):
        self.found = [{"url": link, "title": f"Page {link[-1]}"} for link in links]

    def handle(self, request):
        body = json.loads(request.content)
        if request.url.host == "api.exa.ai":
            self.searches.append(body)
            answer = {"results": self.found, "costDollars": {"total": 0.007}}
            return self.search_answer or httpx.Response(200, json=answer)
        if request.url.host == "api.firecrawl.dev":
            self.read.append(body["url"])
            return self.pages.get(body["url"]) or scraped()
        raise AssertionError(f"unexpected request: {request.url}")


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setenv("EXA_API_KEY", "key")
    monkeypatch.setenv("FIRECRAWL_API_KEY", "key")
    return FakeWeb()


def make_video(video_id, description="", **changes):
    """A video in the shape that the YouTube API gives."""
    video = {
        "id": video_id,
        "snippet": {
            "title": f"Video {video_id}",
            "channelTitle": "A channel",
            "publishedAt": "2026-01-02T03:04:05Z",
            "description": description,
            "liveBroadcastContent": "none",
        },
        "contentDetails": {"duration": "PT12M34S"},
        "statistics": {"viewCount": "1234"},
        "status": {"license": "youtube"},
    }
    return video | changes


def spoken(text, status="completed"):
    """An answer in the shape that Gemini gives."""
    step = {"type": "model_output", "content": [{"type": "text", "text": text}]}
    return httpx.Response(200, json={"status": status, "steps": [step]})


class FakeVideos:
    """Answers like YouTube and Gemini, and records what was asked."""

    def __init__(self):
        self.videos = {}
        self.found = []
        self.said = []
        self.search_answer = None
        self.fail_after = None
        self.details = []
        self.pieces = []

    @property
    def transport(self):
        return httpx.MockTransport(self.handle)

    def add(self, *videos):
        self.videos |= {video["id"]: video for video in videos}
        self.found = [video["id"] for video in videos]

    def handle(self, request):
        path = request.url.path
        if path == "/youtube/v3/search" and self.search_answer:
            return self.search_answer
        if path == "/youtube/v3/search":
            return httpx.Response(200, json={"items": [{"id": {"videoId": i}} for i in self.found]})
        if path == "/youtube/v3/videos":
            ids = request.url.params["id"].split(",")
            self.details.append(ids)
            if self.fail_after is not None and len(self.details) > self.fail_after:
                return httpx.Response(500)
            items = [self.videos[i] for i in ids if i in self.videos]
            return httpx.Response(200, json={"items": items})
        if path == "/v1beta/interactions":
            video = json.loads(request.content)["input"][0]
            part = video["processing"]
            self.pieces.append((video["uri"], part["start_offset"], part["end_offset"]))
            return self.said.pop(0) if self.said else spoken("[0:00] Hello.")
        raise AssertionError(f"unexpected request: {request.url}")


@pytest.fixture
def videos(monkeypatch):
    monkeypatch.setenv("YOUTUBE_API_KEY", "key")
    monkeypatch.setenv("GEMINI_API_KEY", "key")
    return FakeVideos()
