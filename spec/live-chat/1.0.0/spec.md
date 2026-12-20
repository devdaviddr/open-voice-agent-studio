---
feature: live-chat
title: Live chat: talk to a published agent with an animated orb and a reacting panel
version: 1.0.0
status: implemented
owner: devdaviddr
created: 2026-12-20
updated: 2026-12-20
---
# Live chat: talk to a published agent with an animated orb and a reacting panel — Specification

> **Stage 1 · SPECIFY.** Drafted on 2026-12-20 with Matt Pocock's skills mapped onto this repo's
> process (`docs/agents/issue-tracker.md`): the maintainer's brief and recommended answers in place of
> a grilling session, then a UI `prototype` (branch `prototype/live-chat`, variant A chosen), then
> `to-spec`. Terms in bold are defined in `GLOSSARY.md`. Capability issue #216, milestone v0.11.0. Ships as **0.11.0**, before 1.0.0-rc.1 (see
> `spec/v1-launch/1.1.0`). Tickets #218–#225.

## 1. Problem & context

A builder finishes an agent by pressing **Publish**, which freezes the **Draft** into a **Version**
and points `live` at it (ADR-0011). After that, nothing changes on screen: the agent is still shown
as a canvas with a 420px test console beside it. There is no place to simply *use* the finished
agent the way its callers would, or to show it to someone without the editor in the way.

The console is built for debugging: event lines, latency and the canvas following along. Someone
seeing the agent for the first time wants to talk to it, see that it is alive while it listens and
speaks, and see the things it finds or needs (times, bookings, the details it has collected) as
something to look at, not as log lines.

## 2. Goals

- Publishing ends in a place where the builder can talk to the live **Version** at once.
- The **Chat view** is voice first: speak or type, and the agent answers aloud and in writing.
- An animated orb shows at a glance whether the agent is listening, thinking or speaking, and moves
  with its real voice.
- A panel on the right shows what the conversation is about as it happens: details collected, tool
  results, knowledge used, and cards the agent chooses to show.
- Works on the **Reference stack** and small local models: the panel never depends on the model
  producing UI.

## 3. Non-goals

- A link or embed for people outside the studio. ADR-0023 dropped every channel outside the studio;
  one would need a new ADR and spec.
- Free-form generated UI (model-written HTML or components).
- Typing while a real-time voice call is live (voice sessions have no typed input path yet).
- Editing the agent from the chat view, or chatting with the **Draft** there (the console covers it).
- Phone numbers and SIP.

## 4. User scenarios

1. As a builder, I want Publish to offer "Publish and open chat", so that I can try the finished agent straight away.
2. As a builder, I want an "Open chat" action on any published agent, so that I can come back to it later without republishing.
3. As a builder, I want the chat view to always talk to the live version, so that I test what callers get, not my draft.
4. As a builder, I want to see which version I am talking to, so that I know which publish I am judging.
5. As a builder, I want a clear message and a way back to the builder when the agent has no live version, so that I'm not left on an empty page.
6. As a user, I want a large animated orb on the left, so that the agent feels present.
7. As a user, I want the orb to look different when listening, thinking and speaking, so that I know when to talk.
8. As a user, I want the orb to pulse with the agent's real voice level, so that what I see matches what I hear.
9. As a user, I want the agent's name and current step under the orb, so that I know who I'm talking to and where the conversation is.
10. As a user, I want to hold a mic button (or the space bar) to speak, so that talking is the main way in.
11. As a user, I want to type instead when I prefer, so that I can use the agent in a quiet place.
12. As a user, I want the agent's replies spoken aloud by default and a switch to mute them, so that it behaves like a voice agent but can be silenced.
13. As a user, I want my words and the agent's in a chat in the middle, so that I can read back the conversation.
14. As a user, I want to start a real-time voice call from the chat view, so that I can talk hands-free like a phone call.
15. As a user, I want the panel on the right to show the details the agent has collected, updating as I give them, so that I can see it understood me.
16. As a user, I want a tool's result to appear as a card (for example free times or a booking), so that I can see what the agent did.
17. As a user, I want a card that offers choices to let me click a choice, so that I can answer without typing.
18. As a user, I want the newest card to stand out and older ones to stay below, so that I follow what matters now without losing what came before.
19. As a user, I want a knowledge lookup to show which document the answer came from, so that I can trust it.
20. As a builder, I want the agent to be able to show a card on purpose (choices, a summary, a list, a notice), so that I can design what users see.
21. As a builder, I want those cards to come from a small fixed set, so that a small local model can use them reliably and nothing unsafe is rendered.
22. As a builder, I want the panel to work even if my model never shows a card, so that weaker models still give a useful view.
23. As a user, I want the panel to say what will appear there before anything does, so that the empty space isn't confusing.
24. As a user, I want a New chat button, so that I can start over.
25. As a builder, I want each chat stored as a normal **Session**, so that it appears in Sessions and can become a **Scenario**.
26. As a user who prefers less motion, I want the orb and cards to change without pulsing or sliding, so that the page stays comfortable.
27. As a keyboard user, I want every control reachable and named, so that I can use the chat view without a mouse.
28. As a user, I want the chat view to fit a laptop screen, with the panel moving under the chat on narrow windows, so that it works where I am.

## 5. Functional requirements

### Getting there

- **FR-1** The Publish dialog offers **Publish and open chat** beside Publish. On success it opens the
  **Chat view** for that agent.
- **FR-2** An agent with a live **Version** shows **Open chat** in the builder header and in its row on
  the Agents page.
- **FR-3** The chat view is a studio page at `/agents/:id/chat`, behind sign-in, workspace-scoped like
  every page (ADR-0002). It starts **Sessions** against `live` and shows the version number. Without a
  live version it says so and links to the builder.

### Talking

- **FR-4** Voice first: a mic button (and holding Space when the message box is empty) records a
  push-to-talk clip that is transcribed by the STT service and sent as the user's turn. Typing and
  Enter sends a typed turn. Both use one text **Session** for the visit.
- **FR-5** The agent's replies are spoken with its own Kokoro voice by default; a switch mutes them.
- **FR-6** **Call** starts a real-time voice session (WebRTC) for the same agent's live version. While
  the call is live, the message box is disabled with a note, and **End call** returns to chat.
- **FR-7** **New chat** ends the current session and starts a fresh one.

### Orb

- **FR-8** The orb has four states: ready, listening (mic held or the call hears the user), thinking
  (turn sent, no reply audio yet) and speaking (reply audio playing). Each has its own colour.
- **FR-9** While speaking or listening, the orb's size follows the measured audio level of that side
  (reply audio or microphone), not a fixed animation.
- **FR-10** Under the orb: the agent's name, the state in words and the current step's name.

### Panel

- **FR-11** The panel shows **Panel cards** built from the session's events, newest on top and
  highlighted, older ones below:
  - collected details (`variable_set`), one card that updates in place;
  - a card per workspace tool call (`tool_call`, then `tool_result`): the tool's name, status and a
    short result;
  - a knowledge card when the agent searched knowledge, naming the document;
  - cards the agent chose to show (FR-12).
- **FR-12** A new built-in tool, `show_card`, lets an agent step show one card of a fixed kind:
  `choices` (a title and up to 6 options), `summary` (a title and label/value fields), `list` (a title
  and items) or `notice` (a title and a sentence). Arguments are validated; an invalid call is
  rejected back to the model and shows nothing. The engine emits a `card` event with the validated
  card. The tool is off unless the step lists it, like the other built-ins.
- **FR-13** Clicking an option on a `choices` card sends its text as the user's turn.
- **FR-14** Before any card, the panel says what will appear there.
- **FR-15** Cards render text only (no HTML, links or images from the model).

### Layout and access

- **FR-16** Three columns at 1280px and wider (orb, chat, panel). Narrower, the panel goes under the
  chat and the orb shrinks into the header.
- **FR-17** Under `prefers-reduced-motion` the orb changes colour without pulsing or spinning, and
  cards appear without sliding.
- **FR-18** Every control is reachable by keyboard and has an accessible name; the orb has a text
  label with its state.

## 6. Non-functional requirements

- **NFR-1** The panel updates within one poll of the event (the text session's stream is live; a
  voice call polls every 500 ms as the demo stage does).
- **NFR-2** The orb animation stays smooth (no dropped frames visible) on the M4 Mac mini reference
  machine while audio plays.
- **NFR-3** Light and dark themes.

## 7. Data model & contracts

- `ovas_core` (the one schema source): `show_card` joins the `BuiltinTool` names; a `Card` model with
  the four kinds; a `card` session event. `make gen` regenerates the TS types.
- No database migration: cards are stored as ordinary session events.
- No new API routes: the chat view uses the existing session, publish, STT and TTS endpoints.
- One client-side contract, the chat view reducer: `(ChatState, ChatInput) -> ChatState`, from
  session events, audio levels and call status to what the orb, chat and panel show (plan §2).

## 8. Acceptance criteria

- **AC-1** Publish and open chat publishes v(N+1) and lands on the chat view showing vN+1 (FR-1, FR-3).
- **AC-2** Open chat appears only for agents with a live version; without one, the page explains and
  links back (FR-2, FR-3).
- **AC-3** A typed turn and a push-to-talk turn both appear in the chat and get a reply in one
  session (FR-4).
- **AC-4** Replies play in the agent's voice unless muted (FR-5).
- **AC-5** Call starts a voice session against live; the message box is disabled until End call
  (FR-6).
- **AC-6** Given a sequence of inputs, the reducer yields the orb states ready → listening → thinking
  → speaking → ready in order (FR-8).
- **AC-7** The orb's scale follows a supplied level series while speaking and stays at rest when
  ready (FR-9, FR-17).
- **AC-8** `variable_set` events produce one details card updated in place; tool events produce one
  card per call going from running to done or failed (FR-11).
- **AC-9** A valid `show_card` call emits a `card` event and shows that card; an invalid one emits a
  rejection and shows nothing (FR-12, FR-15).
- **AC-10** Clicking a choice sends it as the next user turn (FR-13).
- **AC-11** End to end on the stub LLM: publish and open chat, type a line, see the reply, see a
  details card and a `show_card` choices card, click a choice, see the next reply (FR-1–FR-4,
  FR-11–FR-13).
- **AC-12** Each chat is a session in Sessions with its events (story 25).

## 9. Open questions

None blocking. Decided on 2026-12-20 (maintainer: "do recommended"): ships as 0.11.0 before rc.1;
studio only, no new ADR; panel from events plus `show_card`, never free-form UI; orb follows the real
audio level; voice first; chats are normal sessions. Layout: prototype variant A, with the newest card
highlighted on top (from C) and captions under the orb on narrow windows (from B).

## Changelog

| Version | Date | Level | Note |
| --- | --- | --- | --- |
| 1.0.0 | 2026-12-20 | major | Approved by the maintainer (2026-12-20) |
| 0.1.0 | 2026-12-20 | init | Initial draft |