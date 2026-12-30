import json

import httpx
import pytest
from conftest import spoken

from relearn import config
from relearn.transcripts import Transcriber, TranscriptError, make_client, pieces

KEY = "secret-key"
LINK = "https://www.youtube.com/watch?v=abc"


class Fake:
    """Gives one answer and records what was asked."""

    def __init__(self, answer):
        self.answer = answer
        self.requests = []
        self.transcriber = Transcriber(make_client(httpx.MockTransport(self.handle)), KEY)

    def handle(self, request):
        self.requests.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_piece():
    fake = Fake(spoken("[0:00] Hello.\n\n[1:05] Bye.\n"))
    assert fake.transcriber.piece(LINK, 0, 100) == "[0:00] Hello.\n[1:05] Bye."
    [request] = fake.requests
    assert str(request.url) == "https://generativelanguage.googleapis.com/v1beta/interactions"
    assert request.headers["x-goog-api-key"] == KEY
    body = json.loads(request.content)
    video, prompt = body.pop("input")
    assert body == {
        "model": config.TRANSCRIPT_MODEL,
        "store": False,
        "generation_config": {"thinking_level": "low"},
    }
    assert video == {
        "type": "video",
        "uri": LINK,
        "processing": {
            "type": "static",
            "start_offset": "0s",
            "end_offset": "100s",
            "content_layers": ["audio"],
        },
    }
    assert prompt["type"] == "text"


@pytest.mark.parametrize(
    ("said", "text"),
    [
        ("[0:05] One\n[20:00] Two", "[30:05] One\n[50:00] Two"),
        ("[30:05] One\n[50:00] Two", "[30:05] One\n[50:00] Two"),
        ("[00:00:05] One\n[00:35:00] Two", "[30:05] One\n[1:05:00] Two"),
        ("[16:00] One\n[29:00] Two", "[46:00] One\n[59:00] Two"),
        ("[29:58] One\n[31:00] Two", "[29:58] One\n[31:00] Two"),
        ("[0:00] One [0:30] Two", "[30:00] One [30:30] Two"),
        ("[0:00 - 0:30] One\n[0:30 - 1:00] Two", "[30:00] One\n[30:30] Two"),
        ("No times", "[30:00] No times"),
        ("[0:05] One\nmore of it", "[30:05] One\nmore of it"),
    ],
)
def test_times_count_from_the_start_of_the_video(said, text):
    assert Fake(spoken(said)).transcriber.piece(LINK, 1800, 3600) == text


@pytest.mark.parametrize("said", ["(no speech)", "[0:00] (No speech).", " (no speech)\n", "[0:00] (no speech)\n[0:30] (no speech)"])
def test_no_speech(said):
    assert Fake(spoken(said)).transcriber.piece(LINK, 0, 100) == ""


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (spoken("[0:00] Cut", status="incomplete"), "cut off"),
        (spoken("[0:00] Cut", status="requires_continuation"), "cut off"),
        (spoken("x", status="failed"), "could not transcribe"),
        (spoken(""), "gave no text"),
        (httpx.Response(200, json={"status": "completed"}), "gave no text"),
        (httpx.Response(200, json=[]), "could not be read"),
        (httpx.Response(200, text="<html>"), "could not be read"),
        (httpx.Response(400, text=f"API_KEY_INVALID {KEY}"), "did not accept GEMINI_API_KEY"),
        (httpx.Response(400, text=KEY), "status 400"),
        (httpx.Response(403, text=KEY), "status 403"),
        (httpx.Response(429, text=KEY), "limit reached"),
        (httpx.ReadTimeout(KEY), "Could not reach Gemini"),
    ],
)
def test_errors(answer, message):
    fake = Fake(answer)
    with pytest.raises(TranscriptError, match=message) as caught:
        fake.transcriber.piece(LINK, 0, 100)
    assert KEY not in str(caught.value)
    assert len(fake.requests) == 1


def test_thoughts_are_not_part_of_the_text():
    answer = spoken("[0:00] Hi")
    data = answer.json()
    data["steps"].insert(0, {"type": "thought", "content": [{"type": "text", "text": "Hmm"}]})
    assert Fake(httpx.Response(200, json=data)).transcriber.piece(LINK, 0, 9) == "[0:00] Hi"


def test_pieces():
    assert pieces(0, 600) == [(0, 600)]
    assert pieces(0, 3600) == [(0, 1800), (1800, 3600)]
    assert pieces(0, 1860) == [(0, 1860)]
    assert pieces(1800, 4000) == [(1800, 3600), (3600, 4000)]
    assert pieces(600, 600) == []
