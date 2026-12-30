import hashlib
import json

import httpx
import pytest
from conftest import completion

from relearn.config import MODELS, REASONING_EFFORT
from relearn.model_store import NANO, ModelStore, OverLimitError
from relearn.router import ModelError, Router, most_cost

KEY = "secret-key"
COST = 400_000  # $0.0004, the cost that the fake gives.


@pytest.fixture
def store():
    with ModelStore(":memory:", 10 * NANO) as store:
        yield store


@pytest.fixture
def router(models, store):
    with httpx.Client(transport=models.transport) as client:
        yield Router(client, KEY, store)


def body(models, number=-1):
    return json.loads(models.requests[number].content)


def test_request(router, models):
    answer = router.ask("What is a graph?", system="Be brief.")
    assert (answer.text, answer.model, answer.cost, answer.was_saved) == ("An answer", "haiku", COST, False)
    [request] = models.requests
    assert (request.method, str(request.url)) == ("POST", "https://openrouter.ai/api/v1/chat/completions")
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert request.headers["content-type"] == "application/json"
    assert KEY.encode() not in request.content
    assert KEY not in repr(router)
    assert body(models) == {
        "model": "anthropic/claude-haiku-5.5",
        "messages": [
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": "What is a graph?"},
        ],
        "max_tokens": 4000,
        "reasoning": {"effort": "low"},
        "provider": {
            "max_price": {"prompt": 0.1, "completion": 0.5, "request": 0},
            "data_collection": "deny",
            "require_parameters": True,
        },
    }


def test_most_cost():
    assert most_cost(MODELS["haiku"], 1_000, 4_000) == 2_100_000
    assert most_cost(MODELS["haiku"], 99_999, 0) == 9_999_900
    assert most_cost(MODELS["haiku"], 100_000, 4_000) == 60_000_000
    assert most_cost(MODELS["sonnet"], 1_000, 4_000) == 42_000_000


def test_long_prompt_uses_the_long_price(router, models, store):
    models.answer = httpx.ReadTimeout("")
    with pytest.raises(ModelError):
        router.ask("x" * 100_000)
    assert body(models)["provider"]["max_price"] == {"prompt": 0.5, "completion": 2.5, "request": 0}
    assert store.spent() == most_cost(MODELS["haiku"], len(models.requests[0].content), 4_000)
    assert store.spent() > 60_000_000


def test_same_request_is_paid_once(router, models, store):
    router.ask("Same")
    again = router.ask("Same")
    assert (again.text, again.cost, again.was_saved) == ("An answer", 0, True)
    assert len(models.requests) == 1
    assert store.spent() == COST


def test_fresh_pays_again(router, models, store):
    router.ask("Same")
    models.answer = completion("Newer")
    assert router.ask("Same", fresh=True).text == "Newer"
    assert router.ask("Same").text == "Newer"
    assert len(models.requests) == 2
    assert store.spent() == 2 * COST


@pytest.mark.parametrize(
    "change", [{"prompt": "Other"}, {"system": "Other"}, {"model": "sonnet"}, {"max_tokens": 5}]
)
def test_different_requests_are_separate(router, models, change):
    router.ask("Same")
    router.ask(**({"prompt": "Same"} | change))
    assert len(models.requests) == 2


def test_no_request_when_limit_could_be_passed(router, models, store):
    router.ask("Saved")
    store.reserve("other", 10 * NANO - store.spent())
    with pytest.raises(OverLimitError):
        router.ask("New")
    assert len(models.requests) == 1
    assert router.ask("Saved").was_saved


def test_actual_cost_replaces_reserved_amount(router, models, store):
    seen = []
    models.answer = completion(cost=0.0000001234)
    handle = models.handle
    router._client._transport = httpx.MockTransport(lambda r: seen.append(store.spent()) or handle(r))
    router.ask("Hello")
    assert seen == [most_cost(MODELS["haiku"], len(models.requests[0].content), 4_000)]
    assert store.spent() == 124  # Rounded up.


FULL, REPORTED, NOTHING = "full", "reported", "nothing"
RESULTS = {
    "cost missing": (completion(usage={}), FULL, None),
    "usage missing": (completion(usage=None), FULL, None),
    "cost negative": (completion(cost=-1), FULL, None),
    "cost not a number": (completion(cost="free"), FULL, None),
    "cut off": (completion("Half an", reason="length"), REPORTED, "cut off"),
    "no text": (completion(None), REPORTED, "no answer"),
    "blank text": (completion("  "), REPORTED, "no answer"),
    "refused": (completion(reason="content_filter"), REPORTED, "content_filter"),
    "error in 200": (
        httpx.Response(200, json={"error": {"code": 502, "message": KEY}, "usage": {"cost": 0.0004}}),
        REPORTED,
        "502",
    ),
    "error in choice": (completion(reason="error"), REPORTED, "error"),
    "400": (httpx.Response(400, text=KEY), NOTHING, "400"),
    "401": (httpx.Response(401, text=KEY), NOTHING, "OPENROUTER_API_KEY"),
    "402": (httpx.Response(402, text=KEY), NOTHING, "credit"),
    "403": (httpx.Response(403, text=KEY), NOTHING, "403"),
    "404": (httpx.Response(404, text=KEY), NOTHING, "404"),
    "429": (httpx.Response(429, text=KEY), NOTHING, "later"),
    "500": (httpx.Response(500, text=KEY), FULL, "500"),
    "redirect": (httpx.Response(302, headers={"location": "https://example.com"}), FULL, "302"),
    "timeout": (httpx.ReadTimeout(KEY), FULL, "ReadTimeout"),
    "dropped": (httpx.RemoteProtocolError(KEY), FULL, "RemoteProtocolError"),
    "not json": (httpx.Response(200, text="<html>"), FULL, "could not be read"),
    "wrong shape": (httpx.Response(200, json=["surprise"]), FULL, "could not be read"),
    "cannot connect": (httpx.ConnectError(KEY), NOTHING, "ConnectError"),
    "slow to connect": (httpx.ConnectTimeout(KEY), NOTHING, "ConnectTimeout"),
}


@pytest.mark.parametrize("name", RESULTS)
def test_results(router, models, store, name):
    models.answer, counted, message = RESULTS[name]
    if message:
        with pytest.raises(ModelError, match=message) as caught:
            router.ask("Hello")
        assert KEY not in str(caught.value)
    else:
        router.ask("Hello")
    full = most_cost(MODELS["haiku"], len(models.requests[0].content), 4_000)
    assert store.spent() == {FULL: full, REPORTED: COST, NOTHING: 0}[counted]

    # A failed answer is not saved, so asking again sends a new request.
    models.answer = completion("Good")
    assert router.ask("Hello").was_saved is not bool(message)


def test_unknown_model(router, models):
    with pytest.raises(ModelError, match="haiku, sonnet"):
        router.ask("Hello", model="gpt")
    assert models.requests == []


@pytest.mark.parametrize("key", ["“key”", "secret\nkey", "secret key"])
def test_malformed_key_is_never_sent(models, store, key):
    with httpx.Client(transport=models.transport) as client:
        with pytest.raises(ModelError, match="OPENROUTER_API_KEY") as caught:
            Router(client, key, store).ask("Hello")
    assert caught.value.__cause__ is None
    assert models.requests == []
    assert store.spent() == 0


def test_broken_characters(router, models):
    models.answer = httpx.Response(
        200,
        content=b'{"choices": [{"message": {"content": "\\ud835 ok"}, "finish_reason": "stop"}]}',
    )
    assert router.ask("bad \ud835").text == "? ok"


@pytest.mark.parametrize("length", [98_900, 99_400, 99_650, 99_700, 99_750, 99_800, 100_000])
def test_price_sent_and_amount_set_aside_agree(router, models, store, length):
    models.answer = httpx.ReadTimeout("")
    with pytest.raises(ModelError):
        router.ask("x" * length)
    size = len(models.requests[0].content)
    price = 0.5 if size >= 100_000 else 0.1
    assert body(models)["provider"]["max_price"]["prompt"] == price
    assert store.spent() == most_cost(MODELS["haiku"], size, 4_000)


@pytest.mark.parametrize("max_tokens", [0, -1_000_000])
def test_output_limit_must_be_positive(router, models, store, max_tokens):
    with pytest.raises(ValueError):
        router.ask("Hello", max_tokens=max_tokens)
    assert models.requests == []
    assert store.spent() == 0


def test_cut_off_answer_is_not_hidden(router, models):
    models.answer = completion("Half an", reason="length")
    with pytest.raises(ModelError) as caught:
        router.ask("Hello")
    assert caught.value.partial == "Half an"


SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}}


def test_schema_asks_for_a_fixed_shape(router, models):
    models.answer = completion("{}")
    router.ask("Hello", schema=SCHEMA)
    assert body(models)["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "answer", "strict": True, "schema": SCHEMA},
    }


def test_schema_is_part_of_the_request(router, models):
    models.answer = completion("{}")
    router.ask("Hello")
    router.ask("Hello", schema=SCHEMA)
    assert router.ask("Hello", schema=SCHEMA).was_saved
    assert len(models.requests) == 2


@pytest.mark.parametrize("length", [10, 99_700, 100_000])
def test_quote_is_the_amount_set_aside(router, models, store, length):
    question = {"prompt": "x" * length, "system": "Be brief.", "max_tokens": 9, "schema": SCHEMA}
    quoted = router.quote(**question)
    assert models.requests == []
    assert store.spent() == 0
    models.answer = httpx.ReadTimeout("")
    with pytest.raises(ModelError):
        router.ask(**question)
    assert quoted == store.spent() > 0


def test_quote_of_a_saved_answer_is_nothing(router, models):
    router.ask("Hello")
    assert router.quote("Hello") == 0
    assert router.quote("Hello", fresh=True) > 0


def test_answer_that_is_not_json_is_not_saved(router, models):
    models.answer = completion("Sorry, no.")
    with pytest.raises(ModelError, match="fixed shape"):
        router.ask("Hello", schema=SCHEMA)
    models.answer = completion('{"a": "b"}')
    assert not router.ask("Hello", schema=SCHEMA).was_saved
    assert router.ask("Hello", schema=SCHEMA).was_saved


def test_answer_without_the_parts_asked_for_is_not_saved(router, models):
    models.answer = completion('{"b": 1}')
    for _ in range(2):
        with pytest.raises(ModelError, match="fixed shape"):
            router.ask("Hello", schema=SCHEMA | {"required": ["a"]})
    assert len(models.requests) == 2


def test_shape_is_sent_in_the_order_it_was_written(router, models):
    # The model writes its answer in this order.
    fields = {name: {"type": "string"} for name in ("name", "meaning", "answer")}
    shape = {"type": "object", "properties": fields, "required": []}
    models.answer = completion("{}")
    router.ask("Hello", schema=shape)
    sent = json.loads(models.requests[0].content)["response_format"]["json_schema"]["schema"]
    assert list(sent["properties"]) == ["name", "meaning", "answer"]
    other = shape | {"properties": dict(reversed(fields.items()))}
    assert not router.ask("Hello", schema=other).was_saved


def test_answers_saved_without_a_shape_are_still_found(router, models):
    # These keys were made with sorted names, and a new key would mean paying again.
    body = {
        "model": MODELS["haiku"].id,
        "messages": [{"role": "user", "content": "Hello"}],
        "max_tokens": 9,
        "reasoning": {"effort": REASONING_EFFORT},
    }
    old = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    router._store.save(old, MODELS["haiku"].id, "Saved before")
    assert router.ask("Hello", model="haiku", max_tokens=9).text == "Saved before"
    assert models.requests == []
