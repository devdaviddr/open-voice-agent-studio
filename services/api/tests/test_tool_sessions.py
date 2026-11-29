"""Tools inside sessions: snapshots, the internal call endpoint, mock and versions (spec/tools)."""

from .test_sessions import internal_headers, new_agent
from .test_tools import SECRET, Recorder, make_tool


async def attach(c, agent_id: str, tool_id: str) -> None:
    draft = (await c.get(f"/v1/agents/{agent_id}/draft")).json()
    draft["spec"]["tools"].append({"kind": "workspace", "tool_id": tool_id})
    res = await c.put(f"/v1/agents/{agent_id}/draft", json=draft)
    assert res.status_code == 200, res.text


async def start(c, agent_id: str, target="draft", **body) -> str:
    res = await c.post("/v1/sessions", json={"agent_id": agent_id, "target": target, **body})
    assert res.status_code == 201, res.text
    return res.json()["session_id"]


async def call(c, sid: str, tool_id: str, arguments: dict, variables=None) -> dict:
    res = await c.post(
        f"/internal/sessions/{sid}/tools/{tool_id}/call",
        json={"arguments": arguments, "node_id": "main", "variables": variables},
        headers=internal_headers(),
    )
    assert res.status_code == 200, res.text
    return res.json()


async def test_session_calls_its_snapshot_of_the_tool(owner, server):  # tools AC-5, AC-12
    await owner.post("/v1/secrets", json={"name": "CRM_KEY", "value": SECRET})
    tool = await make_tool(
        owner,
        server + "/v1?email={{email}}&who={{caller.name}}",
        headers={"Authorization": "Bearer {{secrets.CRM_KEY}}"},
    )
    agent_id = await new_agent(owner, "blank")
    await attach(owner, agent_id, tool["id"])
    sid = await start(owner, agent_id)
    runtime = (await owner.get(f"/internal/sessions/{sid}", headers=internal_headers())).json()
    assert runtime["tools"][tool["id"]]["url"].endswith("/v1?email={{email}}&who={{caller.name}}")

    out = await call(owner, sid, tool["id"], {"email": "a@b.c"}, {"caller": {"name": "Ana"}})
    assert out["ok"] is True and out["mock"] is False
    assert Recorder.seen[0]["path"] == "/v1?email=a%40b.c&who=Ana"
    assert Recorder.seen[0]["headers"]["Authorization"] == f"Bearer {SECRET}"
    assert SECRET not in str(out)

    # Editing the tool does not change a session already running.
    edited = {**tool["definition"], "url": server + "/v2"}
    await owner.patch(f"/v1/tools/{tool['id']}", json={"definition": edited})
    await call(owner, sid, tool["id"], {"email": "a@b.c"})
    assert Recorder.seen[1]["path"].startswith("/v1?")


async def test_published_versions_keep_their_tools(owner, server):  # tools AC-11
    tool = await make_tool(owner, server + "/old")
    agent_id = await new_agent(owner, "blank")
    await attach(owner, agent_id, tool["id"])
    assert (
        await owner.post(f"/v1/agents/{agent_id}/versions", json={"message": "v1"})
    ).status_code == 201
    await owner.patch(
        f"/v1/tools/{tool['id']}",
        json={"definition": {**tool["definition"], "url": server + "/new"}},
    )

    await call(owner, await start(owner, agent_id, target=1), tool["id"], {"email": "a"})
    await call(owner, await start(owner, agent_id), tool["id"], {"email": "a"})
    assert [r["path"] for r in Recorder.seen] == ["/old", "/new"]

    diff = (
        await owner.get(f"/v1/agents/{agent_id}/diff", params={"from": "1", "to": "draft"})
    ).json()
    tool_change = next(c for c in diff["changes"] if c["id"] == f"tool:{tool['id']}")
    assert tool_change["change"] == "changed"
    assert any(f["path"] == "url" for f in tool_change["fields"])

    # Deleting the tool flags the draft, while v1 keeps working from its copy.
    assert (await owner.delete(f"/v1/tools/{tool['id']}")).status_code == 204
    draft = (await owner.get(f"/v1/agents/{agent_id}/draft")).json()
    issues = (await owner.post(f"/v1/agents/{agent_id}/validate", json=draft["spec"])).json()
    assert "missing_tool" in [i["code"] for i in issues["issues"]]
    assert (await owner.post("/v1/sessions", json={"agent_id": agent_id})).status_code == 422
    v1 = await start(owner, agent_id, target=1)
    assert (await call(owner, v1, tool["id"], {"email": "a"}))["ok"] is True


async def test_mock_replaces_the_call_in_the_console(owner, server):  # tools AC-9
    mock = {"enabled": True, "status": 200, "body": {"slots": ["mock"]}}
    tool = await make_tool(owner, server + "/real", mock=mock)
    agent_id = await new_agent(owner, "blank")
    await attach(owner, agent_id, tool["id"])
    out = await call(owner, await start(owner, agent_id), tool["id"], {"email": "a"})
    assert out == {**out, "ok": True, "mock": True, "status": 200, "body": {"slots": ["mock"]}}
    assert Recorder.seen == []


async def test_call_reports_bad_arguments_and_missing_secrets(owner, server):
    tool = await make_tool(owner, server + "/x", headers={"X": "{{secrets.NOT_SET}}"})
    agent_id = await new_agent(owner, "blank")
    await attach(owner, agent_id, tool["id"])
    sid = await start(owner, agent_id)
    assert (await call(owner, sid, tool["id"], {}))["status"] == "invalid"
    missing = await call(owner, sid, tool["id"], {"email": "a"})
    assert missing["ok"] is False and "NOT_SET" in missing["error"]
    assert Recorder.seen == []
    unknown = await owner.post(
        f"/internal/sessions/{sid}/tools/nope/call",
        json={"arguments": {}},
        headers=internal_headers(),
    )
    assert unknown.status_code == 404
    no_key = await owner.post(
        f"/internal/sessions/{sid}/tools/{tool['id']}/call", json={"arguments": {}}
    )
    assert no_key.status_code == 403
