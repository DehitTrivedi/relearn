"""The relearn command."""

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from relearn import concept_test, transcripts
from relearn.concepts import Concept, ConceptList, Support
from relearn.config import (
    CONCEPT_MODEL,
    CONCEPT_MODELS,
    DEFAULT_DB,
    DEFAULT_MODEL,
    DEFAULT_MODEL_DB,
    MODELS,
    MONTHLY_LIMIT_USD,
    TRANSCRIPT_MODEL,
    exa_key,
    firecrawl_key,
    gemini_key,
    github_token,
    load_env,
    openalex_key,
    openrouter_key,
    semantic_scholar_key,
    youtube_key,
)
from relearn.finder import Budget, BudgetError, Plan, Report, find_concepts, plan
from relearn.links import classify
from relearn.model_store import NANO, ModelStore, OverLimitError
from relearn.models import SourceItem, url_id
from relearn.router import ModelError, Router
from relearn.sources import papers, web, youtube
from relearn.sources.github import MAX_LIMIT, GitHubError, GitHubSource, RateLimitError, make_client
from relearn.sourcetext import prepare
from relearn.store import Store

MAX_PAGES = 10  # One Exa search costs more above this, and Firecrawl's free plan reads 10 a minute.
MAX_READ_FAILURES = 3
MAX_VIDEOS = 50  # One YouTube search gives no more than this.
MAX_VIDEO_SECONDS = 3 * 60 * 60
QUIET_END = 5 * 60  # Seconds without speech at the end of a part that are worth a warning.
# YouTube says details must be refreshed or deleted within 30 days.
REFRESH_AFTER = timedelta(days=20)
HIDE_AFTER = timedelta(days=30)
LABELS = Path("labels")
LABEL_TEXTS = Path("data/label-texts")
FINAL_STARTED = "started with"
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
    if args.command == "web":
        return _web(args.topic, args.limit, args.db, transport)
    if args.command == "read":
        return _read(args.topic, args.limit, args.db, transport)
    if args.command == "videos":
        return _videos(args.topic, args.limit, args.db, transport)
    if args.command == "transcript":
        return _transcript(args.link, args.db, transport)
    if args.command == "ask":
        return _ask(args.question, args.model, args.fresh, transport)
    if args.command == "concepts":
        try:
            return _concepts(args.link, args.model, args.yes, args.db, transport)
        except concept_test.LabelError as error:
            _error(str(error))
            return 1
    if args.command == "concept-test":
        use = concept_test.KEPT_ASIDE if args.final else concept_test.TUNING
        try:
            if args.score:
                return _score_test(use)
            return _concept_test(use, args.model, args.twice or args.final, args.yes, transport)
        except concept_test.LabelError as error:
            _error(str(error))
            return 1
    return _show(args.topic, args.db)


def _parser() -> argparse.ArgumentParser:
    saved = argparse.ArgumentParser(add_help=False)
    saved.add_argument("--db", type=Path, default=DEFAULT_DB, help="default: %(default)s")
    shared = argparse.ArgumentParser(add_help=False, parents=[saved])
    shared.add_argument("topic", type=_topic, help='for example "graph neural networks"')

    parser = argparse.ArgumentParser(prog="relearn", description="Collect learning material.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help, things, default, most in (
        ("github", "find and save GitHub repos", "repos to save", 9, MAX_LIMIT),
        ("papers", "find and save papers", "papers to save", 9, MAX_LIMIT),
        ("web", "find and save web pages (uses Exa credit)", "pages to save", 9, MAX_PAGES),
        ("read", "read the saved web pages (uses Firecrawl credits)", "pages to read", 5, MAX_PAGES),
        ("videos", "find and save YouTube videos", "videos to save", 9, MAX_VIDEOS),
    ):
        command = commands.add_parser(name, parents=[shared], help=help)
        command.add_argument(
            "--limit",
            type=_limit(most),
            default=default,
            help=f"{things}, 1 to {most} (default: {default})",
        )
    transcript = commands.add_parser(
        "transcript", parents=[saved], help="make a transcript of a saved YouTube video"
    )
    transcript.add_argument("link", type=_topic, help="the video's link, as relearn show gives it")
    chosen = argparse.ArgumentParser(add_help=False)
    chosen.add_argument("--model", choices=CONCEPT_MODELS, default=CONCEPT_MODEL, help="default: %(default)s")
    concepts = commands.add_parser(
        "concepts", parents=[saved, chosen], help="find the concepts in a saved source (costs money)"
    )
    concepts.add_argument("link", type=_topic, help="the source's link, as relearn show gives it")
    concepts.add_argument("--yes", action="store_true", help="run it, after seeing what it could cost")
    test = commands.add_parser(
        "concept-test", parents=[chosen], help="score found concepts against the hand-written labels (costs money)"
    )
    test.add_argument(
        "--final", action="store_true", help="use the sources kept aside, twice. Only once tuning is done"
    )
    test.add_argument("--twice", action="store_true", help="add a second run, to see if it finds the same")
    action = test.add_mutually_exclusive_group()
    action.add_argument("--yes", action="store_true", help="run it, after seeing what it could cost")
    action.add_argument("--score", action="store_true", help="score the last run again. Costs nothing")
    commands.add_parser("show", parents=[shared], help="show what is saved for a topic")
    ask = commands.add_parser("ask", help="ask a model a question")
    ask.add_argument("question", type=_topic, help='for example "What is a graph?"')
    ask.add_argument("--model", choices=MODELS, default=DEFAULT_MODEL, help="default: %(default)s")
    ask.add_argument("--fresh", action="store_true", help="pay for a new answer, even if one is saved")
    return parser


def _topic(value: str) -> str:
    if not value.strip():
        raise argparse.ArgumentTypeError("must not be empty")
    # Broken characters from the shell can be neither sent nor saved.
    return value.encode("utf-8", "replace").decode()


def _limit(most: int) -> Callable[[str], int]:
    def read(value: str) -> int:
        if not value.isdecimal() or not 1 <= int(value) <= most:
            raise argparse.ArgumentTypeError(f"must be a whole number from 1 to {most}")
        return int(value)

    return read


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


def _web(topic: str, limit: int, db: Path, transport: httpx.BaseTransport | None) -> int:
    key = exa_key()
    if not key:
        _error("Set EXA_API_KEY in .env to search the web.")
        return 1
    saved: dict[str, bool] = {}  # Each page saved in this run, and if it is new.
    # The file is opened first, so a search is not paid for and then lost.
    with web.make_client(transport) as client, Store(db) as store:
        exa = web.ExaSource(client, key)
        try:
            items = exa.search(topic, limit)
        except web.WebError as error:
            _error(str(error))
            return 1
        for item in items:
            is_new = store.save_page(item, topic)
            if item.id not in saved:
                saved[item.id] = is_new
                print(f"Saved {_clean(item.title)}")
    if exa.left_out:
        _error(f"Left out {exa.left_out} results that had no link to an original page.")
    new = sum(saved.values())
    cost = "Exa did not say what it cost." if exa.cost is None else f"Exa cost ${exa.cost:.4f}."
    print(f"{new} new, {len(saved) - new} updated. {cost}")
    return 0


def _read(topic: str, limit: int, db: Path, transport: httpx.BaseTransport | None) -> int:
    key = firecrawl_key()
    if not key:
        _error("Set FIRECRAWL_API_KEY in .env to read web pages.")
        return 1
    pages: list[SourceItem] = []
    if db.is_file():
        with Store(db) as store:
            pages = [item for item in store.items(topic) if item.kind == "page"]
    if not pages:
        _error(f'No web pages saved for "{topic}". Run: relearn web "{topic}"')
        return 1
    # Pages that failed before go last, so they cannot keep new ones waiting.
    unread = sorted(filter(web.can_read, pages), key=_read_failures)
    if not unread:
        print("Nothing left to read. No credits used.")
        return 0

    done = failures = 0
    with web.make_client(transport) as client, Store(db) as store:
        reader = web.FirecrawlReader(client, key)
        for old in unread[:limit]:
            # Another run may have read it by now.
            item = store.item(old.id) or old
            if not web.can_read(item):
                continue
            try:
                result = reader.read(item)
            except web.PageError as error:
                failures += 1
                store.save_reading(_failed_read(item, error), topic)
                _error(f"Could not read {web.exact_link(item)}. {error}")
                continue
            except web.WebError as error:
                failures += 1
                _error(str(error))
                break
            store.save_reading(result, topic)
            if reason := result.extra.get("unreadable"):
                failures += 1
                _error(f"Could not read {web.exact_link(item)}. Its link is kept, but {reason}.")
            else:
                done += 1
                print(f"Read {_clean(item.title)}")
    print(f"{done} read, {len(unread) - done} not read. About {reader.credits} Firecrawl credits used.")
    return 1 if failures else 0


def _read_failures(item: SourceItem) -> int:
    return item.extra.get("read_failures", 0)


def _failed_read(item: SourceItem, error: web.PageError) -> SourceItem:
    """Count a failed read, and give up on a page that keeps failing."""
    count = _read_failures(item) + 1
    notes: dict[str, object] = {"read_failures": count}
    if error.final_url:
        notes["final_url"] = error.final_url
    if count >= MAX_READ_FAILURES:
        notes["unreadable"] = f"reading it failed {count} times. {error}".rstrip(".")
    return item.model_copy(update={"extra": item.extra | notes})


def _videos(topic: str, limit: int, db: Path, transport: httpx.BaseTransport | None) -> int:
    key = youtube_key()
    if not key:
        _error("Set YOUTUBE_API_KEY in .env to search YouTube.")
        return 1
    new = updated = 0
    errors: list[str] = []
    with youtube.make_client(transport) as client, Store(db) as store:
        source = youtube.YouTubeSource(client, key)
        try:
            for item in source.search(topic, limit):
                if store.save_video(item, topic):
                    new += 1
                else:
                    updated += 1
                print(f"Saved {_clean(item.title)}")
        except youtube.YouTubeError as error:
            errors.append(str(error))
        print(f"{new} new, {updated} updated.")
        # Searches have a daily limit of their own, so this can work when a search did not.
        try:
            _refresh_videos(source, store)
        except youtube.YouTubeError as error:
            errors.append(str(error))
    for message in dict.fromkeys(errors):
        _error(message)
    return 1 if errors else 0


def _refresh_videos(source: youtube.YouTubeSource, store: Store) -> None:
    """Fetch the details of older videos again, whatever their topic."""
    old = store.videos_before(datetime.now(UTC) - REFRESH_AFTER)
    for start in range(0, len(old), youtube.MAX_IDS):
        batch = old[start : start + youtube.MAX_IDS]
        found = source.details([video.extra["video_id"] for video in batch])
        fresh = lost = 0
        for video in batch:
            video_id = video.extra["video_id"]
            if video_id not in found:
                lost += 1
                store.save_video(youtube.gone(video), None)
            elif item := found[video_id]:
                fresh += 1
                store.save_video(item, None)
        print(f"Refreshed the details of {fresh} older videos.")
        if lost:
            print(f"{lost} older videos are no longer on YouTube, so only their links are kept.")


def _transcript(link: str, db: Path, transport: httpx.BaseTransport | None) -> int:
    key = gemini_key()
    if not key:
        _error("Set GEMINI_API_KEY in .env to make transcripts.")
        return 1
    known = classify(link.strip())
    if not known or known.kind != "youtube" or "/watch?v=" not in known.url:
        _error("That is not a link to a YouTube video.")
        return 1
    if not db.is_file():
        _error('That video is not saved yet. Find it first with: relearn videos "<topic>"')
        return 1
    with transcripts.make_client(transport) as client, Store(db) as store:
        video = store.item(url_id(known.url))
        if not video or video.kind != "video":
            _error('That video is not saved yet. Find it first with: relearn videos "<topic>"')
            return 1
        progress = video.extra.get("transcript", {})
        if progress.get("done"):
            print("This video already has a transcript. Nothing was sent.")
            return 0
        if problem := _cannot_transcribe(video):
            _error(problem)
            return 1

        seconds = video.extra["seconds"]
        transcriber = transcripts.Transcriber(client, key)
        begin = progress.get("next", 0)
        if begin >= seconds:  # The video has been made shorter since.
            store.add_transcript(video.id, begin, begin, "", TRANSCRIPT_MODEL, done=True)
        for start, end in transcripts.pieces(begin, seconds):
            part = f"{transcripts.clock(start)} to {transcripts.clock(end)}"
            print(f"Transcribing {part} of {transcripts.clock(seconds)}...", flush=True)
            try:
                text = transcriber.piece(video.url, start, end)
            except transcripts.TranscriptError as error:
                _error(f"{error} Finished parts are saved. Run this again to carry on.")
                return 1
            if end - max(start, transcripts.last_time(text)) > QUIET_END:
                _error(
                    f"No speech was found at the end of {part}. "
                    "If someone does speak there, the transcript is missing it."
                )
            done = end >= seconds
            if not store.add_transcript(video.id, start, end, text, TRANSCRIPT_MODEL, done):
                _error("Another run is making this transcript, so this one stopped.")
                return 1
        saved = store.item(video.id)
    size = len(saved.text) if saved else 0
    print(f"Saved a transcript of {size:,} characters." if size else "Nobody speaks in this video.")
    return 0


def _cannot_transcribe(video: SourceItem) -> str | None:
    if video.extra.get("unavailable"):
        return "This video is no longer on YouTube."
    seconds = video.extra.get("seconds", 0)
    if video.extra.get("is_live") or not seconds:
        return "This video is live or has not started. Find it again once it has ended."
    if seconds > MAX_VIDEO_SECONDS:
        return "This video is over 3 hours long, which is too long to transcribe."
    return None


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


def _concepts(link: str, model: str, yes: bool, db: Path, transport: httpx.BaseTransport | None) -> int:
    key = openrouter_key()
    if not key:
        _error("Set OPENROUTER_API_KEY in .env to find concepts.")
        return 1
    if not db.is_file():
        _error("That source is not saved yet. Use a link that relearn show gives.")
        return 1
    limit = MONTHLY_LIMIT_USD * NANO
    with (
        Store(db) as store,
        httpx.Client(transport=transport) as client,
        ModelStore(DEFAULT_MODEL_DB, limit) as models,
    ):
        item = _saved_source(store, link)
        if not item:
            _error("That source is not saved yet. Use a link that relearn show gives.")
            return 1
        is_transcript = item.kind == "video"
        if is_transcript and item.text and not item.extra.get("transcript", {}).get("done"):
            _error("The transcript of this video is not finished. Run relearn transcript again first.")
            return 1
        prepared = prepare(item.text, is_transcript)
        if not prepared.text:
            _error("This source has no saved text to find concepts in.")
            return 1
        if store.is_done(item):
            print("The concepts in this source have already been found. Nothing was sent.")
            return 0

        if _is_kept_aside(item) and FINAL_STARTED not in _final_log():
            _error("This source is kept aside for the final concept test, so it must not be used before that.")
            return 1

        router = Router(client, key, models)
        planned = plan(router, [(item.title, prepared, is_transcript)], fresh=False, model=model)
        print(_clean(item.title))
        _print_plan(planned, model, models)
        if not yes:
            _print_not_sent(model)
            return 0
        concepts = store.concepts()
        concepts.start_again(item.id)
        budget = Budget(router, planned.most, model)
        try:
            report = find_concepts(budget, concepts, item.id, item.title, prepared, is_transcript)
        except (BudgetError, ModelError, OverLimitError) as error:
            _error(f"{error} No concepts were saved. Run this again to carry on from the answers so far.")
            return 1
        if not store.save_concepts(concepts, item):
            _error("Another run changed the concepts, so these were not saved. Run this again.")
            return 1
        _print_report(report)
        spent = models.spent()
    print(f"Cost {_dollars(budget.spent)}. This month: {_dollars(spent)} of ${MONTHLY_LIMIT_USD:.2f}.")
    return 0


def _concept_test(
    use: str, model: str, twice: bool, yes: bool, transport: httpx.BaseTransport | None
) -> int:
    files = _labels(use)
    texts = []
    for file in files:
        path = LABEL_TEXTS / file.path.name
        if not path.is_file():
            raise concept_test.LabelError(f"The text of {file.path.name} is missing. It should be at {path}.")
        with path.open(encoding="utf-8", newline="") as text:  # Keep the text exactly as it was saved.
            known = classify(file.link)
            is_transcript = bool(known and known.kind == "youtube")
            texts.append((file.source, prepare(text.read(), is_transcript), is_transcript))
    key = openrouter_key()
    if not key:
        _error("Set OPENROUTER_API_KEY in .env to run the concept test.")
        return 1

    is_final = use == concept_test.KEPT_ASIDE
    fresh_runs = [is_final, True] if twice else [is_final]
    limit = MONTHLY_LIMIT_USD * NANO
    with httpx.Client(transport=transport) as client, ModelStore(DEFAULT_MODEL_DB, limit) as models:
        router = Router(client, key, models)
        plans = [plan(router, texts, fresh, model) for fresh in fresh_runs]
        planned = Plan(sum(p.requests for p in plans), sum(p.most for p in plans))
        for file in files:
            count = len(file.labels)
            print(f"{file.path.name}: {count} label{'' if count == 1 else 's'}")
        print(f"{len(files)} sources, {'2 runs' if twice else '1 run'}.")
        if is_final and (before := _final_log().count(FINAL_STARTED)):
            was = "1 final run has" if before == 1 else f"{before} final runs have"
            print(f"Careful: {was} been started before. The sources kept aside must not be used for tuning.")
        _print_plan(planned, model, models)
        if not yes:
            _print_not_sent(model)
            return 0

        made_at = f"{datetime.now(UTC):%Y-%m-%d %H:%M:%S} UTC"
        model_id = MODELS[model].id
        if is_final:
            _add_to_final_log(f"{made_at}: {FINAL_STARTED} {model_id}")
        budget = Budget(router, planned.most, model)
        runs = []
        for fresh in fresh_runs:
            concepts = ConceptList()
            dropped: Counter[str] = Counter()
            try:
                for file, text in zip(files, texts, strict=True):
                    dropped += find_concepts(budget, concepts, file.item_id, *text, fresh).dropped
            except (BudgetError, ModelError, OverLimitError) as error:
                _error(f"{error} The test did not finish, so there is no result.")
                return 1
            runs.append([_to_json(concept) for concept in concepts.concepts.values()])
            for reason, count in dropped.items():
                print(f"Run {len(runs)}: dropped {count} because {reason}.")
        spent = models.spent()
    print(f"Cost {_dollars(budget.spent)}. This month: {_dollars(spent)} of ${MONTHLY_LIMIT_USD:.2f}.")
    path = _result_path(use)
    path.parent.mkdir(parents=True, exist_ok=True)
    result = {"made_at": made_at, "model": model_id, "runs": runs}
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return _score_test(use)


def _labels(use: str) -> list[concept_test.LabelFile]:
    files = concept_test.read_labels(LABELS, use)
    if not files:
        raise concept_test.LabelError(
            f'There are no files for "{use}" in {LABELS}/. Run this in the Relearn folder.'
        )
    for file in files:
        if not file.labels:
            raise concept_test.LabelError(f"{file.path.name} has no labels yet.")
    return files


def _to_json(concept: Concept) -> dict[str, object]:
    return {
        "name": concept.name,
        "names": concept.names,
        "meaning": concept.meaning,
        "items": sorted({support.item_id for support in concept.supports}),
        "unsure": concept.unsure,
        "passages": [support.passage for support in concept.supports],
    }


def _score_test(use: str) -> int:
    """Score the last run with the marks given so far. Sends nothing."""
    files = _labels(use)
    path = _result_path(use)
    if not path.is_file():
        _error("There is no saved run to score. Run the test first.")
        return 1
    saved = json.loads(path.read_text(encoding="utf-8"))
    runs = [
        [
            concept_test.Shown(
                c["name"], tuple(c["names"]), c["meaning"], frozenset(c["items"]), bool(c["unsure"])
            )
            for c in run
        ]
        for run in saved["runs"]
    ]
    marks_path = LABELS / ("marks-final.txt" if use == concept_test.KEPT_ASIDE else "marks-tuning.txt")
    result = concept_test.judge(files, runs, concept_test.read_marks(marks_path))
    for source, name in result.missed:
        print(_clean(f"Label not found: {name} ({source})"))
    for name, other in result.repeated:
        print(_clean(f"Repeat: {name} is the same as {other}"))
    if not result.scores:
        concept_test.write_marks(marks_path, result.unmarked)
        count = len(result.unmarked)
        need = "1 concept needs a mark" if count == 1 else f"{count} concepts need a mark"
        print(f"{need} in {marks_path}. Then add --score instead of --yes to see the scores, for free.")
        return 0
    scores = result.scores
    for row in scores.rows():
        detail = f" ({row.detail})" if row.detail else ""
        print(f"{row.name}: {row.share:.0%}{detail}, target {row.target}: {'met' if row.is_met else 'missed'}")
    print(f"{scores.unsure} of the {scores.found} concepts {'is' if scores.unsure == 1 else 'are'} marked unsure.")
    if use == concept_test.KEPT_ASIDE:
        text = ", ".join(f"{row.name} {row.share:.0%}" for row in scores.rows())
        line = f"{saved['made_at']}: {text}"
        if line not in _final_log().splitlines():
            _add_to_final_log(line)
    return 0


def _result_path(use: str) -> Path:
    return Path("data/concept-test") / ("final.json" if use == concept_test.KEPT_ASIDE else "tuning.json")


def _final_log() -> str:
    path = LABELS / "final-runs.txt"
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def _add_to_final_log(line: str) -> None:
    with (LABELS / "final-runs.txt").open("a", encoding="utf-8") as log:
        log.write(line + "\n")


def _is_kept_aside(item: SourceItem) -> bool:
    files = concept_test.read_labels(LABELS, concept_test.KEPT_ASIDE)
    return item.id in {file.item_id for file in files}


def _saved_source(store: Store, link: str) -> SourceItem | None:
    known = classify(link.strip())
    for url in (known.url if known else link, link):
        try:
            item = store.item(url_id(url))
        except ValueError:  # It is not a web address.
            continue
        if item:
            return item
    return None


def _print_plan(planned: Plan, model: str, models: ModelStore) -> None:
    print(
        f"This is up to {planned.requests} requests to {MODELS[model].id}, "
        f"and costs at most {_dollars(planned.most)}. "
        f"This month: {_dollars(models.spent())} of ${MONTHLY_LIMIT_USD:.2f}."
    )


def _print_not_sent(model: str) -> None:
    print("Nothing was sent. Add --yes to run it.")
    others = " or ".join(f"--model {name}" for name in CONCEPT_MODELS if name != model)
    print(f"To use another model, add {others}.")


def _print_report(report: Report) -> None:
    print(f"{report.added} new, {report.joined} joined to concepts already saved.")
    for reason, count in report.dropped.items():
        print(f"Dropped {count} because {reason}.")
    for link in report.refused:
        print(_clean(f"Refused a link that would make a loop: {link}"))


def _dollars(nano: int) -> str:
    """Round up to 4 places, so a small cost never shows as nothing."""
    return f"${-(-nano // (NANO // 10_000)) / 10_000:.4f}"


def _show(topic: str, db: Path) -> int:
    items: list[SourceItem] = []
    topics: list[str] = []
    concepts = ""
    if db.is_file():
        with Store(db) as store:
            items = store.items(topic)
            topics = store.topics()
            concepts = _describe_concepts(store, {item.id for item in items})
    if not items:
        _error(f'Nothing saved for "{topic}". Run: relearn github "{topic}"')
        if topics:
            _error("Saved topics: " + ", ".join(topics))
        return 1
    print("\n\n".join(_describe(n, item) for n, item in enumerate(items, start=1)))
    if concepts:
        print(f"\n{concepts}")
    return 0


def _describe_concepts(store: Store, item_ids: set[str]) -> str:
    """The concepts that these items support, each with its passages and original links."""
    saved = store.concepts()
    shown = [c for c in saved.concepts.values() if any(s.item_id in item_ids for s in c.supports)]
    if not shown:
        return ""
    unsure = sum(bool(concept.unsure) for concept in shown)
    parts = [f"{len(shown)} concepts, {unsure} unsure"]
    for number, concept in enumerate(shown, start=1):
        lines = [f"{number}. {concept.name}"]
        if concept.unsure:
            lines.append("Unsure: " + ", ".join(concept.unsure))
        if concept.other_names:
            lines.append("Also called: " + ", ".join(concept.other_names))
        lines.append(concept.meaning)
        for kind, label in (("needs", "Needs"), ("part of", "Part of"), ("related", "Related to")):
            others = [to for k, frm, to in sorted(saved.links) if (k, frm) == (kind, concept.id)]
            if kind == "related":
                others += [frm for k, frm, to in sorted(saved.links) if (k, to) == (kind, concept.id)]
            names = [saved.concepts[other].name for other in others]
            if kind == "needs":
                names += [f"{name} (not found yet)" for name in concept.wanted]
            if names:
                lines.append(f"{label}: {', '.join(names)}")
        for support in concept.supports:
            note = " (from a transcript, so it may contain mistakes)" if support.is_transcript else ""
            lines += [f'"{support.passage}"{note}', _passage_link(store, support)]
        first, *rest = (_clean(line) for line in lines)
        parts.append("\n".join([first, *(f"   {line}" for line in rest)]))
    return "\n\n".join(parts)


def _passage_link(store: Store, support: Support) -> str:
    """The original link, at the right moment of a video."""
    item = store.item(support.item_id)
    link = web.exact_link(item) if item.kind == "page" else item.url
    return f"{link}&t={support.seconds}s" if support.seconds else link


def _describe(number: int, item: SourceItem) -> str:
    is_old = item.kind == "video" and datetime.now(UTC) - item.fetched_at > HIDE_AFTER
    if is_old:
        item = youtube.gone(item).model_copy(update={"text": item.text, "extra": item.extra})
    extra = item.extra
    facts = [f"{value:,} {name}" for name, value in item.metrics.items()]
    if extra.get("last_push"):
        facts.append(f"last push {extra['last_push'][:10]}")
    if item.kind == "paper":
        if item.published:
            facts.insert(0, str(item.published.year))
        if item.license:
            facts.append(f"license: {item.license}")
    elif item.kind == "page":
        if item.published:
            facts.insert(0, f"{item.published:%Y-%m-%d}")
    elif item.kind == "video":
        if extra.get("seconds") and not is_old:
            facts.insert(0, transcripts.clock(extra["seconds"]))
        if item.published:
            facts.insert(0, f"{item.published:%Y-%m-%d}")
        if item.license:
            facts.append(f"license: {item.license}")
    else:
        facts.append(f"license: {item.license or 'none found'}")

    lines = [f"{number}. {item.title}", web.exact_link(item) if item.kind == "page" else item.url]
    if item.kind == "page":
        lines += [f"Also found at: {link}" for link in extra.get("pages", [])[1:]]
    if extra.get("final_url"):
        lines.append(f"Moved to: {extra['final_url']}")
    if item.kind in ("paper", "page", "video") and item.authors:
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
    if item.kind == "page":
        lines.append(_read_note(item))
    if is_old:
        lines.append("Note: these details are over 30 days old. Run relearn videos to refresh them.")
    if item.kind == "video":
        if extra.get("unavailable"):
            lines.append("Note: this video is no longer on YouTube.")
        lines.append(_transcript_note(item))
    first, *rest = (_clean(line) for line in lines)
    return "\n".join([first, *(f"   {line}" for line in rest)])


def _transcript_note(item: SourceItem) -> str:
    progress = item.extra.get("transcript")
    if not progress:
        return "Transcript: none yet." if not item.extra.get("unavailable") else "Transcript: none."
    if progress["done"] and not item.text:
        return "Transcript: nobody speaks in this video."
    part = "" if progress["done"] else f" Only up to {transcripts.clock(progress['next'])} so far."
    return (
        f"Transcript: {len(item.text):,} characters, written by {progress['model']}, "
        f"so it may contain mistakes.{part}"
    )


def _read_note(item: SourceItem) -> str:
    if item.text:
        part = " Only the first page of this PDF." if item.extra.get("first_page_only") else ""
        return f"Text: {len(item.text):,} characters.{part}"
    if reason := item.extra.get("unreadable"):
        return f"Note: not read, because {reason}."
    if not web.can_read(item):
        return "Note: not read, because it is a PDF."
    return "Text: not read yet."


def _clean(text: str) -> str:
    """Drop control characters, so fetched text cannot send codes to the terminal."""
    return CONTROL.sub(" ", text).strip()


def _clean_lines(text: str) -> str:
    """Like _clean, but keep line breaks and tabs."""
    return CONTROL_IN_LINES.sub(" ", text.replace("\r\n", "\n")).strip()


def _error(message: str) -> None:
    print(_clean(message), file=sys.stderr)
