# Concepts

The ideas behind the studio, in the order you meet them when you build an agent.

**Contents**

- [Workspace](#workspace)
- [Agent](#agent)
- [Nodes](#nodes)
- [Edges and conditions](#edges-and-conditions)
- [Variables](#variables)
- [Draft, versions and live](#draft-versions-and-live)
- [Sessions](#sessions)
- [Knowledge](#knowledge)
- [Memory](#memory)
- [Builder assistant](#builder-assistant)
- [Tools and secrets](#tools-and-secrets)
- [Connections](#connections)
- [Voice in the console](#voice-in-the-console)
- [Scenarios and evals](#scenarios-and-evals)
- [Simulated caller](#simulated-caller)

## Workspace

Everything belongs to a workspace: agents, documents, sessions and the LLM settings. The first
user is its **owner** and can change workspace settings; later users are **members**.

## Agent

An agent is a conversation **workflow**: a graph of nodes joined by edges, plus settings that apply
everywhere (prompt, first message, model, temperature, voice, history budget, memory, knowledge).
Its definition is one JSON document, the `AgentSpec`, defined in `packages/core`.

## Nodes

| Node | What it does |
| --- | --- |
| **Start** | Where every conversation begins. Says the first message. |
| **Agent step** | A stretch of conversation with its own prompt. It can override the model, temperature and voice, narrow which documents and tools it uses, and add the best document passages to every turn. |
| **Extract** | Reads the conversation and fills variables, checking their types. Silent. |
| **Router** | Chooses where to go next from conditions alone. Silent. |
| **Tool call** | Calls one of your tools at that point, saves fields of the response into variables, and sets `tool.ok` and `tool.status` for routing. Silent. |
| **End** | Says goodbye and tags the session with an outcome, such as `booked`. |
| **Note** | A comment on the canvas. Ignored when the agent runs. |

## Edges and conditions

After each reply the engine checks the current node's outgoing edges, in their **order**:

- an **expression** (CEL), for example `caller.age >= 18`, evaluated against the variables;
- a **natural-language condition**, for example "the caller wants to book", judged by the LLM
  (all such conditions on a node are judged in one call);
- **else**, taken when nothing else fires. A Router must have one.

An edge without a condition always fires.

## Variables

Typed values the conversation collects: `string`, `number`, `boolean`, `date`, `email`, `enum` and
`object`, with dotted names such as `caller.name`. Use them in prompts as `{{caller.name}}`. Extract
nodes fill them; a value of the wrong type is rejected and the agent asks again.

## Draft, versions and live

You always edit the **draft**; it saves itself and detects edits from another tab. **Publish**
freezes it into an immutable, numbered **version** and points **live** at it. Versions can be
compared with each other or with the draft, restored into the draft, and made live again (rollback).

## Sessions

A session is one conversation, stored with its transcript, its events (steps entered, edges fired,
variables set, lookups) and the exact version or draft revision it ran. In the console a session can
have a **test caller ID**, which stands in for a real caller's identity.

## Knowledge

Documents uploaded to the workspace (Markdown, text, PDF, up to 20 MB). Each is split into
passages under its headings and embedded locally. An agent searches only the documents attached to
it, with the `search_knowledge` tool; an Agent step can narrow them and can add the top passages to
every turn automatically. A document a published version uses cannot be deleted.

## Memory

With memory on, when a session for a known caller ends, the LLM picks out lasting facts ("Their dog
is called Rex.") and they are stored for that agent and caller. The next session starts with the
five most recent; the `recall_memory` tool searches the rest. Facts can be deleted one by one, or a
caller forgotten entirely.

## Builder assistant

The **Assistant** panel in the builder builds and edits the agent with you in a chat. Start a new
agent with **Describe it** and it asks a few questions (each with a "You decide" option), shows a
plan, and builds it once you confirm. On an existing agent, ask for a change ("also ask for their
email") or press **Explain** for a walkthrough whose step names select the nodes.

Every change arrives as a **proposal**: ghost nodes and edges on the canvas plus a plain list of
what changes. Nothing happens to the draft until you **Accept**, and one **Undo** reverts it. If
you edit the draft by hand meanwhile, the proposal is marked out of date and can be redone. The
assistant uses your workspace LLM and sees the draft and the names of your documents and tools,
never secret values or past conversations.

The assistant can also add a tool from the gallery ("log each call in Notion"), attach it and wire
a Tool call node with its arguments and result mapping. It knows which connections are set up: a
proposal whose tools use a provider that is not connected says so and offers **Connect** to the
workspace owner (members are asked to get the owner to connect it). The sign-in itself always
happens in your browser; the assistant never sees tokens or client secrets.

## Tools and secrets

A **tool** is one call to a web service: "find free slots", "send an SMS". You define it once in
the workspace (or start from the **gallery**) with a "when to use it" description, parameters the
agent fills in, and a request that uses `{{param}}`, `{{secrets.NAME}}` and agent variables.
**Secrets** hold API keys; their values are encrypted and can be replaced but never read back, and
they appear in the studio only as `[secret:NAME]`.

An agent uses a tool in two ways:

- **The agent decides:** attach the tool to the agent (and narrow per Agent step). The LLM calls it
  when the conversation needs it. Arguments are checked first; the agent says the tool's waiting
  line; if the call fails it uses the failure line rather than inventing a result.
- **The flow decides:** a Tool call node always calls it, with arguments from variables, and edges
  route on `tool.ok`.

A tool marked **confirm first** only runs after the agent has read the details back and the caller
agreed. A **mock** response lets console tests run without touching the real service. Built-in
tools let the agent end the call, search documents, recall memories, move to another step
(`go_to_node`) or record a value (`set_variable`).

Publishing keeps a copy of the tools a version uses, so editing a tool never changes a live
agent. Tools can only reach public addresses unless the operator allows a host in
`OVAS_TOOL_ALLOWED_HOSTS`.

## Connections

Gmail, Google Calendar and Notion sign in with OAuth instead of API keys. A **connection** is the
workspace's sign-in to one provider (`google`, `notion` or `obsidian`, one each per workspace;
Obsidian uses a key, see below), set up by the
owner in **Settings → Connections**:

1. Create an OAuth app in the provider's console (each workspace uses its own; there is no shared
   app). Register the **redirect URI** Settings shows.
2. Save the app's client ID and secret. The secret is write-only and encrypted.
3. Press **Connect**, approve in the provider's page, and Settings shows "Connected as …" with the
   granted scopes. **Reconnect** signs in again; **Disconnect** forgets the tokens.

A tool uses a connection when its editor's **Sign in with** is set (the Gmail, Calendar and Notion
gallery templates set it already, and their cards show whether it is connected). At call time the
API adds the provider's authorization (and Notion's `Notion-Version`), refreshing the access token
when it is about to expire. A connected tool may only call that provider's API hosts
(`*.googleapis.com`, `api.notion.com`), so a token cannot be sent elsewhere. If the provider stops
accepting the sign-in (for Google apps in testing mode, after 7 days), the connection shows
**needs reconnecting** and its tools fail with that message until the owner reconnects. Tokens
never reach the browser, the runtime, the LLM, logs or session events (ADR-0022).

### Obsidian

Obsidian has no cloud API: a vault is reached through the community **Local REST API** plugin
running inside an Obsidian app (for example an always-on Obsidian that syncs with your other
devices). The Obsidian connection is a key, not an OAuth sign-in: the owner saves the plugin's
**address** and **API key** in Settings → Connections → Obsidian and presses **Test**, which calls
the plugin's status endpoint and says whether the vault is reachable and the key accepted. The key
is write-only and encrypted like a token; **Disconnect** forgets it. The address must be https, or
plain http only for a host the operator lists in `OVAS_TOOL_ALLOWED_HOSTS`. Changing the address
needs the key again, so a saved key is only ever sent where it was saved for.

Obsidian tools write their URL as `{{connection.base_url}}/…` and get `Authorization: Bearer
<key>` at call time. They may only call the saved address's scheme, host and port, and because a
vault usually sits on a private network, that one host is let past the private-address block for
them (no other tool can reach it). A `note_path` parameter is the note's vault-relative path: it
keeps its `/` between folders, gets `.md` when missing, and is refused if it is absolute or
contains `..`. The gallery has six Obsidian templates: append to today's daily note (needs the
Daily notes core plugin), create a note (refuses to overwrite: the API checks first), search notes,
read a note, update a note (append, append under a heading, or replace; confirm first) and delete
a note (confirm first).

## Voice in the console

Replies can be read aloud with Kokoro, in the agent's or step's voice. **Push-to-talk** records a
clip in the browser, transcribes it with Whisper and sends the text as the caller's turn.
**Voice mode** runs a real-time, interruptible conversation over WebRTC: turn-taking and barge-in
follow the agent's settings, and each turn's latency is stored with the session.

## Scenarios and evals

A **scenario** is a call the agent should handle, kept with the agent. Its caller is either
**scripted**, a list of lines said in order, or a **persona**: a goal and a description that the
workspace LLM plays, improvising its lines. Its **checks** say what should happen: the outcome, the
values of variables, the tools called and the nodes visited, plus optional judged checks, where the
LLM reads the transcript and gives a verdict with its reasoning.

A **voice scenario** is spoken in a second Kokoro voice and sent through the real voice pipeline,
on one or more audio presets: `clean`, `noisy`, `phone_band` or `hesitant`.

An **eval run** plays every scenario against the draft or a published version several times and
reports a pass rate for each. Repeats that error (the LLM was unreachable, say) are kept apart from
failures and left out of the rate.

## Simulated caller

In the console's **Voice** mode, **Simulate a caller** has the studio play one of the agent's
scenarios as the caller: it speaks the scripted lines, or the persona's improvised ones, in the
caller voice you pick, as the call's microphone, and takes turns with the agent until the call
ends. Both voices play in the browser. It tests the real call path, so what you hear is what a
caller would hear.
