"""Render and send a tool's request safely; one code path for Try it and sessions."""

import json
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote, urlsplit

import httpcore
from pydantic import BaseModel

from ovas_api.config import get_settings
from ovas_api.connections.tokens import ConnectionAuth, ConnectionUnavailable
from ovas_api.tools.gmail import InvalidMessage, gmail_raw
from ovas_api.tools.network import BlockedAddress, SafeBackend, parse_allowed
from ovas_core.tools import PLACEHOLDER, WebhookTool

MAX_BODY = 1024 * 1024  # FR-14
SHOW_BODY = 64 * 1024  # FR-3: what the editor displays
KEPT_HEADERS = {"content-type", "content-length", "date", "location", "retry-after"}


class MaskedRequest(BaseModel):
    method: str
    url: str
    headers: dict[str, str]
    body: str | None


class ToolResult(BaseModel):
    ok: bool
    # HTTP status, or "timeout" / "blocked" / "error" / "invalid"; for a tool using a connection
    # also "not_connected" / "needs_reconnect" (integrations FR-3)
    status: int | str
    latency_ms: int
    headers: dict[str, str] = {}
    body: Any = None
    truncated: bool = False
    error: str | None = None
    request: MaskedRequest


class MissingSecret(Exception):
    pass


def _lookup(name: str, ctx: dict[str, Any]) -> Any:
    if name in ctx:
        return ctx[name]
    value: Any = ctx
    for part in name.split("."):
        if not isinstance(value, dict) or part not in value:
            return ""
        value = value[part]
    return value


def render(template: str, ctx: dict[str, Any], mode: str) -> str:
    """mode: "url" or "form" (percent-encoded), "text" (as is) or "json" (JSON-safe).

    Secrets go into URLs as they are: they are set by the workspace owner, and some hold a path
    (a Slack webhook) that encoding would break.
    """
    if mode == "json":
        # A placeholder that is a whole JSON string ("{{x}}") becomes the JSON value of x.
        template = re.sub(
            r'"\{\{\s*([a-zA-Z_][\w.]*)\s*\}\}"',
            lambda m: json.dumps(_lookup(m.group(1), ctx)),
            template,
        )

    def one(m: re.Match[str]) -> str:
        value = _lookup(m.group(1), ctx)
        text = value if isinstance(value, str) else json.dumps(value)
        if mode == "url" and m.group(1).startswith("secrets."):
            return text
        if mode in ("url", "form"):
            return quote(text, safe="")
        if mode == "json":
            return json.dumps(text)[1:-1]
        return text

    return PLACEHOLDER.sub(one, template)


def _context(arguments: dict[str, Any], variables: dict[str, Any], secrets: dict[str, str]):
    return {**variables, **arguments, "secrets": secrets}


def _mask(text: str, secrets: dict[str, str]) -> str:
    for name, value in secrets.items():
        if value:
            text = text.replace(value, f"[secret:{name}]").replace(
                quote(value, safe=""), f"[secret:{name}]"
            )
    return text


def build_request(
    tool: WebhookTool, arguments: dict[str, Any], variables: dict[str, Any], secrets: dict[str, str]
) -> tuple[str, dict[str, str], bytes | None, MaskedRequest]:
    ctx = _context(arguments, variables, secrets)
    url = render(tool.url, ctx, "url")
    headers = {k: render(v, ctx, "text") for k, v in tool.headers.items()}
    content_type = next((v for k, v in headers.items() if k.lower() == "content-type"), "")
    form = "x-www-form-urlencoded" in content_type.lower()
    body = render(tool.body, ctx, "form" if form else "json") if tool.body else None
    if body is not None and not content_type:
        headers["Content-Type"] = "application/json"
    masked = MaskedRequest(
        method=tool.method,
        url=_mask(url, secrets),
        headers={k: _mask(v, secrets) for k, v in headers.items()},
        body=_mask(body, secrets) if body is not None else None,
    )
    return url, headers, body.encode() if body is not None else None, masked


def _decode(raw: bytes, content_type: str) -> Any:
    text = raw.decode("utf-8", errors="replace")
    if "json" in content_type:
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text
    return text


GMAIL_HEADERS = ("From", "Subject", "Date")


async def _gmail_messages(
    raw: bytes,
    list_url: str,
    get: Callable[[str], Awaitable[tuple[int, bytes, dict[str, str], bool]]],
) -> bytes:
    """Turn Gmail's list answer (ids only) into what an agent can read out (integrations FR-5):
    one metadata request per match, on the same host and connection as the list call."""
    try:
        ids = [m["id"] for m in json.loads(raw).get("messages", []) if isinstance(m.get("id"), str)]
    except (ValueError, AttributeError, TypeError, KeyError):
        return raw
    parts = urlsplit(list_url)
    base = f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/')}"
    query = "format=metadata&" + "&".join(f"metadataHeaders={h}" for h in GMAIL_HEADERS)
    messages = []
    for mid in ids[:10]:
        status, body, _, _ = await get(f"{base}/{quote(mid, safe='')}?{query}")
        if status != 200:
            continue
        try:
            msg = json.loads(body)
            found = {h["name"]: h["value"] for h in msg.get("payload", {}).get("headers", [])}
        except (ValueError, AttributeError, TypeError, KeyError):
            continue
        messages.append(
            {
                "id": mid,
                "from": found.get("From", ""),
                "subject": found.get("Subject", ""),
                "date": found.get("Date", ""),
                "snippet": msg.get("snippet", ""),
            }
        )
    return json.dumps({"messages": messages, "count": len(messages)}).encode()


async def execute(
    tool: WebhookTool,
    arguments: dict[str, Any],
    *,
    variables: dict[str, Any] | None = None,
    secrets: dict[str, str] | None = None,
    connection: ConnectionAuth | None = None,
) -> ToolResult:
    """Send the tool's request.

    A tool with `auth.connection` needs `connection` (integrations FR-4): its own rendered URL
    must be https to one of the provider's API hosts, checked before any token is fetched; then
    the provider's authorization replaces any the tool set. The token is masked in the result.
    """
    secrets = dict(secrets or {})
    url, headers, body, masked = build_request(tool, arguments, variables or {}, secrets)
    start = time.perf_counter()

    def result(**kw: Any) -> ToolResult:
        return ToolResult(
            latency_ms=int((time.perf_counter() - start) * 1000), request=masked, **kw
        )

    scheme = urlsplit(url).scheme.lower()
    if scheme not in ("http", "https") or not urlsplit(url).hostname:
        return result(
            ok=False, status="blocked", error="Tool URLs must start with http:// or https://."
        )
    if tool.body_format == "gmail_raw" and body is not None:  # plan DD-5
        try:
            body = gmail_raw(body.decode()).encode()
        except InvalidMessage as e:
            return result(ok=False, status="invalid", error=str(e))
    token: str | None = None
    if tool.auth is not None:
        if connection is None or connection.provider.id != tool.auth.connection:
            raise ValueError("A tool using a connection needs that provider's ConnectionAuth")
        provider = connection.provider
        if not provider.allows_url(url):  # the host lock, on the tool's own URL
            hosts = ", ".join(provider.api_hosts) or "none configured"
            return result(
                ok=False,
                status="blocked",
                error=f"A tool using the {provider.title} connection can only call "
                f"{provider.title}'s API over https ({hosts}).",
            )
        try:
            token = await connection.token()
        except ConnectionUnavailable as e:
            return result(ok=False, status=e.status, error=str(e))
        auth = provider.auth_headers(token)
        replaced = {k.lower() for k in auth}
        headers = {k: v for k, v in headers.items() if k.lower() not in replaced} | auth
        label = f"connection:{provider.id}"
        secrets[label] = token  # masked like a secret from here on
        shown = {k: v for k, v in masked.headers.items() if k.lower() not in replaced}
        masked = masked.model_copy(
            update={"headers": shown | {k: _mask(v, {label: token}) for k, v in auth.items()}}
        )
        url = provider.route(url)  # unchanged outside tests (OVAS_*_API_BASE_URL)
    hosts, nets = parse_allowed(get_settings().tool_allowed_hosts)
    timeout = tool.timeout_ms / 1000
    extensions = {
        "timeout": {"connect": timeout, "read": timeout, "write": timeout, "pool": timeout}
    }

    async def send(
        headers: dict[str, str],
        target: str = url,
        method: str = tool.method,
        content: bytes | None = body,
    ) -> tuple[int, bytes, dict[str, str], bool]:
        pool = httpcore.AsyncConnectionPool(network_backend=SafeBackend(hosts, nets))
        async with (
            pool,
            pool.stream(
                method,
                target,
                headers=list(headers.items()),
                content=content,
                extensions=extensions,
            ) as response,
        ):
            chunks: list[bytes] = []
            size, truncated = 0, False
            async for chunk in response.aiter_stream():
                chunks.append(chunk)
                size += len(chunk)
                if size > MAX_BODY:
                    truncated = True
                    break
            kept = {
                k.decode().lower(): v.decode(errors="replace")
                for k, v in response.headers
                if k.decode().lower() in KEPT_HEADERS
            }
            return response.status, b"".join(chunks)[:MAX_BODY], kept, truncated

    try:
        status, raw, resp_headers, truncated = await send(headers)
        if status == 401 and token is not None and connection is not None and connection.rejected:
            # A token refused before it expired (revoked, FR-3): refresh once and retry. If the
            # refresh is refused, the connection is marked needs_reconnect.
            try:
                token = await connection.rejected(token)
            except ConnectionUnavailable as e:
                return result(ok=False, status=e.status, error=str(e))
            auth = connection.provider.auth_headers(token)
            headers = headers | auth
            secrets[f"connection:{connection.provider.id}"] = token
            status, raw, resp_headers, truncated = await send(headers)
        if tool.response_format == "gmail_messages" and status == 200:
            raw = await _gmail_messages(raw, url, lambda target: send(headers, target, "GET", None))
    except BlockedAddress as e:
        return result(ok=False, status="blocked", error=str(e))
    except httpcore.TimeoutException:
        return result(ok=False, status="timeout", error=f"No answer within {timeout:g} s.")
    except (httpcore.NetworkError, httpcore.ProtocolError, httpcore.UnsupportedProtocol) as e:
        return result(ok=False, status="error", error=f"{type(e).__name__}: {e}")
    if tool.response_format == "gmail_messages" and status == 200:
        resp_headers["content-type"] = "application/json"
    decoded = _decode(raw, resp_headers.get("content-type", ""))
    if isinstance(decoded, str):
        decoded = _mask(decoded, secrets)
    elif secrets:
        decoded = json.loads(_mask(json.dumps(decoded), secrets))
    return result(
        ok=200 <= status < 300,
        status=status,
        headers=resp_headers,
        body=decoded,
        truncated=truncated,
    )
