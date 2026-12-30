# Model Router Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Call models through OpenRouter without ever sending a request that could pass $10 in a month.

**Architecture:** `ModelStore` keeps spending and saved responses in SQLite. `Router` works out the highest cost, sets it aside, sends one request and records the real cost. The `ask` command is a thin layer over `Router`.

**Tech Stack:** Python 3.11+, httpx, SQLite, pytest. No new dependencies.

**Spec:** [2026-12-30-model-router-design.md](../specs/2026-12-30-model-router-design.md)

## Global Constraints

- Tests never use the network, and clear `OPENROUTER_API_KEY`.
- Model names, prices and the monthly limit live only in `src/relearn/config.py`.
- Money is held as whole nanodollars (`int`, $1 = 1,000,000,000) and always rounded up, so sums are exact.
- The key goes only in the `Authorization` header, and never appears in messages, reprs or the database.
- One call to `ask` sends at most one request. No retries, redirects or fallback models.

## Review Focus

- A dropped connection or a crash after sending: the full amount still counts (Tasks 1 and 2).
- Two runs starting together near the limit: only one is let through (Task 1).
- A prompt of 100,000 bytes or more: checked at Haiku's higher price (Task 2).
- An error inside an HTTP 200, or an answer with no text: a clear message, and nothing saved (Task 2).
- An answer cut off at the output limit: the cost counts, and it is not saved (Task 2).

---

### Task 1: Spending record and saved responses

**Files:** Create `src/relearn/model_store.py`; modify `src/relearn/config.py`; test `tests/test_model_store.py`

**Interfaces, produces:**
- In config: `DEFAULT_MODEL_DB = Path("data/models.db")` and `MONTHLY_LIMIT_USD = 10`
- `NANO = 1_000_000_000` and `OverLimitError(Exception)`
- `ModelStore(path, limit: int, now: Callable[[], datetime])`, a context manager, with `limit` in nanodollars
- `reserve(model: str, most: int) -> int`, giving a call number, or raising `OverLimitError`
- `settle(call: int, cost: int) -> None`
- `spent() -> int`, for the current UTC month, counting amounts still set aside
- `saved(key: str) -> str | None` and `save(key: str, model: str, text: str) -> None`

- [ ] **Step 1: Write failing tests**
  - `test_reserved_amount_counts_until_settled`: reserve 5, `spent() == 5`; settle at 2, `spent() == 2`
  - `test_limit_is_exact`: with a limit of 10, reserving 10 works, and then reserving 1 raises
  - `test_refused_call_is_not_recorded`
  - `test_unsettled_call_still_counts_after_reopening`
  - `test_new_month_starts_at_zero`: 31 January 23:59 UTC, then 1 February 00:00 UTC. Settling January's call in February changes January only
  - `test_month_uses_utc`: a `now` in another time zone is changed to UTC
  - `test_two_stores_share_the_limit`: 8 threads, each with its own store on one file, reserve 3 of 10 at the same time. Exactly 3 succeed
  - `test_saved_response`: missing gives `None`; saving again replaces it
- [ ] **Step 2:** Run `pytest tests/test_model_store.py`. Expected: import failure.
- [ ] **Step 3:** Implement. `reserve` checks and inserts inside one `BEGIN IMMEDIATE` transaction, with a 30-second busy timeout. Tables: `calls(id, month, model, cost, settled, made_at)` and `responses(key, model, text, saved_at)`.
- [ ] **Step 4:** Run `pytest`. Expected: all pass.
- [ ] **Step 5:** Commit: `Add spending record`

### Task 2: Router

**Files:** Create `src/relearn/router.py`; modify `src/relearn/config.py`, `tests/conftest.py`; test `tests/test_router.py`

**Interfaces**
- Consumes: Task 1
- Produces, in config: `Price(prompt: float, completion: float)`, in dollars per million tokens
- Produces, in config: `Model(id: str, price: Price, long_price: Price | None, long_from: int | None)`
- Produces, in config: `MODELS: dict[str, Model]`, `DEFAULT_MODEL = "haiku"`, `MAX_OUTPUT_TOKENS = 4000`, `REASONING_EFFORT = "low"`, `openrouter_key() -> str | None`
- Produces: `ModelError(Exception)`, whose message is safe to show
- Produces: `Answer(text: str, model: str, cost: int, was_saved: bool)`, a frozen dataclass
- Produces: `most_cost(model: Model, size: int, max_tokens: int) -> int`
- Produces: `Router(client: httpx.Client, key: str, store: ModelStore)` with `ask(prompt: str, *, system: str = "", model: str = DEFAULT_MODEL, max_tokens: int = MAX_OUTPUT_TOKENS, fresh: bool = False) -> Answer`

The request is `POST https://openrouter.ai/api/v1/chat/completions` with `model`, `messages`, `max_tokens`, `reasoning: {"effort": "low"}` and `provider: {"max_price": {"prompt", "completion", "request": 0}, "data_collection": "deny", "require_parameters": true}`. The timeout is 180 seconds.

`size` is the length in bytes of the encoded request body. The long price applies to the whole request when `size >= long_from`, both for the amount set aside and for `max_price`.

The saved-response key is a SHA-256 of the body without `provider`, as JSON with sorted keys.

| Result | Amount counted | Saved |
| --- | --- | --- |
| Text, `finish_reason` is `stop` | `usage.cost`, or the full amount if it is missing or not a valid number | Yes |
| `finish_reason` is `length`, or no text | the same | No |
| `error` inside a 200, or any other finish reason | the same | No |
| 400, 401, 402, 403, 404, 429 | nothing | No |
| Any other status, a timeout, or an unreadable body | the full amount | No |

Could not connect at all (`httpx.ConnectError`, `httpx.ConnectTimeout`): nothing is counted.

- [ ] **Step 1: Write failing tests** using `httpx.MockTransport`:
  - `test_request`: every field above, the header, and the key not in the body
  - `test_most_cost`: `haiku` with size 1,000 and 4,000 output tokens is 2,100,000 nanodollars; size 100,000 is 60,000,000; `sonnet` with 1,000 and 4,000 is 42,000,000
  - `test_same_request_is_paid_once`, `test_fresh_pays_again`, and `test_different_requests_are_separate` for prompt, system, model and output limit
  - `test_no_request_when_limit_could_be_passed`, while a saved answer still works at the limit
  - `test_actual_cost_replaces_reserved_amount`
  - `test_results`: one case for each row of the table, plus the connection failures, checking the amount counted, that nothing wrong is saved, and that the key is not in the message
  - `test_unknown_model`: the message lists the names in config
  - 402 says to check the credit on OpenRouter, and 401 names `OPENROUTER_API_KEY`
- [ ] **Step 2:** Run `pytest tests/test_router.py`. Expected: import failure.
- [ ] **Step 3:** Implement. The amount is set aside just before sending.
- [ ] **Step 4:** Run `pytest`. Expected: all pass.
- [ ] **Step 5:** Commit: `Add model router`

### Task 3: The ask command

**Files:** Modify `src/relearn/cli.py`, `.env.example`, `README.md`, `PLAN.md`, `docs/DESIGN.md`; test `tests/test_cli.py`

**Interfaces**
- Consumes: Task 2
- Produces: `relearn ask "<question>" [--model NAME] [--fresh]`

- [ ] **Step 1: Write failing tests**
  - `test_ask`: prints the answer with its line breaks, then `Cost $0.0004. This month: $0.0004 of $10.00.`
  - `test_ask_again_uses_saved_answer`: one request in total, and `Saved answer, no cost. This month: $0.0004 of $10.00.`
  - `test_ask_without_key`: stderr names `OPENROUTER_API_KEY`, exit code 1, no request
  - `test_ask_over_limit`: exit code 1, no request, and stderr gives the limit and what has been spent
  - `test_ask_cleans_control_characters`: escape codes are removed and line breaks stay
- [ ] **Step 2:** Run `pytest tests/test_cli.py`. Expected: the new tests fail.
- [ ] **Step 3:** Implement. Costs show 4 decimal places, rounded up, so a small cost never shows as zero.
- [ ] **Step 4:** Run `pytest`. Expected: all pass.
- [ ] **Step 5:** Update the docs. The README says that questions are sent to OpenRouter, and how to add a model or change the limit. `PLAN.md` says `In progress: papers and model router done`.
- [ ] **Step 6:** Try it by hand in a scratch folder with the real key: ask `haiku` one short question twice, and `sonnet` once. Expected: the second `haiku` answer is saved and free. Compare Relearn's total with `usage` from `GET /api/v1/key`. This spends real money: under $0.10 at the very most, and probably under $0.01.
- [ ] **Step 7:** Commit: `Add ask command`
