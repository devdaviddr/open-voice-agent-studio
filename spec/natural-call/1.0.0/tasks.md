---
feature: natural-call
title: A natural-feeling demo call
version: 1.0.0
status: approved
updated: 2026-12-20
---
# A natural-feeling demo call — Task Backlog

> **Stage 3 · BREAK INTO TASKS** — an ordered, testable backlog derived from `spec.md` and `plan.md`
> at this version. Tasks are small, reviewable slices in dependency order. Each cites the FR/AC it
> serves and is independently verifiable. Check items off during Stage 4 (IMPLEMENT).

## How to use
- Work top to bottom; respect `depends on`.
- A task is **done** only when its linked acceptance criteria pass (Stage 5 · TEST).
- If a task reveals a spec gap, update `spec.md`/`plan.md` and **bump the version first** (Stage 6).

## Backlog

| # | Task | Serves | Depends on | Verify by | Done | Issue |
| --- | --- | --- | --- | --- | --- | --- |
| T-1 | Runtime: a test that reproduces the half-line (two pieces, a cancelled turn) on today's bridge, then one user turn from every piece since the agent last spoke | FR-1, FR-3 | — | AC-1 | [ ] | #242 |
| T-2 | Engine: snapshot a turn and `abandon_turn()`, kept when a tool started; the bridge calls it | FR-2 | T-1 | AC-2 | [ ] | #243 |
| T-3 | Engine: run the exit judgement and the held reply at once; discard or release | FR-4, FR-6, NFR-2, NFR-3 | — | AC-3 | [ ] | #244 |
| T-4 | `pre_reply_ms` in `turn_latency`, shown in the console; `reply.discarded` in usage | FR-5, FR-6 | T-3 | AC-4 | [ ] | #245 |
| T-5 | Vet template's short greeting; a plain persona-caller message for an unreachable model host | FR-7, FR-8 | — | AC-5, AC-6 | [ ] | #246 |
| T-6 | Rehearsal on the reference stack: three persona calls (ready-for-human) | NFR-1 | T-1 to T-5 | AC-7 | [ ] | #247 |
| T-7 | Release 0.12.0 (tag: maintainer) | v1-launch FR-21 | T-6 | release steps | [ ] | #248 |

## Definition of done (this version)
- [ ] Every functional requirement (FR-N) has at least one task.
- [ ] Every acceptance criterion (AC-N) has a verifying test.
- [ ] All tasks checked off and tests passing.
- [ ] `spec.md` and `plan.md` still match what was built (else bump + reconcile).