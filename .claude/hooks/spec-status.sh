#!/bin/sh
# SessionStart: show where each spec stands and the product roadmap.
cd "$(dirname "$0")/../.." || exit 0
echo "Spec status (spec-driven: no code without an approved spec, see spec/README.md):"
for d in spec/*/; do
  f=$(ls -d "$d"*/ 2>/dev/null | sort -V | tail -1)
  [ -f "${f}spec.md" ] || continue
  status=$(sed -n 's/^status: *//p' "${f}spec.md" | head -1)
  echo "  $(basename "$d") $(basename "$f") [$status]"
done
cur=$(ls -d spec/product/*/ 2>/dev/null | sort -V | tail -1)
[ -n "$cur" ] && echo "Current work: ${cur}tasks.md and the project board (docs/agents/issue-tracker.md)"
exit 0
