# Specs

This project uses spec-driven development (ADR-0007). Code follows an approved spec.

```
SPECIFY → PLAN → BREAK INTO TASKS → IMPLEMENT → TEST → MAINTAIN
```

Each feature has versioned snapshot directories: `spec/<feature>/<semver>/{spec,plan,tasks}.md`.
The highest version is current; older ones are frozen history.

| Feature | What |
| --- | --- |
| `product/` | The v1 product contract: FR-1–FR-41, what v1.0.0 needs vs v1.x, milestones (3.0.1 drops the widget; 3.1.1 re-plans v1 around the reference stack and evals; 3.2.1 moves skills to v1.x and re-syncs the backlog with `spec/v1-launch`) |
| `mvp/` | The first usable release (0.3.0): implemented |
| `m0-foundation/` | Repo foundations (layout, checks, Claude setup) |
| `agent-skills/` | Matt Pocock's process skills vendored in `.agents/skills/` with this repo's tracker conventions; 1.1.x (Claude Code setup): implemented |
| `voice/` | Real-time voice sessions over WebRTC (M2; #90): implemented, 1.2.1 (1.1.1: per-tier latency targets, 5 concurrent sessions; 1.2.1: TCP TURN relay for macOS with Colima, 0.11.0) |
| `tools/` | Webhook tools, secrets, gallery, Tool call node (first slice of M3): implemented, 0.4.0 |
| `builder-assistant/` | Build and edit agents by chatting (FR-36): implemented, 0.5.0 |
| `integrations/` | Google (Gmail, Calendar), Notion and Obsidian connections (FR-37): 1.0 and 1.1 implemented (0.6.0) |
| `skills/` | Reusable instruction packs for agents (product FR-38, S1; #123): approved 1.0.0, scheduled after 1.0 (product 3.2.0) |
| `evals/` | Scenario evals with synthetic callers, text and voice (product FR-39; #134): implemented, 1.0.2 (0.8.0) |
| `reliability/` | Engine fallbacks, output caps and failure events on small local models (product FR-40; #137): implemented, 1.0.4 (0.8.0) |
| `reference-stack/` | Warmup, setup check and published benchmark for Strata + Whisper + Kokoro (product FR-41; #136, #138): approved 1.0.2 (FR-3 clarified), tickets #152–#154 |
| `v1-launch/` | Path to v1.0: vet clinic demo and simulated caller (0.9.0), fresh install and README (1.0.0-rc.N), then 1.0.0: approved 1.0.0, capability #172, tickets #173–#186; 0.9.0 shipped T-1 to T-9; 1.1.1 approved (0.10.0 and 0.11.0 inserted before rc.1, both shipped); 1.2.1 approved: 0.12.0, a natural-feeling demo call (#236), before rc.1 |
| `demo-stage/` | Watch a simulated call full window, side by side or beside the live flow (0.10.0): implemented 0.1.1 (shipped in 0.10.0), capability #193, tickets #194–#199, #208, #211 |
| `live-chat/` | Publish and open a chat view with an animated orb and a panel that reacts to the conversation (0.11.0): implemented 1.0.0 (shipped in 0.11.0), capability #216, tickets #218–#225 |
| `natural-call/` | A simulated demo call that feels like a natural conversation: the whole caller line, a sooner reply, a brisk greeting (0.12.0): approved 1.0.0, capability #236, tickets #242–#248 |

## Workflow

1. `python3 scripts/spec_tool.py init --title "…" --feature <slug> --root spec/<slug>` scaffolds
   `0.1.0` (draft).
2. Fill `spec.md` (problem, FR-N, AC-N), then `plan.md`, then `tasks.md`.
3. Open a PR. **Merging it is the approval**; the maintainer then bumps it:
   `python3 scripts/spec_tool.py bump major --note "Approved" --status approved --root spec/<slug>`.
4. Implement tasks in order; tests name the AC they cover.
5. Scope change: bump first (`major` breaks, `minor` adds, `patch` clarifies), then code.

`python3 scripts/spec_tool.py list --root spec/<slug>` shows versions and status.
