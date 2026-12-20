"""v1-launch T-2 (#174): the vet clinic triage template and the template registry.

Engine text sessions with a scripted LLM route an emergency, a booking and a question to their
paths (FR-2, FR-5); the registry carries the template's knowledge document (FR-1, FR-6).
"""

from typing import Any

from ovas_core.engine import TextSession
from ovas_core.spec import AgentSpec
from ovas_core.templates import TEMPLATES
from ovas_core.testing import FakeLlm
from ovas_core.validate import validate


class Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    async def __call__(self, kind: str, payload: dict) -> None:
        self.events.append((kind, payload))

    def of(self, kind: str) -> list[dict]:
        return [p for k, p in self.events if k == kind]

    def visited(self) -> list[str]:
        return [p["node_id"] for p in self.of("node_enter")]


def vet() -> AgentSpec:
    return TEMPLATES["vet_clinic"].build()


def fills(values: dict[str, Any]):
    """An extractor that answers only the fields the caller has given (others empty)."""
    return lambda props: {k: values.get(k, "") for k in props}


async def call(llm: FakeLlm, *lines: str, search=None) -> tuple[TextSession, Recorder]:
    rec = Recorder()
    session = TextSession(
        spec=vet(), llm=llm, emit=rec, default_model="test-model", search_knowledge=search
    )
    await session.start()
    for line in lines:
        await session.user_message(line)
    return session, rec


def test_registry_lists_vet_clinic_beside_receptionist_and_blank():  # v1-launch T-2 FR-1
    assert {"blank", "receptionist", "vet_clinic"} <= set(TEMPLATES)
    t = TEMPLATES["vet_clinic"]
    assert t.name == "Vet clinic triage"
    assert t.description


def test_vet_template_validates_and_uses_only_supported_nodes():  # v1-launch T-2 AC-1
    spec = vet()
    assert validate(spec) == []
    assert "handoff" not in {n.type for n in spec.graph.nodes}


def test_vet_template_brings_an_example_clinic_document():  # v1-launch T-2 FR-6
    [doc] = TEMPLATES["vet_clinic"].knowledge
    assert doc.name.endswith(".md")
    text = doc.text.lower()
    assert "example" in text
    for fact in ("saturday", "chocolate", "xylitol", "lilies", "consultation"):
        assert fact in text


async def test_emergency_call_reaches_the_emergency_path():  # v1-launch T-2 FR-2 AC-1
    llm = FakeLlm(
        replies=["Keep Max calm and bring him in now."],
        choices=[1, 1],  # triage: said why they call; advice: understood
        extract=fills(
            {
                "call_type": "emergency",
                "pet.name": "Max",
                "pet.species": "dog",
                "problem": "ate a block of dark chocolate",
                "caller.phone": "0400 111 222",
            }
        ),
    )
    session, rec = await call(llm, "My dog Max ate a block of dark chocolate!", "OK, thanks.")
    visited = rec.visited()
    # No Slack tool in this session, so the on-call alert fails and the call still ends (T-3).
    assert "emergency_details" in visited and "emergency_advice_no_alert" in visited
    assert "booking_details" not in visited and "question" not in visited
    assert session.variables["call_type"] == "emergency"
    assert session.outcome == "emergency"


async def test_booking_call_reaches_the_booking_path():  # v1-launch T-2 FR-2 AC-1
    llm = FakeLlm(
        replies=["So that's Bella for vaccinations next Tuesday; is that right?"],
        choices=[1, 1],  # triage: said why they call; confirm: confirmed
        extract=fills(
            {
                "call_type": "booking",
                "pet.name": "Bella",
                "visit_reason": "vaccinations",
                "preferred_date": "2027-01-05",
                "caller.name": "Sam",
                "caller.phone": "0400 333 444",
            }
        ),
    )
    session, rec = await call(
        llm, "I'd like to book Bella in for her vaccinations next Tuesday.", "Yes, that's right."
    )
    visited = rec.visited()
    assert "booking_details" in visited and "booking_confirm" in visited
    assert "emergency_details" not in visited and "question" not in visited
    assert session.outcome == "booking_requested"


async def test_question_is_answered_from_the_knowledge_base():  # v1-launch T-2 FR-5 AC-4
    searches: list[str] = []

    async def search(query: str, sources, k: int) -> list[dict[str, Any]]:
        searches.append(query)
        return [{"source": "clinic.md", "text": "Saturday: 9am to 1pm.", "score": 0.9}]

    llm = FakeLlm(
        replies=["We open at 9am on Saturday."],
        choices=[1],
        extract=fills({"call_type": "question"}),
    )
    session, rec = await call(llm, "What time do you open on Saturday?", search=search)
    assert rec.visited()[-1] == "question"
    assert searches == ["What time do you open on Saturday?"]
    reply = llm.stream_calls[-1]
    assert "Saturday: 9am to 1pm." in reply["messages"][0]["content"]
    tool_names = {t["function"]["name"] for t in reply["tools"] or []}
    assert "search_knowledge" in tool_names
    assert rec.of("assistant_message")[-1]["text"] == "We open at 9am on Saturday."
    assert not session.ended


def test_vet_greeting_is_one_short_sentence():  # natural-call AC-5
    from ovas_core.templates import vet_clinic

    greeting = vet_clinic().settings.first_message
    assert len(greeting.split()) <= 15
    assert greeting.count("?") + greeting.count(".") <= 1
