---
feature: agent-skills
title: Agent skills vendored in-repo
version: 1.1.1
status: implemented
updated: 2026-12-24
---
# Agent skills vendored in-repo — Task Backlog

> **Stage 3 · BREAK INTO TASKS** — ordered, testable slices from `spec.md` / `plan.md`.

## How to use
- Work top to bottom; respect `depends on`.
- A task is **done** only when its linked acceptance criteria pass (Stage 5 · TEST).
- If a task reveals a spec gap, update `spec.md`/`plan.md` and **bump the version first** (Stage 6).

## Backlog

| # | Task | Serves | Depends on | Verify by | Done |
| --- | --- | --- | --- | --- | --- |
| T-1 | Vendor the 27 promoted skills into `.agents/skills/`, verbatim, with upstream MIT text and the pinned commit recorded | FR-1, FR-2, FR-3 | — | AC-1, AC-2: diff every file against the pinned upstream SHA | [x] |
| T-2 | Write `docs/agents/issue-tracker.md`: GitHub via `gh`, the pillar/capability/feature hierarchy, and the ADR-0007 precedence rule | FR-4, FR-8 | T-1 | AC-3, AC-5: prose names this repo's labels and forbids `.scratch/` for specs | [x] |
| T-3 | Write `docs/agents/triage-labels.md` with the five canonical roles mapped unchanged | FR-5 | T-1 | AC-3 | [x] |
| T-4 | Create the four missing triage labels in the GitHub tracker | FR-5 | T-3 | AC-3: `gh label list` shows all five | [x] |
| T-5 | Write `docs/agents/domain.md`: single-context layout, read-before-exploring, flag ADR conflicts | FR-6 | T-1 | AC-3 | [x] |
| T-6 | Add the `## Agent skills` block to `CLAUDE.md`; point `AGENTS.md` at it; state that the in-repo copy is authoritative | FR-7 | T-2, T-3, T-5 | AC-4: block links all three files | [x] |
| T-7 | Add `docs/agents/README.md` recording the upstream pin and how to update | FR-3, FR-2 | T-1 | AC-2: SHA and update steps present | [x] |
| T-8 | Link every vendored skill from `.claude/skills/` | FR-9 | T-1 | AC-6 | [x] |
| T-9 | Add the `invariants-reviewer` and `check-runner` subagents | FR-10 | — | AC-7 | [x] |
| T-10 | Fix the guard and session-start hooks; deny reading `.env` | FR-11 | — | AC-8 | [x] |
| T-11 | Add `scripts/check_agent_setup.py` to `make check` | FR-12 | T-8 | AC-9 | [x] |

## Definition of done (this version)
- [x] T-8 to T-11 done and AC-6 to AC-9 checked locally.
- [x] `spec.md` approved by the maintainer (merge of PR #253).