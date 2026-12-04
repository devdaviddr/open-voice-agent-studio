# Domain Docs

How the engineering skills should consume this repo's domain documentation when exploring the
codebase.

## Before exploring, read these

- **`GLOSSARY.md`** at the repo root.
- **`docs/adr/`**: read ADRs that touch the area you are about to work in. All 20 decisions live
  here; there are no context-scoped ADR directories.

If either file does not exist yet, **proceed silently**. Do not flag their absence or suggest
creating them upfront. The `/domain-modeling` skill (reached via `/grill-with-docs` and
`/improve-codebase-architecture`) creates them lazily, when terms or decisions actually get
resolved. `docs/adr/` exists; `GLOSSARY.md` does not yet, which is expected: it gets written the
first time a term is actually settled.

## File structure

Single-context repo (the layout this repo uses):

```
/
├── GLOSSARY.md
├── docs/adr/
│   ├── 0001-record-architecture-decisions.md
│   └── ...
└── services/, apps/, packages/
```

There is no `GLOSSARY-MAP.md`. This repo ships one deployment with one domain (hospital voice agents
as workflow graphs), so a root glossary is enough even though the code is a pnpm/uv workspace. If
that stops being true, add `GLOSSARY-MAP.md` at the root pointing at one `GLOSSARY.md` per context,
and move context-specific decisions into `<context>/docs/adr/`.

## Use the glossary's vocabulary

When your output names a domain concept (in an issue title, a refactor proposal, a hypothesis, a test
name), use the term as defined in `GLOSSARY.md`. Do not drift to synonyms the glossary explicitly
avoids.

If the concept you need is not in the glossary yet, that is a signal: either you are inventing
language the project does not use (reconsider) or there is a real gap (note it for
`/domain-modeling`).

Concepts that already have settled names elsewhere, and must match here: the node and edge kinds in
`packages/core/src/ovas_core/spec.py` (the graph schema's one source), and the FR/T ids in `spec/`.

## Flag ADR conflicts

If your output contradicts an existing ADR, surface it explicitly rather than silently overriding:

> _Contradicts ADR-0009 (separate control-plane API and runtime processes), but worth reopening
> because…_

Changing a decision means a new ADR that supersedes it, per `CLAUDE.md`.
