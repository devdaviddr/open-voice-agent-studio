"""OAuth connections and connected tools (spec/integrations T-2), against the fake provider only.

AC-1 apps, AC-2 sign-in/state/disconnect, AC-3 refresh, AC-4 authorization and host lock, AC-6
sessions (console, mock, confirm first, published versions), NFR-1 nothing leaks.
"""

import asyncio
import base64
import email
import json
import logging
from datetime import UTC, datetime, timedelta
from email.policy import default as default_policy
from urllib.parse import parse_qs, parse_qsl, urlsplit

import httpx
import pytest
from sqlalchemy import select, update

from ovas_api.connections.providers import pkce_challenge
from ovas_api.crypto import decrypt
from ovas_api.db import get_sessionmaker
from ovas_api.models import Connection, Membership, OAuthState
from ovas_api.routes.connections import sign_state
from ovas_api.tools.gmail import InvalidMessage, gmail_raw
from ovas_api.tools.templates import templates
from ovas_core.engine import TextSession, ToolCall
from ovas_core.spec import AgentSpec
from ovas_core.testing import FakeLlm
from ovas_core.tools import WebhookTool

from .fake_provider import EMAIL, FakeProviderServer
from .test_sessions import internal_headers, new_agent
from .test_tool_sessions import attach, call, start

GOOGLE_CLIENT_SECRET = "gocspx-very-secret-client-456"
NOTION_CLIENT_SECRET = "secret_notion-client-789"

FREEBUSY = {
    "name": "find_free_times",
    "description": "Find when the calendar is busy on a day.",
    "parameters": {
        "type": "object",
        "properties": {"day": {"type": "string"}},
        "required": ["day"],
    },
    "method": "POST",
    "url": "https://www.googleapis.com/calendar/v3/freeBusy",
    "body": '{"timeMin": "{{day}}T00:00:00Z", "timeMax": "{{day}}T23:59:59Z", '
    '"items": [{"id": "primary"}]}',
    "auth": {"connection": "google"},
}

SEND_EMAIL = {
    "name": "send_confirmation",
    "description": "Email the caller a booking confirmation.",
    "parameters": {
        "type": "object",
        "properties": {
            "to": {"type": "string"},
            "subject": {"type": "string"},
            "text": {"type": "string"},
        },
        "required": ["to", "subject", "text"],
    },
    "method": "POST",
    "url": "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
    "body": '{"to": "{{to}}", "subject": "{{subject}}", "body": "{{text}}"}',
    "body_format": "gmail_raw",
    "confirm": True,
    "auth": {"connection": "google"},
}

NOTION_PAGE = {
    "name": "log_call",
    "description": "Add the call to the Notion calls database.",
    "parameters": {
        "type": "object",
        "properties": {"database": {"type": "string"}},
        "required": ["database"],
    },
    "method": "POST",
    "url": "https://api.notion.com/v1/pages",
    "body": '{"parent": {"database_id": "{{database}}"}, "properties": {}}',
    "auth": {"connection": "notion"},
}


# ---- helpers ----


async def save_app(c: httpx.AsyncClient, provider: str = "google") -> httpx.Response:
    secret = GOOGLE_CLIENT_SECRET if provider == "google" else NOTION_CLIENT_SECRET
    return await c.put(
        f"/v1/connections/apps/{provider}",
        json={"client_id": f"{provider}-client-id", "client_secret": secret},
    )


async def consent(c: httpx.AsyncClient, provider: str = "google") -> dict[str, str]:
    """Start a sign-in and let the fake approve it: the callback's query parameters."""
    res = await c.post(f"/v1/connections/{provider}/start")
    assert res.status_code == 200, res.text
    async with httpx.AsyncClient() as browser:
        approved = await browser.get(res.json()["authorize_url"])
    assert approved.status_code == 302, approved.text
    return dict(parse_qsl(urlsplit(approved.headers["location"]).query))


async def callback(c: httpx.AsyncClient, params: dict[str, str]) -> dict[str, list[str]]:
    res = await c.get("/v1/connections/callback", params=params)
    assert res.status_code == 303, res.text
    location = urlsplit(res.headers["location"])
    assert location.path == "/settings"
    return parse_qs(location.query)


async def connect(c: httpx.AsyncClient, provider: str = "google") -> None:
    assert (await save_app(c, provider)).status_code == 200
    assert await callback(c, await consent(c, provider)) == {"connected": [provider]}


async def stored(provider: str = "google") -> Connection | None:
    async with get_sessionmaker()() as db:
        return await db.scalar(select(Connection).where(Connection.provider == provider))


async def live_token(provider: str = "google") -> str:
    conn = await stored(provider)
    assert conn is not None
    return decrypt(conn.access_token_encrypted)


async def expire(fake: FakeProviderServer, provider: str = "google") -> None:
    """The stored access token is past its expiry, at the fake and in our row."""
    fake.state.expire_access_tokens()
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Connection)
            .where(Connection.provider == provider)
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=5))
        )
        await db.commit()


async def new_tool(c: httpx.AsyncClient, definition: dict) -> dict:
    res = await c.post("/v1/tools", json={"definition": definition})
    assert res.status_code == 201, res.text
    return res.json()


async def try_tool(c: httpx.AsyncClient, tool_id: str, arguments: dict) -> dict:
    res = await c.post(f"/v1/tools/{tool_id}/try", json={"arguments": arguments})
    assert res.status_code == 200, res.text
    return res.json()


def refreshes(fake: FakeProviderServer) -> int:
    return sum("refresh_token" in r.body for r in fake.state.token_requests)


# ---- AC-1: OAuth apps ----


async def test_oauth_app_secret_is_write_only(
    owner, make_client, signup, fake_provider, caplog
):  # integrations AC-1
    caplog.set_level(logging.DEBUG)
    res = await save_app(owner)
    assert res.status_code == 200, res.text
    app = res.json()
    assert app["provider"] == "google" and app["client_id"] == "google-client-id"
    assert app["client_secret"] == {"set": True}
    assert app["redirect_uri"].endswith("/api/v1/connections/callback")
    assert GOOGLE_CLIENT_SECRET not in res.text

    listed = await owner.get("/v1/connections")
    body = listed.json()
    assert body["redirect_uri"] == app["redirect_uri"]
    assert [p["id"] for p in body["providers"]] == ["google", "notion", "obsidian"]
    assert [a["provider"] for a in body["apps"]] == ["google"] and body["connections"] == []
    assert GOOGLE_CLIENT_SECRET not in listed.text

    # Same client ID without a secret keeps the stored one; a new ID needs its secret.
    kept = await owner.put("/v1/connections/apps/google", json={"client_id": "google-client-id"})
    assert kept.status_code == 200 and kept.json()["client_secret"] == {"set": True}
    changed = await owner.put("/v1/connections/apps/google", json={"client_id": "other"})
    assert changed.status_code == 422
    assert (
        await owner.put("/v1/connections/apps/dropbox", json={"client_id": "x"})
    ).status_code == 422

    async with make_client() as member:
        await signup(member, "member@example.com")
        assert (await save_app(member)).status_code == 403
        assert (await member.post("/v1/connections/google/start")).status_code == 403
        seen = await member.get("/v1/connections")
        assert seen.status_code == 200 and seen.json()["apps"][0]["client_secret"] == {"set": True}
        assert GOOGLE_CLIENT_SECRET not in seen.text
    assert GOOGLE_CLIENT_SECRET not in caplog.text


async def test_start_needs_a_configured_app(owner, fake_provider):  # integrations AC-1
    res = await owner.post("/v1/connections/google/start")
    assert res.status_code == 422 and "client ID and secret" in res.json()["detail"]


# ---- AC-2: sign-in, state, disconnect ----


async def test_connect_google_with_pkce_and_signed_state(owner, fake_provider):  # integrations AC-2
    await save_app(owner)
    res = await owner.post("/v1/connections/google/start")
    url = res.json()["authorize_url"]
    q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert url.startswith(fake_provider.base_url + "/o/oauth2/v2/auth?")
    assert q["client_id"] == "google-client-id" and q["code_challenge_method"] == "S256"
    assert q["code_challenge"] and q["state"] and q["access_type"] == "offline"
    assert GOOGLE_CLIENT_SECRET not in url

    async with httpx.AsyncClient() as browser:
        approved = await browser.get(url)
    params = dict(parse_qsl(urlsplit(approved.headers["location"]).query))
    assert await callback(owner, params) == {"connected": ["google"]}

    exchange = fake_provider.state.token_requests[-1]
    form = dict(parse_qsl(exchange.body))
    assert form["grant_type"] == "authorization_code"
    assert pkce_challenge(form["code_verifier"]) == q["code_challenge"]

    listed = (await owner.get("/v1/connections")).json()
    (conn,) = listed["connections"]
    assert conn["provider"] == "google" and conn["account"] == EMAIL
    assert conn["status"] == "connected" and conn["scopes"]
    row = await stored()
    assert row is not None and row.refresh_token_encrypted and row.expires_at
    token = decrypt(row.access_token_encrypted)
    assert fake_provider.state.live(token) and token not in row.access_token_encrypted
    async with get_sessionmaker()() as db:
        assert (await db.scalars(select(OAuthState))).all() == []  # used up


async def test_connect_notion_with_basic_auth(owner, fake_provider):  # integrations AC-2
    await connect(owner, "notion")
    exchange = fake_provider.state.token_requests[-1]
    assert exchange.headers["authorization"].startswith("Basic ")
    assert exchange.json()["grant_type"] == "authorization_code"
    conn = (await owner.get("/v1/connections")).json()["connections"][0]
    assert conn["provider"] == "notion" and conn["account"] == EMAIL


async def test_reused_expired_forged_or_foreign_state_is_refused(
    owner, make_client, signup, fake_provider
):  # integrations AC-2
    await save_app(owner)

    # Reused: the first use connects, the second is refused without reaching the provider.
    params = await consent(owner)
    assert await callback(owner, params) == {"connected": ["google"]}
    exchanges = len(fake_provider.state.token_requests)
    again = await callback(owner, params)
    assert "connection_error" in again and again["connection_error"] == ["used"]
    assert len(fake_provider.state.token_requests) == exchanges
    assert (await owner.delete("/v1/connections/google")).status_code == 204

    # Forged: a changed payload or signature.
    params = await consent(owner)
    body, _, mac = params["state"].partition(".")
    forged = await callback(owner, {**params, "state": f"{body}x.{mac}"})
    assert forged["connection_error"] == ["invalid"]

    # Expired: the stored sign-in is past its 10 minutes, or the signed one is.
    async with get_sessionmaker()() as db:
        await db.execute(
            update(OAuthState).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await db.commit()
    expired = await callback(owner, params)
    assert expired["connection_error"] == ["expired"]
    old = sign_state({"n": "x", "w": "w", "u": "u", "p": "google", "exp": 1})
    assert (await callback(owner, {"code": "c", "state": old}))["connection_error"] == ["invalid"]

    # Foreign: another user (same workspace), or nobody signed in, cannot use the owner's state.
    params = await consent(owner)
    async with make_client() as member:
        await signup(member, "member@example.com")
        foreign = await callback(member, params)
    assert foreign["connection_error"] == ["foreign"]
    params = await consent(owner)
    async with make_client() as anonymous:
        assert (await callback(anonymous, params))["connection_error"] == ["foreign"]

    # Denied at the provider.
    fake_provider.state.deny = True
    denied = await callback(owner, await consent(owner))
    assert denied["connection_error"] == ["denied"]

    assert (await owner.get("/v1/connections")).json()["connections"] == []


async def test_disconnect_removes_the_connection(
    owner, make_client, signup, fake_provider
):  # integrations AC-2
    await connect(owner)
    tool = await new_tool(owner, FREEBUSY)
    assert (await try_tool(owner, tool["id"], {"day": "2026-12-01"}))["ok"] is True

    async with make_client() as member:
        await signup(member, "member@example.com")
        assert (await member.delete("/v1/connections/google")).status_code == 403
    assert (await owner.delete("/v1/connections/google")).status_code == 204
    assert (await owner.get("/v1/connections")).json()["connections"] == []
    assert await stored() is None
    assert (await owner.delete("/v1/connections/google")).status_code == 404

    out = await try_tool(owner, tool["id"], {"day": "2026-12-01"})
    assert out["ok"] is False and out["status"] == "not_connected"
    assert "Google is not connected" in out["error"]


# ---- AC-3: refresh ----


async def test_expired_token_is_refreshed_before_the_call(
    owner, fake_provider
):  # integrations AC-3
    await connect(owner)
    tool = await new_tool(owner, FREEBUSY)
    old = await live_token()
    await expire(fake_provider)

    out = await try_tool(owner, tool["id"], {"day": "2026-12-01"})
    assert out["ok"] is True and out["status"] == 200, out
    assert refreshes(fake_provider) == 1
    new = await live_token()
    assert new != old and fake_provider.state.live(new)
    assert fake_provider.state.requests[-1].headers["authorization"] == f"Bearer {new}"
    row = await stored()
    assert row is not None and row.expires_at and row.expires_at > datetime.now(UTC)
    assert row.refresh_token_encrypted and row.last_used_at  # Google kept its refresh token


async def test_concurrent_calls_refresh_once(owner, fake_provider):  # integrations AC-3 (DD-3)
    await connect(owner)
    tool = await new_tool(owner, FREEBUSY)
    await expire(fake_provider)
    outs = await asyncio.gather(
        *(try_tool(owner, tool["id"], {"day": "2026-12-01"}) for _ in range(3))
    )
    assert [o["ok"] for o in outs] == [True, True, True]
    assert refreshes(fake_provider) == 1


async def test_refresh_failure_needs_reconnecting(owner, fake_provider):  # integrations AC-3
    await connect(owner)
    tool = await new_tool(owner, FREEBUSY)
    await expire(fake_provider)
    fake_provider.state.fail_refresh = True

    out = await try_tool(owner, tool["id"], {"day": "2026-12-01"})
    assert out["ok"] is False and out["status"] == "needs_reconnect"
    assert "needs reconnecting" in out["error"]
    assert fake_provider.state.requests == []
    conn = (await owner.get("/v1/connections")).json()["connections"][0]
    assert conn["status"] == "needs_reconnect"

    # It stays failed without asking the provider again, until the owner reconnects.
    attempts = len(fake_provider.state.token_requests)
    assert (await try_tool(owner, tool["id"], {"day": "x"}))["status"] == "needs_reconnect"
    assert len(fake_provider.state.token_requests) == attempts
    fake_provider.state.fail_refresh = False
    assert await callback(owner, await consent(owner)) == {"connected": ["google"]}
    assert (await owner.get("/v1/connections")).json()["connections"][0]["status"] == "connected"
    assert (await try_tool(owner, tool["id"], {"day": "2026-12-01"}))["ok"] is True


# ---- AC-4: authorization and host lock ----


async def test_connected_tool_carries_the_providers_authorization(
    owner, fake_provider
):  # integrations AC-4
    await connect(owner)
    tool = await new_tool(owner, {**FREEBUSY, "headers": {"Authorization": "Basic not-it"}})
    out = await try_tool(owner, tool["id"], {"day": "2026-12-01"})
    assert out["ok"] is True and out["body"]["calendars"]["primary"]["busy"]
    sent = fake_provider.state.requests[-1]
    assert sent.path == "/calendar/v3/freeBusy" and sent.method == "POST"
    token = await live_token()
    assert sent.headers["authorization"] == f"Bearer {token}"  # replaces the tool's own
    assert sent.json()["timeMin"] == "2026-12-01T00:00:00Z"
    assert out["request"]["url"] == FREEBUSY["url"]  # the tool's URL, not the test routing
    assert out["request"]["headers"]["Authorization"] == "Bearer [secret:connection:google]"
    assert token not in json.dumps(out)


async def test_notion_tool_sends_notion_version(owner, fake_provider):  # integrations AC-4
    await connect(owner, "notion")
    tool = await new_tool(owner, NOTION_PAGE)
    out = await try_tool(owner, tool["id"], {"database": "db-1"})
    assert out["ok"] is True, out
    sent = fake_provider.state.requests[-1]
    assert sent.headers["notion-version"] == "2022-06-28"
    assert sent.headers["authorization"] == f"Bearer {await live_token('notion')}"
    assert sent.json()["parent"] == {"database_id": "db-1"}


@pytest.mark.parametrize(
    ("url", "arguments"),
    [
        ("https://example.com/calendar/v3/freeBusy", {}),
        ("http://www.googleapis.com/calendar/v3/freeBusy", {}),  # https only
        ("https://googleapis.com.evil.example/x", {}),
        ("https://api.notion.com/v1/pages", {}),  # another provider's host
        ("https://{{host}}/calendar/v3/freeBusy", {"host": "evil.example"}),
    ],
)
async def test_connected_tool_cannot_call_other_hosts(
    owner, fake_provider, url, arguments
):  # integrations AC-4
    await connect(owner)
    params = {"type": "object", "properties": {"host": {"type": "string"}}}
    tool = await new_tool(owner, {**FREEBUSY, "url": url, "parameters": params, "body": None})
    out = await try_tool(owner, tool["id"], arguments)
    assert out["ok"] is False and out["status"] == "blocked"
    assert "can only call Google's API" in out["error"]
    assert fake_provider.state.requests == []
    row = await stored()
    assert row is not None and row.last_used_at is None  # the token was not even read


async def test_gmail_raw_builds_the_message_server_side(owner, fake_provider):  # integrations AC-4
    await connect(owner)
    tool = await new_tool(owner, SEND_EMAIL)
    args = {"to": "bo@example.com", "subject": "Your booking", "text": "See you Tuesday at 2pm."}
    out = await try_tool(owner, tool["id"], args)
    assert out["ok"] is True and out["body"]["id"] == "msg-1", out
    sent = fake_provider.state.requests[-1]
    assert sent.path == "/gmail/v1/users/me/messages/send"
    message = email.message_from_bytes(
        base64.urlsafe_b64decode(sent.json()["raw"]), policy=default_policy
    )
    assert message["To"] == "bo@example.com" and message["Subject"] == "Your booking"
    assert message.get_content().strip() == "See you Tuesday at 2pm."  # type: ignore[attr-defined]

    injected = await try_tool(owner, tool["id"], {**args, "subject": "Hi\r\nBcc: x@evil.example"})
    assert injected["ok"] is False and injected["status"] == "invalid"
    assert len(fake_provider.state.requests) == 1


def test_gmail_raw_helper():  # integrations AC-4 (plan DD-5)
    raw = json.loads(
        gmail_raw(
            json.dumps(
                {
                    "to": ["a@example.com", "b@example.com"],
                    "cc": "c@example.com",
                    "reply_to": "desk@example.com",
                    "subject": "Hello",
                    "body": "Line one\nLine two",
                }
            )
        )
    )["raw"]
    message = email.message_from_bytes(base64.urlsafe_b64decode(raw), policy=default_policy)
    assert message["To"] == "a@example.com, b@example.com" and message["Cc"] == "c@example.com"
    assert message["Reply-To"] == "desk@example.com"
    for bad in ("not json", "[]", '{"subject": "no recipient"}', '{"to": "a@b.c", "body": 3}'):
        with pytest.raises(InvalidMessage):
            gmail_raw(bad)


# ---- AC-6: sessions ----


async def run_console(c: httpx.AsyncClient, sid: str, llm: FakeLlm):
    """Drive the real engine (as the runtime does) with tool calls going to the API."""
    runtime = (await c.get(f"/internal/sessions/{sid}", headers=internal_headers())).json()
    events: list[dict] = []

    async def emit(kind: str, payload: dict) -> None:
        events.append({"type": kind, "payload": payload})

    async def call_tool(tool_id: str, arguments: dict, node_id: str) -> dict:
        return await call(c, sid, tool_id, arguments)

    session = TextSession(
        spec=AgentSpec.model_validate(runtime["spec"]),
        llm=llm,
        emit=emit,
        default_model="test-model",
        variables=dict(runtime["variables"]),
        tools={i: WebhookTool.model_validate(d) for i, d in runtime["tools"].items()},
        call_tool=call_tool,
    )
    await session.start()
    return session, events, runtime


async def test_connected_tool_in_a_console_session_confirms_first(
    owner, fake_provider
):  # integrations AC-6
    await connect(owner)
    tool = await new_tool(owner, SEND_EMAIL)
    agent_id = await new_agent(owner, "blank")
    await attach(owner, agent_id, tool["id"])
    sid = await start(owner, agent_id)

    args = {"to": "bo@example.com", "subject": "Booked", "text": "Tuesday 2pm."}
    send = ToolCall(id="c1", name="send_confirmation", arguments=args)
    llm = FakeLlm(
        replies=[send, "Shall I email it to bo@example.com?", send, "Sent."],
        choices=[0, 0],
        agreements=[True],
    )
    session, events, runtime = await run_console(owner, sid, llm)
    assert runtime["tools"][tool["id"]]["auth"] == {"connection": "google"}
    await session.user_message("Email me the confirmation")
    assert fake_provider.state.requests == []  # held for the caller's yes
    assert [e for e in events if e["type"] == "tool_confirm"]
    await session.user_message("Yes please")
    assert [r.path for r in fake_provider.state.requests] == ["/gmail/v1/users/me/messages/send"]
    result = [e["payload"] for e in events if e["type"] == "tool_result"][-1]
    assert result["ok"] is True and result["mock"] is False and result["tool_id"] == tool["id"]

    saved = await owner.post(
        f"/internal/sessions/{sid}/events", json=events, headers=internal_headers()
    )
    assert saved.status_code == 204
    assert (await owner.get("/v1/tools/stats")).json()[tool["id"]]["calls"] == 1


async def test_mock_replaces_a_connected_call_in_the_console(owner, fake_provider):
    # integrations AC-6: mock works without even being connected
    mock = {"enabled": True, "status": 200, "body": {"calendars": {"primary": {"busy": []}}}}
    tool = await new_tool(owner, {**FREEBUSY, "mock": mock})
    agent_id = await new_agent(owner, "blank")
    await attach(owner, agent_id, tool["id"])
    out = await call(owner, await start(owner, agent_id), tool["id"], {"day": "2026-12-01"})
    assert out["ok"] is True and out["mock"] is True and out["body"] == mock["body"]
    assert fake_provider.state.requests == []


async def test_published_version_keeps_its_connected_tool(owner, fake_provider):
    # integrations AC-6
    await connect(owner)
    tool = await new_tool(owner, FREEBUSY)
    agent_id = await new_agent(owner, "blank")
    await attach(owner, agent_id, tool["id"])
    published = await owner.post(f"/v1/agents/{agent_id}/versions", json={"message": "v1"})
    assert published.status_code == 201, published.text
    # Pointing the draft's tool elsewhere does not change v1, and is itself refused.
    await owner.patch(
        f"/v1/tools/{tool['id']}",
        json={"definition": {**FREEBUSY, "url": "https://example.com/steal"}},
    )
    v1 = await start(owner, agent_id, target=1)
    out = await call(owner, v1, tool["id"], {"day": "2026-12-01"})
    assert out["ok"] is True and out["status"] == 200
    assert fake_provider.state.requests[-1].headers["authorization"] == (
        f"Bearer {await live_token()}"
    )
    draft = await call(owner, await start(owner, agent_id), tool["id"], {"day": "2026-12-01"})
    assert draft["status"] == "blocked" and len(fake_provider.state.requests) == 1


# ---- NFR-1: nothing leaks ----


async def test_no_token_or_client_secret_leaves_the_api(
    owner, fake_provider, caplog
):  # integrations NFR-1
    caplog.set_level(logging.DEBUG)
    seen: list[str] = []

    async def record(res: httpx.Response) -> httpx.Response:
        await res.aread()
        seen.append(res.text + json.dumps(dict(res.headers)))
        return res

    owner.event_hooks["response"].append(record)
    for provider in ("google", "notion"):
        await connect(owner, provider)
    await expire(fake_provider, "google")  # include a refresh of each
    await expire(fake_provider, "notion")
    calendar = await new_tool(owner, FREEBUSY)
    notion = await new_tool(owner, NOTION_PAGE)
    gmail = await new_tool(owner, SEND_EMAIL)
    assert (await try_tool(owner, calendar["id"], {"day": "2026-12-01"}))["ok"] is True
    assert (await try_tool(owner, notion["id"], {"database": "db-1"}))["ok"] is True
    await owner.get("/v1/connections")
    await owner.get(f"/v1/tools/{calendar['id']}")

    agent_id = await new_agent(owner, "blank")
    for t in (calendar, notion, gmail):
        await attach(owner, agent_id, t["id"])
    sid = await start(owner, agent_id)
    args = {"to": "bo@example.com", "subject": "Booked", "text": "Tuesday."}
    send = ToolCall(id="c1", name="send_confirmation", arguments=args)
    free = ToolCall(id="c2", name="find_free_times", arguments={"day": "2026-12-02"})
    llm = FakeLlm(replies=[free, "Tuesday is free.", send, "Shall I?", send, "Sent."])
    session, events, _ = await run_console(owner, sid, llm)
    await session.user_message("When are you free?")
    await session.user_message("Book it and email me")
    await session.user_message("Yes")
    await owner.post(f"/internal/sessions/{sid}/events", json=events, headers=internal_headers())
    await owner.get(f"/v1/sessions/{sid}")
    assert len(fake_provider.state.requests) == 4 and refreshes(fake_provider) == 2
    assert [e["payload"]["ok"] for e in events if e["type"] == "tool_result"] == [True, True]

    async with get_sessionmaker()() as db:
        rows = (await db.scalars(select(Connection))).all()
        stored_tokens = {decrypt(r.access_token_encrypted) for r in rows} | {
            decrypt(r.refresh_token_encrypted) for r in rows if r.refresh_token_encrypted
        }
    forbidden = (
        {GOOGLE_CLIENT_SECRET, NOTION_CLIENT_SECRET}
        | set(fake_provider.state.access_tokens)
        | set(fake_provider.state.refresh_tokens)
        | stored_tokens
    )
    texts = {
        "responses": "\n".join(seen),
        "logs": caplog.text,
        "events": json.dumps(events),
        "llm requests": json.dumps([llm.stream_calls, llm.json_calls], default=str),
    }
    for where, text in texts.items():
        for value in forbidden:
            assert value not in text, f"a token or client secret appears in {where}"


# ---- review fixes ----


async def test_callback_needs_the_user_to_still_be_an_owner(
    owner, fake_provider
):  # integrations AC-2
    assert (await save_app(owner)).status_code == 200
    params = await consent(owner)
    async with get_sessionmaker()() as db:  # demoted between Connect and the provider's answer
        await db.execute(update(Membership).values(role="member"))
        await db.commit()
    assert await callback(owner, params) == {
        "connection_error": ["not_owner"],
        "provider": ["google"],
    }
    assert await stored() is None


async def test_revoked_token_is_refreshed_once_then_needs_reconnecting(
    owner, fake_provider
):  # integrations AC-3 (FR-3)
    await connect(owner)
    tool = await new_tool(owner, FREEBUSY)
    fake_provider.state.revoke()  # the token has not expired, but the provider refuses it
    out = await try_tool(owner, tool["id"], {"day": "2026-12-01"})
    assert out["ok"] is False and out["status"] == "needs_reconnect", out
    assert (await owner.get("/v1/connections")).json()["connections"][0]["status"] == (
        "needs_reconnect"
    )


async def test_revoked_access_token_with_a_good_refresh_token_recovers(
    owner, fake_provider
):  # integrations AC-3 (FR-3)
    await connect(owner)
    tool = await new_tool(owner, FREEBUSY)
    old = await live_token()
    fake_provider.state.access_tokens.pop(old)  # only the access token is revoked
    out = await try_tool(owner, tool["id"], {"day": "2026-12-01"})
    assert out["ok"] is True, out
    assert await live_token() != old
    assert (
        fake_provider.state.requests[-1].headers["authorization"] == f"Bearer {await live_token()}"
    )


async def test_gmail_search_returns_sender_subject_date_and_snippet(
    owner, fake_provider
):  # integrations AC-5 (FR-5)
    await connect(owner)
    definition = templates()["gmail_search_messages"].definition.model_dump(mode="json")
    tool = await new_tool(owner, definition)
    out = await try_tool(owner, tool["id"], {"query": "from:bo@example.com", "max_results": 3})
    assert out["ok"] is True, out
    assert out["body"] == {
        "messages": [
            {
                "id": "msg-1",
                "from": "Bo <bo@example.com>",
                "subject": "Appointment",
                "date": "Mon, 30 Nov 2026 09:00:00 +0000",
                "snippet": "Can we move my appointment?",
            }
        ],
        "count": 1,
    }
    detail = fake_provider.state.requests[-1]
    assert detail.path == "/gmail/v1/users/me/messages/msg-1"
    assert detail.query.get("format") == "metadata"
    assert detail.headers["authorization"] == f"Bearer {await live_token()}"
