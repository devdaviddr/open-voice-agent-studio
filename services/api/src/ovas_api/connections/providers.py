"""The connection provider registry (spec/integrations plan §3, §9).

One `Provider` per supported service says how to send the person to sign in, how to exchange and
refresh tokens, which API hosts a connected tool may call, which headers every call needs and how
to name the connected account. Obsidian is a key connection (`kind = "key"`): no OAuth, and its
only API host is the workspace's saved base URL, given at call time (plan DD-6). Endpoints and
hosts come from `Settings`, so tests and e2e can point them at the fake provider in
`services/api/tests/fake_provider.py`.

Pure functions only: no database and no network. The OAuth routes, the refresh logic and the
executor build on these.
"""

import base64
import hashlib
import json
import secrets
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import SplitResult, urlencode, urlsplit

import httpx
from pydantic import BaseModel

from ovas_api.config import Settings, get_settings
from ovas_core.tools import CONNECTION_PROVIDERS, ConnectionProvider

# A signed `state` is valid this long and only once (NFR-1).
STATE_TTL_SECONDS = 600
# Refresh an access token this many seconds before it expires.
REFRESH_MARGIN_SECONDS = 60
GOOGLE_SCOPE = "https://www.googleapis.com/auth/"


class UnknownProvider(ValueError):
    pass


class TokenResponseError(ValueError):
    """The token endpoint answered without an access token. Message is safe to show."""


class TokenSet(BaseModel):
    """What a token endpoint returned, normalised. Never send this to a client or log it."""

    access_token: str
    refresh_token: str | None = None
    expires_in: int | None = None  # seconds; None: the token does not expire (Notion)
    scopes: list[str] = []
    account: str = ""


@dataclass(frozen=True)
class TokenRequest:
    """Keyword arguments for `httpx.AsyncClient.post(url, ...)`; carries the client secret."""

    url: str
    headers: dict[str, str] = field(default_factory=dict)
    data: dict[str, str] | None = None  # form-encoded body (Google)
    json: dict[str, str] | None = None  # JSON body (Notion)


@dataclass(frozen=True)
class Provider:
    id: ConnectionProvider
    title: str
    authorize_url: str
    token_url: str
    # "form": client_id/client_secret in a form body (Google). "basic_json": HTTP Basic auth with
    # client_id:client_secret and a JSON body (Notion).
    token_auth: Literal["form", "basic_json"]
    pkce: bool
    scopes: tuple[str, ...]
    # Fixed query parameters added to the authorize URL.
    authorize_params: dict[str, str]
    # Hosts connected tools may call; "*.example.com" matches any subdomain of example.com.
    api_hosts: tuple[str, ...]
    # Headers every API call carries besides Authorization (Notion-Version).
    extra_headers: dict[str, str]
    docs_url: str
    # Fallback for the account name when the token response has none: GET with the access token,
    # read "email". None when the provider has no such endpoint.
    userinfo_url: str | None = None
    # Test/e2e only (OVAS_*_API_BASE_URL): where connected calls really go; see `route`.
    api_base_url: str | None = None
    # "oauth": signs in through the provider (Google, Notion). "key": the owner saves a base URL
    # and an API key (Obsidian); no app, no refresh, no callback.
    kind: Literal["oauth", "key"] = "oauth"
    # Key connections only: the workspace's saved base URL (None when not connected). The host
    # lock then allows exactly its scheme, host and port (plan DD-6).
    base_url: str | None = None

    def authorize_redirect(
        self, *, client_id: str, redirect_uri: str, state: str, code_challenge: str | None
    ) -> str:
        """The URL the browser goes to for consent. `code_challenge` is required when pkce."""
        params = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "state": state,
            **self.authorize_params,
        }
        if self.scopes:
            params["scope"] = " ".join(self.scopes)
        if self.pkce:
            if not code_challenge:
                raise ValueError(f"{self.title} needs a PKCE code challenge")
            params |= {"code_challenge": code_challenge, "code_challenge_method": "S256"}
        sep = "&" if "?" in self.authorize_url else "?"
        return f"{self.authorize_url}{sep}{urlencode(params)}"

    def _token_request(
        self, client_id: str, client_secret: str, grant: dict[str, str]
    ) -> TokenRequest:
        if self.token_auth == "form":
            return TokenRequest(
                url=self.token_url,
                headers={"Accept": "application/json"},
                data={**grant, "client_id": client_id, "client_secret": client_secret},
            )
        basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        return TokenRequest(
            url=self.token_url,
            headers={"Authorization": f"Basic {basic}", "Accept": "application/json"},
            json=grant,
        )

    def code_exchange(
        self,
        *,
        client_id: str,
        client_secret: str,
        code: str,
        redirect_uri: str,
        code_verifier: str | None,
    ) -> TokenRequest:
        grant = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri}
        if self.pkce:
            if not code_verifier:
                raise ValueError(f"{self.title} needs the PKCE code verifier")
            grant["code_verifier"] = code_verifier
        return self._token_request(client_id, client_secret, grant)

    def refresh(self, *, client_id: str, client_secret: str, refresh_token: str) -> TokenRequest:
        grant = {"grant_type": "refresh_token", "refresh_token": refresh_token}
        return self._token_request(client_id, client_secret, grant)

    def parse_tokens(self, data: dict[str, Any]) -> TokenSet:
        """Normalise a token endpoint's JSON answer (code exchange or refresh).

        A refresh answer may omit `refresh_token` and the account; callers keep the stored ones.
        """
        access = data.get("access_token")
        if not isinstance(access, str) or not access:
            raise TokenResponseError(
                f"{self.title} did not return an access token"
                + (f" ({data['error']})" if isinstance(data.get("error"), str) else "")
            )
        try:
            expires = int(data["expires_in"]) if data.get("expires_in") else None
        except (TypeError, ValueError):
            expires = None
        scope = data.get("scope")
        return TokenSet(
            access_token=access,
            refresh_token=data.get("refresh_token") or None,
            expires_in=expires,
            scopes=scope.split() if isinstance(scope, str) else [],
            account=self.account_name(data),
        )

    def account_name(self, data: dict[str, Any]) -> str:
        """Who is connected, from a token response: Google's id_token email, Notion's owner email
        or workspace name. Empty when the response does not say (a refresh)."""
        if self.id == "google":
            claims = id_token_claims(data.get("id_token"))
            return str(claims.get("email") or "")
        owner = data.get("owner") or {}
        email = (((owner.get("user") or {}).get("person")) or {}).get("email")
        return str(email or data.get("workspace_name") or "")

    def allows_host(self, host: str) -> bool:
        """FR-4: may a tool using this connection send its token to `host`?"""
        host = host.lower().rstrip(".")
        for pattern in self.api_hosts:
            pattern = pattern.lower()
            if pattern.startswith("*."):
                if host.endswith(pattern[1:]) and host != pattern[2:]:
                    return True
            elif host == pattern:
                return True
        return False

    def allows_url(self, url: str) -> bool:
        """FR-4 for a whole URL: https to one of the API hosts. For a key connection (FR-11):
        exactly the saved base URL's scheme, host and port."""
        try:
            parts = urlsplit(url)
            if self.kind == "key":
                return bool(self.base_url) and origin(parts) == origin(
                    urlsplit(self.base_url or "")
                )
            return parts.scheme == "https" and self.allows_host(parts.hostname or "")
        except ValueError:  # an invalid port
            return False

    @property
    def base_host(self) -> str | None:
        """A key connection's saved host: its tools may reach it on a private address (FR-11)."""
        if self.kind != "key" or not self.base_url:
            return None
        return (urlsplit(self.base_url).hostname or "").lower() or None

    def route(self, url: str) -> str:
        """The URL to actually call for a connected tool's (host-checked) `url`.

        Unchanged in production. With an `api_base_url` override, scheme and host are replaced
        and path and query kept, so a template's real Google/Notion URL reaches the fake provider.
        Check `allows_url(url)` on the original URL first; never on the routed one.
        """
        if not self.api_base_url:
            return url
        parts = urlsplit(url)
        base = self.api_base_url.rstrip("/")
        return f"{base}{parts.path}" + (f"?{parts.query}" if parts.query else "")

    def auth_headers(self, access_token: str) -> dict[str, str]:
        """Headers the executor adds to a connected tool's request."""
        return {"Authorization": f"Bearer {access_token}", **self.extra_headers}


DEFAULT_PORTS = {"http": 80, "https": 443}


def origin(parts: SplitResult) -> tuple[str, str, int | None]:
    """(scheme, host, port) of a split URL, the scheme's default port filled in. Raises
    ValueError for an invalid port."""
    scheme = parts.scheme.lower()
    return scheme, (parts.hostname or "").lower(), parts.port or DEFAULT_PORTS.get(scheme)


def id_token_claims(token: object) -> dict[str, Any]:
    """The payload of a JWT, unverified. Only for an id_token received straight from the token
    endpoint over TLS (OpenID Connect Core 3.1.3.7), to read the account email."""
    if not isinstance(token, str) or token.count(".") != 2:
        return {}
    payload = token.split(".")[1]
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (ValueError, json.JSONDecodeError):
        return {}
    return claims if isinstance(claims, dict) else {}


def new_pkce() -> tuple[str, str]:
    """A PKCE (RFC 7636) verifier and its S256 challenge."""
    verifier = secrets.token_urlsafe(48)
    return verifier, pkce_challenge(verifier)


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def redirect_uri(settings: Settings | None = None) -> str:
    """The callback URL each workspace registers with its OAuth app (FR-1)."""
    s = settings or get_settings()
    if s.oauth_redirect_url:
        return s.oauth_redirect_url
    origin = s.allowed_origins[0].rstrip("/") if s.allowed_origins else "http://localhost:5173"
    return f"{origin}/api/v1/connections/callback"


OBSIDIAN_DOCS = "https://github.com/coddingtonbear/obsidian-local-rest-api"


def get_provider(
    provider_id: str, settings: Settings | None = None, *, base_url: str | None = None
) -> Provider:
    """The registry entry for `provider_id`, built from current settings. `base_url` is the
    workspace's saved Obsidian address (key connections only; None: not connected)."""
    s = settings or get_settings()
    if provider_id == "google":
        return Provider(
            id="google",
            title="Google",
            authorize_url=s.google_authorize_url,
            token_url=s.google_token_url,
            token_auth="form",
            pkce=True,
            scopes=(
                GOOGLE_SCOPE + "gmail.send",
                GOOGLE_SCOPE + "gmail.readonly",
                GOOGLE_SCOPE + "calendar.events",
                GOOGLE_SCOPE + "calendar.freebusy",
                "openid",
                "email",
            ),
            authorize_params={
                "access_type": "offline",
                "prompt": "consent",
                "include_granted_scopes": "true",
            },
            api_hosts=tuple(s.google_api_hosts),
            extra_headers={},
            docs_url="https://developers.google.com/identity/protocols/oauth2/web-server",
            userinfo_url=s.google_userinfo_url,
            api_base_url=s.google_api_base_url,
        )
    if provider_id == "notion":
        return Provider(
            id="notion",
            title="Notion",
            authorize_url=s.notion_authorize_url,
            token_url=s.notion_token_url,
            token_auth="basic_json",
            pkce=False,
            scopes=(),  # capabilities are chosen in the Notion integration's settings
            authorize_params={"owner": "user"},
            api_hosts=tuple(s.notion_api_hosts),
            extra_headers={"Notion-Version": s.notion_version},
            docs_url="https://developers.notion.com/docs/authorization",
            api_base_url=s.notion_api_base_url,
        )
    if provider_id == "obsidian":
        host = urlsplit(base_url).hostname if base_url else None
        return Provider(
            id="obsidian",
            title="Obsidian",
            authorize_url="",
            token_url="",
            token_auth="form",
            pkce=False,
            scopes=(),
            authorize_params={},
            api_hosts=(host,) if host else (),
            extra_headers={},
            docs_url=OBSIDIAN_DOCS,
            kind="key",
            base_url=base_url,
        )
    raise UnknownProvider(f"Unknown provider {provider_id!r}; use one of {CONNECTION_PROVIDERS}")


def providers(settings: Settings | None = None) -> dict[ConnectionProvider, Provider]:
    return {p: get_provider(p, settings) for p in CONNECTION_PROVIDERS}


async def post_token_request(client: httpx.AsyncClient, req: TokenRequest) -> httpx.Response:
    """Send a TokenRequest. Never log the request: it holds the client secret."""
    return await client.post(req.url, headers=req.headers, data=req.data, json=req.json)
