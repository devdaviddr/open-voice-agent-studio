"""Gallery templates that use connections (spec/integrations FR-5, AC-5).

Each Gmail, Calendar and Notion template must validate, name its connection and scopes, and send
the request the real service expects. Requests go to the fake provider (tests/fake_provider.py),
never to Google or Notion.

`send_connected` below stands in for the executor's connection step (T-2): it renders the request
with the real `build_request`, checks the host lock on the rendered URL, routes it to the fake,
adds the provider's auth headers and, for `body_format: "gmail_raw"`, builds the RFC 822 message.
"""

import base64
import json
from email import message_from_bytes, policy
from email.message import EmailMessage
from typing import Any

import httpx
import pytest

from ovas_api.connections.providers import get_provider
from ovas_api.tools.executor import build_request
from ovas_api.tools.templates import ORDER, ToolTemplate, templates
from ovas_core.tools import WebhookTool, argument_errors, secret_names

from .fake_provider import FakeProviderServer, RecordedRequest

GOOGLE = "https://www.googleapis.com/auth/"
NOTION_DB = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"
NOTION_PAGE = "a1b2c3d4e5f60718293a4b5c6d7e8f90"

CONNECTED = {
    "gmail_send_email": "google",
    "gmail_search_messages": "google",
    "calendar_find_free_times": "google",
    "calendar_create_event": "google",
    "calendar_list_events": "google",
    "notion_add_page": "notion",
    "notion_query_database": "notion",
    "notion_append_text": "notion",
}
SCOPES = {
    "gmail_send_email": [GOOGLE + "gmail.send"],
    "gmail_search_messages": [GOOGLE + "gmail.readonly"],
    "calendar_find_free_times": [GOOGLE + "calendar.freebusy"],
    "calendar_create_event": [GOOGLE + "calendar.events"],
    "calendar_list_events": [GOOGLE + "calendar.events"],
    "notion_add_page": ["Insert content"],
    "notion_query_database": ["Read content"],
    "notion_append_text": ["Insert content"],
}
SECRETS = {"NOTION_DATABASE_ID": NOTION_DB, "NOTION_PAGE_ID": NOTION_PAGE}


def _gmail_raw(fields: dict[str, Any]) -> bytes:
    """Stand-in for the executor's gmail_raw helper (plan DD-5)."""
    msg = EmailMessage()
    msg["To"] = fields["to"]
    msg["Subject"] = fields["subject"]
    msg.set_content(fields["body"])
    raw = base64.urlsafe_b64encode(msg.as_bytes()).rstrip(b"=").decode()
    return json.dumps({"raw": raw}).encode()


async def send_connected(
    tool: WebhookTool, arguments: dict[str, Any], fake: FakeProviderServer
) -> tuple[httpx.Response, RecordedRequest, Any]:
    """Send a connected tool's request to the fake; returns the answer, what the fake recorded
    and the rendered (pre-transform) JSON body."""
    assert tool.auth is not None
    assert not argument_errors(tool, arguments), argument_errors(tool, arguments)
    provider = get_provider(tool.auth.connection)
    access, _ = fake.state.issue(tool.auth.connection)
    url, headers, body, _ = build_request(tool, arguments, {}, SECRETS)
    assert provider.allows_url(url), url  # host lock on the tool's own URL, not the routed one
    rendered = json.loads(body) if body is not None else None
    if tool.body_format == "gmail_raw":
        body = _gmail_raw(rendered)
    headers |= provider.auth_headers(access)
    before = len(fake.state.requests)
    async with httpx.AsyncClient() as c:
        res = await c.request(tool.method, provider.route(url), headers=headers, content=body)
    assert len(fake.state.requests) == before + 1
    return res, fake.state.requests[-1], rendered


def test_connected_templates_validate_and_name_connection_and_scopes():  # integrations AC-5
    found = templates()
    assert list(found) == ORDER
    assert set(CONNECTED) <= set(ORDER)
    for tid, connection in CONNECTED.items():
        t = found[tid]
        ToolTemplate.model_validate(t.model_dump(mode="json"))  # round-trips
        d = t.definition
        assert d.name == tid
        assert d.auth is not None and d.auth.connection == connection, tid
        assert t.scopes == SCOPES[tid], tid
        provider = get_provider(connection)
        if connection == "google":
            assert set(t.scopes) <= set(provider.scopes), tid  # requested at sign-in (NFR-2)
        assert provider.allows_url(d.url), tid
        assert "Authorization" not in d.headers, tid  # the connection adds it
        assert {s.name for s in t.secrets} == secret_names(d), tid
        assert any("Settings → Connections" in step for step in t.checklist), tid
        assert t.docs_url and t.docs_url.startswith("https://"), tid
        assert d.mock is not None and not d.mock.enabled and d.mock.body, tid
        assert d.description and d.parameters["properties"] and d.failure_message, tid
    for tid in set(ORDER) - set(CONNECTED):
        assert found[tid].definition.auth is None and found[tid].scopes == [], tid
    # Writes that reach real people are confirmed first.
    assert found["gmail_send_email"].definition.confirm
    assert found["calendar_create_event"].definition.confirm
    assert found["gmail_send_email"].definition.body_format == "gmail_raw"


def test_connected_bodies_stay_valid_json_with_awkward_text():  # integrations AC-5
    awkward = 'Ana said "Tuesday\\afternoon"\nthanks'
    for tid in CONNECTED:
        d = templates()[tid].definition
        if d.body is None:
            continue
        args = {
            k: (2 if spec.get("type") == "integer" else awkward)
            for k, spec in d.parameters["properties"].items()
        }
        _, _, body, _ = build_request(d, args, {}, SECRETS)
        assert body is not None
        assert awkward in _strings(json.loads(body)), tid


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


CASES: list[tuple[str, dict[str, Any], str, str, dict[str, str], Any]] = [
    (
        "gmail_search_messages",
        {"query": "from:ana@example.com newer_than:30d", "max_results": 5},
        "GET",
        "/gmail/v1/users/me/messages",
        {"q": "from:ana@example.com newer_than:30d", "maxResults": "5"},
        None,
    ),
    (
        "calendar_find_free_times",
        {
            "time_min": "2026-12-01T09:00:00+11:00",
            "time_max": "2026-12-01T17:00:00+11:00",
            "time_zone": "Australia/Melbourne",
        },
        "POST",
        "/calendar/v3/freeBusy",
        {},
        {
            "timeMin": "2026-12-01T09:00:00+11:00",
            "timeMax": "2026-12-01T17:00:00+11:00",
            "timeZone": "Australia/Melbourne",
            "items": [{"id": "primary"}],
        },
    ),
    (
        "calendar_create_event",
        {
            "summary": "Check-up with Ana Lee",
            "start": "2026-12-01T14:00:00+11:00",
            "end": "2026-12-01T14:30:00+11:00",
            "time_zone": "Australia/Melbourne",
            "email": "ana@example.com",
            "notes": "First visit",
        },
        "POST",
        "/calendar/v3/calendars/primary/events",
        {"sendUpdates": "all"},
        {
            "summary": "Check-up with Ana Lee",
            "description": "First visit",
            "start": {"dateTime": "2026-12-01T14:00:00+11:00", "timeZone": "Australia/Melbourne"},
            "end": {"dateTime": "2026-12-01T14:30:00+11:00", "timeZone": "Australia/Melbourne"},
            "attendees": [{"email": "ana@example.com"}],
        },
    ),
    (
        "calendar_list_events",
        {"time_min": "2026-12-01T09:00:00+11:00", "search": "Ana Lee"},
        "GET",
        "/calendar/v3/calendars/primary/events",
        {
            "timeMin": "2026-12-01T09:00:00+11:00",
            "q": "Ana Lee",
            "maxResults": "10",
            "singleEvents": "true",
            "orderBy": "startTime",
        },
        None,
    ),
    (
        "notion_add_page",
        {"title": "Ana Lee: move appointment", "notes": "Wants Tuesday afternoon."},
        "POST",
        "/v1/pages",
        {},
        {
            "parent": {"database_id": NOTION_DB},
            "properties": {
                "Name": {"title": [{"text": {"content": "Ana Lee: move appointment"}}]},
                "Notes": {"rich_text": [{"text": {"content": "Wants Tuesday afternoon."}}]},
            },
        },
    ),
    (
        "notion_query_database",
        {"text": "Ana Lee"},
        "POST",
        f"/v1/databases/{NOTION_DB}/query",
        {},
        {"filter": {"property": "Name", "title": {"contains": "Ana Lee"}}, "page_size": 5},
    ),
    (
        "notion_append_text",
        {"text": "Ana Lee called to move Tuesday's appointment."},
        "PATCH",
        f"/v1/blocks/{NOTION_PAGE}/children",
        {},
        {
            "children": [
                {
                    "object": "block",
                    "type": "paragraph",
                    "paragraph": {
                        "rich_text": [
                            {
                                "type": "text",
                                "text": {
                                    "content": "Ana Lee called to move Tuesday's appointment."
                                },
                            }
                        ]
                    },
                }
            ]
        },
    ),
]


@pytest.mark.parametrize(("tid", "args", "method", "path", "query", "body"), CASES)
async def test_template_sends_the_expected_request(  # integrations AC-5
    fake_provider: FakeProviderServer,
    tid: str,
    args: dict[str, Any],
    method: str,
    path: str,
    query: dict[str, str],
    body: Any,
):
    tool = templates()[tid].definition
    res, rec, _ = await send_connected(tool, args, fake_provider)
    assert res.status_code == 200, res.text
    assert (rec.method, rec.path) == (method, path)
    assert rec.query == query
    assert rec.json() == body
    assert rec.headers["authorization"].startswith("Bearer fake-access-")
    if CONNECTED[tid] == "notion":
        assert rec.headers["notion-version"] == "2022-06-28"
        assert rec.headers["content-type"] == "application/json"


async def test_gmail_send_sends_an_rfc822_message(  # integrations AC-5
    fake_provider: FakeProviderServer,
):
    tool = templates()["gmail_send_email"].definition
    args = {"to": "ana@example.com", "subject": "Your booking", "message": "See you Tuesday."}
    res, rec, rendered = await send_connected(tool, args, fake_provider)
    # The template renders the fields the executor's gmail_raw helper turns into a message.
    assert rendered == {
        "to": "ana@example.com",
        "subject": "Your booking",
        "body": "See you Tuesday.",
    }
    assert res.status_code == 200 and res.json()["labelIds"] == ["SENT"]
    assert (rec.method, rec.path) == ("POST", "/gmail/v1/users/me/messages/send")
    raw = rec.json()["raw"]
    msg = message_from_bytes(
        base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)), policy=policy.default
    )
    assert msg["To"] == "ana@example.com" and msg["Subject"] == "Your booking"
    assert msg.get_content().strip() == "See you Tuesday."  # type: ignore[attr-defined]


def test_every_connected_template_has_a_request_case():  # integrations AC-5
    assert {c[0] for c in CASES} | {"gmail_send_email"} == set(CONNECTED)


async def test_add_connected_template_from_the_gallery(owner):  # integrations AC-5
    listed = {t["id"]: t for t in (await owner.get("/v1/tools/templates")).json()}
    assert listed["calendar_find_free_times"]["scopes"] == [GOOGLE + "calendar.freebusy"]
    assert listed["notion_add_page"]["definition"]["auth"] == {"connection": "notion"}
    res = await owner.post("/v1/tools/from-template", json={"template": "calendar_create_event"})
    assert res.status_code == 201, res.text
    tool = res.json()
    assert tool["definition"]["auth"] == {"connection": "google"}
    assert tool["definition"]["confirm"] is True
    assert tool["missing_secrets"] == []
    notion = (
        await owner.post("/v1/tools/from-template", json={"template": "notion_query_database"})
    ).json()
    assert notion["missing_secrets"] == ["NOTION_DATABASE_ID"]
