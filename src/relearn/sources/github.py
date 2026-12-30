"""Find learning repos through the official GitHub REST API.

Repos are only read as text. Nothing here clones a repo or runs its code.
"""

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote

import httpx

from relearn.links import extract_links
from relearn.models import SourceItem

API = "https://api.github.com"
JSON = "application/vnd.github+json"
RAW = "application/vnd.github.raw+json"
MAX_LIMIT = 100  # The most results GitHub gives in one page.
MAX_PATHS = 50

DOC_TYPES = {".md", ".mdx", ".rst", ".qmd", ".pdf"}
DOC_FOLDERS = {
    "book", "chapters", "course", "courses", "doc", "docs", "examples", "guide", "guides",
    "lectures", "lessons", "notes", "slides", "tutorial", "tutorials",
}  # fmt: skip
SKIP_FOLDERS = {
    ".github", ".ipynb_checkpoints", "node_modules", "site-packages", "third_party", "vendor",
}  # fmt: skip
SKIP_NAMES = {
    "changelog", "code_of_conduct", "contributing", "issue_template", "license",
    "pull_request_template", "readme", "security",
}  # fmt: skip


class GitHubError(Exception):
    """GitHub could not answer. The message is safe to show."""


class RateLimitError(GitHubError):
    def __init__(self, retry_at: datetime) -> None:
        self.retry_at = retry_at
        when = retry_at.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
        super().__init__(f"GitHub rate limit reached. Try again after {when}.")


def make_client(token: str | None = None, transport: httpx.BaseTransport | None = None) -> httpx.Client:
    headers = {
        "Accept": JSON,
        "User-Agent": "relearn",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.Client(
        base_url=API, headers=headers, timeout=30, follow_redirects=True, transport=transport
    )


class GitHubSource:
    def __init__(
        self,
        client: httpx.Client,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        warn: Callable[[str], None] = lambda message: None,
    ) -> None:
        self._client = client
        self._now = now
        self._warn = warn

    def collect(self, topic: str, limit: int = 9) -> Iterator[SourceItem]:
        """Yield up to `limit` repos, one at a time, so each can be saved at once."""
        if not 1 <= limit <= MAX_LIMIT:
            raise ValueError(f"limit must be from 1 to {MAX_LIMIT}")
        for found_by, repo in self.search(topic, limit):
            try:
                item = self._read_repo(repo, found_by)
            except RateLimitError:
                raise
            except GitHubError as error:
                self._warn(f"Skipped {repo['full_name']}: {error}")
                continue
            yield item

    def search(self, topic: str, limit: int) -> list[tuple[str, dict[str, Any]]]:
        """Run the three searches and take results from each in turn."""
        topic = " ".join(topic.split())
        if not topic:
            raise ValueError("topic must not be empty")
        year_ago = (self._now() - timedelta(days=365)).date().isoformat()
        queries = {
            "most starred": topic,
            "new this year": f"{topic} created:>={year_ago}",
            "awesome lists": f"awesome {topic} in:name,description,topics",
        }
        results = {}
        for name, query in queries.items():
            params = {"q": query, "sort": "stars", "order": "desc", "per_page": limit}
            data = self._get("/search/repositories", params=params).json()
            if data.get("incomplete_results"):
                self._warn(f'The "{name}" search ran out of time, so some repos may be missing.')
            results[name] = data["items"]
        return take_in_turn(results, limit)

    def _read_repo(self, repo: dict[str, Any], found_by: str) -> SourceItem:
        path = f"/repos/{repo['full_name']}"
        readme = self._get(f"{path}/readme", accept=RAW, allow=(404,))
        text = "" if readme.status_code == 404 else readme.content.decode("utf-8", errors="replace")

        # GitHub answers 409 for a repo with no commits.
        branch = quote(repo["default_branch"], safe="")
        tree = self._get(f"{path}/git/trees/{branch}", params={"recursive": "1"}, allow=(404, 409))
        listing = tree.json() if tree.status_code == 200 else {}
        files = [entry["path"] for entry in listing.get("tree", []) if entry["type"] == "blob"]
        notebooks, docs = useful_paths(files)

        return SourceItem(
            source="github",
            kind="repo",
            title=repo["full_name"],
            url=repo["html_url"],
            summary=repo.get("description") or "",
            text=text,
            authors=[repo["owner"]["login"]],
            published=repo["created_at"],
            license=_license(repo.get("license")),
            metrics={"stars": repo["stargazers_count"], "forks": repo["forks_count"]},
            links=extract_links(text),
            extra={
                "found_by": found_by,
                "last_push": repo.get("pushed_at"),
                "topics": repo.get("topics", []),
                "default_branch": repo["default_branch"],
                "has_readme": readme.status_code != 404,
                "is_empty": tree.status_code == 409,
                "file_list_cut_short": bool(listing.get("truncated")),
                "notebooks": notebooks[:MAX_PATHS],
                "notebook_count": len(notebooks),
                "docs": docs[:MAX_PATHS],
                "doc_count": len(docs),
            },
            fetched_at=self._now(),
        )

    def _get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        accept: str = JSON,
        allow: tuple[int, ...] = (),
    ) -> httpx.Response:
        try:
            response = self._client.get(path, params=params, headers={"Accept": accept})
        except httpx.HTTPError as error:
            raise GitHubError(f"could not reach GitHub ({type(error).__name__}).") from error
        if response.status_code == 200 or response.status_code in allow:
            return response
        if retry_at := self._retry_at(response):
            raise RateLimitError(retry_at)
        if response.status_code == 401:
            raise GitHubError("GitHub did not accept GITHUB_TOKEN. Check it in .env.")
        if response.status_code == 422:
            raise GitHubError("GitHub did not accept this search. Try a shorter, simpler topic.")
        raise GitHubError(f"GitHub answered with status {response.status_code}.")

    def _retry_at(self, response: httpx.Response) -> datetime | None:
        """Work out when to try again, or None if this is not a rate limit."""
        if response.status_code not in (403, 429):
            return None
        retry_after = response.headers.get("retry-after", "")
        if retry_after.isdigit():
            return self._now() + timedelta(seconds=int(retry_after))
        reset = response.headers.get("x-ratelimit-reset", "")
        if response.headers.get("x-ratelimit-remaining") == "0" and reset.isdigit():
            return datetime.fromtimestamp(int(reset), UTC)
        if response.status_code == 429 or "rate limit" in response.text.lower():
            # GitHub gave no time. Its docs say to wait at least a minute.
            return self._now() + timedelta(minutes=1)
        return None


def take_in_turn(
    results: dict[str, list[dict[str, Any]]], limit: int
) -> list[tuple[str, dict[str, Any]]]:
    """Take the next unseen repo from each list in turn until there are enough."""
    queues = {name: iter(repos) for name, repos in results.items()}
    seen: set[int] = set()
    picked: list[tuple[str, dict[str, Any]]] = []
    while queues and len(picked) < limit:
        for name in list(queues):
            repo = next((r for r in queues[name] if r["id"] not in seen), None)
            if repo is None:
                del queues[name]
                continue
            seen.add(repo["id"])
            picked.append((name, repo))
            if len(picked) == limit:
                break
    return picked


def useful_paths(paths: list[str]) -> tuple[list[str], list[str]]:
    """Split out notebooks and docs worth opening, nearest the top folder first."""
    notebooks, docs = [], []
    for path in sorted(paths, key=lambda p: (p.count("/"), p)):
        file = PurePosixPath(path)
        folders = {part.lower() for part in file.parts[:-1]}
        if folders & SKIP_FOLDERS:
            continue
        suffix = file.suffix.lower()
        if suffix == ".ipynb":
            notebooks.append(path)
        elif suffix in DOC_TYPES and (not folders or folders & DOC_FOLDERS):
            # A README inside a docs folder is often the lesson itself, so keep it.
            if folders or file.stem.lower() not in SKIP_NAMES:
                docs.append(path)
    return notebooks, docs


def _license(data: dict[str, Any] | None) -> str | None:
    if not data:
        return None
    # NOASSERTION means there is a license file that GitHub could not match.
    spdx = data.get("spdx_id")
    return spdx if spdx and spdx != "NOASSERTION" else data.get("name")
