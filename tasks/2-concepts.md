# Session 2: Concepts

Goal: turn saved sources into a clean list of concepts.

Needs: session 1, for the model router. I also need to label 10 sources by hand.

## Build

- Pull out concepts from a source, each with a passage that supports it.
- Compare each concept with the ones already saved.
- Decide if it is the same, part of, related or new.
- Check its size. It should take a few minutes to explain, and it should be possible to quiz on it.
- Check the "needs" links for loops.
- Mark unsure cases for the Inbox. Session 3 puts them there.
- A command that runs the concept test on the labelled sources and prints the scores.

## Done when

- [x] 10 sources are labelled by hand. 6 are for tuning and 4 are kept aside.
- [x] Every supporting passage is checked by code to be in the source text.
- [x] A "needs" link that would make a loop is refused.
- [ ] On the 4 sources kept aside:
  - [x] at least 90% of found concepts are worth keeping
  - [x] at least 80% of my listed concepts are found
  - [x] under 5% are duplicates
  - [ ] at least 90% are the same on a second run that does not use saved responses
- [x] The 4 sources kept aside were not used for tuning.
- [x] All tests pass without the network.

## Final test

Run once, on 2026-12-31, with DeepSeek V4.1 Flash. It cost $0.0216.

| Measure | Score | Target | Result |
| --- | --- | --- | --- |
| Worth keeping | 91% (21 of 23) | at least 90% | Met |
| Labels found | 89% (24 of 27) | at least 80% | Met |
| Duplicates | 0% (0 of 23) | under 5% | Met |
| Same on a second run | 83% | at least 90% | Missed |

The second run found 29 concepts, and the first found 23. The 4 sources kept aside have now been used, so they must not be used to fix this. That needs new ones.
