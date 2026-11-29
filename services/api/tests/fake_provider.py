"""A fake OAuth + API provider standing in for Google and Notion (spec/integrations NFR-3).

Never calls a real service. One FastAPI app answers, on the same paths as the real services:

- Google OAuth: `GET /o/oauth2/v2/auth` (auto-approves: 302 to `redirect_uri?code=…&state=…`),
  `POST /token` (form; `authorization_code` with PKCE S256 check, and `refresh_token`),
  `GET /v1/userinfo`. The token answer carries an unsigned `id_token` whose payload has `email`.
- Notion OAuth: `GET /v1/oauth/authorize` (auto-approves), `POST /v1/oauth/token` (HTTP Basic
  client auth, JSON body; `authorization_code` and `refresh_token`). The answer carries
  `workspace_name` and `owner.user.person.email`.
- Gmail: `POST /gmail/v1/users/me/messages/send`, `GET /gmail/v1/users/me/messages`,
  `GET /gmail/v1/users/me/messages/{id}`.
- Calendar: `POST /calendar/v3/freeBusy`, `GET|POST /calendar/v3/calendars/{id}/events`.
- Notion API: `POST /v1/pages`, `POST /v1/databases/{id}/query`,
  `PATCH /v1/blocks/{id}/children`. These answer 400 without a `Notion-Version` header.
- Obsidian's Local REST API plugin (integrations NFR-5): `GET /` (status; says whether the bearer
  key is `authenticated`, answers without one too), `GET|PUT|POST|PATCH|DELETE /vault/{path}`
  (read, create/replace, append, append under a heading with `Operation: append`,
  `Target-Type: heading`, `Target: <url-encoded heading>`, delete), `POST /periodic/daily/`
  (append to `state.daily_note`) and `POST /search/simple/?query=…&contextLength=…`. The vault
  is `state.notes` (path -> Markdown). Everything but `GET /` answers 401 unless
  `Authorization: Bearer <state.obsidian_api_key>`. Requests are recorded in `state.requests`
  too, with `raw_path` as sent (percent-encoded).

API endpoints answer 401 unless `Authorization: Bearer <a live access token it issued>`. Every
request to them is recorded in `state.requests` (method, path, query, headers, body) so tests can
assert what the executor sent.

In API tests, use the `fake_provider` fixture (conftest.py): it starts the app on a free port in a
thread, points the OAuth endpoint settings (`OVAS_GOOGLE_*_URL`, `OVAS_NOTION_*_URL`) at it, sets
`OVAS_GOOGLE_API_BASE_URL` / `OVAS_NOTION_API_BASE_URL` to it (API hosts stay the real ones, so
tools keep real `https://www.googleapis.com/...` URLs and `Provider.route()` sends them here),
allows 127.0.0.1 for tools, and yields a `FakeProviderServer`:

    async def test_x(owner, fake_provider):
        fake_provider.state.fail_refresh = True
        ...  # a tool with url "https://www.googleapis.com/calendar/v3/freeBusy"
        assert fake_provider.state.requests[-1].path == "/calendar/v3/freeBusy"
        assert fake_provider.state.requests[-1].headers["authorization"].startswith("Bearer ")

To connect without driving the OAuth routes, `fake_provider.state.issue("google")` returns a live
(access, refresh) pair to store in a Connection row. `fake_provider.rebase(url)` gives the fake's
own URL for a real one, for calling it directly.

Outside pytest (e2e): `uv run uvicorn --app-dir services/api/tests fake_provider:app --port 8300`
and set the OVAS_GOOGLE_* / OVAS_NOTION_* endpoint URLs and *_API_BASE_URL to that server (and
127.0.0.1 in OVAS_TOOL_ALLOWED_HOSTS). `GET /health` is for health checks; `POST /_control` with a
JSON body of FakeState knobs (e.g. `{"fail_refresh": true}`, or `{"expire_access_tokens": true}`,
`{"revoke": true}`), `GET /_requests` (recorded API calls) and `POST /_reset` work from outside the
process.
"""

import base64
import hashlib
import json
import re
import secrets
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, fields
from typing import Any
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

EMAIL = "ana@clinic.example"
NOTION_WORKSPACE = "Clinic HQ"
OBSIDIAN_KEY = "fake-obsidian-api-key"
DAILY_NOTE = "Daily/2026-11-29.md"


@dataclass
class RecordedRequest:
    method: str
    path: str
    query: dict[str, str]
    headers: dict[str, str]  # lower-case names
    body: str
    raw_path: str = ""  # as sent, still percent-encoded (Obsidian note paths, plan DD-7)

    def json(self) -> Any:
        return json.loads(self.body) if self.body else None


@dataclass
class Grant:
    provider: str
    client_id: str
    redirect_uri: str
    challenge: str | None
    scope: str


@dataclass
class FakeState:
    """What the fake remembers and how it behaves. Tests change the knobs directly."""

    email: str = EMAIL
    access_token_ttl: int = 3600  # seconds, returned as expires_in
    fail_refresh: bool = False  # refresh_token grant answers 400 invalid_grant
    deny: bool = False  # authorize redirects back with error=access_denied
    # Expected client credentials; None accepts any client.
    client_id: str | None = None
    client_secret: str | None = None
    codes: dict[str, Grant] = field(default_factory=dict)
    access_tokens: dict[str, float] = field(default_factory=dict)  # token -> expires (epoch)
    refresh_tokens: dict[str, str] = field(default_factory=dict)  # token -> provider
    requests: list[RecordedRequest] = field(default_factory=list)  # API calls only
    token_requests: list[RecordedRequest] = field(default_factory=list)  # token endpoint calls
    # Obsidian Local REST API plugin: the key it accepts, the vault (path -> Markdown) and the
    # path of today's daily note.
    obsidian_api_key: str = OBSIDIAN_KEY
    notes: dict[str, str] = field(default_factory=dict)
    daily_note: str = DAILY_NOTE

    def expire_access_tokens(self) -> None:
        """Make every issued access token stale, as if its expiry had passed."""
        self.access_tokens = {t: 0.0 for t in self.access_tokens}

    def revoke(self) -> None:
        """Forget every token: API calls get 401 and refreshes fail."""
        self.access_tokens.clear()
        self.refresh_tokens.clear()

    def issue(self, provider: str) -> tuple[str, str]:
        access = f"fake-access-{secrets.token_hex(8)}"
        refresh = f"fake-refresh-{secrets.token_hex(8)}"
        self.access_tokens[access] = time.time() + self.access_token_ttl
        self.refresh_tokens[refresh] = provider
        return access, refresh

    def live(self, token: str) -> bool:
        return self.access_tokens.get(token, 0.0) > time.time()


KNOBS = {
    "email",
    "access_token_ttl",
    "fail_refresh",
    "deny",
    "client_id",
    "client_secret",
    "obsidian_api_key",
    "notes",
    "daily_note",
}


def _id_token(email: str, client_id: str) -> str:
    def part(obj: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()

    claims = {"iss": "https://fake.example", "aud": client_id, "email": email, "sub": "1"}
    return f"{part({'alg': 'none'})}.{part(claims)}.sig"


def _s256(verifier: str) -> str:
    return (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )


def _error(status: int, error: str, description: str = "") -> JSONResponse:
    return JSONResponse({"error": error, "error_description": description}, status_code=status)


def create_app(state: FakeState) -> FastAPI:
    app = FastAPI(title="fake OAuth provider")

    async def record(request: Request, into: list[RecordedRequest]) -> RecordedRequest:
        rec = RecordedRequest(
            method=request.method,
            path=request.url.path,
            query=dict(request.query_params),
            headers={k.lower(): v for k, v in request.headers.items()},
            body=(await request.body()).decode(errors="replace"),
            raw_path=bytes(request.scope.get("raw_path") or b"").decode(errors="replace"),
        )
        into.append(rec)
        return rec

    def authorize(provider: str, request: Request) -> Response:
        q = request.query_params
        redirect = q.get("redirect_uri", "")
        if q.get("response_type") != "code" or not redirect or not q.get("client_id"):
            return _error(400, "invalid_request", "response_type=code, client_id, redirect_uri")
        if state.client_id and q["client_id"] != state.client_id:
            return _error(401, "invalid_client")
        sep = "&" if "?" in redirect else "?"
        if state.deny:
            params = {"error": "access_denied", "state": q.get("state", "")}
            return RedirectResponse(f"{redirect}{sep}{urlencode(params)}", status_code=302)
        if provider == "google" and q.get("code_challenge_method") != "S256":
            return _error(400, "invalid_request", "PKCE S256 required")
        code = f"fake-code-{secrets.token_hex(8)}"
        state.codes[code] = Grant(
            provider, q["client_id"], redirect, q.get("code_challenge"), q.get("scope", "")
        )
        params = {"code": code, "state": q.get("state", "")}
        return RedirectResponse(f"{redirect}{sep}{urlencode(params)}", status_code=302)

    def exchange(provider: str, client_id: str, secret: str, form: dict[str, Any]) -> Response:
        if (state.client_id and client_id != state.client_id) or (
            state.client_secret and secret != state.client_secret
        ):
            return _error(401, "invalid_client")
        grant_type = form.get("grant_type")
        refresh_in = str(form.get("refresh_token") or "")
        if grant_type == "authorization_code":
            grant = state.codes.pop(str(form.get("code")), None)
            if grant is None or grant.provider != provider or grant.client_id != client_id:
                return _error(400, "invalid_grant", "unknown or used code")
            if grant.redirect_uri != form.get("redirect_uri"):
                return _error(400, "invalid_grant", "redirect_uri mismatch")
            if grant.challenge is not None and _s256(str(form.get("code_verifier"))) != (
                grant.challenge
            ):
                return _error(400, "invalid_grant", "PKCE verification failed")
            scope = grant.scope
        elif grant_type == "refresh_token":
            if state.fail_refresh or state.refresh_tokens.get(refresh_in) != provider:
                return _error(400, "invalid_grant", "Token has been expired or revoked.")
            scope = ""
        else:
            return _error(400, "unsupported_grant_type")
        access, refresh = state.issue(provider)
        if grant_type == "refresh_token":
            if provider == "google":  # Google keeps the refresh token; Notion rotates it
                del state.refresh_tokens[refresh]
                refresh = ""
            else:
                del state.refresh_tokens[refresh_in]
        if provider == "google":
            body: dict[str, Any] = {
                "access_token": access,
                "expires_in": state.access_token_ttl,
                "token_type": "Bearer",
                "scope": scope,
            }
            if grant_type == "authorization_code":
                body |= {"refresh_token": refresh, "id_token": _id_token(state.email, client_id)}
        else:
            body = {
                "access_token": access,
                "refresh_token": refresh,
                "expires_in": state.access_token_ttl,
                "token_type": "bearer",
                "bot_id": "bot-1",
                "workspace_id": "ws-1",
                "workspace_name": NOTION_WORKSPACE,
                "owner": {"type": "user", "user": {"person": {"email": state.email}}},
            }
        return JSONResponse(body)

    @app.get("/health")
    async def health() -> dict[str, bool]:
        return {"ok": True}

    @app.post("/_control")
    async def control(request: Request) -> dict[str, bool]:
        for key, value in (await request.json()).items():
            if key in KNOBS:
                setattr(state, key, value)
            elif key == "expire_access_tokens" and value:
                state.expire_access_tokens()
            elif key == "revoke" and value:
                state.revoke()
        return {"ok": True}

    @app.get("/_requests")
    async def recorded() -> list[dict[str, Any]]:
        return [asdict(r) for r in state.requests]

    @app.post("/_reset")
    async def reset() -> dict[str, bool]:
        fresh = FakeState()
        for f in fields(FakeState):
            setattr(state, f.name, getattr(fresh, f.name))
        return {"ok": True}

    # ---- OAuth ----

    @app.get("/o/oauth2/v2/auth")
    async def google_authorize(request: Request) -> Response:
        return authorize("google", request)

    @app.get("/v1/oauth/authorize")
    async def notion_authorize(request: Request) -> Response:
        return authorize("notion", request)

    @app.post("/token")
    async def google_token(request: Request) -> Response:
        rec = await record(request, state.token_requests)
        # Parsed by hand: the e2e stub-llm serves this app without python-multipart.
        form = {k: v[-1] for k, v in parse_qs(rec.body, keep_blank_values=True).items()}
        return exchange(
            "google", str(form.get("client_id", "")), str(form.get("client_secret", "")), form
        )

    @app.post("/v1/oauth/token")
    async def notion_token(request: Request) -> Response:
        rec = await record(request, state.token_requests)
        auth = rec.headers.get("authorization", "")
        if not auth.startswith("Basic "):
            return _error(401, "invalid_client", "HTTP Basic client authentication required")
        client_id, _, secret = base64.b64decode(auth[6:]).decode().partition(":")
        return exchange("notion", client_id, secret, rec.json() or {})

    # ---- APIs ----

    async def api(request: Request, notion: bool = False) -> RecordedRequest | Response:
        rec = await record(request, state.requests)
        token = rec.headers.get("authorization", "").removeprefix("Bearer ")
        if not state.live(token):
            return _error(401, "unauthorized", "Invalid or expired access token")
        if notion and "notion-version" not in rec.headers:
            return _error(400, "missing_version", "Notion-Version header is required")
        return rec

    @app.get("/v1/userinfo")
    async def userinfo(request: Request) -> Response:
        rec = await api(request)
        return rec if isinstance(rec, Response) else JSONResponse({"email": state.email})

    @app.post("/gmail/v1/users/me/messages/send")
    async def gmail_send(request: Request) -> Response:
        rec = await api(request)
        if isinstance(rec, Response):
            return rec
        if not isinstance((rec.json() or {}).get("raw"), str):
            return _error(400, "invalid_argument", "raw (base64url RFC 822) is required")
        return JSONResponse({"id": "msg-1", "threadId": "thr-1", "labelIds": ["SENT"]})

    @app.get("/gmail/v1/users/me/messages")
    async def gmail_list(request: Request) -> Response:
        rec = await api(request)
        if isinstance(rec, Response):
            return rec
        return JSONResponse(
            {"messages": [{"id": "msg-1", "threadId": "thr-1"}], "resultSizeEstimate": 1}
        )

    @app.get("/gmail/v1/users/me/messages/{message_id}")
    async def gmail_get(message_id: str, request: Request) -> Response:
        rec = await api(request)
        if isinstance(rec, Response):
            return rec
        headers = [
            {"name": "From", "value": "Bo <bo@example.com>"},
            {"name": "Subject", "value": "Appointment"},
            {"name": "Date", "value": "Mon, 30 Nov 2026 09:00:00 +0000"},
        ]
        return JSONResponse(
            {
                "id": message_id,
                "threadId": "thr-1",
                "snippet": "Can we move my appointment?",
                "payload": {"headers": headers},
            }
        )

    @app.post("/calendar/v3/freeBusy")
    async def freebusy(request: Request) -> Response:
        rec = await api(request)
        if isinstance(rec, Response):
            return rec
        body = rec.json() or {}
        busy = [{"start": "2026-12-01T09:00:00Z", "end": "2026-12-01T10:00:00Z"}]
        items = body.get("items") or [{"id": "primary"}]
        return JSONResponse(
            {
                "kind": "calendar#freeBusy",
                "timeMin": body.get("timeMin"),
                "timeMax": body.get("timeMax"),
                "calendars": {i.get("id", "primary"): {"busy": busy} for i in items},
            }
        )

    @app.api_route("/calendar/v3/calendars/{calendar_id}/events", methods=["GET", "POST"])
    async def events(calendar_id: str, request: Request) -> Response:
        rec = await api(request)
        if isinstance(rec, Response):
            return rec
        if request.method == "POST":
            body = rec.json() or {}
            return JSONResponse(
                {
                    "id": "evt-1",
                    "status": "confirmed",
                    "htmlLink": "https://calendar.example/evt-1",
                    "summary": body.get("summary"),
                    "start": body.get("start"),
                    "end": body.get("end"),
                    "attendees": body.get("attendees", []),
                }
            )
        return JSONResponse(
            {
                "items": [
                    {
                        "id": "evt-1",
                        "summary": "Check-up",
                        "start": {"dateTime": "2026-12-01T09:00:00Z"},
                        "end": {"dateTime": "2026-12-01T10:00:00Z"},
                    }
                ]
            }
        )

    @app.post("/v1/pages")
    async def notion_page(request: Request) -> Response:
        rec = await api(request, notion=True)
        if isinstance(rec, Response):
            return rec
        body = rec.json() or {}
        return JSONResponse(
            {
                "object": "page",
                "id": "page-1",
                "url": "https://www.notion.so/page-1",
                "parent": body.get("parent"),
                "properties": body.get("properties", {}),
            }
        )

    @app.post("/v1/databases/{database_id}/query")
    async def notion_query(database_id: str, request: Request) -> Response:
        rec = await api(request, notion=True)
        if isinstance(rec, Response):
            return rec
        page = {"object": "page", "id": "page-1", "parent": {"database_id": database_id}}
        return JSONResponse({"object": "list", "results": [page], "has_more": False})

    @app.patch("/v1/blocks/{block_id}/children")
    async def notion_append(block_id: str, request: Request) -> Response:
        rec = await api(request, notion=True)
        if isinstance(rec, Response):
            return rec
        children = (rec.json() or {}).get("children", [])
        return JSONResponse({"object": "list", "results": children, "block_id": block_id})

    # ---- Obsidian Local REST API plugin (integrations NFR-5) ----

    def obsidian_error(status: int, message: str) -> JSONResponse:
        return JSONResponse({"errorCode": status * 100 + 1, "message": message}, status)

    async def vault_call(request: Request) -> RecordedRequest | Response:
        rec = await record(request, state.requests)
        if rec.headers.get("authorization", "") != f"Bearer {state.obsidian_api_key}":
            return obsidian_error(401, "Authorization required. Find your API key in Settings.")
        return rec

    @app.get("/")
    async def obsidian_status(request: Request) -> Response:
        rec = await record(request, state.requests)
        authenticated = rec.headers.get("authorization", "") == f"Bearer {state.obsidian_api_key}"
        return JSONResponse(
            {
                "status": "OK",
                "service": "Obsidian Local REST API",
                "authenticated": authenticated,
                "versions": {"obsidian": "1.7.7", "self": "3.2.0"},
            }
        )

    @app.api_route("/vault/{note_path:path}", methods=["GET", "PUT", "POST", "PATCH", "DELETE"])
    async def vault(note_path: str, request: Request) -> Response:
        rec = await vault_call(request)
        if isinstance(rec, Response):
            return rec
        exists = note_path in state.notes
        if request.method == "GET":
            if not exists:
                return obsidian_error(404, "File does not exist")
            return Response(state.notes[note_path], media_type="text/markdown")
        if request.method == "PUT":
            state.notes[note_path] = rec.body
            return Response(status_code=204)
        if request.method == "POST":
            state.notes[note_path] = state.notes.get(note_path, "") + rec.body
            return Response(status_code=204)
        if request.method == "DELETE":
            if not exists:
                return obsidian_error(404, "File does not exist")
            del state.notes[note_path]
            return Response(status_code=204)
        # PATCH: only what the update template sends (append under a heading).
        if not exists:
            return obsidian_error(404, "File does not exist")
        operation = rec.headers.get("operation")
        target_type = rec.headers.get("target-type")
        target = unquote(rec.headers.get("target", "")).split("::")[-1].strip()
        if operation != "append" or target_type != "heading" or not target:
            return obsidian_error(400, "Operation, Target-Type and Target headers are required")
        lines = state.notes[note_path].split("\n")
        start = next(
            (
                i
                for i, line in enumerate(lines)
                if re.match(r"^#{1,6}\s", line) and line.lstrip("#").strip() == target
            ),
            None,
        )
        if start is None:
            return obsidian_error(400, f"The heading {target!r} was not found")
        level = len(lines[start]) - len(lines[start].lstrip("#"))
        end = next(
            (
                i
                for i in range(start + 1, len(lines))
                if (m := re.match(r"^(#{1,6})\s", lines[i])) and len(m.group(1)) <= level
            ),
            len(lines),
        )
        added = rec.body.rstrip("\n").split("\n")
        state.notes[note_path] = "\n".join([*lines[:end], *added, *lines[end:]])
        return Response(state.notes[note_path], media_type="text/markdown")

    @app.post("/periodic/daily/")
    async def daily_note(request: Request) -> Response:
        rec = await vault_call(request)
        if isinstance(rec, Response):
            return rec
        state.notes[state.daily_note] = state.notes.get(state.daily_note, "") + rec.body
        return Response(status_code=204)

    @app.post("/search/simple/")
    async def search(request: Request) -> Response:
        rec = await vault_call(request)
        if isinstance(rec, Response):
            return rec
        query = rec.query.get("query", "").lower()
        width = int(rec.query.get("contextLength", "100"))
        found = []
        for name, text in sorted(state.notes.items()):
            at = text.lower().find(query) if query else -1
            if at < 0:
                continue
            context = text[max(0, at - width) : at + len(query) + width]
            found.append(
                {
                    "filename": name,
                    "score": -0.5,
                    "matches": [
                        {"match": {"start": at, "end": at + len(query)}, "context": context}
                    ],
                }
            )
        return JSONResponse(found)

    return app


# For `uvicorn fake_provider:app` (e2e).
default_state = FakeState()
app = create_app(default_state)


@dataclass
class FakeProviderServer:
    base_url: str  # http://127.0.0.1:<port>
    state: FakeState

    def rebase(self, url: str) -> str:
        """Point a real provider URL (a template's) at the fake: keep path and query."""
        parts = urlsplit(url)
        return f"{self.base_url}{parts.path}" + (f"?{parts.query}" if parts.query else "")

    @property
    def host(self) -> str:
        return urlsplit(self.base_url).hostname or "127.0.0.1"


@contextmanager
def serve_fake_provider(fake_state: FakeState | None = None) -> Iterator[FakeProviderServer]:
    """Run a fresh fake provider on a free 127.0.0.1 port in a background thread."""
    fake_state = fake_state or FakeState()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    config = uvicorn.Config(create_app(fake_state), log_level="warning", lifespan="off")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not server.started:
        if time.time() > deadline:
            raise RuntimeError("fake provider did not start")
        time.sleep(0.01)
    try:
        yield FakeProviderServer(f"http://127.0.0.1:{port}", fake_state)
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        sock.close()
