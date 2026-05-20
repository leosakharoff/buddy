#!/usr/bin/env bash
# agent-loop main entrypoint.
# One round: A1 drafts → A2 rewrites → A1 fact-checks → moderator → notify.
#
# Usage:
#   ./run.sh [-w WORKSPACE] "your brief here"
#   ./run.sh [-w WORKSPACE] -f path/to/brief.md
#   ./run.sh [-w WORKSPACE] < brief.md
#
# Workspace:
#   The directory the agents treat as their working root. CLAUDE.md
#   auto-discovery fires here; Glob/Grep/Bash explore from here; Codex
#   is sandboxed to read/write within workspace + session dir.
#   Default: $PWD at invocation time.

set -euo pipefail

# Capture invocation cwd BEFORE we cd anywhere — used as workspace default.
INVOCATION_CWD="$PWD"

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

usage() {
    sed -n '2,15p' "$0"
}

# Parse flags
WORKSPACE=""
BRIEF_FILE=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        -w|--workspace) WORKSPACE="$2"; shift 2 ;;
        -f|--file)      BRIEF_FILE="$2"; shift 2 ;;
        -h|--help)      usage; exit 0 ;;
        --)             shift; break ;;
        -*)             echo "unknown flag: $1" >&2; usage; exit 1 ;;
        *)              break ;;
    esac
done

# Resolve brief
BRIEF=""
if [[ -n "$BRIEF_FILE" ]]; then
    BRIEF=$(cat "$BRIEF_FILE")
elif [[ $# -ge 1 ]]; then
    BRIEF="$*"
elif [[ ! -t 0 ]]; then
    BRIEF=$(cat)
else
    usage; exit 1
fi

[[ -z "${BRIEF// }" ]] && { echo "empty brief" >&2; exit 1; }

# Resolve workspace (default = invocation cwd; absolutize)
WORKSPACE="${WORKSPACE:-$INVOCATION_CWD}"
if [[ ! -d "$WORKSPACE" ]]; then
    echo "workspace does not exist: $WORKSPACE" >&2
    exit 1
fi
WORKSPACE="$(cd "$WORKSPACE" && pwd)"

# Colors
c_a=$'\033[1;36m'    # cyan = A1
c_b=$'\033[1;33m'    # yellow = A2
c_h=$'\033[1;31m'    # red = moderator
c_dim=$'\033[2m'
reset=$'\033[0m'

# Session dir
slug=$(echo "$BRIEF" | head -c 40 | tr -c 'A-Za-z0-9' '_' | sed 's/__*/_/g; s/^_//; s/_$//')
session_name="$(date +%Y-%m-%d_%H%M%S)_${slug}"
SESSION_DIR="$ROOT/sessions/$session_name"
mkdir -p "$SESSION_DIR/handoffs"

echo "$BRIEF" > "$SESSION_DIR/brief.md"
: > "$SESSION_DIR/draft.md"
: > "$SESSION_DIR/transcript.md"

A1_SID=$(uuidgen)
A2_SID=""  # captured after codex first call

cat > "$SESSION_DIR/state.json" <<EOF
{
  "session_dir": "$SESSION_DIR",
  "workspace": "$WORKSPACE",
  "started_at": "$(date -Iseconds)",
  "a1_session_id": "$A1_SID",
  "a2_session_id": null,
  "round": 0,
  "status": "starting"
}
EOF

log() {
    local msg="$*"
    echo "$msg" | tee -a "$SESSION_DIR/transcript.md"
}

log "${c_dim}session:   $SESSION_DIR${reset}"
log "${c_dim}workspace: $WORKSPACE${reset}"
log "${c_dim}brief:${reset} $BRIEF"
log ""

# ---- Step 1: A1 drafts -----------------------------------------------------

log "${c_a}=== A1 (researcher, claude-opus-4-7) drafts ===${reset}"

A1_TASK_1="Your cwd is the workspace: $WORKSPACE
Explore there for context (CLAUDE.md, project files, notes). Use Glob/Grep/Read.

Brief: $SESSION_DIR/brief.md

Write an initial draft to $SESSION_DIR/draft.md. Substance and structure first; do not polish prose — A2 (the writer) will rewrite for voice in the next step.

After writing the draft, write your handoff JSON to $SESSION_DIR/handoffs/001_A1.json. Exact schema:

{
  \"from\": \"A1\",
  \"status\": \"draft_ready\",
  \"load_bearing\": [\"3-5 facts the writer must preserve verbatim or in meaning\"],
  \"notes\": \"context for the writer — what matters, what doesn't, what's load-bearing\"
}

Do not output the JSON in your reply. Write it to the file."

response=$(lib/run-claude.sh "$A1_SID" "1" personas/researcher.md "$A1_TASK_1" "$WORKSPACE")
log "${c_a}A1:${reset} $response"
log ""

if [[ ! -s "$SESSION_DIR/handoffs/001_A1.json" ]]; then
    log "${c_h}!!! A1 did not write handoffs/001_A1.json — aborting${reset}"
    exit 1
fi

# ---- Step 2: A2 rewrites ---------------------------------------------------

log "${c_b}=== A2 (writer, codex) rewrites ===${reset}"

A2_TASK="Your cwd is the workspace: $WORKSPACE
You may read from there for context, but DO NOT modify files in the workspace. The only place you write is the session dir.

Files for this turn:
- $SESSION_DIR/brief.md (original brief)
- $SESSION_DIR/draft.md (A1's initial draft — REWRITE THIS IN PLACE)
- $SESSION_DIR/handoffs/001_A1.json (A1's handoff — read load_bearing carefully)

Read all three. Rewrite $SESSION_DIR/draft.md in your voice. Preserve everything in A1's load_bearing list. Cut slop. Sharpen prose. Restructure for readability if it helps. Do NOT add facts.

After rewriting draft.md, write your handoff JSON to $SESSION_DIR/handoffs/002_A2.json. Exact schema:

{
  \"from\": \"A2\",
  \"status\": \"rewrite_done\",
  \"changes\": \"one-line summary of what you changed\",
  \"questions\": \"anything you weren't sure about, or empty string\"
}

Do not output the JSON in your reply. Write it to the file."

# Capture codex session id from stderr
codex_stderr=$(mktemp)
response=$(lib/run-codex.sh "" personas/writer.md "$A2_TASK" "$WORKSPACE" "$SESSION_DIR" 2>"$codex_stderr")
A2_SID=$(grep -oE 'SESSION_ID=[0-9a-f-]+' "$codex_stderr" | head -n1 | cut -d= -f2 || true)
rm -f "$codex_stderr"

log "${c_b}A2:${reset} $response"
log ""

if [[ ! -s "$SESSION_DIR/handoffs/002_A2.json" ]]; then
    log "${c_h}!!! A2 did not write handoffs/002_A2.json — aborting${reset}"
    exit 1
fi

# Persist A2 session id (best-effort)
if [[ -n "$A2_SID" ]]; then
    tmp=$(mktemp)
    jq --arg s "$A2_SID" '.a2_session_id = $s' "$SESSION_DIR/state.json" > "$tmp" && mv "$tmp" "$SESSION_DIR/state.json"
fi

# ---- Step 3: A1 fact-checks ------------------------------------------------

log "${c_a}=== A1 fact-checks ===${reset}"

A1_TASK_2="Files to read:
- $SESSION_DIR/draft.md (NOW A2's rewrite — compare against what you wrote earlier)
- $SESSION_DIR/handoffs/002_A2.json (A2's handoff — read 'changes' and 'questions')

Compare A2's rewrite against your load_bearing list from handoff 001. Did A2 preserve every load-bearing fact? Are any new claims introduced you can't support? Answer A2's questions if any.

Write your factcheck handoff to $SESSION_DIR/handoffs/003_A1.json. Exact schema:

{
  \"from\": \"A1\",
  \"status\": \"facts_ok\" | \"needs_fix\",
  \"load_bearing\": [\"updated list, or same as before\"],
  \"notes\": \"approval message if facts_ok; specific fixes if needs_fix\"
}

Do not output the JSON in your reply. Write it to the file."

response=$(lib/run-claude.sh "$A1_SID" "0" personas/researcher.md "$A1_TASK_2" "$WORKSPACE")
log "${c_a}A1:${reset} $response"
log ""

if [[ ! -s "$SESSION_DIR/handoffs/003_A1.json" ]]; then
    log "${c_h}!!! A1 did not write handoffs/003_A1.json — aborting${reset}"
    exit 1
fi

# ---- Step 4: Moderator decides --------------------------------------------

log "${c_h}=== Moderator ===${reset}"
verdict=$(lib/moderator.sh "$SESSION_DIR")
log "${c_h}Verdict:${reset} $verdict"
log ""

# Update state
tmp=$(mktemp)
jq --arg v "$verdict" --arg s "done" '.status = $s | .verdict = $v | .round = 1' \
    "$SESSION_DIR/state.json" > "$tmp" && mv "$tmp" "$SESSION_DIR/state.json"

# ---- Step 5: Notify --------------------------------------------------------

lib/notify.sh "$session_name" "$verdict" "$SESSION_DIR"

log ""
log "${c_dim}done. open $SESSION_DIR/draft.md${reset}"
