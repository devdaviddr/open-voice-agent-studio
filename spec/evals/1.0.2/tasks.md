---
feature: evals
title: Scenario evals
version: 1.0.2
status: implemented
owner: devdaviddr
created: 2026-12-13
updated: 2026-12-16
---
# Scenario evals — Task Backlog

> **Stage 3 · BREAK INTO TASKS.** Vertical slices; T-1 is the tracer bullet. T-6 starts after reliability T-1 (#149) lands (product order, not a technical edge). Each T-N is one GitHub issue (the conversation); this table is the index. Blocking edges are native issue dependencies.

| # | Ticket | Serves | Blocked by | Issue |
| --- | --- | --- | --- | --- |
| T-1 | Run a scripted text scenario and see its pass rate | FR-1, FR-2 (scripted), FR-6–FR-8, NFR-1–NFR-4 | — | #142 |
| T-2 | All exact-check kinds, errored repeats and cancel | FR-4, FR-9 | T-1 | #143 |
| T-3 | Save a console session as a scenario | FR-3 | T-1 | #144 |
| T-4 | Eval runs against versions, pass rates in the version list and diff | FR-8 | T-1 | #145 |
| T-5 | Persona callers and judged checks | FR-2 (persona), FR-5, FR-6 | T-1 | #146 |
| T-6 | Voice scenario with synthetic caller audio (clean preset) | FR-10, FR-12 | T-1 | #147 |
| T-7 | Noisy, phone-band and hesitant audio presets | FR-11 | T-6 | #148 |