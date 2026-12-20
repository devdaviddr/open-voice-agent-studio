---
feature: natural-call
title: A natural-feeling demo call
version: 1.0.0
status: approved
owner: devdaviddr
created: 2026-12-20
updated: 2026-12-20
---
# A natural-feeling demo call — Specification

> **Stage 1 · SPECIFY.** Drafted on 2026-12-20 from the maintainer's brief ("the caller agent and
> the actual agent in demo mode need to be as realistic as possible… almost like the agent is really
> listening") and from stored session events of simulated calls on the reference stack. Capability
> issue #236, milestone v0.12.0, tickets #242–#248. Ships as **0.12.0**, before 1.0.0-rc.1 (`spec/v1-launch` 1.2.1),
> because the 1.0 demo clip is recorded on this call. Terms in bold are defined in `GLOSSARY.md`.

## 1. Problem & context

The 1.0 demo is a **simulated call**: the studio plays a pet owner (a persona caller) and the vet
triage agent answers, both out loud. After the 0.11.0 fixes (#235) the caller no longer talks over
the agent, keeps its lines short and says goodbye properly, and a call no longer cuts off the
agent's last words. It still does not feel like two people talking. Measured on the reference stack
(Strata `q2_0` with thinking off, Whisper `small` on CPU, Kokoro), 2026-12-20:

- **The agent answers half a line.** One caller line with two sentences ("It's 0491-571-156. Please,
  is she going to be okay?") reaches the engine as two `user_message` events. When the caller keeps
  talking, the runtime cancels the engine turn already running for the first piece and then gives
  the engine only the newest piece (read from `pipeline/bridge.py`; T-1 confirms it in a test). By then the first piece may already have fired an edge, run an
  extract or started a tool, so the agent can skip a step or answer something it never heard in
  full. One call jumped from the alert straight to the goodbye this way (fixed narrowly in #235).
- **The first reply is slow.** From the caller's last word to the agent's first audio, over two
  calls (`turn_latency.e2e_ms`, replies that needed the model, the End step's fixed goodbye left
  out): 4.2, 2.3, 2.3, 3.3 and 3.4 s, median 3.3 s; turn 1 is the slowest. Most of it is model calls in a row before the reply starts: the step's
  exit judgement (one structured call), then any extracts, then the reply itself.
- **The greeting is long.** The vet template's first message is 26 words, about 10 s spoken, before
  the caller can say anything.
- **A sleeping model host looks like a bug.** When the LLM host is asleep the persona caller fails
  with "The workspace LLM did not give the caller's next line (connection)", which does not say what
  to do.

## 2. Goals

- The agent answers the caller's whole line, never a piece of it.
- The agent starts speaking sooner after the caller stops: no model call waits on another when it
  doesn't have to.
- The demo opens briskly, and a failure to reach the model says plainly what is wrong.
- Every change is visible in the numbers the studio already stores (`turn_latency`, session events).

## 3. Non-goals

- New voices, voice cloning, or changing Kokoro's pacing. Kokoro stays as it is.
- Overlapping speech, backchannels ("mm-hm") or the agent interrupting the caller on purpose.
- Waking a sleeping LLM host from the studio (Wake-on-LAN is the host's business).
- Phone-number accuracy in Whisper (tracked separately; see §9).
- The builder switch for `show_card` (not part of the demo call; its own issue).
- Changes to text sessions' behaviour beyond what the shared engine change implies (FR-4 applies to
  both, and must leave text replies identical).

## 4. User scenarios

1. **Whole line.** The persona caller says "It's 0491-571-156. Please, is she going to be okay?" with
   a short pause after the number. The agent hears one line and answers both halves in one reply.
2. **Keeps talking.** The caller pauses long enough that the agent starts thinking, then goes on.
   The agent drops what it had started (nothing was spoken yet) and answers the whole line.
3. **Snappier reply.** In a step with an exit condition, the agent's reply is ready by the time the
   exit judgement says "stay", instead of starting only then.
4. **Brisk opening.** A new agent from the vet template greets in one short sentence.
5. **Host asleep.** The persona caller cannot reach the model host and the console says the model
   endpoint is unreachable, names Settings → LLM, and suggests checking the host is awake.

## 5. Functional requirements

### Hearing the whole line

- **FR-1** When the caller starts speaking again before any of the agent's reply has been spoken,
  the reply in progress is abandoned and the caller's speech since the agent last spoke is handed to
  the engine as **one** user turn (the pieces joined with a space, in order).
- **FR-2** An abandoned turn leaves no trace in the conversation's state: the current step,
  variables and history go back to how they were before it. Events already emitted for it are
  followed by a `turn_abandoned` event so the timeline shows why they did not count. A turn that has
  already started a tool cannot be taken back (the tool may have acted, such as sending the alert):
  it is not abandoned, and the caller's further speech is a new turn, as in FR-3.
- **FR-3** Once any of the agent's reply has been spoken, FR-1 does not apply: the caller's new
  speech is a new turn, as today (barge-in rules unchanged).

### Answering sooner

- **FR-4** In an Agent step with LLM-judged exits, the exit judgement and the reply run at the same
  time. The reply is held back (not spoken, not stored) until the judgement is in: if an exit fires
  the held reply is discarded; if not, it is released at once and the rest streams as usual.
- **FR-5** `turn_latency` gains `pre_reply_ms`: the time from the caller's turn reaching the engine to
  the reply's first token, so the cost of structured calls before a reply is visible per turn. The
  console's latency line shows it when present.
- **FR-6** Usage counts a discarded reply (FR-4) as one `reply` call with a `discarded` tally in
  `usage.llm_by_call`, so the extra model calls are visible.

### Opening and failure

- **FR-7** The vet clinic template's first message is one sentence of at most 15 words. Agents
  already created from the template are not changed.
- **FR-8** When the persona caller's model call fails with `connection` or `timeout`, the console's
  message says the LLM endpoint could not be reached, points at Settings → LLM, and suggests checking
  that the model host is running and awake. No endpoint URL, key or reply body is shown (CLAUDE.md
  rule 5).

## 6. Non-functional requirements

- **NFR-1** On the reference stack, over three persona calls of the vet scenario, the median time
  from the caller's last word to the agent's first audio is at most 2.5 s (it was 3.3 s, §1),
  measured from stored `turn_latency` events of replies that needed the model.
- **NFR-2** FR-4 adds no more than one discarded reply call per turn, and none in steps without
  LLM-judged exits.
- **NFR-3** Text sessions give the same replies and the same events as before for the same model
  output (FR-4 changes timing, not content).

## 7. Data model & contracts

- New session event `turn_abandoned {reason: "caller_continued"}` (FR-2). Stored like other events;
  the console renders it as a muted line.
- `turn_latency` gains an optional `pre_reply_ms: float` (FR-5). Older events without it still render.
- `usage.llm_by_call.reply.discarded: int` (FR-6), absent until the first discard.
- No schema (`ovas_core.spec`) change; no migration.

## 8. Acceptance criteria

- **AC-1** (FR-1, FR-3) Runtime test with a fake speech-to-text: two speech pieces 600 ms apart with
  no agent audio between them produce one engine `user_message` with both texts joined; the same two
  pieces with agent audio between them produce two.
- **AC-2** (FR-2) Engine test: a turn cancelled after it fired an edge and set a variable leaves the
  session's current step, variables and history as they were before it, and a `turn_abandoned`
  event is emitted; a turn cancelled after a tool started is kept, and no `turn_abandoned` follows.
- **AC-3** (FR-4, NFR-3) Engine test with a fake model whose judgement takes 300 ms and whose reply's
  first token takes 300 ms: the first token reaches the caller in about 300 ms, not 600 ms; when the
  judgement fires an exit, no reply text is emitted or stored; the reply text is identical to the
  sequential path's.
- **AC-4** (FR-5, FR-6) Voice test: `turn_latency` carries `pre_reply_ms`; a discarded reply shows up
  in `usage.llm_by_call.reply.discarded`.
- **AC-5** (FR-7) Template test: the vet template's first message has at most 15 words.
- **AC-6** (FR-8) API test: a persona-caller request whose model endpoint refuses the connection
  returns a 502 whose message names Settings → LLM and the host being awake, and contains no URL or key.
- **AC-7** (NFR-1) Maintainer rehearsal (ready-for-human): three persona calls of the vet scenario on
  the reference stack; the median `turn_latency.e2e_ms` of replies that needed the model is at most
  2500 ms, no reply answers only part
  of a caller line, and the maintainer judges the calls natural enough to record.

## 9. Open questions

1. Whisper hears "570" as "571" in some calls, with `base` and `small`. Is it Kokoro reading digits
   too fast, or Whisper? Investigate outside this spec; fix in 0.12.x if it is ours.
2. Should FR-4 also overlap extracts with the reply where an extract's result cannot change the next
   step? Left out of 0.1.0: it needs a dependency rule the builder can see.

## Changelog

| Version | Date | Level | Note |
| --- | --- | --- | --- |
| 1.0.0 | 2026-12-20 | major | Approved by the maintainer (2026-12-20, merge of #241); tickets #242-#248 |
| 0.1.0 | 2026-12-20 | init | First draft from the maintainer's brief and stored call events (#236) |