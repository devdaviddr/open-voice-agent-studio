"""v1-launch T-4 (#176): a routine call is booked in Cal.com (FR-4, FR-8; AC-9).

Engine text sessions with a scripted LLM and a fake Cal.com tool: the booking path finds free
slots, books the one the caller accepts and reads it back; without `CALCOM_API_KEY` the call ends
with a booking request instead.
"""

from typing import Any

from ovas_core.engine import TextSession, ToolCaller
from ovas_core.spec import AgentSpec, StartNode
from ovas_core.templates import (
    CALCOM_BOOK,
    CALCOM_FIND,
    SLACK_ALERT,
    TEMPLATES,
    bind_gallery_tools,
)
from ovas_core.testing import FakeLlm
from ovas_core.tools import WebhookTool

FIND_ID, BOOK_ID = "tool-find", "tool-book"
SLACK_ID = "tool-slack"
EVENT_TYPE_ID = 4242  # what the builder sets in the Start step

# The gallery tools' names and parameters (services/api/.../calcom_*.json); the API tests use
# the real definitions.
FIND = WebhookTool(
    name="calcom_find_slots",
    parameters={
        "type": "object",
        "properties": {
            "event_type_id": {"type": "integer"},
            "start": {"type": "string"},
            "end": {"type": "string"},
        },
        "required": ["event_type_id", "start", "end"],
    },
    wait_message=CALCOM_FIND.wait_message,
)
BOOK = WebhookTool(
    name="calcom_book_slot",
    method="POST",
    parameters={
        "type": "object",
        "properties": {
            "event_type_id": {"type": "integer"},
            "start": {"type": "string"},
            "name": {"type": "string"},
            "email": {"type": "string"},
            "time_zone": {"type": "string"},
        },
        "required": ["event_type_id", "start", "name", "email", "time_zone"],
    },
    wait_message=CALCOM_BOOK.wait_message,
)

TUESDAY = [
    "2027-01-04T22:00:00.000Z",
    "2027-01-04T23:00:00.000Z",
    "2027-01-05T03:00:00.000Z",
    "2027-01-05T04:00:00.000Z",
]
SLOTS = {"status": "success", "data": {"2027-01-05": [{"start": s} for s in TUESDAY]}}
BOOKED = {
    "status": "success",
    "data": {"id": 99, "uid": "bk-99", "start": TUESDAY[1], "status": "accepted"},
}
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
NO_KEY = "Secret CALCOM_API_KEY is not set in this workspace."


class Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    async def __call__(self, kind: str, payload: dict) -> None:
        self.events.append((kind, payload))

    def of(self, kind: str) -> list[dict]:
        return [p for k, p in self.events if k == kind]

    def visited(self) -> list[str]:
        return [p["node_id"] for p in self.of("node_enter")]


class FakeCalcom:
    """Answers the two Cal.com tools like the API's call endpoint does."""

    def __init__(self, key_set: bool = True) -> None:
        self.key_set = key_set
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, tool_id: str, arguments: dict[str, Any], node_id: str) -> dict:
        self.calls.append((tool_id, arguments))
        if not self.key_set:
            return {"ok": False, "status": "error", "latency_ms": 0, "error": NO_KEY}
        body = SLOTS if tool_id == FIND_ID else BOOKED
        return {"ok": True, "status": 200 if tool_id == FIND_ID else 201, "body": body}


def vet() -> AgentSpec:
    spec = TEMPLATES["vet_clinic"].build()
    bind_gallery_tools(
        spec,
        {
            SLACK_ALERT.gallery_id: SLACK_ID,
            CALCOM_FIND.gallery_id: FIND_ID,
            CALCOM_BOOK.gallery_id: BOOK_ID,
        },
    )
    start = next(n for n in spec.graph.nodes if isinstance(n, StartNode))
    start.data.set["calcom.event_type_id"] = str(EVENT_TYPE_ID)
    return spec


async def call(llm: FakeLlm, calcom: ToolCaller, *lines: str) -> tuple[TextSession, Recorder]:
    rec = Recorder()
    session = TextSession(
        spec=vet(),
        llm=llm,
        emit=rec,
        default_model="test-model",
        tools={FIND_ID: FIND, BOOK_ID: BOOK},
        call_tool=calcom,
    )
    await session.start()
    for line in lines:
        await session.user_message(line)
    return session, rec


def said(rec: Recorder) -> list[str]:
    return [p["text"] for p in rec.of("assistant_message")]


async def test_booking_call_books_the_slot_the_caller_accepted():  # v1-launch T-4 AC-9 FR-4
    llm = FakeLlm(
        replies=[
            "On Tuesday I have 9am, 10am, 2pm or 3pm. Which suits Bella?",
            "You're booked: Bella, Tuesday at 10am for her vaccinations.",
        ],
        choices=[1, 1, 1],  # triage: said why; offer: picked a time; read back: nothing else
        extract=lambda props: {k: BELLA.get(k, "") for k in props},
    )
    calcom = FakeCalcom()

    session, rec = await call(
        llm,
        calcom,
        "I'd like to book Bella in for her vaccinations next Tuesday. I'm Sam Lee, 0400 333 444.",
        "The 10am one, please. My email is sam@example.com.",
        "Great, thanks. Bye!",
    )

    assert calcom.calls == [
        # The clinic's own day in Melbourne (UTC+11 in January), sent as UTC as Cal.com asks.
        (
            FIND_ID,
            {
                "event_type_id": EVENT_TYPE_ID,
                "start": "2027-01-04T13:00:00Z",
                "end": "2027-01-05T12:59:59Z",
            },
        ),
        (
            BOOK_ID,
            {
                "event_type_id": EVENT_TYPE_ID,
                "start": TUESDAY[1],  # the second time offered, as the caller accepted
                "name": "Sam Lee",
                "email": "sam@example.com",
                "time_zone": "Australia/Melbourne",
            },
        ),
    ]
    # The free times were offered to the caller, and the booking was read back to them.
    offer, read_back = (c["messages"][0]["content"] for c in llm.stream_calls)
    assert all(t in offer for t in TUESDAY[:3])
    assert TUESDAY[1] in read_back and "Bella" in read_back
    assert CALCOM_FIND.wait_message in said(rec) and CALCOM_BOOK.wait_message in said(rec)
    assert said(rec)[-2:] == [
        "You're booked: Bella, Tuesday at 10am for her vaccinations.",
        "You're all set. We'll see Bella then. Bye!",
    ]
    assert "booking_confirm" not in rec.visited()
    assert session.outcome == "booked"


async def test_without_the_key_the_call_ends_with_a_booking_request():  # v1-launch T-4 FR-4 FR-8
    llm = FakeLlm(
        replies=["So that's Bella for vaccinations on Tuesday the 5th; is that right?"],
        choices=[1, 1],  # triage: said why they call; request: confirmed
        extract=lambda props: {k: BELLA.get(k, "") for k in props},
    )
    calcom = FakeCalcom(key_set=False)

    session, rec = await call(
        llm,
        calcom,
        "I'd like to book Bella in for her vaccinations next Tuesday. I'm Sam Lee, 0400 333 444.",
        "Yes, that's right.",
    )

    assert [tool_id for tool_id, _ in calcom.calls] == [FIND_ID]  # never tried to book
    [result] = rec.of("tool_result")
    assert result["ok"] is False and "CALCOM_API_KEY" in result["error"]
    assert "booking_confirm" in rec.visited() and "booking_offer" not in rec.visited()
    request = llm.stream_calls[-1]["messages"][0]["content"]
    assert "clinic will call to confirm" in request
    assert said(rec)[-1] == "Thanks! The clinic will call you to confirm the time. Bye."
    assert session.outcome == "booking_requested"


async def test_a_day_with_no_free_times_ends_with_a_booking_request():  # v1-launch T-4 FR-4
    llm = FakeLlm(
        replies=["Tuesday is full, so I'll take a request; the clinic will call you."],
        choices=[1, 1],  # triage: said why they call; request: confirmed
        extract=lambda props: {k: BELLA.get(k, "") for k in props},
    )
    calcom = FakeCalcom()

    async def full_day(tool_id: str, arguments: dict[str, Any], node_id: str) -> dict:
        calcom.calls.append((tool_id, arguments))
        return {"ok": True, "status": 200, "body": {"status": "success", "data": {}}}

    session, rec = await call(
        llm,
        full_day,
        "I'd like to book Bella in for her vaccinations next Tuesday. I'm Sam Lee, 0400 333 444.",
        "Yes please.",
    )

    assert [tool_id for tool_id, _ in calcom.calls] == [FIND_ID]
    assert "booking_offer" not in rec.visited()
    assert session.outcome == "booking_requested"
