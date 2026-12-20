---
feature: v1-launch
title: v1.0 launch: vet clinic demo and simulated caller
version: 1.2.1
status: approved
updated: 2026-12-20
---
# v1.0 launch: vet clinic demo and simulated caller — Task Backlog

> **Stage 3 · BREAK INTO TASKS.** Tracer-bullet tickets from `to-tickets`, grouped by release (see
> plan §Release path). T-1, T-2, T-6 and T-8 have no blockers and can start in parallel. Tags and
> GitHub releases are made on the maintainer's computer. Each T-N is one GitHub issue, a sub-issue of
> #172, with native blocking edges and a milestone per release (filed 2026-12-17).

| # | Ticket | Release | Serves | Blocked by | Labels | Issue |
| --- | --- | --- | --- | --- | --- | --- |
| T-1 | Accept pre-release versions in the version tooling | 0.9.0 | FR-19 | — | chore, ready-for-agent | #173 |
| T-2 | Create the vet clinic triage agent from a template, with its knowledge | 0.9.0 | FR-1, FR-2, FR-5, FR-6 | — | feature, ready-for-agent | #174 |
| T-3 | An urgent call pings the on-call vet in Slack | 0.9.0 | FR-3, FR-8 | T-2 | feature, ready-for-agent | #175 |
| T-4 | A routine call is booked in Cal.com | 0.9.0 | FR-4, FR-8 | T-2 | feature, ready-for-agent | #176 |
| T-5 | The vet scenarios pass on phone-quality audio | 0.9.0 | FR-7 | T-3, T-4 | feature, ready-for-agent | #177 |
| T-6 | Simulate a scripted caller in the console, both voices audible | 0.9.0 | FR-9, FR-10, FR-12–FR-15 | — | feature, ready-for-agent | #178 |
| T-7 | Let the simulated caller improvise from a persona | 0.9.0 | FR-7, FR-11 | T-2, T-6 | feature, ready-for-agent | #179 |
| T-8 | Add ROADMAP.md and RELEASE.md, linked from the README | 0.9.0 | FR-23, FR-24 | — | chore, ready-for-agent | #180 |
| T-9 | Release 0.9.0 | 0.9.0 | FR-21 | T-1 to T-8 | chore, ready-for-agent (tag: maintainer) | #181 |
| T-10 | Prove a fresh install works, in CI | 1.0.0-rc.1 | FR-16, FR-17 | T-9; starts when the maintainer begins rc.1 | chore, ready-for-agent | #182 |
| T-11 | Polish the README for v1.0 | 1.0.0-rc.1 | FR-18, FR-20 | T-9, T-10 | chore, ready-for-agent | #183 |
| T-12 | Release 1.0.0-rc.1 | 1.0.0-rc.1 | FR-21, FR-22 | T-10, T-11 | chore, ready-for-agent (tag: maintainer) | #184 |
| T-13 | Rehearse the demo on the release candidate and record the clip | 1.0.0-rc.N | FR-22 | T-12 | chore, ready-for-human | #185 |
| T-14 | Release 1.0.0 | 1.0.0 | FR-21, FR-22 | T-13 | chore, ready-for-agent (tag: maintainer) | #186 |

## Ticket drafts

### T-1: Accept pre-release versions in the version tooling

**What to build:** `scripts/version.py set 1.0.0-rc.1` writes the semver form to the web package and
the PEP 440 form to the Python packages; `check` treats them as equal and requires a matching
CHANGELOG entry and tag. Today the tooling accepts only `X.Y.Z`, so no release candidate can be cut
without this.

**Acceptance criteria**
- [ ] `set 1.0.0-rc.1` then `check --tag v1.0.0-rc.1` passes after `uv lock` (AC-11).
- [ ] A mismatched tag or a missing `## [1.0.0-rc.1]` entry fails.
- [ ] Plain `X.Y.Z` keeps working; the script's tests cover both.

**Blocked by:** None (can start immediately).

### T-2: Create the vet clinic triage agent from a template, with its knowledge

**What to build:** On the agents page a builder picks "Vet clinic triage" and gets an agent whose flow
greets the caller, sorts the call into emergency, routine booking or question, and routes to three
paths. The clinic's knowledge document (hours, prices, what counts as an emergency, location) is added
to the workspace knowledge base with it, once, and the question path answers from it. The emergency and
booking paths end politely for now; T-3 and T-4 add their tools. Prefactor first: one template
registry read by both the API and the agents page, and templates that can carry knowledge and
scenarios.

**Acceptance criteria**
- [ ] The agents page lists "Vet clinic triage" beside the dental receptionist and blank agent.
- [ ] The created agent validates and its canvas shows the triage router and three paths.
- [ ] Creating it twice adds the clinic document once.
- [ ] In a text console call, "What time do you open on Saturday?" is answered from the document (AC-4).
- [ ] Engine tests route an emergency, a booking and a question to their paths with a scripted LLM.

**Blocked by:** None (can start immediately).

### T-3: An urgent call pings the on-call vet in Slack

**What to build:** On the emergency path the agent collects the pet's name and species, what
happened and a callback number, says a wait message while it posts an alert with the gallery's Slack
tool, then tells the caller what to do now and that the vet will call back. Without the Slack secret,
the tool's error names it and the agent still finishes the call.

**Acceptance criteria**
- [ ] "My dog ate a block of dark chocolate" reaches the emergency path and calls the Slack tool (AC-2).
- [ ] Against a local test receiver, the message names the pet, the problem and the callback number.
- [ ] With `SLACK_WEBHOOK_PATH` unset, the error names it and the call continues (AC-3).
- [ ] The webhook path never appears in the spec, events or logs.

**Blocked by:** T-2.

### T-4: A routine call is booked in Cal.com

**What to build:** On the booking path the agent collects the pet, the reason and a preferred day,
offers free slots from the clinic's Cal.com calendar with the gallery's Cal.com tools, books the one
the caller accepts, and reads it back. Without `CALCOM_API_KEY`, it confirms a booking request and
says the clinic will call to confirm.

**Acceptance criteria**
- [ ] With `CALCOM_API_KEY` set, a booking call books the accepted slot (AC-9).
- [ ] Without it, the call ends with a booking request and the error names the secret.
- [ ] Engine tests cover both cases with a fake tool.

**Blocked by:** T-2.

### T-5: The vet scenarios pass on phone-quality audio

**What to build:** The template brings three voice scenarios (emergency, booking, question) with exact
or judged checks on the `phone_band` preset, and an eval run of them passes on the reference stack.

**Acceptance criteria**
- [ ] Creating the agent adds the three scenarios.
- [ ] An eval run of the three passes 3 of 3 on the reference stack (AC-5).
- [ ] The CI e2e job runs at least the question scenario in voice.

**Blocked by:** T-3, T-4.

### T-6: Simulate a scripted caller in the console, both voices audible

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

### T-7: Let the simulated caller improvise from a persona

**What to build:** A persona scenario drives the simulated caller: each line comes from a new API
endpoint that runs the existing persona caller with the workspace's LLM, given the call so far, and
the caller hangs up when the persona says it's done. The vet template adds one persona per path, led
by a panicked owner whose dog ate chocolate.

**Acceptance criteria**
- [ ] The endpoint returns the next line and a done flag; API tests use a fake LLM.
- [ ] A persona call with the chocolate persona reaches the Slack alert and ends by itself.
- [ ] The vet template adds the three personas.

**Blocked by:** T-2, T-6.

### T-8: Add ROADMAP.md and RELEASE.md, linked from the README

**What to build:** `ROADMAP.md` shows the path to 1.0 (0.9.0, the release candidates, 1.0.0) and
what comes after (phone numbers and SIP, Skills, MCP tools, handoff to a person, using an agent from
another device), each item linking its issue. `RELEASE.md` explains the current release in plain
words, with a `docs/releases/` folder for earlier ones. The README links both, and the release steps
in the product plan say to update both in every release PR.

**Acceptance criteria**
- [ ] Both files exist and the README links them (AC-13).
- [ ] Every roadmap item after 1.0 links its issue where one exists.
- [ ] The release steps name both files.

**Blocked by:** None (can start immediately).

### T-9: Release 0.9.0

**What to build:** The release PR into `develop` (version set, lock, CHANGELOG, `RELEASE.md` rewritten
for 0.9.0, roadmap updated, README status line, spec statuses), then the `Release 0.9.0` PR into
`main`. The maintainer tags `v0.9.0` and publishes the GitHub release on their computer.

**Acceptance criteria**
- [ ] CI is green on `main` and on the `v0.9.0` tag run (AC-12).
- [ ] The GitHub release notes match `RELEASE.md`.

**Blocked by:** T-1 to T-8.

### T-10: Prove a fresh install works, in CI

**What to build:** A check that clones the commit into a clean directory, runs `make up` with only
`.env.example` values, waits for every service to report healthy, creates the vet agent and runs one
text scenario. CI runs it on pull requests to `main` and on tags. Fix whatever it trips on.

**Acceptance criteria**
- [ ] The check passes in CI from a clean clone with no keys (AC-8).
- [ ] It finishes within the agreed time limit.

**Blocked by:** T-9.

### T-11: Polish the README for v1.0

**What to build:** The README opens with a one-line pitch, a placeholder for the demo clip, a
three-step quick start, what's in the box, the reference stack's measured latency (p50 958 ms,
p95 1,821 ms, first measured 2026-12-13, hardware named) and links to the roadmap and release notes.
A versioning note states what 1.0.0 keeps stable until 2.0.0. The getting-started doc walks through
the vet agent and a simulated call.

**Acceptance criteria**
- [ ] The README shows the pitch, clip placeholder, quick start, latency and links (AC-10).
- [ ] The stability promise is written down and linked (FR-20).
- [ ] The quick start matches what the fresh-install check runs.

**Blocked by:** T-9, T-10.

### T-12: Release 1.0.0-rc.1

**What to build:** Same release steps as T-9 for `1.0.0-rc.1`, with `RELEASE.md` saying it's a
release candidate and what to try. The maintainer tags `v1.0.0-rc.1` and publishes it as a
pre-release. Feature freeze starts: `develop` takes only fixes until 1.0.0.

**Acceptance criteria**
- [ ] CI is green on the `v1.0.0-rc.1` tag run and the release shows as a pre-release (AC-12).

**Blocked by:** T-10, T-11.

### T-13: Rehearse the demo on the release candidate and record the clip

**What to build:** The maintainer runs the fresh install and the full two-minute demo (build on the
canvas, the two-voice call, calendar and Slack, transcript and evals) on the rc tag, with an improvised caller (scripted as the backup) on the reference
stack's local model, files each fault
as a fix ticket, and once a clean run is possible records the clip. Each round of fixes is released
as the next rc (`1.0.0-rc.2` and on) with T-12's steps.

**Acceptance criteria**
- [ ] A clean run on the latest rc, with no open fix tickets.
- [ ] The clip is recorded.

**Blocked by:** T-12.

### T-14: Release 1.0.0

**What to build:** The last rc's code plus the version, the CHANGELOG entry, `RELEASE.md` for 1.0.0,
the roadmap marked up to date and the clip in the README. The maintainer tags `v1.0.0`, publishes the
release and posts the demo.

**Acceptance criteria**
- [ ] No code changes since the last rc apart from the version, docs and clip.
- [ ] CI is green on the `v1.0.0` tag run and the release is published (AC-12).

**Blocked by:** T-13.

## Definition of done (this version)

- [ ] Every functional requirement (FR-N) has at least one ticket.
- [ ] Every acceptance criterion (AC-N) has a verifying test.
- [ ] All tickets closed and tests passing.
- [ ] `spec.md` and `plan.md` still match what was built (else bump and reconcile).