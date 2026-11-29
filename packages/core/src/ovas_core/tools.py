"""Workspace tool definitions shared by the API and the engine (spec/tools FR-2)."""

import re
from typing import Any, Literal

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TOOL_NAME = r"^[a-z][a-z0-9_]{0,63}$"
SECRET_NAME = r"^[A-Z][A-Z0-9_]{0,63}$"
# Built-in tool names (ovas_core.spec.BuiltinTool); a workspace tool may not shadow them.
RESERVED_NAMES = {"end_session", "go_to_node", "set_variable", "search_knowledge", "recall_memory"}
PLACEHOLDER = re.compile(r"\{\{\s*([a-zA-Z_][\w.]*)\s*\}\}")


class MockResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    status: int = Field(default=200, ge=100, le=599)
    body: Any = None


class SampleResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: int = Field(ge=100, le=599)
    body: Any = None


# Workspace connections a tool can authenticate through (spec/integrations FR-4, FR-11,
# ADR-0022): Google and Notion sign in with OAuth; Obsidian (the Local REST API plugin) uses the
# owner's base URL and API key.
ConnectionProvider = Literal["google", "notion", "obsidian"]
CONNECTION_PROVIDERS: tuple[ConnectionProvider, ...] = ("google", "notion", "obsidian")


class ToolAuth(BaseModel):
    """Use the workspace's connection to a provider for this tool's requests.

    At call time the API adds the provider's `Authorization: Bearer <token>` (refreshing it when
    needed) plus its required headers (Notion-Version), and refuses any URL whose host is not one
    of that provider's API hosts. The token never appears in the definition, results or events.

    For "obsidian" the only allowed host is the saved base URL's scheme, host and port; the URL
    refers to it as {{connection.base_url}} (integrations FR-11, plan DD-6).
    """

    model_config = ConfigDict(extra="forbid")
    connection: ConnectionProvider


# "gmail_raw" (plan DD-5): the rendered body is a JSON object {"to", "subject", "body"} (optional
# "cc", "bcc", "reply_to"); the API turns it into {"raw": <RFC 822 message, base64url>} before
# sending, because templates cannot base64url-encode.
# "text" (plan DD-8): the rendered body is sent as plain text with the tool's Content-Type
# (text/plain when it sets none), not as JSON; placeholders are inserted as they are.
# "obsidian_update" (integrations FR-12): the rendered body is a JSON object {"mode", "content",
# "heading"}; the API sends the Local REST API request for that mode: "append" POSTs the text to
# the end of the note, "under_heading" PATCHes it in under `heading`, "replace" PUTs the whole
# note. One tool can then offer all three, which a fixed method could not.
BodyFormat = Literal["gmail_raw", "text", "obsidian_update"]

# "gmail_messages" (integrations FR-5): Gmail's list answers only ids, so the API fetches each
# match's From, Subject, Date and snippet and answers {"messages": [...], "count": n} instead.
ResponseFormat = Literal["gmail_messages"]


class WebhookTool(BaseModel):
    """What a builder defines. Templates use {{param}}, {{secrets.NAME}} and {{variable}}."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["webhook"] = "webhook"
    name: str = Field(pattern=TOOL_NAME, description="snake_case, unique per workspace")
    description: str = Field(default="", max_length=2000, description="When to use it")
    parameters: dict[str, Any] = Field(
        default_factory=lambda: {"type": "object", "properties": {}, "required": []}
    )
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    url: str = Field(default="https://", max_length=2000)
    headers: dict[str, str] = Field(default_factory=dict)
    body: str | None = Field(default=None, max_length=20_000)
    timeout_ms: int = Field(default=8000, ge=1000, le=30_000)
    wait_message: str | None = Field(default=None, max_length=300)
    failure_message: str | None = Field(default=None, max_length=300)
    confirm: bool = False
    mock: MockResponse | None = None
    auth: ToolAuth | None = Field(
        default=None, description="Authenticate through a workspace connection (OAuth or key)"
    )
    body_format: BodyFormat | None = Field(
        default=None, description="Server-side body transform; None sends the body as rendered"
    )
    response_format: ResponseFormat | None = Field(
        default=None, description="Server-side response transform; None returns the answer as is"
    )
    create_only: bool = Field(
        default=False,
        description="Refuse the call when a GET of the same URL answers 200 (no overwrite)",
    )

    @field_validator("name")
    @classmethod
    def _not_builtin(cls, v: str) -> str:
        if v in RESERVED_NAMES:
            raise ValueError(f"{v} is a built-in tool name; choose another")
        return v

    @field_validator("parameters")
    @classmethod
    def _object_schema(cls, v: dict[str, Any]) -> dict[str, Any]:
        if v.get("type") != "object" or not isinstance(v.get("properties", {}), dict):
            raise ValueError("parameters must be a JSON Schema object with properties")
        try:
            Draft202012Validator.check_schema(v)
        except SchemaError as e:
            raise ValueError(f"parameters is not valid JSON Schema: {e.message}") from e
        return v

    @model_validator(mode="after")
    def _body_format_needs_body(self) -> "WebhookTool":
        if self.body_format == "gmail_raw" and not self.body:
            raise ValueError('body_format "gmail_raw" needs a JSON body with to, subject and body')
        if self.body_format == "obsidian_update" and not self.body:
            raise ValueError('body_format "obsidian_update" needs a JSON body with mode, content')
        return self


def argument_errors(tool: WebhookTool, arguments: dict[str, Any]) -> list[str]:
    """Human-readable problems with arguments, empty when they match the tool's parameters."""
    validator = Draft202012Validator(tool.parameters)
    return [
        f"{'.'.join(str(p) for p in e.absolute_path) or 'arguments'}: {e.message}"
        for e in sorted(validator.iter_errors(arguments), key=lambda e: list(e.absolute_path))
    ]


def secret_names(tool: WebhookTool) -> set[str]:
    """Secrets a tool references as {{secrets.NAME}} anywhere in its request."""
    text = " ".join([tool.url, tool.body or "", *tool.headers.keys(), *tool.headers.values()])
    return {
        m.group(1).removeprefix("secrets.")
        for m in PLACEHOLDER.finditer(text)
        if m.group(1).startswith("secrets.")
    }
