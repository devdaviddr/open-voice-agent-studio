"""Integration gallery and tool stats (spec/tools FR-4, FR-5)."""

from ovas_api.tools.templates import ORDER, templates
from ovas_core.tools import secret_names

from .test_sessions import internal_headers, new_agent


def test_every_template_is_a_complete_tool():  # tools AC-4
    found = templates()
    assert list(found) == ORDER
    for t in found.values():
        used = secret_names(t.definition)
        assert {s.name for s in t.secrets} == used, t.id
        assert t.checklist and t.summary and t.service
        if t.id != "blank_webhook":
            assert t.definition.description, t.id
            # Obsidian tools call the workspace's saved address (integrations FR-11).
            base = "{{connection.base_url}}/" if t.service == "Obsidian" else "https://"
            assert t.definition.url.startswith(base) and len(t.definition.url) > len(base), t.id
            assert t.definition.parameters["properties"], t.id
            assert t.definition.mock is not None and t.docs_url, t.id
    assert found["calcom_book_slot"].definition.confirm
    assert found["twilio_send_sms"].definition.confirm


async def test_add_from_the_gallery(owner):  # tools AC-4
    listed = (await owner.get("/v1/tools/templates")).json()
    assert [t["id"] for t in listed] == ORDER
    first = await owner.post("/v1/tools/from-template", json={"template": "calcom_find_slots"})
    assert first.status_code == 201
    tool = first.json()
    assert (
        tool["template"] == "calcom_find_slots"
        and tool["definition"]["name"] == "calcom_find_slots"
    )
    assert tool["missing_secrets"] == ["CALCOM_API_KEY"]
    again = (
        await owner.post("/v1/tools/from-template", json={"template": "calcom_find_slots"})
    ).json()
    assert again["definition"]["name"] == "calcom_find_slots_2"
    assert (
        await owner.post("/v1/tools/from-template", json={"template": "nope"})
    ).status_code == 404


async def test_stats_count_live_calls_per_tool(owner):  # tools FR-5
    agent_id = await new_agent(owner, "blank")
    sid = (await owner.post("/v1/sessions", json={"agent_id": agent_id})).json()["session_id"]

    def result(tool_id, ok, ms, mock=False):
        return {
            "type": "tool_result",
            "payload": {
                "tool_id": tool_id,
                "ok": ok,
                "latency_ms": ms,
                "mock": mock,
                "status": 200,
            },
        }

    events = [
        result("t1", True, 100),
        result("t1", True, 300),
        result("t1", False, 8000),
        result("t1", True, 5, mock=True),  # mocks are not usage
        result("t2", True, 50),
        {"type": "tool_result", "payload": {"name": "end_session", "result": {"ok": True}}},
    ]
    await owner.post(f"/internal/sessions/{sid}/events", json=events, headers=internal_headers())
    stats = (await owner.get("/v1/tools/stats")).json()
    assert stats == {
        "t1": {"calls": 3, "failures": 1, "median_ms": 300},
        "t2": {"calls": 1, "failures": 0, "median_ms": 50},
    }
    assert (await owner.get("/v1/tools/stats", params={"days": 0})).status_code == 422
