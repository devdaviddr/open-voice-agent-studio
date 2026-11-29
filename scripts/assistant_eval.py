"""Measure the builder assistant on a real model (spec/builder-assistant NFR-1, NFR-2).

Not part of CI (CI uses the stub LLM). Usage:

    OVAS_EVAL_LLM_URL=http://host:8081/v1 OVAS_EVAL_LLM_MODEL=model \\
        uv run --package ovas-runtime python scripts/assistant_eval.py < api-key-file

For each brief it answers the interview with "You decide" (at most eight questions), confirms the
plan, and records whether the build came back valid on the first try, after self-repair, or not.
Each edit runs on the receptionist template. Prints a JSON report and a short summary.
"""

import asyncio
import json
import os
import statistics
import sys
import time
from pathlib import Path
from typing import Any

from ovas_core.spec import blank_spec
from ovas_core.templates import receptionist
from ovas_runtime.assistant import TurnResult, run_turn
from ovas_runtime.llm import OpenAICompatibleLlm

ROOT = Path(__file__).resolve().parents[1]
BRIEFS = ROOT / "spec" / "builder-assistant" / "eval" / "briefs.json"
MAX_QUESTIONS = 8


def context(spec: Any, state: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "thread_id": "eval",
        "agent_id": "eval",
        "agent_name": "Eval",
        "state": state,
        "messages": messages,
        "draft": spec.model_dump(mode="json"),
        "revision": 1,
        "documents": [],
        "tools": [],
        "knowledge_ids": [],
        "tool_ids": [],
    }


def outcome(r: TurnResult) -> str:
    if not r.proposal:
        return "no_proposal"
    if r.proposal["issues"]:
        return "invalid"
    return "valid_first_try" if r.attempts == 1 else "valid_after_repair"


async def build(llm: OpenAICompatibleLlm, brief: str) -> dict[str, Any]:
    messages: list[dict[str, Any]] = []
    state, said = "interviewing", brief
    questions, started = 0, time.monotonic()
    for _ in range(MAX_QUESTIONS + 2):
        r = await run_turn(llm, context(blank_spec(), state, messages), said)
        messages += [
            {"role": "user", "text": said},
            {"role": "assistant", "text": r.message, "plan": r.plan},
        ]
        state = r.state or state
        if r.proposal or state == "planned":
            break
        questions += 1
        said = "You decide"
    else:
        return {"brief": brief, "result": "no_plan", "questions": questions}
    build_s = 0.0
    if not r.proposal:
        t = time.monotonic()
        r = await run_turn(llm, context(blank_spec(), state, messages), "Yes, build it.")
        build_s = time.monotonic() - t
    steps = sum(
        1
        for n in (r.proposal or {}).get("spec", {}).get("graph", {}).get("nodes", [])
        if n["type"] == "agent_step"
    )
    return {
        "brief": brief,
        "result": outcome(r),
        "questions": questions,
        "attempts": r.attempts,
        "issues": [i["code"] for i in (r.proposal or {}).get("issues", [])],
        "op_errors": r.message.count("Some problems remain"),
        "agent_steps": steps,
        "build_seconds": round(build_s, 1),
        "total_seconds": round(time.monotonic() - started, 1),
    }


async def edit(llm: OpenAICompatibleLlm, ask: str) -> dict[str, Any]:
    t = time.monotonic()
    r = await run_turn(llm, context(receptionist(), "editing", []), ask)
    return {
        "edit": ask,
        "result": outcome(r),
        "attempts": r.attempts,
        "seconds": round(time.monotonic() - t, 1),
        "summary": (r.proposal or {}).get("summary", []),
    }


async def main() -> None:
    data = json.loads(BRIEFS.read_text())
    llm = OpenAICompatibleLlm(
        base_url=os.environ["OVAS_EVAL_LLM_URL"],
        default_model=os.environ["OVAS_EVAL_LLM_MODEL"],
        api_key=sys.stdin.read().strip() or None,
        reasoning_effort=os.environ.get("OVAS_EVAL_REASONING", "none"),
    )
    builds = []
    for i, brief in enumerate(data["briefs"], 1):
        try:
            builds.append(await build(llm, brief))
        except Exception as e:  # count it, keep going
            builds.append({"brief": brief, "result": f"error: {type(e).__name__}"})
        print(f"[{i}/{len(data['briefs'])}] {builds[-1]['result']}", file=sys.stderr, flush=True)
    edits = [await edit(llm, ask) for ask in data["edits"]]
    valid = [b for b in builds if str(b["result"]).startswith("valid")]
    build_times = [b["build_seconds"] for b in builds if "build_seconds" in b]
    report = {
        "model": os.environ["OVAS_EVAL_LLM_MODEL"],
        "nfr2_valid_without_user": f"{len(valid)}/{len(builds)}",
        "valid_first_try": sum(b["result"] == "valid_first_try" for b in builds),
        "valid_after_repair": sum(b["result"] == "valid_after_repair" for b in builds),
        "nfr1_build_seconds_median": statistics.median(build_times) if build_times else None,
        "nfr1_build_seconds_max": max(build_times) if build_times else None,
        "nfr1_edit_seconds_median": statistics.median(e["seconds"] for e in edits),
        "edits_valid": sum(str(e["result"]).startswith("valid") for e in edits),
        "builds": builds,
        "edits": edits,
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
