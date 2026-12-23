# Issue tracker: GitHub

Issues and specs for this repo live as GitHub issues in `devdaviddr/open-voice-agent-studio`. Use the
`gh` CLI for all operations; it picks the repo up from `git remote` when run inside a clone.

## Precedence: this repo's own process wins

This repo runs spec-driven development ([ADR-0007](../adr/0007-spec-driven-development.md)). Where an
upstream skill describes a different home for a document, follow this table:

| A skill says | Here it means |
| --- | --- |
| "write the spec to `.scratch/<feature>/spec.md`" | `spec/<feature>/<semver>/spec.md`, scaffolded with `python3 scripts/spec_tool.py init`. Specs are versioned snapshots, never loose files. |
| "break the spec into tickets" | GitHub issues, one per ticket, plus a row in `spec/<feature>/<semver>/tasks.md` (T-N). The tasks table is the index; the issue is the conversation. |
| "implement task T-N" | Same T-N id in the commit message and the test name, as required by `CLAUDE.md`. |
| "apply the ready-for-agent label" | The label string in [triage-labels.md](./triage-labels.md). |

Only the maintainer approves a spec. An agent never sets `status: approved` on its own, so an upstream
skill that talks about "sign-off on the spec" ends at opening the PR.

## Conventions

- **Create an issue**: `gh issue create --title "..." --body "..."`. Use a heredoc for multi-line bodies.
- **Read an issue**: `gh issue view <number> --json number,title,body,labels,comments`.
- **List issues**: `gh issue list --state open --json number,title,body,labels,comments --jq '[.[] | {number, title, body, labels: [.labels[].name], comments: [.comments[].body]}]'` with appropriate `--label` and `--state` filters.
- **Make an issue a sub-issue of a parent**: `gh issue create --parent <parent> ...`, or `gh issue edit <parent> --add-sub-issue <child>` afterwards (`gh` 2.94+). Without sub-issues, put `Part of #<parent>` at the top of the child body.
- **Blocking**: GitHub's native issue dependencies. Add an edge with `gh issue create --blocked-by <n>,<n> ...` or `gh issue edit <child> --add-blocked-by <blocker>` (`gh` 2.94+). A ticket is unblocked when every blocker is closed.
- **Count open blockers**: `gh api repos/devdaviddr/open-voice-agent-studio/issues/<n> --jq .issue_dependencies_summary.blocked_by` (open blockers only; 0 means startable).
- **Comment on an issue**: `gh issue comment <number> --body "..."`
- **Apply / remove labels**: `gh issue edit <number> --add-label "..."` / `--remove-label "..."`
- **Close**: post the explanation with `gh issue comment <number> --body "..."`, then `gh issue close <number>`.

File issues only into this repo. Never file into `mattpocock/skills`, which is where the skills come from.

## Label vocabulary

Two orthogonal axes. Both are needed on a ticket.

**What the work is** (this repo's hierarchy, already in use):

| Label | Meaning |
| --- | --- |
| `pillar` | A top-level phase of what the repo does: Build, Test, Run & deploy, Workspace |
| `capability` | Something users can do, made of features |
| `feature` | One job a user can get done |
| `gap` | Not fully shipped yet |
| `chore` | Maintenance, deps, tooling, refactors |

**Whether an agent may start it**: the five triage roles in [triage-labels.md](./triage-labels.md).

A skill filing a ticket picks the deepest label on the first axis that fits (`feature` usually), and
exactly one role from the second.

## Project board

[Project 16](https://github.com/users/devdaviddr/projects/16) tracks open work. Add each new ticket
to it (`gh project item-add 16 --owner devdaviddr --url <issue-url>`). Set **Status** to
`In progress` when you claim a ticket, `In review` when its PR opens and `Done` when it closes.

## Pull requests as a triage surface

**PRs as a request surface: no.** _(Set to `yes` if this repo treats external PRs as feature
requests; `/triage` reads this flag.)_

When set to `yes`, PRs run through the same labels and states as issues, using the `gh pr`
equivalents: `gh pr view <number> --comments`, `gh pr diff <number>`, `gh pr comment`,
`gh pr edit --add-label`/`--remove-label`, `gh pr close`.

GitHub shares one number space across issues and PRs, so a bare `#42` may be either: resolve with
`gh pr view 42` and fall back to `gh issue view 42`.

## When a skill says "publish to the issue tracker"

Create a GitHub issue in this repo, labelled on both axes.

## When a skill says "fetch the relevant ticket"

Read it as in **Read an issue** above.

## Wayfinding operations

Used by `/wayfinder`. The **map** is a single issue with **child** issues as tickets.

- **Map**: a single issue labelled `wayfinder:map`, holding the Notes / Decisions-so-far / Fog body.
  `gh issue create --label wayfinder:map`.
- **Child ticket**: an issue linked to the map as a GitHub sub-issue. Where sub-issues are not
  enabled, add the child to a task list in the map body and put `Part of #<map>` at the top of the
  child body. Labels: `wayfinder:<type>` (`research`/`prototype`/`grilling`/`task`). Once claimed,
  the ticket is assigned to the driving dev.
- **Blocking**: see **Blocking** under Conventions.
- **Frontier query**: list the map's open sub-issues with no assignee and no open blocker, in map
  order; the first wins.
  `gh api --paginate repos/devdaviddr/open-voice-agent-studio/issues/<map>/sub_issues --jq '.[] | select(.state == "open" and (.assignees | length) == 0 and .issue_dependencies_summary.blocked_by == 0) | "#\(.number) \(.title)"'`.
- **Claim**: `gh issue edit <n> --add-assignee @me`, the session's first write.
- **Resolve**: `gh issue comment <n> --body "<answer>"`, then `gh issue close <n>`, then append a
  context pointer (gist + link) to the map's Decisions-so-far.
