# Roadmap

Where Open Voice Agent Studio is heading. Each release PR marks what shipped. The full technical
record of each release is in the [changelog](CHANGELOG.md), and the current release is explained in
[RELEASE.md](RELEASE.md).

## Path to 1.0

The goal for 1.0 is a studio you can install from a clean clone, build a real agent in, and watch
handle a whole call: two AI voices, one playing the caller and one the agent, with the booking and
the urgent alert happening for real. The plan is in [`spec/v1-launch`](spec/v1-launch/1.1.0/spec.md)
and the work is tracked under [#172](https://github.com/devdaviddr/open-voice-agent-studio/issues/172).

| Release | What it brings | Status |
| --- | --- | --- |
| 0.8.1 | Scenario evals with synthetic callers, engine reliability on small local models, one version across every package | Released |
| 0.9.0 | A vet clinic triage template with its knowledge, a Slack alert for urgent cases, Cal.com booking for routine ones, vet scenarios on phone-quality audio, and a simulated caller (scripted or improvised) for two-voice test calls ([#181](https://github.com/devdaviddr/open-voice-agent-studio/issues/181)) | Released |
| 0.9.x | Fixes found on the way to 1.0, if any | As needed |
| 0.10.0 | A demo stage: watch a simulated call full window, the caller and the agent side by side with the conversation between them, or the call rolling beside the agent's flow as each step fires ([#193](https://github.com/devdaviddr/open-voice-agent-studio/issues/193)) | Released |
| 0.11.0 | Live chat: when an agent is ready, publish it and talk to it in a chat view, with an animated orb that listens and speaks, and a panel that shows what the conversation is about (details collected, tool results, choices to click) as it happens ([#216](https://github.com/devdaviddr/open-voice-agent-studio/issues/216)) | Released |
| 0.12.0 | A simulated demo call that feels like a real conversation: the agent hears the caller's whole line before answering, replies sooner, and both voices are paced naturally ([#236](https://github.com/devdaviddr/open-voice-agent-studio/issues/236)) | Planned |
| 1.0.0-rc.1 | A fresh-install check in CI, a polished README and the stability promise. Feature freeze starts ([#184](https://github.com/devdaviddr/open-voice-agent-studio/issues/184)) | Planned |
| 1.0.0-rc.N | Only fixes from the fresh install and the demo rehearsal ([#185](https://github.com/devdaviddr/open-voice-agent-studio/issues/185)) | Planned |
| 1.0.0 | The last release candidate's code, the release notes and the demo clip ([#186](https://github.com/devdaviddr/open-voice-agent-studio/issues/186)) | Planned |

From 1.0.0, the agent spec format, the `/v1` HTTP API and configuration names stay stable until
2.0.0, and stored agents keep loading through migrations.

## After 1.0

Not scheduled yet, roughly in order of interest. Where an issue exists it's linked.

- **Skills**: reusable instructions and tools that agents share, kept in a library
  ([#127](https://github.com/devdaviddr/open-voice-agent-studio/issues/127) to
  [#133](https://github.com/devdaviddr/open-voice-agent-studio/issues/133)).
- **MCP tools**: connect MCP servers and use their tools in agents
  ([#91](https://github.com/devdaviddr/open-voice-agent-studio/issues/91)).
- **Another device**: talk to an agent from a phone or laptop on the same network
  ([#135](https://github.com/devdaviddr/open-voice-agent-studio/issues/135)).
- **Phone numbers and SIP**: callers reach an agent over the phone network. No issue yet.
- **Handoff to a person**: pass a live call to a human with its context. No issue yet.

Ideas and requests are welcome as [issues](https://github.com/devdaviddr/open-voice-agent-studio/issues).
