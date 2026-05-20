#!/usr/bin/env bash
# Moderator. Reads handoffs in a session dir, outputs one line:
#   CONTINUE / CONVERGED: ... / STUCK: ...
# Args:
#   $1 session_dir
# Output: one line to stdout.

set -euo pipefail

session_dir="$1"
handoffs_dir="$session_dir/handoffs"
root="$(cd "$(dirname "$0")/.." && pwd)"

if [[ ! -d "$handoffs_dir" ]] || [[ -z "$(ls "$handoffs_dir"/*.json 2>/dev/null || true)" ]]; then
    echo "CONTINUE"
    exit 0
fi

summary=""
for f in $(ls "$handoffs_dir"/*.json | sort); do
    summary+=$'\n---\n'"$(basename "$f"):"$'\n'"$(cat "$f")"
done

PERSONA=$(awk 'BEGIN{drop=0} /^---[[:space:]]*$/{if(NR==1){drop=1;next}else if(drop){drop=0;next}} !drop' "$root/personas/moderator.md")

cd /tmp
verdict=$(claude -p \
    --model "${CLAUDE_MODEL:-claude-opus-4-7}" \
    --system-prompt "$PERSONA" \
    --output-format json \
    --max-budget-usd 0.50 \
    "Handoffs so far in this session:
$summary

Your call (one line):" 2>/dev/null | jq -r '.result // "CONTINUE"' | head -n1)

# Sanity: must start with CONTINUE / CONVERGED / STUCK
case "$verdict" in
    CONTINUE*|CONVERGED*|STUCK*) echo "$verdict" ;;
    *) echo "CONTINUE" ;;
esac
