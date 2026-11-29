"""Builder assistant graph operations (spec/builder-assistant FR-5, FR-7, FR-8)."""

import pytest

from ovas_core.assistant import (
    COLUMN,
    OPS,
    _box,
    _overlaps,
    apply_ops,
    draft_refs,
)
from ovas_core.spec import blank_spec
from ovas_core.templates import receptionist
from ovas_core.tools import WebhookTool
from ovas_core.validate import validate


def ops(*raw):
    return OPS.validate_python(list(raw))


def nodes_by_id(spec):
    return {n.id: n.model_dump(mode="json") for n in spec.graph.nodes}


def test_collect_email_changes_only_what_it_must():  # builder-assistant AC-6
    before = receptionist()
    result = apply_ops(
        before,
        ops(
            {
                "op": "upsert_variable",
                "variable": {"name": "caller.email", "type": "email", "description": "Email"},
            },
            {
                "op": "update_node",
                "id": "collect",
                "data": {
                    "outputs": [
                        "caller.name",
                        "caller.phone",
                        "caller.email",
                        "preferred_date",
                        "appointment_type",
                    ]
                },
            },
        ),
    )
    assert result.errors == []
    old, new = nodes_by_id(before), nodes_by_id(result.spec)
    assert old.keys() == new.keys()
    changed = [i for i in old if old[i] != new[i]]
    assert changed == ["collect"]
    assert new["collect"]["position"] == old["collect"]["position"]
    assert "caller.email" in new["collect"]["data"]["outputs"]
    assert result.spec.graph.edges == before.graph.edges
    assert [v.name for v in result.spec.variables][-1] == "caller.email"
    assert result.summary == [
        "Added variable caller.email",
        "Changed Extract 'Collect details' (outputs)",
    ]
    assert validate(result.spec) == validate(before)


def test_new_nodes_never_overlap_and_existing_never_move():  # builder-assistant AC-7
    before = receptionist()
    step = {
        "type": "agent_step",
        "position": {"x": 0, "y": 0},
        "data": {"label": "Billing", "prompt": "Help with bills."},
    }
    result = apply_ops(
        before,
        ops(
            {"op": "add_node", "node": {**step, "id": "ast-billing"}},
            {
                "op": "add_node",
                "node": {**step, "id": "ast-refunds", "data": {**step["data"], "label": "Refunds"}},
            },
            {
                "op": "add_node",
                "node": {**step, "id": "ast-loose", "data": {**step["data"], "label": "Loose"}},
            },
            {
                "op": "connect",
                "edge": {
                    "source": "triage",
                    "target": "ast-billing",
                    "condition": {"kind": "llm", "text": "billing question"},
                },
            },
            {
                "op": "connect",
                "edge": {
                    "source": "triage",
                    "target": "ast-refunds",
                    "condition": {"kind": "llm", "text": "wants a refund"},
                },
            },
        ),
    )
    assert result.errors == []
    old, new = nodes_by_id(before), nodes_by_id(result.spec)
    for node_id in old:
        assert new[node_id]["position"] == old[node_id]["position"]
    all_nodes = list(new.values())
    for a in all_nodes:
        for b in all_nodes:
            if a["id"] < b["id"]:
                assert not _overlaps(_box(a), _box(b)), (a["id"], b["id"])
    triage = old["triage"]["position"]
    assert new["ast-billing"]["position"]["x"] == triage["x"] + COLUMN
    assert new["ast-refunds"]["position"]["x"] == triage["x"] + COLUMN
    assert set(result.added) == {"ast-billing", "ast-refunds", "ast-loose"}


def test_new_ids_are_prefixed_unique_and_remapped():  # builder-assistant FR-5 (DD-1)
    step = {
        "type": "agent_step",
        "position": {"x": 0, "y": 0},
        "data": {"label": "Billing", "prompt": ""},
    }
    result = apply_ops(
        blank_spec(),
        ops(
            {"op": "add_node", "node": {**step, "id": "Billing Desk"}},
            {"op": "add_node", "node": {**step, "id": "billing desk"}},  # same slug, new name
            {"op": "connect", "edge": {"source": "main", "target": "Billing Desk"}},
            {"op": "connect", "edge": {"source": "Billing Desk", "target": "end"}},
        ),
    )
    assert result.errors == []
    assert result.added == ["ast-billing-desk", "ast-billing-desk-2"]
    assert result.id_map["Billing Desk"] == "ast-billing-desk"
    edges = {(e.source, e.target): e for e in result.spec.graph.edges}
    assert ("main", "ast-billing-desk") in edges
    assert edges[("ast-billing-desk", "end")].id == "e-ast-billing-desk-end"


def test_an_existing_id_is_never_reused_for_a_new_node():  # builder-assistant FR-5, FR-7
    step = {
        "type": "agent_step",
        "position": {"x": 0, "y": 0},
        "data": {"label": "X", "prompt": ""},
    }
    result = apply_ops(
        blank_spec(),
        ops(
            {"op": "add_node", "node": {**step, "id": "main"}},
            {"op": "update_node", "id": "main", "data": {"label": "Still the original"}},
        ),
    )
    assert result.errors == [
        "operation 1 (add_node): id 'main' is already used; pick a new id starting with ast-"
    ]
    assert (
        result.added == []
        and nodes_by_id(result.spec)["main"]["data"]["label"] == "Still the original"
    )


def test_failing_operations_are_skipped_with_a_reason():  # builder-assistant FR-5
    before = blank_spec()
    result = apply_ops(
        before,
        ops(
            {"op": "update_node", "id": "nowhere", "data": {"label": "x"}},
            {"op": "remove_node", "id": "start"},
            {"op": "update_node", "id": "end", "data": {"outcome": 42}},
            {"op": "connect", "edge": {"source": "main", "target": "ghost"}},
            {"op": "disconnect", "id": "no-edge"},
            {"op": "remove_variable", "name": "missing"},
            {"op": "set_settings", "settings": {"colour": "blue"}},
            {
                "op": "add_node",
                "node": {"id": "s2", "type": "start", "position": {"x": 0, "y": 0}, "data": {}},
            },
            {"op": "update_node", "id": "main", "data": {"label": "Help desk"}},
        ),
    )
    assert len(result.errors) == 8
    assert result.errors[0] == "operation 1 (update_node): there is no node 'nowhere'"
    assert "cannot be removed" in result.errors[1] and "invalid data" in result.errors[2]
    assert nodes_by_id(result.spec)["end"] == nodes_by_id(before)["end"]
    assert nodes_by_id(result.spec)["main"]["data"]["label"] == "Help desk"


def test_remove_node_takes_its_edges():
    result = apply_ops(blank_spec(), ops({"op": "remove_node", "id": "main"}))
    assert "main" not in nodes_by_id(result.spec)
    assert all("main" not in (e.source, e.target) for e in result.spec.graph.edges)


def test_edges_settings_variables_and_attachments():
    spec = blank_spec()
    edge_id = spec.graph.edges[-1].id
    result = apply_ops(
        spec,
        ops(
            {
                "op": "update_edge",
                "id": edge_id,
                "condition": {"kind": "cel", "expr": "true"},
                "order": 3,
            },
            {"op": "set_settings", "settings": {"voice": {"speed": 1.2}, "prompt": "Be brief."}},
            {"op": "upsert_variable", "variable": {"name": "caller.name", "type": "string"}},
            {
                "op": "upsert_variable",
                "variable": {"name": "caller.name", "type": "string", "description": "Name"},
            },
            {"op": "attach_knowledge", "source_id": "k1"},
            {"op": "attach_knowledge", "source_id": "k1"},
            {"op": "attach_tool", "tool": {"kind": "workspace", "tool_id": "t1"}},
            {"op": "attach_tool", "tool": {"kind": "workspace", "tool_id": "t1"}},
            {"op": "draft_tool", "tool": {"name": "find_slots", "url": "https://cal.example.com"}},
        ),
    )
    assert result.errors == []
    edge = next(e for e in result.spec.graph.edges if e.id == edge_id)
    assert edge.order == 3 and edge.condition is not None and edge.condition.kind == "cel"
    assert result.spec.settings.voice.speed == 1.2
    assert (
        result.spec.settings.voice.voice_id == spec.settings.voice.voice_id
    )  # merged, not replaced
    assert [(v.name, v.description) for v in result.spec.variables] == [("caller.name", "Name")]
    assert [k.source_id for k in result.spec.knowledge] == ["k1"]
    assert sum(1 for t in result.spec.tools if t.kind == "workspace") == 1
    assert [t.name for t in result.drafted_tools] == ["find_slots"]
    cleared = apply_ops(result.spec, ops({"op": "update_edge", "id": edge_id, "condition": None}))
    assert next(e for e in cleared.spec.graph.edges if e.id == edge_id).condition is None
    kept = apply_ops(result.spec, ops({"op": "update_edge", "id": edge_id, "order": 1}))
    assert next(e for e in kept.spec.graph.edges if e.id == edge_id).condition is not None


def test_a_small_flow_built_from_nothing_is_valid():  # builder-assistant AC-4 (core)
    result = apply_ops(
        blank_spec(),
        ops(
            {
                "op": "add_node",
                "node": {
                    "id": "ast-faq",
                    "type": "agent_step",
                    "position": {"x": 0, "y": 0},
                    "data": {"label": "Questions", "prompt": "Answer questions."},
                },
            },
            {
                "op": "connect",
                "edge": {
                    "source": "main",
                    "target": "ast-faq",
                    "condition": {"kind": "llm", "text": "has a question"},
                },
            },
            {"op": "connect", "edge": {"source": "ast-faq", "target": "end"}},
        ),
    )
    assert result.errors == []
    assert [i for i in validate(result.spec) if i.severity == "error"] == []


def test_operations_reject_unknown_shapes():
    with pytest.raises(ValueError):
        ops({"op": "teleport", "id": "x"})
    with pytest.raises(ValueError):
        ops({"op": "update_node", "id": "x", "data": {}, "extra": 1})


# --- integrations: tools from gallery templates (spec/integrations FR-8) ----------------------

NOTION_PAGE = WebhookTool.model_validate(
    {
        "name": "notion_add_page",
        "description": "Log the call as a page in a Notion database.",
        "parameters": {
            "type": "object",
            "properties": {"title": {"type": "string"}, "notes": {"type": "string"}},
            "required": ["title"],
        },
        "method": "POST",
        "url": "https://api.notion.com/v1/pages",
        "body": '{"properties": {"Name": {"title": [{"text": {"content": "{{title}}"}}]}}}',
        "auth": {"connection": "notion"},
    }
)
TEMPLATES = {"notion_add_page": NOTION_PAGE}


def _log_node(tool_id: str) -> dict:
    return {
        "id": "ast-log",
        "type": "tool_call",
        "position": {"x": 0, "y": 0},
        "data": {
            "label": "Log the call",
            "tool": {"kind": "workspace", "tool_id": tool_id},
            "args": {"title": "caller.name"},
            "result_map": {"call.page": "$.id"},
        },
    }


def test_a_template_becomes_a_drafted_tool_wired_into_a_tool_call_node():  # integrations AC-8
    before = receptionist()
    result = apply_ops(
        before,
        ops(
            {"op": "add_tool_from_template", "template": "notion_add_page"},
            {"op": "upsert_variable", "variable": {"name": "call.page", "type": "string"}},
            {"op": "add_node", "node": _log_node("draft:notion_add_page")},
            {"op": "disconnect", "id": "e-confirmed"},
            {
                "op": "connect",
                "edge": {
                    "source": "confirm",
                    "target": "ast-log",
                    "condition": {"kind": "llm", "text": "confirmed the booking"},
                },
            },
            {"op": "connect", "edge": {"source": "ast-log", "target": "booked"}},
        ),
        TEMPLATES,
    )
    assert result.errors == []
    assert [t.model_dump() for t in result.drafted_tools] == [NOTION_PAGE.model_dump()]
    assert result.drafted_tools[0].auth and result.drafted_tools[0].auth.connection == "notion"
    assert result.summary[0] == "Added a new tool notion_add_page from the notion_add_page template"
    assert result.spec.tools == before.tools  # not attached unless asked
    node = nodes_by_id(result.spec)["ast-log"]
    assert node["data"]["tool"] == {"kind": "workspace", "tool_id": "draft:notion_add_page"}
    issues = validate(result.spec, None, ["draft:notion_add_page"])
    assert [i for i in issues if i.severity == "error"] == []
    refs = draft_refs(result.spec.model_dump(mode="json"))
    assert {"kind": "workspace", "tool_id": "draft:notion_add_page"} in refs


def test_template_tools_can_be_attached_renamed_and_used_in_step_lists():  # integrations AC-8
    step_tools = {"tools": [{"kind": "workspace", "tool_id": "draft:log_call"}]}
    result = apply_ops(
        receptionist(),
        ops(
            {
                "op": "add_tool_from_template",
                "template": "notion_add_page",
                "name": "log_call",
                "attach": True,
            },
            {"op": "update_node", "id": "confirm", "data": step_tools},
        ),
        TEMPLATES,
    )
    assert result.errors == []
    assert [t.name for t in result.drafted_tools] == ["log_call"]
    assert result.drafted_tools[0].url == NOTION_PAGE.url
    assert {"kind": "workspace", "tool_id": "draft:log_call"} in [
        t.model_dump(mode="json") for t in result.spec.tools
    ]
    assert "attached" in result.summary[0]
    refs = [r["tool_id"] for r in draft_refs(result.spec.model_dump(mode="json"))]
    assert refs.count("draft:log_call") == 2  # agent tools and the step's list


def test_bad_template_operations_are_skipped_with_a_reason():  # integrations FR-8
    result = apply_ops(
        receptionist(),
        ops(
            {"op": "add_tool_from_template", "template": "gmail_send_email"},
            {"op": "add_tool_from_template", "template": "notion_add_page", "name": "Bad Name"},
            {"op": "add_tool_from_template", "template": "notion_add_page"},
            {"op": "add_tool_from_template", "template": "notion_add_page"},
        ),
        TEMPLATES,
    )
    assert len(result.errors) == 3
    assert "there is no template 'gmail_send_email'" in result.errors[0]
    assert "invalid tool name" in result.errors[1]
    assert "already drafted" in result.errors[2]
    assert [t.name for t in result.drafted_tools] == ["notion_add_page"]
    no_gallery = apply_ops(
        receptionist(), ops({"op": "add_tool_from_template", "template": "notion_add_page"})
    )
    assert no_gallery.drafted_tools == [] and "no template" in no_gallery.errors[0]
