from datetime import UTC, datetime, timedelta

import httpx
import pytest
from conftest import NOW, make_repo, make_tree

from relearn.sources.github import (
    GitHubError,
    GitHubSource,
    RateLimitError,
    make_client,
    useful_paths,
)


def collect(github, limit=9, topic="graphs", warnings=None, token=None):
    warn = warnings.append if warnings is not None else lambda message: None
    with make_client(token, github.transport) as client:
        return list(GitHubSource(client, now=lambda: NOW, warn=warn).collect(topic, limit))


def test_three_searches_are_sent(github):
    collect(github, limit=5, topic="  graph   networks ")
    params = [dict(r.url.params) for r in github.requests]
    assert [p["q"] for p in params] == [
        "graph networks",
        "graph networks created:>=2025-06-01",
        "awesome graph networks in:name,description,topics",
    ]
    assert all(p["sort"] == "stars" and p["per_page"] == "5" for p in params)


def test_results_are_taken_in_turn_without_repeats(github):
    github.starred = [make_repo(n) for n in (1, 2, 3, 4)]
    github.recent = [make_repo(n) for n in (1, 10, 11)]
    github.awesome = [make_repo(20)]
    items = collect(github, limit=6)
    assert [i.title for i in items] == [f"owner/repo-{n}" for n in (1, 10, 20, 2, 11, 3)]
    assert [i.extra["found_by"] for i in items[:3]] == [
        "most starred", "new this year", "awesome lists",
    ]  # fmt: skip


def test_fewer_results_than_the_limit(github):
    github.starred = github.recent = [make_repo(1)]
    assert len(collect(github)) == 1


def test_repo_details_are_saved(github):
    github.starred = [make_repo(1)]
    github.readmes["owner/repo-1"] = "# Hi\nSee https://arxiv.org/abs/1706.03762"
    github.trees["owner/repo-1"] = make_tree("README.md", "week1/intro.ipynb", "docs/start.md")
    [item] = collect(github)
    assert item.url == "https://github.com/owner/repo-1"
    assert item.summary == "Repo number 1"
    assert item.text.startswith("# Hi")
    assert item.authors == ["owner"]
    assert item.published == datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert item.license == "MIT"
    assert item.metrics == {"stars": 1001, "forks": 1}
    assert [link.kind for link in item.links] == ["arxiv"]
    assert item.extra["last_push"] == "2026-05-06T07:08:09Z"
    assert item.extra["notebooks"] == ["week1/intro.ipynb"]
    assert item.extra["docs"] == ["docs/start.md"]
    assert item.fetched_at == NOW


def test_missing_readme_and_blank_fields(github):
    github.starred = [make_repo(1, description=None, license=None)]
    [item] = collect(github)
    assert (item.text, item.summary, item.license) == ("", "", None)
    assert item.extra["has_readme"] is False
    assert item.extra["is_empty"] is False


def test_license_github_cannot_match(github):
    github.starred = [make_repo(1, license={"spdx_id": "NOASSERTION", "name": "Other"})]
    assert collect(github)[0].license == "Other"


def test_empty_repo(github):
    github.starred = [make_repo(1)]
    github.trees["owner/repo-1"] = "empty"
    [item] = collect(github)
    assert item.extra["is_empty"] is True
    assert item.extra["notebooks"] == item.extra["docs"] == []


def test_file_list_cut_short(github):
    github.starred = [make_repo(1)]
    github.trees["owner/repo-1"] = make_tree("a.ipynb", truncated=True)
    [item] = collect(github)
    assert item.extra["file_list_cut_short"] is True
    assert item.extra["notebooks"] == ["a.ipynb"]


def test_branch_name_with_a_slash(github):
    github.starred = [make_repo(1, default_branch="release/v1")]
    collect(github)
    assert github.requests[-1].url.raw_path.startswith(b"/repos/owner/repo-1/git/trees/release%2Fv1?")


def test_long_file_lists_are_capped_but_counted(github):
    github.starred = [make_repo(1)]
    github.trees["owner/repo-1"] = make_tree(*(f"n{i:03}.ipynb" for i in range(80)))
    [item] = collect(github)
    assert len(item.extra["notebooks"]) == 50
    assert item.extra["notebook_count"] == 80


def test_useful_paths():
    notebooks, docs = useful_paths(
        [
            "z/deep/b.ipynb",
            "a.ipynb",
            "node_modules/x/docs/no.md",
            ".ipynb_checkpoints/a.ipynb",
            "README.md",
            "LICENSE.md",
            "syllabus.md",
            "Docs/README.md",
            "src/internal.md",
            "lectures/one.pdf",
            "docs/build.py",
        ]
    )
    assert notebooks == ["a.ipynb", "z/deep/b.ipynb"]
    assert docs == ["syllabus.md", "Docs/README.md", "lectures/one.pdf"]


@pytest.mark.parametrize(
    ("status", "headers", "message", "expected"),
    [
        (
            403,
            {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(NOW.timestamp()) + 600)},
            "API rate limit exceeded",
            NOW + timedelta(minutes=10),
        ),
        (429, {"retry-after": "90"}, "slow down", NOW + timedelta(seconds=90)),
        (403, {}, "You have exceeded a secondary rate limit", NOW + timedelta(minutes=1)),
    ],
)
def test_rate_limit_says_when_to_try_again(github, status, headers, message, expected):
    github.overrides["/search/repositories"] = httpx.Response(
        status, headers=headers, json={"message": message}
    )
    with pytest.raises(RateLimitError) as caught:
        collect(github)
    assert caught.value.retry_at == expected
    assert expected.astimezone().strftime("%H:%M:%S") in str(caught.value)
    assert len(github.requests) == 1


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (httpx.Response(401), "GITHUB_TOKEN"),
        (httpx.Response(422), "simpler topic"),
        (httpx.Response(500), "status 500"),
        (httpx.ConnectError("no route"), "could not reach GitHub"),
    ],
)
def test_other_failures_are_explained(github, answer, message):
    github.overrides["/search/repositories"] = answer
    with pytest.raises(GitHubError, match=message) as caught:
        collect(github)
    assert not isinstance(caught.value, RateLimitError)


def test_one_blocked_repo_does_not_stop_the_rest(github):
    github.starred = [make_repo(1), make_repo(2)]
    github.overrides["/repos/owner/repo-1/readme"] = httpx.Response(
        403, json={"message": "Repository access blocked"}
    )
    warnings = []
    assert [i.title for i in collect(github, warnings=warnings)] == ["owner/repo-2"]
    assert warnings == ["Skipped owner/repo-1: GitHub answered with status 403."]


def test_token_is_sent_only_when_set(github):
    collect(github)
    assert "authorization" not in github.requests[0].headers
    collect(github, token="secret")
    assert github.requests[-1].headers["authorization"] == "Bearer secret"


@pytest.mark.parametrize(("topic", "limit"), [(" ", 9), ("graphs", 0), ("graphs", 101)])
def test_bad_input_sends_nothing(github, topic, limit):
    with pytest.raises(ValueError):
        collect(github, limit=limit, topic=topic)
    assert github.requests == []
