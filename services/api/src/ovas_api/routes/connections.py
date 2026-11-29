"""OAuth connections per workspace: apps, sign-in, status and disconnect (integrations FR-1–FR-3,
ADR-0022). Client secrets and tokens are write-only: no response, log record or redirect carries
them."""

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Cookie, HTTPException, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from ovas_api.auth import CurrentUser, Db, Owner, Principal, current_user
from ovas_api.config import get_settings
from ovas_api.connections.providers import (
    STATE_TTL_SECONDS,
    Provider,
    TokenResponseError,
    TokenSet,
    get_provider,
    new_pkce,
    post_token_request,
    providers,
    redirect_uri,
)
from ovas_api.connections.tokens import TOKEN_TIMEOUT_SECONDS, expires_at
from ovas_api.crypto import decrypt, encrypt
from ovas_api.models import Connection, OAuthApp, OAuthState
from ovas_core.tools import ConnectionProvider

log = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/connections", tags=["connections"])
SETTINGS_PATH = "/settings"


class SecretFlag(BaseModel):
    set: bool


class ProviderOut(BaseModel):
    id: ConnectionProvider
    title: str
    # "oauth": an OAuth app and Connect (Google, Notion); "key": a base URL and an API key
    # (Obsidian, FR-10).
    kind: Literal["oauth", "key"]
    scopes: list[str]
    docs_url: str


class OAuthAppOut(BaseModel):
    provider: ConnectionProvider
    client_id: str
    client_secret: SecretFlag
    redirect_uri: str
    updated_at: datetime


class ConnectionOut(BaseModel):
    provider: ConnectionProvider
    account: str
    scopes: list[str]
    status: str  # "connected" | "needs_reconnect"
    connected_at: datetime
    last_used_at: datetime | None


class ConnectionsOut(BaseModel):
    redirect_uri: str  # what to register with each provider (FR-1)
    providers: list[ProviderOut]
    apps: list[OAuthAppOut]
    connections: list[ConnectionOut]


class OAuthAppIn(BaseModel):
    client_id: str = Field(min_length=1, max_length=500)
    # Omit to keep the stored secret (write-only, like workspace secrets).
    client_secret: str | None = Field(default=None, min_length=1, max_length=2000)


class StartOut(BaseModel):
    authorize_url: str


def _app_out(app: OAuthApp) -> OAuthAppOut:
    return OAuthAppOut(
        provider=app.provider,  # pyright: ignore[reportArgumentType]  (checked on write)
        client_id=app.client_id,
        client_secret=SecretFlag(set=app.client_secret_encrypted is not None),
        redirect_uri=redirect_uri(),
        updated_at=app.updated_at,
    )


def _connection_out(c: Connection) -> ConnectionOut:
    return ConnectionOut(
        provider=c.provider,  # pyright: ignore[reportArgumentType]
        account=c.account,
        scopes=list(c.scopes or []),
        status=c.status,
        connected_at=c.connected_at,
        last_used_at=c.last_used_at,
    )


def _oauth_only(provider: str) -> Provider:
    p = get_provider(provider)
    if p.kind != "oauth":
        raise HTTPException(
            422,
            f"{p.title} connects with an address and an API key, not OAuth: save them in "
            "Settings → Connections.",
        )
    return p


async def _app(db: Db, workspace_id: uuid.UUID, provider: str) -> OAuthApp | None:
    return await db.scalar(
        select(OAuthApp).where(OAuthApp.workspace_id == workspace_id, OAuthApp.provider == provider)
    )


async def _connection(db: Db, workspace_id: uuid.UUID, provider: str) -> Connection | None:
    return await db.scalar(
        select(Connection).where(
            Connection.workspace_id == workspace_id, Connection.provider == provider
        )
    )


# ---- signed state (NFR-1) ----


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _mac(body: str) -> str:
    key = get_settings().internal_key.encode()
    return _b64(hmac.new(key, f"oauth-state.{body}".encode(), hashlib.sha256).digest())


def sign_state(payload: dict[str, Any]) -> str:
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    return f"{body}.{_mac(body)}"


def verify_state(state: str) -> dict[str, Any] | None:
    """The payload of a genuine, unexpired state; None otherwise."""
    body, _, mac = state.partition(".")
    if not body or not mac or not hmac.compare_digest(mac, _mac(body)):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except ValueError:
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("exp"), int):
        return None
    return payload if payload["exp"] >= time.time() else None


# ---- routes ----


@router.get("")
async def list_connections(principal: CurrentUser, db: Db) -> ConnectionsOut:
    """Apps and connections of the workspace; never a client secret or a token (FR-1, FR-2)."""
    apps = await db.scalars(
        select(OAuthApp)
        .where(OAuthApp.workspace_id == principal.workspace_id)
        .order_by(OAuthApp.provider)
    )
    conns = await db.scalars(
        select(Connection)
        .where(Connection.workspace_id == principal.workspace_id)
        .order_by(Connection.provider)
    )
    return ConnectionsOut(
        redirect_uri=redirect_uri(),
        providers=[
            ProviderOut(
                id=p.id, title=p.title, kind=p.kind, scopes=list(p.scopes), docs_url=p.docs_url
            )
            for p in providers().values()
        ],
        apps=[_app_out(a) for a in apps],
        connections=[_connection_out(c) for c in conns],
    )


@router.put("/apps/{provider}")
async def save_app(
    provider: ConnectionProvider, body: OAuthAppIn, owner: Owner, db: Db
) -> OAuthAppOut:
    """The workspace's own OAuth client for a provider (FR-1). The secret is write-only."""
    _oauth_only(provider)
    app = await _app(db, owner.workspace_id, provider)
    if app is None:
        app = OAuthApp(workspace_id=owner.workspace_id, provider=provider, client_id=body.client_id)
        db.add(app)
    elif app.client_id != body.client_id and body.client_secret is None:
        raise HTTPException(422, "A new client ID needs its client secret too.")
    app.client_id = body.client_id
    if body.client_secret is not None:
        app.client_secret_encrypted = encrypt(body.client_secret)
    await db.commit()
    await db.refresh(app)
    return _app_out(app)


@router.post("/{provider}/start")
async def start_connection(provider: ConnectionProvider, owner: Owner, db: Db) -> StartOut:
    """Begin the authorization-code flow (FR-2): PKCE where supported and a signed, single-use
    state bound to this user, workspace and provider, valid for 10 minutes."""
    p = _oauth_only(provider)
    app = await _app(db, owner.workspace_id, provider)
    if app is None or app.client_secret_encrypted is None:
        raise HTTPException(
            422, f"Save the {p.title} OAuth client ID and secret in Settings → Connections first."
        )
    now = datetime.now(UTC)
    await db.execute(delete(OAuthState).where(OAuthState.expires_at < now))
    nonce = secrets.token_urlsafe(32)
    verifier, challenge = new_pkce() if p.pkce else (None, None)
    exp = now + timedelta(seconds=STATE_TTL_SECONDS)
    db.add(
        OAuthState(
            nonce=nonce,
            workspace_id=owner.workspace_id,
            user_id=owner.user.id,
            provider=provider,
            verifier_encrypted=encrypt(verifier) if verifier else None,
            expires_at=exp,
        )
    )
    await db.commit()
    state = sign_state(
        {
            "n": nonce,
            "w": str(owner.workspace_id),
            "u": str(owner.user.id),
            "p": provider,
            "exp": int(exp.timestamp()),
        }
    )
    url = p.authorize_redirect(
        client_id=app.client_id,
        redirect_uri=redirect_uri(),
        state=state,
        code_challenge=challenge,
    )
    return StartOut(authorize_url=url)


def _back(**params: str) -> RedirectResponse:
    return RedirectResponse(f"{SETTINGS_PATH}?{urlencode(params)}", status_code=303)


def _refused(code: str, provider: str | None = None) -> RedirectResponse:
    """Send a fixed error code, never text: the studio maps codes to messages, so a crafted
    link cannot put arbitrary words in the Settings page."""
    params = {"connection_error": code}
    if provider:
        params["provider"] = provider
    return _back(**params)


async def _signed_in(db: Db, ovas_session: str | None) -> Principal | None:
    try:
        return await current_user(db, ovas_session)
    except HTTPException:
        return None


async def _exchange(p: Provider, app: OAuthApp, code: str, verifier: str | None) -> TokenSet:
    assert app.client_secret_encrypted is not None
    req = p.code_exchange(
        client_id=app.client_id,
        client_secret=decrypt(app.client_secret_encrypted),
        code=code,
        redirect_uri=redirect_uri(),
        code_verifier=verifier,
    )
    async with httpx.AsyncClient(timeout=TOKEN_TIMEOUT_SECONDS) as client:
        res = await post_token_request(client, req)
        if res.status_code != 200:
            log.warning("%s code exchange refused (HTTP %s)", p.title, res.status_code)
            raise TokenResponseError(f"{p.title} refused the sign-in. Try connecting again.")
        try:
            data = res.json()
        except ValueError as e:
            raise TokenResponseError(f"{p.title} sent an unreadable token answer.") from e
        if not isinstance(data, dict):
            raise TokenResponseError(f"{p.title} sent an unreadable token answer.")
        tokens = p.parse_tokens(data)
        if not tokens.account and p.userinfo_url:
            info = await client.get(p.userinfo_url, headers=p.auth_headers(tokens.access_token))
            if info.status_code == 200:
                try:
                    email = info.json().get("email")
                except (ValueError, AttributeError):
                    email = None
                tokens.account = email if isinstance(email, str) else ""
    return tokens


@router.get("/callback")
async def oauth_callback(
    db: Db,
    state: str = Query(default="", max_length=4000),
    code: str | None = Query(default=None, max_length=4000),
    error: str | None = Query(default=None, max_length=200),
    ovas_session: Annotated[str | None, Cookie()] = None,
) -> RedirectResponse:
    """Where the provider sends the browser back (FR-2). The state must be genuine, unexpired,
    unused and belong to the signed-in user and workspace; it is used up either way. On success
    the tokens are stored encrypted and the browser goes to /settings?connected=<provider>."""
    payload = verify_state(state)
    if payload is None:
        return _refused("invalid")
    provider = str(payload.get("p", ""))
    row = await db.scalar(
        select(OAuthState).where(OAuthState.nonce == str(payload.get("n", ""))).with_for_update()
    )
    if row is None:
        return _refused("used", provider)
    await db.delete(row)  # single use, whatever happens next
    await db.commit()
    principal = await _signed_in(db, ovas_session)
    if (
        principal is None
        or row.provider != provider
        or str(row.workspace_id) != payload.get("w")
        or str(row.user_id) != payload.get("u")
        or principal.workspace_id != row.workspace_id
        or principal.user.id != row.user_id
    ):
        return _refused("foreign", provider)
    if not principal.is_owner:
        return _refused("not_owner", provider)
    if row.expires_at <= datetime.now(UTC):
        return _refused("expired", provider)
    p = get_provider(provider)
    if error or not code:
        return _refused("denied", provider)
    app = await _app(db, row.workspace_id, provider)
    if app is None or app.client_secret_encrypted is None:
        return _refused("not_configured", provider)
    verifier = decrypt(row.verifier_encrypted) if row.verifier_encrypted else None
    try:
        tokens = await _exchange(p, app, code, verifier)
    except TokenResponseError as e:
        log.warning("%s sign-in failed: %s", p.title, e)
        return _refused("refused", provider)
    except httpx.HTTPError as e:
        log.warning("%s code exchange failed: %s", p.title, type(e).__name__)
        return _refused("unreachable", provider)
    now = datetime.now(UTC)
    conn = await _connection(db, row.workspace_id, provider)
    if conn is None:
        conn = Connection(workspace_id=row.workspace_id, provider=provider)
        db.add(conn)
    elif tokens.refresh_token is None and conn.account != tokens.account:
        conn.refresh_token_encrypted = None  # another account's refresh token must not be reused
    conn.account = tokens.account[:320]
    conn.scopes = tokens.scopes or list(p.scopes)
    conn.access_token_encrypted = encrypt(tokens.access_token)
    if tokens.refresh_token:
        conn.refresh_token_encrypted = encrypt(tokens.refresh_token)
    conn.expires_at = expires_at(tokens, now)
    conn.status = "connected"
    conn.connected_at = now
    await db.commit()
    return _back(connected=provider)


@router.delete("/{provider}", status_code=204)
async def disconnect(provider: ConnectionProvider, owner: Owner, db: Db) -> None:
    """Forget the connection and its tokens (FR-2). Tools using it then fail with "not
    connected" until the owner connects again."""
    conn = await _connection(db, owner.workspace_id, provider)
    if conn is None:
        raise HTTPException(404, f"{get_provider(provider).title} is not connected.")
    await db.delete(conn)
    await db.commit()
