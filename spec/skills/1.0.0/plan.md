---
feature: skills
title: "Skills: reusable instruction packs for agents"
version: 1.0.0
status: approved
owner: devdaviddr
created: 2026-12-12
updated: 2026-12-12
---
# Skills: reusable instruction packs for agents — Implementation Plan

> **Stage 2 · PLAN.** The *how* for `spec.md` at this version. No new stack: skills reuse the
> patterns workspace tools already use for attaching, narrowing, snapshots, validation, diffs and
> builder-assistant operations.

## 1. Approach summary

A skill is a workspace-scoped row whose content goes into the agent spec the way tools do. The
agent spec gains `skills` refs (per agent and per Agent step). The API resolves skill content into
the session (current skills for the draft, `skill_snapshot` for a version), and the engine adds the
active skills' bodies to the step's system prompt and their tools to the step's tool list. Every
piece copies a working tools counterpart, so the risk is low and there is no new architecture.

## 2. Technology choices

| Area | Choice | Why | Alternative considered |
| --- | --- | --- | --- |
| Storage | `skills` table in Postgres (SQLAlchemy + Alembic), JSONB `tools` | Same as `tools` | Skills inside the agent spec: no reuse across agents |
| Schema | `SkillRef` and `skills` fields in `ovas_core.spec`, then `make gen` | The graph schema has one source (CLAUDE.md rule 3) | — |
| Loading | Bodies added to the system prompt | No extra LLM round trip (spec NFR-1) | A `use_skill` tool: deferred to v1.x |
| UI | Skills page beside Tools; pickers in agent settings and the step inspector | Mirrors the tools UI people already know | — |

## 3. Architecture

- **`ovas_core`**
  - `spec`: `SkillRef`, `AgentSpec.skills`, `AgentStepData.skills`.
  - A small `Skill` content model shared by the API, the runtime and the assistant.
  - `engine.TextSession`: takes `skills: dict[id, Skill]` as it takes `tools`. `_active_skills(node)`
    mirrors `_workspace_tools(node)`. `_system_prompt` appends each active skill as
    `Skill: <name>\n<rendered body>` after the step prompt. `_tools` adds the tools of active skills
    with no duplicates. `node_enter` carries the active skill names.
  - `validate`: `missing_skill`, plus `missing_tool` raised through a skill's tool list. It takes the
    workspace's skill IDs and the tools each skill lists.
  - `diff`: `skill_changes(before_snapshot, after_snapshot)` beside `tool_changes`, and attachment and
    narrowing changes from the spec diff.
  - `assistant`: `DraftSkill` and `AttachSkill` operations. A drafted skill is referenced as
    `draft:<name>` until accept, as `add_tool_from_template` does.
- **`ovas_api`**
  - `models.Skill`, a migration, `routes/skills.py` (CRUD, duplicate, secret-reference check, body cap).
  - `skills/snapshot.py`, mirroring `tools/snapshot.py`.
  - Publishing writes `skill_snapshot`, and `referenced_tool_ids` also walks the snapshotted skills'
    tools so that those tools land in `tool_snapshot`.
  - The internal session payload gains `skills`.
  - Assistant accept creates drafted skills and swaps in their IDs.
- **`ovas_runtime`**: reads `skills` from the session payload and passes them to `TextSession` (text and
  voice share the engine bridge, so voice gets skills for free).
- **`apps/web`**
  - A Skills page (list, editor with a Markdown body and a tool picker, duplicate, delete).
  - A skill picker in agent settings and in the Agent step inspector.
  - Active skills on the console's step row.
  - The diff view renders skill changes.

## 4. Data & contracts

As spec §7. Migration `00NN_skills`:

```
skills(id uuid pk, workspace_id fk → workspaces on delete cascade, name varchar(64),
       description text, body text, tools jsonb default '[]', updated_at timestamptz,
       unique (workspace_id, name))
agent_versions.skill_snapshot jsonb null
```

## 5. Key decisions & trade-offs

- **DD-1.** Always loaded, not on demand. This was decided in the grilling (Q17) because an on-demand
  load adds an LLM round trip to a voice turn, and CPU LLM legs already take ~1.6 s p50 (#118).
- **DD-2.** Skill tools are added on top of a step's own narrowing (Q18). A step narrowed to "no
  tools" that activates a skill still gets that skill's tools; that is the point of a skill.
- **DD-3.** Snapshot on publish (Q19), the same contract as the tools' `tool_snapshot` (#56).
- **DD-4.** Skill tools join `tool_snapshot` rather than being nested in `skill_snapshot`. One place
  holds tool definitions for a version, so the internal tool-call endpoint does not change.
- **DD-5.** Secret references are refused in skill bodies (spec FR-6). Skill text reaches the LLM
  verbatim, so a resolved secret would leak.
- **DD-6.** No new ADR. This extends existing decisions (ADR-0011 snapshots, ADR-0012 tools,
  ADR-0021 assistant operations) without changing any of them.

## 6. Risks & mitigations

- **Risk:** Long skills slow every turn in a step. **Mitigation:** the body cap (OQ-1) and a warning
  on the combined size per step.
- **Risk:** Skill instructions conflict with the step prompt. **Mitigation:** skills come after the
  step prompt under a labelled heading, and the console shows which skills were active (FR-10), so
  conflicts are visible.
- **Risk:** The assistant drafts a skill that duplicates an existing one. **Mitigation:** the
  assistant's context lists existing skills (name and description), as it lists tools.

## 7. Rollout & observability

- Ships in one minor release after S1's tasks are done. Existing agents are unaffected (spec
  NFR-3).
- `node_enter.skills` makes skill activity visible per session; no new metrics.
- Rollback: an agent stops using a skill by detaching it, or by moving the `live` pointer back to a
  version without it.