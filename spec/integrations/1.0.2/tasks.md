---
feature: integrations
title: "Integrations: Google (Gmail, Calendar) and Notion connections"
version: 1.0.2
status: implemented
owner: devdaviddr
created: 2026-11-29
updated: 2026-11-29
---
# Integrations — Task Backlog

> **Stage 3 · BREAK INTO TASKS.** T-1 sets the contracts; T-2, T-3 and T-4 can then run in
> parallel; T-5 joins them. One PR per slice; each passes `make check` and `make e2e`.

## Backlog

| # | Task | Serves | Depends on | Verify by | Slice | Done |
| --- | --- | --- | --- | --- | --- | --- |
| T-1 | Contracts: `WebhookTool.auth` in ovas-core + `make gen`; provider registry; tables and migration; fake OAuth/API provider for tests | FR-1–FR-4 | — | (unit) | 1 Contracts | [x] |
| T-2 | API: OAuth apps, start/callback with PKCE and signed single-use state, connections list/disconnect, token refresh, executor auth injection and host lock, Gmail message helper | FR-1–FR-4, FR-6 | T-1 | AC-1–AC-4, AC-6 | 2 Connections | [x] |
| T-3 | Templates: Gmail send and search, Calendar free/busy, create and list, Notion add, query and append; checklists; tests against the fake provider | FR-5 | T-1 | AC-5 | 2 Templates | [x] |
| T-4 | Assistant: `add_tool_from_template` operation in ovas-core, context with connection status and templates, prompt, `needs_connections` on proposals; stub LLM support | FR-8, FR-9 | T-1 | AC-8, AC-9 | 2 Assistant | [x] |
| T-5 | Studio: Settings → Connections, connection picker in the tool editor, gallery cards that need a connection, proposal Connect action; e2e with the fake provider; docs and CHANGELOG | FR-7, FR-9 | T-2, T-3, T-4 | AC-7, AC-9 | 3 Studio | [x] |

## Definition of done (this version)
- [x] Every functional requirement (FR-1–FR-9) has at least one task.
- [x] Every acceptance criterion (AC-1–AC-9) has a verifying test.
- [ ] All tasks checked off, `make check` and `make e2e` passing in CI. (Tests are written, not run
      locally, by the maintainer's instruction; CI runs them on the pull request.)
- [x] `spec.md` and `plan.md` still match what was built (else bump + reconcile): plan §8.