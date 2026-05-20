# Keys

The bindings below are taken 1:1 from the `BINDINGS` list in `tui/app.py`. Keys marked priority fire even when the focused widget would otherwise consume the keystroke.

## Send and edit

- **Enter** — send the brief. Primary submit, like Claude Code.
- **Ctrl+S** — alias for Enter. Hidden from the footer.
- **Shift+Enter** — insert a newline. Only works in terminals that emit a distinct sequence for shift+enter (kitty-protocol terminals like Ghostty configured with `keybind = shift+enter=text:\n`).
- **Ctrl+J** — insert a newline. Universally portable fallback.

## Pickers and modes

- **F2** — open the persona picker. The picker is filtered to the roles the current workflow needs (e.g. `code-iter` shows planner / implementer / reviewer / moderator).
- **F3** — open the workflow picker. Lets you switch workflow and set the iteration count for workflows that support it.

## Paste

- **Ctrl+V** — smart paste. Tries `wl-paste -t image/png` first; an image lands in `~/.cache/agent-loop/clipboard/clip-<timestamp>.png` and a `[Image #N]` token is inserted into the input. Otherwise falls back to `wl-paste --no-newline` for text. Requires `wl-clipboard` on Wayland.

## Quit

- **Ctrl+Q** — quit. In chat with any user activity this turn, the first press triggers the session wrap-up: the buddy gets the `__WRAP_UP__<timestamp>` sentinel, writes `~/.config/agent-loop/sessions/<timestamp>/summary.md`, and appends one line to `~/.config/agent-loop/memory/session_log.md`. The wrap-up is bounded by a 30 s timeout. A second Ctrl+Q during wrap-up is the escape hatch — force exit.
- **Esc** — same as Ctrl+Q, hidden from the footer.

## Canvas scroll

The main canvas disables mouse capture so terminal text selection still works. These keys are the only way to scroll.

- **PageUp** / **PageDown** — scroll the canvas.
- **Ctrl+Home** — jump to the top.
- **Ctrl+End** — jump to the bottom and resume auto-scroll. Manual scroll otherwise pins the view; PageDown all the way to the bottom resumes auto-scroll too.

## Slash commands

Typed in the input bar, on their own line.

- `/img <abs-path>` — attach an image to the next submit.
- `/accept` (or `/done`) — finalize the current session; the next submit starts a fresh one.
- `/new` — abandon the current session and start fresh on the next submit.
- `/debrief` — chat-only. Tells the buddy to read the most recent non-chat workflow session (brief, draft, handoffs, state) and apply the debrief rubric from the persona. Cross-referenced from [workflows.md](workflows.md).
