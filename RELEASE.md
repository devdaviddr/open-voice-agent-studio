# Release 0.11.0

**Released 2026-12-20.** 0.11.0 turns a finished agent into something you can talk to. Publish it,
and the studio opens a chat view: an animated orb that listens and speaks on the left, your
conversation in the middle, and a panel on the right that shows what the conversation is about as
it happens. The [roadmap](ROADMAP.md) shows what comes next, and the [changelog](CHANGELOG.md) has
every detail.

## What's new

- **Publish and open chat.** When your agent is ready, one button publishes it and opens it in a
  chat. Published agents also have **Open chat** in the builder and on the Agents list.
- **Talk or type.** Type and press Enter, press the microphone (or hold Space in an empty box) to
  talk, or press **Call** for a real-time voice call. Replies are spoken in the agent's voice; mute
  them any time.
- **An orb that listens and speaks.** It changes colour for ready, listening, thinking and speaking,
  and swells with the real audio level of whoever is talking.
- **A panel that follows the conversation.** The details the agent has collected, the tools it
  runs, and the documents it looks up appear as cards, newest first.
- **Cards the agent chooses to show.** A new `show_card` tool lets an agent put choices, a summary,
  a list or a notice in the panel. Click a choice and it is sent as your next turn.
- **Narrow windows.** Below 1280px the orb moves into the header and the panel sits under the chat.

## Who it's for

Anyone who wants to try an agent the way a person would meet it, or show it to someone, without the
canvas and test console in the way.

## How to upgrade

Pull the release and run `make up`. There is no database migration and nothing new to set up. To
let an agent show cards, add `show_card` to its built-in tools in the spec.

## Known issues

- The builder has no switch for `show_card` yet; it is turned on in the agent's spec.
- A small local model may never call `show_card`, or call it with arguments that are rejected. The
  agent still answers normally, and the card does not appear.
- Call uses the test console's WebRTC setup: it needs the microphone permission, and there is no
  STUN or TURN server by default.

Notes for earlier releases are in [docs/releases](docs/releases).
