---
feature: skills
title: "Skills: reusable instruction packs for agents"
version: 1.0.0
status: approved
owner: devdaviddr
created: 2026-12-12
updated: 2026-12-12
---
# Skills — Task Backlog

> **Stage 3 · BREAK INTO TASKS.** Vertical slices in dependency order. One PR per task; each PR
> passes `make check` and names the tasks and ACs it covers. GitHub issues are opened per task
> (`/to-tickets`, part of #123) once this spec is approved.

## How to use
- Work top to bottom; respect `depends on`.
- A task is **done** only when its linked acceptance criteria pass.
- If a task reveals a spec gap, update `spec.md`/`plan.md` and **bump the version first**.

## Backlog

| # | Task | Serves | Depends on | Verify by | Slice | Done |
| --- | --- | --- | --- | --- | --- | --- |
| T-1 | Skill library: table and migration, CRUD + duplicate API with secret-reference refusal and body cap, Skills page and editor | FR-1, FR-6 | — | AC-1, AC-6 | 1 Library | [ ] |
| T-2 | Schema and engine: `SkillRef` fields + `make gen`; engine adds active skills to the prompt and their tools to the step; `node_enter.skills`; runtime passes draft skills | FR-2, FR-3, FR-4, FR-10 | T-1 | AC-2, AC-3, AC-4 | 2 Agents | [ ] |
| T-3 | Builder UI: attach skills in agent settings, narrow in the step inspector; console shows active skills | FR-2, FR-10 | T-2 | AC-10 | 2 | [ ] |
| T-4 | Validation: `missing_skill`, `missing_tool` through skills, `skills_too_long` warning, shown on canvas, blocks publish | FR-5 | T-2 | AC-5 | 2 | [ ] |
| T-5 | Versions: `skill_snapshot` at publish, skill tools join `tool_snapshot`, version sessions use the snapshot; skill changes in the diff view | FR-7, FR-8 | T-4 | AC-7, AC-8 | 3 Versions | [ ] |
| T-6 | Builder assistant: `draft_skill` and `attach_skill` operations, existing skills in its context, accept creates and swaps IDs | FR-9 | T-5 | AC-9 | 4 Assistant | [ ] |
| T-7 | E2E: create a skill, attach and narrow it, see it active in the console, publish, edit, confirm the version keeps the old text | all | T-6 | AC-2, AC-7, AC-10 | 4 | [ ] |

## Test seams

- **Engine (main seam):** `TextSession` with the stub LLM from `ovas_core.testing`, asserting the
  system prompt and tool list it receives. Prior art: the tool tests (e.g. `test_agent_calls_an_attached_tool`) in
  `packages/core/tests/test_engine.py`.
- **API over HTTP:** the skills routes, publish, sessions and diff through the test client. Prior
  art: `services/api/tests/test_tools.py` and `test_versions.py`.
- **Assistant operations:** apply and accept proposals. Prior art: `test_assistant.py` in core and
  API.
- **E2E:** one Playwright flow (T-7). Prior art: `apps/web/e2e/tools.e2e.ts`.

Tests check behaviour seen at these seams (prompt content, offered tools, API responses, diff
entries), never private helpers.