---
feature: reliability
title: Engine reliability on small local models
version: 1.0.4
status: implemented
owner: devdaviddr
created: 2026-12-13
updated: 2026-12-16
---
# Engine reliability on small local models — Specification

> **Stage 1 · SPECIFY.** Product FR-40 / AC-40 (`spec/product` 3.1.0), capability #137. Decided in
> the roadmap grilling of 2026-12-13.

## 1. Problem & context

The engine's structured LLM calls (router decisions, extraction, tool confirmation, history summary)
already fall back when the output cannot be parsed. They do not fall back when the LLM endpoint
returns an HTTP error or cannot be reached: the provider exception escapes the engine and the turn
fails (`packages/core/src/ovas_core/engine.py`, `_judge`, `_run_extract`, `_caller_agreed`,
`_compact_history`). No call sets an output cap, so a model that thinks or rambles can stall a voice
turn, and Strata rejects structured output that runs out of budget. Failures leave no trace a builder
or an eval can count.

## 2. Goals

- A failed or unusable LLM answer in a structured call never kills a turn.
- Every such failure, retry and fallback is visible in the session and countable by evals.
- No LLM call is unbounded.

## 3. Non-goals

- Canvas warnings for nodes likely to be unreliable (v1.x, once evals show which patterns fail).
- Per-node or per-call reasoning settings: the workspace `reasoning_effort` (default `none`) stays the
  only control until evals show a need.
- Changing how agent-step replies are generated.

## 4. User scenarios

- As an **agent builder**, I want the call to carry on along the `else` edge when Strata hiccups
  during a router decision, so that a caller is never left in silence.
- As an **agent builder**, I want to see in the session timeline that an extraction failed and was
  retried, so that I know which node to simplify.

## 5. Functional requirements

- **FR-1.** When a router decision, extraction, tool confirmation or history summary fails for any
  reason (HTTP error, connection error, timeout, unusable output), the engine MUST apply its existing
  fallback: no LLM-judged edge fires (so `else` does), nothing is extracted, the caller is taken as
  not agreeing, the raw history is kept.
- **FR-2.** Each such failure MUST emit an `error` session event naming the call type, the node, the
  failure kind and whether a retry was attempted; secrets and full prompts MUST NOT appear in it.
- **FR-3.** Every LLM call MUST carry an output cap (`max_tokens`) chosen per call type, with defaults
  measured on the reference stack during implementation (T-4) and recorded in this spec, and
  room for reasoning tokens when `reasoning_effort` is not `none`.
- **FR-4.** A structured call that returns unusable output MUST be retried once before falling back.
- **FR-5.** Each session MUST record counts of structured calls, retries and fallbacks per call type,
  readable by the eval runner.
- **FR-6.** Malformed tool-call arguments from the LLM MUST be recorded as an `error` event instead of
  silently becoming `{}`.

## 6. Non-functional requirements

- **NFR-1.** The fallback path adds no more than one extra LLM call per failed structured call.
- **NFR-2.** Covered by tests using `ovas_core.testing.FakeLlm` that raise each failure kind; no real
  model in CI.

## 7. Data model & contracts

```ts
SessionEvent (type "error") payload {
  call: "router"|"extract"|"confirm"|"summary"|"tool_args",
  node_id?: string, failure: "http"|"connection"|"timeout"|"unparsable"|"invalid",
  retried: boolean, fallback: string
}
Session.usage += { llm_by_call: Record<call, { calls: number, retries: number, fallbacks: number }> }
// llm_calls stays the total number of model calls (a number), as before; it is not replaced.
```

## 8. Acceptance criteria

- **AC-1.** (FR-1, FR-2) Given a router with an LLM edge and `else`, when the LLM raises an HTTP 500,
  then `else` fires, the turn completes and an `error` event with `call: "router"` is stored.
- **AC-2.** (FR-1) Given an extract node, when the LLM is unreachable, then nothing is extracted and
  the agent asks for the missing fields.
- **AC-3.** (FR-4, FR-5) Given an extraction whose first answer is unparsable and second is valid,
  then the variables are set and the session counts one retry and no fallback.
- **AC-4.** (FR-3) Given any LLM call the engine makes, then the request carries `max_tokens`.
- **AC-5.** (FR-6) Given a tool call with malformed JSON arguments, then an `error` event with
  `call: "tool_args"` is stored and the tool is not run with `{}`.

## 9. Open questions

- **OQ-1.** *Resolved 2026-12-13 (T-3):* default output caps per call type (FR-3), measured on the
  reference stack (Strata, q2_0) by sending representative prompts and reading the output token
  counts. Each cap is several times the largest output seen; with `reasoning_effort` set and not
  `none`, 1000 tokens of reasoning headroom are added (thinking used about 120-150 tokens in total
  on the same prompts). The values live in `ovas_core.caps`.

  | Call type | Largest seen | Cap |
  | --- | --- | --- |
  | reply (spoken answer) | 55 | 300 |
  | ask (one question for a missing detail) | 16 | 100 |
  | router (`{"choice"}`) | 7 | 50 |
  | extract (fields) | 35 | 300 |
  | confirm (`{"agreed"}`) | 7 | 50 |
  | summary (history) | 54 | 250 |
  | caller (eval persona line) | 28 | 150 |
  | judge (eval verdict) | 41 | 250 |

  Not covered: the builder assistant's calls, which emit whole spec patches and are not engine
  calls; they stay uncapped until measured.

## Changelog

| Version | Date | Level | Note |
| --- | --- | --- | --- |
| 1.0.4 | 2026-12-16 | patch | Implemented: T-1..T-3 merged (#156, #158, #164); released in 0.8.0 |
| 1.0.3 | 2026-12-13 | patch | Measured output caps per call type recorded (T-3, OQ-1 resolved) |
| 1.0.2 | 2026-12-13 | patch | Approved by the maintainer (2026-12-13, merge of #158) |
| 1.0.1 | 2026-12-13 | patch | Usage counters clarified: llm_calls stays the total; per-call counts go in llm_by_call (T-2) |
| 1.0.0 | 2026-12-13 | major | Approved by the maintainer (2026-12-13, merge of #140) |
| 0.1.1 | 2026-12-13 | patch | Tasks re-cut into vertical tickets approved by the maintainer (to-tickets, 2026-12-13) |
| 0.1.0 | 2026-12-13 | init | Draft from the roadmap grilling (product 3.1.0, #137) |