---
feature: skills
title: "Skills: reusable instruction packs for agents"
version: 1.0.0
status: approved
owner: devdaviddr
created: 2026-12-12
updated: 2026-12-12
---
# Skills: reusable instruction packs for agents — Specification

> **Stage 1 · SPECIFY.** Milestone S1 of `spec/product/2.0.0`. It implements product FR-38 (skills)
> and AC-38. Capability ticket: #123 (pillar #10). The design was settled in the roadmap grilling
> session on 2026-12-12; the decisions are recorded in §3 and in `plan.md` §5.

## 1. Problem & context

A builder who wants an agent to behave well in a recurring situation (booking etiquette, how to
escalate, what to say about refunds, how to spell out a confirmation code) has two places to put
that guidance today: the agent prompt, which every step sees, or one step's prompt, which only that
agent sees. Neither reuses well. The same guidance gets pasted into several agents and drifts, and
the tools that go with it (the calendar tools that "booking" needs) have to be remembered and
attached separately each time.

The builder assistant can create flows and tools, but it has no reusable unit of behaviour to write
or pick from, so every agent it builds starts its guidance from scratch.

## 2. Goals

- A builder writes a piece of guidance once, as a skill, and reuses it across agents and steps.
- Attaching a skill brings the tools it needs with it, only where the skill is active.
- Published versions never change when a skill is edited later, as with tools.
- The builder assistant can write and attach skills through its normal proposals.
- Adding skills does not add an LLM round trip to a voice turn.

## 3. Non-goals

- On-demand loading (a `use_skill` tool that loads a skill's body when the LLM asks). v1.x.
- Importing or exporting Claude-style `SKILL.md` files. v1.x.
- Skills that contain workflow (sub-flows, nodes, edges), scripts or attached files.
- An edit history for a skill. Version snapshots (FR-7) are the history that matters.
- Sharing skills across workspaces, or a gallery of ready-made skills.

## 4. User scenarios

- As a **builder**, I want to write "Booking etiquette" once and attach it to my three booking
  agents, so that a fix to it reaches all three drafts at once.
- As a **builder**, I want a skill to switch on only in the step where it matters, so that other
  steps' prompts stay short and fast.
- As a **builder**, I want attaching "Check availability" to also make the calendar tools available
  in that step, so that I don't have to remember which tools go with it.
- As a **builder**, I want my published version to keep the skill text it was tested with, so that
  editing a skill never changes what live callers hear until I publish again.
- As a **builder**, I want to ask the assistant to "add a skill for escalating to a human" and
  review the skill it proposes before anything is created.
- As a **builder testing an agent**, I want the console to show which skills are active in the
  current step, so that I can tell why the agent behaved the way it did.

## 5. Functional requirements

- **FR-1. Skill library.** Each workspace MUST have a library of skills. A skill has a name, a
  one-line description, a Markdown body of instructions, and an optional list of tools it needs
  (workspace tools and built-ins). Builders MUST be able to create, edit, duplicate and delete
  skills in the studio and through the REST API. Names are unique within a workspace.
- **FR-2. Attach and narrow.** Skills MUST attach per agent and MAY be narrowed per Agent step,
  exactly as tools are (product FR-23): a step with no skill list uses every attached skill; a step
  with a list uses only those, and an empty list means none.
- **FR-3. Always loaded.** When an Agent step runs, the instructions of every skill active in that
  step MUST be added to the step's system prompt, after the step prompt, each under its skill name.
  `{{variable}}` references in a skill body MUST render as they do in prompts (product FR-25). No
  extra LLM call is made to load a skill.
- **FR-4. Skill tools.** The tools a skill lists MUST be offered to the LLM in every step where the
  skill is active, in addition to the step's own tools, and in no other step. A tool offered by
  both MUST appear once.
- **FR-5. Validation.** A draft that references a skill that no longer exists MUST show a
  `missing_skill` error on the agent (or on the step that narrows to it), which blocks publishing. A
  skill that lists a missing tool MUST show a `missing_tool` error on every draft where it is
  attached.
- **FR-6. No secrets in skills.** A skill body MUST NOT contain `{{secrets.…}}` references. Saving
  one MUST be refused with a clear error. Secrets stay inside tools (product FR-24).
- **FR-7. Snapshot on publish.** Publishing MUST snapshot the content (name, description, body,
  tools) of every skill the version uses, and the tools those skills list MUST be part of the
  version's tool snapshot. Sessions on a version MUST use its snapshot; sessions on the draft use
  current skills.
- **FR-8. Diff.** The version diff (product FR-12) MUST list skills attached or detached, steps
  whose skill narrowing changed, and changes to a snapshotted skill's description, body or tools.
- **FR-9. Builder assistant.** The builder assistant MUST be able to propose a new skill (created
  only when the proposal is accepted) and to attach a skill to the agent or narrow it to a step.
  These are validated proposal operations like its tool operations (ADR-0021).
- **FR-10. Visible in the console.** When a session enters an Agent step, the stored `node_enter`
  event and the test console MUST show the names of the skills active in that step.

## 6. Non-functional requirements

- **NFR-1 Latency.** Skills add no LLM round trip (FR-3). The only cost is longer prompts; a skill
  body is capped at **4,000 characters** (refused on save) so one skill cannot blow up every turn's
  input, and validation warns when the skills active in one step exceed 8,000 characters together.
- **NFR-2 Workspace isolation.** Every skill query is workspace-scoped (ADR-0002). A skill ID from
  another workspace behaves as missing.
- **NFR-3 Compatibility.** The graph schema change is additive with defaults (`skills` empty, step
  `skills` null), so existing drafts and published versions load and run unchanged (product NFR-8).
- **NFR-4 Accessibility.** The Skills page and the skill pickers meet the same keyboard and label
  standards as the Tools page.

## 7. Data model & contracts

```
Skill   { id, workspace_id, name (1–64, unique per workspace), description (one line),
          body (Markdown), tools: ToolRef[], updated_at }

AgentSpec.skills:          SkillRef[]          (default [])
AgentStepData.skills:      SkillRef[] | null   (null = all attached skills)
SkillRef                   { skill_id }

Version.skill_snapshot:    { skill_id → { name, description, body, tools } }

REST (workspace-scoped, in the OpenAPI document):
  GET    /skills                 list
  POST   /skills                 create            → 201 Skill | 422 (name taken, secret reference)
  GET    /skills/{id}            read
  PUT    /skills/{id}            update            → 200 Skill | 422
  POST   /skills/{id}/duplicate  duplicate         → 201 Skill
  DELETE /skills/{id}            delete            → 204

Builder assistant operations (ADR-0021):
  draft_skill   { skill: {name, description, body, tools}, attach: bool }
                referenced as "draft:<name>" until the proposal is accepted
  attach_skill  { skill: SkillRef }
  (narrowing per step goes through update_node on AgentStepData.skills)

Event: node_enter { node_id, skills?: string[] }   (names of active skills; Agent steps only)
Validation codes: missing_skill, missing_tool (existing code, now also raised through skills),
                  skills_too_long (warning)
```

## 8. Acceptance criteria

- **AC-1.** (FR-1, NFR-2) Given two workspaces, when a builder creates, edits, duplicates and
  deletes a skill through the API, then each call behaves as specified and the other workspace
  can neither list nor read it; a second skill with the same name is refused.
- **AC-2.** (FR-2, FR-3) Given an agent with skills A and B and a step narrowed to A, when the
  session runs that step, then the LLM's system prompt contains A's body and not B's; in an
  un-narrowed step it contains both; with an empty list, neither.
- **AC-3.** (FR-3) Given a skill body `Greet {{name}} by name`, when the session has `name = "Ana"`,
  then the prompt contains "Greet Ana by name".
- **AC-4.** (FR-4) Given skill A listing workspace tool T and a step narrowed to skill A with no step
  tools, then the LLM at that step is offered T, and at a step where A is inactive it is not; a tool
  listed by both the step and the skill is offered once.
- **AC-5.** (FR-5) Given a draft attaching a skill that is then deleted, then validation reports
  `missing_skill` and publishing is blocked; given a skill whose listed tool is deleted, then
  validation reports `missing_tool` on drafts using it.
- **AC-6.** (FR-6) Given a skill body containing `{{secrets.CRM_KEY}}`, when it is saved, then the
  API refuses it with 422 and nothing is stored.
- **AC-7.** (FR-7) Given version v1 published with skill A, when A's body is edited, then a session on
  v1 uses the old body and a draft session uses the new one; a tool listed only by A is in v1's tool
  snapshot.
- **AC-8.** (FR-8) Given v1 and v2 differ by skill A's body and by a step's skill narrowing, then
  the diff lists exactly those two changes.
- **AC-9.** (FR-9) Given the assistant is asked to add an escalation skill, then it proposes a
  `draft_skill` (and attachment); nothing is created before Accept; after Accept the skill exists
  in the library and the draft references it by its new ID.
- **AC-10.** (FR-10) Given a console session entering a step with skill A active, then the stored
  `node_enter` event lists "A" and the console shows it.

## 9. Open questions

- **OQ-1.** *Resolved:* 4,000 characters per skill body, refused on save; a validation warning
  (`skills_too_long`) when a step's active skills exceed 8,000 characters together (NFR-1).
- **OQ-2.** *Resolved:* deleting a skill that drafts use is allowed; those drafts then show
  `missing_skill` (FR-5), matching how deleted tools behave.

## Changelog

| Version | Date | Level | Note |
| --- | --- | --- | --- |
| 1.0.0 | 2026-12-12 | major | Approved by the maintainer (2026-12-12, merge of PR #125) |
| 0.1.0 | 2026-12-12 | init | Initial draft from the roadmap grilling session (product FR-38, #123) |