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

- [ ] 10 sources are labelled by hand. 6 are for tuning and 4 are kept aside.
- [ ] Every supporting passage is checked by code to be in the source text.
- [ ] A "needs" link that would make a loop is refused.
- [ ] On the 4 sources kept aside:
  - [ ] at least 90% of found concepts are worth keeping
  - [ ] at least 80% of my listed concepts are found
  - [ ] under 5% are duplicates
  - [ ] at least 90% are the same on a second run that does not use saved responses
- [ ] The 4 sources kept aside were not used for tuning.
- [ ] All tests pass without the network.
