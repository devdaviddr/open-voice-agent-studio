---
feature: evals
title: Scenario evals
version: 1.0.2
status: implemented
owner: devdaviddr
created: 2026-12-13
updated: 2026-12-16
---
# Scenario evals — Implementation Plan

> **Stage 2 · PLAN.** First cut; refined after the spec is approved.

## 1. Approach

- **Storage (api):** `scenarios`, `eval_runs`, `eval_results` tables (Alembic), workspace-scoped;
  `sessions.source` gains `eval`. CRUD under `/agents/{id}/scenarios`, `/agents/{id}/eval-runs`.
- **Runner (runtime):** one background worker per runtime process takes queued runs one repeat at a
  time. A text repeat opens a normal text session against the version and feeds caller lines
  (scripted) or persona turns (one `llm.json` call per caller turn) until End, `max_turns`, or the
  session limit. Exact checks are evaluated from the stored session events; judged checks are one
  `llm.json` call per check after the session ends.
- **Voice repeats (slice 2):** reuse the live-session harness from `scripts/voice_bench.py --streamed`
  (aiortc client into the runtime's `/rtc` endpoint with real Whisper and Kokoro). Caller lines are
  synthesised by the Kokoro provider `/tts` (24 kHz PCM16), preset-processed (numpy/scipy: generated white, pink and babble-like
  noise, 300–3400 Hz band-pass with 8 kHz resampling, time stretch and inserted silences), then
  streamed with a silent pre-roll. The harness waits for agent audio to stop before the next line.
- **Studio (web):** Scenarios tab in the builder's Test area; "Save as scenario" in the console
  session view; pass-rate badges in the version list and diff.
- **CI:** stub LLM and fake STT/TTS (as the T-10 e2e does); the voice path is covered by extending
  that harness, not by real models.

## 2. Risks

- Persona callers and judged checks double the LLM load on a single-request Strata: runs are queued
  and slow by design; the UI shows progress per repeat.
- Kokoro-on-Kokoro hides speech-to-text weaknesses on other voices: see product plan §6.