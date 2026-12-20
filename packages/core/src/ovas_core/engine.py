"""The workflow engine: runs an AgentSpec as a text conversation (MVP FR-9, FR-13, FR-14, FR-17).

Pure orchestration. The LLM, knowledge search and memory recall are injected, so the engine runs
the same in the runtime, in tests (with a scripted fake LLM) and later in the voice pipeline.

Turn semantics: when the caller speaks, the current node's outgoing edges are checked first (CEL
expressions, then one batched model judgement, then `else`). If one fires, the session moves on,
passing through Router and Extract nodes, and the node it lands on replies. Otherwise the current
node replies. Unconditional edges from an Agent step fire once the step has replied at least once.
"""

import asyncio
import contextlib
import copy
import json
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol

import celpy
from celpy.adapter import json_to_cel
from jsonpath_ng.exceptions import JsonPathLexerError, JsonPathParserError
from jsonpath_ng.parser import parse as jsonpath

from ovas_core.caps import cap_for
from ovas_core.cards import card_tool_spec, parse_card
from ovas_core.spec import (
    AgentSpec,
    AgentStepNode,
    CelCondition,
    Edge,
    ElseCondition,
    EndNode,
    ExtractNode,
    LlmCondition,
    NoteNode,
    RouterNode,
    StartNode,
    ToolCallNode,
    VariableDef,
    VoiceSettings,
)
from ovas_core.tools import WebhookTool, argument_errors
from ovas_core.validate import TEMPLATE_VAR

MAX_HOPS = 10
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# --- injected services ---------------------------------------------------------------------------


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    arguments_error: str | None = None


@dataclass
class LlmChunk:
    """One streamed piece of a reply: text, or a complete tool call."""

    text: str = ""
    tool_call: ToolCall | None = None


@dataclass
class _HeldReply:
    """A reply started while the step's exit was judged; its chunks wait in `queue` until the
    engine knows the call stays in the step (natural-call FR-4)."""

    tools: Any
    started: float
    queue: "asyncio.Queue[LlmChunk | BaseException | None]"
    task: "asyncio.Task[None]" = field(init=False)
    messages: list[dict[str, Any]] = field(default_factory=list)

    async def chunks(self) -> AsyncIterator[LlmChunk]:
        while True:
            item = await self.queue.get()
            if item is None:
                return
            if isinstance(item, BaseException):
                raise item
            yield item


class LlmError(Exception):
    """A structured or streamed LLM call failed. `failure` is one of: http, connection,
    timeout, unparsable, invalid."""

    def __init__(self, failure: str, message: str = "") -> None:
        super().__init__(message or failure)
        self.failure = failure


class Llm(Protocol):
    def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None,
        temperature: float,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
    ) -> AsyncIterator[LlmChunk]: ...

    async def json(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str | None,
        schema: dict[str, Any],
        max_tokens: int | None = None,
    ) -> dict[str, Any]: ...


Emit = Callable[[str, dict[str, Any]], Awaitable[None]]
KnowledgeSearch = Callable[[str, list[str] | None, int], Awaitable[list[dict[str, Any]]]]
MemoryRecall = Callable[[str, int], Awaitable[list[str]]]
# Run a workspace tool: (tool_id, arguments, node_id) -> {ok, status, latency_ms, body, mock, error}
ToolCaller = Callable[[str, dict[str, Any], str], Awaitable[dict[str, Any]]]

MAX_TOOL_CALLS = 30  # per session (spec/tools FR-14)
TOOL_RESULT_CHARS = 8000  # what the LLM sees (plan DD-5)
EVENT_RESULT_CHARS = 2000  # what the console and session events keep


def _clip(value: Any, limit: int) -> Any:
    """Keep JSON values that fit; otherwise a truncated JSON string."""
    text = json.dumps(value, default=str)
    return value if len(text) <= limit else text[:limit] + "…(truncated)"


# --- helpers -------------------------------------------------------------------------------------


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def get_var(store: dict[str, Any], name: str) -> Any:
    value: Any = store
    for part in name.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def set_var(store: dict[str, Any], name: str, value: Any) -> None:
    parts = name.split(".")
    target = store
    for part in parts[:-1]:
        target = target.setdefault(part, {})
    target[parts[-1]] = value


def render(text: str | None, variables: dict[str, Any]) -> str:
    def sub(m: re.Match[str]) -> str:
        value = get_var(variables, m.group(1))
        return "" if value is None else str(value)

    return TEMPLATE_VAR.sub(sub, text or "")


def coerce(var: VariableDef, value: Any) -> Any:
    """Validate an extracted value against its declared type; ValueError if it does not fit."""
    if value is None or value == "":
        raise ValueError("empty")
    match var.type:
        case "string":
            return str(value)
        case "number":
            if isinstance(value, bool):
                raise ValueError("not a number")
            return float(value) if "." in str(value) else int(value)
        case "boolean":
            if isinstance(value, bool):
                return value
            if str(value).lower() in {"true", "yes"}:
                return True
            if str(value).lower() in {"false", "no"}:
                return False
            raise ValueError("not a boolean")
        case "date":
            return date.fromisoformat(str(value)).isoformat()
        case "email":
            if not EMAIL.match(str(value)):
                raise ValueError("not an email address")
            return str(value)
        case "enum":
            if str(value) not in (var.enum or []):
                raise ValueError("not an allowed value")
            return str(value)
        case "object":
            if not isinstance(value, dict):
                raise ValueError("not an object")
            return value
    raise ValueError(f"unknown type {var.type}")


_cel_env = celpy.Environment()


def cel_true(expr: str, variables: dict[str, Any]) -> bool:
    """Evaluate a CEL condition; any error (missing variable, wrong type) counts as false."""
    try:
        program = _cel_env.program(_cel_env.compile(expr))
        activation = {k: json_to_cel(v) for k, v in variables.items()}
        return bool(program.evaluate(activation))  # type: ignore[arg-type]
    except Exception:
        return False


def _json_type(var: VariableDef) -> dict[str, Any]:
    """Extraction field schema. Every field is a string and "" means "not given": with nullable
    fields, constrained decoding on small local models picks null almost every time. coerce()
    then turns the text into the declared type."""
    hint = {
        "number": "a number",
        "boolean": "true or false",
        "date": "a date as YYYY-MM-DD",
        "email": "an email address",
        "object": "a JSON object",
    }.get(var.type, "text")
    t: dict[str, Any] = {
        "type": "string",
        "description": f"{var.description or var.name} ({hint}), or an empty string if not given",
    }
    if var.type == "enum":
        t["enum"] = [*(var.enum or []), ""]
    return t


BUILTIN_TOOLS: dict[str, dict[str, Any]] = {
    "end_session": {
        "description": "End the conversation once the caller is done and has said goodbye.",
        "parameters": {"type": "object", "properties": {}},
    },
    "search_knowledge": {
        "description": "Search the knowledge base for facts (hours, prices, policies) "
        "before answering.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "What to look up"}},
            "required": ["query"],
        },
    },
    "go_to_node": {
        "description": "Move the conversation to another step when the caller clearly needs it.",
        "parameters": {
            "type": "object",
            "properties": {"step": {"type": "string", "description": "The step's name"}},
            "required": ["step"],
        },
    },
    "set_variable": {
        "description": "Record a detail the caller gave, in one of the agent's variables.",
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "The variable's name"},
                "value": {"type": ["string", "number", "boolean"]},
            },
            "required": ["name", "value"],
        },
    },
    "show_card": card_tool_spec(),  # live-chat FR-12
    "recall_memory": {
        "description": "Search what you remember about this caller from earlier conversations.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
}


# --- the session ---------------------------------------------------------------------------------


@dataclass
class TextSession:
    spec: AgentSpec
    llm: Llm
    emit: Emit
    default_model: str | None = None
    variables: dict[str, Any] = field(default_factory=dict)
    search_knowledge: KnowledgeSearch | None = None
    recall_memory: MemoryRecall | None = None
    recalled: list[str] = field(default_factory=list)
    # Workspace tools this session may call, by tool id (a snapshot; spec/tools FR-12).
    tools: dict[str, WebhookTool] = field(default_factory=dict)
    call_tool: ToolCaller | None = None
    # Confirm-first calls waiting for the caller's yes: tool_id -> {args, turn} (spec/tools FR-8).
    pending_confirm: dict[str, dict[str, Any]] = field(default_factory=dict)
    goto: str | None = None  # set by the go_to_node tool, applied after the reply
    # A Tool call node's wait message came between the caller's turn and the next step, which
    # still owes them a reply (v1-launch T-3).
    reply_owed: bool = False
    # The state before the caller's turn now in progress, so a turn cut short by the caller going
    # on can be taken back (natural-call FR-2); `None` once it may not be (a tool started).
    _turn_snapshot: dict[str, Any] | None = None

    history: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""
    current: str = ""
    replies_in_node: int = 0
    ended: bool = False
    outcome: str | None = None
    usage: dict[str, Any] = field(
        default_factory=lambda: {
            "llm_calls": 0,
            "turns": 0,
            "tool_calls": 0,
            "llm_by_call": {},
        }
    )

    def __post_init__(self) -> None:
        self.nodes = {n.id: n for n in self.spec.graph.nodes if not isinstance(n, NoteNode)}
        self.out: dict[str, list[Edge]] = {}
        for edge in sorted(self.spec.graph.edges, key=lambda e: e.order):
            self.out.setdefault(edge.source, []).append(edge)
        self.declared = {v.name: v for v in self.spec.variables}

    # public API ---------------------------------------------------------------------------------

    async def start(self) -> None:
        start = next(n for n in self.nodes.values() if isinstance(n, StartNode))
        await self._enter(start.id)
        for name, expr in start.data.set.items():
            await self._set_variable(name, self._cel_value(expr))
        if self.recall_memory and self.spec.memory.enabled:
            self.recalled = await self.recall_memory("", 5)
            await self.emit("memory", {"recalled": [{"fact": f} for f in self.recalled]})
        text = render(start.data.first_message or self.spec.settings.first_message, self.variables)
        if text:
            await self._say(text, voice=self.spec.settings.voice)
        await self._advance(start.id)

    async def user_message(self, text: str) -> None:
        if self.ended:
            await self.emit("error", {"message": "The session has ended."})
            return
        self._turn_snapshot = {
            "current": self.current,
            "replies_in_node": self.replies_in_node,
            "reply_owed": self.reply_owed,
            "variables": copy.deepcopy(self.variables),
            "history": list(self.history),
            "summary": self.summary,
            "goto": self.goto,
        }
        self.usage["turns"] += 1
        self.history.append({"role": "user", "content": text})
        await self._compact_history()
        node = self.nodes[self.current]
        if isinstance(node, ExtractNode):
            await self._run_extract(node)
            return
        # A reply the caller is still owed (a wait message was said, then the turn was cut short by
        # the caller speaking on) comes before any exit is judged: the step has said nothing yet,
        # so "the caller understood" cannot be true, whatever a small model answers.
        owed = isinstance(node, AgentStepNode) and self.reply_owed
        # natural-call FR-4: where only a model-judged exit can move the call on, write the reply
        # while the exit is judged, holding it back until the judgement is in.
        held = None if owed else self._hold_reply(node)
        try:
            moved = None if owed else await self._take_edge(node)
        except BaseException:
            if held is not None:
                self._discard(held)
            raise
        if moved:
            if held is not None:
                self._discard(held)
                self._count("reply", "discarded")
            await self._advance(moved)
        else:
            await self._respond(held)

    async def abandon_turn(self) -> bool:
        """Take back the caller's turn in progress, cut short before the agent said anything
        (natural-call FR-2): step, variables and history go back to how they were before it.

        False, and nothing changes, once a tool has started in the turn (it may have acted) or the
        session has ended. Model-call counts stay: those calls happened.
        """
        snap = self._turn_snapshot
        self._turn_snapshot = None
        if snap is None or self.ended:
            return False
        self.current = snap["current"]
        self.replies_in_node = snap["replies_in_node"]
        self.reply_owed = snap["reply_owed"]
        self.variables.clear()  # in place: others may hold this dict
        self.variables.update(snap["variables"])
        self.history = snap["history"]
        self.summary = snap["summary"]
        self.goto = snap["goto"]
        await self.emit("turn_abandoned", {"reason": "caller_continued"})
        return True

    async def _emit_tool_call(self, payload: dict[str, Any]) -> None:
        """Report a tool starting; from here the caller's turn can no longer be taken back."""
        self._turn_snapshot = None
        await self.emit("tool_call", payload)

    async def end(self, outcome: str = "hung_up") -> None:
        if not self.ended:
            self.ended = True
            self.outcome = outcome
            await self.emit("ended", {"outcome": outcome})

    # movement -----------------------------------------------------------------------------------

    async def _enter(self, node_id: str) -> None:
        self.current = node_id
        self.replies_in_node = 0
        await self.emit("node_enter", {"node_id": node_id})

    async def _advance(self, node_id: str, hops: int = 0) -> None:
        """Move into node_id (or onward from it when it is Start) and do what that node does."""
        if hops > MAX_HOPS:
            await self.emit("error", {"message": "The workflow loops without speaking; stopping."})
            await self.end("error")
            return
        node = self.nodes[node_id]
        if isinstance(node, StartNode):
            nxt = await self._take_edge(node)
            if nxt:
                await self._advance(nxt, hops + 1)
            return
        if node_id != self.current:
            await self._enter(node_id)
        if isinstance(node, RouterNode):
            nxt = await self._take_edge(node)
            if nxt is None:
                await self.emit(
                    "error", {"message": f"Router '{node.data.label}' had nowhere to go."}
                )
                await self.end("error")
            else:
                await self._advance(nxt, hops + 1)
        elif isinstance(node, ExtractNode):
            await self._run_extract(node, hops)
        elif isinstance(node, ToolCallNode):
            await self._run_tool_node(node, hops)
        elif isinstance(node, EndNode):
            if node.data.message:
                await self._say(
                    render(node.data.message, self.variables), voice=self.spec.settings.voice
                )
            await self.end(node.data.outcome)
        elif isinstance(node, AgentStepNode) and (
            self.reply_owed or (self.history and self.history[-1]["role"] == "user")
        ):
            await self._respond()

    async def _take_edge(self, node: Any) -> str | None:
        """Pick the outgoing edge that fires now, if any, and report it."""
        edges = self.out.get(node.id, [])
        for e in edges:
            if isinstance(e.condition, CelCondition) and cel_true(e.condition.expr, self.variables):
                return await self._fire(e)
        llm_edges = [e for e in edges if isinstance(e.condition, LlmCondition)]
        if llm_edges and any(m["role"] == "user" for m in self.history):
            chosen = await self._judge(llm_edges)
            if chosen:
                return await self._fire(chosen)
        for e in edges:
            if e.condition is None and (
                not isinstance(node, AgentStepNode) or self.replies_in_node > 0
            ):
                return await self._fire(e)
        for e in edges:
            if isinstance(e.condition, ElseCondition) and (
                not isinstance(node, AgentStepNode) or self.replies_in_node > 0
            ):
                return await self._fire(e)
        return None

    async def _fire(self, edge: Edge) -> str:
        condition = edge.condition.model_dump() if edge.condition else None
        await self.emit(
            "edge",
            {"edge_id": edge.id, "from": edge.source, "to": edge.target, "condition": condition},
        )
        return edge.target

    def _count(self, call: str, key: str) -> None:
        """Add one to the per-call-type tally for a structured LLM call (reliability FR-5)."""
        stats = self.usage["llm_by_call"].setdefault(
            call, {"calls": 0, "retries": 0, "fallbacks": 0}
        )
        stats[key] = stats.get(key, 0) + 1

    async def _structured(
        self,
        call: str,
        messages: list[dict[str, Any]],
        schema: dict[str, Any],
        fallback: str,
    ) -> dict[str, Any] | None:
        """A structured LLM call; retried once, then an "error" event and None (FR-1, FR-4)."""
        failure = ""
        retried = False
        for attempt in range(2):
            self.usage["llm_calls"] += 1
            self._count(call, "calls")
            try:
                return await self.llm.json(
                    messages, model=self._model(), schema=schema, max_tokens=cap_for(call)
                )
            except LlmError as e:
                failure = e.failure
            except (ValueError, TypeError):
                failure = "unparsable"
            if attempt == 0 and failure in ("unparsable", "invalid"):
                self._count(call, "retries")
                retried = True
                continue
            break
        self._count(call, "fallbacks")
        await self.emit(
            "error",
            {
                "message": f"The LLM failed during {call} ({failure}); {fallback}.",
                "call": call,
                "node_id": self.current,
                "failure": failure,
                "retried": retried,
                "fallback": fallback,
            },
        )
        return None

    async def _judge(self, edges: list[Edge]) -> Edge | None:
        """One model call decides which (if any) of several natural-language conditions holds."""
        options = "\n".join(
            f"{i + 1}. {e.condition.text}"  # type: ignore[union-attr]
            for i, e in enumerate(edges)
        )
        messages = [
            {
                "role": "system",
                "content": "You route a phone conversation. Read the conversation and decide "
                "which numbered condition is true about the caller right now. Answer with the "
                "number of the first condition that clearly holds, or 0 if none does."
                "\n\nConditions:\n" + options,
            },
            {"role": "user", "content": self._transcript(last=8)},
        ]
        schema = {
            "type": "object",
            "properties": {"choice": {"type": "integer", "minimum": 0, "maximum": len(edges)}},
            "required": ["choice"],
        }
        result = await self._structured("router", messages, schema, "no LLM-judged edge fired")
        if result is None:
            return None
        try:
            choice = int(result.get("choice", 0))
        except (ValueError, TypeError):
            return None
        return edges[choice - 1] if 1 <= choice <= len(edges) else None

    # speaking -----------------------------------------------------------------------------------

    async def _say(self, text: str, voice: VoiceSettings) -> None:
        self.history.append({"role": "assistant", "content": text})
        await self.emit(
            "assistant_message",
            {"text": text, "node_id": self.current, "voice": voice.model_dump(), "llm": None},
        )

    def _hold_reply(self, node: Any) -> "_HeldReply | None":
        """Start this step's reply now and keep its chunks back (natural-call FR-4, NFR-2).

        Only where a model-judged exit is the one way the call can move on: an Agent step with
        LLM-judged exits, no rule-based exit true now, and no unconditional exit that would fire.
        Steps that look knowledge up before replying are left alone (the lookup shows in the call).
        """
        if not isinstance(node, AgentStepNode):
            return None
        edges = self.out.get(node.id, [])
        if not any(isinstance(e.condition, LlmCondition) for e in edges):
            return None
        if any(
            isinstance(e.condition, CelCondition) and cel_true(e.condition.expr, self.variables)
            for e in edges
        ):
            return None
        if self.replies_in_node > 0 and any(
            e.condition is None or isinstance(e.condition, ElseCondition) for e in edges
        ):
            return None
        if node.data.auto_knowledge_top_k and self.search_knowledge:
            return None
        tools = self._tools(node)
        queue: asyncio.Queue[LlmChunk | BaseException | None] = asyncio.Queue()

        async def pump() -> None:
            try:
                messages = await self._reply_messages(node)
                held.messages = messages
                async for chunk in self.llm.stream(
                    messages,
                    model=self._model(node),
                    temperature=self._temperature(node),
                    tools=tools,
                    max_tokens=cap_for("reply"),
                ):
                    queue.put_nowait(chunk)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # surfaces where the reply is consumed, as the sequential path
                queue.put_nowait(e)
                return
            queue.put_nowait(None)

        self.usage["llm_calls"] += 1
        held = _HeldReply(tools=tools, started=time.monotonic(), queue=queue)
        held.task = asyncio.create_task(pump())
        return held

    def _discard(self, held: _HeldReply) -> None:
        """Drop a held reply. A model that keeps a script (the tests' fake) may take it back."""
        held.task.cancel()
        hook = getattr(self.llm, "discarded", None)
        if callable(hook):
            hook(held.task)

    async def _reply_messages(self, node: AgentStepNode) -> list[dict[str, Any]]:
        system = await self._system_prompt(node)
        return [{"role": "system", "content": system}, *self._history()]

    async def _respond(self, held: "_HeldReply | None" = None) -> None:
        node = self.nodes[self.current]
        assert isinstance(node, AgentStepNode)
        self.reply_owed = False
        voice = (
            node.data.overrides.voice if node.data.overrides else None
        ) or self.spec.settings.voice
        if held is not None:
            started, tools = held.started, held.tools
        else:
            started, tools = time.monotonic(), self._tools(node)
        messages: list[dict[str, Any]] = (
            [] if held is not None else await self._reply_messages(node)
        )
        first_token: float | None = None
        text = ""
        for _ in range(4):  # tool-call rounds
            calls: list[ToolCall] = []
            if held is not None:
                chunks = held.chunks()
                held_now, held = held, None
            else:
                held_now = None
                self.usage["llm_calls"] += 1
                chunks = self.llm.stream(
                    messages,
                    model=self._model(node),
                    temperature=self._temperature(node),
                    tools=tools,
                    max_tokens=cap_for("reply"),
                )
            async for chunk in chunks:
                if chunk.text:
                    if first_token is None:
                        first_token = time.monotonic()
                    text += chunk.text
                    await self.emit("token", {"text": chunk.text})
                if chunk.tool_call:
                    calls.append(chunk.tool_call)
            if held_now is not None:
                messages = held_now.messages
            if not calls:
                break
            messages.append(
                {
                    "role": "assistant",
                    "content": text or None,
                    "tool_calls": [
                        {
                            "id": c.id,
                            "type": "function",
                            "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
                        }
                        for c in calls
                    ],
                }
            )
            for call in calls:
                result = await self._run_tool(call, node)
                messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
            if self.ended:
                break
        total = time.monotonic() - started
        text = text.strip()
        if text:
            self.history.append({"role": "assistant", "content": text})
            self.replies_in_node += 1
            await self.emit(
                "assistant_message",
                {
                    "text": text,
                    "node_id": node.id,
                    "voice": voice.model_dump(),
                    "llm": {
                        "ttft_ms": round(((first_token or time.monotonic()) - started) * 1000),
                        "total_ms": round(total * 1000),
                    },
                },
            )
        if self.ended:
            await self.emit("ended", {"outcome": self.outcome})
        elif self.goto:
            target, self.goto = self.goto, None
            await self._advance(target)

    async def _system_prompt(self, node: AgentStepNode) -> str:
        parts = [render(self.spec.settings.prompt, self.variables)]
        if node.data.prompt:
            parts.append("Current step: " + render(node.data.prompt, self.variables))
        known = {k: v for k, v in self._flat_vars().items() if v is not None}
        if known:
            parts.append("Known details: " + json.dumps(known))
        if self.recalled:
            parts.append("What you remember about this caller:\n- " + "\n- ".join(self.recalled))
        if node.data.auto_knowledge_top_k and self.search_knowledge:
            last_user = next(
                (m["content"] for m in reversed(self.history) if m["role"] == "user"), ""
            )
            if last_user:
                hits = await self._knowledge(last_user, node, node.data.auto_knowledge_top_k)
                if hits:
                    parts.append("Reference material:\n" + "\n---\n".join(h["text"] for h in hits))
        if self.summary:
            parts.append("Earlier in this conversation: " + self.summary)
        parts.append("Reply in plain spoken sentences: no markdown, lists or emoji.")
        return "\n\n".join(p for p in parts if p)

    def _tools(self, node: AgentStepNode) -> list[dict[str, Any]] | None:
        names = {t.name for t in self.spec.tools if t.kind == "builtin"}
        if node.data.tools is not None:
            names &= {t.name for t in node.data.tools if t.kind == "builtin"}
        if not self.search_knowledge:
            names.discard("search_knowledge")
        if not (self.recall_memory and self.spec.memory.enabled):
            names.discard("recall_memory")
        else:
            names.add("recall_memory")
        tools = [
            {"type": "function", "function": {"name": n, **self._builtin_spec(n)}}
            for n in sorted(names)
            if n in BUILTIN_TOOLS
        ]
        for _tool_id, tool in self._workspace_tools(node):
            description = tool.description or f"Call {tool.name}."
            tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": description,
                        "parameters": tool.parameters,
                    },
                }
            )
        return tools or None

    def _builtin_spec(self, name: str) -> dict[str, Any]:
        spec = BUILTIN_TOOLS[name]
        if name == "go_to_node":
            steps = ", ".join(f'"{label}"' for label in self._step_labels())
            return {**spec, "description": f"{spec['description']} Steps: {steps}."}
        if name == "set_variable":
            names = ", ".join(self.declared) or "none"
            return {**spec, "description": f"{spec['description']} Variables: {names}."}
        return spec

    def _step_labels(self) -> dict[str, str]:
        """Steps go_to_node may move to: label -> node id."""
        return {
            n.data.label: n.id
            for n in self.nodes.values()
            if not isinstance(n, StartNode) and hasattr(n.data, "label")
        }

    def _workspace_tools(self, node: AgentStepNode) -> list[tuple[str, WebhookTool]]:
        """Attached workspace tools available in this step (spec/tools FR-6)."""
        if not self.call_tool:
            return []
        ids = [t.tool_id for t in self.spec.tools if t.kind == "workspace"]
        if node.data.tools is not None:
            allowed = {t.tool_id for t in node.data.tools if t.kind == "workspace"}
            ids = [i for i in ids if i in allowed]
        return [(i, self.tools[i]) for i in ids if i in self.tools]

    async def _run_tool(self, call: ToolCall, node: AgentStepNode) -> str:
        if call.arguments_error:
            await self.emit(
                "error",
                {
                    "message": f"The LLM sent invalid arguments for {call.name}; "
                    "the tool was not run.",
                    "call": "tool_args",
                    "node_id": self.current,
                    "failure": "invalid",
                    "retried": False,
                    "fallback": "tool not run",
                },
            )
            return json.dumps(
                {
                    "error": f"Your arguments for {call.name} were not valid JSON. "
                    "Call the tool again with valid arguments."
                }
            )
        workspace = {t.name: (i, t) for i, t in self._workspace_tools(node)}
        if call.name in workspace:
            tool_id, tool = workspace[call.name]
            return await self._run_workspace_tool(call, tool_id, tool, node)
        await self._emit_tool_call({"name": call.name, "arguments": call.arguments})
        if call.name == "end_session":
            self.ended = True
            self.outcome = "ended_by_agent"
            result: Any = {"ok": True}
        elif call.name == "search_knowledge" and self.search_knowledge:
            result = await self._knowledge(str(call.arguments.get("query", "")), node, 4)
        elif call.name == "go_to_node":
            result = self._go_to(str(call.arguments.get("step", "")))
        elif call.name == "set_variable":
            result = await self._set_from_tool(
                call.arguments.get("name"), call.arguments.get("value")
            )
        elif call.name == "show_card":
            # live-chat FR-12: a valid card is shown; an invalid one goes back to the model only.
            card, problem = parse_card(call.arguments)
            if card is None:
                result = {"ok": False, "error": problem}
            else:
                await self.emit("card", {"card": card.model_dump(), "node_id": self.current})
                result = {"ok": True, "shown": True}
        elif call.name == "recall_memory" and self.recall_memory:
            result = await self.recall_memory(str(call.arguments.get("query", "")), 5)
            await self.emit("memory", {"recalled": [{"fact": f} for f in result]})
        else:
            result = {"error": f"Unknown tool {call.name}"}
        await self.emit("tool_result", {"name": call.name, "result": result})
        return json.dumps(result)

    async def _run_workspace_tool(
        self, call: ToolCall, tool_id: str, tool: WebhookTool, node: AgentStepNode
    ) -> str:
        """Validate, say the waiting line, call through the API, report (spec/tools FR-6, FR-9)."""
        assert self.call_tool
        ids = {"call_id": call.id, "name": tool.name, "tool_id": tool_id, "node_id": node.id}
        problems = argument_errors(tool, call.arguments)
        if problems:
            outcome: dict[str, Any] = {
                "ok": False,
                "status": "invalid",
                "error": "Arguments do not match the parameters: " + "; ".join(problems),
                "instruction": "Ask the caller for what is missing, then call again.",
            }
        elif self.usage["tool_calls"] >= MAX_TOOL_CALLS:
            outcome = {
                "ok": False,
                "status": "limit",
                "error": f"This conversation has used its {MAX_TOOL_CALLS} tool calls.",
            }
        else:
            outcome = {}
        if outcome:
            await self._emit_tool_call({**ids, "arguments": call.arguments, "mock": False})
            await self.emit("tool_result", {**ids, **outcome, "latency_ms": 0})
            return json.dumps(outcome)

        if tool.confirm:
            held = await self._confirmation(tool_id, tool, call.arguments, ids)
            if held is not None:
                return held

        if tool.wait_message:
            voice = (
                node.data.overrides.voice if node.data.overrides else None
            ) or self.spec.settings.voice
            await self._say(render(tool.wait_message, self.variables), voice=voice)
        mock = bool(tool.mock and tool.mock.enabled)
        await self._emit_tool_call({**ids, "arguments": call.arguments, "mock": mock})
        self.usage["tool_calls"] += 1
        result = await self.call_tool(tool_id, call.arguments, node.id)
        ok = bool(result.get("ok"))
        await self.emit(
            "tool_result",
            {
                **ids,
                "ok": ok,
                "status": result.get("status"),
                "latency_ms": result.get("latency_ms", 0),
                "mock": bool(result.get("mock", mock)),
                "result": _clip(result.get("body"), EVENT_RESULT_CHARS),
                "error": result.get("error"),
            },
        )
        if ok:
            reply: dict[str, Any] = {
                "ok": True,
                "status": result.get("status"),
                "result": _clip(result.get("body"), TOOL_RESULT_CHARS),
            }
        else:
            reply = {
                "ok": False,
                "status": result.get("status"),
                "error": result.get("error") or "The service returned an error.",
                "result": _clip(result.get("body"), TOOL_RESULT_CHARS // 4),
                "instruction": (
                    f'Tell the caller: "{tool.failure_message}"'
                    if tool.failure_message
                    else "Apologise that this could not be done right now and offer an alternative."
                )
                + " Do not invent a result.",
            }
        return json.dumps(reply, default=str)

    async def _confirmation(
        self, tool_id: str, tool: WebhookTool, arguments: dict[str, Any], ids: dict[str, Any]
    ) -> str | None:
        """None when the call may go ahead; otherwise the reply that holds it (spec/tools FR-8)."""
        canon = json.dumps(arguments, sort_keys=True)
        pending = self.pending_confirm.get(tool_id)
        if pending is None or pending["args"] != canon or pending["turn"] >= self.usage["turns"]:
            self.pending_confirm[tool_id] = {"args": canon, "turn": self.usage["turns"]}
            await self.emit("tool_confirm", {**ids, "arguments": arguments})
            details = ", ".join(f"{k}: {v}" for k, v in arguments.items())
            return json.dumps(
                {
                    "ok": False,
                    "status": "needs_confirmation",
                    "instruction": "Before doing this, read these details back to the caller in "
                    f"plain words and ask them to confirm: {details}. Call {tool.name} again "
                    "with the same details only after they say yes.",
                }
            )
        del self.pending_confirm[tool_id]
        if await self._caller_agreed():
            return None
        await self._emit_tool_call({**ids, "arguments": arguments, "mock": False})
        await self.emit("tool_result", {**ids, "ok": False, "status": "declined", "latency_ms": 0})
        return json.dumps(
            {
                "ok": False,
                "status": "declined",
                "instruction": "The caller did not agree, so it was not done. Ask what they "
                "would like instead.",
            }
        )

    async def _caller_agreed(self) -> bool:
        """One small model call: did the caller's latest reply clearly agree?"""
        result = await self._structured(
            "confirm",
            [
                {
                    "role": "system",
                    "content": "The agent read some details back and asked the caller to "
                    "confirm. Did the caller's latest reply clearly agree? Unclear means no.",
                },
                {"role": "user", "content": self._transcript(last=4)},
            ],
            {
                "type": "object",
                "properties": {"agreed": {"type": "boolean"}},
                "required": ["agreed"],
            },
            "treated as no",
        )
        if result is None:
            return False
        return result.get("agreed") is True

    def _go_to(self, step: str) -> dict[str, Any]:
        labels = self._step_labels()
        wanted = step.strip().lower()
        target = next((i for label, i in labels.items() if label.lower() == wanted), None)
        if target is None and step in self.nodes and not isinstance(self.nodes[step], StartNode):
            target = step
        if target is None:
            return {"ok": False, "error": f"No step called {step!r}.", "steps": list(labels)}
        self.goto = target
        return {"ok": True, "moving_to": step}

    async def _set_from_tool(self, name: Any, value: Any) -> dict[str, Any]:
        var = self.declared.get(str(name))
        if var is None:
            return {
                "ok": False,
                "error": f"No variable called {name!r}.",
                "variables": list(self.declared),
            }
        try:
            coerced = coerce(var, value)
        except ValueError as e:
            await self.emit(
                "variable_rejected", {"name": var.name, "value": value, "reason": str(e)}
            )
            return {"ok": False, "error": f"{var.name}: {e}"}
        await self._set_variable(var.name, coerced)
        return {"ok": True}

    async def _run_tool_node(self, node: ToolCallNode, hops: int) -> None:
        """Call a tool at a fixed point in the flow, map the result, route on tool.ok (FR-7)."""
        ref = node.data.tool
        tool_id = getattr(ref, "tool_id", None)
        tool = self.tools.get(tool_id) if tool_id else None
        ids = {
            "call_id": f"node-{node.id}-{self.usage['tool_calls']}",
            "node_id": node.id,
            "name": tool.name if tool else str(tool_id),
            "tool_id": tool_id,
        }
        arguments = {k: self._cel_value(expr) for k, expr in node.data.args.items()}
        arguments = {k: v for k, v in arguments.items() if v is not None}
        result: dict[str, Any]
        if tool is None or not self.call_tool:
            result = {"ok": False, "status": "error", "error": "This tool is not available."}
        elif problems := argument_errors(tool, arguments):
            result = {"ok": False, "status": "invalid", "error": "; ".join(problems)}
        elif self.usage["tool_calls"] >= MAX_TOOL_CALLS:
            result = {"ok": False, "status": "limit", "error": "Tool call limit reached."}
        else:
            if tool.wait_message:
                # Only raise the flag: a second wait message in a row follows the first one,
                # not the caller, and must not clear the reply the caller is still owed.
                self.reply_owed = self.reply_owed or (
                    bool(self.history) and self.history[-1]["role"] == "user"
                )
                await self._say(
                    render(tool.wait_message, self.variables), voice=self.spec.settings.voice
                )
            mock = bool(tool.mock and tool.mock.enabled)
            await self._emit_tool_call({**ids, "arguments": arguments, "mock": mock})
            self.usage["tool_calls"] += 1
            assert tool_id is not None
            result = await self.call_tool(tool_id, arguments, node.id)
            result.setdefault("mock", mock)
        if "mock" not in result:
            await self._emit_tool_call({**ids, "arguments": arguments, "mock": False})
        ok = bool(result.get("ok"))
        await self.emit(
            "tool_result",
            {
                **ids,
                "ok": ok,
                "status": result.get("status"),
                "latency_ms": result.get("latency_ms", 0),
                "mock": bool(result.get("mock")),
                "result": _clip(result.get("body"), EVENT_RESULT_CHARS),
                "error": result.get("error"),
            },
        )
        if ok:
            await self._map_result(node, result.get("body"))
        self.variables["tool"] = {"ok": ok, "status": result.get("status")}
        await self.emit("variable_set", {"name": "tool.ok", "value": ok})
        nxt = await self._take_edge(node)
        if nxt is None:
            await self.emit(
                "error", {"message": f"Tool call '{node.data.label}' had nowhere to go."}
            )
            await self.end("error")
        else:
            await self._advance(nxt, hops + 1)

    async def _map_result(self, node: ToolCallNode, body: Any) -> None:
        for name, path in node.data.result_map.items():
            var = self.declared.get(name)
            if var is None:
                continue
            try:
                matches = jsonpath(path).find(body)
            except (JsonPathParserError, JsonPathLexerError) as e:  # bad path: report, go on
                await self.emit(
                    "variable_rejected", {"name": name, "value": None, "reason": str(e)}
                )
                continue
            if not matches:
                await self.emit(
                    "variable_rejected",
                    {"name": name, "value": None, "reason": f"{path} not found"},
                )
                continue
            try:
                await self._set_variable(name, coerce(var, matches[0].value))
            except ValueError as e:
                await self.emit(
                    "variable_rejected", {"name": name, "value": matches[0].value, "reason": str(e)}
                )

    async def _knowledge(self, query: str, node: AgentStepNode, k: int) -> list[dict[str, Any]]:
        assert self.search_knowledge
        sources = (
            [r.source_id for r in node.data.knowledge] if node.data.knowledge is not None else None
        )
        hits = await self.search_knowledge(query, sources, k)
        await self.emit("knowledge", {"query": query, "results": hits})
        return hits

    # extraction ---------------------------------------------------------------------------------

    async def _run_extract(self, node: ExtractNode, hops: int = 0) -> None:
        wanted = [self.declared[n] for n in node.data.outputs if n in self.declared]
        missing = [v for v in wanted if get_var(self.variables, v.name) is None]
        if missing and any(m["role"] == "user" for m in self.history):
            schema = {
                "type": "object",
                "properties": {v.name: _json_type(v) for v in missing},
                "required": [v.name for v in missing],
            }
            messages = [
                {
                    "role": "system",
                    "content": "Fill in each field from what the caller has said. Today is "
                    f"{date.today():%A %Y-%m-%d}; turn dates like 'next Tuesday' into YYYY-MM-DD. "
                    "Use an empty string for anything the caller has not mentioned.",
                },
                {"role": "user", "content": self._transcript(last=12)},
            ]
            found = await self._structured("extract", messages, schema, "nothing extracted")
            if found is None:
                found = {}
            for var in missing:
                raw = found.get(var.name)
                if raw is None or raw == "":
                    continue
                if var.type == "object" and isinstance(raw, str):
                    with contextlib.suppress(json.JSONDecodeError):
                        raw = json.loads(raw)
                try:
                    await self._set_variable(var.name, coerce(var, raw))
                except ValueError as e:
                    await self.emit(
                        "variable_rejected", {"name": var.name, "value": raw, "reason": str(e)}
                    )
            missing = [v for v in wanted if get_var(self.variables, v.name) is None]
        if not missing:
            nxt = await self._take_edge(node)
            if nxt:
                await self._advance(nxt, hops + 1)
            return
        await self._ask_for(node, missing)

    async def _ask_for(self, node: ExtractNode, missing: list[VariableDef]) -> None:
        need = ", ".join(f"{v.name} ({v.description or v.type})" for v in missing)
        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": render(self.spec.settings.prompt, self.variables)
                + f"\n\nYou still need: {need}. "
                + render(node.data.instructions, self.variables)
                + " Ask for the next missing detail in one short spoken sentence.",
            },
            *self._history(),
        ]
        started = time.monotonic()
        first: float | None = None
        text = ""
        self.usage["llm_calls"] += 1
        async for chunk in self.llm.stream(
            messages, model=self._model(), temperature=0.4, max_tokens=cap_for("ask")
        ):
            if chunk.text:
                first = first or time.monotonic()
                text += chunk.text
                await self.emit("token", {"text": chunk.text})
        text = text.strip()
        self.history.append({"role": "assistant", "content": text})
        await self.emit(
            "assistant_message",
            {
                "text": text,
                "node_id": node.id,
                "voice": self.spec.settings.voice.model_dump(),
                "llm": {
                    "ttft_ms": round(((first or time.monotonic()) - started) * 1000),
                    "total_ms": round((time.monotonic() - started) * 1000),
                },
            },
        )

    # state helpers ------------------------------------------------------------------------------

    async def _set_variable(self, name: str, value: Any) -> None:
        set_var(self.variables, name, value)
        await self.emit("variable_set", {"name": name, "value": value})

    def _cel_value(self, expr: str) -> Any:
        try:
            program = _cel_env.program(_cel_env.compile(expr))
            value = program.evaluate({k: json_to_cel(v) for k, v in self.variables.items()})  # type: ignore[arg-type]
            return json.loads(json.dumps(value, default=str))
        except Exception:
            return None

    def _flat_vars(self) -> dict[str, Any]:
        return {name: get_var(self.variables, name) for name in self.declared}

    def _model(self, node: AgentStepNode | None = None) -> str | None:
        if (
            node
            and node.data.overrides
            and node.data.overrides.llm
            and node.data.overrides.llm.model
        ):
            return node.data.overrides.llm.model
        return self.spec.settings.llm.model or self.default_model

    def _temperature(self, node: AgentStepNode) -> float:
        if node.data.overrides and node.data.overrides.llm:
            return node.data.overrides.llm.temperature
        return self.spec.settings.llm.temperature

    def _history(self) -> list[dict[str, Any]]:
        return [{"role": m["role"], "content": m["content"]} for m in self.history]

    def _transcript(self, last: int) -> str:
        who = {"user": "Caller", "assistant": "Agent"}
        return "\n".join(f"{who[m['role']]}: {m['content']}" for m in self.history[-last:])

    async def _compact_history(self) -> None:
        """Keep the conversation within the token budget by summarising the oldest half (FR-14)."""
        budget = self.spec.settings.history_token_budget
        total = sum(estimate_tokens(m["content"]) for m in self.history) + estimate_tokens(
            self.summary
        )
        if total <= budget or len(self.history) < 4:
            return
        cut = len(self.history) // 2
        old, self.history = self.history[:cut], self.history[cut:]
        text = "\n".join(f"{m['role']}: {m['content']}" for m in old)
        result = await self._structured(
            "summary",
            [
                {
                    "role": "system",
                    "content": "Summarise this earlier part of a phone call in under 80 words, "
                    "keeping names, numbers, dates and decisions.",
                },
                {"role": "user", "content": (self.summary + "\n" + text).strip()},
            ],
            {
                "type": "object",
                "properties": {"summary": {"type": "string"}},
                "required": ["summary"],
            },
            "kept the raw history",
        )
        if result is None:
            self.summary = (self.summary + " " + text)[-2000:]
        else:
            self.summary = str(result.get("summary", ""))[:2000]
        await self.emit("summary", {"summary": self.summary, "dropped_messages": cut})
