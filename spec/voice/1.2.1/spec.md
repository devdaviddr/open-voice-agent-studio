---
feature: voice
title: "Real-time voice sessions (M2)"
version: 1.2.1
status: implemented
owner: devdaviddr
created: 2026-12-09
updated: 2026-12-20
---
# Real-time voice sessions (M2) — Specification

> **Stage 1 · SPECIFY.** Milestone spec refining product FR-14, FR-15, FR-16, FR-18, FR-35,
> FR-29/31/33 and NFR-1/NFR-2 (`spec/product/1.3.1/spec.md`) into buildable detail.
> Capability ticket: #90 (pillar #12).

## 1. Problem & context

The studio, the graph, the tools, versions and the text test console all work, but a builder still
cannot *talk* to an agent. Hosted platforms (ElevenLabs Agents, Vapi, Retell) win demos precisely
here: their product is voice out of the box. The product contract puts real-time voice at M2
(FR-14/15) and ADR-0004 picked Pipecat over WebRTC for it — but no pipeline code exists yet: the
runtime today is text-only streaming. The bundled whisper STT and kokoro TTS services from M0
already run behind small HTTP APIs; nothing has ever wired them into a live call.

Voice is also the dependency for everything after it: the embeddable widget (M5, FR-30) is a voice
surface first, and telephony (v2) reuses the same pipeline over different transports. M2 is what
makes the product demoable end to end.

## 2. Goals

- A builder opens the test console in **voice mode** and has a real-time spoken conversation with
  the draft or any version of an agent, in the browser, on the default local stack, with no API
  keys and no external network (product NFR-2).
- The spoken conversation executes exactly the workflow the text console executes: same nodes,
  same edge firing, same tools, same extracts.
- Turn-taking is real: voice activity detection, end-of-turn detection, and user interruption
  (barge-in) — configurable per agent, overridable per Agent step node.
- Every voice turn is observable: transcript, event timeline, and a latency breakdown per turn
  (speech-end → first agent audio, plus per-provider durations), so the product latency target is
  testable rather than aspirational.
- Voice sessions are retained like text sessions, plus a stored audio recording under the
  workspace retention setting.

## 3. Non-goals

- Telephony (Twilio, SIP) — v2, via Pipecat transports (ADR-0004).
- The embeddable widget and client tools (FR-21/FR-30) — M5; this milestone only has to keep the
  door open (the session/channel model already fits).
- A recording playback player in the UI — this milestone stores, reports and cascades deletion.
- Speaker diarization, multi-party calls, custom noise suppression.
- Setting the *final* latency target — the product proposal is adopted here (NFR-1); the
  maintainer confirms it at approval, closing product OQ-1.

## 4. User scenarios

- **S1 — First spoken conversation.** A builder opens Test on the dental receptionist template in
  voice mode and allows the microphone. The agent speaks its first message; the builder answers by
  voice; the graph moves (triage → collect details) and the transcript appears live in the console.
- **S2 — Interruption.** Mid-sentence the builder starts talking; the agent stops within half a
  second and handles the new utterance. With `interruptions: off` on the agent, it does not stop.
- **S3 — Latency review.** An operator opens the session on the Sessions page: mode voice,
  duration, transcript, event timeline, per-turn first-audio latency; the session p50 is shown.
- **S4 — Offline laptop.** All of S1–S3 works on `docker compose up` on a 16 GB CPU-only machine
  with the network disconnected (bundled local providers, FR-18/NFR-2).

## 5. Functional requirements

Parenthetical references are to the product contract (`spec/product/1.3.1/spec.md`).

- **FR-1.** The runtime MUST compile a published version's (or a draft's) AgentSpec into a Pipecat
  pipeline per session. The Pipecat version MUST be pinned and every Pipecat import MUST live in
  one pipeline-builder module (ADR-0004). *(FR-14)*
- **FR-2.** A browser MUST connect to that pipeline over WebRTC with offer/answer signaling proxied
  by the API (cookie-authenticated, workspace-scoped). The agent speaks its first message; the
  session is full-duplex voice; nodes change as edges fire, using the same workflow engine and edge
  semantics as the text console. *(FR-14, FR-29)*
- **FR-3.** Sessions MUST apply voice activity detection, end-of-turn detection and barge-in
  handling, configured from agent settings (`turn-taking sensitivity`, `interruptions on/off`) and
  overridable per Agent step node. With interruptions off, user speech MUST NOT stop agent audio. *(FR-15, FR-8)*
- **FR-4.** The bundled whisper STT and kokoro TTS services MUST be adapted as pipeline providers;
  `language`, voice id and speed MUST flow from agent settings and node overrides to the adapters. *(FR-17, FR-18, FR-35, FR-8)*
- **FR-5.** The agent's pronunciation dictionary MUST be applied to text immediately before speech
  synthesis. *(FR-9)*
- **FR-6.** Voice sessions MUST be stored as `mode: "voice"`, `channel: "console"` sessions with
  the STT transcript and an event timeline that includes node changes, tool calls and a **latency
  breakdown per turn**: user speech-end → first agent audio, plus STT/LLM/TTS durations. *(FR-31, NFR-1)*
- **FR-7.** A voice session MUST store a server-side audio recording (user and agent mixed); the
  workspace retention setting (default 30 days) MUST expire recordings while keeping transcripts,
  and deleting a session MUST delete its recording immediately. *(FR-33)*
- **FR-8.** The test console MUST offer voice mode for the draft and any version: microphone
  permission, mute control, visible speaking state for agent and user, an end-session button, and
  the live transcript. Text-mode behaviour MUST NOT change. *(FR-29, FR-16)*
- **FR-9.** The Sessions page MUST show mode, duration and per-session p50 first-audio latency for
  voice sessions, and the per-turn breakdown on the session detail. *(FR-31)*
- **FR-10.** A default install MUST complete a voice session with no external network access and
  no API keys. *(FR-18, NFR-2)*
- **FR-11.** *(1.2.0)* A browser MUST be able to reach the voice pipeline when the container
  runtime forwards only TCP to the host, which is the default on macOS with Colima (UDP published
  by Docker never arrives). The default stack MUST therefore include a TURN relay the browser
  reaches over TCP, and the API MUST hand the browser short-lived credentials for it when it
  starts a voice session. Installs that do not run the relay (no TURN secret set) keep today's
  host-ICE behaviour.

## 6. Non-functional requirements

- **NFR-1 Latency (closes product OQ-1).** Voice-to-voice p50 (user stops speaking → first agent
  audio) on the AC-1 graph with local providers, by tier: **≤ 3.5 s** on the CPU-only 16 GB
  reference machine, **≤ 1.5 s** with LLM, STT and TTS on a GPU; ≤ 800 ms on a consumer GPU is
  aspirational. Measured with `scripts/voice_bench.py --streamed` on 2026-12-10 (#118): all-local CPU
  p50 2,980 ms / p95 3,567 ms (STT 624, LLM 1,617, TTS 1,390 ms p50); GPU LLM with CPU STT/TTS
  p50 1,576 ms / p95 1,983 ms, where kokoro's CPU first-audio (~1.2 s) is the floor. Lowering the
  CPU floor (streaming TTS first chunk, GPU auto-detect) is backlog work, not a release blocker.
  Product NFR-1 in `spec/product/2.0.0` carries the same tiers.
- **NFR-2 Concurrency (closes product OQ-2).** One runtime process MUST sustain 5 concurrent voice
  sessions on the CPU reference machine. Measured 2026-12-10 (#118): 5 of 5 complete, chain p50
  6,663 ms / p95 8,411 ms under load (about triple unloaded). Higher concurrency needs more runtime
  processes or a GPU.
- **NFR-3 Degradation.** If a browser blocks autoplay, the console MUST require a user-gesture
  start and never leave the user believing the agent is silent when it is not.

## 7. Data model & contracts

```
Session.mode            += "voice"          (column exists; new value)
Session.channel         = "console"          (unchanged in M2)
SessionEvent.type       += "turn_latency"    payload {speech_end_ts, first_audio_ts,
                                                     stt_ms, llm_ms, tts_ms, e2e_ms}
                      |   += "speaking_started" | "speaking_stopped"   (agent)
                      |   += "user_speaking"                            (user)
Recording               { session_id -> sessions (FK, on delete CASCADE),
                          format: "wav", bytes: int, path: volume-relative,
                          expires_at: datetime (from workspace retention) }

Signaling (API, cookie-auth, workspace-scoped):
  POST /api/v1/sessions/{id}/rtc/offer        browser SDP -> runtime SDP (answer)
  GET  /api/v1/sessions/{id}/voice/ice-servers  ICE/TURN servers for this call
       -> { ice_servers: [{ urls: [..], username, credential }] }   (empty when no TURN secret
          is configured; credentials are TURN REST, HMAC of an expiry + session id, 1 h)
```

Provider adapters implement the existing provider-plugin interface (ADR-0006) and call the already
running `providers/stt-whisper` (`POST /stt`) and `providers/tts-kokoro` (`POST /tts`) HTTP APIs.

## 8. Acceptance criteria

- **AC-1.** (FR-1, FR-2) Given a published agent Start → Agent step → End, when a browser connects
  in voice mode, then the agent's first message is heard, a spoken answer produces spoken response
  audio, and reaching End ends the session. *(product AC-14)*
- **AC-2.** (FR-3) Given the agent is speaking, when the user starts talking, then agent audio
  stops within 500 ms and the utterance is transcribed and processed. *(product AC-15)*
- **AC-3.** (FR-2, FR-3) Given the AC-1 agent also run in text mode, then both modes take the
  identical node path. *(product AC-16)*
- **AC-4.** (FR-4, FR-10) Given the default local stack with no external network (whisper STT,
  kokoro TTS over the compose network only), then AC-1 passes. *(product AC-18)*
- **AC-5.** (FR-6) Given a finished voice session, then its transcript, event timeline and per-turn
  latency breakdown are stored, and the NFR-1 measurement is recorded on the session.
- **AC-11.** (FR-11) Given the default stack on macOS with Colima (no UDP forwarding), when a
  builder presses **Simulate a caller** or **Start voice call**, then the call connects and the
  transcript shows both voices. Given no TURN secret, the ice-servers endpoint returns an empty
  list and the browser behaves as before.
- **AC-6.** (FR-3) Given agent `interruptions: off`, when the user speaks during agent audio, then
  agent audio is not stopped and the utterance is still transcribed once the agent finishes.
- **AC-7.** (FR-5) Given a pronunciation entry mapping a term to a phonetic spelling, then the
  spoken audio for that term differs from the unmapped audio.
- **AC-8.** (FR-7) Given a voice session with a recording past its retention window when retention
  runs, then the recording is gone and the transcript remains; deleting the session deletes its
  recording immediately.
- **AC-9.** (FR-4) Given an agent with `language: "es"`, then both STT and TTS adapters receive
  `es` for that session. *(mirrors product AC-35)*
- **AC-10.** (CI) Given canned user audio, the stub LLM and fake STT/TTS responses in CI, then a
  full voice session runs, changes nodes, and stores its event timeline — with no real provider
  network calls in CI.

## 9. Open questions

- **OQ-1.** *Resolved in 1.1.0 (#118):* per-tier NFR-1 targets from the streamed bench.
- **OQ-2.** *Resolved in 1.1.0 (#118):* NFR-2 is 5 concurrent sessions per runtime process.
- **OQ-3.** Recording format: WAV 16 kHz proposed (simple, playable; retention bounds cost). Opus
  later if storage cost bites.
- **OQ-4.** ICE/TURN: default deploys use host candidates only (LAN / Tailscale / localhost);
  TURN is documented as an operator setting, not shipped infra.

## Changelog

| Version | Date | Level | Note |
| --- | --- | --- | --- |
| 1.2.1 | 2026-12-20 | patch | Approved and implemented: FR-11 TCP TURN relay (merge of #192, 2026-12-20), ships in 0.11.0 |
| 1.2.0 | 2026-12-17 | minor | Browser voice behind a TCP-only port forwarder (Colima): TURN relay over TCP in the default stack |
| 1.1.1 | 2026-12-12 | patch | Approved by the maintainer (2026-12-12, merge of PR #121); 0.7.1 meets the CPU tier (p50 2.98 s <= 3.5 s) |
| 1.1.0 | 2026-12-12 | minor | NFR-1 per-tier latency targets and NFR-2 final concurrency of 5 from the #118 bench |
| 1.0.1 | 2026-12-10 | patch | Implemented: T-1..T-10 merged (#105-#114); bench numbers recorded, NFR-1 tier decision open |
| 1.0.0 | 2026-12-09 | major | Approved by the maintainer (2026-12-09, merge of PR #93); OQ-1 latency target adopted as proposed (p50 <=1.5s CPU / <=800ms consumer GPU) |
| 0.1.0 | 2026-12-09 | init | Initial draft (M2 voice), filed for #90 |