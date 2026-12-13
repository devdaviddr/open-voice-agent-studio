import uuid

from sqlalchemy import update

from ovas_api.db import get_sessionmaker
from ovas_api.models import Membership, UserSession, Workspace

from .test_sessions import new_agent


async def second_workspace(client, signup, email: str) -> str:
    """Sign a client up, then move them into their own workspace.

    Sign-up with open_signup joins the first workspace, so a genuinely separate
    workspace has to be added and the session re-pointed at it (ADR-0002).
    """
    me = await signup(client, email)
    workspace = Workspace(name="Second workspace", open_signup=True)
    async with get_sessionmaker()() as db:
        db.add(workspace)
        await db.flush()
        user_id = uuid.UUID(me["id"])
        db.add(Membership(user_id=user_id, workspace_id=workspace.id, role="owner"))
        await db.execute(
            update(UserSession)
            .where(UserSession.user_id == user_id)
            .values(workspace_id=workspace.id)
        )
        await db.commit()
        return str(workspace.id)


def scripted(name: str, turns: list[str], **extra) -> dict:
    body = {"name": name, "mode": "text", "caller": {"kind": "scripted", "turns": turns}}
    return {**body, **extra}


async def create_scenario(c, agent_id: str, body: dict) -> dict:
    res = await c.post(f"/v1/agents/{agent_id}/scenarios", json=body)
    assert res.status_code == 201, res.text
    return res.json()


async def test_create_list_and_reload_scenarios(owner):  # evals AC-1, FR-1, FR-2
    agent_id = await new_agent(owner)
    scripted_id = await create_scenario(
        owner,
        agent_id,
        scripted(
            "Books a vet appointment",
            ["Hi, I need a vet for my dog.", "Tuesday morning is fine."],
            checks=[
                {"kind": "exact", "on": "outcome", "equals": "booked"},
                {"kind": "exact", "on": "variable", "name": "day", "equals": "tuesday"},
                {"kind": "exact", "on": "variable", "name": "notes", "present": False},
                {"kind": "exact", "on": "tool", "name": "calendar", "called": True},
                {"kind": "exact", "on": "node", "node_id": "extract", "visited": True},
                {"kind": "judged", "text": "The caller was welcomed politely."},
            ],
        ),
    )
    persona = await create_scenario(
        owner,
        agent_id,
        {
            "name": "Impatient caller",
            "caller": {
                "kind": "persona",
                "goal": "get a callback",
                "description": "in a hurry, asks twice",
                "max_turns": 4,
            },
        },
    )
    listed = (await owner.get(f"/v1/agents/{agent_id}/scenarios")).json()
    assert [s["name"] for s in listed] == ["Books a vet appointment", "Impatient caller"]
    assert listed[0]["caller"]["turns"][0] == "Hi, I need a vet for my dog."
    assert len(listed[0]["checks"]) == 6
    assert persona["mode"] == "text" and persona["audio_presets"] == []
    assert listed[1]["caller"]["max_turns"] == 4

    for created in (scripted_id, persona):
        reloaded = (await owner.get(f"/v1/agents/{agent_id}/scenarios/{created['id']}")).json()
        assert reloaded == created
        assert reloaded["agent_id"] == agent_id and reloaded["created_at"]

    voice = await create_scenario(
        owner,
        agent_id,
        {
            "name": "Phone band vet call",
            "mode": "voice",
            "caller": {"kind": "scripted", "turns": ["Hello?", "Can you book me in?"]},
            "audio_presets": ["phone_band", "noisy"],
            "caller_voice_id": "kokoro-emily",
        },
    )
    assert voice["audio_presets"] == ["phone_band", "noisy"]
    assert voice["caller_voice_id"] == "kokoro-emily"


async def test_edit_and_duplicate_a_scenario(owner):  # evals FR-1
    agent_id = await new_agent(owner)
    scenario = await create_scenario(owner, agent_id, scripted("Draft check", ["Ask for a quote."]))
    url = f"/v1/agents/{agent_id}/scenarios/{scenario['id']}"
    res = await owner.put(
        url,
        json={
            "name": "Quote check",
            "mode": "voice",
            "caller": {"kind": "scripted", "turns": ["Ask for a quote.", "Say yes."]},
            "checks": [{"kind": "exact", "on": "outcome", "equals": "quoted"}],
            "audio_presets": ["clean"],
            "caller_voice_id": "kokoro-emily",
        },
    )
    assert res.status_code == 200, res.text
    edited = res.json()
    assert edited["id"] == scenario["id"]
    assert edited["name"] == "Quote check" and edited["mode"] == "voice"
    assert edited["caller"]["turns"] == ["Ask for a quote.", "Say yes."]
    assert edited["audio_presets"] == ["clean"]

    copy = (await owner.post(f"{url}/duplicate")).json()
    assert copy["id"] != scenario["id"]
    assert copy["name"] == "Quote check (copy)"
    assert copy["caller"] == edited["caller"] and copy["checks"] == edited["checks"]
    assert copy["audio_presets"] == ["clean"] and copy["caller_voice_id"] == "kokoro-emily"

    assert (await owner.delete(url)).status_code == 204
    assert (await owner.get(url)).status_code == 404
    left = [s["id"] for s in (await owner.get(f"/v1/agents/{agent_id}/scenarios")).json()]
    assert left == [copy["id"]]


async def test_a_duplicate_name_is_cut_to_the_limit(owner):  # evals FR-1
    agent_id = await new_agent(owner)
    long_name = "n" * 120
    scenario = await create_scenario(
        owner,
        agent_id,
        {"name": long_name, "caller": {"kind": "persona", "goal": "chat", "max_turns": 30}},
    )
    copy = (await owner.post(f"/v1/agents/{agent_id}/scenarios/{scenario['id']}/duplicate")).json()
    assert copy["name"] == f"{long_name} (copy)"[:120] and len(copy["name"]) == 120
    assert copy["caller"]["max_turns"] == 30


async def test_voice_needs_scripted_turns_and_a_preset(owner):  # evals FR-10, FR-11
    agent_id = await new_agent(owner)
    res = await owner.post(
        f"/v1/agents/{agent_id}/scenarios",
        json={
            "name": "Voice persona",
            "mode": "voice",
            "caller": {"kind": "persona", "goal": "ask about refunds"},
            "audio_presets": ["clean"],
        },
    )
    assert res.status_code == 422
    assert "Voice scenarios use scripted turns." in res.text

    no_preset = await owner.post(
        f"/v1/agents/{agent_id}/scenarios",
        json={
            "name": "Voice without audio",
            "mode": "voice",
            "caller": {"kind": "scripted", "turns": ["Hello?"]},
        },
    )
    assert no_preset.status_code == 422 and "audio preset" in no_preset.text

    blank_turn = await owner.post(
        f"/v1/agents/{agent_id}/scenarios",
        json={"name": "Blank", "caller": {"kind": "scripted", "turns": ["  "]}},
    )
    assert blank_turn.status_code == 422

    bad_check = await owner.post(
        f"/v1/agents/{agent_id}/scenarios",
        json={
            "name": "Bad check",
            "caller": {"kind": "scripted", "turns": ["Hello?"]},
            "checks": [{"kind": "exact", "on": "outcome"}],
        },
    )
    assert bad_check.status_code == 422

    extra_field = await owner.post(
        f"/v1/agents/{agent_id}/scenarios",
        json={
            "name": "Extra field",
            "caller": {"kind": "scripted", "turns": ["Hello?"]},
            "checks": [{"kind": "exact", "on": "outcome", "equals": "booked", "weight": 2}],
        },
    )
    assert extra_field.status_code == 422

    bad_preset = await owner.post(
        f"/v1/agents/{agent_id}/scenarios",
        json={
            "name": "Bad preset",
            "mode": "voice",
            "caller": {"kind": "scripted", "turns": ["Hello?"]},
            "audio_presets": ["explosion"],
        },
    )
    assert bad_preset.status_code == 422
    assert (await owner.get(f"/v1/agents/{agent_id}/scenarios")).json() == []


async def test_text_scenarios_drop_audio_presets(owner):  # evals FR-1
    agent_id = await new_agent(owner)
    scenario = await create_scenario(
        owner,
        agent_id,
        scripted("Quiet check", ["One line."], audio_presets=["clean", "noisy"]),
    )
    assert scenario["audio_presets"] == []
    edited = (
        await owner.put(
            f"/v1/agents/{agent_id}/scenarios/{scenario['id']}",
            json={
                "name": "Quiet check",
                "mode": "text",
                "caller": {"kind": "persona", "goal": "chat"},
                "audio_presets": ["noisy"],
            },
        )
    ).json()
    assert edited["audio_presets"] == []


async def test_scenarios_are_scoped_to_a_workspace(owner, make_client, signup):  # evals NFR-4
    agent_id = await new_agent(owner)
    scenario = await create_scenario(owner, agent_id, scripted("Private", ["Secret line."]))

    other = make_client()
    workspace_id = await second_workspace(other, signup, "other@example.com")
    other_agent = await new_agent(other)
    theirs = await create_scenario(other, other_agent, scripted("Their check", ["Their line."]))
    assert theirs["agent_id"] == other_agent and workspace_id

    body = {"name": "Mine", "caller": {"kind": "scripted", "turns": ["Hi"]}}
    missing = f"/v1/agents/{agent_id}/scenarios/{scenario['id']}"
    assert (await other.get(f"/v1/agents/{agent_id}/scenarios")).status_code == 404
    assert (await other.get(missing)).status_code == 404
    assert (await other.put(missing, json=body)).status_code == 404
    assert (await other.delete(missing)).status_code == 404
    assert (await other.post(f"/v1/agents/{agent_id}/scenarios", json=body)).status_code == 404
    assert (await other.post(f"{missing}/duplicate")).status_code == 404
    assert (await owner.get(f"/v1/agents/{other_agent}/scenarios")).status_code == 404
    assert (
        await owner.get(f"/v1/agents/{other_agent}/scenarios/{theirs['id']}")
    ).status_code == 404

    # each workspace still sees only its own scenarios
    assert [s["id"] for s in (await owner.get(f"/v1/agents/{agent_id}/scenarios")).json()] == [
        scenario["id"]
    ]
    assert [s["id"] for s in (await other.get(f"/v1/agents/{other_agent}/scenarios")).json()] == [
        theirs["id"]
    ]
    await other.aclose()


async def test_a_scenario_is_scoped_to_its_agent(owner):  # evals NFR-4
    agent_a = await new_agent(owner, "blank")
    agent_b = await new_agent(owner, "receptionist")
    scenario = await create_scenario(owner, agent_a, scripted("A only", ["Line for A."]))
    assert (await owner.get(f"/v1/agents/{agent_b}/scenarios")).json() == []
    assert (await owner.get(f"/v1/agents/{agent_b}/scenarios/{scenario['id']}")).status_code == 404
    assert (
        await owner.delete(f"/v1/agents/{agent_b}/scenarios/{scenario['id']}")
    ).status_code == 404
    assert (
        await owner.put(
            f"/v1/agents/{agent_b}/scenarios/{scenario['id']}",
            json={"name": "Stolen", "caller": {"kind": "scripted", "turns": ["Hi"]}},
        )
    ).status_code == 404
