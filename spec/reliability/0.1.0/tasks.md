---
feature: reliability
title: Engine reliability on small local models
version: 0.1.0
status: draft
owner: devdaviddr
created: 2026-12-13
updated: 2026-12-13
---

# Engine reliability on small local models — Task Backlog

> **Stage 3 · BREAK INTO TASKS.** Outline only; tickets after approval.

| # | Task | Serves | Depends on |
| --- | --- | --- | --- |
| T-1 | LLM client: one failure type for provider errors; `max_tokens` per call type | FR-1, FR-3 | — |
| T-2 | Engine: catch failures in router, extract, confirm, summary; retry once; `error` events; usage counters | FR-1, FR-2, FR-4, FR-5 | T-1 |
| T-3 | Tool-call arguments: record malformed JSON instead of `{}` | FR-6 | T-1 |
| T-4 | Measure default caps on the reference stack and record them in the spec | FR-3, OQ-1 | T-1 |
