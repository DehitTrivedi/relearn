import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from conftest import arxiv_entry, completion, make_repo, make_tree, make_video, scraped, spoken

from relearn import config
from relearn.cli import main
from relearn.model_store import NANO, ModelStore
from relearn.store import Store


def test_github_then_show(github, capsys):
    github.starred = [make_repo(1), make_repo(2, license=None)]
    github.readmes["owner/repo-1"] = "https://arxiv.org/abs/1706.03762 https://youtu.be/abc"
    github.trees["owner/repo-1"] = make_tree(*(f"n{i}.ipynb" for i in range(5)))
    assert main(["github", "Graphs", "--limit", "2"], github.transport) == 0
    assert "2 new, 0 updated." in capsys.readouterr().out
    assert Path("data/relearn.db").is_file()

    assert main(["show", "graphs"]) == 0
    out = capsys.readouterr().out
    assert "1. owner/repo-1\n   https://github.com/owner/repo-1\n" in out
    assert "1,001 stars, 1 forks, last push 2026-05-06, license: MIT" in out
    assert "Links: 1 arXiv, 1 YouTube" in out
    assert "Notebooks: n0.ipynb, n1.ipynb, n2.ipynb, and 2 more" in out
    assert "license: none found" in out
    assert "Note: this repo has no README." in out


def test_second_run_updates(github, capsys):
    github.starred = [make_repo(1)]
    main(["github", "graphs"], github.transport)
    main(["github", "graphs"], github.transport)
    assert "0 new, 1 updated." in capsys.readouterr().out


def test_rate_limit_keeps_what_was_saved(github, capsys):
    github.starred = [make_repo(1), make_repo(2)]
    github.overrides["/repos/owner/repo-2/readme"] = httpx.Response(429, headers={"retry-after": "60"})
    assert main(["github", "graphs"], github.transport) == 1
    captured = capsys.readouterr()
    assert "1 new, 0 updated." in captured.out
    assert "Try again after" in captured.err
    assert "Set GITHUB_TOKEN" in captured.err
    assert main(["show", "graphs"]) == 0


def test_token_is_read_from_env_file(github):
    Path(".env").write_text('# keys\nGITHUB_TOKEN="from-file"\nEXA_API_KEY=\n')
    main(["github", "graphs"], github.transport)
    assert github.requests[0].headers["authorization"] == "Bearer from-file"


def test_show_with_nothing_saved(github, capsys):
    assert main(["show", "graphs"]) == 1
    assert 'Nothing saved for "graphs"' in capsys.readouterr().err
    assert not Path("data").exists()

    github.starred = [make_repo(1)]
    main(["github", "trees"], github.transport)
    assert main(["show", "graphs"]) == 1
    assert "Saved topics: trees" in capsys.readouterr().err


def test_fetched_text_cannot_control_the_terminal(github, capsys):
    github.starred = [make_repo(1, description="bad \x1b[2J text\nnext")]
    main(["github", "graphs"], github.transport)
    main(["show", "graphs"])
    out = capsys.readouterr().out
    assert "\x1b" not in out
    assert "bad  [2J text next" in out


@pytest.mark.parametrize("args", [
        ["github", "x", "--limit", "0"],
        ["web", "x", "--limit", "11"],
        ["read", "x", "--limit", "11"],
        ["videos", "x", "--limit", "51"],
        ["transcript"],
        ["github", " "],
        [],
    ])
def test_bad_arguments(args):
    with pytest.raises(SystemExit) as caught:
        main(args)
    assert caught.value.code == 2


def work(number, **changes):
    return {"id": f"https://openalex.org/W{number}", "title": f"Work {number}"} | changes


def test_papers_then_show(papers, capsys):
    names = ["Ann One", "Bob Two", "Cy Three", "Di Four", "Ed Five"]
    papers.openalex = [
        work(
            1,
            doi="10.1000/a",
            cited_by_count=1234,
            publication_date="2016-09-09",
            authorships=[{"author": {"display_name": name}} for name in names],
        )
    ]
    assert main(["papers", "Graphs"], papers.transport) == 0
    out = capsys.readouterr().out
    assert "Saved Work 1\n" in out
    assert "1 new, 0 updated." in out

    assert main(["show", "graphs"]) == 0
    out = capsys.readouterr().out
    assert "1. Work 1\n   https://doi.org/10.1000/a\n" in out
    assert "Ann One, Bob Two, Cy Three, and 2 more" in out
    assert "2016, 1,234 citations" in out

    main(["papers", "graphs"], papers.transport)
    assert "0 new, 1 updated." in capsys.readouterr().out


def test_same_paper_from_two_sources_counts_once(papers, capsys):
    papers.arxiv = [arxiv_entry("1609.02907", "Same")]
    papers.scholar = [{"paperId": "p1", "title": "Same", "externalIds": {"ArXiv": "1609.02907"}}]
    papers.openalex = [work(1), work(2)]
    assert main(["papers", "graphs", "--limit", "2"], papers.transport) == 0
    out = capsys.readouterr().out
    assert out.count("Saved Same") == 1
    assert "Saved Work 1" in out
    assert "Work 2" not in out
    assert "2 new, 0 updated." in out


def test_papers_joined_during_a_run_do_not_use_up_the_limit(papers, capsys):
    papers.arxiv = [arxiv_entry("1609.02907", "Preprint"), arxiv_entry("1801.00001", "Other")]
    papers.scholar = [{"paperId": "p1", "title": "Journal", "externalIds": {"DOI": "10.1000/a"}}]
    both = {"arxiv": "https://arxiv.org/abs/1609.02907"}
    papers.openalex = [work(1, doi="10.1000/a", ids=both)]
    # The third result joins the first two, which leaves room for one more.
    assert main(["papers", "graphs", "--limit", "3"], papers.transport) == 0
    assert "2 new, 0 updated." in capsys.readouterr().out


def test_one_source_failing_keeps_the_rest(papers, capsys):
    papers.arxiv = [arxiv_entry("1609.02907", "Kept")]
    papers.overrides["api.semanticscholar.org"] = httpx.Response(429)
    assert main(["papers", "graphs"], papers.transport) == 1
    captured = capsys.readouterr()
    assert "Saved Kept" in captured.out
    assert "1 new, 0 updated." in captured.out
    assert "Semantic Scholar limit reached" in captured.err


def test_missing_openalex_key(papers, capsys, monkeypatch):
    monkeypatch.delenv("OPENALEX_API_KEY")
    papers.arxiv = [arxiv_entry("1609.02907")]
    assert main(["papers", "graphs"], papers.transport) == 0
    assert "OPENALEX_API_KEY" in capsys.readouterr().err
    assert papers.asked("api.openalex.org") == []


def test_most_linked_papers_are_included(github, papers, capsys):
    github.starred = [make_repo(1), make_repo(2)]
    for name in ("owner/repo-1", "owner/repo-2"):
        github.readmes[name] = "https://arxiv.org/abs/1706.03762"
    main(["github", "graphs"], github.transport)
    papers.by_id = [arxiv_entry("1706.03762", "Linked")]
    assert main(["papers", "graphs"], papers.transport) == 0
    assert "Saved Linked" in capsys.readouterr().out


def test_no_saved_repos(papers):
    papers.arxiv = [arxiv_entry("1609.02907")]
    main(["papers", "graphs"], papers.transport)
    assert [r for r in papers.asked("export.arxiv.org") if "id_list" in r.url.params] == []


def test_papers_with_no_results(papers, capsys):
    assert main(["papers", "graphs"], papers.transport) == 0
    assert "0 new, 0 updated." in capsys.readouterr().out


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "key")


def test_ask(models, key, capsys):
    models.answer = completion("One\n\nTwo")
    assert main(["ask", "What is a graph?"], models.transport) == 0
    out = capsys.readouterr().out
    assert out == "One\n\nTwo\n\nCost $0.0004. This month: $0.0004 of $10.00.\n"
    assert Path("data/models.db").is_file()


def test_ask_again_uses_saved_answer(models, key, capsys):
    main(["ask", "What is a graph?"], models.transport)
    capsys.readouterr()
    assert main(["ask", "What is a graph?"], models.transport) == 0
    assert "Saved answer, no cost. This month: $0.0004 of $10.00." in capsys.readouterr().out
    assert len(models.requests) == 1
    main(["ask", "What is a graph?", "--fresh"], models.transport)
    assert len(models.requests) == 2


def test_ask_another_model(models, key):
    main(["ask", "What is a graph?", "--model", "sonnet"], models.transport)
    assert b"anthropic/claude-sonnet-5.6" in models.requests[0].content


def test_ask_rounds_small_costs_up(models, key, capsys):
    models.answer = completion(cost=0.00000012)
    main(["ask", "Hi"], models.transport)
    assert "Cost $0.0001. This month: $0.0001 of" in capsys.readouterr().out


def test_ask_without_key(models, capsys):
    assert main(["ask", "What is a graph?"], models.transport) == 1
    assert "OPENROUTER_API_KEY" in capsys.readouterr().err
    assert models.requests == []


def test_ask_over_limit(models, key, capsys):
    with ModelStore("data/models.db", 10 * NANO) as store:
        store.reserve("other", 10 * NANO)
    assert main(["ask", "What is a graph?"], models.transport) == 1
    err = capsys.readouterr().err
    assert "$10.0000 of this month's $10.00 limit is already used" in err
    assert models.requests == []


def test_ask_when_model_fails(models, key, capsys):
    models.answer = httpx.Response(429)
    assert main(["ask", "What is a graph?"], models.transport) == 1
    assert "OpenRouter limit reached" in capsys.readouterr().err


def test_ask_cleans_control_characters(models, key, capsys):
    models.answer = completion("a\x1b[31mb\tc\r\nd\n    e")
    main(["ask", "Hi"], models.transport)
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\r" not in out
    assert out.startswith("a [31mb\tc\nd\n    e\n")


def test_spending_record_does_not_depend_on_the_current_folder():
    repo = Path(__file__).resolve().parents[1]
    assert config.DEFAULT_MODEL_DB == repo / "data" / "models.db"


def test_ask_shows_a_cut_off_answer_and_its_cost(models, key, capsys):
    models.answer = completion("Half an", reason="length")
    assert main(["ask", "Hi"], models.transport) == 1
    captured = capsys.readouterr()
    assert captured.out == "Half an\n"
    assert "cut off" in captured.err
    assert "This month: $0.0004 of $10.00." in captured.err


A, B, C = (f"https://example.com/{name}" for name in "abc")


def test_web_read_then_show(web, capsys):
    exact = "https://example.com/Guide/?utm_source=x#part-2"
    web.found = [
        {
            "url": exact,
            "title": "A guide",
            "author": "Ann",
            "publishedDate": "2026-01-02T00:00:00.000Z",
            "highlights": ["An extract."],
        }
    ]
    assert main(["web", "Graphs"], web.transport) == 0
    out = capsys.readouterr().out
    assert "Saved A guide" in out
    assert "1 new, 0 updated. Exa cost $0.0070." in out
    assert web.searches[0]["numResults"] == 9
    assert web.read == []
    main(["show", "graphs"])
    out = capsys.readouterr().out
    assert f"1. A guide\n   {exact}\n   Ann\n   2026-01-02\n   An extract.\n" in out
    assert "Text: not read yet." in out
    assert "license" not in out

    web.pages[exact] = scraped("See https://arxiv.org/abs/1609.02907", url="https://new.example/guide")
    assert main(["read", "graphs"], web.transport) == 0
    out = capsys.readouterr().out
    assert "Read A guide" in out
    assert "1 read, 0 not read. About 1 Firecrawl credits used." in out
    assert web.read == [exact]
    main(["show", "graphs"])
    out = capsys.readouterr().out
    assert f"{exact}\n   Moved to: https://new.example/guide\n" in out
    assert "Links: 1 arXiv" in out
    assert "Text: 36 characters." in out


def test_pages_are_only_read_once(web, capsys):
    web.find(A)
    main(["web", "graphs"], web.transport)
    main(["read", "graphs"], web.transport)
    main(["web", "graphs"], web.transport)
    assert "0 new, 1 updated." in capsys.readouterr().out
    assert main(["read", "graphs"], web.transport) == 0
    assert "Nothing left to read. No credits used." in capsys.readouterr().out
    assert web.read == [A]


@pytest.mark.parametrize(("command", "name"), [("web", "EXA_API_KEY"), ("read", "FIRECRAWL_API_KEY")])
def test_missing_web_keys(web, capsys, monkeypatch, command, name):
    monkeypatch.delenv(name)
    assert main([command, "graphs"], web.transport) == 1
    assert f"Set {name} in .env" in capsys.readouterr().err
    assert web.searches == web.read == []


def test_failed_search(web, capsys):
    web.search_answer = httpx.Response(402)
    assert main(["web", "graphs"], web.transport) == 1
    assert "Exa is out of credit" in capsys.readouterr().err


def test_read_with_no_pages(web, capsys):
    assert main(["read", "graphs"], web.transport) == 1
    assert 'Run: relearn web "graphs"' in capsys.readouterr().err
    assert not Path("data").exists()


def test_one_bad_page_does_not_stop_the_rest(web, capsys):
    web.find(A, B, C)
    web.pages = {A: scraped("Blocked", 403), B: scraped("Not found", 404)}
    main(["web", "graphs"], web.transport)
    assert main(["read", "graphs"], web.transport) == 1
    captured = capsys.readouterr()
    assert f"Could not read {A}. The page answered with status 403." in captured.err
    assert f"Could not read {B}. Its link is kept, but the page is gone (status 404)." in captured.err
    assert "1 read, 2 not read. About 2 Firecrawl credits used." in captured.out
    main(["show", "graphs"])
    out = capsys.readouterr().out
    assert all(link in out for link in (A, B, C))
    assert "Note: not read, because the page is gone (status 404)." in out


@pytest.mark.parametrize("status", [401, 402, 429])
def test_reading_stops_and_keeps_what_was_read(web, capsys, status):
    web.find(A, B, C)
    web.pages[B] = httpx.Response(status)
    main(["web", "graphs"], web.transport)
    assert main(["read", "graphs"], web.transport) == 1
    assert web.read == [A, B]
    assert "1 read, 2 not read." in capsys.readouterr().out

    web.pages = {}
    assert main(["read", "graphs"], web.transport) == 0
    assert web.read == [A, B, B, C]


def test_failing_pages_go_last_and_are_given_up_on(web, capsys):
    web.find(A, B)
    web.pages[A] = scraped("Broken", 500)
    main(["web", "graphs"], web.transport)
    for _ in range(5):
        main(["read", "graphs", "--limit", "1"], web.transport)
    assert web.read == [A, B, A, A]
    capsys.readouterr()
    main(["show", "graphs"])
    note = "Note: not read, because reading it failed 3 times. The page answered with status 500."
    assert note in capsys.readouterr().out


def test_pdf_links_are_not_read(web, capsys):
    web.find("https://example.com/paper.pdf")
    main(["web", "graphs"], web.transport)
    assert main(["read", "graphs"], web.transport) == 0
    assert web.read == []
    main(["show", "graphs"])
    out = capsys.readouterr().out
    assert "https://example.com/paper.pdf" in out
    assert "Note: not read, because it is a PDF." in out


def test_every_link_to_a_page_is_shown(web, capsys):
    web.find(A)
    main(["web", "graphs"], web.transport)
    web.find(f"{A}#more")
    main(["web", "graphs"], web.transport)
    main(["show", "graphs"])
    assert f"{A}\n   Also found at: {A}#more\n" in capsys.readouterr().out


def test_pages_with_hash_routes_are_kept_apart(web, capsys):
    web.find("https://example.com/#/1", "https://example.com/#/2")
    main(["web", "graphs"], web.transport)
    assert "2 new, 0 updated." in capsys.readouterr().out


def test_search_is_not_paid_for_if_it_cannot_be_saved(web, tmp_path):
    bad = tmp_path / "notes.txt"
    bad.write_text("This is not a database. " * 50)
    with pytest.raises(sqlite3.DatabaseError):
        main(["web", "graphs", "--db", str(bad)], web.transport)
    assert web.searches == []


VIDEO = "https://www.youtube.com/watch?v=abc"


def length(text):
    return {"contentDetails": {"duration": text}}


def test_videos_transcript_then_show(videos, capsys):
    videos.add(make_video("abc", description="About graphs. https://arxiv.org/abs/1609.02907"))
    assert main(["videos", "Graphs"], videos.transport) == 0
    out = capsys.readouterr().out
    assert "Saved Video abc" in out
    assert "1 new, 0 updated." in out
    main(["show", "graphs"])
    out = capsys.readouterr().out
    assert f"1. Video abc\n   {VIDEO}\n   A channel\n   2026-01-02, 12:34, 1,234 views\n" in out
    assert "Links: 1 arXiv" in out
    assert "Transcript: none yet." in out

    videos.said = [spoken("[0:00] See https://made-up.example/x and https://arxiv.org/abs/2001.00001")]
    assert main(["transcript", "https://youtu.be/abc?t=5"], videos.transport) == 0
    assert "Saved a transcript of" in capsys.readouterr().out
    assert videos.pieces == [(VIDEO, "0s", "754s")]
    main(["videos", "graphs"], videos.transport)
    assert "0 new, 1 updated." in capsys.readouterr().out
    main(["show", "graphs"])
    out = capsys.readouterr().out
    assert "written by gemini-helium, so it may contain mistakes." in out
    assert "Links: 1 arXiv" in out

    assert main(["transcript", VIDEO], videos.transport) == 0
    assert "Nothing was sent" in capsys.readouterr().out
    assert len(videos.pieces) == 1


@pytest.mark.parametrize(
    ("args", "name"),
    [(["videos", "graphs"], "YOUTUBE_API_KEY"), (["transcript", VIDEO], "GEMINI_API_KEY")],
)
def test_missing_video_keys(videos, capsys, monkeypatch, args, name):
    monkeypatch.delenv(name)
    assert main(args, videos.transport) == 1
    assert f"Set {name} in .env" in capsys.readouterr().err


def test_transcript_carries_on_after_a_failure(videos, capsys):
    videos.add(make_video("abc", **length("PT1H10M")))
    main(["videos", "graphs"], videos.transport)
    videos.said = [spoken("[0:00] One"), httpx.Response(429)]
    assert main(["transcript", VIDEO], videos.transport) == 1
    assert "Finished parts are saved." in capsys.readouterr().err
    main(["show", "graphs"])
    assert "Only up to 30:00 so far." in capsys.readouterr().out

    videos.said = [spoken("[0:00] Two"), spoken("[0:00] Three")]
    assert main(["transcript", VIDEO], videos.transport) == 0
    assert [piece[1:] for piece in videos.pieces] == [
        ("0s", "1800s"),
        ("1800s", "3600s"),
        ("1800s", "3600s"),
        ("3600s", "4200s"),
    ]
    with Store("data/relearn.db") as store:
        assert store.items("graphs")[0].text == "[0:00] One\n[30:00] Two\n[1:00:00] Three"


@pytest.mark.parametrize(
    ("video", "message"),
    [
        (make_video("abc", **length("P0D")), "live or has not started"),
        (make_video("abc", **length("PT3H1S")), "over 3 hours"),
    ],
)
def test_videos_that_cannot_be_transcribed(videos, capsys, video, message):
    videos.add(video)
    main(["videos", "graphs"], videos.transport)
    assert main(["transcript", VIDEO], videos.transport) == 1
    assert message in capsys.readouterr().err
    assert videos.pieces == []


def test_transcript_needs_a_saved_video(videos, capsys):
    assert main(["transcript", VIDEO], videos.transport) == 1
    assert "not saved yet" in capsys.readouterr().err
    assert not Path("data").exists()
    videos.add(make_video("other"))
    main(["videos", "graphs"], videos.transport)
    assert main(["transcript", VIDEO], videos.transport) == 1
    assert "not saved yet" in capsys.readouterr().err
    for link in ("https://example.com/a", "https://www.youtube.com/@channel", "abc"):
        assert main(["transcript", link], videos.transport) == 1
        assert "not a link to a YouTube video" in capsys.readouterr().err


def test_silent_video(videos, capsys):
    videos.add(make_video("abc"))
    main(["videos", "graphs"], videos.transport)
    videos.said = [spoken("(no speech)")]
    assert main(["transcript", VIDEO], videos.transport) == 0
    main(["show", "graphs"])
    assert "Transcript: nobody speaks in this video." in capsys.readouterr().out


def age(days):
    """Make every saved item older."""
    with Store("data/relearn.db") as store:
        for item in store.videos_before(datetime.now(UTC) + timedelta(days=1)):
            old = item.model_copy(update={"fetched_at": item.fetched_at - timedelta(days=days)})
            store.save_video(old, None)


def test_old_details_are_hidden(videos, capsys):
    videos.add(make_video("abc", description="Words"))
    main(["videos", "graphs"], videos.transport)
    main(["transcript", VIDEO], videos.transport)
    age(31)
    capsys.readouterr()
    main(["show", "graphs"])
    out = capsys.readouterr().out
    assert f"1. YouTube video\n   {VIDEO}\n" in out
    assert "over 30 days old" in out
    assert "Transcript: 13 characters" in out
    assert not any(detail in out for detail in ("Video abc", "views", "Words", "12:34", "A channel"))


def test_old_details_are_refreshed_and_removed_videos_keep_their_link(videos, capsys):
    videos.add(make_video("abc"), make_video("lost"))
    main(["videos", "graphs"], videos.transport)
    main(["transcript", "https://youtu.be/lost"], videos.transport)
    age(21)
    del videos.videos["lost"]
    videos.add(make_video("new"))
    videos.details = []
    capsys.readouterr()
    assert main(["videos", "trees"], videos.transport) == 0
    out = capsys.readouterr().out
    assert "1 new, 0 updated." in out
    assert "Refreshed the details of 1 older videos." in out
    assert "1 older videos are no longer on YouTube" in out
    assert videos.details == [["new"], ["abc", "lost"]]

    main(["show", "graphs"])
    out = capsys.readouterr().out
    assert "1. Video abc" in out
    assert "2. YouTube video\n   https://www.youtube.com/watch?v=lost\n" in out
    assert "Video lost" not in out
    assert "Note: this video is no longer on YouTube." in out
    assert "Transcript: 13 characters" in out
    videos.details = []
    main(["videos", "trees"], videos.transport)
    assert videos.details == [["new"]]


def test_refresh_still_runs_when_the_search_fails(videos, capsys):
    videos.add(make_video("abc"))
    main(["videos", "graphs"], videos.transport)
    age(31)
    videos.search_answer = httpx.Response(429)
    capsys.readouterr()
    assert main(["videos", "graphs"], videos.transport) == 1
    captured = capsys.readouterr()
    assert "Refreshed the details of 1 older videos." in captured.out
    assert "limit reached" in captured.err


def test_unreadable_details_do_not_mark_a_video_as_gone(videos, capsys):
    videos.add(make_video("abc"))
    main(["videos", "graphs"], videos.transport)
    age(21)
    videos.found = []
    videos.videos["abc"] = make_video("abc", statistics={"viewCount": "n/a"})
    capsys.readouterr()
    main(["videos", "graphs"], videos.transport)
    main(["show", "graphs"])
    out = capsys.readouterr().out
    assert "1. Video abc" in out
    assert "no longer on YouTube" not in out


def test_each_batch_of_refreshed_videos_is_saved(videos, capsys):
    videos.add(*(make_video(f"v{n}") for n in range(50)))
    main(["videos", "graphs", "--limit", "50"], videos.transport)
    videos.add(make_video("last"))
    main(["videos", "graphs"], videos.transport)
    age(21)
    videos.found, videos.details, videos.fail_after = [], [], 1
    assert main(["videos", "graphs"], videos.transport) == 1
    assert [len(ids) for ids in videos.details] == [50, 1]
    with Store("data/relearn.db") as store:
        old = store.videos_before(datetime.now(UTC) - timedelta(days=20))
    assert [video.extra["video_id"] for video in old] == ["last"]


def test_video_that_became_shorter_is_finished(videos, capsys):
    videos.add(make_video("abc", **length("PT1H")))
    main(["videos", "graphs"], videos.transport)
    videos.said = [spoken("[0:00] One\n[29:00] More"), httpx.Response(429)]
    main(["transcript", VIDEO], videos.transport)
    videos.add(make_video("abc", **length("PT29M")))
    main(["videos", "graphs"], videos.transport)
    assert main(["transcript", VIDEO], videos.transport) == 0
    assert len(videos.pieces) == 2
    capsys.readouterr()
    main(["show", "graphs"])
    assert "so far" not in capsys.readouterr().out


def test_transcript_that_ends_early_gives_a_warning(videos, capsys):
    videos.add(make_video("abc", **length("PT30M")))
    main(["videos", "graphs"], videos.transport)
    videos.said = [spoken("[0:00] One\n[9:30] Two")]
    assert main(["transcript", VIDEO], videos.transport) == 0
    assert "No speech was found at the end of 0:00 to 30:00." in capsys.readouterr().err


def test_broken_characters_in_a_topic(videos):
    videos.add(make_video("abc"))
    assert main(["videos", "graphs \udcff"], videos.transport) == 0
