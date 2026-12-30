# YouTube Source Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `relearn videos "<topic>"` saves YouTube videos, and `relearn transcript "<link>"` saves a transcript of one.

**Architecture:** `sources/youtube.py` turns the YouTube Data API's answers into `SourceItem` records. `transcripts.py` asks Gemini for one piece of a video at a time. The store replaces a video's details but keeps its link and transcript.

**Tech Stack:** Python 3.11+, httpx, pydantic, SQLite, pytest. No new dependencies.

**Spec:** [2026-12-30-youtube-source-design.md](../specs/2026-12-30-youtube-source-design.md)

## Global Constraints

- Tests never use the network. Tests must also clear `YOUTUBE_API_KEY` and `GEMINI_API_KEY`.
- Every video keeps its link. Links never come from a transcript.
- Keys go only in headers, never in URLs, messages, saved items or Git.
- The model's name lives only in `config.py`.
- Nothing is tried again automatically. Existing commands behave as they do now.

## Review Focus

- Finding or refreshing a video must not remove its transcript (Task 1).
- A piece that was cut off must not be saved as if it were whole (Task 2).
- Times in later pieces may count from the start of the piece, and must still be right for the video (Task 2).
- Google refuses a bad key with status 400, not 401 (Tasks 1 and 2).
- A live or upcoming video has no fixed length, so it cannot be transcribed yet (Task 3).

---

### Task 1: Find and save videos

**Files:** Create `src/relearn/sources/youtube.py`; modify `src/relearn/store.py`; test `tests/test_youtube.py`, `tests/test_store.py`

**Produces:**
- `YouTubeError(Exception)`, `make_client(transport=None)`, `is_bad_key(response) -> bool`
- `YouTubeSource(client, key)` with `search(topic, limit) -> list[SourceItem]` and `details(ids: list[str]) -> list[SourceItem]`
- `gone(item: SourceItem) -> SourceItem`: only the link, video ID and `extra["unavailable"]`
- Items: `source="youtube"`, `kind="video"`, `metrics={"views": n}`, `authors=[channel]`, `extra` with `pages`, `found_by`, `video_id`, `seconds`, `is_live`, `description`
- `Store.save_video(item, topic: str | None) -> bool`: with no topic, only updates
- `Store.videos_before(cutoff: datetime) -> list[SourceItem]`

- [ ] Write failing tests for both requests, all fields, hidden views, order, lengths, more than 50 IDs, each error, and the store keeping transcripts.
- [ ] Run them and see them fail. Implement. Run `pytest`: all pass.
- [ ] Commit: `Add YouTube search`

### Task 2: Ask Gemini for a piece

**Files:** Create `src/relearn/transcripts.py`; modify `src/relearn/config.py`, `src/relearn/store.py`; test `tests/test_transcripts.py`, `tests/test_store.py`

**Produces:**
- `TRANSCRIPT_MODEL = "gemini-helium"` in config
- `TranscriptError(Exception)`, `make_client(transport=None)` with a 10 minute timeout
- `Transcriber(client, key)` with `piece(link: str, start: int, end: int) -> str`, empty if nobody speaks
- `pieces(start: int, seconds: int) -> list[tuple[int, int]]`: 30 minutes each, with a last bit under 2 minutes joined to the one before
- `Store.add_transcript(item_id: str, start: int, end: int, text: str, model: str, done: bool) -> bool`: False, with nothing changed, if another run already saved that piece. Progress is in `extra["transcript"]` as `model`, `made_at`, `next` and `done`

**Request:** `POST https://generativelanguage.googleapis.com/v1beta/interactions`, header `x-goog-api-key`, `store: false`, low thinking, and the video with `processing: {type: static, start_offset, end_offset, content_layers: [audio]}`. Only status `completed` is accepted.

- [ ] Write failing tests for the request, pieces, times in both forms, no speech, cut-off and failed answers, each error, and progress in the store.
- [ ] Run them and see them fail. Implement. Run `pytest`: all pass.
- [ ] Commit: `Add transcripts with Gemini`

### Task 3: Commands and docs

**Files:** Modify `src/relearn/cli.py`, `src/relearn/config.py`, `.env.example`, `README.md`, `PLAN.md`, `docs/DESIGN.md`; test `tests/conftest.py`, `tests/test_cli.py`

- [ ] Write failing tests: find, transcribe, then show; missing keys; carrying on after a failure; no second request; live, too long, unknown and removed videos; old details refreshed and hidden.
- [ ] Run them and see them fail. Implement, and update the docs. Run `pytest`: all pass.
- [ ] Commit: `Add videos and transcript commands`

### Task 4: Finish

- [ ] Review the whole branch and fix real problems.
- [ ] Try each command once by hand, on a short video for `transcript`.
- [ ] Open the pull request, with no attribution.
