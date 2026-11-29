---
feature: integrations
title: "Integrations: Google (Gmail, Calendar) and Notion connections"
version: 1.1.1
status: approved
owner: devdaviddr
created: 2026-11-29
updated: 2026-11-29
---
# Integrations — Task Backlog

> **Stage 3 · BREAK INTO TASKS.** 1.0 (done): T-1 sets the contracts; T-2, T-3 and T-4 can then run in
> parallel; T-5 joins them. One PR per slice; each passes `make check` and `make e2e`.
> 1.1 (Obsidian): T-6, then T-7, then T-8, one PR.

## Backlog

| # | Task | Serves | Depends on | Verify by | Slice | Done |
| --- | --- | --- | --- | --- | --- | --- |
| T-1 | Contracts: `WebhookTool.auth` in ovas-core + `make gen`; provider registry; tables and migration; fake OAuth/API provider for tests | FR-1–FR-4 | — | (unit) | 1 Contracts | [x] |
| T-2 | API: OAuth apps, start/callback with PKCE and signed single-use state, connections list/disconnect, token refresh, executor auth injection and host lock, Gmail message helper | FR-1–FR-4, FR-6 | T-1 | AC-1–AC-4, AC-6 | 2 Connections | [x] |
| T-3 | Templates: Gmail send and search, Calendar free/busy, create and list, Notion add, query and append; checklists; tests against the fake provider | FR-5 | T-1 | AC-5 | 2 Templates | [x] |
| T-4 | Assistant: `add_tool_from_template` operation in ovas-core, context with connection status and templates, prompt, `needs_connections` on proposals; stub LLM support | FR-8, FR-9 | T-1 | AC-8, AC-9 | 2 Assistant | [x] |
| T-5 | Studio: Settings → Connections, connection picker in the tool editor, gallery cards that need a connection, proposal Connect action; e2e with the fake provider; docs and CHANGELOG | FR-7, FR-9 | T-2, T-3, T-4 | AC-7, AC-9 | 3 Studio | [x] |
| T-6 | Obsidian API: key connection (save, test, disconnect; key encrypted, write-only), `obsidian` in the registry with the owner's host as its only API host, executor bearer + host lock + private-address exception for that host, note-path checks; fake Local REST API server | FR-10, FR-11 | — | AC-10, AC-11 | 4 Obsidian | [ ] |
| T-7 | Obsidian templates (append daily, create, search, read, update, delete) and the plain-text body they need; assistant context and stub LLM support | FR-12, FR-13 | T-6 | AC-12, AC-13 | 4 Obsidian | [ ] |
| T-8 | Studio: Obsidian card in Settings → Connections (base URL, key, Test), connection picker and gallery; e2e against the fake plugin; docs and CHANGELOG | FR-13 | T-6, T-7 | AC-13 | 4 Obsidian | [ ] |

## Definition of done (this version)
- [x] Every functional requirement (FR-1–FR-13) has at least one task.
- [ ] Every acceptance criterion (AC-1–AC-13) has a verifying test (AC-1–AC-9 done in 1.0).
- [ ] All tasks checked off, `make check` and `make e2e` passing in CI. (Tests are written, not run
      locally, by the maintainer's instruction; CI runs them on the pull request.)
- [x] `spec.md` and `plan.md` still match what was built (else bump + reconcile): plan §8.