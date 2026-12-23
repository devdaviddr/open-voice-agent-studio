#!/usr/bin/env python3
"""Fail if a vendored skill is not linked for Claude Code (agent-skills FR-12, AC-9)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    skills = sorted((ROOT / ".agents" / "skills").glob("*/*/SKILL.md"))
    bad = [
        skill.parent.name
        for skill in skills
        if (ROOT / ".claude" / "skills" / skill.parent.name).resolve() != skill.parent.resolve()
    ]
    dangling = [p.name for p in (ROOT / ".claude" / "skills").iterdir() if not p.exists()]
    for name in bad:
        print(f"missing or wrong link: .claude/skills/{name}")
    for name in dangling:
        print(f"dangling link: .claude/skills/{name}")
    if not skills:
        print("no vendored skills found under .agents/skills")
    return 1 if bad or dangling or not skills else 0


if __name__ == "__main__":
    sys.exit(main())
