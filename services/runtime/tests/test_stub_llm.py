"""The stub LLM drives the real OpenAI-compatible adapter (as the end-to-end suite does)."""

import httpx
import pytest
from openai import AsyncOpenAI

from ovas_runtime.llm import OpenAICompatibleLlm

from . import stub_llm


@pytest.fixture
def llm():
    llm = OpenAICompatibleLlm(base_url="http://stub/v1", default_model="stub")
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=stub_llm.app))
    llm.client = AsyncOpenAI(base_url="http://stub/v1", api_key="x", http_client=http)
    return llm


async def test_streams_an_echo(llm):
    chunks = [
        c.text
        async for c in llm.stream(
            [{"role": "user", "content": "Hi there"}], model=None, temperature=0
        )
    ]
    assert "".join(t or "" for t in chunks) == "You said: Hi there"


async def test_routes_on_goodbye(llm):
    schema = {"type": "object", "properties": {"choice": {"type": "integer"}}}
    bye = await llm.json([{"role": "user", "content": "ok bye"}], model=None, schema=schema)
    stay = await llm.json([{"role": "user", "content": "tell me more"}], model=None, schema=schema)
    assert bye == {"choice": 1} and stay == {"choice": 0}


async def test_extracts_memory_and_recalls_it(llm):
    schema = {"type": "object", "properties": {"facts": {"type": "array"}}}
    found = await llm.json(
        [{"role": "user", "content": "Caller: my dog is called Rex"}], model=None, schema=schema
    )
    assert found == {"facts": ["Their dog is called Rex."]}
    system = (
        "Be kind.\n\nWhat you remember about this caller:\n- Their dog is called Rex.\n\nReply."
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": "Do you remember me?"},
    ]
    reply = "".join([c.text or "" async for c in llm.stream(messages, model=None, temperature=0)])
    assert reply == "Yes, I remember: Their dog is called Rex."


async def test_calls_a_workspace_tool_then_answers_from_it(llm):
    tools = [
        {
            "type": "function",
            "function": {"name": "end_session", "parameters": {"type": "object", "properties": {}}},
        },
        {
            "type": "function",
            "function": {
                "name": "find_slots",
                "parameters": {
                    "type": "object",
                    "properties": {"email": {"type": "string"}, "day": {"type": "string"}},
                    "required": ["email", "day"],
                },
            },
        },
    ]
    said = [{"role": "user", "content": "Any slots on Tuesday for ana@example.com?"}]
    chunks = [c async for c in llm.stream(said, model=None, temperature=0, tools=tools)]
    call = next(c.tool_call for c in chunks if c.tool_call)
    assert call.name == "find_slots"
    assert call.arguments == {"email": "ana@example.com", "day": "tuesday"}
    after = [
        *said,
        {
            "role": "tool",
            "tool_call_id": "x",
            "content": '{"ok": true, "result": {"slots": ["14:00"]}}',
        },
    ]
    reply = "".join(
        [c.text or "" async for c in llm.stream(after, model=None, temperature=0, tools=tools)]
    )
    assert reply.startswith("From the tool: ") and "14:00" in reply


async def test_drives_the_builder_assistant_loop(llm):
    from ovas_core.templates import receptionist
    from ovas_runtime.assistant import run_turn

    from .test_assistant import ctx

    result = await run_turn(llm, ctx(receptionist()), "Please also collect their email")
    assert result.proposal and result.proposal["issues"] == []
    step = await run_turn(llm, ctx(receptionist()), "Add a step called Billing")
    assert step.proposal and "Added Agent step 'Billing'" in step.proposal["summary"]


async def test_log_each_call_in_notion_adds_the_template_and_a_wired_node(llm):  # integrations AC-8
    from ovas_core.templates import receptionist
    from ovas_runtime.assistant import run_turn

    from .test_assistant import integrations_ctx

    result = await run_turn(llm, integrations_ctx(), "Log each call in Notion")
    p = result.proposal
    assert p and p["issues"] == [] and result.attempts == 1
    assert p["ops"][0] == {
        "op": "add_tool_from_template",
        "template": "notion_add_page",
        "name": None,
        "attach": False,
    }
    assert [t["name"] for t in p["drafted_tools"]] == ["notion_add_page"]
    nodes = {n["id"]: n for n in p["spec"]["graph"]["nodes"]}
    node = nodes["ast-log-call"]
    assert node["type"] == "tool_call"
    assert node["data"]["tool"] == {"kind": "workspace", "tool_id": "draft:notion_add_page"}
    assert node["data"]["args"] == {"title": "caller.name"}
    assert node["data"]["result_map"] == {"call.notion_page": "$.id"}
    edges = {(e["source"], e["target"]) for e in p["spec"]["graph"]["edges"]}
    assert ("confirm", "ast-log-call") in edges and ("ast-log-call", "booked") in edges
    assert ("confirm", "booked") not in edges
    assert p["needs_connections"] == ["notion"] and "Notion is not connected yet" in result.message
    assert receptionist().graph.nodes[0].id in nodes  # nothing else removed


async def test_append_each_call_to_my_daily_note_adds_the_obsidian_template(
    llm,
):  # integrations AC-13
    from ovas_core.templates import receptionist
    from ovas_runtime.assistant import run_turn

    from .test_assistant import obsidian_ctx

    result = await run_turn(llm, obsidian_ctx(), "Append each call to my daily note")
    p = result.proposal
    assert p and p["issues"] == [] and result.attempts == 1
    assert p["ops"][0] == {
        "op": "add_tool_from_template",
        "template": "obsidian_append_daily_note",
        "name": None,
        "attach": False,
    }
    nodes = {n["id"]: n for n in p["spec"]["graph"]["nodes"]}
    node = nodes["ast-daily-note"]
    assert node["data"]["tool"] == {
        "kind": "workspace",
        "tool_id": "draft:obsidian_append_daily_note",
    }
    assert node["data"]["args"] == {"text": "'Phone call logged by the voice agent'"}
    edges = {(e["source"], e["target"]) for e in p["spec"]["graph"]["edges"]}
    assert ("confirm", "ast-daily-note") in edges and ("ast-daily-note", "booked") in edges
    assert p["needs_connections"] == ["obsidian"]
    assert "Obsidian is not connected yet" in result.message
    assert receptionist().graph.nodes[0].id in nodes


async def test_stub_plays_the_obsidian_local_rest_api():  # integrations AC-13, NFR-5
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=stub_llm.app), base_url="http://stub"
    ) as http:
        await http.post("/_reset")
        key = {"Authorization": "Bearer fake-obsidian-api-key"}
        assert (await http.get("/")).json()["authenticated"] is False
        assert (await http.get("/", headers=key)).json()["authenticated"] is True
        assert (await http.post("/periodic/daily/", content="hi")).status_code == 401
        res = await http.post("/periodic/daily/", headers=key, content="\nCall from Ana\n")
        assert res.status_code == 204
        found = await http.post("/search/simple/?query=ana&contextLength=20", headers=key)
        assert found.json()[0]["filename"] == "Daily/2026-11-29.md"
        await http.post("/_reset")
    """The e2e stack's stub-llm doubles as fake Google: authorize, token, then a Calendar call."""
    import base64
    import hashlib
    from urllib.parse import parse_qs, urlsplit

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=stub_llm.app), base_url="http://stub"
    ) as http:
        assert (await http.get("/health")).json() == {"status": "ok"}  # the stub's own route
        verifier = "v" * 50
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        redirect = "http://localhost:5173/api/v1/connections/callback"
        auth = await http.get(
            "/o/oauth2/v2/auth",
            params={
                "response_type": "code",
                "client_id": "e2e-client",
                "redirect_uri": redirect,
                "state": "s1",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": "openid email",
            },
        )
        assert auth.status_code == 302
        back = urlsplit(auth.headers["location"])
        assert f"{back.scheme}://{back.netloc}{back.path}" == redirect
        query = parse_qs(back.query)
        assert query["state"] == ["s1"]
        token = await http.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "code": query["code"][0],
                "redirect_uri": redirect,
                "client_id": "e2e-client",
                "client_secret": "e2e-secret",
                "code_verifier": verifier,
            },
        )
        assert token.status_code == 200
        access = token.json()["access_token"]
        busy = await http.post(
            "/calendar/v3/freeBusy",
            json={"timeMin": "a", "timeMax": "b", "items": [{"id": "primary"}]},
            headers={"Authorization": f"Bearer {access}"},
        )
        assert busy.status_code == 200
        assert busy.json()["calendars"]["primary"]["busy"]
        refused = await http.post("/calendar/v3/freeBusy", json={})
        assert refused.status_code == 401
