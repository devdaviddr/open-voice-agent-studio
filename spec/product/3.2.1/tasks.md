---
feature: product
title: Open Voice Agent Studio v1
version: 3.2.1
status: approved
updated: 2026-12-20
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

The MVP slice ran first and cut across M0, M1, M2 (text only) and M4; the milestones then finish what it left out. Status as of 2026-12-20 (v0.11.0; re-synced with `spec/v1-launch` in 3.2.0). Earlier status: 2026-12-13 (v0.7.1; re-planned in 3.1.0). Items marked *(v1.x)* do not block v1.0.0.

| # | Milestone | Serves | Depends on | Verify by | Done |
| --- | --- | --- | --- | --- | --- |
| M0 | **Foundation:** monorepo restructure, `ovas-core` schema + TS codegen, Postgres + Alembic baseline, Claude rules/skills/hooks, lefthook, CI, docs, ADRs, contributor files; remove Rust | NFR-7, NFR-6 | — | `spec/m0-foundation` ACs | [x] built (spec status not yet bumped) |
| MVP | **First usable release (0.3.0):** auth, builder (MVP node types), versions and diff, variables, text test console with a real LLM, knowledge base, memory. Detailed in `spec/mvp` | FR-1, FR-2, FR-4–FR-8 (part), FR-10–FR-13, FR-25–FR-28, FR-29 (text) | M0 (part) | `spec/mvp` ACs | [x] 0.3.0 |
| M1 | **Builder:** auth and workspaces, agents CRUD, draft graph editor with full node catalogue, validation, publish, live pointer and rollback, diff, pronunciation, settings | FR-1, FR-2, FR-4–FR-13, FR-35 | M0 | AC-1, AC-2, AC-4–AC-13, AC-35 | [x] (named environments moved to v1.x) |
| M2 | **Voice loop:** runtime + workflow engine on Pipecat, WebRTC, STT service, turn-taking, text mode, console, session history and latency, offline default (`spec/voice`) | FR-14–FR-17 (interface), FR-18, FR-25, FR-26, FR-29, FR-31, FR-33 | M1 | AC-14–AC-16, AC-18, AC-25, AC-26, AC-29, AC-31, AC-33 | [x] 0.7.0 / 0.7.1 |
| M3 | **Tools:** webhook and built-in tools, per-node narrowing, secrets vault (`spec/tools`) | FR-19, FR-22–FR-24 | M2 | AC-19, AC-22–AC-24 | [x] 0.4.0 |
| C1 | **Chores:** CI job that runs the voice and text e2e with all outbound network blocked (#139); `/health` versions read from package metadata | FR-18, NFR-4 | — | AC-18 in CI | [x] 0.8.0 (#139) |
| E1 | **Evals, slice 1:** scenarios with scripted turns and personas in text mode, exact and judged checks, eval runs with pass rates per version, save from console (`spec/evals`, #134) | FR-39 (text) | M2 | AC-39 (text half) | [x] 0.8.0 |
| R1 | **Reliability:** safe fallbacks on LLM failure, output caps per call type, failure and retry events (`spec/reliability`, #137) | FR-40 | E1 | AC-40 | [x] 0.8.0 |
| E2 | **Evals, slice 2:** voice scenarios with synthetic caller audio (Kokoro voices, clean, noisy, phone-band and hesitant presets) through the real voice pipeline (`spec/evals`) | FR-39 (voice) | E1, R1 | AC-39 (voice half) | [x] 0.8.0 |
| RS | **Reference stack:** startup warmup, setup check in Settings, published benchmark of the reference stack (`spec/reference-stack`, #136, #138) | FR-41, NFR-1 (reference tier) | E2 | AC-41, NFR-1 bench | [ ] warmup and setup check done in 0.8.0; the re-measured benchmark is left (#154, needs the maintainer's hardware) |
| S1 | **Skills:** workspace skill library, per-agent and per-step attachment, bundled tools, snapshot on publish, builder assistant support (`spec/skills`) | FR-38 | M3, A1 | AC-38 | *(v1.x since 3.2.0)* tickets #127–#133 ready, after 1.0 |
| M4 | **Knowledge and memory:** knowledge base ingestion and search, long-term memory with end-user deletion | FR-27, FR-28 | M2 | AC-27, AC-28 | [x] 0.3.0 |
| A1 | **Builder assistant** (`spec/builder-assistant`) | FR-36 | M1, M3 | AC-36 | [x] 0.5.0 |
| I1 | **Integrations:** Google, Notion, Obsidian connections (`spec/integrations`) | FR-37 | M3 | AC-37 | [x] 0.6.0 |
| V1 | **v1 launch** (`spec/v1-launch`, #172): vet clinic demo and simulated caller (0.9.0), demo stage (0.10.0, `spec/demo-stage`), live chat (0.11.0, `spec/live-chat`), a natural-feeling demo call (0.12.0, #236), then 1.0.0-rc.N and 1.0.0 | Goals §2 (the demo), NFR-1 | E2, RS | `spec/v1-launch` ACs | [ ] 0.9.0, 0.10.0, 0.11.0 shipped; 0.12.0 next |
| M5 | **Ship:** docs pass, fresh-install check (Goals §2), **v1.0.0** | — | C1, E1, R1, E2, RS, V1 | Goals §2 | [ ] last |
| v1.x | Skills (FR-38, `spec/skills`, #123), MCP servers over HTTP (FR-20, #91), using an agent from another device on the LAN (#135), canvas warnings for nodes likely to be unreliable on small models, faster first audio from Kokoro, provider plugins (FR-17), workspace API keys (FR-3), CLI and agents as code (FR-34), OpenTelemetry (FR-32), named environments (FR-11), GPU auto-use (NFR-2), accessibility audit (NFR-5), local stdio MCP servers | FR-3, FR-11 (part), FR-17 (part), FR-20, FR-32, FR-34 | v1.0 | AC-3, AC-17, AC-20, AC-32, AC-34 | [ ] |
| v2 | Phone (Twilio/SIP), human transfer, A/B splits, custom node plugins, multi-tenant admin | future spec | v1.x | — | [ ] |

## Definition of done (this version)
- [ ] Every functional requirement (FR-N) is served by a milestone. (FR-1–FR-41 mapped above; FR-21 and FR-30 removed in 3.0.0.)
- [ ] Every acceptance criterion (AC-N) is verified inside its milestone's tests.
- [ ] All milestones M0–M5 done (v1.x items excepted), the fresh-install check passed, and v1.0.0 released.
- [ ] `spec.md` and `plan.md` still match what was built (else bump + reconcile).