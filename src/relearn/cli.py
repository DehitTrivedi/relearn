"""The relearn command."""

import argparse
import re
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

import httpx

from relearn.config import (
    DEFAULT_DB,
    DEFAULT_MODEL,
    DEFAULT_MODEL_DB,
    MODELS,
    MONTHLY_LIMIT_USD,
    github_token,
    load_env,
    openalex_key,
    openrouter_key,
    semantic_scholar_key,
)
from relearn.model_store import NANO, ModelStore, OverLimitError
from relearn.models import SourceItem
from relearn.router import ModelError, Router
from relearn.sources import papers
from relearn.sources.github import MAX_LIMIT, GitHubError, GitHubSource, RateLimitError, make_client
from relearn.store import Store

CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
CONTROL_IN_LINES = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]+")
LINK_NAMES = {
    "arxiv": "arXiv",
    "openreview": "OpenReview",
    "youtube": "YouTube",
    "mit_ocw": "MIT OCW",
    "coursera": "Coursera",
}


def main(argv: Sequence[str] | None = None, transport: httpx.BaseTransport | None = None) -> int:
    args = _parser().parse_args(argv)
    load_env()
    if args.command == "github":
        return _github(args.topic, args.limit, args.db, transport)
    if args.command == "papers":
        return _papers(args.topic, args.limit, args.db, transport)
    if args.command == "ask":
        return _ask(args.question, args.model, args.fresh, transport)
    return _show(args.topic, args.db)


def _parser() -> argparse.ArgumentParser:
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("topic", type=_topic, help='for example "graph neural networks"')
    shared.add_argument("--db", type=Path, default=DEFAULT_DB, help="default: %(default)s")

    parser = argparse.ArgumentParser(prog="relearn", description="Collect learning material.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help, things in (
        ("github", "find and save GitHub repos", "repos"),
        ("papers", "find and save papers", "papers"),
    ):
        command = commands.add_parser(name, parents=[shared], help=help)
        command.add_argument(
            "--limit", type=_limit, default=9, help=f"{things} to save, 1 to {MAX_LIMIT} (default: 9)"
        )
    commands.add_parser("show", parents=[shared], help="show what is saved for a topic")
    ask = commands.add_parser("ask", help="ask a model a question")
    ask.add_argument("question", type=_topic, help='for example "What is a graph?"')
    ask.add_argument("--model", choices=MODELS, default=DEFAULT_MODEL, help="default: %(default)s")
    ask.add_argument("--fresh", action="store_true", help="pay for a new answer, even if one is saved")
    return parser


def _topic(value: str) -> str:
    if not value.strip():
        raise argparse.ArgumentTypeError("must not be empty")
    return value


def _limit(value: str) -> int:
    if not value.isdecimal() or not 1 <= int(value) <= MAX_LIMIT:
        raise argparse.ArgumentTypeError(f"must be a whole number from 1 to {MAX_LIMIT}")
    return int(value)


def _github(topic: str, limit: int, db: Path, transport: httpx.BaseTransport | None) -> int:
    token = github_token()
    new = updated = 0
    failure: GitHubError | None = None
    with make_client(token, transport) as client, Store(db) as store:
        try:
            for item in GitHubSource(client, warn=_error).collect(topic, limit):
                if store.save(item, topic):
                    new += 1
                else:
                    updated += 1
                print(f"Saved {_clean(item.title)}")
        except GitHubError as error:
            failure = error
    if failure:
        _error(str(failure))
        if isinstance(failure, RateLimitError) and not token:
            _error("Set GITHUB_TOKEN in .env to get a higher limit.")
    print(f"{new} new, {updated} updated.")
    return 1 if failure else 0


def _papers(topic: str, limit: int, db: Path, transport: httpx.BaseTransport | None) -> int:
    failures = 0

    def failed(name: str, error: papers.PaperSourceError) -> None:
        nonlocal failures
        failures += 1
        _error(f"The {name} search failed. {error}")

    with papers.make_client(transport) as client, Store(db) as store:
        arxiv = papers.ArxivSource(client)
        scholar = papers.SemanticScholarSource(client, semantic_scholar_key())
        searches = {
            "arXiv": lambda: arxiv.search(topic, limit),
            "Semantic Scholar": lambda: scholar.search(topic, limit),
        }
        if key := openalex_key():
            searches["OpenAlex"] = lambda: papers.OpenAlexSource(client, key).search(topic, limit)
        else:
            _error("Skipped OpenAlex. Set OPENALEX_API_KEY in .env to use it.")
        searches["most linked"] = lambda: arxiv.by_ids(store.most_linked(topic, limit))

        saved: dict[str, bool] = {}  # Each paper saved in this run, and if it is new.
        for item in papers.find_papers(searches, failed):
            result = store.save_paper(item, topic)
            for old in result.replaced:
                saved.pop(old, None)
            if result.id not in saved:
                saved[result.id] = result.is_new
                print(f"Saved {_clean(item.title)}")
            if len(saved) == limit:
                break
    new = sum(saved.values())
    print(f"{new} new, {len(saved) - new} updated.")
    return 1 if failures else 0


def _ask(question: str, model: str, fresh: bool, transport: httpx.BaseTransport | None) -> int:
    key = openrouter_key()
    if not key:
        _error("Set OPENROUTER_API_KEY in .env to ask a model.")
        return 1
    limit = MONTHLY_LIMIT_USD * NANO
    with httpx.Client(transport=transport) as client, ModelStore(DEFAULT_MODEL_DB, limit) as store:
        try:
            answer = Router(client, key, store).ask(question, model=model, fresh=fresh)
        except OverLimitError as error:
            _error(str(error))
            return 1
        except ModelError as error:
            if partial := _clean_lines(error.partial):
                print(partial)
            _error(f"{error} This month: {_dollars(store.spent())} of ${MONTHLY_LIMIT_USD:.2f}.")
            return 1
        spent = store.spent()
    cost = "Saved answer, no cost." if answer.was_saved else f"Cost {_dollars(answer.cost)}."
    print(f"{_clean_lines(answer.text)}\n\n{cost} This month: {_dollars(spent)} of ${MONTHLY_LIMIT_USD:.2f}.")
    return 0


def _dollars(nano: int) -> str:
    """Round up to 4 places, so a small cost never shows as nothing."""
    return f"${-(-nano // (NANO // 10_000)) / 10_000:.4f}"


def _show(topic: str, db: Path) -> int:
    items: list[SourceItem] = []
    topics: list[str] = []
    if db.is_file():
        with Store(db) as store:
            items = store.items(topic)
            topics = store.topics()
    if not items:
        _error(f'Nothing saved for "{topic}". Run: relearn github "{topic}"')
        if topics:
            _error("Saved topics: " + ", ".join(topics))
        return 1
    print("\n\n".join(_describe(n, item) for n, item in enumerate(items, start=1)))
    return 0


def _describe(number: int, item: SourceItem) -> str:
    extra = item.extra
    facts = [f"{value:,} {name}" for name, value in item.metrics.items()]
    if extra.get("last_push"):
        facts.append(f"last push {extra['last_push'][:10]}")
    if item.kind == "paper":
        if item.published:
            facts.insert(0, str(item.published.year))
        if item.license:
            facts.append(f"license: {item.license}")
    else:
        facts.append(f"license: {item.license or 'none found'}")

    lines = [f"{number}. {item.title}", item.url]
    if item.kind == "paper" and item.authors:
        more = f", and {len(item.authors) - 3} more" if len(item.authors) > 3 else ""
        lines.append(", ".join(item.authors[:3]) + more)
    if facts:
        lines.append(", ".join(facts))
    if item.summary:
        lines.append(item.summary)
    if item.links:
        counts = Counter(link.kind for link in item.links)
        lines.append("Links: " + ", ".join(f"{n} {LINK_NAMES.get(k, k)}" for k, n in counts.items()))
    for key, label in (("notebooks", "Notebooks"), ("docs", "Docs")):
        paths = extra.get(key) or []
        if paths:
            total = extra["notebook_count" if key == "notebooks" else "doc_count"]
            more = f", and {total - 3} more" if total > 3 else ""
            lines.append(f"{label}: {', '.join(paths[:3])}{more}")
    if extra.get("is_empty"):
        lines.append("Note: this repo is empty.")
    elif extra.get("has_readme") is False:
        lines.append("Note: this repo has no README.")
    if extra.get("file_list_cut_short"):
        lines.append("Note: GitHub cut the file list short, so some files are missing.")
    first, *rest = (_clean(line) for line in lines)
    return "\n".join([first, *(f"   {line}" for line in rest)])


def _clean(text: str) -> str:
    """Drop control characters, so fetched text cannot send codes to the terminal."""
    return CONTROL.sub(" ", text).strip()


def _clean_lines(text: str) -> str:
    """Like _clean, but keep line breaks and tabs."""
    return CONTROL_IN_LINES.sub(" ", text.replace("\r\n", "\n")).strip()


def _error(message: str) -> None:
    print(_clean(message), file=sys.stderr)
