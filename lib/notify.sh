#!/usr/bin/env bash
# Notify the human the agents are done.
# Args:
#   $1 session_name
#   $2 verdict
#   $3 session_dir

set -euo pipefail

session_name="$1"
verdict="$2"
session_dir="$3"

if command -v notify-send >/dev/null 2>&1; then
    notify-send -u normal -t 15000 \
        "agent-loop: $session_name" \
        "$verdict

Open: $session_dir/draft.md"
fi

if command -v tts-speak >/dev/null 2>&1; then
    short_verdict="${verdict%%:*}"
    tts-speak "Workers are done. $short_verdict." >/dev/null 2>&1 &
fi

# Always also print to terminal
echo "[notify] $verdict"
echo "[notify] $session_dir/draft.md"
