"""The Obsidian key connection (spec/integrations FR-10, plan §9).

The workspace owner saves the address of an Obsidian app running the community Local REST API
plugin and the plugin's API key. The key is write-only and stored encrypted in the connections
table (`provider = "obsidian"`, key in `access_token_encrypted`, base URL in `account`, no
expiry), so listing, Disconnect (`DELETE /v1/connections/obsidian`), the executor and the
assistant's context treat it like the OAuth connections. No response carries the key.
"""

import ipaddress
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from ovas_api.auth import Db, Owner
from ovas_api.config import get_settings
from ovas_api.connections.tokens import connection_auth
from ovas_api.crypto import encrypt
from ovas_api.models import Connection
from ovas_api.tools.executor import execute
from ovas_api.tools.network import parse_allowed
from ovas_core.tools import ToolAuth, WebhookTool

router = APIRouter(prefix="/v1/connections/obsidian", tags=["connections"])
PROVIDER = "obsidian"
MAX_BASE_URL = 300

# The plugin's status endpoint: answers without a key and says whether the key was accepted.
STATUS_TOOL = WebhookTool(
    name="obsidian_status",
    method="GET",
    url="{{connection.base_url}}/",
    timeout_ms=8000,
    auth=ToolAuth(connection="obsidian"),
)


class SecretFlag(BaseModel):
    set: bool


class ObsidianIn(BaseModel):
    base_url: str = Field(min_length=1, max_length=MAX_BASE_URL)
    # Omit to keep the stored key (write-only). A new base URL needs the key again.
    api_key: str | None = Field(default=None, min_length=1, max_length=500)


class ObsidianOut(BaseModel):
    provider: Literal["obsidian"] = "obsidian"
    base_url: str
    api_key: SecretFlag
    status: str  # "connected"
    connected_at: datetime
    last_used_at: datetime | None


class ObsidianTestOut(BaseModel):
    ok: bool  # the plugin answered at the saved address
    authenticated: bool  # and it accepted the API key
    message: str


def _http_allowed(host: str) -> bool:
    """FR-10: plain http only for a host the operator listed in OVAS_TOOL_ALLOWED_HOSTS."""
    hosts, nets = parse_allowed(get_settings().tool_allowed_hosts)
    if host in hosts:
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(ip in net for net in nets)


def normalise_base_url(raw: str) -> str:
    """`scheme://host[:port][/path]`, lower-case scheme and host, no trailing slash. Raises 422
    with what to change."""
    text = raw.strip()
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError as e:
        raise HTTPException(422, "The address has an invalid port number.") from e
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        raise HTTPException(
            422,
            "Enter the plugin's address as https://host[:port], e.g. https://obsidian.lan:27124.",
        )
    if parts.username or parts.password or parts.query or parts.fragment:
        raise HTTPException(
            422, "Leave user names, passwords, ?queries and #fragments out of the address."
        )
    if scheme == "http" and not _http_allowed(host):
        raise HTTPException(
            422,
            f"Use https for {host}. Plain http is only allowed for hosts the operator lists in "
            "OVAS_TOOL_ALLOWED_HOSTS.",
        )
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc += f":{port}"
    return f"{scheme}://{netloc}{parts.path.rstrip('/')}"


def _out(conn: Connection) -> ObsidianOut:
    return ObsidianOut(
        base_url=conn.account,
        api_key=SecretFlag(set=bool(conn.access_token_encrypted)),
        status=conn.status,
        connected_at=conn.connected_at,
        last_used_at=conn.last_used_at,
    )


async def _connection(db: Db, owner: Owner) -> Connection | None:
    return await db.scalar(
        select(Connection).where(
            Connection.workspace_id == owner.workspace_id, Connection.provider == PROVIDER
        )
    )


@router.put("")
async def save_obsidian(body: ObsidianIn, owner: Owner, db: Db) -> ObsidianOut:
    """Save the plugin's address and API key (FR-10). The key is write-only and encrypted."""
    base = normalise_base_url(body.base_url)
    key = body.api_key.strip() if body.api_key else None
    conn = await _connection(db, owner)
    if conn is None and not key:
        raise HTTPException(422, "Enter the plugin's API key too.")
    if conn is not None and not key and conn.account != base:
        # The saved key is only ever sent to the address it was saved with.
        raise HTTPException(422, "A new address needs the API key again.")
    now = datetime.now(UTC)
    if conn is None:
        conn = Connection(workspace_id=owner.workspace_id, provider=PROVIDER)
        db.add(conn)
    if key:
        conn.access_token_encrypted = encrypt(key)
        conn.connected_at = now
    conn.account = base
    conn.scopes = []
    conn.refresh_token_encrypted = None
    conn.expires_at = None  # a key does not expire
    conn.status = "connected"
    await db.commit()
    await db.refresh(conn)
    return _out(conn)


@router.post("/test")
async def test_obsidian(owner: Owner, db: Db) -> ObsidianTestOut:
    """Call the plugin's status endpoint (GET /) with the saved key, through the same executor
    path as Obsidian tools: host lock, private-address exception for this host, key masked."""
    conn = await _connection(db, owner)
    if conn is None:
        raise HTTPException(404, "Obsidian is not connected. Save its address and API key first.")
    base = conn.account
    auth = await connection_auth(db, owner.workspace_id, PROVIDER)
    result = await execute(STATUS_TOOL, {}, connection=auth)
    if not isinstance(result.status, int):
        return ObsidianTestOut(
            ok=False,
            authenticated=False,
            message=f"Could not reach Obsidian at {base}: {result.error or result.status}",
        )
    if result.status != 200 or not isinstance(result.body, dict):
        return ObsidianTestOut(
            ok=False,
            authenticated=False,
            message=f"{base} answered HTTP {result.status}, not like the Local REST API plugin. "
            "Check the address.",
        )
    if result.body.get("authenticated") is True:
        return ObsidianTestOut(ok=True, authenticated=True, message="Connected (vault reachable).")
    return ObsidianTestOut(
        ok=True,
        authenticated=False,
        message="The plugin answered, but did not accept the API key. Copy it again from "
        "Obsidian → Settings → Local REST API.",
    )
