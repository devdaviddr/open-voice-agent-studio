---
feature: v1-launch
title: v1.0 launch: vet clinic demo and simulated caller
version: 1.2.1
status: approved
owner: devdaviddr
created: 2026-12-17
updated: 2026-12-20
---
# v1.0 launch: vet clinic demo and simulated caller — Specification

> **Stage 1 · SPECIFY.** Drafted on 2026-12-17 from the maintainer's v1.0 call, with Matt Pocock's
> `to-spec` flow mapped onto this repo's process (`docs/agents/issue-tracker.md`). Terms in bold are
> defined in `GLOSSARY.md`. Approved by the maintainer on the 2026-12-17 call.

## 1. Problem & context

v1.0 is a browser-only studio: design, test and run a voice agent on your own hardware, with no phone
number. The studio can already do that, but a newcomer can't see it in two minutes. The only example
agent is a dental receptionist, a voice call needs a person at the microphone, and nothing shows the
studio's strongest parts (the flow, tools, knowledge and evals) working together on one realistic job.

The launch needs one demo that a person can watch end to end: an after-hours vet clinic line where an
AI pet owner calls and the vet triage agent answers, out loud, in the browser. An emergency (a dog
that ate chocolate) alerts the on-call vet in Slack; a routine call is booked in; a question is
answered from the clinic's own knowledge. Then the same three calls pass as **scenarios** on
phone-quality audio. The demo must run on a clean install with no API keys beyond the Slack webhook.

## 2. Goals

- A builder creates the **vet clinic triage** agent from a template in one click, with its knowledge
  and scenarios already in place.
- A builder starts a **simulated call**: an AI **caller** with its own voice talks to the agent live
  in the console, both sides audible, with the transcript and tool activity showing as it happens.
- The emergency path posts an alert to a Slack channel, and the booking path puts the appointment in
  a calendar, using the tool gallery's existing Slack and calendar tools.
- The three voice scenarios pass on the `phone_band` audio preset on the **reference stack**.
- A fresh clone reaches a working studio with `make up` in under 15 minutes with no keys, checked in
  CI, and the README tells the v1.0 story with measured latency.
- v1.0.0 ships through a staged, semver release path: 0.9.0 for the features, then release
  candidates (1.0.0-rc.N) that only fix, then 1.0.0, which states what it keeps stable.

## 3. Non-goals

- Phone numbers, SIP or telephony providers (after v1).
- Handoff to a person (the handoff node stays hidden).
- MCP tools (#91) and Skills (#127–#133).
- Checking a real clinic's availability rules beyond the calendar's free times.
- Tagging and publishing releases from an agent: tags and GitHub releases are made on the
  maintainer's computer.

## 4. User scenarios

1. As a newcomer, I want to create a vet clinic triage agent from a template, so that I see a
   realistic agent without designing one.
2. As a newcomer, I want the template to bring the clinic's knowledge with it, so that questions about
   hours and prices work straight away.
3. As a newcomer, I want the template to bring its scenarios, so that I can run evals at once.
4. As a builder, I want to read the agent's flow (triage, then emergency, booking or question), so
   that I understand how routing works.
5. As a builder, I want to set the on-call Slack webhook as a secret, so that the URL never sits in
   the agent spec.
6. As a builder, I want a routine booking to land in the clinic's calendar, so that the demo shows a
   real side effect.
7. As a builder, I want the emergency alert to name the pet, the problem and the callback number, so
   that the vet can act on it.
8. As a builder, I want the agent to say something while the alert is sending, so that the caller
   isn't left in silence.
9. As a builder, I want to start a simulated call from the console, so that I can hear the agent
   without speaking myself.
10. As a builder, I want the simulated caller to use a voice different from the agent's, so that a
   listener can tell them apart.
11. As a builder, I want to pick which scenario the simulated caller plays, so that I can show each
    path.
12. As a builder, I want the simulated caller to follow a scenario's scripted turns, so that a
    recording is repeatable.
13. As a builder, I want the simulated caller to improvise from a **persona**, so that the call sounds
    natural and unscripted.
14. As a builder, I want the caller to wait for the agent to finish speaking before answering, so that
    the call doesn't talk over itself.
15. As a builder, I want the caller to hang up when its goal is met, so that the call ends cleanly.
16. As a builder, I want to stop a simulated call at any moment, so that I keep control.
17. As a builder, I want the transcript, tool calls and timing to update live during a simulated
    call, exactly as in a call I make myself, so that the demo shows the real product.
18. As a builder, I want the simulated call saved as a normal **session** with its recording, so that
    I can review it afterwards.
19. As a demo recorder, I want both voices to play through my computer's speakers, so that a screen
    recording captures the whole call.
20. As a builder, I want to run the three scenarios on phone-quality audio and see them pass, so that
    I can trust the agent.
21. As a newcomer, I want `make up` on a clean clone to work in under 15 minutes with no keys, so that
    my first try succeeds.
22. As a maintainer, I want CI to prove the fresh install still works, so that a release can't break
    it.
23. As a visitor to the repo, I want the README to show what the studio does, a quick start and real
    latency numbers, so that I can judge it in a minute.

### Demo outline (agreed on the call, 2026-12-17)

About two minutes: build the vet agent on the canvas to show the design side; a live call between
the two AI voices; a routine case landing in the calendar and an urgent one pinging Slack; close on
the transcript and the evals passing. Recorded with an improvised caller (scripted as the backup) on
the reference stack's local model.

## 5. Functional requirements

### Vet clinic triage template

- **FR-1** The agents page offers a "Vet clinic triage" template alongside the dental receptionist
  and the blank agent.
- **FR-2** The template's flow greets the caller, works out whether the call is an emergency, a
  routine booking or a question, and routes to one of three paths.
- **FR-3** Emergency path: collects the pet's name and species, what happened and a callback number;
  calls the gallery's Slack post tool (incoming webhook, secret `SLACK_WEBHOOK_PATH`) with a wait
  message; tells the caller what to do now and that the vet will call back.
- **FR-4** Booking path: collects the pet, the reason and a preferred day, offers free slots from the
  clinic's Cal.com calendar, books the accepted slot with the gallery's Cal.com tools (secret
  `CALCOM_API_KEY`), reads it back and confirms. Without the key set, it confirms a booking request instead and says the clinic will call
  to confirm.
- **FR-5** Question path: answers from the workspace knowledge base and says so when it doesn't know.
- **FR-6** Creating the agent adds the clinic's knowledge (hours, prices, what counts as an emergency,
  location) to the workspace knowledge base, once; an existing copy isn't duplicated.
- **FR-7** Creating the agent adds three voice scenarios (emergency, booking, question) with exact or
  judged **checks**, set to the `phone_band` preset, and one persona scenario per path for the
  simulated caller.
- **FR-8** With the Slack or Cal.com secret missing, the tool fails with a message that
  names what to set, and the agent still finishes the call sensibly.

### Simulated call

- **FR-9** The console's voice mode has a "Simulate a caller" control that picks a scenario of the
  current agent and starts a voice call in which the studio plays the caller.
- **FR-10** The caller's lines are spoken with a Kokoro voice other than the agent's, chosen
  automatically and changeable.
- **FR-11** A scenario with **scripted turns** plays its turns in order; a persona scenario generates
  each line from the persona and the call so far, using the workspace's LLM.
- **FR-12** The caller speaks only after the agent has finished speaking, and hangs up after its last
  scripted turn, when the persona says it is done, or after a turn limit.
- **FR-13** Both the caller's and the agent's audio play in the browser; the agent hears only the
  caller's audio, through the same call path a microphone call uses.
- **FR-14** Transcript, tool activity and latency update live, and the call is stored as a normal
  session with its recording.
- **FR-15** The builder can stop a simulated call at any time; stopping ends the session.

### Fresh install and README

- **FR-16** A fresh-install check builds and starts the stack from a clean clone with no keys, waits
  for every service to report healthy, creates the vet agent and runs one text scenario.
- **FR-17** CI runs the fresh-install check on pull requests to `main` and on tags.
- **FR-18** The README is polished for v1.0: a one-line pitch, the demo clip (a placeholder until it
  is recorded), a three-step quick start, what's in the box, the reference stack's measured latency
  (p50 and p95, with the date and hardware), and links to the roadmap and the release notes.

### Release notes and roadmap

- **FR-23** `RELEASE.md` at the repo root explains the current release in plain words: what's new,
  who it's for, how to upgrade and known issues. Each release PR rewrites it and moves the previous
  one to `docs/releases/<version>.md`; the GitHub release's notes come from it. `CHANGELOG.md` stays
  the full technical record.
- **FR-24** `ROADMAP.md` at the repo root, linked from the README, shows the path to 1.0 (0.9.0, 0.10.0, 0.11.0, 0.12.0,
  the release candidates, 1.0.0) and what comes after: phone numbers and SIP, Skills (#127–#133), MCP tools
  (#91), handoff to a person and using an agent from another device (#135). Each release PR marks
  what shipped.

### Release path

- **FR-19** The version tooling accepts pre-release versions (`X.Y.Z-rc.N`): it writes the semver
  form to `package.json`, the equivalent PEP 440 form to the Python packages, treats the two as equal
  when checking, and requires a matching `## [X.Y.Z-rc.N]` CHANGELOG entry and tag.
- **FR-20** The docs state what 1.0.0 keeps stable until 2.0.0 (the agent spec format, the `/v1`
  HTTP API, configuration names, and upgrades through migrations) and what may still change.
- **FR-21** Each release follows the same steps: a release PR into `develop` that sets the version,
  locks, adds the CHANGELOG entry and updates the README status line and spec statuses; a PR from
  `develop` into `main`; CI green including the version check; then a tag and GitHub release made by
  the maintainer, marked as a pre-release for an rc.
- **FR-22** From 1.0.0-rc.1 on, `develop` only takes fixes until 1.0.0 is out; 1.0.0 is the last rc's
  code plus the version, CHANGELOG and demo clip.

## 6. Non-functional requirements

- **NFR-1** No new tool integrations: Slack and the calendar use the gallery tools that already
  exist.
- **NFR-2** The simulated call adds no second audio path into the runtime: the agent side is the
  existing voice session, unchanged.
- **NFR-3** The fresh-install check finishes in under 15 minutes on a CI runner.
  [NEEDS INPUT: warm or cold image cache?]
- **NFR-4** The webhook URL never appears in the agent spec, logs, events or the recording.

## 7. Data model & contracts

- Templates become bundles: an agent spec plus optional knowledge documents and scenarios. No schema
  change is expected; knowledge and scenarios use their existing tables.
- One new endpoint returns a persona caller's next line and whether the caller is done, given the
  scenario and the call so far (see plan).

## 8. Acceptance criteria

- **AC-1** From the agents page, "Vet clinic triage" creates an agent whose flow has the three paths,
  and the knowledge base gains the clinic document once (FR-1, FR-2, FR-6).
- **AC-2** In a text console call, "my dog ate a block of dark chocolate" reaches the emergency path,
  calls the alert tool and, with the secret set to a test receiver, delivers a message naming the
  pet, the problem and the callback number (FR-3, NFR-4).
- **AC-3** With the secret unset, the alert tool's error names the secret and the call continues
  (FR-8).
- **AC-4** "What time do you open on Saturday?" is answered from the clinic document (FR-5).
- **AC-5** An eval run of the three voice scenarios on `phone_band` passes 3 of 3 on the reference
  stack (FR-7).
- **AC-6** "Simulate a caller" with the emergency scenario produces an audible two-voice call that
  ends by itself, shows the transcript and the alert tool live, and leaves a session with a recording
  (FR-9–FR-14).
- **AC-7** Stop ends a simulated call mid-turn and the session shows as ended (FR-15).
- **AC-8** The fresh-install check passes in CI from a clean clone with no keys (FR-16, FR-17).
- **AC-9** "I'd like to book Bella in for her vaccinations next Tuesday" leads to a Cal.com booking
  at a time the caller accepted, with `CALCOM_API_KEY` set (FR-4).
- **AC-10** The README shows the pitch, the clip (or its placeholder), the quick start, the latency
  numbers and links to the roadmap and release notes (FR-18).
- **AC-11** `version.py set 1.0.0-rc.1` then `check --tag v1.0.0-rc.1` passes, and a mismatched tag
  or missing CHANGELOG entry fails (FR-19).
- **AC-12** 0.9.0, 1.0.0-rc.1 and 1.0.0 each pass CI on their tag, and rc releases show as
  pre-releases on GitHub (FR-21).
- **AC-13** `ROADMAP.md` and `RELEASE.md` exist, the README links both, and the 0.9.0 release PR
  updates both (FR-23, FR-24).

## 9. Open questions

1. Does the fresh-install check's time limit assume a warm or a cold image cache (NFR-3)?
2. Should the Sessions page label a simulated call as simulated?

Decided on the maintainer's call, 2026-12-17: Cal.com for bookings; the demo recording uses an
improvised (persona) caller with a scripted scenario as the backup; the recording runs on the
reference stack's local model; the release path is 0.9.0, then 1.0.0 release candidates, then 1.0.0.
Decided by the maintainer on 2026-12-18: 0.10.0, the demo stage (`spec/demo-stage`, #193), ships
before 1.0.0-rc.1 so the demo clip is recorded on it. The release candidates stay as planned, with
no date: the maintainer decides when rc.1 starts, and more 0.x releases may come first.
Decided by the maintainer on 2026-12-20: 0.11.0, live chat (`spec/live-chat`, #216: publish and
open a chat view), also ships before 1.0.0-rc.1.
Decided by the maintainer on 2026-12-20: 0.12.0, a simulated demo call that feels like a natural
conversation (#236), ships before 1.0.0-rc.1 too, because the demo clip is recorded on it.

## Changelog

- 0.1.0 (2026-12-17): first draft; same day, added the staged release path (0.9.0, 1.0.0-rc.N,
  1.0.0) after the maintainer's call.

| Version | Date | Level | Note |
| --- | --- | --- | --- |
| 1.2.1 | 2026-12-20 | patch | Approved by the maintainer (2026-12-20, merge of #238) |
| 1.0.0 | 2026-12-17 | major | Approved by the maintainer (David) on the 2026-12-17 call |
| 1.1.0 | 2026-12-18 | minor | Insert 0.10.0 (demo stage, spec/demo-stage) before 1.0.0-rc.1; 2026-12-20: add 0.11.0 (live chat, spec/live-chat) |
| 1.1.1 | 2026-12-20 | patch | Approved by the maintainer: 0.10.0 and 0.11.0 shipped from 1.1.0 (2026-12-20) |
| 1.2.0 | 2026-12-20 | minor | Insert 0.12.0 (a natural-feeling demo call, #236) before 1.0.0-rc.1 |