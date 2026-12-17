"""The integration gallery (spec/tools FR-4, plan DD-6): templates are data files in templates/."""

import json
import uuid
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ovas_api.models import Tool
from ovas_core.tools import WebhookTool

DIR = Path(__file__).with_name("templates")


class TemplateSecret(BaseModel):
    name: str
    how: str


class ToolTemplate(BaseModel):
    id: str
    title: str
    service: str
    summary: str
    docs_url: str | None
    secrets: list[TemplateSecret]
    checklist: list[str]
    # What the template's connection (definition.auth) must grant (spec/integrations FR-5): OAuth
    # scopes for Google; for Notion, the integration capabilities chosen in Notion's own settings.
    # Empty for templates that authenticate with secrets, and for Obsidian (a key has no scopes).
    scopes: list[str] = []
    definition: WebhookTool


# Gallery order: the receptionist path first, the blank one last.
ORDER = [
    "calcom_find_slots",
    "calcom_book_slot",
    "calendar_find_free_times",
    "calendar_create_event",
    "calendar_list_events",
    "gmail_send_email",
    "gmail_search_messages",
    "hubspot_find_contact",
    "twilio_send_sms",
    "slack_post_message",
    "zendesk_create_ticket",
    "shopify_order_status",
    "airtable_create_record",
    "notion_add_page",
    "notion_query_database",
    "notion_append_text",
    "obsidian_append_daily_note",
    "obsidian_create_note",
    "obsidian_search_notes",
    "obsidian_read_note",
    "obsidian_update_note",
    "obsidian_delete_note",
    "blank_webhook",
]


@lru_cache(maxsize=1)
def templates() -> dict[str, ToolTemplate]:
    found = {
        p.stem: ToolTemplate.model_validate(json.loads(p.read_text())) for p in DIR.glob("*.json")
    }
    return {i: found[i] for i in ORDER if i in found} | found


def free_name(base: str, taken: set[str]) -> str:
    """`base`, or `base_2`, `base_3`… when a workspace tool already has the name."""
    name, n = base, 2
    while name in taken:
        name = f"{base[:60]}_{n}"
        n += 1
    return name


def new_tool(
    workspace_id: uuid.UUID, template: ToolTemplate, taken: set[str], **changes: object
) -> Tool:
    """A workspace tool from a gallery template, under a free name (the caller adds it)."""
    name = free_name(template.definition.name, taken)
    definition = template.definition.model_copy(update={**changes, "name": name})
    return Tool(
        workspace_id=workspace_id,
        name=name,
        definition=definition.model_dump(mode="json"),
        template=template.id,
    )


async def ensure_gallery_tool(
    db: AsyncSession, workspace_id: uuid.UUID, gallery_id: str, *, wait_message: str | None
) -> uuid.UUID:
    """The workspace's tool from this gallery template, added if it has none (v1-launch T-3).

    An agent template uses it: an existing one is reused as it is, so a builder's edits and
    secrets stay theirs. A new one gets the agent template's wait message. The caller commits.
    """
    existing = await db.scalar(
        select(Tool.id)
        .where(Tool.workspace_id == workspace_id, Tool.template == gallery_id)
        .order_by(Tool.created_at)
        .limit(1)
    )
    if existing is not None:
        return existing
    taken = set(await db.scalars(select(Tool.name).where(Tool.workspace_id == workspace_id)))
    tool = new_tool(workspace_id, templates()[gallery_id], taken, wait_message=wait_message)
    db.add(tool)
    await db.flush()
    return tool.id
