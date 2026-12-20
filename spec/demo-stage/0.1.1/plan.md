---
feature: demo-stage
title: Demo stage: watch a simulated call as two agents talking
version: 0.1.1
status: implemented
updated: 2026-12-20
---
# Demo stage: watch a simulated call as two agents talking — Implementation Plan

> **Stage 2 · PLAN.** The *how* for `spec.md` at this version.

## 1. Approach

Prefactor first: lift the simulated call's state out of the test console into a shared call store,
so the console and the stage observe one call. Then add a pure stage reducer and render two layouts
from it. The stage is an overlay over the builder page, not a route, so the call's WebRTC peer and
audio graph never unmount. Last, make the voice runtime store branch, detail and tool events as they
happen.

## 2. Decisions

### Call store (FR-2, FR-3)

The console's simulated-call state (status, items, speaking flags, turn and total, voice, ending, the
`SimulatedCall` handle) moves into a small Zustand store beside the builder store. The console keeps
its behaviour and reads from it; the stage reads the same store. Stop calls the same `stop()`.

### Stage reducer is the seam (FR-4, FR-6–FR-10, FR-13, FR-14)

A pure `nextStage(state, input)` folds:

- voice feed items (`voiceFeed`, already used by the console): turns, `turn_latency`, engine events;
- simulated call callbacks: `onCallerLine`, `onCallerSpeaking`, `onAgentSpeaking`, `onFinished`;
- call status changes.

Its state holds: messages (`caller` | `agent` | `tool` | `knowledge` | `system`), each with the step
active when it was said or heard and, for agent replies, the latency breakdown; who is speaking; turn
and total; collected details; ticker items; the ending. Said vs heard: the caller line from
`onCallerLine` is paired with the next stored caller message; "heard as" shows when the normalised
texts differ. Canvas activity (active node, firing edge, visited trail) keeps using `nextActivity`.

### Layouts (FR-6, FR-11, FR-12)

Both layouts are presentational components over `StageState`. The flow layout renders the builder's
existing node and edge components read-only (the version view's `ReadOnlyCanvas` pattern) and eases
the viewport to the active node with React Flow's `setCenter`; following off calls `fitView`.

### Event timing (FR-15, FR-16)

The voice session's flush set adds `edge`, `variable_set`, `variable_rejected`, `tool_call` and
`tool_result`. The stage sets its own session query with `refetchInterval: 500` while open; the
console's 2 s query is unchanged.

## 3. Testing decisions

- One seam: the stage reducer, tested from input sequences (prior art: `activity.test.ts`, the voice
  feed tests). Tests assert what the stage shows, never timers or animation classes.
- A few render tests per layout from a fixed state (prior art: `simulate-caller.test.tsx`).
- A runtime test for the new flush points beside the turn-boundary flush tests.
- One Playwright test on the stub LLM for AC-13.

## 4. Risks

- **Overlay and full screen:** some browsers refuse full screen outside a click; F is always a key
  press, and the stage works without full screen.
- **Event volume:** flushing on more events means more small POSTs per turn; a turn has a handful of
  such events, so this stays well below the text console's rate.
- **Said vs heard pairing:** if a stored caller message is missing, the line shows as said, with no
  "heard as".

## 5. Release

Ships as 0.10.0, a minor release, before 1.0.0-rc.1 (`spec/v1-launch/1.1.0`). Same steps as 0.9.0: a
`chore(release): 0.10.0` PR into `develop`, a `Release 0.10.0` PR into `main`, then the maintainer tags
`v0.10.0` and publishes the GitHub release.

## Changelog

| Version | Date | Level | Note |
| --- | --- | --- | --- |
| 0.1.0 | 2026-12-18 | init | Initial draft |