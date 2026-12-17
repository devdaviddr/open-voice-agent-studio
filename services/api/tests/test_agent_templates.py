"""v1-launch T-2 (#174): one template registry, and templates as bundles that bring knowledge
documents and scenarios (FR-1, FR-2, FR-5, FR-6; AC-1, AC-4)."""

import pytest

from ovas_api import jobs
from ovas_api.db import get_sessionmaker
from ovas_api.knowledge.embedding import HashEmbedder, set_embedder
from ovas_core.spec import blank_spec
from ovas_core.templates import TEMPLATES, KnowledgeDoc, Template

from .test_sessions import internal_headers


@pytest.fixture(autouse=True)
def fake_embedder():
    set_embedder(HashEmbedder())
    yield
    set_embedder(None)


async def create(c, template: str, name: str = "Riley") -> dict:
    res = await c.post("/v1/agents", json={"name": name, "template": template})
    assert res.status_code == 201, res.text
    return res.json()


async def draft_of(c, agent_id: str) -> dict:
    return (await c.get(f"/v1/agents/{agent_id}/draft")).json()["spec"]


async def test_template_list_offers_vet_clinic_beside_receptionist_and_blank(owner):  # T-2 FR-1
    res = await owner.get("/v1/agents/templates")
    assert res.status_code == 200, res.text
    listed = {t["id"]: t for t in res.json()}
    assert [t["id"] for t in res.json()] == ["receptionist", "vet_clinic", "blank"]
    assert listed["vet_clinic"]["name"] == "Vet clinic triage"
    assert listed["receptionist"]["name"] == "Dental receptionist"
    assert all(t["description"] for t in listed.values())


async def test_template_list_needs_a_signed_in_user(client):
    assert (await client.get("/v1/agents/templates")).status_code == 401


async def test_unknown_template_is_rejected(owner):
    res = await owner.post("/v1/agents", json={"name": "X", "template": "dentist"})
    assert res.status_code == 422
    assert "vet_clinic" in res.text


async def test_vet_agent_validates_with_three_paths(owner):  # v1-launch T-2 AC-1 FR-2
    agent = await create(owner, "vet_clinic")
    spec = await draft_of(owner, agent["id"])
    nodes = {n["id"]: n["type"] for n in spec["graph"]["nodes"]}
    assert nodes["route"] == "router"
    targets = {e["target"] for e in spec["graph"]["edges"] if e["source"] == "route"}
    assert targets == {"emergency_details", "booking_details", "question"}
    res = await owner.post(f"/v1/agents/{agent['id']}/validate", json=spec)
    assert res.json()["issues"] == []


async def test_clinic_document_is_added_once_across_two_creations(owner):  # T-2 AC-1 FR-6
    first = await create(owner, "vet_clinic", "Riley")
    second = await create(owner, "vet_clinic", "Riley 2")
    sources = (await owner.get("/v1/knowledge")).json()
    [doc] = TEMPLATES["vet_clinic"].knowledge
    assert [s["name"] for s in sources] == [doc.name]
    attached = [{"source_id": sources[0]["id"]}]
    assert (await draft_of(owner, first["id"]))["knowledge"] == attached
    assert (await draft_of(owner, second["id"]))["knowledge"] == attached


async def test_templates_without_knowledge_add_none(owner):  # v1-launch T-2 FR-6
    agent = await create(owner, "receptionist")
    assert (await owner.get("/v1/knowledge")).json() == []
    assert (await draft_of(owner, agent["id"]))["knowledge"] == []


async def test_saturday_hours_are_found_in_the_clinic_document(owner):  # v1-launch T-2 AC-4 FR-5
    agent = await create(owner, "vet_clinic")
    await jobs.run_pending(get_sessionmaker())
    [source] = (await owner.get("/v1/knowledge")).json()
    assert source["status"] == "ready", source
    sid = (await owner.post("/v1/sessions", json={"agent_id": agent["id"]})).json()["session_id"]
    hits = (
        await owner.post(
            f"/internal/sessions/{sid}/knowledge/search",
            json={"query": "What time do you open on Saturday?", "k": 1},
            headers=internal_headers(),
        )
    ).json()
    assert "Saturday: 9am to 1pm." in hits[0]["text"]


async def test_a_bundle_brings_its_scenarios(owner, monkeypatch):  # v1-launch T-2 (FR-7 later)
    scenario = {
        "name": "Asks the hours",
        "caller": {"kind": "scripted", "turns": ["When are you open?"]},
        "checks": [{"kind": "exact", "on": "outcome", "equals": "answered"}],
    }
    bundle = Template(
        id="bundle",
        name="Bundle",
        description="A test bundle.",
        build=blank_spec,
        knowledge=(KnowledgeDoc(name="faq.md", text="# FAQ\nWe open at 9am."),),
        scenarios=(scenario,),
    )
    monkeypatch.setitem(TEMPLATES, "bundle", bundle)
    agent = await create(owner, "bundle")
    [saved] = (await owner.get(f"/v1/agents/{agent['id']}/scenarios")).json()
    assert saved["name"] == "Asks the hours"
    assert saved["caller"] == scenario["caller"]
    assert saved["checks"] == scenario["checks"]
    assert saved["mode"] == "text"


async def test_vet_template_adds_three_voice_scenarios_on_phone_band(owner):  # v1-launch T-5
    agent = await create(owner, "vet_clinic")
    scenarios = (await owner.get(f"/v1/agents/{agent['id']}/scenarios")).json()
    spoken = [s for s in scenarios if s["mode"] == "voice"]
    assert len(spoken) == 3
    assert all(s["audio_presets"] == ["phone_band"] for s in spoken)
    assert all(s["caller"]["kind"] == "scripted" for s in spoken)
    call_types = {c["equals"] for s in spoken for c in s["checks"] if c.get("name") == "call_type"}
    assert call_types == {"emergency", "booking", "question"}


async def test_two_vet_agents_created_at_once_share_one_set_of_tools_and_one_document(owner):
    # 0.9.0 review: both creates used to see no tool yet, and the second insert broke the
    # workspace's unique tool name with a 500.
    import asyncio

    first, second = await asyncio.gather(
        owner.post("/v1/agents", json={"name": "Riley", "template": "vet_clinic"}),
        owner.post("/v1/agents", json={"name": "Riley 2", "template": "vet_clinic"}),
    )
    assert (first.status_code, second.status_code) == (201, 201), (first.text, second.text)
    tools = (await owner.get("/v1/tools")).json()
    names = sorted(t["definition"]["name"] for t in tools)
    assert names == sorted(set(names))
    assert len([t for t in tools if t.get("template") == "slack_post_message"]) == 1
    [doc] = TEMPLATES["vet_clinic"].knowledge
    sources = (await owner.get("/v1/knowledge")).json()
    assert len([s for s in sources if s["name"] == doc.name]) == 1
