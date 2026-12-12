---
feature: product
title: Open Voice Agent Studio v1
version: 2.0.1
status: approved
updated: 2026-12-12
---
# Open Voice Agent Studio v1 — Task Backlog

> **Stage 3 · BREAK INTO TASKS.** At product level each task is a **milestone**. A milestone
> starts by writing its own spec under `spec/<milestone>/` (Stages 1–3), which breaks it into
> reviewable tasks. Code for a milestone starts only after that spec is approved.

## How to use
- Work top to bottom; respect `depends on`.
- A milestone is **done** when every AC it serves passes and its spec is bumped to `implemented`.
- If a milestone reveals a product-level gap, update this spec and bump its version first.

## Backlog

The MVP slice ran first and cut across M0, M1, M2 (text only) and M4; the milestones then finish what it left out. Status as of 2026-12-12 (v0.7.1). Items marked *(v1.x)* do not block v1.0.0.

| # | Milestone | Serves | Depends on | Verify by | Done |
| --- | --- | --- | --- | --- | --- |
| M0 | **Foundation:** monorepo restructure, `ovas-core` schema + TS codegen, Postgres + Alembic baseline, Claude rules/skills/hooks, lefthook, CI, docs, ADRs, contributor files; remove Rust | NFR-7, NFR-6 | — | `spec/m0-foundation` ACs | [x] built (spec status not yet bumped) |
| MVP | **First usable release (0.3.0):** auth, builder (MVP node types), versions and diff, variables, text test console with a real LLM, knowledge base, memory. Detailed in `spec/mvp` | FR-1, FR-2, FR-4–FR-8 (part), FR-10–FR-13, FR-25–FR-28, FR-29 (text) | M0 (part) | `spec/mvp` ACs | [x] 0.3.0 |
| M1 | **Builder:** auth and workspaces, agents CRUD, draft graph editor with full node catalogue, validation, publish, live pointer and rollback, diff, pronunciation, settings | FR-1, FR-2, FR-4–FR-13, FR-35 | M0 | AC-1, AC-2, AC-4–AC-13, AC-35 | [x] (named environments moved to v1.x) |
| M2 | **Voice loop:** runtime + workflow engine on Pipecat, WebRTC, STT service, turn-taking, text mode, console, session history and latency, offline default (`spec/voice`) | FR-14–FR-17 (interface), FR-18, FR-25, FR-26, FR-29, FR-31, FR-33 | M1 | AC-14–AC-16, AC-18, AC-25, AC-26, AC-29, AC-31, AC-33 | [x] 0.7.0 / 0.7.1 |
| M3 | **Tools:** webhook and built-in tools, per-node narrowing, secrets vault (`spec/tools`) | FR-19, FR-22–FR-24 | M2 | AC-19, AC-22–AC-24 | [x] 0.4.0 |
| S1 | **Skills:** workspace skill library, per-agent and per-step attachment, bundled tools, snapshot on publish, builder assistant support (`spec/skills`) | FR-38 | M3, A1 | AC-38 | [ ] next |
| M3b | **MCP servers as tools** over HTTP (#91) | FR-20 | M3 | AC-20 | [ ] after S1 |
| M4 | **Knowledge and memory:** knowledge base ingestion and search, long-term memory with end-user deletion | FR-27, FR-28 | M2 | AC-27, AC-28 | [x] 0.3.0 |
| A1 | **Builder assistant** (`spec/builder-assistant`) | FR-36 | M1, M3 | AC-36 | [x] 0.5.0 |
| I1 | **Integrations:** Google, Notion, Obsidian connections (`spec/integrations`) | FR-37 | M3 | AC-37 | [x] 0.6.0 |
| M5 | **Ship:** docs pass, fresh-install check (Goals §2), **v1.0.0** | — | S1, M3b | Goals §2 | [ ] after M3b |
| v1.x | Embeddable widget (FR-30, #92), provider plugins (FR-17), client tools (FR-21), workspace API keys (FR-3), CLI and agents as code (FR-34), OpenTelemetry (FR-32), named environments (FR-11), GPU auto-use (NFR-2), accessibility audit (NFR-5), local stdio MCP servers | FR-3, FR-11 (part), FR-17 (part), FR-21, FR-30, FR-32, FR-34 | v1.0 | AC-3, AC-17, AC-21, AC-30, AC-32, AC-34 | [ ] |
| v1.1 | Scenario evaluations (simulated caller + judged criteria, per-version pass rates) | future spec | v1.0 | — | [ ] |
| v2 | Phone (Twilio/SIP), human transfer, A/B splits, custom node plugins, multi-tenant admin | future spec | v1.x | — | [ ] |

## Definition of done (this version)
- [ ] Every functional requirement (FR-N) is served by a milestone. (FR-1–FR-38 mapped above.)
- [ ] Every acceptance criterion (AC-N) is verified inside its milestone's tests.
- [ ] All milestones M0–M5 done (v1.x items excepted), the fresh-install check passed, and v1.0.0 released.
- [ ] `spec.md` and `plan.md` still match what was built (else bump + reconcile).