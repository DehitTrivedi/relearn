# Design

This is the full design. Only the GitHub source, the papers source, web search, the page reader, the YouTube source, the model router, concepts and the local index are built so far. [PLAN.md](../PLAN.md) lists the rest.

## What Relearn is

Relearn collects and organises learning material. Google Drive stores it. Claude, Gemini or NotebookLM teaches from it. There is no server, web app or podcast feature. It runs on a Mac mini once a day.

## Drive layout

```
Relearn/
  00 Start here (Doc)     how any AI should teach me
  01 Concept map (Doc)    every concept and what it needs first
  02 Review list (Sheet)  what to review and when
  03 Inbox (Sheet)        new finds, and links I paste in
  <Topic>/                about 10 to 20 broad topics
    Concepts (Doc)        each idea in plain words, needs, sources
    Reading pack (Doc)    text and links from all sources
    My notes (Doc)        my own words
    Sources/              PDFs, articles, transcripts
```

## Flow

1. Relearn finds something and adds a row to the Inbox. I can also paste in a link.
2. I type `keep`, `skip` or the name of another topic.
3. Relearn saves what I keep.
4. It updates the topic's Reading pack and Concepts.
5. It adds new concepts to the Review list.

## Files

- Relearn creates My notes and Start here once and never edits them again.
- Relearn always updates the same Reading pack Doc. NotebookLM cannot watch a folder, but it follows changes to a Doc it already has.
- Relearn starts a second Reading pack before the first reaches 800,000 characters.
- Each source is saved once, in its main topic. Other topics link to it.

## Concepts

A concept is something that can be explained in a few minutes and quizzed on.

For each source, Relearn takes these steps:

1. Pull out concepts, each with a passage that supports it.
2. Compare each one with the concepts already saved.
3. Decide if it is the same, part of, related or new.
4. Check that it is the right size.
5. Check the "needs" links for loops.

Unsure cases are marked. Once the Inbox exists, they go there.

The details are in the [concepts design](superpowers/specs/2026-12-30-concepts-design.md).

### Concept test

I label 10 sources by hand. Relearn is tuned on 6 of them, and 4 are kept aside for the final check. The targets are:

| Measure | Target |
| --- | --- |
| Found concepts worth keeping | 90% |
| My listed concepts that are found | 80% |
| Duplicates | under 5% |
| Same result on a second run | 90% |

## Local index

SQLite on the Mac mini is only an index. It must be possible to rebuild it from Drive.

Drive is not connected yet, so for now `data/relearn.db` is the only copy of what has been found. Running the same searches again will fill it again, but results may change.

What models have cost, and their saved answers, are in `data/models.db`. That file is not part of the index and cannot be rebuilt.

## Google access

Relearn uses my personal Google account and the narrow `drive.file` scope. With this scope it can only see files that it created, or that I opened with it. A PDF I drop into a folder by hand will not be visible to Relearn. Links should go in through the Inbox.

## GitHub source

Relearn uses the official REST API and does not scrape pages.

- It runs three searches for a topic: most starred, created in the last year, and "awesome" lists.
- It takes one result from each search in turn, so old popular repos do not hide new ones. Repeats are removed.
- For each repo it reads the README and the list of files. It never downloads or runs the code.
- It saves up to 50 notebook paths and 50 doc paths for each repo, and the full count of each.
- A missing README, an empty repo, or a file list cut short by GitHub is recorded with the repo and shown by `relearn show`.
- On a rate limit it stops, keeps what is saved, and says when to try again.
