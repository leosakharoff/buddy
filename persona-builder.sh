#!/usr/bin/env bash
# Interactive persona builder. Five questions, then Opus writes the persona.
# Usage: ./persona-builder.sh

set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"

read -rp "Persona name (short, lowercase, e.g. 'writer-academic'): " name
[[ -z "$name" ]] && { echo "name required" >&2; exit 1; }

read -rp "Role slot (researcher / writer / moderator): " role_slot
case "$role_slot" in
    researcher|writer|moderator) ;;
    *) echo "role must be one of: researcher, writer, moderator" >&2; exit 1 ;;
esac

read -rp "Vendor (claude / codex) [claude]: " vendor
vendor="${vendor:-claude}"

read -rp "One-line description (shown in picker): " description

target="$ROOT/personas/$name.md"
if [[ -e "$target" ]]; then
    read -rp "$target exists. Overwrite? (y/N): " confirm
    [[ "$confirm" != "y" ]] && { echo "cancelled"; exit 0; }
fi

cat <<EOF

Five questions. Be specific. 1-3 sentences each is plenty.

EOF

read -rp "1. Role in one sentence — what is this agent for?
> " role
echo
read -rp "2. What does it own — what decisions does it get to make?
> " owns
echo
read -rp "3. Hard constraints — style, format, things it must / must never do?
> " constraints
echo
read -rp "4. Who does it talk to and what's the handoff format?
> " talks_to
echo
read -rp "5. Anything else important — references, tools, vibe?
> " extras
echo

echo "Asking Opus to write the persona..."

BUILDER_SYS='You are a persona writer for an LLM multi-agent system. You take five short answers from a human and produce a tight, worker-optimized system prompt for one agent.

Output ONLY the persona text — no preamble, no explanation, no "Here is your persona", no markdown header above the persona. Just the text the agent will see as its system prompt.

Rules for the persona you write:
- Under 200 words
- Lead with role and identity in one or two sentences
- "What you own" and "What you do NOT do" as short lists if the answers support them
- Style/constraints near the top, not buried
- Reference /home/leos/.claude/CLAUDE.md if voice/style matters
- Mention available tools if the agent has file or shell access
- End with handoff format if applicable
- Sound like a colleague brief, not a corporate trainer

Do not invent constraints the human did not give. Do not pad. Cut anything that does not earn its place.'

INPUT="Human answers:

1. Role: $role
2. Owns: $owns
3. Constraints: $constraints
4. Talks to: $talks_to
5. Extras: $extras

Write the persona system prompt now."

cd /tmp
persona=$(claude -p \
    --model "claude-opus-4-7" \
    --system-prompt "$BUILDER_SYS" \
    --output-format json \
    --max-budget-usd 0.20 \
    "$INPUT" 2>/dev/null | jq -r '.result // empty')

if [[ -z "$persona" ]]; then
    echo "Failed to generate persona. Check claude CLI auth." >&2
    exit 1
fi

# Write frontmatter + body
{
    printf -- "---\n"
    printf "name: %s\n" "$name"
    printf "role: %s\n" "$role_slot"
    printf "vendor: %s\n" "$vendor"
    if [[ -n "$description" ]]; then
        printf "description: %s\n" "$description"
    fi
    printf -- "---\n\n"
    printf "%s\n" "$persona"
} > "$target"

cat <<EOF

wrote $target

--- preview ---
$persona
---

Edit it if you want. It's ready to use.
EOF
