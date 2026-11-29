"""Builder assistant threads, proposals and context (builder-assistant FR-4, FR-6, FR-10, FR-11)."""

import uuid
from urllib.parse import parse_qs, urlparse

from sqlalchemy import select, update

from ovas_api.config import get_settings
from ovas_api.crypto import encrypt
from ovas_api.db import get_sessionmaker
from ovas_api.models import Agent, AssistantProposal, Connection, OAuthApp
from ovas_api.tools.templates import templates
from ovas_core.tokens import verify_session

from .test_sessions import internal_headers, new_agent


async def thread(c, agent_id):
    res = await c.get(f"/v1/agents/{agent_id}/assistant")
    assert res.status_code == 200, res.text
    return res.json()


async def propose(c, thread_id, spec, revision, **extra):
    body = {
        "base_revision": revision,
        "ops": [{"op": "x"}],
        "spec": spec,
        "summary": ["Changed"],
        **extra,
    }
    res = await c.post(
        f"/internal/assistant/threads/{thread_id}/proposals", json=body, headers=internal_headers()
    )
    assert res.status_code == 201, res.text
    return res.json()["id"]


async def test_threads_start_in_the_right_mode_per_user(owner, make_client, signup):  # FR-2, FR-10
    blank = await new_agent(owner, "blank")
    full = await new_agent(owner, "receptionist")
    t_blank, t_full = await thread(owner, blank), await thread(owner, full)
    assert t_blank["state"] == "interviewing" and t_full["state"] == "editing"
    assert t_blank["messages"] == [] and t_blank["open_proposal"] is None
    assert (await thread(owner, blank))["id"] == t_blank["id"]  # one thread per agent and user
    async with make_client() as member:
        await signup(member, "member@example.com")
        assert (await thread(member, blank))["id"] != t_blank["id"]


async def test_messages_and_clear(owner):  # builder-assistant AC-9
    agent_id = await new_agent(owner, "blank")
    t = await thread(owner, agent_id)
    msgs = [
        {"role": "user", "text": "A clinic"},
        {"role": "assistant", "text": "Who calls?", "quick_replies": ["You decide"]},
    ]
    res = await owner.post(
        f"/internal/assistant/threads/{t['id']}/messages",
        json={"messages": msgs, "state": "planned"},
        headers=internal_headers(),
    )
    assert res.status_code == 204
    again = await thread(owner, agent_id)
    assert [m["text"] for m in again["messages"]] == ["A clinic", "Who calls?"] and again[
        "state"
    ] == "planned"
    assert (await owner.delete(f"/v1/agents/{agent_id}/assistant")).status_code == 204
    cleared = await thread(owner, agent_id)
    assert cleared["messages"] == [] and cleared["state"] == "interviewing"


async def test_accept_returns_the_spec_and_creates_drafted_tools(owner):  # builder-assistant AC-3
    agent_id = await new_agent(owner, "blank")
    t = await thread(owner, agent_id)
    draft = (await owner.get(f"/v1/agents/{agent_id}/draft")).json()
    spec = draft["spec"]
    spec["tools"] = [*spec["tools"], {"kind": "workspace", "tool_id": "draft:find_slots"}]
    pid = await propose(
        owner,
        t["id"],
        spec,
        draft["revision"],
        drafted_tools=[{"name": "find_slots", "url": "https://cal.example.com"}],
    )
    assert (await thread(owner, agent_id))["open_proposal"]["id"] == pid
    res = await owner.post(f"/v1/agents/{agent_id}/assistant/proposals/{pid}/accept")
    assert res.status_code == 200, res.text
    body = res.json()
    tool_id = body["created_tools"]["find_slots"]
    assert {"kind": "workspace", "tool_id": tool_id} in body["spec"]["tools"]
    assert (await owner.get(f"/v1/tools/{tool_id}")).json()["definition"]["name"] == "find_slots"
    assert (
        await owner.post(f"/v1/agents/{agent_id}/assistant/proposals/{pid}/accept")
    ).status_code == 409
    assert (await thread(owner, agent_id))["open_proposal"] is None
    # The draft itself is untouched until the studio saves the returned spec.
    assert (await owner.get(f"/v1/agents/{agent_id}/draft")).json()["revision"] == draft["revision"]


async def test_a_proposal_goes_stale_when_the_draft_moves(owner):  # builder-assistant AC-5
    agent_id = await new_agent(owner, "blank")
    t = await thread(owner, agent_id)
    draft = (await owner.get(f"/v1/agents/{agent_id}/draft")).json()
    pid = await propose(owner, t["id"], draft["spec"], draft["revision"])
    draft["spec"]["settings"]["prompt"] = "Edited by hand"
    assert (await owner.put(f"/v1/agents/{agent_id}/draft", json=draft)).status_code == 200
    res = await owner.post(f"/v1/agents/{agent_id}/assistant/proposals/{pid}/accept")
    assert res.status_code == 409 and res.json()["current_revision"] == draft["revision"] + 1
    assert (await thread(owner, agent_id))["open_proposal"] is None


async def test_new_proposals_supersede_and_reject_works(owner):
    agent_id = await new_agent(owner, "blank")
    t = await thread(owner, agent_id)
    draft = (await owner.get(f"/v1/agents/{agent_id}/draft")).json()
    first = await propose(owner, t["id"], draft["spec"], draft["revision"])
    second = await propose(owner, t["id"], draft["spec"], draft["revision"])
    assert (await thread(owner, agent_id))["open_proposal"]["id"] == second
    stale = await owner.post(f"/v1/agents/{agent_id}/assistant/proposals/{first}/accept")
    assert stale.status_code == 409 and "stale" in stale.json()["detail"]
    assert (
        await owner.post(f"/v1/agents/{agent_id}/assistant/proposals/{second}/reject")
    ).status_code == 204
    assert (await thread(owner, agent_id))["open_proposal"] is None


async def test_stream_token_and_internal_guard(owner):
    agent_id = await new_agent(owner, "blank")
    t = await thread(owner, agent_id)
    url = urlparse(
        (await owner.post(f"/v1/agents/{agent_id}/assistant/session")).json()["stream_url"]
    )
    assert url.path == f"/rt/v1/assistant/{t['id']}/stream"
    assert (
        verify_session(parse_qs(url.query)["token"][0], get_settings().internal_key)
        == f"assistant:{t['id']}"
    )
    assert (await owner.get(f"/internal/assistant/threads/{t['id']}")).status_code == 403


async def test_context_carries_no_secret_values(owner, monkeypatch):  # builder-assistant AC-10
    monkeypatch.setattr(get_settings(), "secret_key", "test-secret-key")
    await owner.post("/v1/secrets", json={"name": "CRM_KEY", "value": "sk-very-secret"})
    await owner.post(
        "/v1/tools",
        json={
            "definition": {
                "name": "crm",
                "description": "Look up",
                "url": "https://crm.example.com",
                "headers": {"Authorization": "Bearer {{secrets.CRM_KEY}}"},
            }
        },
    )
    agent_id = await new_agent(owner, "receptionist")
    t = await thread(owner, agent_id)
    res = await owner.get(f"/internal/assistant/threads/{t['id']}", headers=internal_headers())
    assert res.status_code == 200
    assert "sk-very-secret" not in res.text and "CRM_KEY" not in res.text
    body = res.json()
    assert [tool["name"] for tool in body["tools"]] == ["crm"]
    assert body["revision"] == 1 and body["state"] == "editing"


# --- integrations: templates and connections (spec/integrations FR-8, FR-9) -----------------

NOTION_TOOL = {
    "name": "notion_add_page",
    "description": "Log the call as a page in a Notion database.",
    "parameters": {
        "type": "object",
        "properties": {"title": {"type": "string"}},
        "required": ["title"],
    },
    "method": "POST",
    "url": "https://api.notion.com/v1/pages",
    "body": '{"properties": {"Name": {"title": [{"text": {"content": "{{title}}"}}]}}}',
    "auth": {"connection": "notion"},
}
DRAFT_REF = {"kind": "workspace", "tool_id": "draft:notion_add_page"}


async def _workspace_id(agent_id: str) -> uuid.UUID:
    async with get_sessionmaker()() as db:
        ws = await db.scalar(select(Agent.workspace_id).where(Agent.id == uuid.UUID(agent_id)))
        assert ws is not None
        return ws


async def _connect(workspace_id: uuid.UUID, provider: str, status: str = "connected") -> None:
    async with get_sessionmaker()() as db:
        db.add(
            Connection(
                workspace_id=workspace_id,
                provider=provider,
                account="ana@clinic.example",
                scopes=[],
                access_token_encrypted=encrypt("at-very-secret"),
                refresh_token_encrypted=encrypt("rt-very-secret"),
                status=status,
            )
        )
        await db.commit()


def _log_call_spec(spec: dict) -> dict:
    """The receptionist with a Notion Tool call node, step tool list and agent tool (drafted)."""
    spec["tools"] = [*spec["tools"], DRAFT_REF]
    for node in spec["graph"]["nodes"]:
        if node["id"] == "confirm":
            node["data"]["tools"] = [DRAFT_REF]
    spec["graph"]["nodes"].append(
        {
            "id": "ast-log-call",
            "type": "tool_call",
            "position": {"x": 900, "y": 0},
            "data": {"label": "Log the call", "tool": DRAFT_REF, "args": {"title": "caller.name"}},
        }
    )
    spec["graph"]["edges"].append(
        {"id": "e-log", "source": "ast-log-call", "target": "booked", "order": 1}
    )
    return spec


async def test_accept_creates_template_tools_and_rewrites_every_draft_ref(
    owner,
):  # integrations AC-8
    agent_id = await new_agent(owner, "receptionist")
    t = await thread(owner, agent_id)
    draft = (await owner.get(f"/v1/agents/{agent_id}/draft")).json()
    pid = await propose(
        owner,
        t["id"],
        _log_call_spec(draft["spec"]),
        draft["revision"],
        drafted_tools=[NOTION_TOOL],
        needs_connections=["notion"],
    )
    res = await owner.post(f"/v1/agents/{agent_id}/assistant/proposals/{pid}/accept")
    assert res.status_code == 200, res.text
    body = res.json()
    tool_id = body["created_tools"]["notion_add_page"]
    ref = {"kind": "workspace", "tool_id": tool_id}
    spec = body["spec"]
    nodes = {n["id"]: n for n in spec["graph"]["nodes"]}
    assert ref in spec["tools"] and DRAFT_REF not in spec["tools"]
    assert nodes["confirm"]["data"]["tools"] == [ref]
    assert nodes["ast-log-call"]["data"]["tool"] == ref
    assert "draft:" not in res.text
    created = (await owner.get(f"/v1/tools/{tool_id}")).json()["definition"]
    assert created["auth"] == {"connection": "notion"} and created["url"] == NOTION_TOOL["url"]
    # The stored proposal keeps its draft refs; only the returned spec changes.
    async with get_sessionmaker()() as db:
        stored = await db.get(AssistantProposal, uuid.UUID(pid))
        assert stored and DRAFT_REF in stored.spec["tools"]


async def test_a_proposal_needing_an_unconnected_provider_says_so(
    owner, monkeypatch
):  # integrations AC-9
    monkeypatch.setattr(get_settings(), "secret_key", "test-secret-key")
    agent_id = await new_agent(owner, "receptionist")
    t = await thread(owner, agent_id)
    draft = (await owner.get(f"/v1/agents/{agent_id}/draft")).json()
    await propose(
        owner,
        t["id"],
        _log_call_spec(draft["spec"]),
        draft["revision"],
        drafted_tools=[NOTION_TOOL],
    )
    assert (await thread(owner, agent_id))["open_proposal"]["needs_connections"] == ["notion"]
    ws = await _workspace_id(agent_id)
    await _connect(ws, "notion", status="needs_reconnect")
    assert (await thread(owner, agent_id))["open_proposal"]["needs_connections"] == ["notion"]
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Connection)
            .where(Connection.workspace_id == ws, Connection.provider == "notion")
            .values(status="connected")
        )
        await db.commit()
    assert (await thread(owner, agent_id))["open_proposal"]["needs_connections"] == []


async def test_existing_connected_tools_in_a_proposal_count_too(owner):  # integrations AC-9
    tool = await owner.post("/v1/tools", json={"definition": NOTION_TOOL})
    assert tool.status_code in (200, 201), tool.text
    tool_id = tool.json()["id"]
    agent_id = await new_agent(owner, "receptionist")
    t = await thread(owner, agent_id)
    draft = (await owner.get(f"/v1/agents/{agent_id}/draft")).json()
    spec = draft["spec"]
    spec["tools"] = [*spec["tools"], {"kind": "workspace", "tool_id": tool_id}]
    await propose(owner, t["id"], spec, draft["revision"])
    assert (await thread(owner, agent_id))["open_proposal"]["needs_connections"] == ["notion"]


async def test_context_lists_connections_and_templates_without_secrets(
    owner, monkeypatch
):  # integrations AC-9
    monkeypatch.setattr(get_settings(), "secret_key", "test-secret-key")
    agent_id = await new_agent(owner, "receptionist")
    ws = await _workspace_id(agent_id)
    async with get_sessionmaker()() as db:
        db.add(
            OAuthApp(
                workspace_id=ws,
                provider="google",
                client_id="cid-not-for-the-llm",
                client_secret_encrypted=encrypt("cs-very-secret"),
            )
        )
        await db.commit()
    await _connect(ws, "google")
    await owner.post(
        "/v1/tools",
        json={"definition": {**NOTION_TOOL, "name": "log_in_notion"}},
    )
    t = await thread(owner, agent_id)
    res = await owner.get(f"/internal/assistant/threads/{t['id']}", headers=internal_headers())
    assert res.status_code == 200, res.text
    for secret in ("at-very-secret", "rt-very-secret", "cs-very-secret", "cid-not-for-the-llm"):
        assert secret not in res.text
    assert "ana@clinic.example" not in res.text
    body = res.json()
    assert body["connections"] == [
        {"provider": "google", "status": "connected"},
        {"provider": "notion", "status": "not_connected"},
        {"provider": "obsidian", "status": "not_connected"},  # integrations AC-13
    ]
    gallery = templates()
    assert [x["id"] for x in body["templates"]] == list(gallery)
    for item in body["templates"]:
        definition = gallery[item["id"]].definition
        assert item["tool_name"] == definition.name
        assert item["connection"] == (definition.auth.connection if definition.auth else None)
        assert set(item) == {
            "id", "tool_name", "title", "service", "summary", "connection", "parameters"
        }  # fmt: skip
    assert set(body["template_tools"]) == set(gallery)
    assert {x["name"]: x["connection"] for x in body["tools"]} == {"log_in_notion": "notion"}
