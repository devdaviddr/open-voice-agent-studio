---
feature: voice
title: "Real-time voice sessions (M2)"
version: 1.2.1
status: implemented
updated: 2026-12-20
---
# Real-time voice sessions (M2) — Implementation Plan

> **Stage 2 · PLAN** — the *how* for `spec.md` at 0.1.0. Every choice traces to an FR/NFR.

## 1. Approach summary

Realize ADR-0004: compile the AgentSpec into a **Pipecat pipeline per session**, inside
`services/runtime`. Pipecat owns the media loop (WebRTC transport, VAD, turn detection,
interruptions); our workflow engine owns the conversation brain. One bridge module turns each
completed user turn into the same edge-evaluation + node-context step the text console already
runs, so text and voice share one brain. STT/TTS are adapter plugins calling the existing
whisper/kokoro HTTP services. All Pipecat imports live behind one package (`ovas_runtime.pipeline`)
so upgrades touch one place.

## 2. Technology choices

| Area | Choice | Why | Alternative considered |
| --- | --- | --- | --- |
| Media runtime | Pipecat (pinned version) | ADR-0004; brings Silero VAD, smart-turn end-of-turn, barge-in, provider ecosystem | LiveKit Agents (needs a media server); custom (months) |
| Transport | Pipecat WebRTC transport, host ICE | Browser direct, no media server (ADR-0004); LAN/Tailscale default needs no TURN | WebSocket transport (re-encodes, worse latency); Janus/LiveKit server |
| Signaling | API proxy `POST /sessions/{id}/rtc/offer` | Reuses cookie auth + workspace scoping; runtime stays internal | Runtime directly public (breaks auth boundary) |
| STT / TTS | Adapters over existing `providers/stt-whisper`, `providers/tts-kokoro` HTTP APIs | FR-4/FR-10 reuse shipped services and the plugin interface (ADR-0006) | Embedding models in-process (breaks FR-18 install split already shipped) |
| Turn-taking | Pipecat VAD + smart-turn, params from agent settings | FR-3 without building DSP | Custom VAD (worse, off-ADR) |
| Recording | Server-side WAV (16 kHz mono mix) at pipeline egress+ingress | OQ-3: playable, retention-bounded | Opus (encoder deps, playback friction in browser fine but more moving parts) |
| CI e2e | Canned WAV + fake STT/TTS + stub LLM | Deterministic, no GPU/network (AC-10) | Real whisper in CI (slow, flaky, GPU-dependent) |

## 3. Architecture

```
browser (console voice mode)
  RTCPeerConnection ──media──┐
  offer/answer ──API────┐    │
                        v    v
services/api           services/runtime  (internal)
  auth, session rows      ovas_runtime.pipeline  <-- ONLY module importing Pipecat
  rtc/offer proxy           ├─ pipeline builder: spec -> pipeline (transport, VAD,
  recordings rows           │    STT adapter, LLM brain, TTS adapter, recorder)
  retention job             └─ engine bridge: user turn -> existing workflow
                                engine (edges, tools, extracts) -> agent text
                                    │                    │
                            providers/stt-whisper   providers/tts-kokoro
                                    └── session events (turn_latency, …) -> API
```

- **Pipeline builder** compiles the current node's settings (prompt, voice, speed, language,
  turn-taking, interruptions) into the pipeline frame stack; node changes mid-session re-apply
  overrides without tearing down media.
- **Engine bridge** calls the same evaluation path the text console uses (FR-2/AC-3 by
  construction, not by test parity alone).
- **Instrumentation**: the bridge stamps `speech_end_ts` (smart-turn decision) and
  `first_audio_ts` (first TTS frame out); provider durations come from adapter wraps; written as
  `turn_latency` session events.

## 4. Data & contracts

- Alembic migration: `recordings` table (schema in spec §7); session detail API gains
  `recording: {bytes, expires_at} | null` and a `latency: {p50_e2e_ms, turns: [...]}` view built
  from `turn_latency` events.
- Signaling endpoints per spec §7 (plus `GET …/voice/ice-servers`, 1.2.0); the runtime's WebRTC endpoint is reachable only from the API
  service (compose network), never published.
- Provider adapter config: `{base_url, model, timeout}`; language/voice/speed passed per call.
- `AgentSpec` unchanged: settings already carry voice/speed/turn-taking/interruptions/language
  (FR-8, product §7); no core-schema bump in M2.

## 5. Key decisions & trade-offs

- **DD-1.** Pipecat pinned, imported only inside `ovas_runtime.pipeline` — ADR-0004 containment
  made mechanical; a lint rule bans `import pipecat` elsewhere.
- **DD-2.** One brain: voice turns go through the exact text-mode engine step (FR-2, AC-3), so M2
  adds media, not a second conversation loop.
- **DD-3.** Signaling proxied through the API even though it costs one hop — auth and workspace
  scoping come free; media still flows browser↔runtime directly.
- **DD-4.** WAV recording (OQ-3) — simplicity over size; retention default 30 days bounds cost.
- **DD-5.** *(revised in 1.2.0)* OQ-4 first said no TURN by default, on the assumption that
  localhost, LAN and Tailscale installs work with host ICE. That fails on macOS with Colima, whose
  default port forwarder carries TCP only: Docker-published UDP never reaches the container
  (measured: a UDP echo on a published port gets no packet, a TCP one answers), and aioice binds a
  random UDP port on the container's own address, so no port range can be published either. The
  default stack now runs a small TURN relay (coturn) that the browser reaches over TCP port 3478;
  the relay talks UDP to the runtime inside the compose network. Credentials are TURN REST
  (HMAC of expiry + session id, 1 h) minted by the API per voice session from `OVAS_TURN_SECRET`;
  with no secret set nothing changes. The relay is a development-stack convenience: for a public
  deployment operators set their own secret and a TURN host (`OVAS_TURN_PUBLIC_HOST`).

## 6. Risks & mitigations

- **Risk:** Pipecat API churn pins block other work. **Mitigation:** DD-1 single import surface;
  upgrades are one module + its tests.
- **Risk:** CPU whisper latency misses NFR-1 on 16 GB machines. **Mitigation:** streaming VAD
  overlap (transcribe while end-of-turn decides), `whisper-base` default already chosen; NFR-1
  measured by bench script on real hardware before 1.0.0 approval — target confirmed, not assumed.
- **Risk:** Barge-in false positives cut the agent off. **Mitigation:** sensitivity maps to
  Pipecat VAD thresholds per agent; AC-2/AC-6 pin both directions.
- **Risk:** Browser autoplay policy makes "agent silent" look broken. **Mitigation:** NFR-3 —
  voice sessions only start from a click; UI speaking state.

## 7. Rollout & observability

- Ships behind the Test console **voice mode** button; text mode untouched (FR-8).
- `scripts/voice_bench.py`: replays canned audio against a live stack, prints p50/p95 first-audio
  latency — the NFR-1/NFR-2 evidence attached to the implementation PR.
- Sessions page p50 badge (FR-9) makes regressions visible in normal use.
- Rollback: hide the voice-mode flag; nothing in text paths changes.