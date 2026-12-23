# Open Voice Agent Studio

Open-source, self-hosted studio for building voice agents as conversation workflows on a React Flow
canvas. Code name and prefix: `ovas`. MIT.

## Rules that override everything else

1. **Spec first.** Code implements an approved spec in `spec/<feature>/<version>/` (spec → plan →
   tasks). If a change is not covered, update the spec and bump its version before coding
   (`spec/README.md`). Reference FR/AC/T IDs in commits, PR bodies and test names.
2. **Decisions live in ADRs** (`docs/adr/`). Read the relevant ADR before proposing an architectural
   change; changing one means a new ADR that supersedes it.
3. **The graph schema has one source:** `packages/core/src/ovas_core/spec.py`. After changing it run
   `make gen`. Never edit `apps/web/src/gen/` or `packages/core/schema/` by hand.
4. **Every query is workspace-scoped** (ADR-0002). A query without `workspace_id` is a bug.
5. **Secrets never leave the server**: not in responses, logs, session events or exports.
6. `make check` must pass before you say a task is done.

## Map

| Path | What | Stack |
| --- | --- | --- |
| `apps/web` | Studio UI | React 19, TS, Vite, TanStack Router/Query, Zustand, React Flow, shadcn (Base UI) |
| `services/api` | Control plane: auth, agents, versions, knowledge, sessions | FastAPI, SQLAlchemy 2 async, Alembic, Postgres + pgvector |
| `services/runtime` | Runs sessions: text over WebSocket, real-time voice over WebRTC (Pipecat) | FastAPI, WebSocket, Pipecat |
| `packages/core` | `ovas_core`: AgentSpec schema, validation, workflow engine | Pydantic v2 |
| `providers/tts-kokoro` | Kokoro-82M text-to-speech | FastAPI, kokoro-onnx |
| `providers/stt-whisper` | Whisper speech-to-text (push-to-talk and real-time voice) | FastAPI, faster-whisper |
| `spec/` | Versioned specs, one directory per feature (index in `spec/README.md`) | Markdown |
| `docs/` | Architecture, concepts, ADRs | Markdown |

## Commands

```sh
make install      # uv sync + pnpm install
make up           # whole stack in Docker (web :5173, api :8000, runtime :8100, tts :8002, stt :8003)
make dev          # backend in Docker, web with hot reload
make check        # lint + typecheck + gen-check + tests (what CI runs)
make test         # starts the throwaway test DB on 127.0.0.1:55432, runs all tests
make e2e          # Playwright end to end on a throwaway stack with the stub LLM (E2E_WEB_PORT, KEEP=1)
make gen          # regenerate schema + TS types from ovas_core
```

New Python dependency: `uv add --package <ovas-api|ovas-core|…> <dep>`. New JS dependency:
`pnpm --filter @ovas/web add <dep>`. Lockfiles change only through these commands.

## Where to look

- Path-scoped rules: `.claude/rules/` (loaded automatically for matching files).
- Package notes: the `CLAUDE.md` inside each package.
- Roadmap and current work: `spec/product/` (highest version) → `tasks.md`; open capability issues on GitHub.
- Releasing: see the Releasing note in `spec/product/` (highest version) → `plan.md`.

## Agent skills

Process skills are vendored in `.agents/skills/` and apply to every agent, not only Claude. Read
`docs/agents/README.md` before using one; that is also where the upstream pin lives. Claude Code
reads them through the links in `.claude/skills/`.

Project subagents are in `.claude/agents/`: `invariants-reviewer` and `check-runner`.

### Issue tracker

GitHub Issues for this repo, via `gh`. See `docs/agents/issue-tracker.md`, including how the skills'
spec/ticket flow maps onto this repo's spec-driven process (rule 1 wins).

### Triage labels

The five canonical roles, label strings unchanged. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one root `GLOSSARY.md` plus `docs/adr/`. See `docs/agents/domain.md`.
