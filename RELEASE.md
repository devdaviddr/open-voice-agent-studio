# Release 0.8.1

**Released 2026-12-17.** The 0.8 line lets you check an agent against saved scenarios before you
publish it, and keeps conversations on track when a small local model gives an odd answer. 0.8.1
adds one fix on top of 0.8.0. The [roadmap](ROADMAP.md) shows what comes next, and the
[changelog](CHANGELOG.md) has every detail.

## What's new

- **Scenario evals.** Save the calls an agent should handle as scenarios, then run them against
  the draft or any published version. Each run repeats every scenario a few times and gives a pass
  rate, so you can see whether a change made things better or worse before you publish.
- **Synthetic callers.** A scenario can be scripted line by line or played by a persona that your
  workspace LLM improvises. Voice scenarios are spoken in a second voice and sent through the real
  voice pipeline, with clean, noisy, phone-quality and hesitant audio.
- **Save a test call as a scenario.** Finish a conversation in the test console and keep it, with
  its outcome and collected details as the checks.
- **Steadier small models.** When the model returns something unusable, the agent tries once more
  and then falls back safely instead of derailing the call.
- **Setup check.** Settings has a one-click check of your LLM, Whisper and Kokoro, with the time
  each stage takes and plain-word fixes when something is wrong.
- **0.8.1 fix.** The speech services reported version 0.1.0 on their health checks. Every package
  now shares one version, and CI fails if they ever drift apart.

## Who it's for

Anyone building voice agents on local models who wants to test changes before callers hear them.

## How to upgrade

Pull the release and run `make up`. The API applies the database migration (0013, which adds the
tables for scenarios and eval runs) when it starts. Nothing in your agents needs to change.

## Known issues

- Judged checks, where the LLM scores a transcript against plain-language criteria, show their
  reasoning but never decide pass or fail on their own.

Notes for earlier releases are in [docs/releases](docs/releases).
