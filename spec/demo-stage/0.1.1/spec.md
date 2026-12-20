---
feature: demo-stage
title: Demo stage: watch a simulated call as two agents talking
version: 0.1.1
status: implemented
owner: devdaviddr
created: 2026-12-18
updated: 2026-12-20
---
# Demo stage: watch a simulated call as two agents talking — Specification

> **Stage 1 · SPECIFY.** Drafted on 2026-12-18 with Matt Pocock's `to-spec` flow mapped onto this
> repo's process (`docs/agents/issue-tracker.md`). Terms in bold are defined in `GLOSSARY.md`. The
> same spec is the body of capability issue #193; tickets are #194–#199 in milestone v0.10.0. Ships as
> **0.10.0**, before 1.0.0-rc.1 (the maintainer's decision, 2026-12-18; see `spec/v1-launch/1.1.0`).

## 1. Problem & context

0.9.0 shipped the simulated caller: a **Persona** or **Scripted turns** caller speaks in its own
Kokoro voice, the agent answers over the real voice pipeline, and the **Session** is stored with its
recording. All of it plays inside the 420px test console beside the canvas.

Someone watching the two-minute demo, or the recorded clip, hears two voices but sees a narrow
transcript and small event lines. They can't tell at a glance who is who, they never see what happens
between the two voices (speech, Whisper, the model, Kokoro), and the step animation runs on a canvas
sized for editing, half covered by the console.

## 2. Goals

- A builder running a simulated call opens it full window, framed 16:9 for a screen recording.
- A viewer can tell who is speaking, read the call, and see what happens between the two voices.
- A viewer can follow the call and the agent's flow together, with each step lighting as the call
  triggers it.
- The v1.0 demo clip (v1-launch T-13, #185) is recorded on the stage.

## 3. Non-goals

- Replaying a stored session on the stage in time with its recording (events carry no time offsets
  yet; its own spec).
- The stage for microphone calls.
- Exporting video from the studio, editing the flow from the stage, or a shareable stage link.
- A new event transport (WebSocket or data channel) for voice sessions.

## 4. User scenarios

1. As a demo recorder, I want to open a simulated call full window, so that a screen recording shows the call and not the editor.
2. As a demo recorder, I want the stage laid out at 16:9 and scaled to fit, so that the recording frames cleanly at any window size.
3. As a viewer, I want the caller on one side and the agent on the other, so that I can tell at a glance who is speaking.
4. As a viewer, I want each side to show a name, a voice and a role, so that I know the caller is an AI persona and not a person.
5. As a viewer, I want the speaker's avatar to animate while they talk, so that what I hear matches what I see.
6. As a viewer, I want each line to appear on its speaker's side of the conversation, so that I can follow the call by reading.
7. As a viewer, I want to see a line travel from caller to agent through speech, Whisper, the model and Kokoro, so that I understand what the studio does between two voices.
8. As a builder, I want each agent reply to show its turn latency split by stage, so that I can point at where the time goes.
9. As a builder, I want the caller's line shown as it was said and as Whisper heard it when they differ, so that speech recognition mistakes are visible.
10. As a viewer, I want to see which step the agent is on and whether it is listening, thinking, speaking or calling a tool, so that the agent doesn't look like a black box.
11. As a viewer, I want the details the agent collects to appear as it collects them, so that I see the extraction working.
12. As a viewer, I want a tool call such as the Slack alert to appear in the conversation with its result and time, so that I see a real side effect happen.
13. As a viewer, I want knowledge lookups to appear briefly, so that I see the answer came from the clinic's own document.
14. As a viewer, I want the caller's turn count and goal visible, so that I understand why the caller hangs up when it does.
15. As a demo recorder, I want to switch to the flow layout at any moment, so that I can show the design side during the same call.
16. As a viewer, I want the call to roll beside the flow, older lines fading, so that I can follow the words and the steps together.
17. As a viewer, I want the flow to follow the active step, so that the step the call just triggered is always on screen.
18. As a viewer, I want a fired edge to animate and then stay marked, so that I can see the path the call took.
19. As a viewer, I want each line of the call tagged with the step that said or heard it, so that I can match the conversation to the flow.
20. As a builder, I want pointing at a line in the call to highlight its step on the flow, so that I can walk an audience back through the call afterwards.
21. As a viewer, I want a branch to show the condition it took, so that I see why the call went down a path.
22. As a viewer, I want a ticker of steps, branches, details and tool results in the order they fired, so that I can read the sequence even when the flow is zoomed in.
23. As a demo recorder, I want to turn following off and see the whole flow, so that I can show its full shape.
24. As a builder, I want Stop on the stage to end the call, so that I keep control without leaving the stage.
25. As a builder, I want closing the stage to leave the call running in the console, so that I never lose a call by changing view.
26. As a builder, I want keys for layout (1, 2), full screen (F) and close (Esc), so that I can drive the demo without the mouse in shot.
27. As a viewer who prefers less motion, I want messages and steps to appear without travelling animations, so that the stage stays comfortable.
28. As a builder, I want the stage to show how the call ended, so that the end of the clip reads clearly.
29. As a builder, I want the stage to work for any agent with a **Scenario**, not just the vet template, so that I can demo my own agents.

## 5. Functional requirements

### Stage

- **FR-1** While a simulated call is connecting or live, the console's simulated call bar offers
  **Demo stage**, which opens the call full window over the builder, laid out 16:9 and scaled to fit.
- **FR-2** The stage observes the same call as the console: opening it, closing it (Esc) or switching
  layouts never interrupts the call or its audio. F toggles browser full screen.
- **FR-3** Stop on the stage ends the call exactly as the console's Stop does.
- **FR-4** When the call ends the stage says how: the caller hung up (script done or turn limit), the
  agent ended it (with its outcome), the builder stopped it, or it failed.
- **FR-5** Under `prefers-reduced-motion`, nothing travels or pulses; state changes still show.

### Side-by-side layout

- **FR-6** The caller is on the left (name, Kokoro voice, scripted or persona, goal or script, turn
  count of total) and the agent on the right (name, voice); each avatar animates while that side
  speaks. The conversation is in the middle, each line on its speaker's side, in order.
- **FR-7** Each line travels through its hops (caller voice, call audio, Whisper, model, Kokoro, agent
  voice), and each agent reply shows its turn's latency by stage from that turn's `turn_latency`
  event. A missing figure leaves its hop blank, never zero.
- **FR-8** A caller line shows **heard as** with the stored transcript when it differs from the line
  the caller said.
- **FR-20** Whisper may deliver one caller turn as several stored transcripts; they update the one line
  of that turn (and its heard as) rather than adding lines.
- **FR-9** The agent card shows the current step and its phase (listening, thinking, speaking, looking
  up), and the details collected so far from `variable_set`; rejected values never appear.
- **FR-10** Workspace tool calls appear in the conversation as cards (what was sent, then status and
  latency); knowledge lookups appear with their result count.

### Flow layout

- **FR-11** Buttons and keys 1 and 2 switch between the side-by-side and flow layouts.
- **FR-12** The flow layout shows the call rolling on the left and the agent's flow, read-only, on the
  right, following the active step as the call triggers it; fired edges animate, then stay marked as
  visited. Following can be turned off to fit the whole flow.
- **FR-17** The flow layout's call column gives both speakers the same live feedback as side by side:
  an avatar with a ring and waveform while that side speaks, a speaking indicator, the hop strip with
  milliseconds per hop, and the conversation as the same bubbles (heard as, latency, tool and knowledge
  cards).
- **FR-18** Following the active step is automatic and eased: the view glides in pan and zoom to each
  new active step, framed with the steps it can go to next, at a size the labels can be read. The
  active step is unmistakable, the path taken stays lit, and the edges leaving the active step are
  highlighted. Under reduced motion the view jumps instead of gliding.
- **FR-19** The flow is shown spread out, without sticky notes, so an edge's label stays clear of the
  steps and is not cut off. Only what is drawn moves; stored positions never change.
- **FR-13** Each line of the call is tagged with the step that said or heard it (the step active at
  that moment); pointing at a line highlights that step on the flow.
- **FR-14** A ticker under the flow lists, in order, each step entered, branch taken with its
  condition, detail collected and tool result.

### Event timing

- **FR-15** During a voice call the runtime stores `edge`, `variable_set` and tool events as they
  happen, besides its current flush points, so the console and the stage receive them within one poll.
- **FR-16** An open stage polls the session every 500 ms; the console keeps its 2 s poll.

## 6. Non-functional requirements

- **NFR-1** No new transport: events still reach the browser through the stored session (ADR-0009,
  ADR-0015 stand).
- **NFR-2** The agent side of the call is unchanged; the stage only observes.
- **NFR-3** The stage reads at 1280×720 and 1920×1080 without scrolling, in light and dark themes.
- **NFR-4** Nothing the stage shows reveals a secret (it shows only what the console already shows).

## 7. Data model & contracts

- No schema or API change. The stage reads the session detail (events) the console already polls, and
  the simulated call's callbacks.
- One new client-side contract, the stage reducer: `(StageState, StageInput) -> StageState`, where a
  `StageInput` is a voice feed item, a simulated call callback (caller line, caller or agent speaking,
  finished) or a call status change. See plan §2.

## 8. Acceptance criteria

- **AC-1** During a simulated call, Demo stage opens the stage; Esc closes it and the call is still
  live in the console (FR-1, FR-2).
- **AC-2** Stop on the stage ends the call and the session shows as ended (FR-3).
- **AC-3** Each of the four endings shows its own line (FR-4).
- **AC-4** Given a sequence of call inputs, the stage reducer yields the lines in order on the right
  sides, the speaking side, and the turn count (FR-6).
- **AC-5** An agent reply shows Whisper, model, Kokoro and first-word times from its `turn_latency`;
  a missing figure is blank (FR-7).
- **AC-6** "Heard as" appears only when the stored transcript differs from the said line (FR-8).
- **AC-7** Collected details match `variable_set` events and exclude `variable_rejected` (FR-9).
- **AC-8** A tool card goes from pending to status and latency, matching the console's tool row (FR-10).
- **AC-9** Switching layouts mid-call keeps the call, transcript and activity (FR-2, FR-11).
- **AC-10** Each line carries the step active when it was said or heard; pointing at it highlights
  that node (FR-13).
- **AC-11** Ticker items appear in event order; a branch shows its condition (FR-14).
- **AC-12** A voice session flushes on `edge`, `variable_set` and tool events, and a failed flush
  re-queues them (FR-15).
- **AC-13** End to end on the stub LLM: start a simulated call, open the stage, see both sides and a
  line, switch to the flow, see the active step, press Stop (FR-1–FR-3, FR-11, FR-12).
- **AC-14** In the flow layout each speaker has an avatar and waveform that show while it speaks, and
  the hop strip shows ms per hop (FR-17).
- **AC-15** Moving to a new active step eases the view to it and lights the path and next edge
  (FR-18); the step's name and its edge labels are legible without zooming (FR-18, FR-19).
- **AC-16** A caller turn delivered as three transcripts shows one line (FR-20).

## 9. Open questions

1. Should the stage also be offered for a microphone call in a later version (out of scope here)?

Decided on 2026-12-18: two layouts over one call (side by side, flow); simulated calls only; ships as
0.10.0 before 1.0.0-rc.1, so the demo clip uses the stage.

## Changelog

| Version | Date | Level | Note |
| --- | --- | --- | --- |
| 0.1.1 | 2026-12-19 | patch | Flow layout: speakers' live feedback, one line per caller turn, spaced flow |
| 0.1.0 | 2026-12-18 | init | Initial draft |