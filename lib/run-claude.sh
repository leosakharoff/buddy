#!/usr/bin/env bash
# Run a Claude agent turn.
# Args:
#   $1 session_id    UUID for this agent's session
#   $2 is_first      "1" first call (use --session-id), "0" resume
#   $3 persona_file  path to persona .md
#   $4 user_msg      task to send
#   $5 workspace     absolute path; claude runs with this as cwd
#                    (so CLAUDE.md auto-discovery fires for the workspace)
# Output: stdout = agent response text
# Exit: 0 on success

set -euo pipefail

session_id="$1"
is_first="$2"
persona_file="$3"
user_msg="$4"
workspace="$5"

MODEL="${CLAUDE_MODEL:-claude-opus-4-7}"
BUDGET="${CLAUDE_BUDGET:-2.00}"

# Strip YAML frontmatter if present (delimited by '---' on its own line)
sys=$(awk 'BEGIN{drop=0} /^---[[:space:]]*$/{if(NR==1){drop=1;next}else if(drop){drop=0;next}} !drop' "$persona_file")

args=(
    -p
    --model "$MODEL"
    --system-prompt "$sys"
    --allowed-tools "Read,Write,Edit,Glob,Grep,Bash"
    --permission-mode bypassPermissions
    --output-format json
    --max-budget-usd "$BUDGET"
)

if [[ "$is_first" == "1" ]]; then
    args+=(--session-id "$session_id")
else
    args+=(--resume "$session_id")
fi

(cd "$workspace" && claude "${args[@]}" "$user_msg" 2>/dev/null) | jq -r '.result // empty'
