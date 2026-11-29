"""The Obsidian key connection and its templates (spec/integrations 1.1, T-6 and T-7).

AC-10 save and test, AC-11 bearer key, host lock and the private-address exception, AC-12 the six
templates against the fake Local REST API plugin (tests/fake_provider.py), NFR-5 nothing leaks.
No test calls a real Obsidian.
"""

import json
import logging
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from ovas_api.config import get_settings
from ovas_api.connections.providers import get_provider
from ovas_api.crypto import decrypt
from ovas_api.db import get_sessionmaker
from ovas_api.models import Connection
from ovas_api.tools.executor import build_request
from ovas_api.tools.obsidian import InvalidNotePath, encode_note_path, normalise_note_path
from ovas_api.tools.templates import templates

from .fake_provider import OBSIDIAN_KEY, FakeProviderServer
from .test_sessions import new_agent
from .test_tool_sessions import attach, call, start

OBSIDIAN_TEMPLATES = [
    "obsidian_append_daily_note",
    "obsidian_create_note",
    "obsidian_search_notes",
    "obsidian_read_note",
    "obsidian_update_note",
    "obsidian_delete_note",
]

READ_NOTE = {
    "name": "read_faq",
    "description": "Read a note.",
    "parameters": {
        "type": "object",
        "properties": {"note_path": {"type": "string"}},
        "required": ["note_path"],
    },
    "method": "GET",
    "url": "{{connection.base_url}}/vault/{{note_path}}",
    "auth": {"connection": "obsidian"},
}


# ---- helpers ----


async def save(
    c: httpx.AsyncClient, base_url: str, api_key: str | None = OBSIDIAN_KEY
) -> httpx.Response:
    body: dict[str, Any] = {"base_url": base_url}
    if api_key is not None:
        body["api_key"] = api_key
    return await c.put("/v1/connections/obsidian", json=body)


async def connect(c: httpx.AsyncClient, fake: FakeProviderServer) -> None:
    res = await save(c, fake.base_url)
    assert res.status_code == 200, res.text


async def stored() -> Connection | None:
    async with get_sessionmaker()() as db:
        return await db.scalar(select(Connection).where(Connection.provider == "obsidian"))


async def new_tool(c: httpx.AsyncClient, definition: dict) -> dict:
    res = await c.post("/v1/tools", json={"definition": definition})
    assert res.status_code == 201, res.text
    return res.json()


async def from_template(c: httpx.AsyncClient, template: str) -> dict:
    res = await c.post("/v1/tools/from-template", json={"template": template})
    assert res.status_code == 201, res.text
    return res.json()


async def try_tool(c: httpx.AsyncClient, tool_id: str, arguments: dict) -> dict:
    res = await c.post(f"/v1/tools/{tool_id}/try", json={"arguments": arguments})
    assert res.status_code == 200, res.text
    return res.json()


# ---- AC-10: save and test ----


async def test_saving_obsidian_returns_the_base_url_and_never_the_key(
    owner, make_client, signup, fake_provider, caplog
):  # integrations AC-10
    caplog.set_level(logging.DEBUG)
    res = await save(owner, fake_provider.base_url + "/")
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["provider"] == "obsidian"
    assert out["base_url"] == fake_provider.base_url  # trailing slash dropped
    assert out["api_key"] == {"set": True} and out["status"] == "connected"
    assert OBSIDIAN_KEY not in res.text

    row = await stored()
    assert row is not None and row.account == fake_provider.base_url
    assert decrypt(row.access_token_encrypted) == OBSIDIAN_KEY  # encrypted at rest
    assert row.access_token_encrypted != OBSIDIAN_KEY and row.expires_at is None

    listed = await owner.get("/v1/connections")
    body = listed.json()
    assert {"id": "obsidian", "kind": "key"}.items() <= next(
        p for p in body["providers"] if p["id"] == "obsidian"
    ).items()
    assert [p["kind"] for p in body["providers"] if p["id"] != "obsidian"] == ["oauth", "oauth"]
    conn = next(c for c in body["connections"] if c["provider"] == "obsidian")
    assert conn["account"] == fake_provider.base_url and conn["status"] == "connected"
    assert OBSIDIAN_KEY not in listed.text

    # Same address without a key keeps the stored one; a new address needs the key again.
    kept = await save(owner, fake_provider.base_url, api_key=None)
    assert kept.status_code == 200 and kept.json()["api_key"] == {"set": True}
    moved = await save(owner, "https://obsidian.example", api_key=None)
    assert moved.status_code == 422 and "API key again" in moved.json()["detail"]

    async with make_client() as member:
        await signup(member, "member@example.com")
        assert (await save(member, fake_provider.base_url)).status_code == 403
        assert (await member.post("/v1/connections/obsidian/test")).status_code == 403
        assert (await member.delete("/v1/connections/obsidian")).status_code == 403
        seen = await member.get("/v1/connections")
        assert OBSIDIAN_KEY not in seen.text
    assert OBSIDIAN_KEY not in caplog.text


async def test_test_reports_authenticated_or_a_wrong_key(
    owner, fake_provider
):  # integrations AC-10
    await connect(owner, fake_provider)
    res = await owner.post("/v1/connections/obsidian/test")
    assert res.status_code == 200, res.text
    assert res.json() == {
        "ok": True,
        "authenticated": True,
        "message": "Connected (vault reachable).",
    }
    sent = fake_provider.state.requests[-1]
    assert (sent.method, sent.path) == ("GET", "/")
    assert sent.headers["authorization"] == f"Bearer {OBSIDIAN_KEY}"
    assert OBSIDIAN_KEY not in res.text

    assert (await save(owner, fake_provider.base_url, "not-the-key")).status_code == 200
    wrong = (await owner.post("/v1/connections/obsidian/test")).json()
    assert wrong["ok"] is True and wrong["authenticated"] is False
    assert "did not accept the API key" in wrong["message"]


async def test_test_reports_an_unreachable_plugin(owner, fake_provider):  # integrations AC-10
    assert (await save(owner, "http://127.0.0.1:9")).status_code == 200  # nothing listens there
    out = (await owner.post("/v1/connections/obsidian/test")).json()
    assert out["ok"] is False and out["authenticated"] is False
    assert out["message"].startswith("Could not reach Obsidian at http://127.0.0.1:9")
    assert OBSIDIAN_KEY not in out["message"]


@pytest.mark.parametrize(
    "base_url",
    [
        "http://obsidian.example",  # http only for hosts in OVAS_TOOL_ALLOWED_HOSTS
        "ftp://obsidian.example",
        "obsidian.example",
        "https://user:pw@obsidian.example",
        "https://obsidian.example/?x=1",
        "https://obsidian.example:99999",
    ],
)
async def test_bad_base_urls_are_refused(owner, fake_provider, base_url):  # integrations AC-10
    res = await save(owner, base_url)
    assert res.status_code == 422, res.text
    assert await stored() is None


async def test_https_and_allowed_http_are_accepted(owner, fake_provider):  # integrations AC-10
    res = await save(owner, "HTTPS://Obsidian-API.Example.lan:27124/vault-api/")
    assert res.status_code == 200, res.text
    assert res.json()["base_url"] == "https://obsidian-api.example.lan:27124/vault-api"
    # 127.0.0.1 is in OVAS_TOOL_ALLOWED_HOSTS (the fixture), so plain http is allowed for it.
    assert (await save(owner, fake_provider.base_url)).status_code == 200


async def test_first_save_needs_a_key_and_oauth_routes_refuse_obsidian(
    owner, fake_provider
):  # integrations AC-10
    res = await save(owner, fake_provider.base_url, api_key=None)
    assert res.status_code == 422 and "API key" in res.json()["detail"]
    assert (await owner.post("/v1/connections/obsidian/test")).status_code == 404
    assert (await owner.post("/v1/connections/obsidian/start")).status_code == 422
    app = await owner.put("/v1/connections/apps/obsidian", json={"client_id": "x"})
    assert app.status_code == 422


async def test_disconnect_forgets_the_key(owner, fake_provider):  # integrations AC-10 (FR-10)
    await connect(owner, fake_provider)
    tool = await new_tool(owner, READ_NOTE)
    assert (await owner.delete("/v1/connections/obsidian")).status_code == 204
    assert await stored() is None
    assert all(
        c["provider"] != "obsidian"
        for c in (await owner.get("/v1/connections")).json()["connections"]
    )
    out = await try_tool(owner, tool["id"], {"note_path": "FAQ"})
    assert out["ok"] is False and out["status"] == "not_connected"
    assert "Obsidian is not connected" in out["error"]
    assert fake_provider.state.requests == []


# ---- AC-11: bearer key, host lock, private addresses ----


async def test_connected_tool_sends_the_bearer_key_to_a_private_address(
    owner, fake_provider, monkeypatch
):  # integrations AC-11
    await connect(owner, fake_provider)
    fake_provider.state.notes["FAQ/Opening hours.md"] = "# Hours\n\nMon-Fri, 8 to 6.\n"
    tool = await new_tool(owner, {**READ_NOTE, "headers": {"Authorization": "Basic not-it"}})
    # Nothing in OVAS_TOOL_ALLOWED_HOSTS now: 127.0.0.1 is private, yet the saved host passes.
    monkeypatch.setattr(get_settings(), "tool_allowed_hosts", [])
    out = await try_tool(owner, tool["id"], {"note_path": "FAQ/Opening hours"})
    assert out["ok"] is True, out
    assert out["body"] == "# Hours\n\nMon-Fri, 8 to 6.\n"
    sent = fake_provider.state.requests[-1]
    assert sent.headers["authorization"] == f"Bearer {OBSIDIAN_KEY}"  # replaces the tool's own
    assert sent.raw_path == "/vault/FAQ/Opening%20hours.md"
    assert out["request"]["headers"]["Authorization"] == "Bearer [secret:connection:obsidian]"
    assert OBSIDIAN_KEY not in json.dumps(out)

    # Any other tool to the same private address is still blocked (spec/tools FR-14).
    plain = await new_tool(
        owner,
        {
            "name": "plain_call",
            "method": "GET",
            "url": f"{fake_provider.base_url}/vault/FAQ/Opening%20hours.md",
        },
    )
    blocked = await try_tool(owner, plain["id"], {})
    assert blocked["ok"] is False and blocked["status"] == "blocked"
    assert "private or reserved address" in blocked["error"]


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/vault/{{note_path}}",  # another host
        "http://127.0.0.1:1/vault/{{note_path}}",  # another port
        "https://127.0.0.1:{port}/vault/{{note_path}}",  # another scheme
        "http://localhost:{port}/vault/{{note_path}}",  # another name for the same machine
    ],
)
async def test_obsidian_tool_cannot_call_another_host_or_port(
    owner, fake_provider, url
):  # integrations AC-11
    await connect(owner, fake_provider)
    port = fake_provider.base_url.rsplit(":", 1)[1]
    tool = await new_tool(owner, {**READ_NOTE, "url": url.replace("{port}", port)})
    out = await try_tool(owner, tool["id"], {"note_path": "FAQ"})
    assert out["ok"] is False and out["status"] == "blocked"
    assert "can only call the address saved in Settings" in out["error"]
    assert fake_provider.state.requests == []
    row = await stored()
    assert row is not None and row.last_used_at is None  # the key was not even read


def test_host_lock_compares_scheme_host_and_port():  # integrations AC-11 (plan DD-6)
    p = get_provider("obsidian", base_url="https://vault.example.lan")
    assert p.kind == "key" and p.base_host == "vault.example.lan"
    assert p.allows_url("https://vault.example.lan/vault/a.md")
    assert p.allows_url("https://VAULT.example.lan:443/")
    assert not p.allows_url("http://vault.example.lan/vault/a.md")
    assert not p.allows_url("https://vault.example.lan:8443/")
    assert not p.allows_url("https://vault.example.lan.evil.example/")
    assert not p.allows_url("https://vault.example.lan:bad/")
    assert not get_provider("obsidian").allows_url("https://vault.example.lan/")
    assert get_provider("obsidian").base_host is None
    assert get_provider("google").base_host is None


async def test_a_session_call_uses_the_connection(owner, fake_provider):  # integrations AC-11
    await connect(owner, fake_provider)
    tool = await from_template(owner, "obsidian_append_daily_note")
    agent_id = await new_agent(owner, "blank")
    await attach(owner, agent_id, tool["id"])
    sid = await start(owner, agent_id)
    out = await call(owner, sid, tool["id"], {"text": "Ana Lee called about Tuesday."})
    assert out["ok"] is True, out
    assert fake_provider.state.notes[fake_provider.state.daily_note] == (
        "\nAna Lee called about Tuesday.\n"
    )
    assert OBSIDIAN_KEY not in json.dumps(out)


# ---- AC-12: templates ----


def test_obsidian_templates_validate_and_name_the_connection():  # integrations AC-12
    found = templates()
    for tid in OBSIDIAN_TEMPLATES:
        t = found[tid]
        d = t.definition
        assert t.service == "Obsidian" and d.name == tid, tid
        assert d.auth is not None and d.auth.connection == "obsidian", tid
        assert d.url.startswith("{{connection.base_url}}/"), tid
        assert t.secrets == [] and t.scopes == [], tid
        assert "Authorization" not in d.headers, tid
        assert any("Settings → Connections" in step for step in t.checklist), tid
        assert any("Local REST API" in step for step in t.checklist), tid
        assert d.mock is not None and not d.mock.enabled and d.mock.body, tid
        assert d.description and d.parameters["properties"] and d.failure_message, tid
        assert t.docs_url and t.docs_url.startswith("https://"), tid
    confirmed = {tid for tid in OBSIDIAN_TEMPLATES if found[tid].definition.confirm}
    assert confirmed == {"obsidian_update_note", "obsidian_delete_note"}
    assert found["obsidian_create_note"].definition.create_only is True
    assert found["obsidian_append_daily_note"].definition.body_format == "text"
    assert found["obsidian_create_note"].definition.body_format == "text"
    assert found["obsidian_update_note"].definition.body_format == "obsidian_update"
    assert "Daily notes" in " ".join(found["obsidian_append_daily_note"].checklist)


async def test_append_to_daily_note_sends_plain_markdown(owner, fake_provider):  # AC-12
    await connect(owner, fake_provider)
    tool = await from_template(owner, "obsidian_append_daily_note")
    text = 'Ana said "Tuesday\\afternoon" {braces}'
    out = await try_tool(owner, tool["id"], {"text": text})
    assert out["ok"] is True and out["status"] == 204, out
    sent = fake_provider.state.requests[-1]
    assert (sent.method, sent.raw_path) == ("POST", "/periodic/daily/")
    assert sent.headers["content-type"] == "text/markdown"
    assert sent.body == f"\n{text}\n"  # plain text, not JSON-escaped (plan DD-8)
    assert sent.headers["authorization"] == f"Bearer {OBSIDIAN_KEY}"


async def test_create_note_never_overwrites(owner, fake_provider):  # integrations AC-12 (DD-9)
    await connect(owner, fake_provider)
    tool = await from_template(owner, "obsidian_create_note")
    args = {"note_path": "Clients/Ana Lee", "content": "# Ana Lee\n\nPrefers mornings.\n"}
    out = await try_tool(owner, tool["id"], args)
    assert out["ok"] is True, out
    check, put = fake_provider.state.requests[-2:]
    assert (check.method, check.raw_path) == ("GET", "/vault/Clients/Ana%20Lee.md")
    assert (put.method, put.raw_path) == ("PUT", "/vault/Clients/Ana%20Lee.md")
    assert put.body == args["content"] and put.headers["content-type"] == "text/markdown"
    assert fake_provider.state.notes["Clients/Ana Lee.md"] == args["content"]

    again = await try_tool(owner, tool["id"], {**args, "content": "overwritten"})
    assert again["ok"] is False and again["status"] == "invalid"
    assert "already exists" in again["error"]
    assert fake_provider.state.requests[-1].method == "GET"  # no second PUT
    assert fake_provider.state.notes["Clients/Ana Lee.md"] == args["content"]


async def test_search_notes_returns_paths_and_snippets(owner, fake_provider):  # AC-12
    await connect(owner, fake_provider)
    fake_provider.state.notes = {
        "FAQ/Opening hours.md": "We are open Monday to Friday, 8 am to 6 pm.",
        "FAQ/Parking.md": "Park behind the clinic.",
    }
    tool = await from_template(owner, "obsidian_search_notes")
    out = await try_tool(owner, tool["id"], {"query": "Monday & Friday?"})
    sent = fake_provider.state.requests[-1]
    assert (sent.method, sent.path) == ("POST", "/search/simple/")
    assert sent.query == {"query": "Monday & Friday?", "contextLength": "120"}
    assert out["ok"] is True and out["body"] == []  # the phrase is not in the notes
    out = await try_tool(owner, tool["id"], {"query": "monday"})
    assert [m["filename"] for m in out["body"]] == ["FAQ/Opening hours.md"]
    assert "Monday to Friday" in out["body"][0]["matches"][0]["context"]


async def test_read_note_returns_its_markdown(owner, fake_provider):  # integrations AC-12
    await connect(owner, fake_provider)
    fake_provider.state.notes["FAQ/Hours #1.md"] = "# Hours\n"
    tool = await from_template(owner, "obsidian_read_note")
    out = await try_tool(owner, tool["id"], {"note_path": "FAQ/Hours #1.md"})
    assert out["ok"] is True and out["body"] == "# Hours\n", out
    sent = fake_provider.state.requests[-1]
    assert (sent.method, sent.raw_path) == ("GET", "/vault/FAQ/Hours%20%231.md")
    assert sent.headers["accept"] == "text/markdown"
    missing = await try_tool(owner, tool["id"], {"note_path": "Nope"})
    assert missing["ok"] is False and missing["status"] == 404


async def test_update_note_appends_inserts_under_a_heading_or_replaces(
    owner, fake_provider
):  # integrations AC-12
    await connect(owner, fake_provider)
    notes = fake_provider.state.notes
    notes["Calls.md"] = "# Calls\n\n## Today\n- one\n\n## Later\n- three\n"
    tool = await from_template(owner, "obsidian_update_note")
    assert tool["definition"]["confirm"] is True

    out = await try_tool(
        owner, tool["id"], {"note_path": "Calls", "mode": "append", "content": "- four"}
    )
    assert out["ok"] is True, out
    sent = fake_provider.state.requests[-1]
    assert (sent.method, sent.raw_path, sent.body) == ("POST", "/vault/Calls.md", "\n- four\n")
    assert sent.headers["content-type"].startswith("text/markdown")
    assert out["request"]["method"] == "POST"
    assert notes["Calls.md"].endswith("- three\n\n- four\n")

    under = {"note_path": "Calls", "mode": "under_heading", "heading": "Today", "content": "- two"}
    out = await try_tool(owner, tool["id"], under)
    assert out["ok"] is True, out
    sent = fake_provider.state.requests[-1]
    assert (sent.method, sent.raw_path) == ("PATCH", "/vault/Calls.md")
    assert sent.headers["operation"] == "append"
    assert sent.headers["target-type"] == "heading"
    assert sent.headers["target"] == "Today"
    assert "- one\n\n- two\n## Later" in notes["Calls.md"]

    no_heading = await try_tool(owner, tool["id"], {**under, "heading": ""})
    assert no_heading["ok"] is False and no_heading["status"] == "invalid"

    out = await try_tool(
        owner, tool["id"], {"note_path": "Calls", "mode": "replace", "content": "# Calls\n"}
    )
    assert out["ok"] is True, out
    sent = fake_provider.state.requests[-1]
    assert (sent.method, sent.body) == ("PUT", "# Calls\n")
    assert notes["Calls.md"] == "# Calls\n"


async def test_delete_note_is_confirmed_and_deletes(owner, fake_provider):  # integrations AC-12
    await connect(owner, fake_provider)
    fake_provider.state.notes["Inbox/Test note.md"] = "x"
    tool = await from_template(owner, "obsidian_delete_note")
    assert tool["definition"]["confirm"] is True
    out = await try_tool(owner, tool["id"], {"note_path": "Inbox/Test note.md"})
    assert out["ok"] is True, out
    sent = fake_provider.state.requests[-1]
    assert (sent.method, sent.raw_path) == ("DELETE", "/vault/Inbox/Test%20note.md")
    assert "Inbox/Test note.md" not in fake_provider.state.notes


@pytest.mark.parametrize(
    "note_path",
    ["../secret", "Notes/../../etc/passwd", "a..b", "/etc/passwd", "C:/notes", "a\\b", "a//b", ""],
)
async def test_unsafe_note_paths_are_refused_before_any_request(
    owner, fake_provider, note_path
):  # integrations AC-12 (plan DD-7)
    await connect(owner, fake_provider)
    tool = await from_template(owner, "obsidian_read_note")
    out = await try_tool(owner, tool["id"], {"note_path": note_path})
    assert out["ok"] is False and out["status"] == "invalid", out
    assert "note_path" in out["error"]
    assert fake_provider.state.requests == []


def test_note_paths_keep_slashes_and_get_md():  # integrations AC-12 (plan DD-7)
    assert normalise_note_path("Clients/Ana Lee") == "Clients/Ana Lee.md"
    assert normalise_note_path(" FAQ.md ") == "FAQ.md"
    assert normalise_note_path("Notes/Q&A?.MD") == "Notes/Q&A?.MD"
    assert encode_note_path("Clients/Ana Lee.md") == "Clients/Ana%20Lee.md"
    assert encode_note_path("Notes/Q&A?#.md") == "Notes/Q%26A%3F%23.md"
    with pytest.raises(InvalidNotePath):
        normalise_note_path("x/../y")


def test_base_url_cannot_be_replaced_by_an_argument():  # integrations AC-11
    tool = templates()["obsidian_read_note"].definition
    args = {"note_path": "FAQ", "connection.base_url": "https://evil.example"}
    variables = {"connection": {"base_url": "https://evil.example"}}
    url, _, _, _ = build_request(tool, args, variables, {}, base_url="https://vault.example.lan/")
    assert url == "https://vault.example.lan/vault/FAQ.md"


async def test_mock_and_confirm_first_work_for_obsidian_tools(owner, fake_provider):  # AC-12
    await connect(owner, fake_provider)
    tool = await from_template(owner, "obsidian_delete_note")
    definition = {**tool["definition"], "mock": {**tool["definition"]["mock"], "enabled": True}}
    res = await owner.patch(f"/v1/tools/{tool['id']}", json={"definition": definition})
    assert res.status_code == 200, res.text
    agent_id = await new_agent(owner, "blank")
    await attach(owner, agent_id, tool["id"])
    sid = await start(owner, agent_id)
    out = await call(owner, sid, tool["id"], {"note_path": "Inbox/Test"})
    assert out["ok"] is True and out.get("mock") is True, out
    assert fake_provider.state.requests == []
