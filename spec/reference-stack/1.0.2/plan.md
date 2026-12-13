---
feature: reference-stack
title: "Reference stack: warmup, setup check and benchmark"
version: 1.0.2
status: approved
owner: devdaviddr
created: 2026-12-13
updated: 2026-12-13
---
# Reference stack — Implementation Plan

> **Stage 2 · PLAN.** First cut.

- **Warmup:** a FastAPI lifespan hook in each provider calls its cached `get_engine()` and runs one
  tiny synthesis or transcription; the Docker healthcheck passes only after it. The API's
  lifespan fires one `max_tokens: 1` request to the workspace LLM (its key, its reasoning setting)
  as a background task, behind `OVAS_LLM_WARMUP` (default on).
- **Setup check:** an API route runs the stages in order using the existing provider HTTP endpoints
  and the workspace LLM settings; the Settings → LLM page shows the result as a stage list.
- **Benchmark:** run `voice_bench.py --streamed` on the reference stack (first run, 2026-12-13:
  p50 958 ms, p95 1,821 ms) and publish a README section; fix the stale shim help text.