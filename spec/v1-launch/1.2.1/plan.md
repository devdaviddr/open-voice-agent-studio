---
feature: v1-launch
title: v1.0 launch: vet clinic demo and simulated caller
version: 1.2.1
status: approved
updated: 2026-12-20
---
# v1.0 launch: vet clinic demo and simulated caller — Implementation Plan

> **Stage 2 · PLAN.** The *how* for `spec.md` at this version. These are `to-spec`'s implementation
> and testing decisions; open choices are marked `[NEEDS INPUT]`.

## 1. Approach

The key bet is that the simulated caller lives in the browser, not the runtime. The console's voice
call already takes its microphone through an injectable seam; a simulated call hands it a synthetic
stream instead. Each caller line is synthesised by the existing text-to-speech proxy in a second
Kokoro voice, played into that stream and through the speakers at the same moment. The agent side is
the ordinary voice session, so transcript, tool activity, latency and recording all work unchanged
(NFR-2), and a screen recording hears both voices (user scenario 18).

The rejected alternative was a runtime-side caller that streams a mixed call to a listening browser.
It reuses the voice eval player more directly, but adds a second audio path out of the runtime and a
new listener protocol, and the console would show a call it didn't make.

## 2. Decisions

### Templates become bundles (FR-1, FR-6, FR-7)

- A template returns an agent spec plus optional knowledge documents (name and text) and scenarios
  (the existing scenario shape). Agent creation applies the bundle in one transaction.
- Knowledge is workspace-wide, so the clinic document is added only if no source with the same name
  and checksum exists (FR-6).
- The template list moves to one place that both the API's create schema and the agents page read,
  so adding a template no longer means editing two hard-coded lists.

### Vet clinic triage agent (FR-2–FR-5, FR-8)

- Flow: start → greet and triage (agent step) → router on the extracted call type → three paths:
  emergency (extract → tool call → agent step → end), booking (extract → confirm → end), question
  (agent step with knowledge search → end). Only node types the engine supports; no handoff.
- On-call alert: the gallery's `slack_post_message` tool (secret `SLACK_WEBHOOK_PATH`), message
  built from the extracted fields, with a wait message.
- Booking: the gallery's `calcom_find_slots` and `calcom_book_slot` (secret `CALCOM_API_KEY`),
  decided on the call because it needs only an API key on a self-hosted install.
- Missing secret or connection: the tool result carries an error naming it; each path's prompt covers
  a failed tool (FR-8).
- Clinic facts are invented and marked as an example in the knowledge document.

### Simulated call (FR-9–FR-15)

- Web: a simulated-caller module that, given a scenario, owns a WebAudio graph: caller clips go to a
  `MediaStreamAudioDestinationNode` (fed to the voice call as its microphone) and to the speakers.
  The voice call's existing `getUserMedia` dependency is the seam; nothing in the WebRTC client
  changes beyond accepting a supplied stream.
- Turn-taking uses the existing speaking events: speak only after `speaking_stopped` follows the
  agent's turn, with a short pause, and a turn limit (default 12) as a backstop (FR-12).
- Caller voice: the first Kokoro voice from the voices list that isn't the agent's, changeable in
  the control (FR-10).
- Scripted turns come from the scenario. Persona lines come from a new API endpoint that runs the
  existing `next_caller_line` with the workspace's LLM and returns `{say, done}`; the browser sends
  the call so far from its own transcript (FR-11).
- The session is an ordinary voice session; a `simulated: true` flag in its start metadata lets the
  Sessions page label it (spec open question 2).

### Fresh install (FR-16, FR-17)

- A script that clones the current commit into a temp directory, runs `make up` with an empty `.env`
  copied from `.env.example`, polls the API's health until every service is up, creates the vet agent
  through the API and runs one text scenario. CI job on PRs to `main` and on `v*` tags.

### README, release notes and roadmap (FR-18, FR-23, FR-24)

- README order: one-line pitch, demo clip (placeholder until recorded), three-step quick start, what's
  in the box, measured latency from #138 (p50 958 ms, p95 1,821 ms, first measured 2026-12-13, with
  the hardware named), links to `ROADMAP.md`, `RELEASE.md`, the docs and contributing.
- `RELEASE.md` is for people: what's new and why it matters, upgrading, known issues. `CHANGELOG.md`
  stays the Keep a Changelog record. The GitHub release is created from `RELEASE.md`.
- `ROADMAP.md` has three parts: now (the path to 1.0), next (after 1.0) and later, each item linking
  its issue where one exists.

### Release path (FR-19–FR-22)

| Release | What ships | Tickets | Who tags |
| --- | --- | --- | --- |
| 0.9.0 | Pre-release support in the version tooling, vet clinic template, Slack alert, calendar booking, vet evals, simulated caller (scripted and persona), `ROADMAP.md` and `RELEASE.md` | T-1 to T-9 | Maintainer |
| 0.9.x | Fixes found while building 1.0, if any | as needed | Maintainer |
| 0.10.0 | The demo stage: a simulated call side by side or beside the live flow (`spec/demo-stage`, #193) | demo-stage T-1 to T-9 | Maintainer |
| 0.11.0 | Live chat: publish and open a chat view with an animated orb and a panel that reacts to the conversation (`spec/live-chat`, #216) | live-chat T-1 to T-8 | Maintainer |
| 0.12.0 | A simulated demo call that feels like a real conversation: turn-taking, reply latency, voice pacing (#236; its own spec first) | from that spec | Maintainer |
| 1.0.0-rc.1 | Fresh-install check in CI, polished README, stability promise; feature freeze starts | T-10 to T-12 | Maintainer, pre-release |
| 1.0.0-rc.N | Only fixes from the fresh install and the demo rehearsal | T-13, fixes | Maintainer, pre-release |
| 1.0.0 | Last rc's code, plus version, CHANGELOG, release notes and the demo clip | T-14 | Maintainer |

- 0.9.0 is a minor: new features, nothing that worked breaks. Fixes after it are 0.9.x patches.
- 0.10.0, 0.11.0 and 0.12.0 are minors too, with the same release steps. Shipping them doesn't start the release
  candidates: T-10 to T-12 wait until the maintainer decides to begin rc.1.
- Pre-release form: semver `1.0.0-rc.1` in `package.json`, CHANGELOG and the tag; PEP 440
  `1.0.0rc1` in the Python packages, which is what `uv` writes to the lock file. The version check
  compares them after normalising. Today the tooling accepts only `X.Y.Z`, so T-1 has to land before
  any rc.
- Release steps an agent does: a `chore(release): X` PR into `develop` that runs
  `python3 scripts/version.py set X`, `uv lock`, adds the CHANGELOG entry, rewrites `RELEASE.md`
  (moving the old one to `docs/releases/`), marks shipped items in `ROADMAP.md`, and updates the
  README status line and spec statuses; then the `Release X` PR from `develop` into `main` (merge commit). CI runs
  `make check`, which includes the version check.
- Release steps on the maintainer's computer (an agent session here can't create tags or releases):
  `git tag -a vX -m "X"` on `main` and `git push origin vX`; wait for CI's tag run, whose version check
  compares the tag; then `gh release create vX --notes-file <notes>`, adding `--prerelease` for an rc.
- Rehearsal: run the fresh install and the full demo on the rc tag; every fault becomes a fix PR into
  `develop` and, if any landed, the next rc.
- 1.0.0 also promises stability (FR-20): breaking the agent spec format, the `/v1` API or a
  configuration name after 1.0.0 needs 2.0.0; stored agents keep loading through migrations.

## 3. Testing decisions

- Test external behaviour only, through the highest seam available.
- Template bundle: API tests that create an agent from the vet template and assert the spec
  validates, the knowledge source exists once after two creations, and the scenarios exist. Prior art:
  the existing agent-create and scenario route tests.
- Vet flow: core engine text-session tests with a scripted fake LLM (prior art:
  `test_reliability_t2.py` driving `receptionist()`), one per path, plus the alert tool against a
  local test receiver and with the secret unset.
- Simulated caller: web unit tests against the voice client's injected peer and media dependencies
  (prior art: `voice.test.ts`), with fake speaking events driving turn-taking, stop and the turn
  limit. Persona endpoint: API test with a fake LLM (prior art: eval runner tests).
- Voice scenarios: the existing voice eval path in CI's e2e job, `phone_band` preset.
- Fresh install: the CI job is the test.
- Version tooling: extend the version script's tests (set, check, tag and CHANGELOG cases) with
  pre-release versions.

## 4. Risks

- Small local models may route the triage call wrongly on noisy audio; scenario checks catch it, and
  the prompts may need tuning on the reference hardware.
- Browser autoplay rules can block caller audio until the page has had a click; starting from the
  button press covers it.
- Persona lines add LLM latency between turns; scripted mode is the fallback for the recording.

## Changelog

- 0.1.0 (2026-12-17): first draft.