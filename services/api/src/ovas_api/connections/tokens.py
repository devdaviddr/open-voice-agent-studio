"""Access tokens for connected tools: read, refresh on demand, report failures (integrations FR-3).

Tokens exist decrypted only in this process's memory, for the one request that needs them. They
are never logged and never returned: callers pass them straight to the executor, which masks them.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ovas_api.connections.providers import (
    REFRESH_MARGIN_SECONDS,
    Provider,
    TokenResponseError,
    TokenSet,
    get_provider,
    post_token_request,
)
from ovas_api.crypto import decrypt, encrypt
from ovas_api.models import Connection, OAuthApp

log = logging.getLogger(__name__)

TOKEN_TIMEOUT_SECONDS = 10.0


class ConnectionUnavailable(Exception):
    """The workspace cannot call this provider right now. The message is safe to show.

    `status` is "not_connected", "needs_reconnect" or "error" (the provider could not be reached).
    """

    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class ConnectionAuth:
    """What the executor needs for a tool with `auth.connection`.

    `token` is only awaited after the tool's URL passed the provider's host lock, so a refused
    call never refreshes or even decrypts a token.
    """

    provider: Provider
    token: Callable[[], Awaitable[str]]
    #: Called with a token the provider answered 401 to; returns a fresh one or raises
    #: ConnectionUnavailable (and marks the connection needs_reconnect) when it cannot.
    rejected: Callable[[str], Awaitable[str]] | None = None


def not_connected(provider: Provider) -> ConnectionUnavailable:
    return ConnectionUnavailable(
        "not_connected",
        f"{provider.title} is not connected. The workspace owner can connect it in "
        "Settings → Connections.",
    )


def needs_reconnect(provider: Provider) -> ConnectionUnavailable:
    return ConnectionUnavailable(
        "needs_reconnect",
        f"The {provider.title} connection needs reconnecting. The workspace owner can reconnect "
        "it in Settings → Connections.",
    )


def expires_at(tokens: TokenSet, now: datetime | None = None) -> datetime | None:
    if tokens.expires_in is None:
        return None
    return (now or datetime.now(UTC)) + timedelta(seconds=tokens.expires_in)


def _stale(conn: Connection, now: datetime) -> bool:
    return (
        conn.expires_at is not None
        and conn.expires_at - timedelta(seconds=REFRESH_MARGIN_SECONDS) <= now
    )


async def _mark_needs_reconnect(db: AsyncSession, conn: Connection) -> None:
    conn.status = "needs_reconnect"
    await db.commit()


async def _refresh(db: AsyncSession, conn: Connection, provider: Provider) -> str:
    """Refresh `conn` (locked by the caller) and return the new access token."""
    app = await db.scalar(
        select(OAuthApp).where(
            OAuthApp.workspace_id == conn.workspace_id, OAuthApp.provider == conn.provider
        )
    )
    if conn.refresh_token_encrypted is None or app is None or app.client_secret_encrypted is None:
        await _mark_needs_reconnect(db, conn)
        raise needs_reconnect(provider)
    req = provider.refresh(
        client_id=app.client_id,
        client_secret=decrypt(app.client_secret_encrypted),
        refresh_token=decrypt(conn.refresh_token_encrypted),
    )
    try:
        async with httpx.AsyncClient(timeout=TOKEN_TIMEOUT_SECONDS) as client:
            res = await post_token_request(client, req)
    except httpx.HTTPError as e:
        await db.commit()  # nothing changed: release the row lock; the tokens may still work
        log.warning("%s token refresh failed: %s", provider.title, type(e).__name__)
        raise ConnectionUnavailable(
            "error", f"Could not reach {provider.title} to refresh the connection. Try again."
        ) from e
    try:
        tokens = provider.parse_tokens(res.json()) if res.status_code == 200 else None
    except (ValueError, TokenResponseError):
        tokens = None
    if tokens is None:
        # Only the status is logged: the body can echo request details.
        log.warning("%s token refresh refused (HTTP %s)", provider.title, res.status_code)
        if res.status_code in (400, 401):  # invalid_grant: revoked or expired for good
            await _mark_needs_reconnect(db, conn)
            raise needs_reconnect(provider)
        await db.commit()  # a 429, a 5xx or an odd answer may pass: keep the connection
        raise ConnectionUnavailable(
            "error",
            f"{provider.title} could not refresh the connection just now "
            f"(HTTP {res.status_code}). Try again.",
        )
    now = datetime.now(UTC)
    conn.access_token_encrypted = encrypt(tokens.access_token)
    if tokens.refresh_token:  # Notion rotates refresh tokens; Google keeps the old one
        conn.refresh_token_encrypted = encrypt(tokens.refresh_token)
    if tokens.scopes:
        conn.scopes = tokens.scopes
    conn.expires_at = expires_at(tokens, now)
    conn.status = "connected"
    conn.last_used_at = now
    await db.commit()
    return tokens.access_token


async def access_token(
    db: AsyncSession, workspace_id: uuid.UUID, provider_id: str, *, rejected: str | None = None
) -> str:
    """A live access token for the workspace's connection, refreshed first when it is (about to
    be) expired. Raises ConnectionUnavailable. The row lock (FOR UPDATE) makes concurrent calls
    wait for one refresh instead of each spending the refresh token (plan DD-3)."""
    provider = get_provider(provider_id)
    conn = await db.scalar(
        select(Connection)
        .where(Connection.workspace_id == workspace_id, Connection.provider == provider.id)
        .with_for_update()
    )
    if conn is None:
        await db.commit()  # release the row lock (commit, not rollback: keeps loaded rows)
        raise not_connected(provider)
    if conn.status != "connected":
        await db.commit()  # release the row lock (commit, not rollback: keeps loaded rows)
        raise needs_reconnect(provider)
    now = datetime.now(UTC)
    token = decrypt(conn.access_token_encrypted)
    if rejected is not None and token == rejected:
        # The provider refused a token that had not expired (revoked, FR-3): refresh once; if
        # that is refused too, the connection needs reconnecting.
        if conn.refresh_token_encrypted is None:
            await _mark_needs_reconnect(db, conn)
            raise needs_reconnect(provider)
        return await _refresh(db, conn, provider)
    if _stale(conn, now):
        return await _refresh(db, conn, provider)
    conn.last_used_at = now
    await db.commit()
    return token


async def saved_base_url(db: AsyncSession, workspace_id: uuid.UUID, provider_id: str) -> str | None:
    """A key connection's base URL (kept in `account`); None when it is not connected. Reads no
    key: the host lock runs on this before any key is decrypted (integrations AC-11)."""
    account = await db.scalar(
        select(Connection.account).where(
            Connection.workspace_id == workspace_id, Connection.provider == provider_id
        )
    )
    return account or None


async def connection_auth(
    db: AsyncSession, workspace_id: uuid.UUID, provider_id: str
) -> ConnectionAuth:
    """The executor's view of a workspace connection; the token is fetched lazily. For a key
    connection (Obsidian) the provider carries the saved base URL, its only allowed host."""

    async def token() -> str:
        return await access_token(db, workspace_id, provider_id)

    async def rejected(old: str) -> str:
        return await access_token(db, workspace_id, provider_id, rejected=old)

    provider = get_provider(provider_id)
    if provider.kind == "key":
        base_url = await saved_base_url(db, workspace_id, provider_id)
        # No refresh for a key: a 401 is the plugin's answer, shown as is.
        return ConnectionAuth(provider=get_provider(provider_id, base_url=base_url), token=token)
    return ConnectionAuth(provider=provider, token=token, rejected=rejected)
