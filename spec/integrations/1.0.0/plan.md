---
feature: integrations
title: "Integrations: Google (Gmail, Calendar) and Notion connections"
version: 1.0.0
status: approved
owner: devdaviddr
created: 2026-11-29
updated: 2026-11-29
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