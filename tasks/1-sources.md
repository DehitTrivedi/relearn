# Session 1: Sources

Goal: find learning material beyond GitHub, and add a safe, cheap way to call models.

## Build

- Exa web search.
- A page reader that turns a web page into plain text, using Firecrawl.
- Papers from arXiv, Semantic Scholar and OpenAlex. The same paper from two places is saved once.
- YouTube search with video details, and transcripts where they are available.
- Courses, starting with MIT OCW and Coursera.
- A small OpenRouter model router. Model names live only in config. Responses are saved, so the same request is not paid for twice. There is a monthly cost limit.

Every source returns `SourceItem` records and saves them with the current `Store`.

## Done when

- [ ] Each source has a command that saves results, and `relearn show` lists them.
- [ ] A missing key gives a clear message that names the key.
- [ ] A rate limit or a failed page does not lose results that were already saved.
- [ ] The same paper found in two places is saved once.
- [ ] Asking a model the same thing twice makes one paid request.
- [ ] No request is sent if it could take the month's cost over the limit.
- [ ] Every saved link came from a source, not from a model.
- [ ] All tests pass without the network.
- [ ] Each source has been tried once by hand with a real key.
