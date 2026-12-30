# Relearn

Relearn collects and organises learning material. Google Drive stores it. Claude, Gemini or NotebookLM teaches from it.

There is no server and no web app. The plan is for it to run on a Mac mini once a day.

## What works now

This is the first version. It can:

- Search GitHub for repos about a topic. It mixes the most starred repos, repos created in the last year, and "awesome" lists.
- Save each repo's README, stars, forks, last push, license, and the paths of its notebooks and docs.
- Pull arXiv, OpenReview, YouTube, MIT OCW and Coursera links out of the README.
- Show what is saved for a topic.

Everything is saved in a local file, `data/relearn.db`. Google Drive, other sources and concepts are not built yet. See [PLAN.md](PLAN.md).

## Setup

You need Python 3.11 or newer. Check with `python3 --version`.

```sh
git clone https://github.com/DehitTrivedi/relearn.git
cd relearn
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

You can use Relearn without any keys. GitHub allows 60 requests an hour without a token and 5,000 with one, and each repo takes two requests. To raise the limit, make a GitHub token with read access to public repos only, and put it in `.env` as `GITHUB_TOKEN`.

## Try it

Run these from the repo folder:

```sh
relearn github "graph neural networks" --limit 9
relearn show "graph neural networks"
```

`--limit` is the number of repos to save, from 1 to 100. Running the same search again updates the saved copies and does not add repeats.

If GitHub's rate limit is reached, Relearn keeps what it has saved so far and says when to try again.

## Run the tests

```sh
pytest
```

The tests use a fake GitHub and never touch the network.

## More

- [docs/DESIGN.md](docs/DESIGN.md): how Relearn is meant to work
- [docs/RULES.md](docs/RULES.md): rules the code must follow
- [PLAN.md](PLAN.md): what to build next
