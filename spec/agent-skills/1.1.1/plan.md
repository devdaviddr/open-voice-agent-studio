---
feature: agent-skills
title: Agent skills vendored in-repo
version: 1.1.1
status: implemented
updated: 2026-12-24
---
# Agent skills vendored in-repo — Implementation Plan

> **Stage 2 · PLAN** — the *how* for `spec.md` at this version. Every decision traces to an FR / NFR.

## 1. Approach summary

Copy upstream's promoted skills into `.agents/skills/` verbatim, pinned to one commit, and put every
repo-specific answer in `docs/agents/`. Upstream deliberately splits the two: the skill bodies are
identical everywhere, and `docs/agents/issue-tracker.md` is read at run time. That split is what
makes vendoring safe here, so nothing is forked.

Pi discovers `.agents/skills/` from the repo root; Claude Code gets a symlink per skill in
`.claude/skills/` (FR-9), so one copy still serves every agent. `CLAUDE.md` stays the single rulebook (it already is, per `AGENTS.md`) and gains an
`## Agent skills` block; `AGENTS.md` keeps pointing at it.

## 2. Technology choices

| Area | Choice | Why | Alternative considered |
| --- | --- | --- | --- |
| Skill location | `.agents/skills/` | Agent Skills spec location; Pi and Claude Code both read it, so one copy covers all agents (FR-1, NFR-2) | `skills/` at root: no harness reads it without config. `.claude/skills/`: Claude-only, breaks FR-7 |
| Install route | files in the repo | A clone is the install; survives a new machine (FR-1). Upstream's own docs warn that plugin + files together give you every skill twice | `claude plugin install`: read-only bundle, Claude-only, nothing for Pi |
| Vendoring | verbatim copy, pinned SHA | Keeps upstream updates a clean diff (FR-2, NFR-1) | Forking/editing skill bodies: permanent merge burden |
| Tracker | GitHub Issues via `gh` | Already the tracker: 4 open pillar issues, an established label hierarchy (FR-4) | Local markdown under `.scratch/`: would fork the tracker away from what is already in use |
| Triage labels | upstream's five canonical names | Chosen by the maintainer; keeps skill prose literal, no translation table to remember (FR-5) | Mapping roles onto `gap`/`chore`: fewer labels, but every skill prompt has to be re-read against the mapping |
| Domain docs | single-context: root `GLOSSARY.md` + `docs/adr/` | One deployment context; a pnpm workspace alone does not make the domain multi-context (FR-6) | Multi-context `GLOSSARY-MAP.md`: 20 ADRs already sit in one place, splitting them buys nothing |

## 3. Architecture

Two layers with a hard boundary:

```
.agents/skills/**     upstream, verbatim, read-only in practice
        │  reads at run time
        ▼
docs/agents/*.md      this repo's answers: tracker, labels, domain docs
        ▲
CLAUDE.md ## Agent skills   → tells every agent those three files exist
```

A skill never hard-codes a tracker. It loads `docs/agents/issue-tracker.md` and follows the prose.
So an update to upstream touches `.agents/skills/` only, and a change of process touches
`docs/agents/` only.

## 4. Data & contracts

`docs/agents/issue-tracker.md`, from upstream's GitHub template, plus this repo's hierarchy:

```
pillar      top-level phase (Build, Test, Run & deploy, Workspace)
capability  something users can do, made of features
feature     one job a user can get done
gap         not fully shipped
chore       maintenance, deps, tooling
```

Skills file `feature`-level tickets, and record the parent as a GitHub sub-issue (`Part of #<n>` as
fallback). The five triage roles are orthogonal to that hierarchy: hierarchy says *what* the work is,
triage says *whether an agent may start it*.

`docs/agents/triage-labels.md`: canonical role → identical label string, per upstream default. Four
need creating in the tracker; `wontfix` already exists.

## 5. Key decisions & trade-offs

- **DD-1.** `.agents/skills/` over a harness-specific path: one copy for every agent (FR-7), at the
  cost of relying on each harness honouring the spec.
- **DD-2.** Vendored verbatim, customisation only in `docs/agents/`: upstream updates stay a diff, at
  the cost of not being able to tune skill prose locally.
- **DD-3.** ADR-0007 outranks upstream's spec flow. Upstream's `to-spec` writes `.scratch/`; here,
  specs go to `spec/<feature>/<version>/`. Recorded in `docs/agents/issue-tracker.md` so an agent
  following either path lands in the same place (FR-8).
- **DD-4.** Leave the global `~/.agents/skills` install alone. Project skills take precedence, so
  nothing breaks; removing the global set is a machine-level choice for the maintainer, not a repo
  change. Flagged as spec §9.
- **DD-5.** A new spec feature (`spec/agent-skills/`) rather than folding this into
  `m0-foundation`, which already covers repo foundations. m0 is implemented and frozen; adding to it
  would mean a version bump for something unrelated to the graph schema.

- **DD-6.** Symlinks in `.claude/skills/` over moving or copying the skills: the vendored layout and
  upstream diff stay as they are. On Windows a clone needs `core.symlinks` enabled.
- **DD-7.** A project skill takes the place of a Claude Code built-in of the same name, so
  `/code-review` runs the vendored one in this repo. Accepted: it is the repo's process (FR-9).

## 6. Risks & mitigations

- **Risk:** upstream changes and the vendored copy drifts silently. **Mitigation:** record the pinned
  SHA in `docs/agents/README.md`; updating is `git diff` against upstream, never a rewrite.
- **Risk:** two sets of the same 27 skills (global + project) confuse an agent about which it is
  following. **Mitigation:** DD-4 plus a line in `CLAUDE.md` saying the in-repo copy is authoritative.
- **Risk:** upstream's `.scratch/` convention leaks into this repo and forks the tracker.
  **Mitigation:** DD-3 stated at the top of `docs/agents/issue-tracker.md`.
- **Risk:** 27 more skills in every agent's system prompt costs tokens. **Mitigation:** names and
  descriptions only load until a skill is used; trim later by dropping skills this repo never uses.

## 7. Rollout & observability

- Land as one branch off `develop`; no runtime code, so `make check` is the only gate.
- After merge, verify in a fresh clone: an agent with no global install should list all 27 (AC-4).
- First real test is the next slice: run `to-tickets` against `spec/mvp/` and check that issues land
  in GitHub with the right labels (AC-3).
- Rollback: revert the commit. Nothing else references these paths.