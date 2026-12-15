# Getting started with PolyCrew Bridge

Install PolyCrew Bridge on a machine with nothing on it and make a first round trip: check what the bridge sees, give
one task, send one follow-up.

## What you need

- **macOS.** CI runs on macOS. Linux is in progress: four tests need macOS's sandbox (`sandbox-exec`), which
  `--check` uses. Windows is not supported.
- **Python 3.9 or newer.** The bridge itself uses the standard library only. `polycrew design` also needs Pillow
  (below).
- **At least one supported CLI, installed and signed in.** These are the commands `polycrew doctor` prints when one
  is missing or signed out:

| CLI | Install | Sign in |
|---|---|---|
| Claude Code (`claude`) | `npm install -g @anthropic-ai/claude-code` | `claude auth login`, or run `claude` and type `/login` |
| OpenAI Codex CLI (`codex`) | `npm install -g @openai/codex` | `codex login` |
| Google Antigravity (`agy`) | Google Antigravity and its `agy` command, from Google's download page | `agy login` |
| Gemini CLI (`gemini`, experimental) | `npm install -g @google/gemini-cli` | run `gemini` and pick a sign-in, or set `GEMINI_API_KEY` |

- **Optional: `ffmpeg` and `ffprobe`** (with libx264 and AAC) for frame-by-frame video, smaller copies of large media
  files, and the offline test suite.

With one CLI the bridge runs tasks on it, but cross-family review and councils need a second model family. Two or
more CLIs is where the bridge starts to help.

## 1. Install

The package is not on PyPI yet. Install it from GitHub with pipx:

```bash
pipx install git+https://github.com/developerjillur/polycrew-bridge
```

Once it is published on PyPI, `pipx install polycrew-bridge` does the same.

Or from a clone:

```bash
git clone https://github.com/developerjillur/polycrew-bridge.git
cd polycrew-bridge
./setup.sh
```

From a clone, `pipx install .` also works if you want the command without the plugin.

`setup.sh` links `polycrew` into `~/.local/bin` and reads every CLI into the registry. When the `claude` command is
on your PATH, it also builds the Claude Code plugin and installs it from a local marketplace (`polycrew-local`). Start
a new Claude Code chat afterwards so the plugin loads. Run it again after an update; it refreshes what is there.

| Option | What it does |
|---|---|
| `./setup.sh --check` | changes nothing; says what is installed |
| `./setup.sh --no-mcp` | the plugin without its MCP server (subagents, skill and status lines only) |
| `./setup.sh --no-hook` | the plugin without the status lines at session start |
| `./setup.sh --no-claude` | only the `polycrew` command, nothing in Claude Code |
| `./setup.sh --full-control` | also turns full control on, so Codex and Antigravity run without sandbox or approval ([Safety and trust](safety.md)); leave it out unless you mean it |
| `./setup.sh --uninstall` | checks that the plugin and the link are this checkout's, then removes them; run records are kept. Where it cannot check (a plugin made with `--no-mcp`), add `--no-claude` to remove the link only |

The link and the plugin point at the checkout by its absolute path. If you move the folder, `setup.sh` will not
replace the old link in `~/.local/bin`: remove that link, then run `./setup.sh` again.

### The Claude Code plugin after a pipx install

pipx installs the command only. Without the plugin, Claude Code can still run `polycrew` through its shell tool. To
add the plugin, write it and install it the way `setup.sh` does:

```bash
polycrew integrate --out ~/.polycrew/claude-plugin --launcher "$(command -v polycrew)"
claude plugin marketplace add ~/.polycrew/claude-plugin
claude plugin install polycrew-bridge@polycrew-local
```

### The studio extra (only for `polycrew design`)

`polycrew design` renders with Pillow, which the package does not install by default. Add it to the pipx install:

```bash
pipx inject polycrew-bridge pillow
```

With pip, once the package is on PyPI: `pip install "polycrew-bridge[studio]"`. `polycrew image` and `polycrew check`
need nothing extra. The `studio` row of `polycrew doctor` says whether Pillow is found.

## 2. Check what the bridge found

```bash
polycrew doctor
```

| Row | What it tells you |
|---|---|
| `python` | the Python that runs the bridge (3.9 or newer) |
| `bridge home` | where settings and run records live (`~/.polycrew`), and whether it is writable |
| `codex`, `agy`, `claude`, `gemini` | each CLI's state and the path of its binary; a missing CLI adds `to get it, ...`, a signed-out one `to sign in, ...` |
| `ffmpeg` | found, or not found (only the media features need it) |
| `polycrew on PATH` | whether the command is linked |
| `ready targets` | the CLIs that can take work now; with none, it is marked `FIX` and says to get and sign in to one |
| `studio` | whether Pillow is installed (for `polycrew design`) and which CLIs' image tools are ready; never a failure |
| `claude plugin` | whether the plugin was made by this version of the bridge |
| `machine` | load, cores and memory, and whether runs are held to one at a time |
| `full control` | off unless you turned it on |

Every row reads `ok` or `FIX`. Doctor exits 0 when all rows are `ok`, and 1 otherwise. It prints install and sign-in
commands and never runs them for you.

A CLI is in one of these states:

| State | Meaning | What to do |
|---|---|---|
| `ready` | installed, and no sign-out or limit is known | nothing |
| `limited` | at a usage limit; the reset time is shown | wait, or give the task to another CLI |
| `signed-out` | installed, not signed in | the sign-in command from the table above |
| `missing` | not found on the PATH | install it, or give its path: `polycrew config set targets.codex.bin /path/to/codex` |
| `disabled` | turned off in the bridge config | `polycrew config set targets.NAME.enabled true` |
| `unread` | not read yet | `polycrew status --refresh` |

Claude Code has no sign-in or usage probe the bridge can read without starting it, so it shows as `ready` until a run
meets a sign-in failure or a limit.

`polycrew status --compact` shows one line per CLI, with its state and models. Plain `polycrew status` adds the usage
windows, what each CLI can read and its access modes, and `polycrew status --refresh` reads every CLI again now.

## 3. Give a first task

```bash
polycrew run codex "List the functions in src/ that have no test." --access read --wait
```

What comes back: the answer, and the run and session ids. Without `--access`, a run gets `write`: edits inside the
working folder, which is the folder you run from unless you name another with `-C DIR`. A run that may edit also
reports `files changed: ...` under its answer.

## 4. Send a follow-up

Name the session with `-n`, then continue the same native conversation with `polycrew send`. The CLI keeps what it
already read and did.

```bash
polycrew run codex "Read src/parser.py and explain how it handles empty input." --access read -n parser --wait
polycrew send parser "Now add a test for that case in tests/test_parser.py." --access write --wait
```

## Where things are

- `~/.polycrew` holds the registry, the settings and every run's record (`run.json`, `prompt.md`, `events.jsonl`,
  `stderr.txt`, `result.md` and the CLI's own lines), readable by your account only. `POLYCREW_HOME` moves it.
- `polycrew show RUN` prints a short view of the record (times, task, answer, files changed, usage) and the command
  that opens the same conversation in the CLI itself (`codex resume ID`, `agy --conversation ID`,
  `claude --resume ID`). `polycrew result RUN` prints the whole answer.
- `polycrew inbox` lists results nobody has read yet.
- `polycrew config show` prints the settings; `polycrew config set KEY VALUE` changes one, in your own terminal only.

## Next

- [Use Codex from Claude Code](use-codex-from-claude-code.md)
- [Use Gemini from Claude Code: video, audio, frame by frame](use-gemini-from-claude-code.md)
- [Cross-model code review](cross-model-code-review.md)
- [Council](council.md)
- [Images, design and checks](images-design-check.md)
- [Call Codex and Gemini from scripts and Python](scripts-and-python-client.md)
- [The API gateway is optional](gateway-optional.md)
- [Safety and trust](safety.md)
