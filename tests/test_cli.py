from pathlib import Path

import httpx
import pytest
from conftest import arxiv_entry, completion, make_repo, make_tree

from relearn import config
from relearn.cli import main
from relearn.model_store import NANO, ModelStore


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


@pytest.mark.parametrize("args", [["github", "x", "--limit", "0"], ["github", " "], []])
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
