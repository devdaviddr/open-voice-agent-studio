---
feature: live-chat
title: Live chat: talk to a published agent with an animated orb and a reacting panel
version: 1.0.0
status: implemented
updated: 2026-12-20
---
# Live chat: talk to a published agent with an animated orb and a reacting panel — Implementation Plan

> **Stage 2 · PLAN.** The *how* for `spec.md` at this version.

## 1. Approach

Prefactor first: the test console already does typed turns, push-to-talk, read-aloud and real-time
voice calls, all inside one large component. Lift the session plumbing it needs (start a text session
against a target, send a turn, stream replies, push-to-talk, read-aloud queue, voice call handle) into
hooks in `src/api/` and `src/chat/`, keeping the console's behaviour. Then build the chat view as a new
full-screen route beside the builder, over one pure reducer, and add `show_card` to the engine last.

## 2. Decisions

### Route and entry points (FR-1–FR-3)

`/agents/$agentId/chat`, a sibling of the builder route (full screen, no sidebar), loading the agent
and its live version number. Publish's dialog gets a second submit, **Publish and open chat**, that
navigates after the publish resolves. **Open chat** in the builder header and the Agents row shows
when `live_version` is set. Sessions start with target `live` (`SessionTarget` already allows it).

### Chat reducer is the seam (FR-4–FR-15)

A pure `nextChat(state, input)` folds:

- text stream messages (tokens, replies, engine events) and voice feed items (`voiceFeed`);
- local inputs: mic down/up, typed send, reply audio started/ended, audio level samples, call status.

Its state holds: the orb (`ready | listening | thinking | speaking`, level), the chat lines, the
current step, and the panel cards (newest first, the details card updated in place, tool cards keyed
by call). Components only render state; tests drive the reducer with input sequences (prior art:
`stage.test.ts`, `activity.test.ts`).

### Orb (FR-8–FR-10, FR-17)

A CSS orb (radial gradient, blurred halo) whose colour follows the state and whose scale follows
`level` (0–1), eased per animation frame. The level comes from an `AnalyserNode` on the reply audio
element (read-aloud) or the remote voice track, and on the microphone while listening, reusing the
`watchSpeaking` analyser setup in `api/voice.ts` but reporting the RMS level instead of a boolean.
Reduced motion: colour only.

### Panel cards (FR-11–FR-15)

Cards are a discriminated union: `details`, `tool`, `knowledge`, and `shown` (from `show_card`, with
`choices | summary | list | notice`). Rendered with shadcn `card` and `button`; text only. A `choices`
option click sends its text as a typed turn.

### `show_card` (FR-12)

In `ovas_core`: add `show_card` to `BuiltinTool`, a `Card` Pydantic model (kind, title, options ≤ 6,
fields, items, text, each with length caps), and a `BUILTIN_TOOLS` entry whose JSON schema is generated
from `Card`. The engine validates the arguments; on success it emits `card` with the card and returns
"Shown." to the model; on failure it returns the validation error to the model (as `set_variable`
does) and emits nothing. Voice sessions flush `card` like the other live events. `make gen` after.

### Voice (FR-4, FR-6)

Push-to-talk reuses `use-push-to-talk.ts` (STT service, then a typed turn). **Call** reuses the voice
call handle from the console; while live, the panel reads the session's events polled every 500 ms
(`livePollInterval(true)`).

## 3. Testing decisions

- One seam: the chat reducer, tested from input sequences. Tests assert what the view shows, never
  timers or animation classes.
- A few render tests of the page from fixed states (orb label, panel order, choices click).
- Engine tests for `show_card`: valid card emits `card`; invalid arguments are rejected with no event
  (prior art: the `set_variable` tests).
- One Playwright test on the stub LLM for AC-11: the stub learns to call `show_card` with a
  `choices` card when the user says "options".

## 4. Risks

- **Small models and tools.** A local model may never call `show_card`, or call it badly. The panel
  is useful from events alone, invalid calls are rejected, and the tool is opt-in per step.
- **Console regressions from the prefactor.** The console's existing tests and e2e must stay green
  before any chat view code lands (T-1 is the prefactor alone).
- **Audio level cost.** One analyser per side at animation-frame rate; stop it when idle.