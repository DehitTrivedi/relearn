# Session 3: Drive

Goal: store everything in Google Drive in the layout from the design.

Needs: session 2, for concepts.

## Build

- Sign in with my personal Google account and the `drive.file` scope only.
- Create the starter files and topic folders.
- Inbox: add new finds as rows, then read my answer of `keep`, `skip` or another topic. Read links I paste in.
- Sync: save what I keep, then update the Reading pack, Concepts and Concept map.
- Start a second Reading pack before the first reaches 800,000 characters.
- Dry run: list every change without making it.
- Rebuild the local index from Drive.

## Done when

- [ ] Running setup twice creates each file once.
- [ ] A row marked `keep` is saved, `skip` is not, and another topic name sends it there.
- [ ] A link I paste into the Inbox goes through the same steps.
- [ ] Running sync twice changes nothing the second time.
- [ ] My notes and Start here are never edited after they are created.
- [ ] The Reading pack keeps the same Doc ID after an update.
- [ ] A dry run makes no changes in Drive.
- [ ] After deleting `data/relearn.db`, a rebuild brings back the same items, topics and concepts.
- [ ] The code has no call that deletes or shares a file, and it refuses to write outside the Relearn folder.
- [ ] All tests pass without the network, and setup and sync have been tried once on the real Drive.
