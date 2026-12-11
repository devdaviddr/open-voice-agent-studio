# Specs

This project uses spec-driven development (ADR-0007). Code follows an approved spec.

```
SPECIFY → PLAN → BREAK INTO TASKS → IMPLEMENT → TEST → MAINTAIN
```

Each feature has versioned snapshot directories: `spec/<feature>/<semver>/{spec,plan,tasks}.md`.
The highest version is current; older ones are frozen history.

| Feature | What |
| --- | --- |
| `product/` | The v1 product contract: FR-1–FR-38, what v1.0.0 needs vs v1.x, milestones (3.0.0 drops the widget) |
| `mvp/` | The first usable release (0.3.0): implemented |
| `m0-foundation/` | Repo foundations (layout, checks, Claude setup) |
| `agent-skills/` | Matt Pocock's process skills vendored in `.agents/skills/` with this repo's tracker conventions: implemented |
| `voice/` | Real-time voice sessions over WebRTC (M2; #90): implemented, 1.1.1 (per-tier latency targets, 5 concurrent sessions) |
| `tools/` | Webhook tools, secrets, gallery, Tool call node (first slice of M3): implemented, 0.4.0 |
| `builder-assistant/` | Build and edit agents by chatting (FR-36): implemented, 0.5.0 |
| `integrations/` | Google (Gmail, Calendar), Notion and Obsidian connections (FR-37): 1.0 and 1.1 implemented (0.6.0) |
| `skills/` | Reusable instruction packs for agents (product FR-38, S1; #123): approved 1.0.0 |

## Workflow

1. `python3 scripts/spec_tool.py init --title "…" --feature <slug> --root spec/<slug>` scaffolds
   `0.1.0` (draft).
2. Fill `spec.md` (problem, FR-N, AC-N), then `plan.md`, then `tasks.md`.
3. Open a PR. **Merging it is the approval**; the maintainer then bumps it:
   `python3 scripts/spec_tool.py bump major --note "Approved" --status approved --root spec/<slug>`.
4. Implement tasks in order; tests name the AC they cover.
5. Scope change: bump first (`major` breaks, `minor` adds, `patch` clarifies), then code.

`python3 scripts/spec_tool.py list --root spec/<slug>` shows versions and status.
