"""v1-launch T-4 (#176): a routine call is booked in Cal.com (FR-4, FR-8, NFR-1; AC-9).

The vet template brings the gallery's two Cal.com tools. A scripted engine session runs through
the API's internal endpoints, as the runtime does, with the tools pointed at a local test receiver
that answers like Cal.com's API.
"""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx
import pytest

from ovas_api.config import get_settings
from ovas_api.tools.templates import templates
from ovas_core.engine import TextSession
from ovas_core.spec import AgentSpec
from ovas_core.templates import CALCOM_BOOK, CALCOM_FIND
from ovas_core.testing import FakeLlm
from ovas_core.tools import WebhookTool

from .test_sessions import internal_headers

API_KEY = "cal_live_never-show-this-key"
EVENT_TYPE_ID = 4242
TUESDAY = ["2027-01-04T22:00:00.000Z", "2027-01-04T23:00:00.000Z", "2027-01-05T03:00:00.000Z"]
BELLA = {
    "call_type": "booking",
    "pet.name": "Bella",
    "visit_reason": "vaccinations",
    "preferred_date": "2027-01-05",
    "caller.name": "Sam Lee",
    "caller.phone": "0400 333 444",
    "booking.choice": "2",
    "caller.email": "sam@example.com",
}
GALLERY = {"calcom_find_slots": CALCOM_FIND, "calcom_book_slot": CALCOM_BOOK}


class FakeCalcom(BaseHTTPRequestHandler):
    """Answers like api.cal.com: free slots for GET /v2/slots, a booking for POST /v2/bookings."""

    seen: list[dict] = []

    def _handle(self) -> None:
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length).decode() if length else ""
        FakeCalcom.seen.append(
            {"method": self.command, "path": self.path, "headers": dict(self.headers), "body": body}
        )
        if self.command == "GET" and self.path.startswith("/v2/slots"):
            status = 200
            payload: dict[str, Any] = {
                "status": "success",
                "data": {"2027-01-05": [{"start": s} for s in TUESDAY]},
            }
        elif self.command == "POST" and self.path == "/v2/bookings":
            start = json.loads(body)["start"]
            status = 201
            payload = {
                "status": "success",
                "data": {"id": 99, "start": start, "status": "accepted"},
            }
        else:
            status, payload = 404, {"status": "error"}
        raw = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    do_GET = do_POST = _handle

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture
def calcom(monkeypatch) -> Iterator[str]:
    FakeCalcom.seen = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeCalcom)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setattr(get_settings(), "tool_allowed_hosts", ["127.0.0.1"])
    monkeypatch.setattr(get_settings(), "secret_key", "test-secret-key")
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


async def create_vet(c: httpx.AsyncClient, name: str = "Riley") -> str:
    res = await c.post("/v1/agents", json={"name": name, "template": "vet_clinic"})
    assert res.status_code == 201, res.text
    return res.json()["id"]


async def draft_of(c: httpx.AsyncClient, agent_id: str) -> dict:
    return (await c.get(f"/v1/agents/{agent_id}/draft")).json()["spec"]


async def calcom_tools(c: httpx.AsyncClient) -> dict[str, dict]:
    """The workspace's tools made from the gallery's Cal.com templates, by gallery id."""
    tools = (await c.get("/v1/tools")).json()
    found = [t for t in tools if t["template"] in GALLERY]
    assert len(found) == len({t["template"] for t in found}), "one tool per gallery template"
    return {t["template"]: t for t in found}


def node(spec: dict, node_id: str) -> dict:
    return next(n for n in spec["graph"]["nodes"] if n["id"] == node_id)


async def point_at(c: httpx.AsyncClient, receiver: str) -> None:
    """Send the Cal.com tools to the test receiver instead of api.cal.com; nothing else changes."""
    for tool in (await calcom_tools(c)).values():
        url = tool["definition"]["url"].replace("https://api.cal.com", receiver)
        res = await c.patch(
            f"/v1/tools/{tool['id']}", json={"definition": {**tool["definition"], "url": url}}
        )
        assert res.status_code == 200, res.text


async def set_event_type(c: httpx.AsyncClient, agent_id: str, event_type_id: int) -> None:
    """What the builder does once: set the Cal.com event type in the Start step."""
    draft = (await c.get(f"/v1/agents/{agent_id}/draft")).json()
    node(draft["spec"], "start")["data"]["set"]["calcom.event_type_id"] = str(event_type_id)
    res = await c.put(f"/v1/agents/{agent_id}/draft", json=draft)
    assert res.status_code == 200, res.text


async def booking_call(
    c: httpx.AsyncClient, agent_id: str, llm: FakeLlm, *lines: str
) -> tuple[str, TextSession, list[dict[str, Any]]]:
    """A console text call, run like the runtime runs it: the engine against the API."""
    res = await c.post("/v1/sessions", json={"agent_id": agent_id})
    assert res.status_code == 201, res.text
    sid = res.json()["session_id"]
    runtime = (await c.get(f"/internal/sessions/{sid}", headers=internal_headers())).json()
    events: list[dict[str, Any]] = []

    async def emit(kind: str, payload: dict[str, Any]) -> None:
        events.append({"type": kind, "payload": payload})

    async def call_tool(tool_id: str, arguments: dict[str, Any], node_id: str) -> dict[str, Any]:
        res = await c.post(
            f"/internal/sessions/{sid}/tools/{tool_id}/call",
            json={"arguments": arguments, "node_id": node_id, "variables": session.variables},
            headers=internal_headers(),
        )
        assert res.status_code == 200, res.text
        return res.json()

    session = TextSession(
        spec=AgentSpec.model_validate(runtime["spec"]),
        llm=llm,
        emit=emit,
        default_model="test-model",
        tools={i: WebhookTool.model_validate(d) for i, d in runtime["tools"].items()},
        call_tool=call_tool,
    )
    await session.start()
    for line in lines:
        await session.user_message(line)
    stored = await c.post(
        f"/internal/sessions/{sid}/events", json=events, headers=internal_headers()
    )
    assert stored.status_code == 204, stored.text
    return sid, session, events


def results(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e["payload"] for e in events if e["type"] == "tool_result"]


async def test_vet_agent_brings_the_gallery_calcom_tools_once(owner):  # T-4 FR-4 NFR-1
    first = await create_vet(owner, "Riley")
    second = await create_vet(owner, "Riley 2")

    tools = await calcom_tools(owner)
    assert set(tools) == set(GALLERY)
    for gallery_id, tool in tools.items():
        gallery = templates()[gallery_id].definition
        mine = tool["definition"]
        assert mine["name"] == gallery.name
        assert (mine["url"], mine["headers"], mine["body"]) == (
            gallery.url,
            gallery.headers,
            gallery.body,
        )
        assert mine["parameters"] == gallery.parameters
        assert mine["wait_message"] == GALLERY[gallery_id].wait_message
        assert tool["missing_secrets"] == ["CALCOM_API_KEY"]
    for agent_id in (first, second):
        spec = await draft_of(owner, agent_id)
        for node_id, gallery_id in (
            ("booking_slots", "calcom_find_slots"),
            ("booking_book", "calcom_book_slot"),
        ):
            ref = {"kind": "workspace", "tool_id": tools[gallery_id]["id"]}
            assert node(spec, node_id)["data"]["tool"] == ref
        assert spec["tools"] == [
            {"kind": "builtin", "name": "end_session"},
            {"kind": "builtin", "name": "search_knowledge"},
        ]  # the booking runs only at its nodes, never at the LLM's choice
        # No real account values: the event type is a placeholder the builder replaces.
        assert node(spec, "start")["data"]["set"]["calcom.event_type_id"] == "0"
        issues = (await owner.post(f"/v1/agents/{agent_id}/validate", json=spec)).json()
        assert issues["issues"] == []


async def test_an_existing_gallery_calcom_tool_is_reused_as_it_is(owner):  # T-4 FR-4
    mine = await owner.post("/v1/tools/from-template", json={"template": "calcom_book_slot"})
    assert mine.status_code == 201, mine.text
    agent_id = await create_vet(owner)
    tools = await calcom_tools(owner)
    assert tools["calcom_book_slot"]["id"] == mine.json()["id"]
    book = node(await draft_of(owner, agent_id), "booking_book")
    assert book["data"]["tool"]["tool_id"] == mine.json()["id"]


async def test_booking_call_books_the_accepted_slot_in_calcom(owner, calcom):  # T-4 AC-9 FR-4
    created = await owner.post("/v1/secrets", json={"name": "CALCOM_API_KEY", "value": API_KEY})
    assert created.status_code == 201, created.text
    agent_id = await create_vet(owner)
    await set_event_type(owner, agent_id, EVENT_TYPE_ID)
    await point_at(owner, calcom)
    llm = FakeLlm(
        replies=[
            "On Tuesday I have 9am, 10am or 2pm. Which suits Bella?",
            "You're booked: Bella, Tuesday at 10am for her vaccinations.",
        ],
        choices=[1, 1, 1],  # triage: said why; offer: picked a time; read back: nothing else
        extract=lambda props: {k: BELLA.get(k, "") for k in props},
    )

    sid, session, events = await booking_call(
        owner,
        agent_id,
        llm,
        "I'd like to book Bella in for her vaccinations next Tuesday. I'm Sam Lee, 0400 333 444.",
        "The 10am one, please. My email is sam@example.com.",
        "Great, thanks. Bye!",
    )

    find, book = FakeCalcom.seen
    assert find["method"] == "GET"
    # The clinic's Tuesday in Melbourne, as UTC times (Cal.com reads a bare date as a UTC day).
    assert find["path"] == (
        f"/v2/slots?eventTypeId={EVENT_TYPE_ID}"
        "&start=2027-01-04T13%3A00%3A00Z&end=2027-01-05T12%3A59%3A59Z"
    )
    assert book["method"] == "POST" and book["path"] == "/v2/bookings"
    for sent in (find, book):
        assert sent["headers"]["Authorization"] == f"Bearer {API_KEY}"
    assert json.loads(book["body"]) == {
        "eventTypeId": EVENT_TYPE_ID,
        "start": TUESDAY[1],  # the second time offered, which the caller accepted
        "attendee": {
            "name": "Sam Lee",
            "email": "sam@example.com",
            "timeZone": "Australia/Melbourne",
        },
    }
    assert [r["ok"] for r in results(events)] == [True, True]
    assert session.variables["booking"]["start"] == TUESDAY[1]
    assert session.outcome == "booked"
    stored = (await owner.get(f"/v1/sessions/{sid}")).json()
    assert API_KEY not in json.dumps(stored)
    assert API_KEY not in json.dumps(await draft_of(owner, agent_id))


async def test_without_the_key_the_error_names_it_and_a_request_is_taken(  # T-4 FR-8
    owner, calcom
):
    agent_id = await create_vet(owner)
    await point_at(owner, calcom)
    llm = FakeLlm(
        replies=["So that's Bella for vaccinations on Tuesday; the clinic will call to confirm."],
        choices=[1, 1],  # triage: said why they call; request: confirmed
        extract=lambda props: {k: BELLA.get(k, "") for k in props},
    )

    _, session, events = await booking_call(
        owner,
        agent_id,
        llm,
        "I'd like to book Bella in for her vaccinations next Tuesday. I'm Sam Lee, 0400 333 444.",
        "Yes, that's right.",
    )

    assert FakeCalcom.seen == []
    [result] = results(events)
    assert result["ok"] is False and "CALCOM_API_KEY" in result["error"]
    visited = [e["payload"]["node_id"] for e in events if e["type"] == "node_enter"]
    assert "booking_confirm" in visited and "booking_book" not in visited
    assert session.outcome == "booking_requested"
