# Workflows

A workflow is a Python module in `tui/workflows/` that exports a `METADATA` dict and an `async def run(...)` coroutine. The `WORKFLOWS` dict in `tui/workflows/__init__.py` registers them. The five workflows below are the current set; switch between them with F3. To add a new one, see [contributing/add-a-workflow.md](../contributing/add-a-workflow.md).

Field references below come from each module's `METADATA`.

## chat

Talk to your buddy. Persistent across sessions, file-backed memory, helps you scope tasks and route to other workflows.

- `required_roles`: `buddy`
- `supports_iterations`: `False` · `default_max_iterations`: `1`
- Artifact: none. Chat does not write `draft.md`. The orchestrator still creates a per-launch session dir for transcript bookkeeping, and the long-lived Claude session id lives at `~/.config/agent-loop/chat_state.json`. Memory writes land in `~/.config/agent-loop/memory/`.

Chat is the default workflow and the one agent-loop returns to when any other workflow finishes. The buddy can launch a workflow itself by writing `~/.config/agent-loop/launch_request.json` — see [architecture/receptionist.md](../architecture/receptionist.md).

## writer-editor

Researcher drafts → writer rewrites for voice → researcher factchecks → moderator. One round.

- `required_roles`: `researcher`, `writer`, `moderator`
- `supports_iterations`: `False` · `default_max_iterations`: `1`
- Artifact: `sessions/<timestamp>_<slug>/draft.md`, with handoffs in `sessions/<…>/handoffs/`.

Phases inside the round: A1 writes `draft.md` and `001_A1.json` with a `load_bearing` list. A2 rewrites `draft.md` in place and writes `002_A2.json`. A1 then factchecks A2's rewrite against the load-bearing list and writes `003_A1.json` with status `facts_ok` or `needs_fix`. The moderator reads the handoffs and emits a one-line verdict.

## writer-editor-iter

Research → (write → review) × N. Reviewer gives feedback each pass; writer revises. Always does N passes.

- `required_roles`: `researcher`, `writer`, `reviewer`, `moderator`
- `supports_iterations`: `True` · `default_max_iterations`: `3`
- Artifact: `sessions/<timestamp>_<slug>/draft.md` plus paired `*_A2.json` / `*_REVIEW.json` handoffs per pass.

N is set in the F3 picker; the workflow always runs all N passes (the reviewer's `status` is informational, not a stop signal). Each reviewer handoff carries a `feedback` list of concrete items the writer's next pass must address; the final pass leaves notes rather than triggering another rewrite. A moderator pass at the end produces the session verdict.

## code-iter

Modify workspace files (code/docs/configs). Planner → (implementer → reviewer) × N. Reviewer reads `git diff`.

- `required_roles`: `planner`, `implementer`, `reviewer`, `moderator`
- `supports_iterations`: `True` · `default_max_iterations`: `2`
- Artifact: the workspace itself (the git working tree). The session dir holds `plan.md` plus `001_PLAN.json`, paired `*_A2.json` / `*_REVIEW.json` per pass, and `state.json`. No `draft.md`.

The implementer runs inside a workspace-write sandbox rooted at the workspace path: it can modify files under the workspace and the session dir, nothing else. After each implementer pass the reviewer reads `git diff` / `git diff --stat` / `git status` and writes a `_REVIEW.json` handoff with concrete feedback for the next pass. The workflow logs `git diff --stat` to the canvas after the iterations finish, then runs the moderator. If the workspace is not a git repo, the workflow emits a warning and the reviewer falls back to reading files directly.

## solo

Single agent, single call. Reads the workspace, writes `draft.md`. Fastest path.

- `required_roles`: `researcher`
- `supports_iterations`: `False` · `default_max_iterations`: `1`
- Artifact: `sessions/<timestamp>_<slug>/draft.md`.

No handoff JSON — solo is one agent in one turn. Subsequent rounds resume the same session id and prepend human feedback to the task. Use it when the multi-agent ceremony is overkill.

## After a workflow ends

The TUI auto-reverts to `chat`. The most-recent non-chat workflow session is remembered, and the slash command `/debrief` (see [keys.md](keys.md)) tells the buddy to read it and critique what happened — brief vs. artifact drift, load-bearing facts, iteration value.
