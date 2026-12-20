---
feature: voice
title: "Real-time voice sessions (M2)"
version: 1.2.1
status: implemented
updated: 2026-12-20
---
# Real-time voice sessions (M2) — Task Backlog

> **Stage 3 · BREAK INTO TASKS** — ordered, testable slices from `spec.md` / `plan.md`.
> On approval, each T-N gets a GitHub issue under #90 (see `docs/agents/issue-tracker.md`);
> this table is the index.

## How to use
- Work top to bottom; respect `depends on`.
- A task is **done** only when its linked acceptance criteria pass (Stage 5 · TEST).
- If a task reveals a spec gap, update `spec.md`/`plan.md` and **bump the version first** (Stage 6).

## Backlog

| # | Task | Serves | Depends on | Verify by | Done |
| --- | --- | --- | --- | --- | --- |
| T-1 | Add pinned `pipecat` behind `ovas_runtime.pipeline` (lint rule bans Pipecat imports elsewhere); pipeline builder compiles a trivial Start → Agent step → End spec into a pipeline with fake STT/TTS/LLM | FR-1, DD-1 | — | unit: compiled pipeline structure; AC-10 groundwork | [ [x] |
| T-2 | WebRTC path: runtime WebRTC endpoint + API proxy (`POST /v1/voice/sessions/{id}/offer`, `PATCH /v1/voice/ice` per DD-3); a dev mic page completes a hello voice call | FR-2 | T-1 | AC-1 manual (host ICE, localhost) | [x] |
| T-3 | Provider adapters: whisper STT + kokoro TTS over their HTTP APIs, passing `language`, voice, speed; node overrides re-apply mid-session | FR-4 | T-1 | AC-4, AC-9 | [x] |
| T-4 | Engine bridge: each completed user turn runs the existing text-mode engine step (edges, tools, extracts, node change); node changes re-apply per-node settings without tearing down media | FR-2, DD-2 | T-2, T-3 | AC-1, AC-3 | [x] |
| T-5 | Turn-taking: VAD + smart-turn configured from agent settings; barge-in on/off and sensitivity; per-node overrides | FR-3 | T-4 | AC-2, AC-6 | [x] |
| T-6 | Instrumentation: `turn_latency` events (speech-end → first audio + provider durations), `speaking_*` / `user_speaking` events; sessions API `latency` view; Sessions page p50 + detail breakdown | FR-6, FR-9 | T-4 | AC-5 | [x] |
| T-7 | Recording: server-side WAV of every voice session; `recordings` table + migration; retention job (default 30 days) and session-delete cascade | FR-7 | T-4 | AC-8 | [x] |
| T-8 | Console voice mode UI: voice toggle for draft/versions, mic permission, mute, agent/user speaking states, end button, live transcript; user-gesture start (NFR-3) | FR-8 | T-2 | AC-1 through the real console | [x] |
| T-9 | Pronunciation dictionary applied to text immediately before synthesis | FR-5 | T-3 | AC-7 | [x] |
| T-10 | CI: canned WAV + fake STT/TTS + stub LLM e2e (node changes, events stored, no provider network); `scripts/voice_bench.py` and a measured NFR-1/NFR-2 run attached to the implementation PR | AC-10, NFR-1, NFR-2 | T-5..T-8 | AC-10; bench numbers recorded | [x] |
| T-11 | TURN over TCP for browsers behind a TCP-only forwarder: `turn` service in compose, API `GET /v1/sessions/{id}/voice/ice-servers` (TURN REST credentials from `OVAS_TURN_SECRET`), web `createVoiceCall` passes the ICE servers to `RTCPeerConnection`, docs note | FR-11, DD-5 | T-2, T-8 | AC-11: unit tests (API, web); Simulate a caller on Colima ends with both voices in the transcript | [x] |

## Definition of done (this version)
- [ ] Every functional requirement (FR-N) has at least one task.
- [ ] Every acceptance criterion (AC-N) has a verifying check.
- [ ] All tasks checked off and tests passing.
- [ ] NFR-1 latency and NFR-2 concurrency measured on reference hardware; numbers recorded (closes OQ-1/OQ-2).
- [ ] `spec.md` and `plan.md` still match what was built (else bump + reconcile).