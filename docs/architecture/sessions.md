# Sessions

Every workflow run gets a session directory under the repo at `sessions/<timestamp>_<slug>/`. The timestamp is `YYYY-MM-DD_HHMMSS`; the slug is derived from the brief. Inside:

```
sessions/2026-05-20_203348_my-task/
  brief.md              # the brief that started the run
  draft.md              # the artifact (writer-editor/-iter, solo); absent for chat and code-iter
  plan.md               # code-iter only — the planner's plan
  handoffs/             # per-phase JSON handoffs
    001_A1.json
    002_A2.json
    003_A1.json
    ...
  state.json            # workflow + session ids + round count + verdict
  transcript.md         # human-readable transcript of the run
```

Handoff files are numbered `NNN_<AGENT>.json` in the order they are written. `<AGENT>` is one of `A1`, `A2`, `REVIEW`, `PLAN`. Each workflow defines its own schemas — the strings below are copied from the prompts in `tui/workflows/`, which is the source of truth.

## Handoff schemas

### writer-editor

A1 draft (`tui/workflows/writer_editor.py`):

```json
{
  "from": "A1",
  "status": "draft_ready",
  "load_bearing": ["3-5 facts the writer must preserve"],
  "notes": "context for the writer"
}
```

A2 rewrite:

```json
{
  "from": "A2",
  "status": "rewrite_done",
  "changes": "one-line summary of what you changed",
  "questions": "anything unclear, or empty string"
}
```

A1 factcheck:

```json
{
  "from": "A1",
  "status": "facts_ok" | "needs_fix",
  "notes": "approval or specific fixes"
}
```

### writer-editor-iter

A1 draft is the same shape as above. The writer / reviewer pair below repeats N times per round.

A2 rewrite (per iteration):

```json
{
  "from": "A2",
  "status": "rewrite_done",
  "iteration": 1,
  "changes": "one-line summary",
  "addressed_feedback": ["which review items you addressed"],
  "questions": "anything unclear, or empty"
}
```

Reviewer (per iteration):

```json
{
  "from": "REVIEW",
  "status": "looks_good" | "needs_minor_polish" | "needs_major_revision",
  "iteration": 1,
  "feedback": ["concrete item 1", "concrete item 2"],
  "rationale": "one sentence"
}
```

The reviewer's `status` is informational only — the workflow always runs all N passes.

The moderator phase at the end of writer-editor and writer-editor-iter does not write a handoff JSON. `run_moderator` in `tui/agents.py:383` reads every existing `handoffs/*.json`, asks Claude for a one-line verdict (`CONTINUE` / `CONVERGED` / `STUCK`), yields it as a `Verdict` event, and persists the string into `state.json` under `verdict`. There is no `NNN_MOD.json` file — don't go looking for one.

### code-iter

Planner (`tui/workflows/code_iter.py`):

```json
{
  "from": "PLAN",
  "status": "plan_ready",
  "files_to_modify": ["path/to/file.py", "..."],
  "notes": "anything the implementer should know"
}
```

The implementer and reviewer handoffs follow each persona's own schema (see `personas/implementer.md` and `personas/code-reviewer.md`); the workflow only checks for file presence at `NNN_A2.json` / `NNN_REVIEW.json`. The reviewer reads `git diff` to see what changed.

The moderator phase at the end of code-iter also writes no handoff JSON. Same path as the writer flows — `run_moderator` yields a `Verdict` event and the string lands in `state.json`.

## state.json

After each round, the workflow writes `state.json` with at least `workflow`, `round`, `status`, `verdict`, the per-agent `*_session_id` values, and `last_handoff_num`. The orchestrator reads it on the next round so each agent's Claude session resumes instead of starting fresh.

## How chat differs

The `chat` workflow does not produce `draft.md` or handoff JSON. The per-launch session dir still gets created for transcript bookkeeping, and `state.json` records `workflow: chat` + the `chat_session_id`. The load-bearing chat session id, however, lives in `~/.config/agent-loop/chat_state.json` — see [state.md](state.md).
