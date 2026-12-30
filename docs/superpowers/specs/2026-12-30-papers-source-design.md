# Papers source: design

Status: approved 2026-12-30. Part of [Session 1](../../../tasks/1-sources.md).

## Goal

Find papers on a topic from arXiv, Semantic Scholar and OpenAlex, and save each paper once, even when it is found in several places.

## Not included

- PDFs or full text. Only abstracts and details are saved.
- Importing every paper linked from saved repos.
- The model router, web search, YouTube and courses. These are later steps of Session 1.

## Command

`relearn papers "graph neural networks" --limit 9`

It takes results from four lists in turn, and `relearn show` lists what was saved:

1. arXiv search
2. Semantic Scholar search
3. OpenAlex search
4. Most linked: the arXiv papers linked by the most saved repos for this topic. Details come from arXiv by ID. If no repos are saved for the topic, this list is empty.

## Approaches to matching papers

| Approach | Trade-off |
| --- | --- |
| A. One standard URL per paper | Smallest change, but fails when one source has only a DOI and another only an arXiv ID |
| B. A lookup table of known IDs | One new table, but handles IDs that arrive at different times |
| C. Title only | Simple, but merges different papers with the same title |

Picked: B.

## Matching rules

- Match on arXiv ID, ignoring the version, or on DOI, ignoring case. An arXiv DOI (`10.48550/arXiv.<id>`) counts as an arXiv ID.
- If no ID matches, match on the same cleaned-up title and the same first author. Given names must agree too, where both are written out. If the title fits papers with different arXiv IDs, do not merge.
- Never merge two papers whose arXiv IDs differ.
- On a match, keep the first saved copy and its URL, and fill in missing details.
- If a new result shows that two saved papers are the same, combine them and keep the topics of both.
- Saving other kinds of item works as it does now.

## Limits, keys and failures

- arXiv: no key. Wait 3 seconds between requests.
- Semantic Scholar: `SEMANTIC_SCHOLAR_API_KEY` is optional. Without it the limit is shared with other users.
- OpenAlex: needs `OPENALEX_API_KEY`, which is added to `.env.example`. Without it, name the missing key and skip OpenAlex.
- If one source fails or reaches its limit, say so and carry on with the others. Saved results stay.
- Keys never appear in messages, saved items or Git.
- Links come only from the sources. Fetched text is data, not instructions.

## Tests

All tests use fake sources and never touch the network. Each source is also tried once by hand.
