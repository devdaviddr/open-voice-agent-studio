---
feature: live-chat
title: Live chat: talk to a published agent with an animated orb and a reacting panel
version: 1.0.0
status: implemented
updated: 2026-12-20
---
# Live chat: talk to a published agent with an animated orb and a reacting panel — Task Backlog

> **Stage 3 · TASKS.** Tracer-bullet tickets from `spec.md` and `plan.md` (Pocock `to-tickets`).
> Agreed by the maintainer on 2026-12-20. One GitHub issue per ticket, sub-issues of #216 with native
> blocking edges, milestone v0.11.0.

| ID | Title | Covers | Blocked by | Labels | Issue |
| --- | --- | --- | --- | --- | --- |
| T-1 | Prefactor: lift the console's session, push-to-talk and read-aloud into hooks | — | — | chore, ready-for-agent | #218 |
| T-2 | Chat view: publish and open chat, typed turns against live, spoken replies | FR-1–FR-5, FR-7, FR-10, FR-18; AC-1–AC-4, AC-12 | T-1 | feature, ready-for-agent | #219 |
| T-3 | Orb: four states that follow the real audio level | FR-8–FR-10, FR-17; AC-6, AC-7 | T-2 | feature, ready-for-agent | #220 |
| T-4 | Panel: details, tool and knowledge cards from session events | FR-11, FR-14, FR-15; AC-8 | T-2 | feature, ready-for-agent | #221 |
| T-5 | `show_card`: the agent shows choices, summaries, lists and notices | FR-12, FR-13; AC-9, AC-10 | T-4 | feature, ready-for-agent | #222 |
| T-6 | Push-to-talk and real-time Call in the chat view | FR-4, FR-6; AC-3, AC-5 | T-2, T-3 | feature, ready-for-agent | #223 |
| T-7 | Narrow layout and the end-to-end test | FR-16; AC-11 | T-4, T-5, T-6 | feature, ready-for-agent | #224 |
| T-8 | Release 0.11.0 | v1-launch FR-21 | T-1 to T-7 | chore, ready-for-agent (tag: maintainer) | #225 |

T-3 and T-4 can run in parallel after T-2. T-1 changes no behaviour: the console's tests and e2e stay
green.

## Definition of done (this version)

- [x] Every functional requirement (FR-N) has at least one ticket.
- [x] Every acceptance criterion (AC-N) has a verifying test.
- [x] All tickets closed and tests passing.
- [x] `spec.md` and `plan.md` still match what was built (else bump and reconcile).