# ADR-0022: OAuth connections per workspace, held by the API

- **Status:** Accepted (2026-11-29)
- **Date:** 2026-11-29

## Context

Gmail, Google Calendar and Notion need OAuth sign-in rather than API keys (`spec/integrations`).
The studio is self-hosted, so there is no central OAuth app it can rely on. Tools are executed by
the API, which already holds encrypted secrets (ADR-0019) and checks outbound addresses
(spec/tools FR-14).

## Decision

Each workspace configures its own OAuth app per provider (client ID and an encrypted, write-only
client secret). The API runs the authorization-code flow (PKCE where supported, signed single-use
`state`), stores access and refresh tokens encrypted, refreshes them on demand before a call, and
never returns them. A tool may name a connection; the executor adds the provider's authorization
only for that provider's API hosts. The runtime, the browser and the LLM never see tokens. The
builder assistant can add connection-based tools by template id and is told which providers are
connected, but cannot complete a sign-in.

## Consequences

No shared app to verify or secure, and tokens stay in the one process that already guards
secrets. Each workspace has a one-time setup step in the provider's console. Adding a provider
means one registry entry and templates.

## Alternatives considered

- One OAuth app per install (env vars): simpler for a single team, but every workspace shares the
  operator's app and its consent screen.
- Tokens pasted as secrets: Google does not offer long-lived tokens for mailboxes and calendars.
- Handing tokens to the runtime: widens where tokens live for no gain.
