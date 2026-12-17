# Getting started

This guide takes you from a clean machine to a published voice agent, in about ten minutes. Each
step builds on the one before, so the first time through, read it in order.

**Contents**

1. [Requirements](#1-requirements)
2. [Start the stack](#2-start-the-stack)
3. [Create an account](#3-create-an-account)
4. [Connect your LLM](#4-connect-your-llm)
5. [Build an agent](#5-build-an-agent)
6. [Test it](#6-test-it)
7. [Check it with scenarios](#7-check-it-with-scenarios)
8. [Give it knowledge and memory](#8-give-it-knowledge-and-memory)
9. [Connect services](#9-connect-services)
10. [Run the vet clinic demo](#10-run-the-vet-clinic-demo)
11. [Publish](#11-publish)
12. [Troubleshooting](#troubleshooting)

## 1. Requirements

| What | Why | Notes |
| --- | --- | --- |
| Docker with Compose v2 | Runs the whole stack | Docker Desktop, Colima or plain Docker Engine |
| An OpenAI-compatible LLM | The agent's brain | Default: [Ollama](https://ollama.com) on the same machine with `qwen3.5:9b` (`ollama pull qwen3.5:9b`). llama.cpp, vLLM, LM Studio or a hosted API work too. |
| About 2 GB of free disk | Images and models | |
| A microphone and speakers | Voice calls in the browser | Optional: you can test by typing |

To work on the studio itself you also need [uv](https://docs.astral.sh/uv/) and
[pnpm](https://pnpm.io) 11 with Node 22.

## 2. Start the stack

```sh
git clone https://github.com/devdaviddr/open-voice-agent-studio.git
cd open-voice-agent-studio
make up
```

Then open http://localhost:5173.

There is nothing to install for voice. The models download by themselves, once, the first time
they are needed, and are kept in Docker volumes:

| Model | Used for | Size | Downloads |
| --- | --- | --- | --- |
| Kokoro-82M | Speaking the agent's replies | about 350 MB | at first start |
| Whisper `base` | Hearing the caller | about 145 MB | at your first recording |
| bge-small-en-v1.5 | Knowledge and memory search | about 130 MB | at your first document or memory |

These downloads are the only time the studio reaches the internet on its own. After them it runs
with no outbound network: CI proves this on every pull request by running the end-to-end tests with
all outbound connections blocked (the `offline` job, `scripts/ci/egress.sh`). Tools and
connections you set up call the services you point them at, and nothing else.

> [!IMPORTANT]
> For anything other than a laptop, copy `.env.example` to `.env` and set `OVAS_SECRET_KEY`,
> `OVAS_INTERNAL_KEY` and `OVAS_TURN_SECRET` (`openssl rand -hex 32` each) before the first start. The secret key encrypts
> stored API keys.

### Voice in the browser on a Mac

Voice calls send audio over WebRTC, which uses UDP. Docker on Linux and Docker Desktop pass that
through, but **Colima** forwards only TCP from the Mac into containers, so a call that depends on
UDP never connects and stays on "connecting". The stack handles this for you: `make up` also
starts a small TURN relay (the `turn` service, TCP port 3478) and the browser carries the call
through it. Nothing to configure on `localhost`. What it needs:

- Port **3478/tcp** free on the machine running Docker.
- When you open the studio from another device (for example `http://192.168.0.5:5173`), that same
  address must reach port 3478. The studio gives the browser the host it used to open the page; set
  `OVAS_TURN_PUBLIC_HOST` to pin a different one.
- For anything shared, a private `OVAS_TURN_SECRET` (see above). Without one the stack uses a
  development secret, like the other keys.

## 3. Create an account

Sign up. The first account owns the workspace. Anyone else who signs up joins it as a member while
**open sign-up** is on (Settings). There is no password reset by email yet.

## 4. Connect your LLM

1. Open **Settings → Language model**. With Ollama on the same machine the defaults already work.
2. Otherwise enter the base URL (ending in `/v1`), the model name and, if it needs one, an API key.
   The key is stored encrypted and never shown again.
3. Press **Test connection**. It lists the models the endpoint offers.
4. Press **Run setup check**, further down Settings. It puts one spoken turn through the whole
   stack (Kokoro says a line, Whisper hears it, the model answers, Kokoro says the answer), times
   each stage, and explains in plain words anything that fails.

## 5. Build an agent

**Agents → New agent** offers three templates:

| Template | What you get |
| --- | --- |
| **Dental receptionist** | A complete small example: books visits, answers questions, handles emergencies |
| **Vet clinic triage** | The full demo: emergencies alert the vet in Slack, bookings go to Cal.com, questions are answered from a clinic document. See [step 10](#10-run-the-vet-clinic-demo). |
| **Blank** | Start, one conversation step, End |

Then:

1. Click a node to edit it in the inspector on the right.
2. Drag from a node's right handle to another node to connect them. Click an edge to set its
   condition.
3. Problems (an unreachable step, a Router without `else`, an unknown variable) show on the canvas.
   The draft saves itself.

Or let the assistant build it: **New agent → Describe it**, say what the agent is for, answer its
questions (or press "You decide"), confirm the plan, and accept the result. The **Assistant**
button in the builder takes further changes in plain language.

See [Concepts](concepts.md) for nodes, edges, variables and versions.

## 6. Test it

Press **Test** to open the console beside the canvas. Choose the draft or a version, and
optionally a **test caller ID** (needed for memory). Then pick how to talk to it:

- **Text**: press **Start session** and type.
- **Voice**: press **Start voice call** and speak. The browser asks for the microphone once. Replies
  are spoken in the agent's voice.
- **Simulated caller**: in **Voice**, pick a scenario and a caller voice, and press **Simulate a
  caller**. The studio plays the caller, from the scenario's script or improvising from its
  persona, and takes turns with the agent until the call ends. Both voices play in your browser.

While it runs, the canvas shows which step is active and the console lists every decision and how
long each turn took. Every session is kept under **Sessions** with its transcript and events. When
a test call goes the way it should, you can save it as a scenario.

## 7. Check it with scenarios

Scenarios are calls the agent should handle, kept with the agent. Each has a caller, either
scripted line by line or a persona that your LLM plays, and checks on what should happen: the
outcome, the details collected, the tools called and the steps visited.

1. Open **Scenarios** (top right of the builder) and press **Add scenario**, or press **Save as
   scenario** after a test call.
2. Press **Run all on the draft**. Each scenario runs a few times and you get a pass rate.
3. Under **Versions**, **Run evals** checks a published version the same way, so you can compare a
   change before you publish it.

Voice scenarios are spoken by a second voice and sent through the real voice pipeline, on clean,
noisy, phone-quality or hesitant audio. The vet clinic template's three voice scenarios use
phone-quality audio.

## 8. Give it knowledge and memory

- **Knowledge**: upload Markdown, text or PDF files under **Knowledge**, then tick them under
  **Knowledge** in the agent's settings. The agent can search them, and an Agent step can add the
  best passages to every turn.
- **Memory**: switch on **Long-term memory**, set a test caller ID, talk to it, end the session. A
  new session for the same caller starts with what it learned. **Memories** shows and deletes it.

## 9. Connect services

Agents reach other services through tools. Keys and tokens are stored encrypted, are write-only,
and never appear in responses, logs or exports.

### API key services

Cal.com, Slack, HubSpot, Twilio, Zendesk, Shopify and Airtable work with an API key or webhook:

1. **Tools → Add from gallery** and pick the service, or start a blank tool for any web API.
2. Add the key it asks for under **Settings → Secrets**, under the name the tool shows.
3. Press **Run** to try it, and keep a response as the sample.
4. Tick the tool under **Tools** in the agent's settings.
5. While testing, switch on the tool's **mock response** so console sessions don't create real
   bookings or messages.

| Service | Secret | Where to get it |
| --- | --- | --- |
| Cal.com | `CALCOM_API_KEY` | Cal.com → Settings → Developer → API keys → Create |
| Slack | `SLACK_WEBHOOK_PATH` | Create an incoming webhook for the channel and copy the part after `https://hooks.slack.com/services/` |

Other gallery tools name their secret and where to find it in the tool itself.

### Google (Gmail and Calendar) and Notion

These sign in with OAuth, once per workspace, by the owner:

1. Create the app:
   - **Google**: an OAuth app in Google Cloud with the Gmail and Calendar APIs enabled. In testing
     mode, add yourself as a test user.
   - **Notion**: a public integration.
2. In **Settings → Connections**, register the redirect URI shown there with the app.
3. Paste the client ID and secret and press **Connect**.
4. Add a tool, for example **Google Calendar: Find free times**, from the gallery. Its editor shows
   **Sign in with: Google**, and **Run** calls your calendar.

The Notion templates also ask for the database or page ID as a secret, and the pages must be shared
with your integration in Notion.

### Obsidian

Set up the vault side first:

1. In an Obsidian app that stays running, open **Settings → Community plugins**, browse for
   **Local REST API** (by coddingtonbear), install and enable it.
2. Open the plugin's settings page and copy its **API key**. The plugin serves https on port 27124
   with its own certificate, and can also serve plain http on 27123.
3. Make that server reachable from the API. The plugin's certificate is self-signed, which the API
   does not trust, so the simplest is a reverse proxy with a proper TLS certificate in front of it
   (for example `https://obsidian-api.example.lan`). Plain http works only if you add the host to
   `OVAS_TOOL_ALLOWED_HOSTS`.
4. In the studio, **Settings → Connections → Obsidian**: enter the address and the key, press
   **Save Obsidian**, then **Test Obsidian**. It should say "Connected (vault reachable)".

Then add, for example, **Obsidian: Search notes** and **Obsidian: Read a note** from the gallery so
an agent can answer from your notes, or ask the assistant to "append each call to my daily note".

## 10. Run the vet clinic demo

The **Vet clinic triage** template is a complete after-hours phone line for a vet clinic, and the
quickest way to see everything working together. It sorts each call into one of three paths:

| Call | What the agent does |
| --- | --- |
| Emergency | Tells the caller to come in now and posts the details to the on-call vet in Slack |
| Booking | Collects the pet's and owner's details, finds free times in Cal.com, offers them and books the one the caller picks |
| Question | Answers from the example clinic document: hours, prices, common poisons |

### Create it

**Agents → New agent → Vet clinic triage.** The template adds, in one go:

- the agent and its workflow,
- the example clinic document under **Knowledge** (once per workspace),
- the Slack and Cal.com tools, already attached,
- six scenarios: three personas and three scripted calls on phone-quality audio, one per path.

It works straight away with no keys. Without Slack the caller still gets the right advice, and
without Cal.com the agent reads a booking request back to the caller.

### Connect Slack and Cal.com (optional)

1. In **Settings → Secrets**, add `SLACK_WEBHOOK_PATH` and `CALCOM_API_KEY` (see the table in
   [step 9](#api-key-services)).
2. Open the agent, click the **Start** step, and under **Initial values** set:
   - `calcom.event_type_id`: your event type's number. Open it in Cal.com under **Event types**;
     the number is in its address.
   - `clinic.time_zone`: your clinic's time zone in quotes, such as `"Australia/Sydney"`. The
     agent offers free times from the clinic's own day in this zone.
3. Switch off the tools' **mock response** if you turned it on.

A booking in Cal.com needs an email address, so the agent asks the caller for one.

### Hold a call between two voices

1. Press **Test** and switch the console to **Voice**.
2. Pick a scenario, such as the booking call, and a caller voice that differs from the agent's.
3. Press **Simulate a caller**. The studio speaks the caller's lines and the agent answers, while
   the canvas follows the call and the console shows each step, tool call and turn time.

To speak to it yourself, press **Start voice call** instead.

### Check all three paths

Open **Scenarios** and press **Run all on the draft**. Each of the six scenarios runs a few times
and you get a pass rate per scenario. The checks hold with or without the Slack and Cal.com keys.

## 11. Publish

**Publish** freezes the draft as version 1 and makes it live. Keep editing the draft; **Versions**
compares any two and can restore or roll back.

## Troubleshooting

| Problem | What to do |
| --- | --- |
| "The agent could not reply: APIConnectionError" | The LLM is not reachable from the containers. From Docker the host is `host.docker.internal`, not `localhost`. Check **Settings → Language model → Test connection**. |
| A port is already in use | Another app holds 5173, 8000, 8100, 8002, 8003 or 3478. Stop it, or override the ports in a Compose override file. |
| Sign-in is refused from another URL | Add that origin to `OVAS_ALLOWED_ORIGINS`. |
| A tool is "blocked" | Tools may only call public addresses. To call something on your network, add its host or range to `OVAS_TOOL_ALLOWED_HOSTS`, for example `["192.168.0.0/24"]`. |
| A voice call or **Simulate a caller** stays on "connecting" and then ends with no transcript | The browser cannot reach the call's media. On macOS with Colima this means the `turn` service is not running or port 3478 is blocked: check `docker compose ps turn` and that nothing else uses 3478. From another device, open the studio by an address that also reaches 3478, or set `OVAS_TURN_PUBLIC_HOST`. See [Voice in the browser on a Mac](#voice-in-the-browser-on-a-mac). |
| **Simulate a caller** is greyed out | It needs a second Kokoro voice and a scenario with scripted lines or a persona. Check that Kokoro is up. |
| Booked times are off by hours | Set `clinic.time_zone` in the vet agent's Start step to your clinic's zone. |
| Something else | **Services** in the sidebar shows which backend services are up, and **Run setup check** in Settings shows which stage fails. |
