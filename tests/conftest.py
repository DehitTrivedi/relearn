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
    monkeypatch.setenv("GITHUB_TOKEN", "")
    monkeypatch.delenv("GITHUB_TOKEN")
    monkeypatch.chdir(tmp_path)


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
