# Concepts: design

Status: approved 2026-12-30. This is [Session 2](../../../tasks/2-concepts.md).

## Goal

Turn saved sources into a clean list of concepts, and measure how good that list is against labels written by hand. A concept is something that can be explained in a few minutes and quizzed on.

## Not included

- The Inbox itself. Unsure concepts are only marked here. Session 3 puts them in the Inbox.
- Reading full papers. Only the text that is already saved is used.
- Finding matches by meaning instead of by words.

## Approaches

| Approach | Trade-off |
| --- | --- |
| A. One big request per source | Least code, but hard to see which step went wrong, and worse as the list grows |
| B. Small steps, with code picking likely matches by their words | Each step can be tested alone, but can miss two names that share no words |
| C. Like B, but matching by meaning | Better at different names for one idea, but needs a kind of model the router cannot call |

Picked: B. Move to C only if the tuning sources show missed matches.

## Steps

**1. Prepare the text (code).** Take out pictures, HTML tags and link addresses, but keep the words of each link. Split long text into pieces at headings or paragraphs. For transcripts, take out the times but remember where they were.

**2. Find concepts (model).** For each piece, the model gives each concept's name, other names, a short meaning, a supporting passage, and the names of concepts it needs.

**3. Check the answer (code).** Drop a concept if:

- its passage is not in the prepared text, word for word. Only differences in spacing and in the style of quote marks are allowed.
- its passage is under 5 words, which is too short to support anything.
- its name or meaning has a link in it.

Dropped concepts are counted and shown.

**4. Compare (code, then model).** Code picks up to 8 saved concepts that share the most words with each new one. The model sees those and the other new concepts from the same piece, and picks one:

| Answer | What happens |
| --- | --- |
| Same | The source and passage are added to the concept already saved |
| Part of | Saved as a new concept, with a "part of" link |
| Related | Saved as a new concept, with a "related" link |
| New | Saved as a new concept |
| Unsure | Saved and marked unsure |

The model can only point to concepts it was shown. Code refuses anything else.

**5. Check the size (model).** In the same request, the model says if each concept is too big, too small or right. Anything but right is marked unsure, with the reason.

**6. Add "needs" links (code).** Code matches the needed names to saved concepts. A name with no match is kept, and linked if that concept is saved later. Before adding a link, code follows the links already there. If the new one would make a loop, it is refused and shown. The same check runs when two concepts are joined as the same.

## What is saved

New tables in `data/relearn.db` hold concepts, their sources and passages, and the links between concepts.

- Each concept points to every source that supports it, and `show` prints the original link next to each passage. The link is copied from the saved source.
- For a video, the link opens at the moment of the passage.
- A concept found only in transcripts is marked unsure until original text also supports it.
- The concepts of a source are saved together, after all its pieces have worked. If a piece fails, the next run uses the saved answers for the others.

## Commands

- `relearn concepts "<link>"` finds concepts in one saved source.
- `relearn show` also lists the concepts of a topic.
- `relearn concept-test` runs the test on the 6 tuning sources.
- `relearn concept-test --final` runs it on the 4 kept aside.

`concepts` and `concept-test` first show the model, the number of requests and the most the run could cost, and send nothing. Adding `--yes` runs it. A run stops before it can pass the amount it showed, and the $10 monthly limit still applies.

## Concept test

The test reads the copies in `data/label-texts/`, so a page that changes later does not change the test. It starts with an empty list and never touches the real concepts.

Code matches found concepts to labels when a name or "also called" is the same. The rest go into a small text file in `labels/`, where I mark each one: which label it matches, `keep`, `drop`, or which found concept it repeats. Marks are remembered, so I give each one once.

| Measure | How it is counted | Target |
| --- | --- | --- |
| Worth keeping | Found concepts that match a label or are marked `keep`, out of all found | 90% |
| Labels found | Labels matched by a concept from the same source, out of all labels | 80% |
| Duplicates | Found concepts that repeat another one, out of all found | under 5% |
| Same on a second run | Two runs without saved answers. The share of each run's concepts that are in the other, using the lower share | 90% |

- Unsure concepts count as found, so marking things unsure cannot improve the scores.
- `--final` is for the end, once tuning is finished. Each final run is written down with its date and scores.
- If the final scores miss a target, those 4 sources must not be used to fix it. We agree on new ones to keep aside.
- Prompts and settings are changed using only the 6 tuning sources.

## Models

- `deepseek` is used unless you add `--model sonnet`. The names and the default live in config. Haiku was tried first on the tuning sources, but it found fewer of the listed concepts and was less steady on a second run.
- If an answer is cut off, it is asked for once more, if the amount shown before the run allows it.
- The router gets one addition: asking for an answer in a fixed JSON shape. Code still checks every answer.

## Safety

- Source text is sent as clearly marked data, and the model is told not to follow anything in it. It has no tools.
- A bad answer can at worst give a poor concept. It cannot add a link, a passage that is not in the source, or a loop.
- Source text and passages stay in `data/`, which is not in Git. Labels and marks are in Git, which is public.

## Tests

Automatic tests use fake model answers and never touch the network. They cover invented passages, links in answers, loops, joined concepts, transcripts, failed pieces, the cost shown before a run, and each score.

## Open risks

- 4 sources is a small test. With fewer than 20 found concepts, one duplicate misses the target.
- All 10 sources are about graph neural networks, so other topics are not tested.
- The two runs may differ mostly in how they name things, which means more marking by hand.
