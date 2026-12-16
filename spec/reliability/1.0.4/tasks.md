---
feature: reliability
title: Engine reliability on small local models
version: 1.0.4
status: implemented
owner: devdaviddr
created: 2026-12-13
updated: 2026-12-16
---
# Engine reliability on small local models — Task Backlog

> **Stage 3 · BREAK INTO TASKS.** Vertical slices. Each T-N is one GitHub issue (the conversation); this table is the index. Blocking edges are native issue dependencies.

| # | Ticket | Serves | Blocked by | Issue |
| --- | --- | --- | --- | --- |
| T-1 | Survive LLM failures in routers, extraction, confirmation and summaries; malformed tool arguments | FR-1, FR-2, FR-6 | — | #149 |
| T-2 | Retry once on unusable output and count calls, retries and fallbacks | FR-4, FR-5 | T-1 | #150 |
| T-3 | Output caps per call type, measured on Strata (ready-for-human) | FR-3, OQ-1 | — | #151 |