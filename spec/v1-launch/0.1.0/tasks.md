---
feature: v1-launch
title: v1.0 launch: vet clinic demo and simulated caller
version: 0.1.0
status: draft
updated: 2026-12-17
---

# v1.0 launch: vet clinic demo and simulated caller — Task Backlog

> **Stage 3 · BREAK INTO TASKS.** Tracer-bullet tickets from `to-tickets`. T-1 and T-5 have no
> blockers and can start in parallel. Each T-N becomes one GitHub issue once the maintainer approves
> the breakdown; blocking edges become native issue dependencies. Issues are not filed yet.

| # | Ticket | Serves | Blocked by | Labels | Issue |
| --- | --- | --- | --- | --- | --- |
| T-1 | Create the vet clinic triage agent from a template, with its knowledge | FR-1, FR-2, FR-5, FR-6 | — | feature, ready-for-agent | draft |
| T-2 | An urgent call pings the on-call vet in Slack | FR-3, FR-8 | T-1 | feature, ready-for-agent | draft |
| T-3 | A routine call lands in the clinic calendar | FR-4, FR-8 | T-1 | feature, ready-for-agent | draft |
| T-4 | The vet scenarios pass on phone-quality audio | FR-7 | T-2, T-3 | feature, ready-for-agent | draft |
| T-5 | Simulate a scripted caller in the console, both voices audible | FR-9, FR-10, FR-12–FR-15 | — | feature, ready-for-agent | draft |
| T-6 | Let the simulated caller improvise from a persona | FR-7 (personas), FR-11 | T-1, T-5 | feature, ready-for-agent | draft |
| T-7 | Prove a fresh install works, in CI | FR-16, FR-17 | T-1 | chore, ready-for-agent | draft |
| T-8 | Rewrite the README for v1.0 | FR-18 | T-6, T-7 | chore, ready-for-agent | draft |
| T-9 | Record the demo clip and publish the release | — | T-4, T-6, T-8 | chore, ready-for-human | draft |

## Ticket drafts

### T-1: Create the vet clinic triage agent from a template, with its knowledge

**What to build:** On the agents page a builder picks "Vet clinic triage" and gets an agent whose flow
greets the caller, sorts the call into emergency, routine booking or question, and routes to three
paths. The clinic's knowledge document (hours, prices, what counts as an emergency, location) is added
to the workspace knowledge base with it, once, and the question path answers from it. The emergency and
booking paths end politely for now; T-2 and T-3 add their tools. Prefactor first: one template
registry read by both the API and the agents page, and templates that can carry knowledge and
scenarios.

**Acceptance criteria**
- [ ] The agents page lists "Vet clinic triage" beside the dental receptionist and blank agent.
- [ ] The created agent validates and its canvas shows the triage router and three paths.
- [ ] Creating it twice adds the clinic document once.
- [ ] In a text console call, "What time do you open on Saturday?" is answered from the document (AC-4).
- [ ] Engine tests route an emergency, a booking and a question to their paths with a scripted LLM.

**Blocked by:** None (can start immediately).

### T-2: An urgent call pings the on-call vet in Slack

**What to build:** On the emergency path the agent collects the pet's name and species, what
happened and a callback number, says a wait message while it posts an alert with the gallery's Slack
tool, then tells the caller what to do now and that the vet will call back. Without the Slack secret,
the tool's error names it and the agent still finishes the call.

**Acceptance criteria**
- [ ] "My dog ate a block of dark chocolate" reaches the emergency path and calls the Slack tool (AC-2).
- [ ] Against a local test receiver, the message names the pet, the problem and the callback number.
- [ ] With `SLACK_WEBHOOK_PATH` unset, the error names it and the call continues (AC-3).
- [ ] The webhook path never appears in the spec, events or logs.

**Blocked by:** T-1.

### T-3: A routine call lands in the clinic calendar

**What to build:** On the booking path the agent collects the pet, the reason and a preferred day,
offers free times from the clinic calendar, creates the event once the caller accepts one, and reads
it back. Without a calendar connected, it confirms a booking request and says the clinic will call to
confirm.

**Acceptance criteria**
- [ ] With the calendar connected, a booking call creates an event at the accepted time (AC-9).
- [ ] Without it, the call ends with a booking request and the error names what to connect.
- [ ] Engine tests cover both cases with a fake tool.

**Blocked by:** T-1.

### T-4: The vet scenarios pass on phone-quality audio

**What to build:** The template brings three voice scenarios (emergency, booking, question) with exact
or judged checks on the `phone_band` preset, and an eval run of them passes on the reference stack.

**Acceptance criteria**
- [ ] Creating the agent adds the three scenarios.
- [ ] An eval run of the three passes 3 of 3 on the reference stack (AC-5).
- [ ] The CI e2e job runs at least the question scenario in voice.

**Blocked by:** T-2, T-3.

### T-5: Simulate a scripted caller in the console, both voices audible

**What to build:** In the console's voice mode a builder picks one of the agent's scenarios and
presses "Simulate a caller". The studio speaks the scripted turns in a Kokoro voice other than the
agent's, feeds them into the call as its microphone, plays them through the speakers too, and waits
for the agent to finish each reply. Transcript, tool activity and latency update live; the call hangs
up after the last turn or a turn limit, or when the builder presses Stop, and is saved as a normal
session with its recording. Works for any agent with a scripted scenario, so it can start before the
vet agent exists.

**Acceptance criteria**
- [ ] Both voices are audible and different; the agent hears only the caller (AC-6).
- [ ] The caller never speaks over the agent; tests drive this with fake speaking events.
- [ ] Stop ends the call mid-turn and the session shows as ended (AC-7).
- [ ] The session has a recording with both sides.

**Blocked by:** None (can start immediately).

### T-6: Let the simulated caller improvise from a persona

**What to build:** A persona scenario drives the simulated caller: each line comes from a new API
endpoint that runs the existing persona caller with the workspace's LLM, given the call so far, and
the caller hangs up when the persona says it's done. The vet template adds one persona per path, led
by a panicked owner whose dog ate chocolate.

**Acceptance criteria**
- [ ] The endpoint returns the next line and a done flag; API tests use a fake LLM.
- [ ] A persona call with the chocolate persona reaches the Slack alert and ends by itself.
- [ ] The vet template adds the three personas.

**Blocked by:** T-1, T-5.

### T-7: Prove a fresh install works, in CI

**What to build:** A check that clones the commit into a clean directory, runs `make up` with only
`.env.example` values, waits for every service to report healthy, creates the vet agent and runs one
text scenario. CI runs it on pull requests to `main` and on tags. Fix whatever it trips on.

**Acceptance criteria**
- [ ] The check passes in CI from a clean clone with no keys (AC-8).
- [ ] It finishes within the agreed time limit.

**Blocked by:** T-1.

### T-8: Rewrite the README for v1.0

**What to build:** The README opens with a one-line pitch, a placeholder for the demo clip, a
three-step quick start, what's in the box and the reference stack's measured latency (p50 958 ms,
p95 1,821 ms, first measured 2026-12-13, hardware named). The getting-started doc walks through the
vet agent and a simulated call.

**Acceptance criteria**
- [ ] The README shows the pitch, clip placeholder, quick start and latency numbers (AC-10).
- [ ] The quick start matches what the fresh-install check runs.

**Blocked by:** T-6, T-7.

### T-9: Record the demo clip and publish the release

**What to build:** The maintainer records the two-minute demo (build on the canvas, the two-voice
call, calendar and Slack, transcript and evals), adds the clip to the README, tags and publishes the
release, and posts on LinkedIn.

**Acceptance criteria**
- [ ] The clip is in the README and the release is published.

**Blocked by:** T-4, T-6, T-8.

## Definition of done (this version)

- [ ] Every functional requirement (FR-N) has at least one ticket.
- [ ] Every acceptance criterion (AC-N) has a verifying test.
- [ ] All tickets closed and tests passing.
- [ ] `spec.md` and `plan.md` still match what was built (else bump and reconcile).
