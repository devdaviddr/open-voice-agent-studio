# Agent skills

This repo vendors [Matt Pocock's skills](https://github.com/mattpocock/skills) (MIT) under
`.agents/skills/`, so that every coding agent gets the same process from a `git clone` alone. The
reason and the rules are in [`spec/agent-skills/`](../../spec/agent-skills/).

## Which copy is authoritative

The in-repo copy at `.agents/skills/`. Pi and Claude Code both discover that path from the repo root,
so no per-harness install step is needed. If the same skill also exists in a user-level directory
such as `~/.agents/skills` or `~/.claude/skills`, follow the repo copy: it is pinned to the commit
below and read alongside this repo's config.

Do not use both the plugin route (`claude plugin install mattpocock-skills@...`) and these files.
Installing both gives every skill twice.

## What is vendored

The 27 promoted skills: 20 under `engineering/`, 7 under `productivity/`. Upstream's `misc/`,
`in-progress/` and `deprecated` buckets are not here on purpose.

| Bucket | Skills |
| --- | --- |
| `engineering/` | ask-matt, code-review, codebase-design, diagnosing-bugs, domain-modeling, grill-with-docs, implement, implement-spec, improve-codebase-architecture, pr, prototype, research, retro, setup-matt-pocock-skills, tdd, to-spec, to-tickets, triage, wayfinder, wizard |
| `productivity/` | grill-me, grilling, handoff, teach, to-questionnaire, wait-what, writing-for-agents |

Claude Code does not read `.agents/skills/`, so `.claude/skills/` holds one symlink per skill. Add the
link when you vendor a new one; `make agent-check` fails without it.

## Do not edit the skill bodies

They are byte-identical to upstream so an update stays a plain diff. Every repo-specific answer
belongs in this directory instead; the skills read these files at run time:

- [issue-tracker.md](./issue-tracker.md): where issues live, and how upstream's flow maps onto this
  repo's spec-driven process (ADR-0007 wins where they conflict)
- [triage-labels.md](./triage-labels.md): the five canonical roles mapped to label strings
- [domain.md](./domain.md): where `GLOSSARY.md` and the ADRs live, and how to use them

## Pin and how to update

Pinned upstream commit: `58af1d77d729302e277e034758973e42561a63f8` (2026-12-03, plugin version 1.3.2).
Upstream licence: [LICENSE.upstream](../LICENSE.upstream).

To update:

```sh
git clone --depth 1 https://github.com/mattpocock/skills /tmp/mp-skills
diff -r /tmp/mp-skills/skills/engineering .agents/skills/engineering
diff -r /tmp/mp-skills/skills/productivity .agents/skills/productivity
```

Copy the changed skill directories over, then bump `spec/agent-skills` if behaviour changed, and
record the new commit SHA here. Never reconcile a conflict by hand-editing both sides.
