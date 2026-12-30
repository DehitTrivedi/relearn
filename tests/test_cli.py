from pathlib import Path

import httpx
import pytest
from conftest import make_repo, make_tree

from relearn.cli import main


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
