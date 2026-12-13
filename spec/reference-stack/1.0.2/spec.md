---
feature: reference-stack
title: "Reference stack: warmup, setup check and benchmark"
version: 1.0.2
status: approved
owner: devdaviddr
created: 2026-12-13
updated: 2026-12-13
---
# Reference stack: warmup, setup check and benchmark — Specification

> **Stage 1 · SPECIFY.** Product FR-41 / AC-41 and the NFR-1 reference-stack tier (`spec/product`
> 3.1.0), capabilities #136 (shrunk) and #138. Decided in the roadmap grilling of 2026-12-13.

## 1. Problem & context

v1 is tuned for one **reference stack**: Strata serving the LLM over an OpenAI-compatible endpoint on
a GPU machine, and Whisper and Kokoro running on the studio host. Users today find out a setup is
wrong (bad key, wrong model, cold models) only when a voice call is slow or silent. Speech models
load on the first request, so the first real turn of every restart is a cold one. And there is no
published statement of what latency the reference stack reaches.

## 2. Goals

- An owner can confirm in one click that the LLM, Whisper and Kokoro all work and how fast.
- The first real turn after `make up` is not slower than later turns because of model loading.
- The README states the reference stack's measured latency with the command to reproduce it.

## 3. Non-goals

- Hardware detection, model recommendations or model downloads from the studio.
- Running Whisper or Kokoro on the GPU machine.
- Any stack other than the reference stack.

## 4. User scenarios

- As an **operator**, I want a setup check in Settings, so that I know my Strata URL, key and model
  are right before I build anything.
- As an **agent builder**, I want the first call after a restart to be as quick as the rest.

## 5. Functional requirements

- **FR-1.** Settings MUST offer a setup check that: calls the LLM endpoint with the workspace's key
  and reports the model(s) it serves; synthesises a short canned line with Kokoro; transcribes it with
  Whisper; sends the transcript to the LLM; synthesises the reply; and reports latency per stage and
  in total.
- **FR-2.** Each failing stage MUST be reported in plain words (unreachable, authentication refused,
  model not served, provider error) and the later stages skipped.
- **FR-3.** At startup the Whisper and Kokoro providers MUST load their models before reporting
  healthy (and report `warm` in their health), and the API MUST send one short request to the
  workspace LLM in the background, without blocking startup if the LLM is down. The API does it
  because only the API can read the workspace's LLM settings and decrypt its key.
- **FR-4.** The README and `docs/` MUST publish the reference stack's measured voice latency (p50,
  p95, per stage), the hardware and model settings it was measured on, and the
  `scripts/voice_bench.py --streamed` command that reproduces it.
- **FR-5.** The stale `--stt-segmented-shim` note in `scripts/voice_bench.py` MUST be corrected: the
  shipped Whisper adapter is segmented since 0.7.1.

## 6. Non-functional requirements

- **NFR-1.** The setup check never shows the LLM key and stores nothing except an optional last-run
  summary.
- **NFR-2.** The setup check completes within 10 s on the reference stack, including a cold LLM.

## 7. Data model & contracts

```ts
POST /settings/setup-check  ->  {
  llm:   { ok: boolean, models?: string[], error?: string, ms?: number },
  tts:   { ok: boolean, error?: string, ms?: number },
  stt:   { ok: boolean, transcript?: string, error?: string, ms?: number },
  reply: { ok: boolean, text?: string, tts_ms?: number, llm_ms?: number, error?: string },
  total_ms?: number
}
```

## 8. Acceptance criteria

- **AC-1.** (FR-1) Given a running stack and a working LLM, when the owner runs the setup check, then
  every stage reports ok with its latency and the served model is listed.
- **AC-2.** (FR-2) Given a wrong LLM key, then the check reports "authentication refused" for the LLM
  stage and skips the reply stage.
- **AC-3.** (FR-3) Given a fresh `make up`, when the providers report healthy, then their first
  synthesis and transcription run without model loading.
- **AC-4.** (FR-4) The README hardware section names the reference stack, its p50 and p95, and the
  bench command.

## 9. Open questions

- **OQ-1.** *Resolved 2026-12-13:* 10 s (NFR-2).

## Changelog

| Version | Date | Level | Note |
| --- | --- | --- | --- |
| 1.0.2 | 2026-12-13 | patch | Approved by the maintainer (2026-12-13, merge of #157) |
| 1.0.1 | 2026-12-13 | patch | FR-3 clarified: the API, not the runtime, warms the LLM (only the API holds the workspace's LLM key) |
| 1.0.0 | 2026-12-13 | major | Approved by the maintainer (2026-12-13, merge of #140) |
| 0.1.1 | 2026-12-13 | patch | Tasks re-cut into vertical tickets approved by the maintainer (to-tickets, 2026-12-13) |
| 0.1.0 | 2026-12-13 | init | Draft from the roadmap grilling (product 3.1.0, #136, #138) |