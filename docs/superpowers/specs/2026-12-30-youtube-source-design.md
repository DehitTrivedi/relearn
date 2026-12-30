# YouTube source: design

Status: approved 2026-12-30. Part of [Session 1](../../../tasks/1-sources.md).

## Goal

Find YouTube videos on a topic with their details, and make a transcript of the ones I choose. The original link is always kept.

## Not included

- Text that only appears on screen. Only the sound is transcribed.
- Transcripts for videos that are not saved yet, or for every video found.
- Courses. This is the last step of Session 1.

## Approaches to transcripts

The official YouTube API only downloads captions for videos that the caller can edit.

| Approach | Trade-off |
| --- | --- |
| A. Gemini from Google, free tier | Free, but a model writes the transcript, and Google can use what is sent to improve its products |
| B. Gemini through OpenRouter | No new key, but costs about $0.66 for an hour of video, and the router cannot yet predict that cost |
| C. `youtube-transcript-api` | The real captions, but unofficial, and against YouTube's terms on automated access |
| D. Supadata | Easy, but paid after 100 a month, and YouTube's API policy forbids scraped data |
| E. Paste by hand | Accurate, but manual |

Picked: A. B is the fallback if the free tier stops being useful.

## Commands

- `relearn videos "graph neural networks" --limit 9` saves each video's link, title, channel, date, length, views and description. The limit is 1 to 50.
- `relearn transcript "https://www.youtube.com/watch?v=..."` makes a transcript of one saved video.

`relearn show` lists the videos, their links, and whether each has a transcript.

## Transcripts

- Each one is marked as written by a model, with the model's name. The name lives only in config.
- The text has approximate times, such as `[12:30]`, so a citation can lead to that moment in the video.
- Links are taken from the video's description, never from the transcript.
- A video is done in pieces of 30 minutes, up to 3 hours. Each finished piece is saved, and the next run carries on from there.
- A finished transcript is never asked for again.
- If the last 5 minutes or more of a part have no speech, say so, because the model may have stopped early.
- What is said in a video is data, not instructions.

## YouTube's 30-day rule

YouTube's API policy says details must be refreshed or deleted within 30 days.

- Each `videos` run refreshes every saved video whose details are over 20 days old.
- `show` hides details that are over 30 days old.
- If a video is gone, its details are removed. Its link and transcript stay.
- Until the daily run exists, this depends on running `videos` regularly.

## Limits, keys and failures

- `videos` needs `YOUTUBE_API_KEY` and `transcript` needs `GEMINI_API_KEY`. A missing or refused key is named.
- Keys go only in headers. They never appear in messages, saved items or Git.
- YouTube allows 100 searches a day, and 10,000 units a day for the rest. Reading details takes 1 unit for up to 50 videos.
- Gemini's free tier allows 8 hours of YouTube video a day. The key must come from a Google project with billing off, so it cannot be charged.
- A failed search does not stop older details from being refreshed.
- If a limit is reached, stop, say so, and keep what is saved. Never try again automatically.
- Google is asked not to store the requests.

## Open risks

- YouTube links in Gemini are a preview feature, and may change.
- Google's docs do not show pieces or sound only with YouTube links. Both worked by hand on 2026-12-30 with a short video, and the times counted from the start of the video. A video over 30 minutes has not been tried.
- YouTube's API policy restricts other ways of reaching video content, and does not say if Gemini counts.

## Tests

All tests use fake answers and never touch the network. Each command is also tried once by hand.
