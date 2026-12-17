# Release 0.9.0

**Released 2026-12-17.** 0.9.0 is the first step on the path to 1.0. It brings a vet clinic agent
that sorts after-hours calls, books routine visits and alerts the on-call vet, and a simulated
caller, so you can watch two AI voices hold a whole call in the studio. The [roadmap](ROADMAP.md)
shows what comes next, and the [changelog](CHANGELOG.md) has every detail.

## What's new

- **Vet clinic triage template.** Create an agent from it and you get the whole call flow:
  emergencies, bookings and questions, plus an example clinic document in Knowledge that answers
  questions about hours, prices and common poisons.
- **Urgent calls alert the vet in Slack.** When a pet is in danger, the agent posts the details to
  your on-call channel while telling the caller to come in. Without Slack set up, the caller still
  gets the right advice.
- **Routine calls book in Cal.com.** The agent looks up free times on the caller's day, offers
  them and books the one they pick. Without a Cal.com key it reads a booking request back instead.
- **Simulate a caller.** In the test console, pick a scenario and a voice, and the studio plays the
  caller, either from a script or improvising from a persona, taking turns with your agent. Both
  voices play aloud.
- **Ready-made checks.** The vet agent comes with six scenarios, three of them spoken on
  phone-quality audio, so you can run evals as soon as you create it.
- **Initial values on the canvas.** The Start step's initial values, such as the Cal.com event
  type, can now be edited in the inspector.

## Who it's for

Anyone who wants to see a complete voice agent at work before building their own, and builders
who want to test an agent by listening to a full call without speaking it themselves.

## How to upgrade

Pull the release and run `make up`. There is no database migration. To try the alert and the
booking, add two secrets in Settings, `SLACK_WEBHOOK_PATH` (the part of your Slack incoming
webhook address after `/services/`) and `CALCOM_API_KEY`, then put your Cal.com event type's
number in the vet agent's Start step.

## Known issues

- Cal.com sends free times in UTC, and the agent says them in the clinic's time zone itself.
  Check on your model that it reads them out right before relying on it.
- A booking in Cal.com needs the caller's email, which the agent asks for.
- The simulated caller waits about a second after the agent stops before it speaks, so calls have
  slightly longer pauses than a real one.

Notes for earlier releases are in [docs/releases](docs/releases).
