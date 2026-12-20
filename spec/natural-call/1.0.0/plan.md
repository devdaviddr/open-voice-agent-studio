---
feature: natural-call
title: A natural-feeling demo call
version: 1.0.0
status: approved
updated: 2026-12-20
---
# A natural-feeling demo call — Implementation Plan

> **Stage 2 · PLAN.** The *how* for `spec.md` 0.1.0. Every decision traces to an FR or NFR. Facts
> about pipecat are from the pinned 1.18 install as described in `pipeline/bridge.py`; each ticket
> confirms its part in a test before changing behaviour.

## Where the work sits

| Area | Files | FR |
| --- | --- | --- |
| Runtime bridge: one user turn from several pieces | `services/runtime/src/ovas_runtime/pipeline/bridge.py`, `pipeline/session.py` | FR-1, FR-3 |
| Engine: take back an abandoned turn | `packages/core/src/ovas_core/engine.py` | FR-2 |
| Engine: judge and reply at once | `packages/core/src/ovas_core/engine.py` | FR-4, FR-6, NFR-2, NFR-3 |
| Latency field and console line | `pipeline/session.py` (turn instrumentation), `apps/web/src/builder/console.tsx`, `stage-view.tsx` | FR-5 |
| Template and persona error | `packages/core/src/ovas_core/templates.py`, `services/api/src/ovas_api/routes/scenarios.py` | FR-7, FR-8 |

## Decisions

### D-1 One turn from several pieces (FR-1, FR-3)

Today `_run_turn` sends only `user_turns[-1]` to the engine. When a barge-in cancels a turn, the
pieces before the newest are lost to the engine, although the cancelled turn may already have
acted on the first.

The bridge keeps `answered_turns`: the user-turn count when the agent last started speaking (from
the `speaking_started` events the session already emits). On a new context run it hands the engine
every user turn after `answered_turns`, joined with a space, and, if the engine turn before it was
cancelled with nothing spoken, first asks the engine to take that turn back (D-2). Once the agent has
spoken, `answered_turns` moves up and the next piece is a turn of its own (FR-3). Barge-in itself is
unchanged.

### D-2 Taking a turn back (FR-2)

`TextSession.user_message` records a snapshot before it acts: current step, `replies_in_node`,
`reply_owed`, variables (deep copy) and history length. A new `abandon_turn()` restores it and emits
`turn_abandoned {reason: "caller_continued"}`, unless a tool started during the turn (a flag set where
`tool_call` is emitted), in which case it does nothing and returns `False`; the bridge then treats the
new speech as a new turn. Usage counters are not rolled back: the model calls happened.

### D-3 Judge and reply at once (FR-4, FR-6, NFR-2, NFR-3)

In `user_message`, when the current step is an Agent step with at least one LLM-judged exit, the
engine starts the reply's model stream as a task that only collects chunks into a queue (no tokens
emitted, no tools run), and awaits the exit judgement meanwhile:

- An exit fires: cancel the reply task, count `reply.discarded`, advance as today.
- No exit fires: `_respond` consumes the already-started stream instead of opening a new one, so the
  emitted text and events are exactly those of the sequential path (NFR-3).

CEL and unconditional exits keep their order (they decide without a model call), so steps without an
LLM-judged exit never start a speculative reply (NFR-2). Text sessions share the path: same content,
earlier first token.

### D-4 Seeing the cost (FR-5, FR-6)

The engine notes when a user turn arrives and when the reply's first token is emitted; the voice
turn instrumentation adds the difference as `pre_reply_ms` to `turn_latency`. The console's latency
line adds "pre-reply N ms" when present. `_count("reply", "discarded")` extends the per-call tally.

### D-5 Opening and failure (FR-7, FR-8)

The vet template's `first_message` becomes one sentence of at most 15 words (copy reviewed in the PR).
The persona-caller route maps `connection` and `timeout` failures to a message that names Settings →
LLM and the host being awake; other failures keep today's message.

## Risks

- **D-3 cost.** A discarded reply is a wasted model call on the GPU box; NFR-2 bounds it to one per
  turn. If a small model's judgement is much slower than its first token, the saving is the reply's
  time to first token, not the judgement's.
- **D-1 and pipecat.** The interruption path is pipecat's; if a cancelled turn's context run does not
  arrive as described, T-1's test shows it first and the spec is revised before code changes.
- **Measurement.** NFR-1 is on the maintainer's hardware; CI checks the mechanisms (AC-1 to AC-6),
  the rehearsal (AC-7) checks the feel.

## Releasing

0.12.0 is a minor, with the same release steps as 0.11.0 (`spec/v1-launch` 1.2.1).