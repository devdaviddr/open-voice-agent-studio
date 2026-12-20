# Architecture

How the services fit together and what happens on a turn. Design decisions are recorded in the [decision records](adr).

**Contents**

- [Data](#data)
- [A turn](#a-turn)
- [Tools](#tools)
- [Builder assistant](#builder-assistant)
- [Background jobs](#background-jobs)
- [Models](#models)
- [Quality gates](#quality-gates)

```
 browser ── studio (apps/web, Vite) ──/api──▶ api (services/api) ──▶ Postgres + pgvector
                    │                          │  ├─▶ tts-kokoro  (read-aloud)
                    │                          │  ├─▶ stt-whisper (push-to-talk)
                    │                          │  └─▶ LLM (memory extraction)
                    └──/rt (WebSocket)──▶ runtime (services/runtime) ──▶ LLM (conversation)
                                               └─▶ api /internal (session, events, search)
```

| Part | Path | Role |
| --- | --- | --- |
| Studio | `apps/web` | React 19, TanStack Router and Query, Zustand, React Flow, shadcn on Base UI. Talks only to public API endpoints (ADR-0020). |
| API | `services/api` | Control plane: auth, agents, drafts, versions, knowledge, memories, sessions, settings. FastAPI, async SQLAlchemy, Alembic. Runs the background job worker. |
| Runtime | `services/runtime` | Runs sessions over a WebSocket. Loads the session from the API, drives the engine, streams events, stores them back. |
| Core | `packages/core` | `ovas_core`: the `AgentSpec` schema (the one source of truth, ADR-0008), validation, diff and the workflow engine. Pure: the LLM and lookups are injected. |
| Kokoro | `providers/tts-kokoro` | Text to speech (Kokoro-82M, ONNX). |
| Whisper | `providers/stt-whisper` | Speech to text (faster-whisper, CPU). |
| Database | `db` | Postgres 17 with pgvector (ADR-0010). |

## Data

Every workspace-owned table carries `workspace_id` and every query filters by it (ADR-0002).
Drafts and versions store the `AgentSpec` as JSONB; a trigger keeps versions immutable (ADR-0011).
Knowledge passages and memories are `vector(384)` columns with cosine search. Secrets such as the
LLM key are encrypted with `OVAS_SECRET_KEY` and never returned (ADR-0019).

## A turn

1. The studio asks the API for a session; the API checks the draft is valid, snapshots the spec
   and returns a signed WebSocket URL.
2. The runtime loads the session (spec, variables, LLM settings) from `/internal`.
3. On each caller message the engine builds the prompt (agent prompt, step prompt, known
   variables, remembered facts, optional document passages, a summary of older turns), streams the
   reply, runs any tool calls (`search_knowledge`, `recall_memory`, `end_session`), then evaluates
   the outgoing edges: expressions, then one LLM call for natural-language conditions, then `else`.
4. Events stream to the studio, which animates the canvas, and are stored in batches.
5. When the session ends, the API queues memory extraction if memory is on.

## Tools

The API executes every tool call, for **Try it** and for sessions, so secrets are only decrypted
in one process and never reach the runtime. The executor renders the request templates, resolves
secrets, checks every resolved address is public (inside the connection, so DNS rebinding cannot
slip past), follows no redirects, caps responses at 1 MB and masks secrets in everything it
returns. A session copies its tool definitions when it starts (from the draft, or the version's
snapshot), and the runtime calls `/internal/sessions/{id}/tools/{tool}/call` against that copy.
The engine owns the conversational rules: argument checks, waiting and failure lines, confirm
first and the Tool call node.

### Connections

OAuth connections live in the API next to secrets (ADR-0022, `ovas_api.connections`). A provider
registry describes Google and Notion (and Obsidian, below): authorize and token URLs, PKCE, scopes, API hosts and extra
headers, all overridable by settings so tests and the e2e stack use a fake provider. The studio
only follows redirects:

```
Settings → PUT /v1/connections/apps/{p} → POST /v1/connections/{p}/start → provider sign-in
  → GET /v1/connections/callback (signed, single-use state; PKCE) → tokens stored encrypted
  → 303 /settings?connected={p}
```

When a tool names a connection, the executor checks the tool's own URL against the provider's
API hosts, then gets an access token (refreshing it under a row lock if it expires within a
minute; a refused refresh marks the connection `needs_reconnect`), adds the authorization header
and masks the token as `[secret:connection:{p}]` in everything it returns. Gmail's send body is
built server-side into an RFC 822 message (`body_format: "gmail_raw"`). The assistant's context
lists connection status and gallery templates (never tokens or client secrets); its
`add_tool_from_template` operation drafts a template as a tool, and proposals carry
`needs_connections`, worked out again on every read so they follow Settings.

Obsidian is a key connection in the same table (`provider = "obsidian"`, the Local REST API key
encrypted as the access token, the base URL as the account, no expiry): `PUT
/v1/connections/obsidian` saves it, `POST /v1/connections/obsidian/test` calls the plugin's
`GET /` through the executor. Its registry entry takes its only API host from the saved base URL
at call time; the host lock compares scheme, host and port, and that host alone is allowed past
the private-address block for Obsidian tools. Note paths are checked and encoded per segment, and
`create_only` / `body_format: "text"` / `"obsidian_update"` shape the plugin requests.

## Builder assistant

The assistant's conversation runs in the runtime (`/v1/assistant/{thread}/stream`); threads and
proposals are stored by the API (ADR-0021). Each turn asks the workspace LLM for structured output
(a message, quick replies, an optional plan and graph operations). `ovas_core.assistant` applies
the operations to a copy of the draft and lays out new nodes without moving others; validation
problems the change introduced go back to the model for up to three repairs. The studio draws the
result as ghosts; accepting checks the draft's revision on the server, creates any drafted tools,
and the studio applies the returned spec as one undoable edit.

## Background jobs

The API runs an in-process worker over a `jobs` table: knowledge indexing and memory extraction.
Jobs are claimed with `SKIP LOCKED`, retried up to three times, and re-queued after a restart.

## Models

All models are local by default (ADR-0006): the LLM you configure, Kokoro, Whisper and the
`bge-small-en-v1.5` embedding model. Model files download on first use into Docker volumes.

## Quality gates

`make check` (lint, types, generated-code drift, tests with an 80% API coverage floor) and
`make e2e` (Playwright against a throwaway stack with a scripted stub LLM) run on every pull request.
`develop` and `main` only change through pull requests with those checks green (ADR-0016).

See [`docs/adr`](adr) for the decisions behind this, and [`spec/`](../spec) for the requirements.
