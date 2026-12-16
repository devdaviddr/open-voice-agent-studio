---
feature: evals
title: Scenario evals
version: 1.0.2
status: implemented
owner: devdaviddr
created: 2026-12-13
updated: 2026-12-16
---
# Scenario evals — Specification

> **Stage 1 · SPECIFY.** Product FR-39 / AC-39 (`spec/product` 3.1.0), capability #134. Decided in
> the roadmap grilling of 2026-12-13. Terms in bold are defined in `GLOSSARY.md`.

## 1. Problem & context

Builders change prompts, routers and extractions, then publish, with no way to tell whether the
agent got better or worse except by talking to it again. Small local models make regressions likely,
and the voice path can break in ways a text test never sees: 0.7.0 shipped with every real voice turn
failing to close (#117) because CI only used a fake speech-to-text. The studio needs a repeatable way
to replay conversations against a **Version** and report how often it does the right thing, in text
and through the real voice pipeline, using only the local **reference stack**.

## 2. Goals

- A builder saves a conversation as a **scenario** and reruns it against any **Draft** or **Version**.
- A regression is visible as a lower **pass rate** in the version list and diff, before publishing or
  rolling back.
- Voice scenarios exercise Whisper, the engine and Kokoro end to end with **synthetic caller audio**,
  and show what Whisper heard against what the **caller** said.
- Everything runs on the reference stack, with no cloud models.

## 3. Non-goals

- Scoring the quality of the agent's own speech (naturalness, pronunciation).
- Judging with cloud or frontier models.
- Real recorded caller audio as a scenario source (later; fixtures may be added by hand).
- Running eval runs in parallel, or on a schedule.
- A/B traffic splits (product v2).

## 4. User scenarios

- As an **agent builder**, I want to save a good console conversation as a scenario, so that I can
  check later edits still handle it.
- As an **agent builder**, I want to run my scenarios against the draft before publishing and see a
  pass rate per scenario, so that I know whether my change helped.
- As an **agent builder**, I want a persona caller that improvises toward a goal, so that I find
  failures I did not script.
- As an **agent builder**, I want voice scenarios spoken by a synthetic caller over a noisy or
  phone-quality line, so that I learn how the agent copes with imperfect audio without needing a
  phone or a person.

## 5. Functional requirements

### Scenarios
- **FR-1.** Builders MUST be able to create, edit, duplicate and delete **scenarios** per agent. A
  scenario has a name, a mode (`text` or `voice`), a **caller**, a list of **checks**, and (voice
  only) one or more audio presets.
- **FR-2.** A caller MUST be either **scripted turns** (an ordered list of lines) or a **persona** (a
  goal, a description and a maximum number of turns), played by the workspace LLM.
- **FR-3.** A builder MUST be able to save a finished test-console session as a scenario with
  scripted turns taken from its caller lines, and checks pre-filled from its outcome and variables.

### Checks
- **FR-4.** **Exact checks** MUST cover: the outcome reached; a variable equal to an expected value
  (or present, or absent); a tool called or not called; a node visited or not visited. They are
  decided from the session's record alone, with no LLM call.
- **FR-5.** **Judged checks** MUST take a plain-language criterion, be judged by the workspace LLM
  against the transcript, store the judge's reasoning, and never affect pass or fail.

### Eval runs
- **FR-6.** A builder MUST be able to start an **eval run** of selected scenarios against the draft
  or a version, with a repeat count: default 3 for scripted callers and 5 for personas, maximum 10.
- **FR-7.** Eval runs MUST queue and run in the background, one scenario repeat at a time, and each
  repeat MUST be a normal stored session (product FR-13, FR-31) marked as coming from an eval.
- **FR-8.** A repeat passes when every exact check passes. A scenario's **pass rate** in a run is the
  share of repeats that passed. Results MUST be stored against the version (or draft revision) and
  shown in the version list and in the version diff.
- **FR-9.** A run MUST be cancellable, and a repeat that errors (provider down, timeout) MUST be
  recorded as errored, not failed, and excluded from the pass rate with the error shown.

### Voice scenarios (slice 2)
- **FR-10.** Voice scenarios MUST use scripted turns; personas are text-only in this version. A voice
  scenario MUST synthesise each caller line with Kokoro using a voice other than
  the agent's, apply the scenario's audio preset, and play it into the real voice pipeline (WebRTC,
  Whisper, engine, Kokoro), waiting for the agent's reply before the next line.
- **FR-11.** Presets MUST be: `clean`; `noisy` (background noise mixed in); `phone_band`
  (narrow-band telephone audio); `hesitant` (slower speech with pauses inside the line). The noise
  MUST be generated (white, pink and babble-like), not taken from bundled recordings.
  Parameters, as built in `ovas_runtime.eval_audio` (T-7; all deterministic for a given seed):
  `noisy` mixes equal parts generated white, pink and babble-like noise (six band-limited,
  amplitude-modulated noises, 200-3000 Hz) at 25 % of the line's RMS; `phone_band` keeps 300-3400 Hz
  (100 Hz taper) and passes the line through 8 kHz sampling; `hesitant` slows the line to 1.25x its
  duration with overlap-add (pitch kept) and inserts two 250 ms silences at quiet points about a
  third and two thirds through.
- **FR-12.** A voice repeat MUST store, per caller line, the scripted text and the transcript Whisper
  produced, plus the per-turn latency (product FR-31).

## 6. Non-functional requirements

- **NFR-1 Local.** Eval runs use only the workspace LLM and the bundled speech providers; no network
  beyond them (product FR-18).
- **NFR-2 Tests.** CI tests the eval machinery with the stub LLM and fake speech; no test calls a
  real model (`.claude/rules/testing.md`).
- **NFR-3 Isolation.** Eval sessions never write long-term memory (product FR-27) and are excluded
  from latency figures shown for console sessions unless the user filters for them.
- **NFR-4 Workspace scope.** Every scenario, run and result belongs to a workspace (ADR-0002).

## 7. Data model & contracts

```ts
Scenario    { agent_id, name, mode: "text"|"voice", caller: Caller, checks: Check[],
              audio_presets: ("clean"|"noisy"|"phone_band"|"hesitant")[],   // voice only, ≥ 1
              caller_voice_id?: string }                                     // default: any voice ≠ agent's
Caller      = { kind: "scripted", turns: string[] }
            | { kind: "persona", goal: string, description: string, max_turns: number }
Check       = { kind: "exact", on: "outcome", equals: string }
            | { kind: "exact", on: "variable", name: string, equals?: unknown, present?: boolean }
            | { kind: "exact", on: "tool", name: string, called: boolean }
            | { kind: "exact", on: "node", node_id: string, visited: boolean }
            | { kind: "judged", text: string }
EvalRun     { agent_id, version_number | null, draft_revision | null, scenario_ids: string[],
              repeats: number, status: "queued"|"running"|"done"|"cancelled"|"failed",
              started_by, started_at, finished_at? }
EvalResult  { eval_run_id, scenario_id, repeat: number, preset?: string, session_id,
              status: "passed"|"failed"|"errored", error?: string,
              checks: { check_index: number, passed?: boolean, reasoning?: string }[],
              heard?: { scripted: string, transcript: string }[] }               // voice only
Session     { ..., source: "console"|"api"|"eval" }                             // product addition
```

## 8. Acceptance criteria

- **AC-1.** (FR-1, FR-2) Given an agent, when a builder creates a scripted scenario and a persona
  scenario, then both are listed and reload unchanged.
- **AC-2.** (FR-3) Given a finished console session that reached outcome `booked` with variable
  `day = "tuesday"`, when it is saved as a scenario, then its turns are the session's caller lines and
  its checks include outcome `booked` and `day = "tuesday"`.
- **AC-3.** (FR-4, FR-8) Given a scripted text scenario with an exact variable check, when an eval
  run with 3 repeats runs against a version using the stub LLM, then three eval sessions exist for
  that version and the version list shows the scenario's pass rate.
- **AC-4.** (FR-5) Given a judged check that fails, then the repeat still passes if every exact check
  passed, and the judge's reasoning is shown.
- **AC-5.** (FR-9) Given the LLM is unreachable during a repeat, then that repeat is `errored`, is
  excluded from the pass rate, and the error is shown.
- **AC-6.** (FR-7, NFR-3) Given an agent with memory on, when an eval run finishes, then no memories
  were written and the runs ran one repeat at a time.
- **AC-7.** (FR-10, FR-12) Given a voice scenario with the `phone_band` preset, when it runs in CI
  with fake speech and the stub LLM, then caller audio reached the runtime over WebRTC and the result
  stores scripted text alongside the transcript for each line.
- **AC-8.** (FR-11) Given each preset applied to the same line, then the output audio differs from
  `clean` in the documented way (noise present, band-limited spectrum, longer duration with pauses).

## 9. Open questions

- **OQ-1.** *Resolved 2026-12-13:* repeats default to 3 (scripted) and 5 (persona), maximum 10 (FR-6).
- **OQ-2.** *Resolved 2026-12-13:* voice scenarios use scripted turns only; personas are text-only
  in this version (FR-10).
- **OQ-3.** *Resolved 2026-12-13:* the `noisy` preset uses generated noise (FR-11).

## Changelog

| Version | Date | Level | Note |
| --- | --- | --- | --- |
| 1.0.2 | 2026-12-16 | patch | Implemented: T-1..T-7 merged (#159-#163, #166, #167); released in 0.8.0 |
| 1.0.1 | 2026-12-13 | patch | Audio preset parameters documented (T-7, FR-11) |
| 1.0.0 | 2026-12-13 | major | Approved by the maintainer (2026-12-13, merge of #140) |
| 0.1.1 | 2026-12-13 | patch | Tasks re-cut into vertical tickets approved by the maintainer (to-tickets, 2026-12-13) |
| 0.1.0 | 2026-12-13 | init | Draft from the roadmap grilling (product 3.1.0, #134) |