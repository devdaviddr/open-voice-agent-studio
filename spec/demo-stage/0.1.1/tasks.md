---
feature: demo-stage
title: Demo stage: watch a simulated call as two agents talking
version: 0.1.1
status: implemented
updated: 2026-12-20
---
# Demo stage: watch a simulated call as two agents talking — Task Backlog

> **Stage 3 · BREAK INTO TASKS.** Tracer-bullet tickets from `to-tickets`. Each T-N is a GitHub
> issue, a sub-issue of #193, with native blocking edges, in milestone v0.10.0. T-1 and T-6 have no
> blockers.

| # | Ticket | Serves | Blocked by | Labels | Issue |
| --- | --- | --- | --- | --- | --- |
| T-1 | Watch a simulated call on a side-by-side demo stage | FR-1–FR-6 | — | feature, ready-for-agent | #194 |
| T-2 | Show each message travelling between caller and agent | FR-7, FR-8 | T-1 | feature, ready-for-agent | #196 |
| T-3 | Show the agent's step, collected details and tool calls on the stage | FR-4, FR-9, FR-10 | T-1 | feature, ready-for-agent | #197 |
| T-4 | Flow layout: the call rolling beside the live flow | FR-11–FR-13 | T-1 | feature, ready-for-agent | #198 |
| T-5 | Add a step ticker under the flow layout | FR-14 | T-4 | feature, ready-for-agent | #199 |
| T-6 | Get steps to the browser as they fire during a voice call | FR-15, FR-16 | — | feature, ready-for-agent | #195 |
| T-8 | Poll every 500 ms while the stage is open, and the end-to-end test | FR-16, AC-13 | T-1, T-6 | chore | #208 |
| T-9 | Flow layout polish: speaker feedback, one line per turn, spaced and followed flow | FR-17–FR-20 | T-4 | feature | #211 (PR #210) |
| T-7 | Release 0.10.0 | v1-launch FR-21 | T-1 to T-6 | chore, ready-for-agent (tag: maintainer) | #201 |

T-9 (AC-14 to AC-16) was added in 0.1.1 after trying the stage on a call; T-8 is the poll and end-to-end test left out of T-1 to T-6; T-7 stays the release.

The acceptance criteria for T-1 to T-6 are in their issues; each maps to the AC-N in `spec.md`.

### T-7: Release 0.10.0

**What to build:** A `chore(release): 0.10.0` PR into `develop` (`version.py set 0.10.0`, `uv lock`,
CHANGELOG entry, `RELEASE.md` for 0.10.0 with 0.9.0's moved to `docs/releases/`, ROADMAP marked, README
status line, spec statuses), then the `Release 0.10.0` PR into `main`. The maintainer tags `v0.10.0`
and publishes the release.

**Acceptance criteria**
- [ ] CI is green on the `v0.10.0` tag run and the release is published.

## Definition of done (this version)

- [ ] Every functional requirement (FR-N) has at least one ticket.
- [ ] Every acceptance criterion (AC-N) has a verifying test.
- [ ] All tickets closed and tests passing.
- [ ] `spec.md` and `plan.md` still match what was built (else bump and reconcile).