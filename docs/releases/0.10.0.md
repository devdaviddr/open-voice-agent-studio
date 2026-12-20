# Release 0.10.0

**Released 2026-12-20.** 0.10.0 adds a demo stage: open a simulated call full window and watch it
as two agents talking, either face to face or beside your agent's flow as each step fires. It is
made for showing an agent to someone, and for seeing what it does on a call without reading logs.
The [roadmap](ROADMAP.md) shows what comes next, and the [changelog](CHANGELOG.md) has every
detail.

## What's new

- **Demo stage.** Start a simulated call in the test console, then press **Demo stage**. The call
  fills the window. Esc closes it, F goes full screen, and Stop ends the call.
- **Side by side.** The caller on one side, your agent on the other, and the conversation between
  them. Each line travels from one to the other through every hop of the call (the caller's voice,
  speech-to-text, the model, text-to-speech), with how long each one took.
- **What the agent is doing.** The agent's card shows which step it is on and whether it is
  listening, thinking or speaking, the details it has collected so far, and any tool it calls with
  the result.
- **Beside the flow.** Press 2 to see the call rolling next to your agent's flow. The view glides
  to each step as it becomes active, lights the path taken and the way out it is likely to take
  next, and a ticker under the flow lists every step, branch and detail in order.
- **Live within half a second.** With the stage open, what the agent does reaches the screen
  within about 500 ms, including branches and tool calls in the middle of a turn.

## Who it's for

Anyone showing a voice agent to a client or a team, and builders who want to watch a whole call
play out against their flow.

## How to upgrade

Pull the release and run `make up`. There is no database migration and nothing new to set up.

## Known issues

- The speakers' waveforms are an animation while each side speaks, not the real audio level.
- When a step has a loop or two ways out to the same column, edge labels in the flow can sit close
  together.
- The simulated caller still waits about a second after the agent stops before it speaks.

Notes for earlier releases are in [docs/releases](docs/releases).
