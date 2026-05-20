#!/usr/bin/env bash
# Run a Codex agent turn.
# Args:
#   $1 session_id    UUID to resume, or empty string for new session
#   $2 persona_file  path to persona .md
#   $3 user_msg      task to send
#   $4 workspace     primary working root (codex -C). Read/write here.
#   $5 session_dir   additionally writable (codex --add-dir) for drafts + handoffs.
# Sandbox:
#   workspace-write — codex can write only inside workspace and session_dir.
#   approval_policy=never is already set in ~/.codex/config.toml.
# Output:
#   stdout: agent's final message
#   stderr: "SESSION_ID=<uuid>" on first call (caller should capture)
# Exit: 0 on success

set -euo pipefail

session_id="$1"
persona_file="$2"
user_msg="$3"
workspace="$4"
session_dir="$5"

# Codex doesn't have --system-prompt; prepend persona as role instructions
# Strip YAML frontmatter if present (delimited by '---' on its own line)
persona=$(awk 'BEGIN{drop=0} /^---[[:space:]]*$/{if(NR==1){drop=1;next}else if(drop){drop=0;next}} !drop' "$persona_file")
prompt="ROLE INSTRUCTIONS (treat as system-level, follow strictly, do not echo back):
---
$persona
---

TASK:
$user_msg"

out_file=$(mktemp)
events_file=$(mktemp)
trap 'rm -f "$out_file" "$events_file"' EXIT

if [[ -z "$session_id" ]]; then
    # First call — start new session, capture id from JSONL events
    codex exec \
        -C "$workspace" \
        --add-dir "$session_dir" \
        --skip-git-repo-check \
        -s workspace-write \
        -c model_reasoning_effort=high \
        --json \
        -o "$out_file" \
        "$prompt" >"$events_file" 2>&1 || {
            echo "codex exec failed" >&2
            tail -n 20 "$events_file" >&2
            exit 1
        }

    # Try multiple shapes — codex JSONL has varied over versions
    new_sid=$(grep -oE '"session_id"[[:space:]]*:[[:space:]]*"[0-9a-f-]{36}"' "$events_file" \
                | head -n1 | grep -oE '[0-9a-f-]{36}' || true)
    if [[ -z "$new_sid" ]]; then
        new_sid=$(grep -oE '"id"[[:space:]]*:[[:space:]]*"[0-9a-f-]{36}"' "$events_file" \
                    | head -n1 | grep -oE '[0-9a-f-]{36}' || true)
    fi
    if [[ -n "$new_sid" ]]; then
        echo "SESSION_ID=$new_sid" >&2
    else
        echo "SESSION_ID=" >&2
    fi
else
    codex exec resume "$session_id" \
        -C "$workspace" \
        --add-dir "$session_dir" \
        --skip-git-repo-check \
        -s workspace-write \
        -c model_reasoning_effort=high \
        --json \
        -o "$out_file" \
        "$prompt" >"$events_file" 2>&1 || {
            echo "codex resume failed" >&2
            tail -n 20 "$events_file" >&2
            exit 1
        }
fi

cat "$out_file"
