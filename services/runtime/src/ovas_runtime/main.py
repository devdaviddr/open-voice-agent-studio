"""Runtime: hosts live agent sessions. Text over WebSocket in the MVP; voice arrives in M2."""

import asyncio
import contextlib
import hmac
import json
import logging
import time
from typing import Any

from fastapi import FastAPI, Header, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from ovas_core.engine import TextSession
from ovas_core.evals import judge, next_caller_line, transcript
from ovas_core.spec import AgentSpec
from ovas_core.tokens import verify_session
from ovas_core.tools import WebhookTool
from ovas_runtime import __version__, eval_voice
from ovas_runtime.api_client import ApiClient
from ovas_runtime.assistant import run_turn
from ovas_runtime.config import get_settings
from ovas_runtime.llm import OpenAICompatibleLlm
from ovas_runtime.pipeline.session import VoiceSessionManager

log = logging.getLogger("ovas.runtime")
app = FastAPI(title="Open Voice Agent Studio runtime", version=__version__)

# Live WebRTC voice sessions (T-2); keyed by pipecat pc_id after the offer.
voice = VoiceSessionManager()

# Streamed tokens go to the browser but are not stored; the full message is.
NOT_STORED = {"token"}
PROVIDER_FAILURES = {"http", "connection", "timeout"}  # LlmError.failure values: provider is down


def make_llm(llm: dict[str, Any]) -> OpenAICompatibleLlm:
    return OpenAICompatibleLlm(
        base_url=llm["base_url"],
        default_model=llm["model"],
        api_key=llm.get("api_key"),
        reasoning_effort=llm.get("reasoning_effort"),
    )


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "version": __version__}


@app.post("/v1/voice/sessions/{session_id}/offer")
async def voice_offer(session_id: str, body: dict[str, Any]) -> JSONResponse:
    """WebRTC signaling entry (T-2): SDP offer in, answer + pc_id out.

    Same signed session token as the text WebSocket; the API proxies this so the
    browser only ever talks to origin (DD-3).
    """
    if verify_session(body.get("token", ""), get_settings().internal_key) != session_id:
        return JSONResponse({"error": "Invalid or expired session token"}, status_code=401)
    api = ApiClient()
    try:
        data = await api.session(session_id)
    except Exception:
        await api.aclose()
        return JSONResponse({"error": "Session not found"}, status_code=404)
    if data["ended"]:
        await api.aclose()
        return JSONResponse({"error": "Session already ended"}, status_code=409)
    try:
        # On success the voice session owns the ApiClient: events, tools and the
        # final end call flow over the whole call (T-4).
        answer = await voice.handle_offer(
            session_id, data, body.get("sdp", ""), body.get("type", "offer"), api=api
        )
    except Exception as e:  # bad SDP, provider down: fail the call, not the process
        log.exception("voice offer failed for %s", session_id)
        return JSONResponse({"error": type(e).__name__}, status_code=400)
    return JSONResponse(answer)


@app.patch("/v1/voice/ice")
async def voice_ice(body: dict[str, Any]) -> JSONResponse:
    ok = await voice.handle_ice(body.get("pc_id", ""), body.get("candidates", []))
    if not ok:
        return JSONResponse({"error": "Unknown pc_id"}, status_code=404)
    return JSONResponse({"ok": True})


def build_session(api: ApiClient, session_id: str, data: dict[str, Any], emit: Any) -> TextSession:
    """The engine session for one stored session: the same setup for the console and for evals."""
    spec = AgentSpec.model_validate(data["spec"])

    async def search_knowledge(
        query: str, source_ids: list[str] | None, k: int
    ) -> list[dict[str, Any]]:
        try:
            return await api.search_knowledge(session_id, query, source_ids, k)
        except Exception:  # a failed lookup should not end the conversation
            log.exception("knowledge search failed in %s", session_id)
            return []

    async def recall_memory(query: str, k: int) -> list[str]:
        try:
            return await api.recall_memory(session_id, query, k)
        except Exception:  # a failed recall should not end the conversation
            log.exception("memory recall failed in %s", session_id)
            return []

    async def call_tool(tool_id: str, arguments: dict[str, Any], node_id: str) -> dict[str, Any]:
        try:
            return await api.call_tool(session_id, tool_id, arguments, node_id, session.variables)
        except Exception as e:  # the API is unreachable: the agent apologises instead
            log.exception("tool call failed in %s", session_id)
            return {"ok": False, "status": "error", "latency_ms": 0, "error": type(e).__name__}

    tools = {i: WebhookTool.model_validate(d) for i, d in (data.get("tools") or {}).items()}

    session = TextSession(
        spec=spec,
        tools=tools,
        call_tool=call_tool if tools else None,
        # MVP FR-16: memory needs it switched on and a known end user.
        recall_memory=recall_memory if spec.memory.enabled and data.get("end_user_id") else None,
        # MVP FR-15: only agents with attached sources get the tool and auto top-k.
        search_knowledge=search_knowledge if spec.knowledge else None,
        llm=make_llm(data["llm"]),
        emit=emit,
        default_model=data["llm"]["model"],
        variables=dict(data["variables"]),
    )
    return session


@app.websocket("/v1/sessions/{session_id}/stream")
async def stream(ws: WebSocket, session_id: str, token: str = "") -> None:
    if verify_session(token, get_settings().internal_key) != session_id:
        await ws.close(code=4401, reason="Invalid or expired session token")
        return
    api = ApiClient()
    try:
        data = await api.session(session_id)
    except Exception:
        await api.aclose()
        await ws.close(code=4404, reason="Session not found")
        return
    if data["ended"]:
        await api.aclose()
        await ws.close(code=4409, reason="Session already ended")
        return
    await ws.accept()

    stored: list[dict[str, Any]] = []
    lock = asyncio.Lock()

    async def emit(kind: str, payload: dict[str, Any]) -> None:
        await ws.send_text(json.dumps({"type": kind, **payload}, default=str))
        if kind not in NOT_STORED:
            async with lock:
                stored.append({"type": kind, "payload": payload})

    async def flush() -> None:
        async with lock:
            batch, stored[:] = list(stored), []
        try:
            await api.events(session_id, batch)
        except Exception:  # keep the conversation going; the events are logged instead
            log.exception("could not store %d events for %s", len(batch), session_id)

    session = build_session(api, session_id, data, emit)
    try:
        await session.start()
        await flush()
        while not session.ended:
            message = json.loads(await ws.receive_text())
            if message.get("type") == "user_message" and str(message.get("text", "")).strip():
                await emit("user_message", {"text": message["text"]})
                try:
                    await session.user_message(str(message["text"]))
                except Exception as e:  # model or network failure: tell the user, keep the session
                    log.exception("turn failed in %s", session_id)
                    await emit(
                        "error", {"message": f"The agent could not reply: {type(e).__name__}"}
                    )
                await flush()
            elif message.get("type") == "end":
                await session.end("ended_by_user")
    except WebSocketDisconnect:
        await session.end("disconnected")
    finally:
        await flush()
        try:
            await api.end(
                session_id,
                {
                    "outcome": session.outcome,
                    "variables": session.variables,
                    "usage": session.usage,
                },
            )
        except Exception:
            log.exception("could not close session %s", session_id)
        await api.aclose()
        with contextlib.suppress(RuntimeError):  # already closed by the client
            await ws.close()


def _provider_error(stored: list[dict[str, Any]]) -> str | None:
    """The first provider outage in the stored events, as an errored-repeat message (FR-9)."""
    for event in stored:
        payload = event["payload"]
        if event["type"] == "error" and payload.get("failure") in PROVIDER_FAILURES:
            return str(payload.get("message") or payload["failure"])
    return None


async def _play_persona(
    session: TextSession,
    data: dict[str, Any],
    persona: dict[str, Any],
    stored: list[dict[str, Any]],
    emit: Any,
) -> None:
    """Let the workspace LLM play the caller until End, max turns or the session limit (FR-2)."""
    llm, model = make_llm(data["llm"]), data["llm"]["model"]
    deadline = time.monotonic() + session.spec.settings.limits.max_session_seconds
    for _ in range(max(1, int(persona.get("max_turns") or 8))):
        if session.ended or time.monotonic() > deadline or _provider_error(stored):
            return
        say, done = await next_caller_line(llm, model, persona, transcript(stored))
        if not say:
            return
        await emit("user_message", {"text": say})
        await session.user_message(say)
        if done:
            return


async def _judge_all(
    data: dict[str, Any], criteria: list[dict[str, Any]], stored: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Score each judged check; a failing judge leaves the verdict open, never errors (FR-5)."""
    llm, model = make_llm(data["llm"]), data["llm"]["model"]
    lines = transcript(stored)
    out: list[dict[str, Any]] = []
    for item in criteria:
        try:
            passed, reasoning = await judge(llm, model, str(item["text"]), lines)
            out.append(
                {"check_index": item["check_index"], "passed": passed, "reasoning": reasoning}
            )
        except Exception as e:  # the judge is advisory: say it could not judge
            log.warning("judge failed: %s", e)
            out.append(
                {
                    "check_index": item["check_index"],
                    "passed": None,
                    "reasoning": f"The judge could not run: {type(e).__name__}.",
                }
            )
    return out


async def _run_voice_eval(session_id: str, body: dict[str, Any], turns: list[str]) -> JSONResponse:
    """A voice repeat: the scripted lines are spoken into the real voice pipeline (evals FR-10).

    The voice session stores its own events and ends its own session, so unlike a text repeat
    there is nothing to flush here. `heard` carries scripted text, Whisper's transcript and the
    turn latency for each line (FR-12).
    """
    options: dict[str, Any] = body["voice"]
    api = eval_voice.TapApi()
    heard: list[dict[str, Any]] = []
    judged: list[dict[str, Any]] = []
    error: str | None = None
    try:
        data = await api.session(session_id)
        if data["ended"]:
            await api.aclose()
            return JSONResponse({"detail": "Session already ended"}, status_code=409)
        agent_voice = AgentSpec.model_validate(data["spec"]).settings.voice.voice_id
        synth = await eval_voice.make_synth(agent_voice, options.get("caller_voice"))
        heard, error = await eval_voice.play_voice_call(
            voice, api, session_id, data, turns, synth, str(options.get("preset") or "clean")
        )
        criteria: list[dict[str, Any]] = body.get("judge") or []
        if error is None and criteria:
            judged = await _judge_all(data, criteria, api.seen)
    except eval_voice.VoiceEvalError as e:
        await api.aclose()
        error = str(e)
    except Exception as e:  # provider down, bad spec: the repeat is recorded as errored
        log.exception("voice eval failed in %s", session_id)
        await api.aclose()
        error = f"{type(e).__name__}: {e}"
    return JSONResponse({"outcome": None, "error": error, "judged": judged, "heard": heard})


@app.post("/v1/eval/sessions/{session_id}/run")
async def run_eval_session(
    session_id: str, body: dict[str, Any], x_internal_key: str | None = Header(default=None)
) -> JSONResponse:
    """Play a caller into a stored session, then close it and judge it (evals FR-2, FR-5, FR-7).

    Called by the API's eval worker, never by browsers: the internal key guards it. The caller is
    scripted `turns` or a `persona` the workspace LLM plays until End, its max turns or the
    session's time limit. The turns go through the same engine as a console session; `error` is
    set when a turn could not be played. `judge` lists {check_index, text} criteria, each scored
    by the workspace LLM against the transcript; a judge that fails is reported, not raised.
    """
    if not hmac.compare_digest(x_internal_key or "", get_settings().internal_key):
        return JSONResponse({"detail": "Forbidden"}, status_code=403)
    turns = [str(t) for t in body.get("turns", []) if str(t).strip()]
    if body.get("voice") is not None:
        return await _run_voice_eval(session_id, body, turns)
    persona: dict[str, Any] | None = body.get("persona")
    criteria: list[dict[str, Any]] = body.get("judge") or []
    judged: list[dict[str, Any]] = []
    api = ApiClient()
    stored: list[dict[str, Any]] = []

    async def emit(kind: str, payload: dict[str, Any]) -> None:
        if kind not in NOT_STORED:
            stored.append({"type": kind, "payload": payload})

    error: str | None = None
    session: TextSession | None = None
    try:
        data = await api.session(session_id)
        if data["ended"]:
            return JSONResponse({"detail": "Session already ended"}, status_code=409)
        session = build_session(api, session_id, data, emit)
        await session.start()
        if persona is not None:
            await _play_persona(session, data, persona, stored, emit)
        else:
            for text in turns:
                if session.ended:
                    break
                await emit("user_message", {"text": text})
                await session.user_message(text)
        if not session.ended:
            await session.end("script_finished")
        # Since reliability T-1 a provider outage falls back and emits an error event instead of
        # raising: that is an errored repeat, not a failed one (evals FR-9, AC-5).
        error = _provider_error(stored)
        if error is None and criteria:
            judged = await _judge_all(data, criteria, stored)
    except Exception as e:  # provider down, bad spec: the repeat is recorded as errored
        log.exception("eval run failed in %s", session_id)
        error = f"{type(e).__name__}: {e}"
    finally:
        outcome = session.outcome if session else None
        try:
            await api.events(session_id, stored)
            await api.end(
                session_id,
                {
                    "outcome": outcome,
                    "variables": session.variables if session else {},
                    "usage": session.usage if session else {},
                },
            )
        except Exception as e:
            log.exception("could not close eval session %s", session_id)
            error = error or f"{type(e).__name__}: {e}"
        await api.aclose()
    return JSONResponse({"outcome": outcome, "error": error, "judged": judged})


@app.websocket("/v1/assistant/{thread_id}/stream")
async def assistant_stream(ws: WebSocket, thread_id: str, token: str = "") -> None:
    """The builder assistant (spec/builder-assistant, ADR-0021): one turn per user message."""
    if verify_session(token, get_settings().internal_key) != f"assistant:{thread_id}":
        await ws.close(code=4401, reason="Invalid or expired assistant token")
        return
    api = ApiClient()
    await ws.accept()
    try:
        while True:
            message = json.loads(await ws.receive_text())
            text = str(message.get("text", "")).strip()
            if message.get("type") != "user_message" or not text:
                continue
            await ws.send_json({"type": "thinking"})
            try:
                ctx = await api.assistant_context(thread_id)  # fresh: sees manual edits (FR-6)
                result = await run_turn(make_llm(ctx["llm"]), ctx, text)
            except Exception as e:  # model or network failure: say so, keep the panel usable
                log.exception("assistant turn failed in %s", thread_id)
                await ws.send_json(
                    {
                        "type": "error",
                        "message": f"The assistant could not answer: {type(e).__name__}",
                    }
                )
                continue
            proposal_id = None
            if result.proposal:
                proposal_id = await api.assistant_proposal(thread_id, result.proposal)
            reply = {
                "role": "assistant",
                "text": result.message,
                "quick_replies": result.quick_replies,
                "plan": result.plan,
                "proposal_id": proposal_id,
            }
            await api.assistant_messages(
                thread_id, [{"role": "user", "text": text}, reply], state=result.state
            )
            await ws.send_json({"type": "message", **reply})
            if result.proposal:
                await ws.send_json({"type": "proposal", "id": proposal_id, **result.proposal})
    except WebSocketDisconnect:
        pass
    finally:
        await api.aclose()
