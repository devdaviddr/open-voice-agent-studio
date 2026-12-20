---
feature: product
title: Open Voice Agent Studio v1
version: 3.2.1
status: approved
owner: devdaviddr
created: 2026-11-27
updated: 2026-12-20
---
# Open Voice Agent Studio v1 — Specification

> **Stage 1 · SPECIFY.** This is the product-level contract for v1.0.0. Each milestone (M0–M5) gets
> its own spec under `spec/<milestone>/` that refines the requirements here into buildable detail.
> The *how* lives in `plan.md`; the milestone order lives in `tasks.md`.
>
> **v1 scope (2.0.0).** v1.0.0 is a voice agent studio you run locally with local models, where you
> create flows agentically (with the builder assistant), define skills and tools that make those
> flows more interesting, and integrate with a few providers. Requirements marked *(v1.x)* stay in this
> contract but do not block v1.0.0; they ship in later minor releases.
>
> **v1 re-plan (3.1.0).** v1 is tuned, benchmarked and tested against one **reference stack**: Strata
> (LLM), Whisper (speech-to-text) and Kokoro (speech). Other OpenAI-compatible LLMs keep working but
> carry no quality promise. Pushing local voice to its limits needs a way to measure it, so scenario
> evals with synthetic caller audio (FR-39), engine reliability on small models (FR-40) and a setup
> check (FR-41) join v1, and MCP servers (FR-20) move to v1.x. Decided in the roadmap grilling of
> 2026-12-13; terms in `GLOSSARY.md`.

## 1. Problem & context

Teams that want a voice agent today choose between hosted platforms (ElevenLabs Agents, Vapi,
Retell) and frameworks (Pipecat, LiveKit Agents). The platforms give a visual builder, versioning,
tools and analytics, but they are closed, priced per minute, and send every call to someone else's
cloud. The frameworks are open and self-hostable, but every team rebuilds the same studio on top:
the builder, the versioning, the tool wiring, the test console, the transcripts.

Open Voice Agent Studio (code name `ovas`) is that studio, open source (MIT) and self-hosted. People
design a voice agent as a conversation workflow on a visual canvas, give it tools, memory and
knowledge, test it by talking to it, and publish immutable versions. It runs
fully offline on local models by default, and uses cloud providers only when the operator adds keys.

## 2. Goals

- A developer can go from `docker compose up` to talking with their first agent in under 15 minutes,
  with no API keys. v1.0.0 is verified by doing this once, by hand, on a clean clone with fresh
  Docker volumes.
- Agents are designed as conversation workflows (steps, conditions, tools) on a React Flow canvas,
  not as one giant prompt.
- Every change is versioned. What answered a given conversation can always be traced to an
  immutable version, and rollback takes one action.
- Everything the studio can do is available through a public REST API and a CLI, so agents can live
  in git. *(v1.x: the CLI and full agents-as-code, FR-34.)*
- Every model provider (speech-to-text, text-to-speech, LLM, embeddings) is swappable, and a fully
  local stack is the default.
- The **reference stack** (Strata, Whisper, Kokoro) is the one v1 is tuned, benchmarked and tested
  against; its latency numbers are published with the command that reproduces them.
- A builder can tell whether a change made an agent better or worse before publishing, by running
  saved scenarios against it, including scenarios spoken by synthetic callers.

## 3. Non-goals (v1)

- Phone calls (Twilio, SIP) and human transfer. Planned for v2.
- A/B traffic splits between versions, and git-style branches. Planned for v2.
- Voice-quality scoring of the agent's speech, and judging by cloud models.
- Provider adapters, model downloads or hardware detection for stacks other than the reference stack.
- Custom node types as plugins. Planned for v2; providers sit behind an interface in v1 and become installable plugins in v1.x (FR-17).
- Hosted multi-tenant operation (billing, quotas, org admin). The schema allows it; v1 ships one
  workspace per install.
- An embeddable web widget, widget keys and client tools (FR-21, FR-30 removed in 3.0.0; ADR-0023).
- Voice cloning or training.
- Languages other than English as a tested, supported path (the schema carries `language`).

**Scope rule.** New features may be added before v1.0.0 in any order the maintainer chooses, as long
as each is added to this spec first (bump and approve), as FR-36 and FR-37 were.

## 4. User scenarios

- As an **agent builder**, I want to drag conversation steps onto a canvas and connect them with
  conditions, so that a booking agent follows a reliable path instead of improvising.
- As an **agent builder**, I want to talk to my draft in a test console and watch which node is
  active, which tools ran and how long each turn took, so that I can debug by ear and by eye.
- As an **agent builder**, I want to publish a version with a message and roll back if it misbehaves,
  so that I can change a live agent safely.
- As a **developer**, I want to give an agent an HTTP tool or an MCP server, so that it can look up
  orders or book slots in my systems.
- As a **developer**, I want to export an agent as YAML and push it from CI, so that agent changes
  are reviewed in pull requests like code.
- As an **operator**, I want the whole stack to run on my own hardware with local models, so that no
  audio or transcript leaves my network.
- As an **end user** of an agent, I want to see and delete what the agent remembers about me.

## 5. Functional requirements

### Workspace and access
- **FR-1.** The system MUST support local user accounts with email and password sign-in.
- **FR-2.** Every stored entity MUST belong to a workspace. Users have a role per workspace
  (`owner` or `member` enforced in v1).
- **FR-3.** *(v1.x)* Owners MUST be able to create and revoke workspace API keys for programmatic access.

### Agents and the builder
- **FR-4.** Users MUST be able to create, rename, duplicate and delete agents. Each agent has exactly
  one editable draft.
- **FR-5.** The builder MUST let users edit an agent's workflow graph on a canvas, using the v1 node
  catalogue: Start, Agent step, Extract, Router, Tool call, Handoff, End, Note.
- **FR-6.** Edges out of Agent step and Router nodes MUST support three condition kinds: an
  LLM-judged natural-language condition, a CEL expression over session variables, and an `else`
  fallback. Edges are evaluated in their stored order, expressions before LLM-judged conditions.
- **FR-7.** The system MUST validate a graph and show every problem on the canvas: exactly one Start
  node, every node reachable from Start, every path able to reach an End or Handoff, valid CEL,
  references to existing tools, variables, knowledge sources and agents.
- **FR-8.** Agents MUST have settings (prompt, first message, language, voice, speed, LLM,
  temperature, turn-taking sensitivity, interruptions on/off, max session length, idle timeout), and
  Agent step nodes MUST be able to override any of them.
- **FR-9.** Agents MUST support a pronunciation dictionary applied to text before speech synthesis.

### Versioning
- **FR-10.** Publishing MUST freeze the draft into an immutable, sequentially numbered version with a
  message, author, timestamp and a complete snapshot of graph, settings and attached resources.
- **FR-11.** Each agent MUST have a `live` pointer, and rollback MUST be a pointer move. *(v1.x:)*
  agents MAY have further named environments (for example `staging`), each pointing at one version.
- **FR-12.** The system MUST show a diff between any two versions, or a version and the draft, at the
  level of nodes, edges, settings and prompt text.
- **FR-13.** Every session MUST record the agent version (or draft revision) it ran.

### Runtime
- **FR-14.** The runtime MUST run a real-time voice session over WebRTC from a browser, executing a
  version's workflow: speech-to-text, LLM, tools and text-to-speech, moving between nodes as edges
  fire.
- **FR-15.** Sessions MUST support voice activity detection, end-of-turn detection and user
  interruption (barge-in), configurable per agent.
- **FR-16.** The same agent MUST be runnable in text mode (typed input, text output, same workflow
  and tools).
- **FR-17.** Speech-to-text, text-to-speech, LLM and embedding providers MUST sit behind a provider
  interface. *(v1.x:)* third parties MUST be able to add providers as installable plugins without
  modifying the repo.
- **FR-18.** A default install MUST run end to end with no external network access and no API keys,
  using bundled local providers.
- **FR-35.** Agents and nodes MUST carry a `language` field passed to providers.

### Tools
- **FR-19.** Users MUST be able to define HTTP webhook tools: name, description, JSON Schema
  parameters, URL, method, headers, timeout, and secret references.
- **FR-20.** *(v1.x since 3.1.0)* Users MUST be able to connect MCP servers to a workspace and expose their tools to
  agents. In v1, servers are remote, reached over HTTP, with auth headers resolved from workspace
  secrets (FR-24) and the same network guard as webhook tools (NFR-3). *(v1.x: local stdio servers.)*
- **FR-21.** *Removed in 3.0.0 (ADR-0023):* client tools existed only to reach a page embedding the
  widget, which is no longer planned.
- **FR-22.** The runtime MUST provide built-in tools: end session, go to node, set variable.
- **FR-23.** Tools MUST be attachable per agent and narrowable per Agent step node.
- **FR-24.** Secrets MUST be stored encrypted at rest, MUST be writable but never readable through
  the API, MUST never appear in logs, and MUST be referenced as `{{secrets.NAME}}` and resolved only
  server-side.

### Context, memory and knowledge
- **FR-25.** Sessions MUST have a typed variable store, seeded at start by the caller (console or
  API), written by Extract nodes, tool mappings and built-ins, and usable in prompts as
  `{{variable}}`.
- **FR-26.** Conversation history MUST be kept within a per-agent token budget by summarising or
  trimming older turns.
- **FR-27.** Agents MAY enable long-term memory (off by default): facts are extracted per end user
  after each session, recalled at session start and through a `recall_memory` tool, and can be
  listed and deleted per end user through the API.
- **FR-28.** Workspaces MUST support a knowledge base: upload PDF, Markdown, text or DOCX, or crawl a
  URL; content is chunked and embedded; sources attach to agents and narrow per node; retrieval is
  through a `search_knowledge` tool, with optional automatic top-k injection per node.

### Channels
- **FR-29.** The studio MUST include a test console that runs the draft or any version in voice or
  text mode and shows the live transcript, active node, tool calls, variable changes and per-turn
  latency.
- **FR-30.** *Removed in 3.0.0 (ADR-0023, #92):* the embeddable web widget is not planned. Agents
  are reached through the studio console and the API.

### Observability and data
- **FR-31.** Each session MUST store its transcript, an ordered event timeline (node changes, tool
  calls with inputs and outputs, variable changes), per-turn latency for STT, LLM and TTS, token
  usage, and its version. Audio recording MUST be opt-in per agent.
- **FR-32.** *(v1.x)* The runtime and API MUST be able to export OpenTelemetry traces to a configured
  collector.
- **FR-33.** Workspaces MUST have retention settings (recordings default 30 days; transcripts kept
  until deleted). Deleting a session MUST delete its transcript, events, recording, and memories
  extracted from it.

### Agents as code
- **FR-34.** *(v1.x)* Every studio capability MUST be available through a documented REST API (OpenAPI), and
  a CLI MUST export and import agents as YAML (`pull`, `push`, `publish`, `diff`).

### Builder assistant
- **FR-36.** The builder MUST offer an assistant that builds and edits an agent through a chat:
  it interviews the user, proposes a plan, and makes every change as a validated proposal the user
  accepts or rejects. Details in `spec/builder-assistant`; architecture in ADR-0021.

### Integrations
- **FR-37.** Workspaces MUST be able to connect Google (Gmail, Calendar) and Notion through their own
  OAuth apps, and Obsidian through the Local REST API plugin with an API key, and use them in tools configured from the studio or by the builder assistant. Details
  in `spec/integrations`; architecture in ADR-0022.

### Skills
- **FR-38.** *(v1.x since 3.2.0: a non-goal of `spec/v1-launch`, after 1.0 in ROADMAP.md)* Workspaces MUST have a library of skills: a skill has a name, a one-line description
  and a Markdown body of instructions, and MAY list tools it needs. Skills attach per agent and
  narrow per Agent step (like FR-23); an active skill's instructions are added to that step's prompt
  and its listed tools become available there. Publishing snapshots skill contents into the version
  (FR-10). The builder assistant MAY draft and attach skills through its proposal flow (FR-36).
  *(v1.x: on-demand loading through a `use_skill` tool; `SKILL.md` import and export.)* Details in
  `spec/skills`.

### Evals
- **FR-39.** Builders MUST be able to save **scenarios** (a **caller**, the **checks** a run must
  meet, and a mode) and run a set of them against the draft or any version as an **eval run**, each
  scenario repeated N times (default 3 for scripted turns, 5 for personas, at most 10), with a **pass rate** per scenario stored against that
  version and shown in the version list and diff. Callers are **scripted turns** or a **persona**
  played by the workspace LLM. **Exact checks** (outcome, variables with expected values, tools
  called or not, path) decide pass or fail; **judged checks** are advisory and show the judge's
  reasoning. A scenario can be saved from a test-console session. Voice-mode scenarios use scripted
  turns and play
  **synthetic caller audio** (Kokoro, a voice other than the agent's, with a clean, noisy,
  phone-band or hesitant preset) through the real voice pipeline. Eval runs queue and run one
  scenario at a time in the background. Details in `spec/evals`.

### Reliability
- **FR-40.** When the LLM fails or returns unusable output during a router decision, an extraction,
  a tool confirmation or a history summary, the engine MUST fall back safely (the `else` edge,
  nothing extracted, "no", the raw history) and record the failure as a session event; LLM calls MUST
  carry an output cap sized per call type; retries and fallbacks MUST be counted per session so evals
  can report them. Details in `spec/reliability`.

### Setup
- **FR-41.** Settings MUST offer a setup check that verifies the LLM endpoint and key, reports the
  model it serves, runs one canned voice turn through STT → LLM → TTS and shows its latency
  breakdown. The speech providers and the LLM MUST be warmed at startup so the first real turn is not
  a cold one. Details in `spec/reference-stack`.

## 6. Non-functional requirements

- **NFR-1 Latency.** Voice-to-voice response time (user stops speaking → first agent audio), p50, on
  the AC-14 agent with local providers, by hardware tier: **≤ 3.5 s** on the CPU-only 16 GB reference
  machine (measured p50 2.98 s, #118), and **≤ 1.5 s** with the LLM, STT and TTS on a GPU. ≤ 800 ms
  on a consumer GPU is aspirational, not a requirement. On the **reference stack** (Strata on a GPU
  machine, Whisper and Kokoro on the studio host's CPU), p50 **≤ 1.5 s** and p95 **≤ 2.5 s**, measured
  with `scripts/voice_bench.py --streamed` (2026-12-13: p50 958 ms, p95 1,821 ms over 10 sessions;
  Strata q2_0, `reasoning_effort: none`, Whisper `base` int8 and Kokoro in Docker on an M4 Mac mini).
  Each turn's latency breakdown is measured and stored (FR-31) so the target is testable.
- **NFR-2 Install.** `docker compose up` on a machine with 16 GB RAM and no GPU MUST reach a working
  voice session with the default local stack, and one runtime process MUST sustain 5 concurrent
  voice sessions there (latency roughly triples at that load; no latency clause applies). *(v1.x:)*
  a GPU, when present, is used automatically.
- **NFR-3 Security.** Secrets per FR-24; passwords hashed with argon2id; session cookies HTTP-only,
  Secure, SameSite=Lax;
  webhook tools cannot reach link-local or metadata addresses unless an operator allows it.
- **NFR-4 Privacy.** No telemetry leaves the install unless the operator configures it. End-user
  memory can be listed and deleted (FR-27).
- **NFR-5 Accessibility.** *(v1.x)* The studio meets WCAG 2.2 AA for the non-canvas UI, and every canvas
  action has a keyboard path.
- **NFR-6 Openness.** MIT license. No feature requires a proprietary service.
- **NFR-7 Quality.** Every FR has an acceptance test. Lint, typecheck, tests and schema-codegen
  drift checks run locally (hooks) and on every pull request.
- **NFR-8 Compatibility.** The REST API and the graph schema are versioned; a published agent
  version keeps running after an upgrade (schema migrations upgrade snapshots or the runtime reads
  older schema versions).

## 7. Data model & contracts

Shapes are normative; field names may gain additions (minor bump) but not change (major bump).
Every entity also has `id` (UUIDv7), `workspace_id`, `created_at`, `updated_at`.

```ts
Workspace   { name, retention: { recordings_days: number|null, transcripts_days: number|null } }
User        { email, display_name }
Membership  { user_id, role: "owner" | "member" }
ApiKey      { name, prefix, last_used_at }            // secret shown once at creation

Agent {
  name, description,
  draft: AgentSpec, draft_revision: number,
  environments: Record<string, version_number>        // always has "live" once published
}
AgentVersion { agent_id, number, message, author_id, spec: AgentSpec, schema_version: string }

AgentSpec {
  schema_version: "1",
  settings: AgentSettings,
  graph: { nodes: Node[], edges: Edge[] },
  tools: ToolRef[], knowledge: KnowledgeRef[],
  variables: VariableDef[],                           // declared, typed
  pronunciation: { term: string, say: string }[],
  memory: { enabled: boolean },
  recording: { enabled: boolean }
}
AgentSettings {
  prompt, first_message, language,
  voice: { provider, voice_id, speed },
  llm:   { provider, model, temperature },
  stt:   { provider, model },
  turn:  { sensitivity: "low"|"medium"|"high", interruptions: boolean },
  limits:{ max_session_seconds, idle_timeout_seconds },
  history_token_budget
}
Node =
  | { type: "start",      id, position, data: { first_message?, set?: Record<string, Expr> } }
  | { type: "agent_step", id, position, data: { label, prompt, overrides?: Partial<AgentSettings>,
                                               tools?: ToolRef[], knowledge?: KnowledgeRef[],
                                               auto_knowledge_top_k?: number } }
  | { type: "extract",    id, position, data: { label, instructions, outputs: VariableDef[] } }
  | { type: "router",     id, position, data: { label } }
  | { type: "tool_call",  id, position, data: { tool: ToolRef, args: Record<string, Expr>,
                                               result_map: Record<string, string> } }
  | { type: "handoff",    id, position, data: { agent_id, environment: string, pass_variables: string[] } }
  | { type: "end",        id, position, data: { message?, outcome: string } }
  | { type: "note",       id, position, data: { text } }
Edge { id, source, target, order: number,
       condition: { kind: "llm", text } | { kind: "cel", expr } | { kind: "else" } }
VariableDef { name, type: "string"|"number"|"boolean"|"date"|"email"|"enum"|"object", enum?, description }

Tool =
  | { kind: "webhook", name, description, parameters: JSONSchema, url, method,
      headers: Record<string,string>, timeout_ms }    // values may contain {{secrets.NAME}}
  | { kind: "mcp", server_id, tool_name }             // discovered from McpServer
  | { kind: "client", name, description, parameters: JSONSchema, timeout_ms }
McpServer   { name, transport: "streamable_http"|"stdio", url?, command?, headers }
Secret      { name }                                  // value write-only

KnowledgeSource { name, kind: "file"|"url", status: "pending"|"indexing"|"ready"|"failed", chunks: number }
Memory      { agent_id, end_user_id, fact, source_session_id, embedding }

Session {
  agent_id, version_number | null, draft_revision | null, mode: "voice"|"text",
  channel: "console"|"api", end_user_id?, started_at, ended_at, outcome?,
  variables: Record<string, unknown>, usage: { llm_tokens_in, llm_tokens_out, tts_chars, stt_seconds }
}
SessionEvent { session_id, seq, at, type: "turn"|"node_enter"|"edge"|"tool_call"|"tool_result"
               |"variable_set"|"interruption"|"error", payload, latency?: { stt_ms, llm_ttft_ms, tts_ttfb_ms } }

// Evals (FR-39). Field-level shapes are set in spec/evals.
Scenario    { agent_id, name, mode: "text"|"voice", caller: Caller, checks: Check[],
              audio_presets?: ("clean"|"noisy"|"phone_band"|"hesitant")[] }
Caller      = { kind: "scripted", turns: string[] } | { kind: "persona", goal, description, max_turns }
Check       = { kind: "exact", ... } | { kind: "judged", text }
EvalRun     { agent_id, version_number | null, draft_revision | null, repeats: number,
              status: "queued"|"running"|"done"|"failed" }
EvalResult  { eval_run_id, scenario_id, repeat: number, session_id, passed: boolean, checks: unknown[] }

```

## 8. Acceptance criteria

- **AC-1.** (FR-1) Given a new install, when a user signs up and signs in, then they reach the
  agent list; a wrong password is rejected.
- **AC-2.** (FR-2) Given two workspaces in the database, when a member of one lists agents, then
  only that workspace's agents are returned (row-level test across every entity).
- **AC-3.** *(v1.x)* (FR-3) Given an owner creates an API key, when it is used as a bearer token, then the API
  accepts it; after revocation it returns 401.
- **AC-4.** (FR-4) Given an agent, when it is duplicated, then the copy has an identical draft and no
  versions.
- **AC-5.** (FR-5) Given the builder, when a user adds one node of each catalogue type and saves,
  then reloading shows the same graph.
- **AC-6.** (FR-6) Given a Router with edges `cel: x > 5`, `llm: "user is angry"`, `else`, when
  `x = 7`, then the CEL edge fires without an LLM call.
- **AC-7.** (FR-7) Given a graph with an unreachable node and invalid CEL, when it is validated, then
  both problems are reported against their node/edge IDs and publish is blocked.
- **AC-8.** (FR-8) Given an agent voice `af_heart` and a node override `am_adam`, when the session
  enters that node, then TTS uses `am_adam`.
- **AC-9.** (FR-9) Given a pronunciation entry `ovas → oh-vass`, when the agent says "ovas", then the
  TTS input contains "oh-vass".
- **AC-10.** (FR-10) Given a published v1, when the draft is edited, then v1's stored spec is
  unchanged and any attempt to update it is rejected.
- **AC-11.** (FR-11) Given `live → v2`, when the user rolls back to v1, then new sessions run v1 and
  existing sessions keep v2.
- **AC-12.** (FR-12) Given v1 and v2 differ by one node prompt and one edge, then the diff lists
  exactly those changes.
- **AC-13.** (FR-13) Given any finished session, then it records a version number or draft revision.
- **AC-14.** (FR-14) Given a published agent with Start → Agent step → End, when a browser connects
  and speaks, then it hears the first message and a reply, and reaching End closes the session.
- **AC-15.** (FR-15) Given the agent is speaking, when the user starts talking, then agent audio
  stops within the measured interruption latency and an `interruption` event is stored.
- **AC-16.** (FR-16) Given the AC-14 agent, when run in text mode, then the same node path is taken.
- **AC-17.** *(v1.x)* (FR-17) Given an external package that registers a TTS provider through the plugin
  entry point, when it is installed, then the provider appears in voice settings and can speak.
- **AC-18.** (FR-18) Given the default compose stack with outbound network blocked (after model
  download), then AC-14 passes.
- **AC-19.** (FR-19) Given a webhook tool against a test server, when the LLM calls it, then the
  server receives schema-valid arguments and the result reaches the LLM.
- **AC-20.** *(v1.x)* (FR-20) Given a connected MCP test server with two tools, then both appear for
  attachment and a call succeeds.
- **AC-22.** (FR-22) Given the built-in `go_to_node`, when the LLM calls it with a valid node ID, then
  the session moves to that node.
- **AC-23.** (FR-23) Given an agent with tools A and B and a node narrowed to A, then the LLM at that
  node is offered only A.
- **AC-24.** (FR-24) Given a secret `CRM_KEY`, then no API response, log line or session event
  contains its value, and a webhook header `{{secrets.CRM_KEY}}` arrives resolved at the test server.
- **AC-25.** (FR-25) Given a session started with `{name: "Ana"}`, then a prompt `Hi {{name}}`
  renders "Hi Ana", and an Extract node's outputs appear in the variable store.
- **AC-26.** (FR-26) Given a long conversation, then the LLM input never exceeds the configured
  history budget.
- **AC-27.** (FR-27) Given memory enabled and an end user who said their dog is called Rex, then the
  next session for that end user recalls it; after deletion through the API it does not.
- **AC-28.** (FR-28) Given an uploaded Markdown file, when it is ready and the agent calls
  `search_knowledge`, then a matching chunk is returned with its source.
- **AC-29.** (FR-29) Given the console running a draft, then the UI shows each turn, the active node,
  tool calls and per-turn latency as they happen.
- **AC-31.** (FR-31) Given a finished voice session, then its transcript, events, latency per turn,
  usage and version are retrievable; with recording off, no audio is stored.
- **AC-32.** *(v1.x)* (FR-32) Given an OTLP endpoint configured, then a session produces a trace with spans
  for STT, LLM, TTS and tool calls.
- **AC-33.** (FR-33) Given a session with extracted memories, when it is deleted, then its
  transcript, events, recording and those memories are gone.
- **AC-34.** *(v1.x)* (FR-34) Given an agent, when `ovas pull` then `ovas push` to a fresh workspace, then the
  draft is identical; every studio action has a documented endpoint.
- **AC-35.** (FR-35) Given an agent with `language: "es"`, then STT and TTS receive `es`.
- **AC-36.** (FR-36) Given a short description, the assistant's accepted proposal is a valid draft
  that matches the confirmed plan, and nothing changes in the draft before Accept.
- **AC-37.** (FR-37) A workspace connects a provider through a fake OAuth server, a Calendar tool
  from the gallery is called in a console session with the provider's token, and the token appears
  in no response, log, event or LLM request.
- **AC-38.** *(v1.x)* (FR-38) Given a skill attached to an agent and narrowed to one Agent step, then only
  that step's LLM input contains the skill's instructions and its listed tools; after the skill is
  edited, a version published earlier still runs the old instructions.
- **AC-39.** (FR-39) Given a scripted text scenario with an exact check on an extracted variable,
  when an eval run of 3 repeats is started against a version, then three sessions run against that
  version and the version list shows the scenario's pass rate; a voice scenario with the
  `phone_band` preset runs through the voice pipeline and stores the transcript Whisper heard
  alongside the scripted text.
- **AC-40.** (FR-40) Given the LLM returns an HTTP error during a router decision, then the `else`
  edge fires, the turn completes, and an `error` event names the failed call.
- **AC-41.** (FR-41) Given a running stack, when the owner presses the setup check, then it reports
  the LLM model served and a per-stage latency breakdown for one canned voice turn; with a wrong
  key it reports the authentication failure instead.

## 9. Open questions

- **OQ-1.** *Resolved in 2.0.0 (#118).* NFR-1 is stated per hardware tier from the measured voice
  bench; see NFR-1 and `spec/voice` 1.1.0.
- **OQ-2.** *Resolved in 2.0.0 (#118).* One runtime process sustains 5 concurrent voice sessions on
  the CPU reference machine; see NFR-2.
- **OQ-3.** FR-17 (third-party providers as installable plugins, AC-17): no entry-point mechanism
  exists in the code yet. *Resolved in 2.0.0:* the plugin half of FR-17 moves to v1.x; the provider
  interface itself is already built and stays in v1.

## Changelog

| Version | Date | Level | Note |
| --- | --- | --- | --- |
| 3.2.1 | 2026-12-20 | patch | Approved by the maintainer (2026-12-20, merge of #238) |
| 3.2.0 | 2026-12-20 | minor | Re-sync with spec/v1-launch: FR-38 skills to v1.x; backlog status as of 0.11.0 |
| 3.1.1 | 2026-12-13 | patch | Approved by the maintainer (2026-12-13, merge of #140) |
| 3.1.0 | 2026-12-13 | minor | v1 re-plan: reference stack (Strata, Whisper, Kokoro), evals in v1 (FR-39), engine reliability (FR-40), setup check (FR-41), NFR-1 reference-stack tier; MCP to v1.x |
| 3.0.1 | 2026-12-13 | patch | Approved by the maintainer (2026-12-13, merge of #126): widget dropped, ADR-0023 |
| 3.0.0 | 2026-12-12 | major | Drop FR-30 embeddable widget and FR-21 client tools (#92 scrapped by the maintainer); ADR-0023 |
| 2.0.1 | 2026-12-12 | patch | Approved by the maintainer (2026-12-12, merge of PR #121) |
| 2.0.0 | 2026-12-12 | major | Re-plan v1 around a self-hosted studio others can install; add FR-38 skills; move FR-3, FR-11 environments, FR-17 plugins, FR-21, FR-30 widget, FR-32, FR-34, NFR-2 GPU, NFR-5 to v1.x; close OQ-1/OQ-2 (#118) |
| 1.3.1 | 2026-11-29 | patch | Approved by the maintainer (2026-11-29): FR-37 Obsidian |
| 1.3.0 | 2026-11-29 | minor | FR-37 adds Obsidian (spec/integrations 1.1.0) |
| 1.2.1 | 2026-11-29 | patch | Approved by the maintainer (2026-11-29): FR-37 |
| 1.2.0 | 2026-11-29 | minor | Add FR-37 integrations (OAuth connections: Google, Notion) |
| 1.1.1 | 2026-11-29 | patch | Approved by the maintainer (2026-11-29): FR-36 |
| 1.1.0 | 2026-11-28 | minor | Add FR-36 builder assistant (spec/builder-assistant, ADR-0021) |
| 1.0.0 | 2026-11-28 | major | Approved by the maintainer (2026-11-28) |
| 0.1.0 | 2026-11-27 | init | Initial draft from design grilling (35 decisions) |