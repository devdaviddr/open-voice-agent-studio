"""Contracts for OAuth connections (spec/integrations T-1): the provider registry, the tables and
the fake provider other tests build on. The OAuth routes and the executor are tested elsewhere."""

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ovas_api.config import Settings
from ovas_api.connections.providers import (
    GOOGLE_SCOPE,
    TokenResponseError,
    UnknownProvider,
    get_provider,
    id_token_claims,
    new_pkce,
    pkce_challenge,
    providers,
    redirect_uri,
)
from ovas_api.crypto import decrypt, encrypt
from ovas_api.db import get_sessionmaker
from ovas_api.models import Connection, OAuthApp, OAuthState, User, Workspace

from .fake_provider import FakeProviderServer, _id_token

SETTINGS = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]


def test_registry_has_google_notion_and_obsidian():  # integrations AC-4
    assert set(providers(SETTINGS)) == {"google", "notion", "obsidian"}
    with pytest.raises(UnknownProvider):
        get_provider("dropbox", SETTINGS)


def test_google_defaults_match_the_plan():  # integrations AC-2 (plan §3)
    g = get_provider("google", SETTINGS)
    assert g.authorize_url == "https://accounts.google.com/o/oauth2/v2/auth"
    assert g.token_url == "https://oauth2.googleapis.com/token"
    assert g.pkce and g.token_auth == "form"
    assert {GOOGLE_SCOPE + s for s in ("gmail.send", "gmail.readonly")} <= set(g.scopes)
    assert {GOOGLE_SCOPE + "calendar.events", GOOGLE_SCOPE + "calendar.freebusy"} <= set(g.scopes)
    assert {"openid", "email"} <= set(g.scopes)
    assert g.extra_headers == {}
    assert g.api_base_url is None


def test_notion_defaults_match_the_plan():  # integrations AC-2 (plan §3)
    n = get_provider("notion", SETTINGS)
    assert n.authorize_url == "https://api.notion.com/v1/oauth/authorize"
    assert n.token_url == "https://api.notion.com/v1/oauth/token"
    assert not n.pkce and n.token_auth == "basic_json" and n.scopes == ()
    assert n.authorize_params == {"owner": "user"}


def test_host_lock_per_provider():  # integrations AC-4
    g = get_provider("google", SETTINGS)
    assert g.allows_host("www.googleapis.com")
    assert g.allows_host("gmail.googleapis.com")
    assert g.allows_host("GMAIL.googleapis.com.")
    assert not g.allows_host("googleapis.com")
    assert not g.allows_host("evilgoogleapis.com")
    assert not g.allows_host("www.googleapis.com.evil.example")
    assert not g.allows_host("api.notion.com")
    n = get_provider("notion", SETTINGS)
    assert n.allows_host("api.notion.com")
    assert not n.allows_host("x.api.notion.com")
    assert not n.allows_host("www.googleapis.com")
    assert g.allows_url("https://www.googleapis.com/calendar/v3/freeBusy")
    assert not g.allows_url("http://www.googleapis.com/calendar/v3/freeBusy")
    assert not g.allows_url("https://example.com/?u=www.googleapis.com")


def test_auth_headers_carry_notion_version():  # integrations AC-4
    assert get_provider("google", SETTINGS).auth_headers("tok") == {"Authorization": "Bearer tok"}
    assert get_provider("notion", SETTINGS).auth_headers("tok") == {
        "Authorization": "Bearer tok",
        "Notion-Version": "2022-06-28",
    }


def test_authorize_url_has_pkce_and_state():  # integrations AC-2
    g = get_provider("google", SETTINGS)
    verifier, challenge = new_pkce()
    assert challenge == pkce_challenge(verifier) and 43 <= len(verifier) <= 128
    url = g.authorize_redirect(
        client_id="cid", redirect_uri="http://s/cb", state="st", code_challenge=challenge
    )
    q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert url.startswith(g.authorize_url + "?")
    assert q["code_challenge"] == challenge and q["code_challenge_method"] == "S256"
    assert q["state"] == "st" and q["response_type"] == "code" and q["client_id"] == "cid"
    assert q["access_type"] == "offline" and q["prompt"] == "consent"
    assert q["scope"].split() == list(g.scopes)
    with pytest.raises(ValueError):
        g.authorize_redirect(client_id="c", redirect_uri="r", state="s", code_challenge=None)
    n = get_provider("notion", SETTINGS)
    nq = parse_qs(
        urlsplit(
            n.authorize_redirect(client_id="c", redirect_uri="r", state="s", code_challenge=None)
        ).query
    )
    assert nq["owner"] == ["user"] and "code_challenge" not in nq and "scope" not in nq


def test_token_requests_per_provider():  # integrations AC-2, AC-3
    g = get_provider("google", SETTINGS)
    req = g.code_exchange(
        client_id="cid", client_secret="cs", code="c", redirect_uri="r", code_verifier="v"
    )
    assert req.json is None and req.data is not None
    assert req.data["code_verifier"] == "v" and req.data["client_secret"] == "cs"
    assert req.data["grant_type"] == "authorization_code"
    with pytest.raises(ValueError):
        g.code_exchange(
            client_id="cid", client_secret="cs", code="c", redirect_uri="r", code_verifier=None
        )
    refresh = get_provider("notion", SETTINGS).refresh(
        client_id="cid", client_secret="cs", refresh_token="rt"
    )
    assert refresh.data is None and refresh.json == {
        "grant_type": "refresh_token",
        "refresh_token": "rt",
    }
    assert refresh.headers["Authorization"] == "Basic Y2lkOmNz"  # base64("cid:cs")


def test_account_names_from_token_responses():  # integrations AC-2
    g = get_provider("google", SETTINGS)
    tokens = g.parse_tokens(
        {
            "access_token": "a",
            "refresh_token": "r",
            "expires_in": "3599",
            "scope": "openid email",
            "id_token": _id_token("ana@clinic.example", "cid"),
        }
    )
    assert (tokens.account, tokens.expires_in, tokens.scopes) == (
        "ana@clinic.example",
        3599,
        ["openid", "email"],
    )
    assert g.parse_tokens({"access_token": "a"}).account == ""
    assert id_token_claims("not-a-jwt") == {} and id_token_claims("a.!!.c") == {}
    n = get_provider("notion", SETTINGS)
    person = {"owner": {"user": {"person": {"email": "bo@x.example"}}}, "workspace_name": "W"}
    assert n.parse_tokens({"access_token": "a", **person}).account == "bo@x.example"
    assert n.parse_tokens({"access_token": "a", "workspace_name": "W"}).account == "W"
    with pytest.raises(TokenResponseError, match="invalid_grant"):
        n.parse_tokens({"error": "invalid_grant"})


def test_settings_override_endpoints_and_route():  # integrations AC-4 (fake provider in tests)
    s = Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        google_token_url="http://127.0.0.1:9/token",
        google_api_base_url="http://127.0.0.1:9/",
        notion_version="2099-01-01",
        notion_api_hosts=["notion.internal"],
    )
    g = get_provider("google", s)
    assert g.token_url == "http://127.0.0.1:9/token"
    real = "https://www.googleapis.com/calendar/v3/calendars/primary/events?maxResults=5"
    assert g.allows_url(real)
    assert g.route(real) == "http://127.0.0.1:9/calendar/v3/calendars/primary/events?maxResults=5"
    assert get_provider("google", SETTINGS).route(real) == real
    n = get_provider("notion", s)
    assert n.extra_headers == {"Notion-Version": "2099-01-01"}
    assert n.allows_host("notion.internal") and not n.allows_host("api.notion.com")


def test_redirect_uri_from_settings():  # integrations AC-1
    assert redirect_uri(SETTINGS) == "http://localhost:5173/api/v1/connections/callback"
    s = Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        oauth_redirect_url="https://studio.example/api/v1/connections/callback",
    )
    assert redirect_uri(s) == "https://studio.example/api/v1/connections/callback"


async def test_fake_provider_google_code_and_refresh(
    fake_provider: FakeProviderServer,
):  # integrations AC-2, AC-3
    g = get_provider("google")
    verifier, challenge = new_pkce()
    url = g.authorize_redirect(
        client_id="cid", redirect_uri="http://studio/cb", state="st", code_challenge=challenge
    )
    async with httpx.AsyncClient() as http:
        res = await http.get(url)
        assert res.status_code == 302
        q = parse_qs(urlsplit(res.headers["location"]).query)
        assert q["state"] == ["st"]
        code = q["code"][0]

        bad = g.code_exchange(
            client_id="cid",
            client_secret="cs",
            code=code,
            redirect_uri="http://studio/cb",
            code_verifier="wrong",
        )
        res = await http.post(bad.url, headers=bad.headers, data=bad.data)
        assert res.status_code == 400  # PKCE checked; the code is now used up

        res = await http.get(url)
        code = parse_qs(urlsplit(res.headers["location"]).query)["code"][0]
        req = g.code_exchange(
            client_id="cid",
            client_secret="cs",
            code=code,
            redirect_uri="http://studio/cb",
            code_verifier=verifier,
        )
        res = await http.post(req.url, headers=req.headers, data=req.data)
        assert res.status_code == 200, res.text
        tokens = g.parse_tokens(res.json())
        assert tokens.account == fake_provider.state.email and tokens.refresh_token

        api = "https://www.googleapis.com/calendar/v3/freeBusy"
        assert g.allows_url(api)
        res = await http.post(g.route(api), headers=g.auth_headers(tokens.access_token), json={})
        assert res.status_code == 200
        assert fake_provider.state.requests[-1].path == "/calendar/v3/freeBusy"

        refresh = g.refresh(client_id="cid", client_secret="cs", refresh_token=tokens.refresh_token)
        res = await http.post(refresh.url, headers=refresh.headers, data=refresh.data)
        assert res.status_code == 200
        assert g.parse_tokens(res.json()).refresh_token is None  # Google keeps the old one

        fake_provider.state.fail_refresh = True
        res = await http.post(refresh.url, headers=refresh.headers, data=refresh.data)
        assert res.status_code == 400 and res.json()["error"] == "invalid_grant"


async def test_fake_provider_notion_needs_version(
    fake_provider: FakeProviderServer,
):  # integrations AC-4
    n = get_provider("notion")
    access, _ = fake_provider.state.issue("notion")
    page = "https://api.notion.com/v1/pages"
    async with httpx.AsyncClient() as http:
        res = await http.post(n.route(page), headers={"Authorization": f"Bearer {access}"})
        assert res.status_code == 400
        res = await http.post(n.route(page), headers=n.auth_headers(access), json={"parent": {}})
        assert res.status_code == 200
        res = await http.post(n.route(page), headers=n.auth_headers("stolen"), json={})
        assert res.status_code == 401
    assert fake_provider.state.requests[-2].headers["notion-version"] == "2022-06-28"


async def test_connection_tables_are_unique_per_workspace_provider(
    monkeypatch,
):  # integrations AC-1, AC-2
    from ovas_api.config import get_settings

    monkeypatch.setattr(get_settings(), "secret_key", "test-secret-key")
    async with get_sessionmaker()() as db:
        ws = Workspace(name="W")
        user = User(email="o@x.example", password_hash="x")
        db.add_all([ws, user])
        await db.flush()
        db.add(OAuthApp(workspace_id=ws.id, provider="google", client_id="cid",
                        client_secret_encrypted=encrypt("cs")))  # fmt: skip
        db.add(
            Connection(
                workspace_id=ws.id,
                provider="google",
                account="ana@clinic.example",
                scopes=["openid"],
                access_token_encrypted=encrypt("at"),
                refresh_token_encrypted=encrypt("rt"),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
        db.add(
            OAuthState(
                nonce="n1",
                workspace_id=ws.id,
                user_id=user.id,
                provider="google",
                verifier_encrypted=encrypt("v"),
                expires_at=datetime.now(UTC) + timedelta(minutes=10),
            )
        )
        await db.commit()
        conn = (await db.execute(select(Connection))).scalar_one()
        assert conn.status == "connected" and conn.last_used_at is None
        assert decrypt(conn.access_token_encrypted) == "at"
        app = (await db.execute(select(OAuthApp))).scalar_one()
        assert app.client_secret_encrypted and decrypt(app.client_secret_encrypted) == "cs"

        db.add(OAuthApp(workspace_id=ws.id, provider="google", client_id="other"))
        with pytest.raises(IntegrityError):
            await db.commit()
