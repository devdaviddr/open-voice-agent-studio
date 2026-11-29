---
feature: integrations
title: "Integrations: Google (Gmail, Calendar) and Notion connections"
version: 1.0.2
status: implemented
owner: devdaviddr
created: 2026-11-29
updated: 2026-11-29
---
# Integrations — Specification

> **Stage 1 · SPECIFY.** Product FR-37 (product spec 1.2.0). Builds on `spec/tools` (webhook tools,
> secrets, gallery, Tool call node) and `spec/builder-assistant`. Architecture in ADR-0022.

## 1. Problem & context

Tools today authenticate with API keys stored as secrets. Gmail and Google Calendar have no API
keys for a person's mailbox or calendar: they need the person to sign in with OAuth and grant
access. Notion works with pasted tokens, but sign-in is easier for teams and avoids sharing a
long-lived token. Builders want an agent that checks the calendar, books a meeting, emails a
confirmation and logs the call in Notion, set up from the studio or simply by asking the
assistant.

## 2. Goals

- A workspace owner connects Google and Notion once, in Settings, through their own OAuth apps;
  no shared app and no copying tokens.
- A builder adds Gmail, Calendar and Notion tools from the gallery, tries them, and uses them in
  conversations or Tool call nodes like any tool.
- Everything is configurable from the studio **and** from the builder assistant: the assistant can
  add these tools, attach them, wire Tool call nodes, and say what still needs connecting.
- Access tokens never leave the API: not to the browser, the runtime, the LLM, logs or events.

## 3. Non-goals

- Other providers (Microsoft 365, Slack OAuth, HubSpot OAuth): later versions.
- Publishing a Google OAuth app for verification: each workspace uses its own app in Google's
  testing mode or its own verified app.
- Push from providers (Gmail watch, Calendar notifications, Notion webhooks), attachments,
  recurring events, more than one connection per provider per workspace.
- The assistant completing a sign-in: OAuth consent needs the person in their browser.

## 4. User scenarios

- As a **workspace owner**, I open **Settings → Connections**, paste my Google OAuth client ID and
  secret (the page shows the redirect URI to register), press **Connect Google**, approve in
  Google, and see "Connected as ana@clinic.com (Gmail, Calendar)".
- As a **builder**, I add **Google Calendar: find free times** and **Google Calendar: create an
  event** from the gallery, try them, attach them to my receptionist, and in the console the agent
  offers real free times and books one after the caller says yes.
- As a **builder**, I tell the assistant "after booking, email the caller a confirmation and log
  the call in our Notion calls database"; it proposes adding the Gmail and Notion tools and a Tool
  call node after the booking step, and the proposal says "Notion is not connected yet" with a
  Connect button.
- As a **workspace owner**, I press **Disconnect** on Google; tools using it fail with "Google is
  not connected" until I reconnect.

## 5. Functional requirements

### Connections
- **FR-1.** The workspace owner MUST be able to configure an OAuth app per provider (`google`,
  `notion`): client ID and client secret (secret write-only and encrypted). Settings MUST show the
  redirect URI to register with the provider.
- **FR-2.** The owner MUST be able to connect a provider through the OAuth authorization-code flow
  (with PKCE where the provider supports it, and a signed, single-use `state` bound to the user and
  workspace), see the connected account and granted scopes, and disconnect. One connection per
  provider per workspace.
- **FR-3.** The API MUST store tokens encrypted, refresh expired access tokens before a call, and
  report a revoked or failed connection as "needs reconnecting" in Settings and in tool results.
  Tokens are never returned by any endpoint.

### Tools using connections
- **FR-4.** A tool MAY name a connection (`auth: {connection: "google" | "notion"}`). The executor
  then adds the provider's authorization (and required headers, such as `Notion-Version`) at call
  time. A tool that uses a connection MUST only call that provider's API hosts
  (`*.googleapis.com` for Google, `api.notion.com` for Notion), so a token cannot be sent elsewhere.
- **FR-5.** The gallery MUST add templates that use connections:
  - Gmail: **send an email** (confirm first), **search messages** (returns sender, subject, date
    and a short snippet for the newest matches);
  - Google Calendar: **find free times** (free/busy), **create an event** (confirm first), **list
    upcoming events**;
  - Notion: **add a page to a database**, **query a database**, **append text to a page**.
  Each template names the connection and scopes it needs and has a setup checklist.
- **FR-6.** Connected tools MUST behave like other tools: Try it, mock, confirm first, Tool call
  nodes, snapshots in published versions, usage stats, and the 30-call limit.

### Configurable from the studio and from the assistant
- **FR-7.** Everything in FR-1 to FR-6 MUST be configurable in the studio: Settings → Connections,
  the gallery, the tool editor (choose a connection), agent tool attachment and Tool call nodes.
- **FR-8.** The builder assistant MUST be able to add a tool from any gallery template (including
  these), attach tools, and add and wire Tool call nodes (arguments and result mapping), through
  operations shown in its proposals. Templates are created as tools only when the proposal is
  accepted.
- **FR-9.** The assistant MUST know which providers are connected and which templates exist, and a
  proposal that uses an unconnected provider MUST say so and offer **Connect** (owner) in the
  studio. The assistant never sees client secrets or tokens.

## 6. Non-functional requirements

- **NFR-1 Security.** Tokens and client secrets are encrypted at rest with `OVAS_SECRET_KEY`;
  `state` is signed, expires in 10 minutes and is single-use; PKCE for Google. A test asserts that
  no token or client secret appears in any API response, log record, session event or LLM request.
- **NFR-2 Scopes.** Request only what the enabled templates need: Google `gmail.send`,
  `gmail.readonly`, `calendar.events`, `calendar.freebusy`; Notion's integration capabilities are
  chosen in Notion's own settings.
- **NFR-3 Stability.** Every AC has an automated test against a fake OAuth provider; no real Google
  or Notion in CI. API coverage stays at or above 80%.
- **NFR-4 Accessibility.** Settings → Connections and the proposal's Connect action meet WCAG 2.2 AA.

## 7. Data model & contracts

```ts
OAuthApp   { provider: "google" | "notion", client_id, client_secret: Secret, redirect_uri }
Connection { provider, account: string, scopes: string[],
             status: "connected" | "needs_reconnect", connected_at, last_used_at }
             // tokens stored server-side only

WebhookTool.auth: { connection: "google" | "notion" } | null      // new optional field

GET  /v1/connections                          → { apps: OAuthApp[], connections: Connection[] }
PUT  /v1/connections/apps/{provider}          { client_id, client_secret? }     (owner)
POST /v1/connections/{provider}/start         → { authorize_url }               (owner)
GET  /v1/connections/callback?code&state      → redirect to /settings?connected=<provider>
DELETE /v1/connections/{provider}                                                 (owner)

// builder assistant: one new operation (spec/builder-assistant §7)
| { op: "add_tool_from_template", template: string, name?: string, attach?: boolean }
// proposal: needs_connections: ("google" | "notion")[]
```

## 8. Acceptance criteria

- **AC-1.** (FR-1) Saving a Google OAuth app returns the client ID and `client_secret: {set: true}`,
  never the secret; members cannot change it; the redirect URI is shown.
- **AC-2.** (FR-2) Against a fake provider: start returns an authorize URL with PKCE and `state`;
  the callback with a valid code stores the connection and redirects to Settings; a reused, expired
  or foreign `state` is refused; disconnect removes it.
- **AC-3.** (FR-3) An expired access token is refreshed before a call; a refresh failure marks the
  connection `needs_reconnect` and the call fails with that message.
- **AC-4.** (FR-4) A connected tool's request carries the provider's authorization (and
  `Notion-Version` for Notion); the same tool pointed at another host is refused.
- **AC-5.** (FR-5) Each new template validates, names its connection and scopes, and, against the
  fake provider, sends the expected request.
- **AC-6.** (FR-6) A connected tool works in a console session, with mock, confirm first and in a
  published version.
- **AC-7.** (FR-7) In the studio, an owner configures the app, connects (fake provider), adds a
  Calendar template, chooses the connection in the editor and tries it.
- **AC-8.** (FR-8) With the stub LLM, "log each call in Notion" produces a proposal that adds the
  Notion template and a wired Tool call node; accepting creates the tool and the node.
- **AC-9.** (FR-9) The assistant's context lists connection status and templates without secrets;
  a proposal using an unconnected provider shows Connect.

## 9. Open questions

- None blocking. Decided by the maintainer on 2026-11-29: each workspace brings its own Google OAuth
  app; Notion uses OAuth too (pasted tokens keep working through ordinary secrets); the first
  actions are those in FR-5.

## Changelog

| Version | Date | Level | Note |
| --- | --- | --- | --- |
| 1.0.2 | 2026-11-29 | patch | Implemented: #78 (0.6.0) |
| 1.0.1 | 2026-11-29 | patch | Reconcile with what was built (plan §8 As built) |
| 1.0.0 | 2026-11-29 | major | Approved by the maintainer (2026-11-29) |
| 0.1.0 | 2026-11-29 | init | Initial draft |