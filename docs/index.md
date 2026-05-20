# agent-loop

agent-loop is a Textual TUI for driving small swarms of Claude agents at a project. You talk to a persistent buddy persona that remembers you across sessions; the buddy scopes the task and either answers directly or launches a multi-agent workflow against the workspace. Workflows live as Python modules in `tui/workflows/`; personas live as markdown files with YAML frontmatter in `personas/`. Per-run artifacts land in `sessions/<timestamp>_<slug>/`; the buddy's long-term memory lives in `~/.config/agent-loop/memory/`.

## Quickstart

```bash
cd ~/path/to/your/project
bin/agent-loop
```

The workspace defaults to `$PWD`. Override with `-w /abs/path` or by exporting `AGENT_LOOP_WORKSPACE`.

Primary keys (full list at [user-guide/keys.md](user-guide/keys.md)):

- **Enter** — send the brief (Ctrl+S is an alias).
- **Shift+Enter** / **Ctrl+J** — insert a newline.
- **F2** — pick personas per role (filtered to the current workflow's required roles).
- **F3** — pick workflow and iteration count.
- **Ctrl+Q** / **Esc** — quit. In chat the first Ctrl+Q triggers a 30 s wrap-up that writes `summary.md` and appends to `session_log.md` before exiting; a second press is the escape hatch.

The first launch lands in the `chat` workflow with the `buddy` persona. From there, ask the buddy to launch a workflow against the workspace, or hit F3 yourself and pick one.
