---
feature: integrations
title: "Integrations: Google (Gmail, Calendar) and Notion connections"
version: 1.1.3
status: implemented
owner: devdaviddr
created: 2026-11-29
updated: 2026-12-09
---
# Integrations — Implementation Plan

> **Stage 2 · PLAN.** ADR-0022 (proposed with this plan). Builds on the tools executor (spec/tools
> plan DD-1: the API executes every call) and the assistant's operations (ADR-0021).

## 1. Approach summary

Connections live in the API next to secrets. A small **provider registry** describes each provider
(authorize URL, token URL, PKCE, scopes, API hosts, extra headers, how to read the account name).
The OAuth flow runs entirely through the API; the browser only follows redirects. The tool
executor gains one step: if a tool names a connection, fetch a fresh access token (refreshing if
needed), check the URL's host is one of the provider's API hosts, and add the authorization
header. Templates are data files like the rest of the gallery. The assistant gains one operation,
`add_tool_from_template`, and sees connection status and template ids in its context.

## 2. Technology choices

| Concern | Choice | Why |
| --- | --- | --- |
| OAuth | Hand-written authorization-code + PKCE with `httpx` | Two providers, small surface; no framework |
| `state` | HMAC-signed `{workspace, user, provider, nonce, exp}` with `OVAS_INTERNAL_KEY`; nonce stored until used | Stateless check plus single use |
| Token storage | `connections` row, tokens AES-GCM encrypted like secrets | Same key handling as ADR-0019 |
| Refresh | On demand before a call, with a row lock | No background job needed |
| Tests | A fake OAuth + API provider (FastAPI) in `services/api/tests`, endpoints overridable by settings | No real Google or Notion in CI |

## 3. Architecture

```
Settings → PUT /v1/connections/apps/google → POST /v1/connections/google/start
  → browser to Google (state, PKCE) → GET /v1/connections/callback → token exchange → connections row
executor: tool.auth.connection → connections.access_token(refresh?) → host check → Authorization
assistant: context += {connections: [{provider, status}], templates: [{id, title, needs}]}
           op add_tool_from_template → proposal.drafted_tools (+ needs_connections)
```

Provider registry (`ovas_api.connections.providers`):

| | Google | Notion |
| --- | --- | --- |
| Authorize | `accounts.google.com/o/oauth2/v2/auth`, `access_type=offline`, `prompt=consent`, PKCE S256 | `api.notion.com/v1/oauth/authorize`, `owner=user` |
| Token | `oauth2.googleapis.com/token` (form) | `api.notion.com/v1/oauth/token` (Basic auth, JSON) |
| Scopes | `gmail.send gmail.readonly calendar.events calendar.freebusy openid email` | set in the Notion integration |
| API hosts | `*.googleapis.com` | `api.notion.com` |
| Extra headers | — | `Notion-Version: 2022-06-28` |
| Account | `id_token` email | `workspace_name` / owner email |

All URLs come from settings with these defaults, so tests and e2e point them at the fake provider.

## 4. Data & contracts

Tables: `oauth_apps` (workspace_id, provider, client_id, client_secret_encrypted; unique per
provider), `connections` (workspace_id, provider, account, scopes, access_token_encrypted,
refresh_token_encrypted, expires_at, status, connected_at, last_used_at; unique per provider),
`oauth_states` (nonce, workspace_id, user_id, provider, verifier_encrypted, expires_at).

`WebhookTool.auth: {connection}` in `ovas-core` (`make gen`). The assistant's `Op` union gains
`AddToolFromTemplate`; `ApplyResult.drafted_tools` carries template-based tools too, and proposals
gain `needs_connections`.

## 5. Key decisions & trade-offs

- **DD-1.** Each workspace's own OAuth apps (maintainer decision): no shared app, no verification
  burden on the project. Cost: a setup step per workspace, guided by Settings.
- **DD-2.** Host lock per provider (FR-4): a template edited to point elsewhere cannot carry the
  token out.
- **DD-3.** Refresh on demand, not by a scheduler: fewer moving parts; the row lock prevents two
  calls refreshing at once.
- **DD-4.** The assistant adds templates by id instead of writing tool JSON for these services, so
  small models do not have to get Google's request formats right.
- **DD-5.** Gmail send builds the RFC 822 message server-side from `to`, `subject`, `body` (a
  `gmail_raw` body helper in the executor), because templates cannot base64url-encode.

## 6. Risks & mitigations

- **Risk:** Google consent in testing mode expires refresh tokens after 7 days. **Mitigation:**
  `needs_reconnect` status with a clear Reconnect button; documented in the checklist.
- **Risk:** Notion pages must be shared with the integration. **Mitigation:** checklist step and a
  clear error from Notion surfaced in Try it.
- **Risk:** Parallel work by several agents. **Mitigation:** T-1 fixes the contracts first; later
  tasks touch separate areas.

## 7. Rollout & observability

Slices per `tasks.md`; each PR green on `make check` and `make e2e`. Connection status shows in
Settings; tool calls already appear in sessions and stats. Release as 0.6.0.
## 8. As built (reconciled 2026-11-29)

Built by T-1 to T-5 (#74–#77) plus review fixes. Where it differs from the sections above:

- **Settings for tests.** `OVAS_GOOGLE_API_BASE_URL` and `OVAS_NOTION_API_BASE_URL` (default
  unset) send provider API calls to a fake server while templates keep their real URLs. The host
  lock always checks the tool's own URL, never the rerouted one.
- **`GET /v1/connections`** also returns `redirect_uri` and a `providers` list (id, title, scopes,
  docs link), so Settings can show the redirect URI before any app is saved.
- **Callback errors** redirect to `/settings?connection_error=<code>&provider=<id>` with a fixed
  code (`invalid`, `used`, `foreign`, `not_owner`, `expired`, `denied`, `not_configured`,
  `refused`, `unreachable`); the studio maps codes to its own messages and never shows text from
  the link. The callback also requires the signed-in user to still be an owner.
- **Revoked tokens (FR-3).** A 401 from the provider on a token that has not expired triggers one
  refresh and one retry; if the refresh is refused (HTTP 400 or 401) the connection becomes
  `needs_reconnect`. Other refresh failures (429, 5xx, network) fail that call only and keep the
  connection.
- **Gmail search (FR-5).** Gmail's list answers ids only, so tools gain
  `response_format: "gmail_messages"`: the API fetches each match's From, Subject, Date and snippet
  (up to 10, same host and connection) and answers `{messages, count}`.
- **Notion ids.** The Notion templates read the database or page id from workspace secrets
  (`NOTION_DATABASE_ID`, `NOTION_PAGE_ID`), like the Airtable template, so they list those secrets
  as missing until set.
- **Template scopes.** `ToolTemplate.scopes` lists Google OAuth scopes, or Notion capability names
  (Notion has no OAuth scopes).
- **Assistant.** `needs_connections` is worked out on every read of a proposal rather than stored,
  so the Connect prompt disappears once the owner connects. The assistant's context has
  `connections` (one per provider, `not_connected` when there is no row), `templates` and
  `template_tools`. Its message says "needs reconnecting" for a revoked connection.
- **Studio.** After Connect from a proposal the owner lands on Settings, not back in the builder (no
  return-to parameter yet). The editor's API-host hint uses the default hosts.
- **Disconnect** forgets the tokens; it does not revoke them at the provider.
- **End to end.** The fake provider is mounted into the e2e stub server and its authorize page is
  served on the stub's host port so the browser can open it.
## 9. Obsidian (1.1.0)

The community **Local REST API** plugin (coddingtonbear/obsidian-local-rest-api) serves the vault
over HTTP(S) with a bearer API key. The connection is a key, not OAuth: no app, no refresh, no
callback. It reuses the `connections` table (`provider = "obsidian"`, the key in
`access_token_encrypted`, `account` = the base URL; no `expires_at`), so status, Disconnect, the
executor path and the assistant's context work unchanged.

| Action | Plugin endpoint |
| --- | --- |
| Test | `GET /` (reports `authenticated`) |
| Append to today's daily note | `POST /periodic/daily/` (text/markdown) |
| Create a note | `PUT /vault/{path}` after `GET` returns 404 (no overwrite) |
| Search notes | `POST /search/simple/?query=…&contextLength=120` |
| Read a note | `GET /vault/{path}` (text/markdown) |
| Update a note | `POST /vault/{path}` (append), `PATCH /vault/{path}` with `Operation: append`, `Target-Type: heading`, `Target: …` (under a heading), `PUT` (replace) |
| Delete a note | `DELETE /vault/{path}` |

- **DD-6.** The registry's Obsidian provider takes its API host from the saved base URL at call
  time; the host lock compares scheme, host and port. The private-address block (spec/tools
  FR-14) lets exactly that host through, only for tools with `auth.connection = "obsidian"`.
- **DD-7.** Note paths: a `note_path` parameter is encoded per segment (slashes kept), rejected if
  it is absolute or contains `..`, and `.md` is added when missing.
- **DD-8.** Markdown bodies: tools gain `body_format: "text"`, which sends the rendered body as
  plain text with the template's Content-Type, instead of JSON.
- **DD-9.** "Create, no overwrite" is a server-side check (`GET` first, refuse on 200), set by
  a `create_only: true` flag on the tool, so the LLM cannot overwrite a note by accident.
- **Deployment (for the maintainer's homelab, outside this repo):** enable the plugin in the
  always-on Obsidian on the mini with its non-encrypted server bound to the container network, and
  route a LAN-only hostname through Traefik (TLS at Traefik), so the studio reaches
  `https://obsidian-api.lab…` with the key.
## 10. Obsidian as built (reconciled 2026-11-29)

- **Base URL placeholder.** Obsidian templates write their URL as `{{connection.base_url}}/…`,
  filled from the saved address after arguments and variables, so neither can replace it.
- **Update a note** uses a third body format, `obsidian_update`: the tool sends
  `{mode, heading, content}` and the API turns it into the plugin's POST (append), PATCH (under a
  heading) or PUT (replace).
- **Paths.** Any `..` in a note path is refused (FR-12 taken literally), which also refuses names
  such as `Wait...md`.
- **TLS** is verified as for every tool, so the plugin's own self-signed https server is not
  accepted: put a reverse proxy with a real certificate in front, or use http to a host in
  `OVAS_TOOL_ALLOWED_HOSTS`.
- **Create** answers `status: "invalid"` when the note exists; any answer to the existence check
  other than 404 is returned and nothing is written.
- **API.** Save and Test live in `routes/obsidian.py`; `GET /v1/connections` providers gain
  `kind` (`oauth` | `key`); the OAuth-only routes answer 422 for Obsidian. Changing the saved
  address requires the key again, so a key is only sent to the address it was saved with.
- **Contracts.** `connection_auth` is async; `WebhookTool` gains `create_only`;
  `needs_connections` may include `obsidian` (spec §7 lists only Google and Notion).