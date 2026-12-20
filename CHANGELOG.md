# Changelog

All notable changes to this project. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.11.0] - 2026-12-20

The third release on the path to 1.0 (`spec/live-chat`, capability #216): when an agent is ready,
publish it and talk to it in a chat view with an animated orb and a panel that reacts to the
conversation.

### Added
- Chat view at `/agents/:id/chat`, talking to the agent's live version. **Publish and open chat**
  in the Publish dialog goes straight there; **Open chat** in the builder header and on the Agents
  list opens it for any published agent. **New chat** starts a fresh session, and every chat is an
  ordinary session in Sessions.
- Typed turns, push-to-talk (the Talk button, or hold Space in an empty message box) and **Call**, a
  real-time voice session against the live version. Replies are read aloud in the agent's voice
  unless muted. While a call is live the message box is off until **End call**.
- An orb with four states (ready, listening, thinking, speaking), one colour each, that grows with
  the measured audio level of whoever is talking, with the state and the current step in words
  under it. Under reduced motion it only changes colour.
- A panel that reacts as you talk: the details the agent collects (one card, updated in place), the
  workspace tools it runs (running, done or failed, with a short result) and the documents it
  looks up. The newest card is highlighted.
- `show_card`, a new built-in tool: an agent step can show choices (click one to send it as your
  turn), a summary, a list or a notice. Off unless the agent lists it, validated, and text only.
- Three columns from 1280px; narrower, the orb moves into the header and the panel goes under the
  chat.

### Changed
- The test console's text session, read-aloud and push-to-talk are shared hooks the chat view also
  uses. Voice sessions flush `card` events live.
- The end-to-end suite covers the chat view on the stub model, which now calls `show_card` and
  `set_variable` on cue.

### Fixed
- Browser voice calls, including **Simulate a caller** and the chat view's **Call**, no longer stay
  on "connecting" on macOS with Colima. Colima forwards only TCP into containers, so the call's UDP
  media never arrived. The stack now starts a small TURN relay (`turn`, TCP port 3478) and the API
  hands the browser short-lived credentials for it when a voice session starts
  (`GET /v1/sessions/{id}/voice/ice-servers`, secret `OVAS_TURN_SECRET`). `spec/voice` 1.2.1
  (FR-11, T-11); see the getting started guide (#192).
- A voice call no longer ends as `idle_timeout` while someone is talking: the idle limit counts
  silence only. The demo stage keeps the last step on the agent card after a call ends (#235).
- The simulated caller waits until the agent's reply is complete before it answers, has its next
  line ready while the agent talks, and never speaks over the agent. Persona callers talk in short
  natural turns and close with a brief thanks and goodbye instead of hanging up mid-help (#235).
- A call now hangs up only after the agent has finished saying its goodbye; it used to be cut
  2 seconds after the End step. A reply the caller is still owed is given before a step's exit
  condition is judged, so a small model cannot skip the agent's advice (#235).

### Upgrading
- No database migration. One new service, `turn` (TCP port 3478), starts with `make up`. Set
  `OVAS_TURN_SECRET` (`openssl rand -hex 32`) for anything shared; without it the stack uses a
  development secret. To let an agent show cards, add `show_card` to the agent's built-in tools in
  its spec; the builder has no switch for it yet.

## [0.10.0] - 2026-12-20

The second release on the path to 1.0 (`spec/demo-stage`, capability #193): a demo stage that
shows a simulated call full window, as two agents talking.

### Added
- Demo stage: during a simulated call, **Demo stage** in the console's call bar opens the call full
  window. Esc closes it, F goes full screen, and Stop on the stage ends the call like the console's
  Stop. When the call ends the stage says how.
- Side-by-side layout (key 1): the caller on the left (voice, script or persona goal, turn), the
  agent on the right (voice, current step and phase), the conversation between them. Each line
  travels through its hops (caller voice, call audio, Whisper, model, Kokoro, agent voice) with
  the ms each one took, and a caller line shows what Whisper heard when it differs.
- The agent card shows the step and its phase (listening, thinking, speaking, looking up), the
  details collected so far, and workspace tool calls as cards with what was sent and the result.
- Flow layout (key 2): the call rolling on the left, with both speakers' avatar, waveform and
  speaking state, and the agent's flow on the right, read-only. The view glides to each new active
  step with the path lit and the next way out highlighted, and stays on the last step after the
  call ends. Each line is tagged with the step that said or heard it, and a ticker under the flow
  lists each step entered, branch taken and detail collected.
- An open stage polls the session every 500 ms (the console keeps 2 s).
- The end-to-end suite runs a simulated voice call: the stub server fakes Kokoro and Whisper.

### Changed
- Voice sessions store branch, collected-detail and tool events as they happen, not only at the
  end of a turn, so the console and the stage see them within one poll.
- Under `prefers-reduced-motion` nothing on the stage travels or pulses.

### Fixed
- A caller turn that Whisper stores in several pieces shows as one line on the stage.
- The vet clinic voice eval test no longer fails now and then when one caller line reaches the
  test's fake speech-to-text in two pieces.

### Upgrading
- No database migration and no new settings.

## [0.9.0] - 2026-12-17

The first release on the path to 1.0 (`spec/v1-launch`, capability #172): a vet clinic triage
agent that books routine visits in Cal.com and alerts the on-call vet in Slack, and a simulated
caller so two AI voices can hold a whole call in the console.

### Added
- Vet clinic triage template: sorts after-hours calls into emergencies, bookings and questions,
  and adds an example clinic document to Knowledge once per workspace. Templates now come from
  one registry (`GET /v1/agents/templates`) and are bundles of a spec, documents, gallery tools
  and scenarios, created in one transaction.
- Slack alert: an emergency posts to the on-call vet through the Slack gallery tool (secret
  `SLACK_WEBHOOK_PATH`) while the caller hears a wait message; without the secret the call still
  ends with the right advice.
- Cal.com booking: a routine call finds free times on the caller's day (the clinic's own day, set by
  `clinic.time_zone`), offers them, books the one
  they pick (secret `CALCOM_API_KEY`, event type in the Start step's `calcom.event_type_id`), and
  falls back to a booking request read back to the caller when there is no key or no free time.
- Vet scenarios: three personas and three scripted voice scenarios on the `phone_band` preset, one
  per path, with checks that hold with or without the Slack and Cal.com keys. CI's offline voice
  step runs the question scenario through the real voice pipeline on fakes.
- Simulate a caller in the test console: pick a scenario and a caller voice, and the studio speaks
  its scripted lines, or its persona's improvised ones, as the call's microphone, taking turns with
  the agent. Both voices play in the browser. New `POST /v1/agents/{id}/scenarios/{id}/caller-line`.
- The Start step's initial values can be edited on the canvas.
- Pre-release versions: `scripts/version.py set 1.0.0-rc.1` writes the semver form to the web
  package and the PEP 440 form (`1.0.0rc1`) to the Python packages, and `check` compares them.
- `RELEASE.md` explains the current release in plain words, with earlier notes in
  `docs/releases/`, and `ROADMAP.md` shows the path to 1.0 and what comes after.

### Fixed
- An agent step after a tool's wait message now answers the caller's turn, also when two tools
  with wait messages run in a row.
- The console's live transcript during a voice call follows the right session.

### Upgrading
- No database migration. To try the vet agent's alert and booking, add the secrets
  `SLACK_WEBHOOK_PATH` and `CALCOM_API_KEY` in Settings and set `calcom.event_type_id` in the
  agent's Start step.

## [0.8.1] - 2026-12-17

### Fixed
- The Kokoro and Whisper services reported version 0.1.0 on `/health` (and so in the API's
  `/health`) on every release up to 0.8.0. They now share the app's version and read it from
  their installed package, as the API and runtime have since #139.

### Added
- `scripts/version.py`: `set X.Y.Z` writes one version into all six packages (then `uv lock`),
  and `check` fails if any package, the CHANGELOG or the release tag disagrees. `make check`
  runs it, and CI now also runs on `v*` tags so a tag that doesn't match the packages fails.

## [0.8.0] - 2026-12-16

Scenario evals (E1 and E2, `spec/evals`, capability #134) and engine reliability on small
local models (R1, `spec/reliability`, capability #137): test an agent version against saved
scenarios, typed or spoken by synthetic callers, and keep conversations on track when a small
model returns something unusable. Also startup warmup and a setup check for the reference stack.

### Added
- Scenario evals: scripted scenarios run against the draft or any published version, with
  checks on the outcome, variables, tools called and nodes visited, several repeats per
  scenario and a pass rate. Errored repeats are kept apart from failures and excluded from
  the rate, and a run can be cancelled.
- Persona callers played by the workspace LLM, and judged checks: plain-language criteria the
  LLM scores against the transcript, with its reasoning shown. Judged checks never decide pass
  or fail.
- Save a finished test console session as a scenario: the caller's lines become its turns, and
  the outcome and extracted variables become its checks.
- Eval pass rates per version: a Run evals button and the latest rate in the version list, and
  the version's and draft's rates side by side in the diff.
- Voice scenarios: each scripted line is spoken by Kokoro in a voice other than the agent's and
  streamed through the real voice pipeline. Results keep what Whisper heard and the latency of
  each turn. Audio presets: clean, noisy, phone_band and hesitant.
- Setup check in Settings (workspace owners): checks the LLM endpoint, key and model, then times
  one canned voice turn stage by stage within 10 seconds. Failures are reported in plain words,
  and the key never appears in a response or a log.
- Startup warmup: Kokoro and Whisper warm up when they start and report `warm` on `/health`,
  and the API warms the workspace LLM in the background (`OVAS_LLM_WARMUP`, on by default).
- CI: an `offline` job runs the text and voice e2e with all outbound network blocked (AC-18).

### Changed
- Every LLM call the engine makes now has an output cap for its call type (reply 300, ask 100,
  router 50, extract 300, confirm 50, summary 250 tokens), measured on the reference stack, plus
  1,000 tokens of headroom when reasoning is on. Builder assistant calls are not capped.
- Session usage counts calls, retries and fallbacks per call type in `usage.llm_by_call`;
  `llm_calls` is still the total.
- `make e2e` is split into `e2e-up`, `e2e-run` and `e2e-down`; `make e2e` works as before.

### Fixed
- A model failure or unusable output in a router, extract, confirm or summary call no longer
  derails the session: the engine retries once, then falls back safely (no judged edge fires,
  missing fields are asked for again, a confirmation counts as no, history is kept) and records
  an `error` event.
- `/health` reported a stale version (0.6.0 on 0.7.1); the API and runtime now read it from
  package metadata (#139).

### Upgrading
- Migration 0013 adds the `scenarios`, `eval_runs` and `eval_results` tables. The API applies
  it when it starts.

## [0.7.1] - 2026-12-10

### Fixed
- Real voice calls now transcribe and close turns: the whisper STT adapter posts one
  VAD-bounded utterance per turn instead of one request per 20 ms audio chunk (issue #117).
  Every real voice session on the default local stack shipped in 0.7.0 produced no transcript
  and never ended the caller's turn; a frame-path regression test through a live pipeline
  worker now guards this, and the streamed latency bench (PR #116) is in `scripts/`.

## [0.7.0] - 2026-12-10

Real-time voice sessions (M2, `spec/voice/1.0.0`, capability #90): talk to your agents in the
studio's Test console over WebRTC — with turn-taking, barge-in, a pronunciation dictionary,
server-side recordings and per-turn latency.

### Added
- Real-time voice: a runtime `/rtc` endpoint with an API signaling proxy; browser and agent
  exchange audio over WebRTC while pipecat stays pinned behind `ovas_runtime.pipeline` (ADR-0004).
- Voice turns run the same engine steps as text mode — steps, routers, variables and tools behave
  identically — and per-node STT/TTS overrides re-apply live mid-call.
- Turn-taking configured from agent settings: VAD + smart-turn sensitivity and barge-in on/off,
  changeable during a session.
- Provider adapters for the offline default stack: whisper STT and kokoro TTS over HTTP.
- Pronunciation dictionary ("say like" entries) applied just before synthesis.
- Voice session recording: one mixed WAV per session stored server-side, retained 30 days by
  default (transcripts kept), deleted with the session.
- Latency instrumentation: speech-end → first-agent-audio per turn with per-provider breakdown
  (`turn_latency`), plus speaking-state events; the Sessions page shows p50 and a per-turn
  breakdown.
- Test console voice mode.
- CI: a hermetic voice e2e — a canned caller WAV through a real WebRTC loopback with fake STT/TTS
  and a stub LLM, no provider network (AC-10).
- `scripts/voice_bench.py`: measures the NFR-1 latency chain and NFR-2 concurrency locally
  (never in CI).

### Notes
- On this CPU-only reference machine the bench records a sequential speech-end → first-audio
  p50 of ≈3.6 s against the NFR-1 ≤1.5 s target; the provider-tier decision is open.

## [0.6.0] - 2026-11-29

Integrations: Google (Gmail, Calendar), Notion and Obsidian connections (`spec/integrations`,
ADR-0022).

### Added
- Settings → Connections: each workspace's own OAuth app per provider (client secret write-only
  and encrypted) with the redirect URI to register; Connect, Reconnect and Disconnect; the
  connected account, granted scopes and status.
- OAuth authorization-code sign-in with PKCE for Google and a signed, single-use state bound to
  the user and workspace; tokens stored encrypted, refreshed before a call, and shown as "needs
  reconnecting" when the provider refuses them.
- Tools can sign in with a connection (`auth: {connection}`, chosen in the tool editor): the API
  adds the authorization (and `Notion-Version`) and only calls that provider's API hosts.
- Gallery templates: Gmail send (confirm first) and search; Google Calendar find free times,
  create an event (confirm first) and list upcoming events; Notion add a page to a database,
  query a database and append text. Cards show the connection a template needs.
- Builder assistant: `add_tool_from_template`, attaching tools and wiring Tool call nodes; it knows
  which providers are connected, and proposals that need an unconnected one offer Connect.
- End-to-end tests against a fake OAuth provider served by the stub LLM; no real Google or Notion
  in CI.
- Obsidian (integrations 1.1): Settings → Connections → Obsidian takes the address of an Obsidian
  app running the community **Local REST API** plugin and the plugin's API key (write-only,
  encrypted), with **Test** and Disconnect. https, or plain http only for a host listed in
  `OVAS_TOOL_ALLOWED_HOSTS`. To set it up: in Obsidian install and enable *Local REST API*
  (Settings → Community plugins), copy the API key from its settings page, make its server
  reachable from the API (bind it to a reachable address or put it behind a TLS reverse proxy),
  then save the address and key in the studio and press Test.
- Tools using the Obsidian connection get `Authorization: Bearer <key>`, may only call the saved
  address's scheme, host and port (`{{connection.base_url}}` in the URL), and may reach that one
  host on a private network; other tools are unaffected. Note paths (`note_path`) stay
  vault-relative, keep their slashes, get `.md` and may not contain `..`.
- Obsidian gallery templates: append to today's daily note, create a note (never overwrites),
  search notes, read a note, update a note (append, under a heading or replace; confirm first)
  and delete a note (confirm first). Tools gain `body_format: "text"` (send Markdown as is),
  `body_format: "obsidian_update"` and `create_only`.
- The builder assistant knows whether Obsidian is connected; "append each call to my daily note"
  proposes the daily-note template and offers Connect when Obsidian is not connected.

## [0.5.0] - 2026-11-29

The builder assistant (`spec/builder-assistant`, ADR-0021).

### Added
- Assistant panel in the builder: chat with streaming turns, quick replies, plans and
  push-to-talk.
- New agent → Describe it: the assistant interviews you (with "You decide"), shows a plan and
  builds it after you confirm.
- Changes as proposals: ghost nodes and edges on the canvas and a plain change list; Accept applies
  them as one undoable edit, Reject discards them; proposals made before a hand edit are marked
  out of date and can be redone.
- Explain: a walkthrough of the flow whose step names select the nodes.
- Graph operations in `ovas-core` with validation, self-repair (up to three attempts) and a layout
  that never moves existing nodes.
- An evaluation script and 20 briefs for measuring the assistant on a real model.

## [0.4.0] - 2026-11-29

Tools (`spec/tools`), the first part of milestone M3.

### Added
- Secrets: write-only, encrypted API keys used in tools as `{{secrets.NAME}}`.
- Tool library and editor: parameters built in a form, request templates for URL, headers and a
  JSON or form body, waiting and failure lines, timeouts, confirm first, mock responses.
- Try it: run a tool for real with secrets masked in everything shown; keep a response as the
  sample.
- Integration gallery: Cal.com (find slots, book), HubSpot, Twilio SMS, Slack, Zendesk, Shopify,
  Airtable and a blank webhook, each with a setup checklist.
- Agents call attached tools in conversation (narrowable per step), with argument checks, a
  30-call limit per session, and every call shown in the console and on the canvas.
- Tool call node: call a tool at a fixed point in the flow, map the response into variables and
  route on `tool.ok`.
- Confirm first enforced by the engine; built-in tools `go_to_node` and `set_variable`.
- Published versions and running sessions keep their own copy of tool definitions; the version
  diff lists tool changes.
- Tool usage over the last seven days on the Tools page.

### Security
- Tools can only reach public addresses (checked after DNS resolution, inside the connection),
  unless allowed in `OVAS_TOOL_ALLOWED_HOSTS`; redirects are not followed; responses are capped at
  1 MB.

## [0.3.0] - 2026-11-28

The MVP (`spec/mvp`).

### Added
- Accounts and workspaces: email and password sign-up, sign-in and sign-out; the first user owns
  the workspace; open sign-up setting; rate-limited sign-in and origin checks.
- Agent builder on a React Flow canvas: Start, Agent step, Extract, Router, End and Note nodes;
  conditions as plain language, CEL expressions or `else`; typed variables; validation on the
  canvas; autosave with conflict detection; undo, redo, copy and paste; a receptionist template.
- Versions: publish immutable versions, a live pointer, restore and diff.
- Workflow engine and runtime: streaming replies over a WebSocket, edge evaluation (expressions,
  then one LLM judgement, then `else`), variable extraction with type checks, history budget with
  summaries.
- Test console: run the draft or any version, test caller IDs, live events, read-aloud with
  Kokoro, push-to-talk with Whisper, and canvas animation of what the agent is doing.
- Sessions: every console conversation stored with its transcript, events and version.
- Knowledge base: upload Markdown, text and PDF; local chunking and embeddings
  (bge-small-en-v1.5, pgvector); attach to agents, narrow per step, `search_knowledge` tool and
  automatic top passages.
- Long-term memory: facts extracted after each session per agent and caller, recalled in the next
  session and by the `recall_memory` tool; list and delete in the studio.
- Workspace LLM setting for any OpenAI-compatible endpoint, with the key stored encrypted.
- Quality gates: CI with lint, types, codegen drift, tests, an 80% API coverage floor, image builds
  and Playwright end-to-end tests against a scripted stub LLM.
- Documentation: getting started, concepts, architecture, accepted ADRs 0001–0020.

### Changed
- The Rust audio service and the original skeleton were replaced by the monorepo layout
  (ADR-0005, ADR-0008).

## [0.2.0] - 2026-11-27

Foundation (`spec/m0-foundation`): monorepo, Postgres with pgvector and migrations, the
`AgentSpec` schema with generated TypeScript types, Kokoro text-to-speech, contributor setup.

## [0.1.0] - 2026-11-27

Initial skeleton: React frontend, Python agent service, Rust audio service, Docker Compose.

[0.6.0]: https://github.com/devdaviddr/open-voice-agent-studio/releases/tag/v0.6.0
[0.5.0]: https://github.com/devdaviddr/open-voice-agent-studio/releases/tag/v0.5.0
[0.4.0]: https://github.com/devdaviddr/open-voice-agent-studio/releases/tag/v0.4.0
[0.3.0]: https://github.com/devdaviddr/open-voice-agent-studio/releases/tag/v0.3.0
