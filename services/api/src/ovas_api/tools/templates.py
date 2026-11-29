"""The integration gallery (spec/tools FR-4, plan DD-6): templates are data files in templates/."""

import json
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel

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
