from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from ovas_core.templates import receptionist
from ovas_core.testing import FakeLlm
from ovas_core.tokens import sign_session
from ovas_runtime import main
from ovas_runtime.config import get_settings


class FakeApi:
    stored: list[dict[str, Any]] = []
    ended: dict[str, Any] | None = None

    async def session(self, session_id: str) -> dict[str, Any]:
        return {
            "spec": receptionist().model_dump(mode="json"),
            "variables": {},
            "ended": False,
            "llm": {"base_url": "x", "model": "m", "api_key": None, "reasoning_effort": None},
        }

    async def events(self, session_id: str, events: list[dict[str, Any]]) -> None:
        FakeApi.stored += events

    async def end(self, session_id: str, body: dict[str, Any]) -> None:
        FakeApi.ended = body

    async def aclose(self) -> None:
        pass


@pytest.fixture
def client(monkeypatch):
    FakeApi.stored, FakeApi.ended = [], None
    monkeypatch.setattr(main, "ApiClient", FakeApi)
    llm = FakeLlm(replies=["Happy to help with prices."], choices=[2])
    monkeypatch.setattr(main, "make_llm", lambda _: llm)
    return TestClient(main.app)


def test_turn_streams_tokens_and_events(client):  # MVP AC-16
    token = sign_session("s1", get_settings().internal_key)
    with client.websocket_connect(f"/v1/sessions/s1/stream?token={token}") as ws:
        first = []
        while not first or first[-1]["type"] != "assistant_message":
            first.append(ws.receive_json())
        assert first[-1]["text"].startswith("Hi, Bright Smile Dental")
        ws.send_json({"type": "user_message", "text": "How much is a cleaning?"})
        events = []
        while not events or events[-1]["type"] != "assistant_message":
            events.append(ws.receive_json())
        kinds = [e["type"] for e in events]
        assert kinds.index("user_message") < kinds.index("token")
        assert "edge" in kinds and "node_enter" in kinds and "token" in kinds
        assert events[-1]["text"] == "Happy to help with prices."
        ws.send_json({"type": "end"})
    stored = [e["type"] for e in FakeApi.stored]
    assert "token" not in stored and "assistant_message" in stored and "edge" in stored
    assert FakeApi.ended and FakeApi.ended["outcome"] == "ended_by_user"


def test_bad_token_rejected(client):
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/v1/sessions/s1/stream?token=nope") as ws,
    ):
        ws.receive_json()


class KnowledgeApi(FakeApi):
    searches: list[tuple[str, list[str] | None, int]] = []

    async def session(self, session_id: str) -> dict[str, Any]:
        data = await super().session(session_id)
        data["spec"]["knowledge"] = [{"source_id": "src-1"}]
        return data

    async def search_knowledge(self, session_id, query, source_ids, k):
        KnowledgeApi.searches.append((query, source_ids, k))
        return [{"source": "handbook.md", "text": "A cleaning costs 145 dollars.", "score": 0.9}]


def test_attached_knowledge_is_searched(monkeypatch):  # MVP AC-14
    KnowledgeApi.searches = []
    monkeypatch.setattr(main, "ApiClient", KnowledgeApi)
    llm = FakeLlm(replies=["A cleaning costs 145 dollars."], choices=[2])
    monkeypatch.setattr(main, "make_llm", lambda _: llm)
    token = sign_session("s1", get_settings().internal_key)
    with TestClient(main.app).websocket_connect(f"/v1/sessions/s1/stream?token={token}") as ws:
        while ws.receive_json()["type"] != "assistant_message":
            pass
        ws.send_json({"type": "user_message", "text": "How much is a cleaning?"})
        events = []
        while not events or events[-1]["type"] != "assistant_message":
            events.append(ws.receive_json())
        ws.send_json({"type": "end"})
    assert KnowledgeApi.searches and KnowledgeApi.searches[0][0] == "How much is a cleaning?"
    knowledge = next(e for e in events if e["type"] == "knowledge")
    assert knowledge["results"][0]["source"] == "handbook.md"
    system = llm.stream_calls[-1]["messages"][0]["content"]
    assert "145 dollars" in system  # auto top-k injected into the prompt


def test_agent_without_knowledge_never_searches(client, monkeypatch):
    called = []
    monkeypatch.setattr(FakeApi, "search_knowledge", lambda *a: called.append(a), raising=False)
    token = sign_session("s1", get_settings().internal_key)
    with client.websocket_connect(f"/v1/sessions/s1/stream?token={token}") as ws:
        while ws.receive_json()["type"] != "assistant_message":
            pass
        ws.send_json({"type": "user_message", "text": "How much is a cleaning?"})
        while ws.receive_json()["type"] != "assistant_message":
            pass
        ws.send_json({"type": "end"})
    assert called == []


class MemoryApi(FakeApi):
    recalls: list[tuple[str, int]] = []
    end_user: str | None = "ana"

    async def session(self, session_id: str) -> dict[str, Any]:
        data = await super().session(session_id)
        data["spec"]["memory"] = {"enabled": True}
        data["end_user_id"] = MemoryApi.end_user
        return data

    async def recall_memory(self, session_id, query, k):
        MemoryApi.recalls.append((query, k))
        return ["Their dog is called Rex."]


def first_reply(monkeypatch) -> FakeLlm:
    llm = FakeLlm(replies=["Hello again."], choices=[2])
    monkeypatch.setattr(main, "make_llm", lambda _: llm)
    token = sign_session("s1", get_settings().internal_key)
    with TestClient(main.app).websocket_connect(f"/v1/sessions/s1/stream?token={token}") as ws:
        while ws.receive_json()["type"] != "assistant_message":
            pass
        ws.send_json({"type": "user_message", "text": "Hi"})
        while ws.receive_json()["type"] != "assistant_message":
            pass
        ws.send_json({"type": "end"})
    return llm


def test_returning_caller_is_recalled(monkeypatch):  # MVP AC-15
    MemoryApi.recalls, MemoryApi.end_user = [], "ana"
    monkeypatch.setattr(main, "ApiClient", MemoryApi)
    llm = first_reply(monkeypatch)
    assert MemoryApi.recalls[0] == ("", 5)
    assert "Their dog is called Rex." in llm.stream_calls[-1]["messages"][0]["content"]


def test_anonymous_caller_is_not_recalled(monkeypatch):
    MemoryApi.recalls, MemoryApi.end_user = [], None
    monkeypatch.setattr(main, "ApiClient", MemoryApi)
    first_reply(monkeypatch)
    assert MemoryApi.recalls == []


TOOL = {
    "name": "find_slots",
    "description": "Find free slots",
    "parameters": {
        "type": "object",
        "properties": {"day": {"type": "string"}},
        "required": ["day"],
    },
    "url": "https://cal.example.com/slots",
    "wait_message": "Let me check.",
}


class ToolApi(FakeApi):
    calls: list[tuple] = []

    async def session(self, session_id: str) -> dict[str, Any]:
        data = await super().session(session_id)
        data["spec"]["tools"].append({"kind": "workspace", "tool_id": "t1"})
        data["tools"] = {"t1": TOOL}
        return data

    async def call_tool(self, session_id, tool_id, arguments, node_id, variables):
        ToolApi.calls.append((tool_id, arguments, node_id))
        return {
            "ok": True,
            "status": 200,
            "latency_ms": 5,
            "body": {"slots": ["14:00"]},
            "mock": False,
        }


def test_attached_tools_are_called_through_the_api(monkeypatch):  # tools AC-5, AC-12
    from ovas_core.engine import ToolCall

    ToolApi.calls, FakeApi.stored = [], []
    monkeypatch.setattr(main, "ApiClient", ToolApi)
    llm = FakeLlm(
        replies=[ToolCall(id="c1", name="find_slots", arguments={"day": "tue"}), "2pm is free."],
        choices=[2],
    )
    monkeypatch.setattr(main, "make_llm", lambda _: llm)
    token = sign_session("s1", get_settings().internal_key)
    with TestClient(main.app).websocket_connect(f"/v1/sessions/s1/stream?token={token}") as ws:
        while ws.receive_json()["type"] != "assistant_message":
            pass
        ws.send_json({"type": "user_message", "text": "Anything Tuesday?"})
        events = []
        while not events or events[-1].get("text") != "2pm is free.":
            events.append(ws.receive_json())
        ws.send_json({"type": "end"})
    assert ToolApi.calls[0][:2] == ("t1", {"day": "tue"})
    kinds = [e["type"] for e in events]
    assert "tool_call" in kinds and "tool_result" in kinds
    assert next(e for e in events if e["type"] == "tool_result")["result"] == {"slots": ["14:00"]}
    stored = [e["type"] for e in FakeApi.stored]
    assert "tool_call" in stored and "tool_result" in stored


def test_eval_run_plays_scripted_turns_and_closes_the_session(client):  # evals FR-7, AC-3
    key = {"x-internal-key": get_settings().internal_key}
    assert client.post("/v1/eval/sessions/s1/run", json={"turns": ["hi"]}).status_code == 403
    res = client.post(
        "/v1/eval/sessions/s1/run", json={"turns": ["What are your prices?"]}, headers=key
    )
    assert res.status_code == 200 and res.json()["error"] is None
    kinds = [e["type"] for e in FakeApi.stored]
    assert "user_message" in kinds and "assistant_message" in kinds
    assert FakeApi.ended is not None  # the session is closed with its outcome and variables


def test_eval_run_reports_a_provider_outage_as_an_error(monkeypatch, client):  # evals FR-9, AC-5
    from ovas_core.engine import LlmError

    llm = FakeLlm(
        replies=["Happy to help."],
        fail=lambda props: LlmError("connection") if "choice" in props else None,
    )
    monkeypatch.setattr(main, "make_llm", lambda _: llm)
    key = {"x-internal-key": get_settings().internal_key}
    res = client.post(
        "/v1/eval/sessions/s1/run", json={"turns": ["What are your prices?"]}, headers=key
    )
    assert res.status_code == 200 and "connection" in (res.json()["error"] or "")
    assert FakeApi.ended is not None  # the session is still closed


def _persona_llm(lines: list[tuple[str, bool]], verdict: bool = False) -> FakeLlm:
    queue = list(lines)

    def extract(props):
        if "say" in props:
            say, done = queue.pop(0)
            return {"say": say, "done": done}
        if "passed" in props:
            return {"passed": verdict, "reasoning": "Looked at the transcript."}
        return {k: None for k in props}

    return FakeLlm(replies=["Sure.", "Done."], choices=[2], extract=extract)


def test_eval_run_plays_a_persona_until_it_is_done_and_judges(monkeypatch, client):
    # evals FR-2, FR-5, AC-4
    llm = _persona_llm([("Hi, I want a cleaning.", False), ("Thanks, bye.", True)])
    monkeypatch.setattr(main, "make_llm", lambda _: llm)
    key = {"x-internal-key": get_settings().internal_key}
    body = {
        "persona": {"goal": "book a cleaning", "description": "polite", "max_turns": 5},
        "judge": [{"check_index": 2, "text": "The agent was polite"}],
    }
    res = client.post("/v1/eval/sessions/s1/run", json=body, headers=key)
    data = res.json()
    assert res.status_code == 200 and data["error"] is None
    said = [e["payload"]["text"] for e in FakeApi.stored if e["type"] == "user_message"]
    assert said == ["Hi, I want a cleaning.", "Thanks, bye."]  # stopped when the caller was done
    assert data["judged"] == [
        {"check_index": 2, "passed": False, "reasoning": "Looked at the transcript."}
    ]
    assert FakeApi.ended is not None


def test_eval_run_persona_stops_at_max_turns(monkeypatch, client):  # evals FR-2
    llm = _persona_llm([("one", False), ("two", False), ("three", False)])
    monkeypatch.setattr(main, "make_llm", lambda _: llm)
    key = {"x-internal-key": get_settings().internal_key}
    body = {"persona": {"goal": "chat", "max_turns": 2}}
    res = client.post("/v1/eval/sessions/s1/run", json=body, headers=key)
    assert res.json()["judged"] == []
    said = [e["payload"]["text"] for e in FakeApi.stored if e["type"] == "user_message"]
    assert said == ["one", "two"]


def test_a_failing_judge_is_reported_not_raised(monkeypatch, client):  # evals FR-5
    from ovas_core.engine import LlmError

    llm = FakeLlm(
        replies=["Sure."],
        choices=[2],
        fail=lambda props: LlmError("http") if "passed" in props else None,
    )
    monkeypatch.setattr(main, "make_llm", lambda _: llm)
    key = {"x-internal-key": get_settings().internal_key}
    body = {"turns": ["hello"], "judge": [{"check_index": 0, "text": "Polite"}]}
    data = client.post("/v1/eval/sessions/s1/run", json=body, headers=key).json()
    assert data["error"] is None
    assert data["judged"][0]["passed"] is None and "could not run" in data["judged"][0]["reasoning"]
