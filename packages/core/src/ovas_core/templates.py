"""Starter agents, as bundles (v1-launch T-2, plan "Templates become bundles").

A template is an agent spec plus optional knowledge documents, gallery tools and scenarios.
`TEMPLATES` is the one registry: the API's agent-create schema and its template list (which the
agents page shows) both read it. "receptionist" exercises every MVP node type and all three edge
conditions.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ovas_core.spec import (
    AgentSettings,
    AgentSpec,
    AgentStepData,
    AgentStepNode,
    BuiltinToolRef,
    CelCondition,
    Edge,
    ElseCondition,
    EndData,
    EndNode,
    ExtractData,
    ExtractNode,
    Graph,
    LlmCondition,
    NoteData,
    NoteNode,
    Position,
    RouterData,
    RouterNode,
    StartData,
    StartNode,
    ToolCallData,
    ToolCallNode,
    VariableDef,
    WorkspaceToolRef,
    blank_spec,
)


@dataclass(frozen=True)
class KnowledgeDoc:
    """A document the template adds to the workspace knowledge base (once) and attaches."""

    name: str  # a file name; its extension sets the type (.md, .txt)
    text: str


GALLERY_TOOL_PREFIX = "gallery:"


@dataclass(frozen=True)
class GalleryTool:
    """A tool from the API's tool gallery that the template adds to the workspace and uses.

    The spec refers to it as `ref`; creating the agent adds the gallery tool once per workspace
    (an existing tool of the same name is reused as it is) and swaps in its id (v1-launch T-3).
    `wait_message` is set on a tool the template adds.
    """

    gallery_id: str  # a gallery template id, e.g. "slack_post_message"
    wait_message: str | None = None

    @property
    def ref(self) -> WorkspaceToolRef:
        return WorkspaceToolRef(tool_id=GALLERY_TOOL_PREFIX + self.gallery_id)


def bind_gallery_tools(spec: AgentSpec, tool_ids: Mapping[str, str]) -> None:
    """Point the spec's gallery tool refs at workspace tools, given gallery id -> tool id."""
    refs = [*spec.tools]
    for node in spec.graph.nodes:
        if isinstance(node, AgentStepNode):
            refs += node.data.tools or []
        elif isinstance(node, ToolCallNode):
            refs.append(node.data.tool)
    for ref in refs:
        if isinstance(ref, WorkspaceToolRef) and ref.tool_id.startswith(GALLERY_TOOL_PREFIX):
            ref.tool_id = tool_ids[ref.tool_id.removeprefix(GALLERY_TOOL_PREFIX)]


@dataclass(frozen=True)
class Template:
    id: str
    name: str
    description: str
    build: Callable[[], AgentSpec]
    knowledge: tuple[KnowledgeDoc, ...] = ()
    tools: tuple[GalleryTool, ...] = ()
    # Each in the scenario API's shape (ScenarioIn as JSON); the API validates them on creation.
    scenarios: tuple[Mapping[str, Any], ...] = ()


def receptionist() -> AgentSpec:
    def at(x: float, y: float) -> Position:
        return Position(x=x, y=y)

    return AgentSpec(
        settings=AgentSettings(
            prompt=(
                "You are Ava, the receptionist at Bright Smile Dental. You are friendly, calm and "
                "brief: one or two short sentences per reply. Never invent prices or opening "
                "hours; look them up."
            ),
            first_message="Hi, Bright Smile Dental, this is Ava. How can I help you today?",
        ),
        variables=[
            VariableDef(name="caller.name", type="string", description="The caller's full name"),
            VariableDef(
                name="caller.phone", type="string", description="A phone number to reach them"
            ),
            VariableDef(
                name="preferred_date", type="date", description="The day they want to come in"
            ),
            VariableDef(
                name="appointment_type",
                type="enum",
                enum=["cleaning", "checkup", "emergency"],
                description="What the visit is for",
            ),
        ],
        tools=[BuiltinToolRef(name="end_session"), BuiltinToolRef(name="search_knowledge")],
        graph=Graph(
            nodes=[
                StartNode(id="start", position=at(0, 200), data=StartData()),
                AgentStepNode(
                    id="triage",
                    position=at(280, 180),
                    data=AgentStepData(
                        label="Triage",
                        prompt="Find out whether the caller wants to book a visit, has a question "
                        "about the clinic, or is done.",
                    ),
                ),
                ExtractNode(
                    id="collect",
                    position=at(620, 20),
                    data=ExtractData(
                        label="Collect details",
                        instructions="Ask for anything missing, one item at a time.",
                        outputs=[
                            "caller.name",
                            "caller.phone",
                            "preferred_date",
                            "appointment_type",
                        ],
                    ),
                ),
                RouterNode(id="route", position=at(940, 40), data=RouterData(label="Emergency?")),
                AgentStepNode(
                    id="emergency",
                    position=at(1240, -80),
                    data=AgentStepData(
                        label="Emergency advice",
                        prompt="Tell {{caller.name}} we will fit them in today and that the clinic "
                        "will call {{caller.phone}} within 15 minutes. If they are in severe "
                        "pain or bleeding heavily, tell them to call 000.",
                    ),
                ),
                AgentStepNode(
                    id="confirm",
                    position=at(1240, 120),
                    data=AgentStepData(
                        label="Confirm booking",
                        prompt="Read the booking back to {{caller.name}}: a "
                        "{{appointment_type}} on {{preferred_date}}. Ask them to confirm.",
                    ),
                ),
                EndNode(
                    id="booked",
                    position=at(1560, 40),
                    data=EndData(label="Booked", outcome="booked"),
                ),
                AgentStepNode(
                    id="faq",
                    position=at(620, 300),
                    data=AgentStepData(
                        label="Clinic FAQ",
                        prompt="Answer questions about hours, prices and location using the "
                        "knowledge base only.",
                        auto_knowledge_top_k=3,
                    ),
                ),
                EndNode(
                    id="answered",
                    position=at(940, 320),
                    data=EndData(
                        label="Answered", message="Glad I could help. Bye!", outcome="faq"
                    ),
                ),
                EndNode(
                    id="goodbye",
                    position=at(620, 480),
                    data=EndData(
                        label="Goodbye", message="Thanks for calling. Bye!", outcome="ended"
                    ),
                ),
                NoteNode(
                    id="note",
                    position=at(260, 420),
                    data=NoteData(
                        text="Prices and hours must come from the knowledge base, never from the "
                        "model. Upload the clinic handbook in Knowledge."
                    ),
                ),
            ],
            edges=[
                Edge(id="e-start", source="start", target="triage"),
                Edge(
                    id="e-book",
                    source="triage",
                    target="collect",
                    order=1,
                    condition=LlmCondition(text="wants to book or move an appointment"),
                ),
                Edge(
                    id="e-faq",
                    source="triage",
                    target="faq",
                    order=2,
                    condition=LlmCondition(text="asks about hours, prices or location"),
                ),
                Edge(
                    id="e-bye",
                    source="triage",
                    target="goodbye",
                    order=3,
                    condition=LlmCondition(text="has nothing else and wants to end the call"),
                ),
                Edge(id="e-collected", source="collect", target="route"),
                Edge(
                    id="e-emergency",
                    source="route",
                    target="emergency",
                    order=1,
                    condition=CelCondition(expr='appointment_type == "emergency"'),
                ),
                Edge(
                    id="e-routine",
                    source="route",
                    target="confirm",
                    order=2,
                    condition=ElseCondition(),
                ),
                Edge(
                    id="e-confirmed",
                    source="confirm",
                    target="booked",
                    order=1,
                    condition=LlmCondition(text="confirmed the booking"),
                ),
                Edge(
                    id="e-emergency-done",
                    source="emergency",
                    target="booked",
                    order=1,
                    condition=LlmCondition(text="understood the next steps"),
                ),
                Edge(
                    id="e-answered",
                    source="faq",
                    target="answered",
                    order=1,
                    condition=LlmCondition(text="has no more questions"),
                ),
            ],
        ),
    )


VET_CLINIC_DOC = KnowledgeDoc(
    name="willow-creek-vet-clinic-example.md",
    text="""# Willow Creek Vet Clinic (example clinic)

This is an invented example clinic for the Open Voice Agent Studio vet clinic triage template.
None of these hours, prices or details belong to a real clinic. Replace this document with your
own clinic's facts before you use the agent with real callers.

## Opening hours

What time the clinic is open:
- Monday to Friday: 8am to 6pm.
- Saturday: 9am to 1pm.
- Sunday and public holidays: closed.

The after-hours phone line answers every night and all weekend.

## Prices

A standard consultation costs 85 dollars.
An after-hours emergency consultation costs 190 dollars.
Annual vaccinations for a dog or cat cost 95 dollars.
A nail trim costs 25 dollars.
Desexing starts at 280 dollars for a cat and 380 dollars for a dog, depending on size.

## What counts as an emergency

Treat these as emergencies and tell the caller to come in straight away:
- The pet ate something poisonous: chocolate (dark chocolate and baking chocolate are the worst),
  xylitol (a sweetener in sugar-free gum, lollies and some peanut butter), grapes or raisins,
  rat bait, or human medicines such as ibuprofen or paracetamol.
- Lilies: a cat ate or licked any part of a lily, even pollen or the water from the vase.
- Trouble breathing, collapse, a seizure, or pale or blue gums.
- Heavy bleeding, a broken bone, or being hit by a car.
- A swollen, hard belly with retching that brings nothing up (bloat), especially in large dogs.
- A cat straining to pass urine and producing little or none.

Do not make the pet vomit unless a vet tells you to.

## Location and parking

Willow Creek Vet Clinic is at 12 Example Street, Willow Creek. Free parking is behind the
building. The after-hours emergency entrance is the side door on Example Lane; ring the bell.

## Bookings

Routine visits (vaccinations, check-ups, nail trims, desexing) are booked on weekdays and
Saturday mornings. The clinic calls back to confirm the time.
""",
)


# The on-call alert (v1-launch FR-3): the gallery's Slack tool, posting to the incoming webhook in
# the secret SLACK_WEBHOOK_PATH. The spec never holds the webhook (NFR-4).
SLACK_ALERT = GalleryTool(
    gallery_id="slack_post_message",
    wait_message="One moment, I'm alerting the on-call vet now.",
)


def vet_clinic() -> AgentSpec:
    """After-hours triage: emergency, routine booking or question (v1-launch FR-2).

    The emergency path alerts the on-call vet with the gallery's Slack tool between
    `emergency_details` and the advice (v1-launch T-3, FR-3); when the alert fails it still
    advises, without promising a call back (FR-8). The booking path only collects details and
    ends politely for now: T-4 adds the calendar tools to `booking_confirm`.
    """

    def at(x: float, y: float) -> Position:
        return Position(x=x, y=y)

    return AgentSpec(
        settings=AgentSettings(
            prompt=(
                "You are Riley, the after-hours phone assistant at Willow Creek Vet Clinic. You "
                "are warm, calm and brief: one or two short sentences per reply. Never give a "
                "diagnosis, and never invent prices, hours or advice; look them up."
            ),
            first_message=(
                "Willow Creek Vet Clinic, after-hours line, this is Riley. Is your pet in "
                "trouble, or can I help with a booking or a question?"
            ),
        ),
        variables=[
            VariableDef(
                name="call_type",
                type="enum",
                enum=["emergency", "booking", "question"],
                description="Why they are calling: emergency if the pet is hurt, very unwell or "
                "ate something poisonous (chocolate, xylitol, lilies, rat bait, medicines); "
                "booking for a routine visit; question for anything else",
            ),
            VariableDef(name="pet.name", type="string", description="The pet's name"),
            VariableDef(
                name="pet.species", type="string", description="What kind of animal the pet is"
            ),
            VariableDef(
                name="problem", type="string", description="What happened to the pet, in brief"
            ),
            VariableDef(name="caller.name", type="string", description="The caller's name"),
            VariableDef(
                name="caller.phone",
                type="string",
                description="A phone number the clinic can call back on",
            ),
            VariableDef(
                name="visit_reason",
                type="string",
                description="What the visit is for, such as vaccinations or a check-up",
            ),
            VariableDef(
                name="preferred_date", type="date", description="The day they would like to come in"
            ),
        ],
        tools=[BuiltinToolRef(name="end_session"), BuiltinToolRef(name="search_knowledge")],
        graph=Graph(
            nodes=[
                StartNode(id="start", position=at(0, 240), data=StartData()),
                AgentStepNode(
                    id="triage",
                    position=at(260, 220),
                    data=AgentStepData(
                        label="Greet and triage",
                        prompt="Find out why they are calling: a pet in trouble, a routine "
                        "booking, or a question about the clinic.",
                    ),
                ),
                ExtractNode(
                    id="classify",
                    position=at(560, 220),
                    data=ExtractData(
                        label="Sort the call",
                        instructions="Ask what is going on with their pet.",
                        outputs=["call_type"],
                    ),
                ),
                RouterNode(id="route", position=at(860, 240), data=RouterData(label="Call type")),
                ExtractNode(
                    id="emergency_details",
                    position=at(1160, 0),
                    data=ExtractData(
                        label="Emergency details",
                        instructions="This may be an emergency: be quick and calm.",
                        outputs=["pet.name", "pet.species", "problem", "caller.phone"],
                    ),
                ),
                ToolCallNode(
                    id="alert_vet",
                    position=at(1480, 0),
                    data=ToolCallData(
                        label="Alert the on-call vet",
                        tool=SLACK_ALERT.ref,
                        args={
                            "message": '"Urgent after-hours call: " + pet.name + " ("'
                            ' + pet.species + "): " + problem + ". Call the owner back on "'
                            ' + caller.phone + "."'
                        },
                    ),
                ),
                AgentStepNode(
                    id="emergency_advice",
                    position=at(1800, -100),
                    data=AgentStepData(
                        label="Emergency advice",
                        prompt="{{pet.name}} the {{pet.species}} may be in danger: "
                        "{{problem}}. Tell the caller to bring {{pet.name}} to the after-hours "
                        "emergency entrance now and not to make the pet vomit unless a vet says "
                        "so, and that the on-call vet has been told and will call them back on "
                        "{{caller.phone}}. Use the knowledge base for the address.",
                        auto_knowledge_top_k=2,
                    ),
                ),
                AgentStepNode(
                    id="emergency_advice_no_alert",
                    position=at(1800, 80),
                    data=AgentStepData(
                        label="Emergency advice (alert failed)",
                        prompt="{{pet.name}} the {{pet.species}} may be in danger: "
                        "{{problem}}. The alert to the on-call vet did not go through, so do not "
                        "promise a call back. Tell the caller to bring {{pet.name}} to the "
                        "after-hours emergency entrance now and ring the bell, and not to make "
                        "the pet vomit unless a vet says so. Use the knowledge base for the "
                        "address.",
                        auto_knowledge_top_k=2,
                    ),
                ),
                EndNode(
                    id="emergency_end",
                    position=at(2120, 0),
                    data=EndData(
                        label="Emergency handled",
                        message="Please head in now. We'll be ready for {{pet.name}}. Bye.",
                        outcome="emergency",
                    ),
                ),
                ExtractNode(
                    id="booking_details",
                    position=at(1160, 220),
                    data=ExtractData(
                        label="Booking details",
                        instructions="Ask for anything missing, one item at a time.",
                        outputs=[
                            "pet.name",
                            "visit_reason",
                            "preferred_date",
                            "caller.name",
                            "caller.phone",
                        ],
                    ),
                ),
                AgentStepNode(
                    id="booking_confirm",
                    position=at(1480, 220),
                    data=AgentStepData(
                        label="Confirm booking request",
                        prompt="Read the request back to {{caller.name}}: {{pet.name}} for "
                        "{{visit_reason}} on {{preferred_date}}, call back on {{caller.phone}}. "
                        "Ask them to confirm. Say the clinic will call to confirm the time.",
                    ),
                ),
                EndNode(
                    id="booking_end",
                    position=at(1800, 240),
                    data=EndData(
                        label="Booking requested",
                        message="Thanks! The clinic will call you to confirm the time. Bye.",
                        outcome="booking_requested",
                    ),
                ),
                AgentStepNode(
                    id="question",
                    position=at(1160, 440),
                    data=AgentStepData(
                        label="Answer questions",
                        prompt="Answer questions about the clinic's hours, prices, location and "
                        "what counts as an emergency, using the knowledge base only. If the "
                        "answer is not there, say you don't know and that the clinic can call "
                        "them back during opening hours.",
                        auto_knowledge_top_k=3,
                    ),
                ),
                EndNode(
                    id="answered",
                    position=at(1480, 460),
                    data=EndData(
                        label="Answered", message="Glad I could help. Bye!", outcome="answered"
                    ),
                ),
                EndNode(
                    id="goodbye",
                    position=at(560, 480),
                    data=EndData(
                        label="Goodbye", message="Thanks for calling. Bye!", outcome="ended"
                    ),
                ),
                NoteNode(
                    id="note",
                    position=at(240, 0),
                    data=NoteData(
                        text="Clinic facts come from the example document this template added "
                        "to Knowledge. Replace it with your own clinic's hours, prices and "
                        "address."
                    ),
                ),
                NoteNode(
                    id="alert_note",
                    position=at(1160, -180),
                    data=NoteData(
                        text="The on-call alert posts to Slack. Add the incoming webhook's path "
                        "(the part after https://hooks.slack.com/services/) as the secret "
                        "SLACK_WEBHOOK_PATH. Without it the agent still sends the caller in."
                    ),
                ),
            ],
            edges=[
                Edge(id="e-start", source="start", target="triage"),
                Edge(
                    id="e-triaged",
                    source="triage",
                    target="classify",
                    order=1,
                    condition=LlmCondition(text="has said why they are calling"),
                ),
                Edge(
                    id="e-bye",
                    source="triage",
                    target="goodbye",
                    order=2,
                    condition=LlmCondition(text="has nothing else and wants to end the call"),
                ),
                Edge(id="e-classified", source="classify", target="route"),
                Edge(
                    id="e-emergency",
                    source="route",
                    target="emergency_details",
                    order=1,
                    condition=CelCondition(expr='call_type == "emergency"'),
                ),
                Edge(
                    id="e-booking",
                    source="route",
                    target="booking_details",
                    order=2,
                    condition=CelCondition(expr='call_type == "booking"'),
                ),
                Edge(
                    id="e-question",
                    source="route",
                    target="question",
                    order=3,
                    condition=ElseCondition(),
                ),
                Edge(
                    id="e-emergency-collected",
                    source="emergency_details",
                    target="alert_vet",
                ),
                Edge(
                    id="e-alert-sent",
                    source="alert_vet",
                    target="emergency_advice",
                    order=1,
                    condition=CelCondition(expr="tool.ok"),
                ),
                Edge(
                    id="e-alert-failed",
                    source="alert_vet",
                    target="emergency_advice_no_alert",
                    order=2,
                    condition=ElseCondition(),
                ),
                Edge(
                    id="e-emergency-done",
                    source="emergency_advice",
                    target="emergency_end",
                    order=1,
                    condition=LlmCondition(text="understood what to do now"),
                ),
                Edge(
                    id="e-emergency-no-alert-done",
                    source="emergency_advice_no_alert",
                    target="emergency_end",
                    order=1,
                    condition=LlmCondition(text="understood what to do now"),
                ),
                Edge(id="e-booking-collected", source="booking_details", target="booking_confirm"),
                Edge(
                    id="e-booking-done",
                    source="booking_confirm",
                    target="booking_end",
                    order=1,
                    condition=LlmCondition(text="confirmed the booking request"),
                ),
                Edge(
                    id="e-answered",
                    source="question",
                    target="answered",
                    order=1,
                    condition=LlmCondition(text="has no more questions"),
                ),
            ],
        ),
    )


TEMPLATES: dict[str, Template] = {
    t.id: t
    for t in (
        Template(
            id="receptionist",
            name="Dental receptionist",
            description="Books visits, answers clinic questions, handles emergencies.",
            build=receptionist,
        ),
        Template(
            id="vet_clinic",
            name="Vet clinic triage",
            description="Sorts after-hours calls into emergencies, bookings and questions. "
            "Adds an example clinic document to Knowledge.",
            build=vet_clinic,
            knowledge=(VET_CLINIC_DOC,),
            tools=(SLACK_ALERT,),
        ),
        Template(
            id="blank",
            name="Blank",
            description="Start, one conversation step, End.",
            build=blank_spec,
        ),
    )
}
