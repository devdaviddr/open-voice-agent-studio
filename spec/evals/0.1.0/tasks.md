---
feature: evals
title: Scenario evals
version: 0.1.0
status: draft
owner: devdaviddr
created: 2026-12-13
updated: 2026-12-13
---

# Scenario evals — Task Backlog

> **Stage 3 · BREAK INTO TASKS.** Outline only. Tickets (GitHub issues, one per T-N) are created
> with `/to-tickets` after this spec is approved.

| # | Task | Serves | Depends on | Slice |
| --- | --- | --- | --- | --- |
| T-1 | Scenario storage and CRUD API, workspace-scoped | FR-1, FR-2, NFR-4 | — | 1 |
| T-2 | Exact-check evaluator over session events | FR-4 | — | 1 |
| T-3 | Background runner: queue, text repeats with scripted callers, results, cancel, errored repeats | FR-6–FR-9, NFR-3 | T-1, T-2 | 1 |
| T-4 | Persona caller and judged checks | FR-2, FR-5 | T-3 | 1 |
| T-5 | Studio: scenarios tab, save from console, run dialog, pass rates in versions and diff | FR-1, FR-3, FR-8 | T-3 | 1 |
| T-6 | Synthetic caller audio: Kokoro synthesis plus the four presets | FR-10, FR-11 | — | 2 |
| T-7 | Voice repeats through the live pipeline, scripted vs heard per line | FR-10, FR-12 | T-3, T-6 | 2 |
| T-8 | E2E: scenario from console to pass rate, text and voice, stub LLM and fake speech | AC-1–AC-8 | T-5, T-7 | 2 |
