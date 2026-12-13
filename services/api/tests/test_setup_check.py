"""Reference stack T-2 (#153): the setup check runs one canned voice turn, timed per stage."""

import httpx
import pytest

from ovas_api.config import get_settings
from ovas_api.routes import setup_check

KEY = "sk-very-secret-setup-key"
MODEL = "qwen-q2"


class Stack:
    """A fake Strata + Kokoro + Whisper behind one mock transport; records every request."""

    def __init__(
        self,
        models: list[str] | None = None,
        llm_status: int = 200,
        tts_down: bool = False,
        transcript: str = "Hello, this is a setup check.",
    ) -> None:
        self.models = [MODEL] if models is None else models
        self.llm_status = llm_status
        self.tts_down = tts_down
        self.transcript = transcript
        self.seen: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        url = str(request.url)
        if url.startswith(get_settings().tts_url):
            if self.tts_down:
                raise httpx.ConnectError("refused")
            return httpx.Response(200, content=b"RIFF" + b"0" * 2048)
        if url.startswith(get_settings().stt_url):
            return httpx.Response(200, json={"text": self.transcript, "language": "en"})
        if self.llm_status >= 400:
            return httpx.Response(self.llm_status, json={"error": "nope"})
        if url.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": m} for m in self.models]})
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "Hello! How can I help?"}}]}
        )


@pytest.fixture
async def stack(owner, monkeypatch):
    monkeypatch.setattr(get_settings(), "secret_key", "test-secret-key")
    res = await owner.put(
        "/v1/settings/llm",
        json={
            "base_url": "http://strata.test:8081/v1",
            "default_model": MODEL,
            "reasoning_effort": "none",
            "api_key": KEY,
        },
    )
    assert res.status_code == 200, res.text

    def install(fake: Stack) -> Stack:
        monkeypatch.setattr(
            setup_check,
            "http_client",
            lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)),
        )
        return fake

    return install


def by_id(body: dict) -> dict[str, dict]:
    return {s["id"]: s for s in body["stages"]}


async def test_a_working_stack_reports_every_stage_ok(owner, stack):  # reference-stack AC-1
    fake = stack(Stack())
    body = (await owner.post("/v1/settings/setup-check")).json()
    assert body["ok"] is True and body["model"] == MODEL and body["models"] == [MODEL]
    assert [s["id"] for s in body["stages"]] == ["llm", "speak", "listen", "reply", "speak_reply"]
    assert all(s["status"] == "ok" and s["ms"] is not None for s in body["stages"])
    assert body["total_ms"] >= 0
    chat = next(r for r in fake.seen if str(r.url).endswith("/chat/completions"))
    assert chat.headers["authorization"] == f"Bearer {KEY}"  # the key goes to the LLM only


async def test_a_wrong_key_is_refused_and_the_reply_is_skipped(
    owner, stack
):  # reference-stack AC-2
    stack(Stack(llm_status=401))
    body = (await owner.post("/v1/settings/setup-check")).json()
    stages = by_id(body)
    assert body["ok"] is False and body["model"] is None
    assert stages["llm"]["status"] == "failed"
    assert stages["llm"]["detail"] == "authentication refused"
    assert stages["reply"]["status"] == "skipped" and stages["speak_reply"]["status"] == "skipped"
    assert stages["speak"]["status"] == "ok" and stages["listen"]["status"] == "ok"


async def test_a_model_the_endpoint_does_not_serve_is_named(owner, stack):  # reference-stack FR-2
    stack(Stack(models=["other-model"]))
    body = (await owner.post("/v1/settings/setup-check")).json()
    assert by_id(body)["llm"]["detail"] == f"model not served: {MODEL}"
    assert body["models"] == ["other-model"] and by_id(body)["reply"]["status"] == "skipped"


async def test_a_down_speech_service_skips_what_needs_it(owner, stack):  # reference-stack FR-2
    stack(Stack(tts_down=True))
    stages = by_id((await owner.post("/v1/settings/setup-check")).json())
    assert stages["llm"]["status"] == "ok"
    assert stages["speak"]["detail"] == "the text-to-speech service is unreachable"
    assert stages["listen"]["status"] == "skipped" and stages["reply"]["status"] == "skipped"


async def test_an_unheard_line_stops_the_turn(owner, stack):  # reference-stack FR-2
    stack(Stack(transcript=""))
    stages = by_id((await owner.post("/v1/settings/setup-check")).json())
    assert stages["listen"]["status"] == "failed" and stages["reply"]["status"] == "skipped"


async def test_the_key_appears_in_no_response_or_log(owner, stack, caplog):  # reference-stack NFR-1
    stack(Stack(llm_status=401))
    caplog.set_level("DEBUG")
    res = await owner.post("/v1/settings/setup-check")
    assert KEY not in res.text and KEY not in caplog.text
    ok = stack(Stack())
    res = await owner.post("/v1/settings/setup-check")
    assert KEY not in res.text and KEY not in caplog.text and ok.seen


async def test_only_the_owner_can_run_it(owner, make_client, signup):  # reference-stack NFR-1
    async with make_client() as member:
        await signup(member, "member@example.com")
        assert (await member.post("/v1/settings/setup-check")).status_code in (401, 403)
