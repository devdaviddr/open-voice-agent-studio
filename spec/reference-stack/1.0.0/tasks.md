---
feature: reference-stack
title: "Reference stack: warmup, setup check and benchmark"
version: 1.0.0
status: approved
owner: devdaviddr
created: 2026-12-13
updated: 2026-12-13
---
# Reference stack — Task Backlog

> **Stage 3 · BREAK INTO TASKS.** Vertical slices. Each T-N is one GitHub issue (the conversation); this table is the index. Blocking edges are native issue dependencies.

| # | Ticket | Serves | Blocked by | Issue |
| --- | --- | --- | --- | --- |
| T-1 | Warm Whisper, Kokoro and the LLM at startup | FR-3 | — | #152 |
| T-2 | Setup check in Settings | FR-1, FR-2, NFR-1, NFR-2 | — | #153 |
| T-3 | Publish the reference-stack benchmark (ready-for-human) | FR-4, FR-5 | T-1 | #154 |