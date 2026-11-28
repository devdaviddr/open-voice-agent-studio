"""Builder assistant threads, proposals and context (builder-assistant FR-4, FR-6, FR-10, FR-11)."""

from urllib.parse import parse_qs, urlparse

from ovas_api.config import get_settings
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
