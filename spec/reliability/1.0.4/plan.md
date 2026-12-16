---
feature: reliability
title: Engine reliability on small local models
version: 1.0.4
status: implemented
owner: devdaviddr
created: 2026-12-13
updated: 2026-12-16
---
# Engine reliability on small local models — Implementation Plan

> **Stage 2 · PLAN.** First cut.

- The runtime LLM client (`services/runtime/src/ovas_runtime/llm.py`) maps provider exceptions
  (`openai.APIStatusError`, connection errors, timeouts) to one `LlmCallFailed` error carrying a
  failure kind, and takes a `max_tokens` per call.
- The engine's `except` clauses in `_judge`, `_run_extract`, `_caller_agreed` and
  `_compact_history` catch `LlmCallFailed` as well as the parse errors, retry once on unusable output,
  emit the `error` event and bump the usage counters.
- `stream()` stops silently replacing malformed tool arguments with `{}`.
- Caps live in one table in `ovas_core` keyed by call type, so evals and the bench can read them.