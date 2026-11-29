import pytest
from pydantic import ValidationError

from ovas_core.tools import WebhookTool, argument_errors, secret_names

PARAMS = {
    "type": "object",
    "properties": {
        "email": {"type": "string", "description": "Caller email"},
        "count": {"type": "integer"},
        "kind": {"type": "string", "enum": ["a", "b"]},
    },
    "required": ["email"],
}


def tool(**kw) -> WebhookTool:
    return WebhookTool(name="find_contact", parameters=PARAMS, **kw)


def test_arguments_are_checked_against_parameters():  # tools AC-2
    t = tool()
    assert argument_errors(t, {"email": "a@b.c", "count": 2, "kind": "a"}) == []
    errors = argument_errors(t, {"count": "two", "kind": "z"})
    assert any("email" in e and "required" in e for e in errors)
    assert any(e.startswith("count:") for e in errors)
    assert any(e.startswith("kind:") for e in errors)


def test_names_and_schema_are_validated():  # tools AC-2
    with pytest.raises(ValidationError):
        WebhookTool(name="Find Contact")
    with pytest.raises(ValidationError):
        WebhookTool(name="x", parameters={"type": "string"})
    with pytest.raises(ValidationError):
        WebhookTool(name="x", parameters={"type": "object", "properties": {"a": {"type": 5}}})


def test_secret_references_are_found_everywhere():  # tools AC-1
    t = tool(
        url="https://api.example.com/{{secrets.ACCOUNT}}/contacts?q={{email}}",
        headers={"Authorization": "Bearer {{ secrets.CRM_KEY }}"},
        body='{"token": "{{secrets.BODY_TOKEN}}"}',
    )
    assert secret_names(t) == {"ACCOUNT", "CRM_KEY", "BODY_TOKEN"}


def test_tools_without_auth_stay_valid():  # integrations AC-4 (backward compatible)
    t = tool()
    assert t.auth is None and t.body_format is None
    assert WebhookTool.model_validate(t.model_dump()) == t


def test_auth_names_a_known_connection():  # integrations AC-4
    t = tool(auth={"connection": "notion"})
    assert t.auth is not None and t.auth.connection == "notion"
    assert t.model_dump()["auth"] == {"connection": "notion"}
    with pytest.raises(ValidationError):
        tool(auth={"connection": "dropbox"})
    with pytest.raises(ValidationError):
        tool(auth={"connection": "google", "token": "x"})


def test_gmail_raw_body_format_needs_a_body():  # integrations AC-5 (plan DD-5)
    body = '{"to": "{{to}}", "subject": "{{subject}}", "body": "{{body}}"}'
    t = tool(auth={"connection": "google"}, method="POST", body=body, body_format="gmail_raw")
    assert t.body_format == "gmail_raw"
    with pytest.raises(ValidationError):
        tool(body_format="gmail_raw")
    with pytest.raises(ValidationError):
        tool(body="{}", body_format="base64")
