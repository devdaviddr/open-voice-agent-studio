"""A scripted OpenAI-compatible LLM for tests and the end-to-end suite. Never calls a real model.

Run it: `uv run uvicorn --app-dir services/runtime/tests stub_llm:app --port 8200`, then point
OVAS_DEFAULT_LLM_URL at http://<host>:8200/v1 (model name: anything).

Behaviour, deterministic:
- Chat replies echo the caller ("You said: …"). If the prompt holds remembered facts and the
  caller asks what the agent remembers, the reply lists them.
- Edge routing (`choice`): 1 when the caller says goodbye, else 0 (stay).
- Memory extraction (`facts`): "my dog is (called) X" and "my name is X" become facts.
- Summaries and Extract fields get fixed, empty-ish answers.
- Builder assistant (structured turns with "ops"): "collect … email" adds caller.email to the first
  Extract node; "add a step called X" adds and wires a step; on a new agent it asks two
  questions, then sends a plan, then builds it once the plan is confirmed. "log each call in
  Notion" (or "record ... in Notion") adds the listed Notion "add a page" template with
  add_tool_from_template and a Tool call node wired in before the first end (integrations AC-8).
  "… daily note" (e.g. "append each call to my daily note") does the same with the listed
  Obsidian daily-note template (integrations AC-13).
- Tools: when the caller mentions "slot" and a workspace tool is offered, it calls the first one,
  filling required arguments from the message (an email address, a weekday, else "test"); once
  the tool result is back, it answers "From the tool: …" with the start of the result.
Streaming requests get Server-Sent Events in OpenAI's chunk format.

Fake Kokoro and Whisper (demo-stage AC-13): `/tts` answers every request with one recorded caller
line (`fixtures/canned_caller.wav`, real speech so the runtime's VAD hears it), `/voices` lists two
voices, and `/stt` hears the line the studio's simulated caller last asked `/tts` to say (those
come through the API without a `lang`; the runtime's own requests carry one). The caller says one
line and waits for the agent, so the last line is the one being heard, and a call that stopped
mid-line leaves nothing behind for the next. Point
OVAS_TTS_URL and OVAS_STT_URL at the stub (docker-compose.e2e.yml does).

Fake Google and Notion (integrations NFR-3, AC-7): every path the stub does not answer itself goes
to the fake OAuth + API provider in `services/api/tests/fake_provider.py`, mounted at the root. So
the same server signs in (`/o/oauth2/v2/auth`, `/token`, `/v1/oauth/authorize`,
`/v1/oauth/token`), answers Gmail, Calendar and Notion calls (`/gmail/v1/…`, `/calendar/v3/…`,
`/v1/pages`, …), plays Obsidian's Local REST API plugin (`/`, `/vault/…`, `/periodic/daily/`,
`/search/simple/`) and has the fake's test controls (`/_control`, `/_requests`, `/_reset`). Point
OVAS_GOOGLE_* / OVAS_NOTION_* at it (docker-compose.e2e.yml does). The fake is loaded from the
repo checkout (or from FAKE_PROVIDER_PATH); without it the stub is only an LLM.
"""

import importlib.util
import json
import logging
import os
import re
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

app = FastAPI(title="stub LLM")
log = logging.getLogger("stub_llm")

MODEL = "stub"
REMEMBERED = "What you remember about this caller:"


def _last(messages: list[dict[str, Any]], role: str) -> str:
    return next((str(m.get("content") or "") for m in reversed(messages) if m["role"] == role), "")


def _all_text(messages: list[dict[str, Any]]) -> str:
    return "\n".join(str(m.get("content") or "") for m in messages)


def facts_in(text: str) -> list[str]:
    facts = []
    if m := re.search(r"\bmy dog(?:'s| is)?(?: called| named)? ([A-Z][a-z]+)", text):
        facts.append(f"Their dog is called {m.group(1)}.")
    if m := re.search(r"\bmy name is ([A-Z][a-z]+)", text):
        facts.append(f"Their name is {m.group(1)}.")
    return facts


def chat_reply(messages: list[dict[str, Any]]) -> str:
    if messages and messages[-1]["role"] == "tool":
        return "From the tool: " + str(messages[-1].get("content") or "")[:120]
    system, said = _last(messages, "system"), _last(messages, "user")
    if REMEMBERED in system and re.search(r"\bremember\b", said, re.I):
        lines = system.split(REMEMBERED, 1)[1].strip().split("\n\n", 1)[0]
        facts = [f.removeprefix("- ").strip() for f in lines.splitlines() if f.strip()]
        return "Yes, I remember: " + " ".join(facts)
    return f"You said: {said}" if said else "Hello, how can I help?"


BUILTINS = {
    "end_session",
    "go_to_node",
    "set_variable",
    "search_knowledge",
    "recall_memory",
    "show_card",
}
WEEKDAYS = r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b"


def chat_view_call(body: dict[str, Any]) -> dict[str, Any] | None:
    """The chat view e2e (live-chat AC-11): "options" shows a card, "my name is X" records it."""
    messages = body["messages"]
    if not messages or messages[-1]["role"] != "user":
        return None
    offered = {t["function"]["name"] for t in body.get("tools") or []}
    said = _last(messages, "user")
    if "show_card" in offered and "options" in said.lower():
        card = {"kind": "choices", "title": "Pick a day", "options": ["Monday", "Tuesday"]}
        return _call("call_stub_card", "show_card", card)
    name = re.search(r"\bmy name is ([A-Z][a-z]+)", said)
    if "set_variable" in offered and name:
        return _call("call_stub_var", "set_variable", {"name": "owner", "value": name.group(1)})
    return None


def _call(call_id: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


def tool_call_for(body: dict[str, Any]) -> dict[str, Any] | None:
    messages = body["messages"]
    if not messages or messages[-1]["role"] != "user" or "slot" not in _last(messages, "user"):
        return None
    tools = [
        t["function"] for t in body.get("tools") or [] if t["function"]["name"] not in BUILTINS
    ]
    if not tools:
        return None
    fn, said = tools[0], _last(messages, "user")
    args: dict[str, Any] = {}
    for name in fn.get("parameters", {}).get("required", []):
        prop = fn["parameters"]["properties"].get(name, {})
        email = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", said)
        day = re.search(WEEKDAYS, said, re.I)
        if prop.get("type") in ("number", "integer"):
            args[name] = 1
        elif prop.get("type") == "boolean":
            args[name] = True
        elif "enum" in prop:
            args[name] = prop["enum"][0]
        elif "email" in name and email:
            args[name] = email.group(0)
        elif day:
            args[name] = day.group(1).lower()
        else:
            args[name] = "test"
    return {
        "id": "call_stub_1",
        "type": "function",
        "function": {"name": fn["name"], "arguments": json.dumps(args)},
    }


def _draft(messages: list[dict[str, Any]]) -> dict[str, Any]:
    system = _last(messages, "system")
    marker = "Current draft:\n"
    return (
        json.loads(system.split(marker, 1)[1]) if marker in system else {"nodes": [], "edges": []}
    )


def _first(draft: dict[str, Any], kind: str) -> dict[str, Any] | None:
    return next((n for n in draft["nodes"] if n["type"] == kind), None)


def _step(node_id: str, label: str, prompt: str) -> dict[str, Any]:
    return {
        "op": "add_node",
        "node": {
            "id": node_id,
            "type": "agent_step",
            "position": {"x": 0, "y": 0},
            "data": {"label": label, "prompt": prompt},
        },
    }


TEMPLATES = "Gallery templates (add with add_tool_from_template): "


def _templates(system: str) -> list[dict[str, Any]]:
    line = next((x for x in system.splitlines() if x.startswith(TEMPLATES)), None)
    return json.loads(line.removeprefix(TEMPLATES)) if line else []


def _arg(param: str, variables: set[str]) -> str:
    """A CEL expression for a template parameter: a caller variable if one fits, else text."""
    if any(w in param for w in ("name", "title")) and "caller.name" in variables:
        return "caller.name"
    if "email" in param and "caller.email" in variables:
        return "caller.email"
    return "'Phone call logged by the voice agent'"


def log_in_notion(system: str, draft: dict[str, Any]) -> dict[str, Any]:
    """Add the Notion page template and a Tool call node before the first end (AC-8)."""
    notion = [t for t in _templates(system) if t.get("service", "").lower() == "notion"]
    template = next(
        (t for t in notion if re.search(r"add|page|create", t["id"])), notion[0] if notion else None
    )
    end = _first(draft, "end")
    into_end = next((e for e in draft["edges"] if end and e["target"] == end["id"]), None)
    if template is None or end is None or into_end is None:
        return {"message": "I can't find a Notion template to use."}
    variables = {v["name"] for v in draft.get("variables", [])}
    node = {
        "id": "ast-log-call",
        "type": "tool_call",
        "position": {"x": 0, "y": 0},
        "data": {
            "label": "Log the call in Notion",
            "tool": {"kind": "workspace", "tool_id": f"draft:{template['tool_name']}"},
            "args": {p: _arg(p, variables) for p in template.get("required", [])},
            "result_map": {"call.notion_page": "$.id"},
        },
    }
    return {
        "message": f"I'll log each call in Notion ({template['title']}) before it ends.",
        "ops": [
            {"op": "add_tool_from_template", "template": template["id"]},
            {"op": "upsert_variable", "variable": {"name": "call.notion_page", "type": "string"}},
            {"op": "add_node", "node": node},
            {"op": "disconnect", "id": into_end["id"]},
            {
                "op": "connect",
                "edge": {
                    "source": into_end["source"],
                    "target": "ast-log-call",
                    "order": into_end.get("order"),
                    "condition": into_end.get("condition"),
                },
            },
            {"op": "connect", "edge": {"source": "ast-log-call", "target": end["id"]}},
        ],
    }


def append_to_daily_note(system: str, draft: dict[str, Any]) -> dict[str, Any]:
    """Add the Obsidian daily-note template and a Tool call node before the first end
    (integrations AC-13). The note answers 204, so nothing is mapped back."""
    template = next(
        (
            t
            for t in _templates(system)
            if t.get("service", "").lower() == "obsidian" and "daily" in t["id"]
        ),
        None,
    )
    end = _first(draft, "end")
    into_end = next((e for e in draft["edges"] if end and e["target"] == end["id"]), None)
    if template is None or end is None or into_end is None:
        return {"message": "I can't find an Obsidian daily note template to use."}
    variables = {v["name"] for v in draft.get("variables", [])}
    node = {
        "id": "ast-daily-note",
        "type": "tool_call",
        "position": {"x": 0, "y": 0},
        "data": {
            "label": "Append the call to today's daily note",
            "tool": {"kind": "workspace", "tool_id": f"draft:{template['tool_name']}"},
            "args": {p: _arg(p, variables) for p in template.get("required", [])},
        },
    }
    return {
        "message": f"I'll append each call to today's daily note ({template['title']}).",
        "ops": [
            {"op": "add_tool_from_template", "template": template["id"]},
            {"op": "add_node", "node": node},
            {"op": "disconnect", "id": into_end["id"]},
            {
                "op": "connect",
                "edge": {
                    "source": into_end["source"],
                    "target": "ast-daily-note",
                    "order": into_end.get("order"),
                    "condition": into_end.get("condition"),
                },
            },
            {"op": "connect", "edge": {"source": "ast-daily-note", "target": end["id"]}},
        ],
    }


def assistant_reply(messages: list[dict[str, Any]]) -> dict[str, Any]:
    system, said = _last(messages, "system"), _last(messages, "user")
    draft = _draft(messages)
    step, end = _first(draft, "agent_step"), _first(draft, "end")
    if "interview the user" in system:
        asked = sum(1 for m in messages if m["role"] == "assistant")
        if asked == 0:
            return {
                "message": "Who will call this agent?",
                "quick_replies": ["Patients", "You decide"],
            }
        if asked == 1:
            return {
                "message": "What should it help them do?",
                "quick_replies": ["Book visits", "You decide"],
            }
        plan = {"steps": ["Greet", "Book a visit"], "variables": ["caller.name"], "uses": []}
        return {
            "message": "Here's my plan. Shall I build it?",
            "plan": plan,
            "quick_replies": ["Build it"],
        }
    if "confirmed the plan" in system and step and end:
        return {
            "message": "Building it now: a booking step after the greeting.",
            "ops": [
                {"op": "upsert_variable", "variable": {"name": "caller.name", "type": "string"}},
                _step("ast-book", "Book a visit", "Help the caller book a visit."),
                {
                    "op": "connect",
                    "edge": {
                        "source": step["id"],
                        "target": "ast-book",
                        "condition": {"kind": "llm", "text": "the caller wants to book"},
                    },
                },
                {"op": "connect", "edge": {"source": "ast-book", "target": end["id"]}},
            ],
        }
    if re.search(r"\bexplain\b", said, re.I):
        steps = [n for n in draft["nodes"] if n["type"] != "note"]
        walk = ", then ".join(f"[[{n['id']}]]" for n in steps)
        return {"message": f"This agent goes {walk}."}
    if re.search(r"\b(log|record|save)\b", said, re.I) and re.search(r"\bnotion\b", said, re.I):
        return log_in_notion(system, draft)
    if re.search(r"\bdaily note\b", said, re.I):
        return append_to_daily_note(system, draft)
    extract = _first(draft, "extract")
    if re.search(r"\bemail\b", said, re.I) and extract:
        outputs = [*extract["data"].get("outputs", []), "caller.email"]
        return {
            "message": "I'll also collect their email.",
            "ops": [
                {"op": "upsert_variable", "variable": {"name": "caller.email", "type": "email"}},
                {"op": "update_node", "id": extract["id"], "data": {"outputs": outputs}},
            ],
        }
    if (m := re.search(r"add a step called ([\w ]+)", said, re.I)) and step and end:
        label = m.group(1).strip().title()
        new_id = "ast-" + re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
        return {
            "message": f"Added a {label} step.",
            "ops": [
                _step(new_id, label, f"Help the caller with {label.lower()}."),
                {
                    "op": "connect",
                    "edge": {
                        "source": step["id"],
                        "target": new_id,
                        "condition": {
                            "kind": "llm",
                            "text": f"the caller asks about {label.lower()}",
                        },
                    },
                },
                {"op": "connect", "edge": {"source": new_id, "target": end["id"]}},
            ],
        }
    return {"message": "Tell me what to change.", "quick_replies": ["Add a step called Billing"]}


def json_reply(messages: list[dict[str, Any]], schema: dict[str, Any]) -> dict[str, Any]:
    props = schema.get("properties", {})
    if "ops" in props:  # the builder assistant's structured turn
        return assistant_reply(messages)
    if "choice" in props:
        said = _last(messages, "user").lower()
        return {"choice": 1 if re.search(r"\b(bye|goodbye)\b", said) else 0}
    if "agreed" in props:  # confirm first: the caller's latest reply
        said = re.findall(r"Caller: (.*)", _last(messages, "user"))
        last = (said[-1] if said else "").lower()
        return {
            "agreed": bool(re.search(r"\b(yes|yeah|yep|sure|correct|go ahead|please do)\b", last))
        }
    if "facts" in props:
        return {"facts": facts_in(_all_text(messages))}
    if "summary" in props:
        return {"summary": "The caller has been chatting."}
    return {name: "" for name in props}


def _schema(body: dict[str, Any]) -> dict[str, Any] | None:
    fmt = body.get("response_format") or {}
    if fmt.get("type") == "json_schema":
        return fmt["json_schema"]["schema"]
    if fmt.get("type") == "json_object":  # schema comes as a system hint
        hint = _last(body["messages"], "system")
        start = hint.find("{")
        return json.loads(hint[start:]) if start >= 0 else {}
    return None


def _sse_tool(call: dict[str, Any]) -> Iterator[str]:
    base = {
        "id": "stub",
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": MODEL,
    }
    delta = {"tool_calls": [{"index": 0, **call}]}
    yield "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": delta}]}) + "\n\n"
    done = {"index": 0, "delta": {}, "finish_reason": "tool_calls"}
    yield "data: " + json.dumps({**base, "choices": [done]}) + "\n\n"
    yield "data: [DONE]\n\n"


def _sse(text: str) -> Iterator[str]:
    base = {
        "id": "stub",
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": MODEL,
    }
    for i, word in enumerate(text.split(" ")):
        delta = {"content": ("" if i == 0 else " ") + word}
        yield "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": delta}]}) + "\n\n"
    done = {"index": 0, "delta": {}, "finish_reason": "stop"}
    yield "data: " + json.dumps({**base, "choices": [done]}) + "\n\n"
    yield "data: [DONE]\n\n"


@app.get("/v1/models")
def models() -> dict:
    return {"object": "list", "data": [{"id": MODEL, "object": "model"}]}


@app.api_route("/echo", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def echo(request: Request) -> dict:
    """A stand-in service for tool tests: returns what it received (end-to-end suite)."""
    body = (await request.body()).decode() or None
    return {
        "method": request.method,
        "query": dict(request.query_params),
        "authorization": request.headers.get("authorization"),
        "body": body,
        "slots": [{"start": "2026-12-01T14:00"}],
    }


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/v1/chat/completions", response_model=None)
async def completions(request: Request) -> JSONResponse | StreamingResponse:
    body = await request.json()
    messages = body["messages"]
    schema = _schema(body)
    call = (chat_view_call(body) or tool_call_for(body)) if schema is None else None
    if call and body.get("stream"):
        return StreamingResponse(_sse_tool(call), media_type="text/event-stream")
    content = (
        json.dumps(json_reply(messages, schema)) if schema is not None else chat_reply(messages)
    )
    if body.get("stream"):
        return StreamingResponse(_sse(content), media_type="text/event-stream")
    return JSONResponse(
        {
            "id": "stub",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": MODEL,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }
    )


def _fake_provider_app() -> Any | None:
    """The fake provider's FastAPI app, loaded by file path so the stub needs no API package."""
    default = Path(__file__).resolve().parents[2] / "api" / "tests" / "fake_provider.py"
    path = Path(os.environ.get("FAKE_PROVIDER_PATH") or default)
    if not path.is_file():
        log.warning("fake provider not found at %s: no fake Google or Notion endpoints", path)
        return None
    spec = importlib.util.spec_from_file_location("ovas_stub_fake_provider", path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up while it loads
    spec.loader.exec_module(module)
    return module.app


CALLER_WAV = Path(__file__).resolve().parent / "fixtures" / "canned_caller.wav"
VOICES = ["af_heart", "am_michael"]
_caller_line: dict[str, str] = {}  # "last": the line the simulated caller is saying


@app.get("/voices")
def voices() -> dict:
    return {"default": VOICES[0], "voices": VOICES}


@app.post("/tts")
async def tts(request: Request) -> Response:
    """Fake Kokoro: the same recorded line for any text; a caller's text is kept for /stt."""
    body = await request.json()
    if "lang" not in body:  # through the API proxy: the simulated caller speaking
        _caller_line["last"] = str(body.get("text") or "")
    return Response(CALLER_WAV.read_bytes(), media_type="audio/wav")


@app.post("/stt")
async def stt() -> dict:
    """Fake Whisper: hears the simulated caller's last line once, then silence."""
    return {"text": _caller_line.pop("last", "")}


# Last, so the stub's own routes (/health, /v1/models, /v1/chat/completions, /echo) win.
if (fake_app := _fake_provider_app()) is not None:
    app.mount("/", fake_app)
