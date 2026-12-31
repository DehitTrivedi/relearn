# Relearn

Relearn collects and organises learning material. Google Drive stores it. Claude, Gemini or NotebookLM teaches from it.

There is no server and no web app. The plan is for it to run on a Mac mini once a day.

## What works now

This is the first version. It can:

- Search GitHub for repos about a topic. It mixes the most starred repos, repos created in the last year, and "awesome" lists.
- Save each repo's README, stars, forks, last push, license, and the paths of its notebooks and docs.
- Pull arXiv, OpenReview, YouTube, MIT OCW and Coursera links out of the README.
- Search arXiv, Semantic Scholar and OpenAlex for papers. It also picks the papers that at least two of your saved repos link to. A paper found in several places is saved once. Only details and abstracts are saved, not PDFs.
- Search the web with Exa, and read the pages it finds with Firecrawl. The original link is always kept.
- Search YouTube, and make a transcript of the videos you choose.
- Find the concepts in a saved source, each with a passage and its original link.
- Show what is saved for a topic.
- Ask a model a question through OpenRouter, within a monthly spending limit.

What it finds is saved in a local file, `data/relearn.db`. Google Drive is not built yet. See [PLAN.md](PLAN.md).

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

For papers, arXiv needs no key. The other two keys are free:

- `OPENALEX_API_KEY`: [get one here](https://openalex.org/settings/api). OpenAlex is skipped without it.
- `SEMANTIC_SCHOLAR_API_KEY`: [ask for one here](https://www.semanticscholar.org/product/api#api-key-form). Without it, Semantic Scholar often refuses requests.

For web pages, both services need a key and have a free monthly allowance, checked 2026-12-30:

- `EXA_API_KEY`: [get one here](https://dashboard.exa.ai/api-keys). $10 of searches a month are free.
- `FIRECRAWL_API_KEY`: [get one here](https://www.firecrawl.dev/app/api-keys). 1,000 credits a month are free.

Relearn has no spending limit of its own for these two. Turn off auto top-up in both accounts, so they stop when the credit runs out.

For YouTube, both keys are free:

- `YOUTUBE_API_KEY`: make a key in the [Google Cloud console](https://console.cloud.google.com/apis/credentials), and turn on YouTube Data API v3 for its project.
- `GEMINI_API_KEY`: [get one here](https://aistudio.google.com/apikey). It is only used for transcripts. Make it in a project with billing off, so that it cannot be charged.

To ask models, put an [OpenRouter key](https://openrouter.ai/settings/keys) in `.env` as `OPENROUTER_API_KEY`. This one costs money.

## Try it

Run these from the repo folder:

```sh
relearn github "graph neural networks" --limit 9
relearn papers "graph neural networks" --limit 9
relearn show "graph neural networks"
```

For `github` and `papers`, `--limit` is the number to save, from 1 to 100. Running the same search again updates the saved copies and does not add repeats.

If GitHub's rate limit is reached, Relearn keeps what it has saved so far and says when to try again. If one paper source fails, Relearn says so and still saves papers from the others.

## Search and read web pages

```sh
relearn web "graph neural networks" --limit 9
relearn read "graph neural networks" --limit 5
```

`web` makes one Exa search and saves the links with a short extract. It costs $0.007, and shows the cost that Exa reports. GitHub, YouTube and paper sites are left out, because they have their own sources.

`read` sends saved pages that have no text yet to Firecrawl, and saves the text as Markdown. Each page uses 1 credit, or 2 if it turns out to be a PDF. Pages are only read once. Links that end in `.pdf` are skipped, and other PDFs are cut to their first page.

`--limit` is from 1 to 10 for both. If a page is gone or cannot be read, its link is still kept. A page that fails is tried on up to 3 runs.

## Find videos and make transcripts

```sh
relearn videos "graph neural networks" --limit 9
relearn transcript "https://www.youtube.com/watch?v=..."
```

`videos` saves each video's link, title, channel, date, length, views and description. `--limit` is from 1 to 50. YouTube allows 100 searches a day.

`transcript` asks Gemini to write down what is said in one saved video. Copy the link from `relearn show`. A model writes it, so it can contain mistakes, and the times in it are approximate. Text that only appears on screen is missed. Long videos are done in parts of about 30 minutes, up to 3 hours. If a part fails, run the same command again to carry on. The free tier allows 8 hours of video a day, and Google can use what is sent on it to improve its products.

YouTube does not allow keeping a video's details for over 30 days without refreshing them. Each `videos` run refreshes the older ones, and `show` hides any that are too old. The link and the transcript always stay.

## Ask a model

```sh
relearn ask "What is a graph neural network?"
relearn ask "What is a graph neural network?" --model sonnet
```

Your question is sent to OpenRouter and the company that runs the model. Relearn only uses companies that OpenRouter lists as not collecting data.

Relearn shows the cost and the month's total. Asking the same thing again shows the saved answer for free. Add `--fresh` to pay for a new one.

The limit is $10 a month, in UTC time. Before each request, Relearn works out the most it could cost, and does not send it if that could pass the limit. The spending record is in `data/models.db` in the Relearn folder, wherever you run it from. If you delete that file, Relearn forgets what it has spent. A second copy of the repo keeps its own record, so set a limit on the OpenRouter key too.

To change the limit or add a model, edit `MONTHLY_LIMIT_USD` or `MODELS` in `src/relearn/config.py`.

## Find concepts

```sh
relearn concepts "https://distill.pub/2021/gnn-intro"
relearn concepts "https://distill.pub/2021/gnn-intro" --yes
```

The first command shows how many requests it would send and the most they could cost, and sends nothing. The second one runs it. Copy the link from `relearn show`.

DeepSeek is used unless you choose Sonnet, which costs about 15 times more. The same choice works for `concept-test`:

```sh
relearn concepts "https://distill.pub/2021/gnn-intro" --model sonnet
```

A model suggests the concepts. Code then checks that each supporting passage is really in the source, and drops the concept if it is not. The model also compares each concept with the ones already saved. `relearn show` lists them with their passages and original links. For a video, the link opens at the right moment. Concepts that need a look are marked "Unsure", with the reason.

## Test the concepts

`labels/` has one file for each of 10 sources, with the concepts that a person listed by hand. The text of each source is in `data/label-texts/`, which is not in Git.

```sh
relearn concept-test
relearn concept-test --yes
relearn concept-test --score
```

The first command only shows the cost. The second runs the test on the 6 sources for tuning. Concepts that match no label by name are added to `labels/marks-tuning.txt`, where you mark each one. The third shows the scores, for free. Add `--twice` to the first two to check that a second run finds the same.

`--final` uses the 4 sources kept aside, and always runs twice. Use it only once tuning is done, and never change prompts or settings because of what it shows. Each final run is noted in `labels/final-runs.txt`.

## Run the tests

```sh
pytest
```

The tests use fake sources and never touch the network.

## More

- [docs/DESIGN.md](docs/DESIGN.md): how Relearn is meant to work
- [docs/RULES.md](docs/RULES.md): rules the code must follow
- [PLAN.md](PLAN.md): what to build next
