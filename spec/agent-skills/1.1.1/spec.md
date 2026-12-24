---
feature: agent-skills
title: Agent skills vendored in-repo
version: 1.1.1
status: implemented
owner: devdaviddr
created: 2026-12-04
updated: 2026-12-24
---
# Agent skills vendored in-repo — Specification

> **Stage 1 · SPECIFY** — capture the problem and scope. This file is the source of truth for
> *what* and *why*. The *how* lives in `plan.md`; the *do* lives in `tasks.md`.

## 1. Problem & context

Coding agents working on this repo have no shared, portable process. Each agent brings its own
habits, so the same task produces different quality depending on which harness is open. The repo
already encodes *what* to build (specs in `spec/`) and *why* a decision was made (`docs/adr/`), but
nothing encodes *how work is carried out*: grilling before building, red-green-refactor for bugs,
two-axis review before merge.

Matt Pocock's [skills](https://github.com/mattpocock/skills) (MIT) cover exactly that gap, and their
flow lines up with the pipeline this repo already runs: his `to-spec` → `to-tickets` → `implement`
maps onto spec → plan → tasks → implement. But they were installed on one machine, in one user's
home directory. A fresh clone, a second machine, or a different agent gets none of it, and the
skills that touch the issue tracker (`to-tickets`, `triage`, `wayfinder`) cannot work without
per-repo configuration they were never given: this repo tracks work as GitHub issues with a
`pillar`/`capability`/`feature` hierarchy, which those skills know nothing about.

## 2. Goals

- Every agent, on any machine, gets the same process skills from a `git clone` alone.
- The skills can read and write this repo's real issue tracker, so tickets stop living only in chat.
- One obvious place for agents to look, regardless of which harness they are.
- Upstream skills stay updatable without losing anything this repo needs.

## 3. Non-goals

- Rewriting or localising the upstream skill bodies. They are vendored verbatim so `git pull` from
  upstream stays possible; customisation belongs in `docs/agents/`, which is what upstream designs
  for.
- The `misc/`, `in-progress/` and `deprecated` buckets upstream keeps around. Only the promoted set
  ships here.
- Replacing this repo's spec-driven process (ADR-0007). Upstream's flow supplements it; where the
  two overlap, ADR-0007 wins.
- Enforcing skill usage in CI or hooks. Skills are opt-in per session; `make check` stays the gate.

## 4. User scenarios

- As a maintainer opening this repo on a new machine, I want the process skills present without a
  separate install step, so that agent behaviour does not depend on my home directory.
- As an agent, I want to know where issues live and which labels mean "ready for me", so that I can
  turn a spec into tickets without guessing.
- As a contributor, I want the skills' own instructions untouched, so that I can compare them against
  upstream and take updates.

## 5. Functional requirements

- **FR-1.** The repo MUST vendor the promoted upstream skill set (the 27 skills in `engineering/` and
  `productivity/`) under `.agents/skills/`, with each skill as a directory containing `SKILL.md`.
- **FR-2.** Vendored skill files MUST be byte-identical to the pinned upstream commit, so that an
  update is a plain diff.
- **FR-3.** The vendored set MUST include upstream's MIT licence text and record the upstream commit
  it was taken from.
- **FR-4.** The repo MUST define its issue-tracker conventions (GitHub, `gh` CLI) in
  `docs/agents/issue-tracker.md`, including how the existing `pillar`/`capability`/`feature`/`gap`/
  `chore` labels relate to the skills.
- **FR-5.** The repo MUST map the five canonical triage roles to label strings in
  `docs/agents/triage-labels.md`, and those labels MUST exist in the GitHub tracker.
- **FR-6.** The repo MUST state where domain docs live (`GLOSSARY.md` at root, `docs/adr/`) in
  `docs/agents/domain.md`.
- **FR-7.** `CLAUDE.md` MUST carry an `## Agent skills` block pointing at those three files, and
  `AGENTS.md` MUST point readers at the same block. Skills are for every agent, not only Claude.
- **FR-8.** Where upstream's process conflicts with ADR-0007 (spec-driven development), the repo MUST
  state in writing which one wins.

- **FR-9.** Every vendored skill MUST be linked from `.claude/skills/<name>` to its directory under
  `.agents/skills/`, because Claude Code does not read `.agents/skills/` (checked on 2.1.357, 2026-12-24:
  none of the 27 were listed). Links, not copies, so FR-2 still holds.
- **FR-10.** The repo MUST provide project subagents in `.claude/agents/`: `invariants-reviewer`
  (CLAUDE.md rules 3, 4 and 5; read-only) and `check-runner` (runs `make check` and reports failures).
- **FR-11.** The Bash guard MUST block force-pushes to `develop` as well as `main`, Claude's settings
  MUST deny reading `.env`, and the session-start hook MUST print no errors.
- **FR-12.** `make check` MUST fail when a vendored skill has no working link.

## 6. Non-functional requirements

- **NFR-1.** Vendored skills add under 500 KB to the repo and no runtime dependency.
- **NFR-2.** Skills load without edits in agents that follow the Agent Skills specification (Pi,
  Claude Code, Codex, Copilot, Gemini CLI).

## 7. Data model & contracts

```
.agents/skills/            # vendored, verbatim, do not hand-edit
├── LICENSE.upstream       # MIT, Matt Pocock
├── engineering/<skill>/SKILL.md
└── productivity/<skill>/SKILL.md

docs/agents/               # this repo's configuration; the only place to customise
├── issue-tracker.md       # GitHub + gh conventions, pillar/capability/feature mapping
├── triage-labels.md       # five canonical roles → label strings
└── domain.md              # GLOSSARY.md + docs/adr/, consumer rules

CLAUDE.md ## Agent skills   # the block every agent reads
```

Skill discovery: Pi finds `.agents/skills/` from the repo root. Claude Code reads `.claude/skills/`,
which holds one symlink per skill (FR-9). No per-harness copies.

## 8. Acceptance criteria

- **AC-1.** (FR-1, FR-2) Given a fresh clone, when each vendored `SKILL.md` is compared against the
  pinned upstream commit, then all 27 match and none are missing.
- **AC-2.** (FR-3) Given `.agents/skills/`, when asked who authored it and from where, then the MIT
  text and a recorded upstream commit SHA answer it.
- **AC-3.** (FR-4, FR-5) Given an agent that has read `docs/agents/`, when it runs `to-tickets`, then
  it creates GitHub issues in this repo using labels that already exist in the tracker.
- **AC-4.** (FR-7) Given a fresh clone and no global skill install, when an agent lists available
  skills, then the 27 vendored skills appear.
- **AC-5.** (FR-8) Given upstream's `to-spec`/`implement` flow, when an agent follows it here, then
  the written precedence rule sends specs to `spec/<feature>/<version>/`, not `.scratch/`.

- **AC-6.** (FR-9) Given a clone, when Claude Code starts in it, then all 27 vendored skills are listed.
- **AC-7.** (FR-10) Given the same session, then `invariants-reviewer` and `check-runner` are listed.
- **AC-8.** (FR-11) Given the guard hook, a force-push to `develop` exits 2; the session-start hook
  writes nothing to stderr.
- **AC-9.** (FR-12) Given a removed link, `python3 scripts/check_agent_setup.py` exits non-zero.

## 9. Open questions

- Whether the global copy in `~/.agents/skills` should be removed on this machine. It shadows nothing
  today (project skills win), but keeping both means two versions of 27 skills to keep straight.
  Deferred to the maintainer; see plan §5 DD-4.

## Changelog

| Version | Date | Level | Note |
| --- | --- | --- | --- |
| 1.1.1 | 2026-12-24 | patch | T-8..T-11 merged (#253); AC-6 to AC-9 verified in a fresh clone of develop |
| 1.1.0 | 2026-12-24 | minor | Claude Code discovery links, project subagents, hook fixes |
| 1.0.1 | 2026-12-09 | patch | T-1..T-7 merged (#86); AC-4 verified in a fresh clone of develop |
| 1.0.0 | 2026-12-04 | major | Approved (PR #86 merged) |
| 0.1.0 | 2026-12-04 | init | Initial draft |