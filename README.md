# PolyCrew Bridge

PolyCrew Bridge lets one AI coding CLI give tasks to the others as subagents. From a Claude Code session you can hand a
review to Codex, a video to Antigravity (`agy`), or a question to a council of models from different families, and get
the answers back in the same conversation. It is a Python command line (`polycrew`), an MCP server and a generated Claude
Code plugin, with no runtime dependencies.

Each agent runs in its own CLI, with its own tools and its own sign-in. The bridge reads which CLI is ready, at its
usage limit or signed out, queues runs so the machine is not flooded, recovers from lost connections and stalls, and keeps
a record of every run.

## Requirements

- Python 3.9 or newer (standard library only), on macOS or Linux. The offline test suite runs on both in CI.
- At least one agent CLI, installed and signed in. `polycrew doctor` says what is missing and how to get it:
  Codex CLI, Claude Code, Antigravity CLI (`agy`) or Gemini CLI.
- ffmpeg and ffprobe, only for the media features (watching video frame by frame, shrinking large files).
- `--check` (the lead's own test command, run confined to the agent's folder) uses macOS's `sandbox-exec`. Where there is
  none, set `check_sandbox` to `false` with `polycrew config set check_sandbox false`.

## Install

From a clone (also puts `polycrew` on your PATH and installs the Claude Code plugin when `claude` is present):

```
git clone https://github.com/developerjillur/polycrew-bridge
cd polycrew-bridge
./setup.sh
```

Or as a Python application, from the clone:

```
pipx install .
```

## Quick start

```
polycrew doctor                                          # what is installed, signed in, and how to get what is not
polycrew status --refresh                                # every CLI: ready, limited or signed out, models, usage left
polycrew run codex "say hello in one line" --access read --wait    # any ready CLI works in place of codex
polycrew review --diff --wait 540                        # a review of your uncommitted changes by another model family
polycrew council "Should this be one service or two?" --wait 540   # models of different families answer, then vote
```

`polycrew --help` lists every command; `polycrew COMMAND --help` explains one. State lives in `~/.polycrew` (set
`POLYCREW_HOME` to move it).

## Licence

MIT, see `LICENSE`. Security reports: see `SECURITY.md`.
