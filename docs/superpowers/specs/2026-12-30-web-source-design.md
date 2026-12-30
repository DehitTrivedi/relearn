# Web search and page reader: design

Status: approved 2026-12-30. Part of [Session 1](../../../tasks/1-sources.md).

## Goal

Find web pages on a topic with Exa, and turn the saved pages into text with Firecrawl. The original link is always kept, so a citation in an AI answer or a search result can be followed back to its page.

## Not included

- Reading a link pasted in by hand. The Inbox adds this in Session 3.
- Reading whole PDFs.
- A monthly limit inside Relearn. Both services refuse requests when credit runs out. Auto top-up must be off in both accounts.
- YouTube and courses. These are later steps of Session 1.

## Approaches

| Approach | Trade-off |
| --- | --- |
| A. Search and read every result in one command | Simplest, but pays to read pages that may be skipped |
| B. Separate search and read commands | One more command, but the cost is controlled and a failed page can be retried without a new search |
| C. Let Exa return the full text, without Firecrawl | One less service, but reading a pasted link later needs a second Exa call |

Picked: B.

## Commands

- `relearn web "graph neural networks" --limit 9` makes one Exa search and saves the title, link, date, author and short extract of each result. The limit is 1 to 10.
- `relearn read "graph neural networks" --limit 5` sends saved web pages that have no text yet to Firecrawl, one at a time. The limit is 1 to 10.

`relearn show` lists the pages, their links, and whether each has been read.

## Links

- Every saved page keeps the exact link that Exa gave, as well as the tidied link used to spot repeats.
- Exa's own pages about papers (`exa.ai/library`) are left out, because they are not the original.
- If a page redirects, the final link is saved too. It never replaces the original.
- A page that is dead or cannot be read keeps its link.
- Links inside the page text are kept. Links to papers, videos and courses are also listed, as they are for READMEs.
- Links come only from Exa and Firecrawl, never from a model.

## Text

Firecrawl has no plain text format, so its Markdown is saved as it is. Only the main content is asked for. Fetched text is data, not instructions.

## Saving

- The search leaves out GitHub, YouTube and the paper sites (arXiv, DOI links, Semantic Scholar and OpenAlex), which have their own sources.
- Searching again updates a saved page's details, but never removes its text, links or reading result.
- A web result never replaces a saved item of another kind, such as a repo or paper. That item is only added to the topic.

## Limits, keys and failures

- `web` needs `EXA_API_KEY` and `read` needs `FIRECRAWL_API_KEY`. A missing or refused key is named.
- If a rate limit is reached or credit runs out, stop, say so, and keep what is saved. Never try again automatically.
- If one page fails, say so and carry on.
- Firecrawl reports success even when the page itself failed, so the page's own status is checked. A page that is gone is marked and not read again. A page with no text is also not read again. A page that failed for another reason is tried again on later runs, after the pages not tried yet, and at most 3 times in all.
- Links that end in `.pdf` are skipped. If another link turns out to be a PDF, only its first page is read.
- Keys go only in a header. They never appear in messages, saved items or Git.

## Cost

Checked in the official docs on 2026-12-30.

| Run | Uses | Free allowance |
| --- | --- | --- |
| `web` | $0.007. A real search on 2026-12-30 showed that extracts are not charged | $10 a month |
| `read`, 5 pages | 5 credits, or up to 10 if all are unexpected PDFs | 1,000 credits a month |

`web` shows the cost that Exa reports. `read` shows the credits it expects to have used, because Firecrawl does not report them. The Firecrawl free plan allows 10 page reads a minute.

## Tests

All tests use fake answers and never touch the network. Each service is also tried once by hand, after asking.
