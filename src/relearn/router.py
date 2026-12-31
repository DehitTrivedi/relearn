"""Ask a model through OpenRouter, without passing the monthly limit.

Each call sends one request at most. Nothing here tries again or switches model.
"""

import hashlib
import json
import math
import re
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal
from typing import Any

import httpx

from relearn.config import (
    DEFAULT_MODEL,
    MAX_OUTPUT_TOKENS,
    MODELS,
    REASONING_EFFORT,
    Model,
    Price,
)
from relearn.model_store import NANO, ModelStore

API = "https://openrouter.ai/api/v1/chat/completions"
TIMEOUT = 180

# OpenRouter turned these down before a model ran, so they cost nothing.
NOT_RUN = {
    400: "OpenRouter did not accept this request (status 400).",
    401: "OpenRouter did not accept OPENROUTER_API_KEY. Check it in .env.",
    402: "OpenRouter says there is not enough credit. Check your credit and the key's limit there.",
    403: "OpenRouter blocked this request (status 403). Check the key's limit and settings there.",
    404: "OpenRouter has no provider for this model at the price in config (status 404).",
    429: "OpenRouter limit reached. Try again later.",
}


class ModelError(Exception):
    """A model gave no usable answer. The message is safe to show."""

    def __init__(self, message: str, partial: str = "") -> None:
        super().__init__(message)
        self.partial = partial
        """The start of an answer that was cut off."""


class CutOffError(ModelError):
    """The answer reached the output limit. It was paid for, but another one may be shorter."""


@dataclass(frozen=True)
class Answer:
    text: str
    model: str
    cost: int
    """In nanodollars. Zero for a saved answer."""
    was_saved: bool


def most_cost(model: Model, size: int, max_tokens: int) -> int:
    """The most a request could cost, in nanodollars.

    Counts a token for each byte sent. Real text uses fewer tokens than that.
    """
    price = _price(model, size)
    dollars = Decimal(str(price.prompt)) * size + Decimal(str(price.completion)) * max_tokens
    return _nano(dollars / 1_000_000)


class Router:
    def __init__(self, client: httpx.Client, key: str, store: ModelStore) -> None:
        self._client = client
        self._key = key
        self._store = store

    def ask(
        self,
        prompt: str,
        *,
        system: str = "",
        model: str = DEFAULT_MODEL,
        max_tokens: int = MAX_OUTPUT_TOKENS,
        fresh: bool = False,
        schema: dict[str, Any] | None = None,
    ) -> Answer:
        """Give the saved answer if there is one, or else pay for one. `fresh` always pays.

        `schema` asks for JSON in that shape. The caller must still check the answer.
        """
        chosen, body = _body(prompt, system, model, max_tokens, schema)
        key = _key(body)
        if not fresh and (text := self._store.saved(key)) is not None:
            return Answer(text, model, 0, True)

        request = self._request(chosen, body)
        most = most_cost(chosen, len(request.content), max_tokens)
        call = self._store.reserve(chosen.id, most)
        # From here on, the full amount counts until the real cost is known.
        data = self._send(request, call)
        cost = _reported_cost(data)
        if cost is None:
            cost = most
        self._store.settle(call, cost)
        text = _read_text(data)
        if schema and not _fits(text, schema):
            raise ModelError("The model did not answer in the fixed shape that was asked for.")
        self._store.save(key, chosen.id, text)
        return Answer(text, model, cost, False)

    def quote(
        self,
        prompt: str,
        *,
        system: str = "",
        model: str = DEFAULT_MODEL,
        max_tokens: int = MAX_OUTPUT_TOKENS,
        fresh: bool = False,
        schema: dict[str, Any] | None = None,
    ) -> int:
        """The most that `ask` could cost now, in nanodollars. Sends nothing."""
        chosen, body = _body(prompt, system, model, max_tokens, schema)
        if not fresh and self._store.saved(_key(body)) is not None:
            return 0
        return most_cost(chosen, len(self._request(chosen, body).content), max_tokens)

    def _request(self, model: Model, body: dict[str, Any]) -> httpx.Request:
        # A key that cannot go in a header would show up in the error that httpx raises.
        if not re.fullmatch(r"[!-~]+", self._key):
            raise ModelError(NOT_RUN[401])
        content = _with_price(body, model.price)
        # The size decides the price, so it is checked on what will really be sent.
        if (price := _price(model, len(content))) != model.price:
            content = _with_price(body, price)
        return self._client.build_request(
            "POST",
            API,
            content=content,
            headers={"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"},
            timeout=TIMEOUT,
        )

    def _send(self, request: httpx.Request, call: int) -> dict[str, Any]:
        try:
            response = self._client.send(request, follow_redirects=False)
        except (httpx.ConnectError, httpx.ConnectTimeout) as error:
            self._store.settle(call, 0)
            raise ModelError(f"Could not reach OpenRouter ({type(error).__name__}).") from error
        except httpx.HTTPError as error:
            raise ModelError(
                f"Lost contact with OpenRouter ({type(error).__name__}). "
                "The most this request could cost is counted, in case it was charged."
            ) from error
        if message := NOT_RUN.get(response.status_code):
            self._store.settle(call, 0)
            raise ModelError(message)
        if response.status_code != 200:
            raise ModelError(f"OpenRouter answered with status {response.status_code}.")
        try:
            data = response.json()
        except ValueError as error:
            raise _unreadable() from error
        if not isinstance(data, dict):
            raise _unreadable()
        return data


def _body(
    prompt: str, system: str, model: str, max_tokens: int, schema: dict[str, Any] | None
) -> tuple[Model, dict[str, Any]]:
    if model not in MODELS:
        raise ModelError(f'No model is called "{model}" in config. Use one of: {", ".join(MODELS)}')
    if max_tokens < 1:
        raise ValueError("max_tokens must be at least 1")
    messages = [{"role": "system", "content": system}] if system else []
    body: dict[str, Any] = {
        "model": MODELS[model].id,
        "messages": [*messages, {"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "reasoning": {"effort": REASONING_EFFORT},
    }
    if schema:
        shape = {"name": "answer", "strict": True, "schema": schema}
        body["response_format"] = {"type": "json_schema", "json_schema": shape}
    return MODELS[model], body


def _key(body: dict[str, Any]) -> str:
    return hashlib.sha256(_encode(body)).hexdigest()


def _price(model: Model, size: int) -> Price:
    if model.long_price and model.long_from is not None and size >= model.long_from:
        return model.long_price
    return model.price


def _with_price(body: dict[str, Any], price: Price) -> bytes:
    provider = {
        "max_price": {"prompt": price.prompt, "completion": price.completion, "request": 0},
        "data_collection": "deny",
        "require_parameters": True,
    }
    return _encode(body | {"provider": provider})


def _encode(body: dict[str, Any]) -> bytes:
    # A model fills in a shape in the order it is written, so that order must be kept.
    is_sorted = "response_format" not in body
    return json.dumps(body, ensure_ascii=False, sort_keys=is_sorted).encode("utf-8", "replace")


def _nano(dollars: Decimal) -> int:
    return int((dollars * NANO).to_integral_value(ROUND_CEILING))


def _reported_cost(data: dict[str, Any]) -> int | None:
    usage = data.get("usage")
    cost = usage.get("cost") if isinstance(usage, dict) else None
    if isinstance(cost, bool) or not isinstance(cost, int | float):
        return None
    return _nano(Decimal(str(cost))) if math.isfinite(cost) and cost >= 0 else None


def _read_text(data: dict[str, Any]) -> str:
    if error := data.get("error"):
        code = error.get("code") if isinstance(error, dict) else None
        raise ModelError(f"The model failed (code {code if isinstance(code, int) else 'unknown'}).")
    try:
        choice = data["choices"][0]
        reason, text = choice["finish_reason"], choice["message"]["content"]
    except (IndexError, KeyError, TypeError) as error:
        raise _unreadable() from error
    text = text.encode("utf-8", "replace").decode() if isinstance(text, str) else ""
    if reason == "length":
        raise CutOffError("The answer was cut off at the output limit, so it was not saved.", text)
    if reason != "stop":
        raise ModelError(f"The model stopped early ({reason}).")
    if not text.strip():
        raise ModelError("The model gave no answer.")
    return text


def _fits(text: str, schema: dict[str, Any]) -> bool:
    """A quick check, so that a useless answer is not saved. The caller checks the rest."""
    try:
        answer = json.loads(text)
    except ValueError:
        return False
    return isinstance(answer, dict) and all(name in answer for name in schema.get("required", []))


def _unreadable() -> ModelError:
    return ModelError("OpenRouter gave an answer that could not be read.")
