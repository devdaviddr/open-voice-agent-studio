"""The builder assistant's turn loop (spec/builder-assistant FR-2–FR-7, ADR-0021).

One turn: the LLM answers with structured output (a message, quick replies, an optional plan and
optional graph operations); operations are applied to a copy of the draft, laid out and validated;
problems the operations introduced go back to the LLM for up to three repairs; the result becomes
a proposal the user reviews. The draft itself is never changed here.
"""

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import ValidationError

from ovas_core.assistant import DRAFT_PREFIX, OPS, apply_ops, draft_refs
from ovas_core.spec import AgentSpec
from ovas_core.tools import CONNECTION_PROVIDERS, WebhookTool
from ovas_core.validate import Issue, validate

log = logging.getLogger("ovas.runtime.assistant")

MAX_REPAIRS = 3
PROVIDER_TITLES = {"google": "Google", "notion": "Notion", "obsidian": "Obsidian"}
PROMPT_CHARS = 300  # long prompts are cut in the compact draft (plan §6)


class JsonLlm(Protocol):
    async def json(
        self, messages: list[dict[str, Any]], *, model: str | None, schema: dict[str, Any]
    ) -> dict[str, Any]: ...


TURN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "message": {"type": "string"},
        "quick_replies": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
        "plan": {
            "type": "object",
            "properties": {
                "steps": {"type": "array", "items": {"type": "string"}},
                "variables": {"type": "array", "items": {"type": "string"}},
                "uses": {"type": "array", "items": {"type": "string"}},
            },
        },
        "ops": {"type": "array", "items": {"type": "object"}},
    },
    "required": ["message"],
}

RULES = """You are the builder assistant in Open Voice Agent Studio. You help the user design a
voice agent as a conversation workflow, and you change it only by proposing graph operations that
the user reviews. Reply in short, plain sentences.

The workflow:
- Nodes: start (exactly one; says the first message), agent_step (a stretch of conversation with
  its own "prompt"), extract (fills declared variables listed in "outputs"; silent), router (picks
  the next step from conditions; silent; needs an else edge), tool_call (calls a workspace tool;
  sets tool.ok; needs an else edge), end (says goodbye; "outcome" tags the call), note (a comment).
- Edges go from source to target, checked in "order". A condition is {"kind":"llm","text":"the
  caller wants to book"}, {"kind":"cel","expr":"caller.age >= 18"} or {"kind":"else"}; null means
  always (after the step has replied once).
- Variables are typed (string, number, boolean, date, email, enum, object) with dotted names such
  as caller.email, used in prompts as {{caller.email}}.

Node "data" fields, by type (use only these):
- start: first_message
- agent_step: label, prompt (a step does not collect variables; add an extract node for that)
- extract: label, instructions, outputs (a list of declared variable names)
- router: label
- tool_call: label, tool {"kind":"workspace","tool_id":"…"}, args {param: expression},
  result_map {variable: "$.json.path"}
- end: label, message, outcome
- note: text
A variable is {"name":"pizza.size","type":"enum","enum":["small","medium","large"],
"description":"…"}; "enum" (the list of allowed values) is required for type enum.

Operations (a JSON list in "ops"):
- {"op":"add_node","node":{"id":"ast-billing","type":"agent_step","position":{"x":0,"y":0},
   "data":{"label":"Billing","prompt":"Help with bills."}}}  (new ids start with ast-; the
   position is ignored and laid out for you)
- {"op":"update_node","id":"collect","data":{"outputs":["caller.name","caller.email"]}}
  (only the fields you give change; lists are replaced whole)
- {"op":"remove_node","id":"ast-old"}
- {"op":"connect","edge":{"source":"triage","target":"ast-billing",
   "condition":{"kind":"llm","text":"the caller has a billing question"}}}
- {"op":"update_edge","id":"e-1","condition":{"kind":"else"}}   {"op":"disconnect","id":"e-1"}
- {"op":"set_settings","settings":{"prompt":"…","first_message":"…"}}
- {"op":"upsert_variable","variable":{"name":"caller.email","type":"email","description":"…"}}
- {"op":"remove_variable","name":"caller.fax"}
- {"op":"attach_knowledge","source_id":"<document id>"}
- {"op":"attach_tool","tool":{"kind":"workspace","tool_id":"<tool id>"}}
- {"op":"add_tool_from_template","template":"<template id>","attach":true}
  (adds a gallery template as a new tool, created when the user accepts; "attach" also gives it
  to the agent; "name" is optional and renames it. Until then refer to it as
  {"kind":"workspace","tool_id":"draft:<tool_name>"} in tool_call nodes and step tool lists.
  For Gmail, Google Calendar, Notion, Obsidian and the other listed services always use a
  template: never write those tools yourself.)

Tool call nodes: "args" maps each parameter to an expression over variables, such as
"caller.name" or "'Phone call'" (quote fixed text); "result_map" maps a variable to a JSON path
in the response, such as "$.id". Leave the node by an edge with a null condition (or add an
{"kind":"else"} edge) so the flow continues when the call fails.

Rules:
- Make the smallest change that does what the user asked. Never touch unrelated nodes.
- Use the ids from the current draft exactly. Every step must be reachable from start and able to
  reach an end.
- Never invent document, tool or template ids; use only those listed.
- Some tools need a connection (Google, Notion or Obsidian) that only the workspace owner can
  make, in Settings. You cannot connect anything yourself. If what you propose needs a
  connection that is not "connected", say so in "message" (for example "Notion is not connected
  yet; connect it in Settings → Connections").
- Put operations in "ops" only when you are proposing a change; otherwise leave "ops" out.
- "quick_replies" are up to four short answers the user can tap.
- When you mention a step, write its id in double brackets, like [[triage]]; the studio turns it
  into a link to that step.
- If asked to explain the flow, walk through every reachable step in order, in plain words, and
  propose no changes."""

INTERVIEW = """This agent is new. Before building, interview the user: ask ONE question per reply
(at most eight in total) about its purpose, who calls, what to collect, where the conversation
branches, how calls end, tone, and documents or tools. Always include "You decide" in
quick_replies. Never ask a question you have already asked; each reply moves to a new topic.
When you know enough, reply with a "plan" (steps, variables, uses) and ask the user to confirm it.
Do not send "ops" until the user has confirmed a plan."""

MAX_QUESTIONS = 8
YOU_DECIDE = (
    "You decide. Choose a sensible answer to your last question yourself, say in one short "
    "sentence what you chose, then ask about a different topic, or give the plan if you know "
    "enough."
)

BUILD = """The user has confirmed the plan. Build it now with "ops", starting from the current
draft (reuse its start, end and step nodes where they fit)."""


@dataclass
class TurnResult:
    message: str
    quick_replies: list[str] = field(default_factory=list)
    plan: dict[str, Any] | None = None
    proposal: dict[str, Any] | None = None
    state: str | None = None
    attempts: int = 0


def compact_draft(draft: dict[str, Any]) -> dict[str, Any]:
    """The draft without positions, with long prompts cut (plan §6)."""

    def cut(text: Any) -> Any:
        if isinstance(text, str) and len(text) > PROMPT_CHARS:
            return text[:PROMPT_CHARS] + "…"
        return text

    nodes = []
    for n in draft.get("graph", {}).get("nodes", []):
        data = {k: cut(v) for k, v in (n.get("data") or {}).items() if v not in (None, [], {})}
        nodes.append({"id": n["id"], "type": n["type"], "data": data})
    settings = draft.get("settings", {})
    return {
        "settings": {k: cut(settings.get(k)) for k in ("prompt", "first_message")},
        "variables": draft.get("variables", []),
        "nodes": nodes,
        "edges": [
            {k: e.get(k) for k in ("id", "source", "target", "order", "condition")}
            for e in draft.get("graph", {}).get("edges", [])
        ],
        "knowledge": draft.get("knowledge", []),
        "tools": draft.get("tools", []),
    }


def system_prompt(ctx: dict[str, Any]) -> str:
    parts = [RULES]
    if ctx["state"] == "interviewing":
        parts.append(INTERVIEW)
        asked = _asked(ctx)
        if asked >= MAX_QUESTIONS:
            parts.append(
                f'You have asked {asked} questions, the limit. Reply now with the "plan" and ask '
                "the user to confirm it; ask nothing else."
            )
        else:
            parts.append(f"You have asked {asked} of at most {MAX_QUESTIONS} questions so far.")
    elif ctx["state"] == "planned":
        parts.append(BUILD)
    parts.append(
        "Documents you may attach: "
        + (json.dumps([{"id": d["id"], "name": d["name"]} for d in ctx["documents"]]) or "none")
    )
    parts.append(
        "Connections: "
        + (
            ", ".join(f"{c['provider']} {c['status']}" for c in ctx.get("connections", []))
            or "none"
        )
    )
    parts.append(
        "Gallery templates (add with add_tool_from_template): "
        + json.dumps([_template_line(t) for t in ctx.get("templates", [])])
    )
    parts.append(
        "Workspace tools you may attach: "
        + json.dumps(
            [
                {
                    "id": t["id"],
                    "name": t["name"],
                    "description": t["description"],
                    **({"connection": t["connection"]} if t.get("connection") else {}),
                }
                for t in ctx["tools"]
            ]
        )
    )
    parts.append(
        f'Agent "{ctx["agent_name"]}". Current draft:\n' + json.dumps(compact_draft(ctx["draft"]))
    )
    return "\n\n".join(parts)


def _template_line(t: dict[str, Any]) -> dict[str, Any]:
    """A gallery template for the prompt: what it does, what it needs, its parameters."""
    params = t.get("parameters") or {}
    line: dict[str, Any] = {
        "id": t["id"],
        "tool_name": t["tool_name"],
        "service": t["service"],
        "title": t["title"],
        "parameters": {
            name: str(p.get("description", "")) if isinstance(p, dict) else ""
            for name, p in (params.get("properties") or {}).items()
        },
        "required": params.get("required", []),
    }
    if t.get("connection"):
        line["connection"] = t["connection"]
    return line


def template_tools(ctx: dict[str, Any]) -> dict[str, WebhookTool]:
    """The templates' tool definitions for apply_ops; an unreadable one is left out and logged."""
    out: dict[str, WebhookTool] = {}
    for template_id, definition in (ctx.get("template_tools") or {}).items():
        try:
            out[template_id] = WebhookTool.model_validate(definition)
        except ValidationError:
            log.warning("template %s has an invalid definition; skipped", template_id)
    return out


def needs_connections(
    ctx: dict[str, Any], spec: AgentSpec, drafted: list[WebhookTool]
) -> list[str]:
    """Providers the proposal's tools use that are not connected (integrations FR-9)."""
    by_id = {t["id"]: t.get("connection") for t in ctx["tools"]}
    wanted = {t.auth.connection for t in drafted if t.auth}
    wanted |= {
        c for ref in draft_refs(spec.model_dump(mode="json")) if (c := by_id.get(ref["tool_id"]))
    }
    connected = {c["provider"] for c in ctx.get("connections", []) if c["status"] == "connected"}
    return [p for p in CONNECTION_PROVIDERS if p in wanted and p not in connected]


def connection_note(ctx: dict[str, Any], missing: list[str]) -> str:
    """Say what still needs connecting, matching the studio's card: a provider whose status is
    needs_reconnect needs reconnecting, not connecting."""
    status = {c["provider"]: c["status"] for c in ctx.get("connections", [])}
    parts = [
        f"{PROVIDER_TITLES[p]} needs reconnecting"
        if status.get(p) == "needs_reconnect"
        else f"{PROVIDER_TITLES[p]} is not connected yet"
        for p in missing
    ]
    return "; ".join(parts) + ". The workspace owner can fix this in Settings → Connections."


def _history(ctx: dict[str, Any], limit: int = 20) -> list[dict[str, str]]:
    out = []
    for m in ctx["messages"][-limit:]:
        text = m.get("text", "")
        if m.get("plan"):
            text += "\nPlan: " + json.dumps(m["plan"])
        out.append({"role": "assistant" if m["role"] == "assistant" else "user", "content": text})
    return out


def _asked(ctx: dict[str, Any]) -> int:
    return sum(1 for m in ctx["messages"] if m.get("role") == "assistant")


def _normalise(raw_ops: list[Any]) -> list[Any]:
    """Fix the commonest harmless slips before validation: "values" for an enum's "enum"."""
    for op in raw_ops:
        var = op.get("variable") if isinstance(op, dict) else None
        if isinstance(var, dict) and "values" in var and "enum" not in var:
            var["enum"] = var.pop("values")
    return raw_ops


def _key(issue: Issue) -> tuple[str, str | None, str | None]:
    return issue.code, issue.node_id, issue.edge_id


async def run_turn(llm: JsonLlm, ctx: dict[str, Any], user_text: str) -> TurnResult:
    said = user_text
    if ctx["state"] == "interviewing" and user_text.strip().rstrip(".!").lower() == "you decide":
        said = YOU_DECIDE  # a bare "You decide" reads as no answer to small models
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt(ctx)},
        *_history(ctx),
        {"role": "user", "content": said},
    ]
    base = AgentSpec.model_validate(ctx["draft"])
    known_k, known_t = ctx["knowledge_ids"], ctx["tool_ids"]
    before = {_key(i) for i in validate(base, known_k, known_t)}
    templates = template_tools(ctx)

    at_limit = ctx["state"] == "interviewing" and _asked(ctx) >= MAX_QUESTIONS
    schema = {**TURN_SCHEMA, "required": ["message", "plan"]} if at_limit else TURN_SCHEMA
    reply = await llm.json(messages, model=None, schema=schema)
    result = TurnResult(
        message=str(reply.get("message") or ""),
        quick_replies=[str(q) for q in (reply.get("quick_replies") or [])][:4],
        plan=reply.get("plan") if isinstance(reply.get("plan"), dict) else None,
        attempts=1,
    )
    if result.plan:
        result.state = "planned"
    raw_ops = reply.get("ops") or []
    if ctx["state"] == "interviewing" and raw_ops and not result.plan:
        raw_ops = []  # FR-3: nothing is proposed before a plan is confirmed
    if not raw_ops:
        return result

    ops: list[Any] = []
    applied = None
    issues: list[Issue] = []
    for attempt in range(MAX_REPAIRS + 1):
        problems: list[str] = []
        try:
            ops = OPS.validate_python(_normalise(raw_ops))
        except ValidationError as e:
            ops = []
            problems = [
                f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors()[:8]
            ]
        applied = apply_ops(base, ops, templates) if ops else None
        issues = []
        if applied:
            problems += applied.errors
            drafted = [DRAFT_PREFIX + t.name for t in applied.drafted_tools]
            issues = [
                i
                for i in validate(applied.spec, known_k, [*known_t, *drafted])
                if i.severity == "error" and _key(i) not in before
            ]
            problems += [
                f"{i.code}: {i.message} (node {i.node_id}, edge {i.edge_id})" for i in issues
            ]
        if not problems or attempt == MAX_REPAIRS:
            break
        messages += [
            {
                "role": "assistant",
                "content": json.dumps({"message": result.message, "ops": raw_ops}),
            },
            {
                "role": "user",
                "content": "These problems remain after applying your operations:\n- "
                + "\n- ".join(problems)
                + '\nReturn the full corrected list of operations in "ops".',
            },
        ]
        repaired = await llm.json(messages, model=None, schema=TURN_SCHEMA)
        result.attempts += 1
        raw_ops = repaired.get("ops") or raw_ops

    if applied is None:
        result.message += "\n\n(I could not form a valid change. Could you rephrase?)"
        return result
    missing = needs_connections(ctx, applied.spec, applied.drafted_tools)
    result.proposal = {
        "base_revision": ctx["revision"],
        "ops": [o.model_dump(mode="json") for o in ops],
        "spec": applied.spec.model_dump(mode="json"),
        "issues": [i.model_dump(mode="json") for i in issues],
        "summary": applied.summary,
        "drafted_tools": [t.model_dump(mode="json") for t in applied.drafted_tools],
        "needs_connections": missing,
    }
    said = result.message.lower()
    if missing and "not connected" not in said and "reconnect" not in said:
        result.message += "\n\n" + connection_note(ctx, missing)
    if issues or applied.errors:
        result.message += "\n\n(Some problems remain in this proposal; they are listed with it.)"
    if ctx["state"] in ("interviewing", "planned"):
        result.state = "editing"
    return result
