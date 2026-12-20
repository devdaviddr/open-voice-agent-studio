<div align="center">

<img src="docs/images/logo.svg" alt="" width="88" height="88">

# Open Voice Agent Studio

**Build, test and ship voice agents on your own machine.**

Design a call as a workflow on a visual canvas, give it knowledge, memory and tools, then talk to it
or let a simulated caller ring it. Runs on local models by default. Open source, MIT licensed.

[Get started](#get-started) · [Run the demo](#run-the-vet-clinic-demo) · [Docs](docs/getting-started.md) · [Release notes](RELEASE.md) · [Roadmap](ROADMAP.md)

[![CI](https://github.com/devdaviddr/open-voice-agent-studio/actions/workflows/ci.yml/badge.svg?branch=develop)](https://github.com/devdaviddr/open-voice-agent-studio/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/devdaviddr/open-voice-agent-studio?style=flat&label=release)](https://github.com/devdaviddr/open-voice-agent-studio/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue?style=flat)](LICENSE)

<br>

<img src="docs/images/demo-placeholder.svg" alt="Demo clip placeholder: a simulated caller rings the vet clinic triage agent, which books a visit or alerts the vet" width="100%">

<sub>The vet clinic triage agent taking a call from a simulated caller. The clip lands with 1.0.</sub>

</div>

## What you can do

<table>
<tr>
<td width="50%" valign="top">
<a href="docs/getting-started.md#5-build-an-agent"><img src="docs/images/canvas.png" alt="The canvas: a receptionist workflow with agent steps, an extract node collecting variables, a router branching on conditions, and end nodes with outcomes"></a>
<p><a href="docs/getting-started.md#5-build-an-agent"><strong>Design the call on a canvas</strong></a><br>
Steps, routers and data collection, with conditions in plain words. Or describe the agent and let the assistant build it.</p>
</td>
<td width="50%" valign="top">
<a href="docs/getting-started.md#6-test-it"><img src="docs/images/test-console.png" alt="The test console beside the canvas: a live conversation where the agent collects the caller's details, showing which edge fired and how long each turn took"></a>
<p><a href="docs/getting-started.md#6-test-it"><strong>Test it by talking to it</strong></a><br>
Type or speak in real-time voice, or have a simulated caller play the other side. The canvas follows along.</p>
</td>
</tr>
<tr>
<td width="50%" valign="top">
<a href="docs/getting-started.md#9-connect-services"><img src="docs/images/tool-gallery.png" alt="The tool gallery: ready-made tools for Cal.com, Google Calendar, Gmail and more, each with the key it needs or a connect button"></a>
<p><a href="docs/getting-started.md#9-connect-services"><strong>Connect real services</strong></a><br>
Cal.com, Slack, Gmail, Google Calendar, Notion, Obsidian and more, or any web API. Keys stay write-only.</p>
</td>
<td width="50%" valign="top">
<a href="docs/getting-started.md#7-check-it-with-scenarios"><img src="docs/images/connections.png" alt="Settings, Connections: Google, Notion and Obsidian connected per workspace"></a>
<p><a href="docs/getting-started.md#7-check-it-with-scenarios"><strong>Check it before callers do</strong></a><br>
Save scenarios, typed or spoken on phone-quality audio, and get a pass rate for every change before you publish.</p>
</td>
</tr>
</table>

<details>
<summary><strong>Everything in the box</strong></summary>

- **Design** an agent as a workflow of steps, routers and data-collecting nodes, with typed
  variables and conditions in plain language or expressions. Problems show on the canvas.
- **Build by chatting**: describe the agent, answer a few questions, and the assistant builds it.
  Ask for changes in plain words and review them on the canvas before accepting.
- **Ground** it in your documents (Markdown, text, PDF), searched locally.
- **Remember** returning callers: lasting facts are saved after each conversation.
- **Connect services** from a gallery (Cal.com, Slack, HubSpot, Twilio, Zendesk, Shopify,
  Airtable), sign in to Google, Notion and Obsidian, or describe any web API. Risky actions wait
  for the caller's yes.
- **Test** in a console beside the canvas: typed, spoken, or with a simulated caller that follows a
  script or improvises from a persona. Open the **demo stage** to watch that call full window, side
  by side or beside the live flow.
- **Chat** with a published agent in a view of its own: an animated orb that listens and speaks, and a
  panel that shows what the conversation is about as it happens.
- **Evaluate** against saved scenarios, several repeats each, with checks on outcomes, variables,
  tools and the path taken.
- **Publish** immutable versions, compare them, and roll back.
- **Keep everything local**: your LLM, Kokoro, Whisper and the embedding model all run on your
  machine. CI proves the stack works with every outbound connection blocked.

</details>

## Get started

You need [Docker](https://docs.docker.com/get-docker/) with Compose v2, about 2 GB of free disk,
and an OpenAI-compatible LLM. The default is [Ollama](https://ollama.com) on the same machine.

1. **Pull a model.** With Ollama: `ollama pull qwen3.5:9b`. Anything that speaks
   `/v1/chat/completions` works too (llama.cpp, vLLM, LM Studio or a hosted API).
2. **Start the studio.**
   ```sh
   git clone https://github.com/devdaviddr/open-voice-agent-studio.git
   cd open-voice-agent-studio
   make up
   ```
   The voice models download by themselves the first time they are needed: Kokoro for speech
   (about 350 MB) at first start, Whisper for listening (about 145 MB) at your first recording, and
   the search model (about 130 MB) at your first document. After that nothing leaves your machine
   unless you connect a service.
3. **Sign up** at http://localhost:5173. The first account owns the workspace.
4. **Point it at your model** under **Settings → Language model** and press **Test connection**.
   With Ollama on the same machine the defaults already work. **Run setup check**, also in
   Settings, puts one spoken turn through the whole stack and times each stage.
5. **Create an agent**: **Agents → New agent**, pick a template, and press **Test** to talk to it.
6. **Connect services when you need them.** Add API keys under **Settings → Secrets** (they are
   write-only), and sign in to Google, Notion or Obsidian under **Settings → Connections**.

Running it anywhere but your laptop? Copy `.env.example` to `.env` and set `OVAS_SECRET_KEY`,
`OVAS_INTERNAL_KEY` and `OVAS_TURN_SECRET` first. The
[getting started guide](docs/getting-started.md) covers every step in more detail, with
troubleshooting, including voice on a Mac with Colima.

## Run the vet clinic demo

The **Vet clinic triage** template is a complete after-hours line: it sorts calls into
emergencies, bookings and questions, alerts the on-call vet in Slack, books routine visits in
Cal.com, and answers from an example clinic document.

1. **Agents → New agent → Vet clinic triage.** The document, the tools and six scenarios come with
   it.
2. **Optional, for real alerts and bookings:**
   - In **Settings → Secrets**, add `SLACK_WEBHOOK_PATH` (the part of a Slack incoming webhook
     address after `/services/`) and `CALCOM_API_KEY` (Cal.com → Settings → Developer → API keys).
   - In the agent's **Start** step, under **Initial values**, set `calcom.event_type_id` to your
     Cal.com event type's number, and `clinic.time_zone` to your clinic's zone, such as
     `"Australia/Sydney"`.

   Without them the agent still gives the right advice and reads booking requests back.
3. **Simulate a call.** Press **Test**, switch the console to **Voice**, pick a scenario and a
   caller voice, and press **Simulate a caller**. Two voices hold the whole call while the canvas
   follows. Press **Demo stage** to watch it full window.
4. **Check it.** Open **Scenarios** and press **Run all on the draft** for a pass rate.

The [guide](docs/getting-started.md#10-run-the-vet-clinic-demo) has the details.

## How fast it is

From the caller stopping speaking to the agent's first audio, over 10 sessions measured on
2026-12-13: **p50 958 ms, p95 1,821 ms**. Whisper `base` and Kokoro ran in Docker on an M4 Mac mini,
with the LLM on a separate GPU machine. Measure your own setup with
`uv run scripts/voice_bench.py --streamed`.

## Documentation

| Guide | What's in it |
| --- | --- |
| [Getting started](docs/getting-started.md) | From a clean machine to a published agent, connecting services, the vet demo, troubleshooting |
| [Concepts](docs/concepts.md) | Agents, nodes, edges, variables, versions, knowledge, memory, tools, scenarios |
| [Architecture](docs/architecture.md) | How the services fit together, a turn end to end, and the [decision records](docs/adr) |
| [Release notes](RELEASE.md) | What's in the current release, in plain words, with [earlier ones](docs/releases) |
| [Roadmap](ROADMAP.md) | The path to 1.0 and what comes after |
| [Changelog](CHANGELOG.md) | Every change, release by release |

<details>
<summary><strong>Architecture at a glance</strong></summary>

| Path | Role | Stack | Port |
| --- | --- | --- | --- |
| `apps/web` | Studio UI | React, TypeScript, Vite, React Flow, shadcn/ui | 5173 |
| `services/api` | Control plane: accounts, agents, versions, knowledge, sessions | Python, FastAPI, SQLAlchemy, Alembic | 8000 |
| `services/runtime` | Runs agent sessions | Python, FastAPI, Pipecat | 8100 |
| `packages/core` | Shared AgentSpec schema, validation, workflow engine | Python, Pydantic | — |
| `providers/tts-kokoro` | Text-to-speech, [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) | Python, kokoro-onnx | 8002 |
| `providers/stt-whisper` | Speech-to-text, [Whisper](https://github.com/SYSTRAN/faster-whisper) | Python, faster-whisper | 8003 |
| `db` | Postgres 17 with pgvector | — | internal |

The agent workflow schema is defined once in `packages/core` and generated into TypeScript for the
studio (`make gen`).

</details>

## Contributing

```sh
make install   # Python (uv) and JS (pnpm) dependencies, git hooks
make dev       # backend in Docker, studio with hot reload
make check     # lint, typecheck, codegen drift, tests: what CI runs
make e2e       # Playwright end to end against a throwaway stack with a stub LLM
make help      # every target
```

Development needs [uv](https://docs.astral.sh/uv/) and [pnpm](https://pnpm.io) 11 with Node 22.
The project is built spec-first: read [`spec/README.md`](spec/README.md) before starting a change.
AI coding agents: start with [`CLAUDE.md`](CLAUDE.md).

## License

[MIT](LICENSE). Kokoro-82M model weights are Apache 2.0; Whisper weights are MIT; bge-small-en-v1.5
is MIT.
