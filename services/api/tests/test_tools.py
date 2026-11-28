import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ovas_api.config import get_settings
from ovas_api.db import get_sessionmaker
from ovas_api.models import Tool, Workspace

SECRET = "sk-live-very-secret-123"


class Recorder(BaseHTTPRequestHandler):
    seen: list[dict] = []

    def _handle(self):
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length).decode() if length else ""
        Recorder.seen.append(
            {"method": self.command, "path": self.path, "headers": dict(self.headers), "body": body}
        )
        if self.path.startswith("/slow"):
            time.sleep(1.5)
        if self.path.startswith("/big"):
            payload = b"x" * (2 * 1024 * 1024)
            ctype = "text/plain"
        elif self.path.startswith("/echo-secret"):
            payload = json.dumps({"leaked": self.headers.get("authorization")}).encode()
            ctype = "application/json"
        else:
            payload = json.dumps(
                {"slots": [{"start": "2026-12-01T14:00"}], "path": self.path}
            ).encode()
            ctype = "application/json"
        self.send_response(201 if self.command == "POST" else 200)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = do_POST = _handle

    def log_message(self, *args):
        pass


class QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass  # the client hanging up mid-response (1 MB cap) is expected


@pytest.fixture
def server(monkeypatch):
    Recorder.seen = []
    httpd = QuietServer(("127.0.0.1", 0), Recorder)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setattr(get_settings(), "tool_allowed_hosts", ["127.0.0.1"])
    monkeypatch.setattr(get_settings(), "secret_key", "test-secret-key")
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


PARAMS = {
    "type": "object",
    "properties": {"email": {"type": "string"}, "count": {"type": "integer"}},
    "required": ["email"],
}


def definition(url: str, **kw) -> dict:
    return {
        "name": kw.pop("name", "find_slots"),
        "description": "Find free slots",
        "parameters": kw.pop("parameters", PARAMS),
        "url": url,
        **kw,
    }


async def make_tool(c, url: str, **kw) -> dict:
    res = await c.post("/v1/tools", json={"definition": definition(url, **kw)})
    assert res.status_code == 201, res.text
    return res.json()


# ---- secrets (FR-1) ----


async def test_secret_values_are_write_only(owner, monkeypatch, caplog):  # tools AC-1
    monkeypatch.setattr(get_settings(), "secret_key", "test-secret-key")
    caplog.set_level(logging.DEBUG)
    res = await owner.post("/v1/secrets", json={"name": "CRM_KEY", "value": SECRET})
    assert res.status_code == 201 and SECRET not in res.text
    listed = await owner.get("/v1/secrets")
    assert [s["name"] for s in listed.json()] == ["CRM_KEY"] and SECRET not in listed.text
    dup = await owner.post("/v1/secrets", json={"name": "CRM_KEY", "value": "x"})
    assert dup.status_code == 409
    replaced = await owner.put("/v1/secrets/CRM_KEY", json={"value": "new-value"})
    assert replaced.status_code == 200 and "new-value" not in replaced.text
    assert (
        await owner.post("/v1/secrets", json={"name": "bad name", "value": "x"})
    ).status_code == 422
    assert (await owner.delete("/v1/secrets/CRM_KEY")).status_code == 204
    assert (await owner.get("/v1/secrets")).json() == []
    assert SECRET not in caplog.text


async def test_members_cannot_write_secrets(owner, make_client, signup, monkeypatch):
    monkeypatch.setattr(get_settings(), "secret_key", "test-secret-key")
    async with make_client() as member:
        await signup(member, "member@example.com")
        res = await member.post("/v1/secrets", json={"name": "X", "value": "y"})
        assert res.status_code == 403
        assert (await member.get("/v1/secrets")).status_code == 200


# ---- library (FR-2) ----


async def test_tool_crud_names_and_copies(owner):  # tools AC-2
    tool = await make_tool(owner, "https://api.example.com/slots?email={{email}}")
    assert tool["definition"]["parameters"] == PARAMS and tool["missing_secrets"] == []
    clash = await owner.post("/v1/tools", json={"definition": definition("https://x.test")})
    assert clash.status_code == 409
    bad = await owner.post(
        "/v1/tools", json={"definition": definition("https://x.test", name="Bad Name")}
    )
    assert bad.status_code == 422

    copy = (await owner.post(f"/v1/tools/{tool['id']}/duplicate")).json()
    assert copy["definition"]["name"] == "find_slots_copy"
    again = (await owner.post(f"/v1/tools/{tool['id']}/duplicate")).json()
    assert again["definition"]["name"] == "find_slots_copy2"

    changed = definition("https://api.example.com/v2", name="find_slots", timeout_ms=3000)
    res = await owner.patch(f"/v1/tools/{tool['id']}", json={"definition": changed})
    assert res.json()["definition"]["timeout_ms"] == 3000
    sample = {"status": 200, "body": {"slots": []}}
    assert (await owner.patch(f"/v1/tools/{tool['id']}", json={"sample": sample})).json()[
        "sample"
    ] == sample
    assert (await owner.patch(f"/v1/tools/{tool['id']}", json={"clear_sample": True})).json()[
        "sample"
    ] is None
    assert (await owner.delete(f"/v1/tools/{copy['id']}")).status_code == 204
    names = sorted(t["definition"]["name"] for t in (await owner.get("/v1/tools")).json())
    assert names == ["find_slots", "find_slots_copy2"]


async def test_missing_secrets_are_listed(owner, monkeypatch):
    monkeypatch.setattr(get_settings(), "secret_key", "test-secret-key")
    tool = await make_tool(
        owner, "https://x.test", headers={"Authorization": "Bearer {{secrets.CRM_KEY}}"}
    )
    assert tool["missing_secrets"] == ["CRM_KEY"]
    await owner.post("/v1/secrets", json={"name": "CRM_KEY", "value": SECRET})
    assert (await owner.get(f"/v1/tools/{tool['id']}")).json()["missing_secrets"] == []


async def test_tools_are_workspace_scoped(owner):  # ADR-0002
    async with get_sessionmaker()() as db:
        other = Workspace(name="Other")
        db.add(other)
        await db.flush()
        foreign = Tool(
            workspace_id=other.id,
            name="theirs",
            definition=definition("https://x.test", name="theirs"),
        )
        db.add(foreign)
        await db.commit()
        fid = foreign.id
    assert (await owner.get(f"/v1/tools/{fid}")).status_code == 404
    assert (
        await owner.post(f"/v1/tools/{fid}/try", json={"arguments": {"email": "a"}})
    ).status_code == 404
    assert (await owner.get("/v1/tools")).json() == []
    # Same name in another workspace is fine.
    await make_tool(owner, "https://x.test", name="theirs")


# ---- try it (FR-3) ----


async def test_try_resolves_secrets_and_masks_them(owner, server):  # tools AC-1, AC-3
    await owner.post("/v1/secrets", json={"name": "CRM_KEY", "value": SECRET})
    tool = await make_tool(
        owner,
        server + "/slots?email={{email}}&who={{caller.name}}",
        method="POST",
        headers={"Authorization": "Bearer {{secrets.CRM_KEY}}"},
        body='{"email": "{{email}}", "count": {{count}}, "note": "for {{email}}"}',
    )
    res = await owner.post(
        f"/v1/tools/{tool['id']}/try",
        json={
            "arguments": {"email": 'a+b@x.com "q"', "count": 3},
            "variables": {"caller": {"name": "Ana"}},
        },
    )
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["ok"] is True and out["status"] == 201 and out["latency_ms"] >= 0
    assert out["body"]["slots"][0]["start"] == "2026-12-01T14:00"
    seen = Recorder.seen[0]
    assert seen["headers"]["Authorization"] == f"Bearer {SECRET}"
    assert seen["path"] == "/slots?email=a%2Bb%40x.com%20%22q%22&who=Ana"
    assert json.loads(seen["body"]) == {
        "email": 'a+b@x.com "q"',
        "count": 3,
        "note": 'for a+b@x.com "q"',
    }
    assert out["request"]["headers"]["Authorization"] == "Bearer [secret:CRM_KEY]"
    assert SECRET not in res.text


async def test_secret_echoed_by_the_service_is_masked(owner, server):  # tools AC-1
    await owner.post("/v1/secrets", json={"name": "CRM_KEY", "value": SECRET})
    tool = await make_tool(
        owner, server + "/echo-secret", headers={"Authorization": "{{secrets.CRM_KEY}}"}
    )
    res = await owner.post(f"/v1/tools/{tool['id']}/try", json={"arguments": {"email": "a"}})
    assert SECRET not in res.text and res.json()["body"] == {"leaked": "[secret:CRM_KEY]"}


async def test_try_rejects_bad_arguments_and_missing_secrets(owner, server):
    tool = await make_tool(owner, server + "/x", headers={"X": "{{secrets.NOPE}}"})
    bad = await owner.post(f"/v1/tools/{tool['id']}/try", json={"arguments": {"count": "two"}})
    assert bad.status_code == 422 and "email" in bad.json()["detail"]
    missing = await owner.post(f"/v1/tools/{tool['id']}/try", json={"arguments": {"email": "a"}})
    assert missing.status_code == 422 and "NOPE" in missing.json()["detail"]
    assert Recorder.seen == []


# ---- safety (FR-14) ----


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:9/x",
        "http://10.0.0.1/x",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/x",
        "http://100.64.0.1/x",
    ],
)
async def test_private_addresses_are_refused(owner, monkeypatch, url):  # tools AC-13
    monkeypatch.setattr(get_settings(), "tool_allowed_hosts", [])
    tool = await make_tool(owner, url)
    out = (
        await owner.post(f"/v1/tools/{tool['id']}/try", json={"arguments": {"email": "a"}})
    ).json()
    assert out["ok"] is False and out["status"] == "blocked"
    assert "OVAS_TOOL_ALLOWED_HOSTS" in out["error"]


async def test_non_http_schemes_are_refused(owner):  # tools AC-13
    tool = await make_tool(owner, "file:///etc/passwd")
    out = (
        await owner.post(f"/v1/tools/{tool['id']}/try", json={"arguments": {"email": "a"}})
    ).json()
    assert out["status"] == "blocked" and "http" in out["error"]


async def test_allowlist_by_range_lets_a_private_host_through(
    owner, server, monkeypatch
):  # tools AC-13
    monkeypatch.setattr(get_settings(), "tool_allowed_hosts", ["127.0.0.0/8"])
    tool = await make_tool(owner, server + "/ok")
    out = (
        await owner.post(f"/v1/tools/{tool['id']}/try", json={"arguments": {"email": "a"}})
    ).json()
    assert out["ok"] is True


async def test_large_responses_are_cut_at_1_mb(owner, server):  # tools AC-13
    tool = await make_tool(owner, server + "/big")
    out = (
        await owner.post(f"/v1/tools/{tool['id']}/try", json={"arguments": {"email": "a"}})
    ).json()
    assert out["truncated"] is True and len(out["body"]) <= 1024 * 1024


async def test_timeouts_are_reported(owner, server):  # tools AC-8 (executor side)
    tool = await make_tool(owner, server + "/slow", timeout_ms=1000)
    out = (
        await owner.post(f"/v1/tools/{tool['id']}/try", json={"arguments": {"email": "a"}})
    ).json()
    assert out["ok"] is False and out["status"] == "timeout"


async def test_form_bodies_and_secrets_in_urls(owner, server):  # tools DD-6 (Twilio, Slack)
    await owner.post("/v1/secrets", json={"name": "HOOK_PATH", "value": "T00/B00/xyz"})
    tool = await make_tool(
        owner,
        server + "/services/{{secrets.HOOK_PATH}}?to={{email}}",
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        body="To={{email}}&Body={{note}}",
        parameters={
            "type": "object",
            "properties": {"email": {"type": "string"}, "note": {"type": "string"}},
            "required": ["email"],
        },
    )
    out = (
        await owner.post(
            f"/v1/tools/{tool['id']}/try",
            json={"arguments": {"email": "+61 400 000", "note": "a&b=c"}},
        )
    ).json()
    assert out["ok"] is True
    seen = Recorder.seen[0]
    assert seen["path"] == "/services/T00/B00/xyz?to=%2B61%20400%20000"
    assert seen["body"] == "To=%2B61%20400%20000&Body=a%26b%3Dc"
    assert "T00/B00/xyz" not in str(out["request"])
