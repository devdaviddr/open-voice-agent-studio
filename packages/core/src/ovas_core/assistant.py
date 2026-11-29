"""Graph operations for the builder assistant (spec/builder-assistant FR-5, FR-7, FR-8; ADR-0021).

The assistant never edits a draft directly. It returns operations; `apply_ops` applies them to a
copy, `layout_new_nodes` places what was added without moving anything else, and the caller
validates the result and shows it as a proposal. Pure code: no LLM, no database.
"""

import re
from collections.abc import Mapping
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from ovas_core.spec import (
    AgentSpec,
    CelCondition,
    ElseCondition,
    KnowledgeRef,
    LlmCondition,
    Node,
    ToolRef,
    VariableDef,
)
from ovas_core.tools import WebhookTool

PREFIX = "ast-"
DRAFT_PREFIX = "draft:"  # tool refs to tools drafted in the same proposal, rewritten on accept
COLUMN = 320  # px between columns (plan DD-3)
ROW = 140  # px between rows
NODE_W, NODE_H, GAP = 240, 120, 20  # canvas node box used for overlap checks

Condition = Annotated[LlmCondition | CelCondition | ElseCondition, Field(discriminator="kind")]


class _Op(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AddNode(_Op):
    op: Literal["add_node"] = "add_node"
    node: Node


class UpdateNode(_Op):
    op: Literal["update_node"] = "update_node"
    id: str
    data: dict[str, Any] = Field(description="Fields of the node's data to change")


class RemoveNode(_Op):
    op: Literal["remove_node"] = "remove_node"
    id: str


class NewEdge(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str | None = None
    source: str
    target: str
    order: int | None = None
    condition: Condition | None = None


class Connect(_Op):
    op: Literal["connect"] = "connect"
    edge: NewEdge


class UpdateEdge(_Op):
    """Fields left out stay as they are; `condition: null` makes the edge unconditional."""

    op: Literal["update_edge"] = "update_edge"
    id: str
    condition: Condition | None = None
    order: int | None = None


class Disconnect(_Op):
    op: Literal["disconnect"] = "disconnect"
    id: str


class SetSettings(_Op):
    op: Literal["set_settings"] = "set_settings"
    settings: dict[str, Any]


class UpsertVariable(_Op):
    op: Literal["upsert_variable"] = "upsert_variable"
    variable: VariableDef


class RemoveVariable(_Op):
    op: Literal["remove_variable"] = "remove_variable"
    name: str


class AttachKnowledge(_Op):
    op: Literal["attach_knowledge"] = "attach_knowledge"
    source_id: str


class AttachTool(_Op):
    op: Literal["attach_tool"] = "attach_tool"
    tool: ToolRef


class DraftTool(_Op):
    """A new workspace tool, created only when the proposal is accepted (no secret values)."""

    op: Literal["draft_tool"] = "draft_tool"
    tool: WebhookTool


class AddToolFromTemplate(_Op):
    """A gallery template as a new workspace tool, created only on accept (integrations FR-8).

    The tool is referenced as "draft:<name>" (attached when `attach` is true, and usable in Tool
    call nodes and step tool lists) until the accept endpoint swaps in the created id.
    """

    op: Literal["add_tool_from_template"] = "add_tool_from_template"
    template: str = Field(description="A gallery template id")
    name: str | None = Field(
        default=None, description="The tool's name; the template's if left out"
    )
    attach: bool = Field(default=False, description="Attach the tool to the agent")


Op = Annotated[
    AddNode
    | UpdateNode
    | RemoveNode
    | Connect
    | UpdateEdge
    | Disconnect
    | SetSettings
    | UpsertVariable
    | RemoveVariable
    | AttachKnowledge
    | AttachTool
    | DraftTool
    | AddToolFromTemplate,
    Field(discriminator="op"),
]
OPS = TypeAdapter(list[Op])
_NODE = TypeAdapter(Node)


class ApplyResult(BaseModel):
    spec: AgentSpec
    errors: list[str] = []  # one line per skipped operation, fit to send back to the LLM
    added: list[str] = []  # node ids created, after renaming
    id_map: dict[str, str] = {}  # requested node id -> id used
    drafted_tools: list[WebhookTool] = []
    summary: list[str] = []  # plain-language change list for the review panel


class OpError(Exception):
    pass


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "node"


def _label(node: dict[str, Any]) -> str:
    data = node.get("data") or {}
    return str(data.get("label") or data.get("text") or node["type"])[:60]


def _kind(node: dict[str, Any]) -> str:
    return str(node["type"]).replace("_", " ").capitalize()


class _Draft:
    """A mutable copy of the spec with lookups, so operations stay small."""

    def __init__(self, spec: AgentSpec) -> None:
        self.doc = spec.model_dump(mode="json")
        self.nodes: list[dict[str, Any]] = self.doc["graph"]["nodes"]
        self.edges: list[dict[str, Any]] = self.doc["graph"]["edges"]
        self.id_map: dict[str, str] = {}
        self.templates: Mapping[str, WebhookTool] = {}

    def node(self, ref: str) -> dict[str, Any]:
        real = self.id_map.get(ref, ref)
        found = next((n for n in self.nodes if n["id"] == real), None)
        if found is None:
            raise OpError(f"there is no node {ref!r}")
        return found

    def edge(self, ref: str) -> dict[str, Any]:
        found = next((e for e in self.edges if e["id"] == ref), None)
        if found is None:
            raise OpError(f"there is no edge {ref!r}")
        return found

    def free_node_id(self, wanted: str) -> str:
        base = wanted if wanted.startswith(PREFIX) else PREFIX + _slug(wanted)
        taken = {n["id"] for n in self.nodes}
        candidate, n = base, 2
        while candidate in taken:
            candidate, n = f"{base}-{n}", n + 1
        return candidate

    def free_edge_id(self, source: str, target: str) -> str:
        taken = {e["id"] for e in self.edges}
        base = f"e-{source}-{target}"
        candidate, n = base, 2
        while candidate in taken:
            candidate, n = f"{base}-{n}", n + 1
        return candidate


def apply_ops(
    spec: AgentSpec, ops: list[Op], templates: Mapping[str, WebhookTool] | None = None
) -> ApplyResult:
    """Apply operations to a copy of `spec`. Failing operations are skipped and reported.

    `templates` maps gallery template ids to their tool definitions, for add_tool_from_template.
    """
    d = _Draft(spec)
    d.templates = templates or {}
    errors: list[str] = []
    added: list[str] = []
    drafted: list[WebhookTool] = []
    summary: list[str] = []

    for i, op in enumerate(ops, start=1):
        try:
            line = _apply(d, op, added, drafted)
        except OpError as e:
            errors.append(f"operation {i} ({op.op}): {e}")
            continue
        if line:
            summary.append(line)

    layout_new_nodes(d.nodes, d.edges, added)
    try:
        result = AgentSpec.model_validate(d.doc)
    except ValidationError as e:
        errors.append(f"the result is not a valid agent: {e.errors()[0]['msg']}")
        result = spec
    return ApplyResult(
        spec=result,
        errors=errors,
        added=added,
        id_map=d.id_map,
        drafted_tools=drafted,
        summary=summary,
    )


def _apply(d: _Draft, op: Op, added: list[str], drafted: list[WebhookTool]) -> str | None:
    match op:
        case AddNode(node=node):
            data = node.model_dump(mode="json")
            if data["type"] == "start" and any(n["type"] == "start" for n in d.nodes):
                raise OpError("the agent already has a Start node")
            requested = data["id"]
            if any(n["id"] == requested for n in d.nodes):
                raise OpError(
                    f"id {requested!r} is already used; pick a new id starting with {PREFIX}"
                )
            data["id"] = d.free_node_id(requested)
            d.id_map[requested] = data["id"]
            d.nodes.append(data)
            added.append(data["id"])
            return f"Added {_kind(data)} '{_label(data)}'"
        case UpdateNode(id=ref, data=patch):
            node = d.node(ref)
            if not patch:
                raise OpError("nothing to change")
            merged = {**node, "data": {**node["data"], **patch}}
            try:
                checked = _NODE.validate_python(merged).model_dump(mode="json")
            except ValidationError as e:
                raise OpError(
                    f"invalid data: {e.errors()[0]['msg']} at {e.errors()[0]['loc']}"
                ) from e
            node["data"] = checked["data"]
            return f"Changed {_kind(node)} '{_label(node)}' ({', '.join(sorted(patch))})"
        case RemoveNode(id=ref):
            node = d.node(ref)
            if node["type"] == "start":
                raise OpError("the Start node cannot be removed")
            d.nodes.remove(node)
            d.edges[:] = [e for e in d.edges if node["id"] not in (e["source"], e["target"])]
            return f"Removed {_kind(node)} '{_label(node)}'"
        case Connect(edge=edge):
            source, target = d.node(edge.source), d.node(edge.target)
            edge_id = edge.id if edge.id and edge.id not in {e["id"] for e in d.edges} else None
            order = edge.order
            if order is None:
                order = 1 + max(
                    (e["order"] for e in d.edges if e["source"] == source["id"]), default=0
                )
            d.edges.append(
                {
                    "id": edge_id or d.free_edge_id(source["id"], target["id"]),
                    "source": source["id"],
                    "target": target["id"],
                    "order": order,
                    "condition": edge.condition.model_dump(mode="json") if edge.condition else None,
                }
            )
            return f"Connected '{_label(source)}' to '{_label(target)}'"
        case UpdateEdge(id=ref):
            edge = d.edge(ref)
            if "condition" in op.model_fields_set:
                edge["condition"] = op.condition.model_dump(mode="json") if op.condition else None
            if op.order is not None:
                edge["order"] = op.order
            return f"Changed the edge from '{_label(d.node(edge['source']))}'"
        case Disconnect(id=ref):
            edge = d.edge(ref)
            d.edges.remove(edge)
            return f"Removed the edge from '{_label(d.node(edge['source']))}'"
        case SetSettings(settings=patch):
            current = d.doc["settings"]
            for key, value in patch.items():
                if key not in current:
                    raise OpError(f"there is no setting {key!r}")
                if isinstance(value, dict) and isinstance(current[key], dict):
                    current[key] = {**current[key], **value}
                else:
                    current[key] = value
            return f"Changed settings ({', '.join(sorted(patch))})"
        case UpsertVariable(variable=var):
            data = var.model_dump(mode="json")
            existing = next((v for v in d.doc["variables"] if v["name"] == var.name), None)
            if existing:
                existing.update(data)
                return f"Changed variable {var.name}"
            d.doc["variables"].append(data)
            return f"Added variable {var.name}"
        case RemoveVariable(name=name):
            before = len(d.doc["variables"])
            d.doc["variables"] = [v for v in d.doc["variables"] if v["name"] != name]
            if len(d.doc["variables"]) == before:
                raise OpError(f"there is no variable {name!r}")
            return f"Removed variable {name}"
        case AttachKnowledge(source_id=source_id):
            if any(k["source_id"] == source_id for k in d.doc["knowledge"]):
                return None
            d.doc["knowledge"].append(KnowledgeRef(source_id=source_id).model_dump())
            return "Attached a document"
        case AttachTool(tool=ref):
            data = ref.model_dump(mode="json")
            if data not in d.doc["tools"]:
                d.doc["tools"].append(data)
                return f"Attached tool {data.get('name') or data.get('tool_id')}"
            return None
        case DraftTool(tool=tool):
            _check_draft_name(drafted, tool.name)
            drafted.append(tool)
            return f"Drafted a new tool {tool.name}"
        case AddToolFromTemplate(template=template_id, name=name, attach=attach):
            template = d.templates.get(template_id)
            if template is None:
                raise OpError(
                    f"there is no template {template_id!r}; use one of the listed template ids"
                )
            tool = template
            if name and name != template.name:
                try:
                    tool = WebhookTool.model_validate({**template.model_dump(), "name": name})
                except ValidationError as e:
                    raise OpError(f"invalid tool name {name!r}: {e.errors()[0]['msg']}") from e
            _check_draft_name(drafted, tool.name)
            drafted.append(tool)
            if not attach:
                return f"Added a new tool {tool.name} from the {template_id} template"
            ref = {"kind": "workspace", "tool_id": DRAFT_PREFIX + tool.name}
            if ref not in d.doc["tools"]:
                d.doc["tools"].append(ref)
            return f"Added and attached a new tool {tool.name} from the {template_id} template"
    raise OpError(f"unknown operation {op.op}")


def _check_draft_name(drafted: list[WebhookTool], name: str) -> None:
    if any(t.name == name for t in drafted):
        raise OpError(f"a tool named {name!r} is already drafted; give it another name")


def draft_refs(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Every workspace tool ref in a spec document (agent tools, step tool lists, Tool call nodes).

    The returned dicts are the spec's own, so callers can rewrite "draft:<name>" ids in place.
    """
    refs = [t for t in spec.get("tools", []) if t.get("kind") == "workspace"]
    for node in spec.get("graph", {}).get("nodes", []):
        data = node.get("data") or {}
        if node.get("type") == "agent_step":
            refs += [t for t in data.get("tools") or [] if t.get("kind") == "workspace"]
        elif (
            node.get("type") == "tool_call" and (data.get("tool") or {}).get("kind") == "workspace"
        ):
            refs.append(data["tool"])
    return refs


def _box(node: dict[str, Any]) -> tuple[float, float, float, float]:
    x, y = node["position"]["x"], node["position"]["y"]
    return x - GAP, y - GAP, x + NODE_W + GAP, y + NODE_H + GAP


def _overlaps(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def layout_new_nodes(
    nodes: list[dict[str, Any]], edges: list[dict[str, Any]], new_ids: list[str]
) -> None:
    """Place new nodes beside a neighbour, in the first free row; never move existing nodes."""
    new = set(new_ids)
    placed = [n for n in nodes if n["id"] not in new]
    by_id = {n["id"]: n for n in nodes}
    for node_id in new_ids:
        node = by_id[node_id]
        placed_ids = {p["id"] for p in placed}
        parent = next(
            (
                by_id[e["source"]]
                for e in edges
                if e["target"] == node_id and e["source"] in placed_ids
            ),
            None,
        )
        child = next(
            (
                by_id[e["target"]]
                for e in edges
                if e["source"] == node_id and e["target"] in placed_ids
            ),
            None,
        )
        if parent:
            x, y = parent["position"]["x"] + COLUMN, parent["position"]["y"]
        elif child:
            x, y = child["position"]["x"] - COLUMN, child["position"]["y"]
        elif placed:
            x = max(p["position"]["x"] for p in placed) + COLUMN
            y = min(p["position"]["y"] for p in placed)
        else:
            x, y = 0, 0
        for step in range(200):  # 0, +1, -1, +2, -2 rows …
            offset = ((step + 1) // 2) * (1 if step % 2 else -1) * ROW
            node["position"] = {"x": x, "y": y + offset}
            if not any(_overlaps(_box(node), _box(p)) for p in placed):
                break
        placed.append(node)
