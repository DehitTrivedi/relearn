# Model router: design

Status: approved 2026-12-30. Part of [Session 1](../../../tasks/1-sources.md).

## Goal

One safe, cheap way for Relearn to call models through OpenRouter, with a limit of $10 a month.

## Not included

- Choosing a model automatically. The caller names one, or gets the default.
- Answers in a fixed JSON shape. Session 2 adds this when it needs it.
- Comparing models for deep research. GPT, Gemini, Kimi and DeepSeek are to be tried later. Adding one should only need a new entry in config.

## Ways to enforce the limit

| Approach | Trade-off |
| --- | --- |
| A. The limit on the OpenRouter key | No code, but Relearn cannot predict or explain a refusal |
| B. Ask OpenRouter what was spent before each call | Simple, but does not show if the next call would go over |
| C. Relearn keeps its own spending record | More code, but it can refuse a request before sending it |

Picked: C. The key's own limit stays as a backstop.

## Models

Names and prices live only in `config.py`. Prices are dollars per million tokens, checked 2026-12-30.

| Name | OpenRouter model | In | Out | Used for |
| --- | --- | --- | --- | --- |
| `haiku` (default) | `anthropic/claude-haiku-5.5` | 0.10 | 0.50 | Everyday work |
| `haiku`, from 100,000 input tokens | same | 0.50 | 2.50 | |
| `sonnet` | `anthropic/claude-sonnet-5.6` | 2.00 | 10.00 | Harder everyday work |

Both think before answering, and thinking is charged as output. Relearn asks for low effort.

## Spending

- Before a call, work out the most it could cost and set that aside. Refuse the call if the month's total could pass the limit.
- Count one token for every byte sent, which is more than real text uses. Always send an output limit.
- After a call, replace the amount set aside with the cost that OpenRouter reports.
- If the result is unknown, such as a dropped connection or a crash, keep counting the full amount.
- Two runs at the same time share one record, and together cannot pass the limit.
- The month follows UTC.
- Only use providers at or below the price in config. Never switch to another model, and never try again automatically.

## Saved responses

- The same request gives the saved answer, without a paid request.
- A caller can ask for a fresh answer.
- Failed, empty or cut-off answers are not saved. A cut-off answer is still shown.

## Storage

`data/models.db` in the Relearn folder, whatever the current folder is. It is kept apart from `data/relearn.db`, because the index can be deleted and rebuilt and the spending record cannot.

## Safety

- Only use providers that do not collect data.
- The key goes only in a header, and never appears in messages or saved data.
- The model gets no tools. Its answers are never used as a source of links.

## Command

`relearn ask "What is a graph?"` shows the answer, its cost and the month's total. `--model` picks a model by its short name and `--fresh` skips the saved answer.
