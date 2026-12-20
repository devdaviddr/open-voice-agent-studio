import uuid
from urllib.parse import parse_qs, urlparse

from ovas_api.config import get_settings
from ovas_core.tokens import verify_session


async def new_agent(c, template="receptionist") -> str:
    return (await c.post("/v1/agents", json={"name": "Ava", "template": template})).json()["id"]


def internal_headers() -> dict:
    return {"x-internal-key": get_settings().internal_key}


async def test_start_draft_session_and_runtime_flow(owner):  # MVP AC-18
    agent_id = await new_agent(owner)
    res = await owner.post(
        "/v1/sessions", json={"agent_id": agent_id, "end_user_id": "ana", "variables": {"x": 1}}
    )
    assert res.status_code == 201, res.text
    started = res.json()
    url = urlparse(started["stream_url"])
    assert url.path == f"/rt/v1/sessions/{started['session_id']}/stream"
    token = parse_qs(url.query)["token"][0]
    assert verify_session(token, get_settings().internal_key) == started["session_id"]

    sid = started["session_id"]
    assert (await owner.get(f"/internal/sessions/{sid}")).status_code == 403
    runtime = (await owner.get(f"/internal/sessions/{sid}", headers=internal_headers())).json()
    assert runtime["end_user_id"] == "ana" and runtime["variables"] == {"x": 1}
    assert runtime["llm"]["model"] and "api_key" in runtime["llm"]

    events = [{"type": "node_enter", "payload": {"node_id": "start"}}]
    events.append({"type": "assistant_message", "payload": {"text": "Hi"}})
    await owner.post(f"/internal/sessions/{sid}/events", json=events, headers=internal_headers())
    await owner.post(
        f"/internal/sessions/{sid}/events",
        json=[{"type": "user_message", "payload": {"text": "Hello"}}],
        headers=internal_headers(),
    )
    await owner.post(
        f"/internal/sessions/{sid}/end",
        json={"outcome": "booked", "variables": {"x": 2}, "usage": {"turns": 1}},
        headers=internal_headers(),
    )
    detail = (await owner.get(f"/v1/sessions/{sid}")).json()
    assert [e["seq"] for e in detail["events"]] == [1, 2, 3]
    assert detail["events"][2]["payload"]["text"] == "Hello"
    assert detail["outcome"] == "booked" and detail["turns"] == 1
    assert detail["draft_revision"] == 1 and detail["version_number"] is None
    listed = (await owner.get("/v1/sessions", params={"agent_id": agent_id})).json()
    assert [s["id"] for s in listed] == [sid]


async def test_invalid_draft_cannot_be_tested(owner):
    agent_id = await new_agent(owner)
    draft = (await owner.get(f"/v1/agents/{agent_id}/draft")).json()
    draft["spec"]["graph"]["edges"] = []
    await owner.put(f"/v1/agents/{agent_id}/draft", json=draft)
    res = await owner.post("/v1/sessions", json={"agent_id": agent_id})
    assert res.status_code == 422 and res.json()["issues"]


async def test_live_target_needs_a_published_version(owner):
    agent_id = await new_agent(owner)
    assert (
        await owner.post("/v1/sessions", json={"agent_id": agent_id, "target": "live"})
    ).status_code == 422
    await owner.post(f"/v1/agents/{agent_id}/versions", json={"message": "v1"})
    res = await owner.post("/v1/sessions", json={"agent_id": agent_id, "target": "live"})
    sid = res.json()["session_id"]
    assert (await owner.get(f"/v1/sessions/{sid}")).json()["version_number"] == 1


async def test_delete_session(owner):
    agent_id = await new_agent(owner)
    sid = (await owner.post("/v1/sessions", json={"agent_id": agent_id})).json()["session_id"]
    assert (await owner.delete(f"/v1/sessions/{sid}")).status_code == 204
    assert (await owner.get(f"/v1/sessions/{sid}")).status_code == 404


async def test_t6_latency_view_and_p50_for_voice_session(owner):
    """FR-9: the latency view aggregates stored turn_latency events; p50 rides the list."""
    agent_id = await new_agent(owner)
    sid = (await owner.post("/v1/sessions", json={"agent_id": agent_id, "mode": "voice"})).json()[
        "session_id"
    ]
    turns = [
        {
            "speech_end_ts": 2.0,
            "first_audio_ts": 2.4,
            "stt_ms": 150.0,
            "llm_ms": 200.0,
            "pre_reply_ms": 120.0,
            "tts_ms": 50.0,
            "e2e_ms": 400.0,
        },
        {
            "speech_end_ts": 5.0,
            "first_audio_ts": 5.9,
            "stt_ms": 170.0,
            "llm_ms": 300.0,
            "tts_ms": 60.0,
            "e2e_ms": 900.0,
        },
        {
            "speech_end_ts": 8.0,
            "first_audio_ts": 8.65,
            "stt_ms": None,
            "llm_ms": 400.0,
            "tts_ms": 70.0,
            "e2e_ms": 650.0,
        },
    ]
    events: list[dict] = [{"type": "turn_latency", "payload": p} for p in turns]
    events.append({"type": "user_speaking", "payload": {"state": "started", "ts": 1.0}})
    events.append({"type": "speaking_started", "payload": {"ts": 2.4}})
    events.append({"type": "speaking_stopped", "payload": {"ts": 4.4}})
    res = await owner.post(
        f"/internal/sessions/{sid}/events", json=events, headers=internal_headers()
    )
    assert res.status_code == 204, res.text

    view = (await owner.get(f"/v1/sessions/{sid}/latency")).json()
    assert [t["e2e_ms"] for t in view["turns"]] == [400.0, 900.0, 650.0]
    assert view["turns"][2]["stt_ms"] is None and view["turns"][2]["llm_ms"] == 400.0
    assert view["turns"][0]["seq"] == 1 and view["turns"][2]["at"]
    # natural-call FR-5: the pre-reply time comes through; older events without it read as null.
    assert view["turns"][0]["pre_reply_ms"] == 120.0 and view["turns"][1]["pre_reply_ms"] is None
    assert view["p50_ms"] == 650.0  # nearest-rank p50 of [400, 650, 900]

    listed = (await owner.get("/v1/sessions", params={"agent_id": agent_id})).json()
    assert listed[0]["mode"] == "voice" and listed[0]["latency_p50_ms"] == 650.0

    detail = (await owner.get(f"/v1/sessions/{sid}")).json()
    assert detail["mode"] == "voice" and detail["latency_p50_ms"] == 650.0
    # The raw timeline still carries the speaking-state events for the breakdown.
    assert [e["type"] for e in detail["events"]][3:] == [
        "user_speaking",
        "speaking_started",
        "speaking_stopped",
    ]


async def test_t6_text_sessions_have_an_empty_latency_view(owner):
    """No turn_latency events means no invented numbers: empty turns, p50 None."""
    agent_id = await new_agent(owner)
    sid = (await owner.post("/v1/sessions", json={"agent_id": agent_id})).json()["session_id"]
    await owner.post(
        f"/internal/sessions/{sid}/events",
        json=[{"type": "user_message", "payload": {"text": "hi"}}],
        headers=internal_headers(),
    )
    view = (await owner.get(f"/v1/sessions/{sid}/latency")).json()
    assert view["turns"] == [] and view["p50_ms"] is None
    listed = (await owner.get("/v1/sessions", params={"agent_id": agent_id})).json()
    assert listed[0]["mode"] == "text" and listed[0]["latency_p50_ms"] is None


async def test_t6_latency_view_unknown_session_404s(owner):
    """Unknown ids 404 on the latency view like every session route (ADR-0002 scoping)."""
    assert (await owner.get(f"/v1/sessions/{uuid.uuid4()}/latency")).status_code == 404
