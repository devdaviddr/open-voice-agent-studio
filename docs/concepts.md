# Concepts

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

## Voice in the console

Replies can be read aloud with Kokoro, in the agent's or step's voice. **Push-to-talk** records a
clip in the browser, transcribes it with Whisper and sends the text as the caller's turn.
Real-time, interruptible voice for callers is planned (product milestone M2).
