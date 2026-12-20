"""Card models for the built-in ``show_card`` tool.

A card is something the agent shows in the chat panel instead of saying out loud:
options to click, a summary, a list, or a notice. ``card_tool_spec()`` is what the
model sees as the tool's parameters; ``parse_card()`` turns a tool call into a card
or a short message the model can read.
"""

from typing import Annotated, Any, Literal

from pydantic import Field, TypeAdapter, ValidationError

from ovas_core.spec import Model

TITLE_MAX = 80
TEXT_MAX = 300
ITEM_MAX = 120
MAX_OPTIONS = 6
MAX_ITEMS = 8
MAX_FIELDS = 8


class ChoicesCard(Model):
    kind: Literal["choices"]
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    options: list[Annotated[str, Field(min_length=1, max_length=ITEM_MAX)]] = Field(
        min_length=1, max_length=MAX_OPTIONS
    )


class SummaryField(Model):
    label: str = Field(min_length=1, max_length=40)
    value: str = Field(min_length=1, max_length=ITEM_MAX)


class SummaryCard(Model):
    kind: Literal["summary"]
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    fields: list[SummaryField] = Field(min_length=1, max_length=MAX_FIELDS)


class ListCard(Model):
    kind: Literal["list"]
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    items: list[Annotated[str, Field(min_length=1, max_length=ITEM_MAX)]] = Field(
        min_length=1, max_length=MAX_ITEMS
    )


class NoticeCard(Model):
    kind: Literal["notice"]
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    text: str = Field(min_length=1, max_length=TEXT_MAX)


Card = Annotated[
    ChoicesCard | SummaryCard | ListCard | NoticeCard,
    Field(discriminator="kind"),
]


def _clean(value: Any) -> Any:
    """Strip surrounding whitespace from every string, nested lists included."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return [_clean(item) for item in value]
    if isinstance(value, dict):
        return {key: _clean(item) for key, item in value.items()}
    return value


def _first_error(exc: ValidationError) -> str:
    error = exc.errors()[0]
    location = ".".join(str(part) for part in error["loc"] if not isinstance(part, int))
    return (
        f"Card not shown: {location}: {error['msg']}"
        if location
        else (f"Card not shown: {error['msg']}")
    )


def card_tool_spec() -> dict[str, Any]:
    """The built-in tool's description and parameters, for the model (live-chat FR-12).

    One flat object, not the ``oneOf`` the discriminated union would give: tool parameters must be
    a top-level object for OpenAI-compatible servers, and small models fill flat schemas better.
    ``parse_card`` then checks the fields the kind needs.
    """
    text = {"type": "string"}
    return {
        "description": (
            "Show the user a card beside the chat: choices to click (up to "
            f"{MAX_OPTIONS} options), a summary of label/value fields, a list of items, or a "
            "one-sentence notice. Use it for things easier to read than to hear; keep talking "
            "normally as well."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["choices", "summary", "list", "notice"]},
                "title": {**text, "description": "A short heading"},
                "options": {"type": "array", "items": text, "description": "For choices"},
                "fields": {
                    "type": "array",
                    "description": "For summary",
                    "items": {
                        "type": "object",
                        "properties": {"label": text, "value": text},
                        "required": ["label", "value"],
                    },
                },
                "items": {"type": "array", "items": text, "description": "For list"},
                "text": {**text, "description": "For notice"},
            },
            "required": ["kind", "title"],
        },
    }


def parse_card(arguments: dict[str, Any]) -> tuple[Card | None, str | None]:
    """(card, None) when valid; (None, message) otherwise. Never raises."""
    if not isinstance(arguments, dict):
        return None, "Card not shown: arguments must be an object"
    try:
        return TypeAdapter(Card).validate_python(_clean(arguments)), None
    except ValidationError as exc:
        return None, _first_error(exc)
