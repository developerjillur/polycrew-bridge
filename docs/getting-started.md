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

One line installs the bridge with pipx and starts the guided setup:

```bash
curl -fsSL https://raw.githubusercontent.com/developerjillur/polycrew-bridge/main/install.sh | sh
```

By hand, the package is not on PyPI yet, so install it from GitHub with pipx and run the setup yourself:

```bash
pipx install git+https://github.com/developerjillur/polycrew-bridge
polycrew setup
```

### What the guided setup does

`polycrew setup` goes through seven numbered steps and asks before it connects each CLI. `--dry-run` shows every file and command first and changes nothing; `--yes` answers yes to all. This is a real dry run on a machine with all four CLIs signed in (paths shortened):

```text
PolyCrew Bridge setup (dry run: nothing is changed)
  It checks Python, finds your AI CLIs, and lets them use the bridge. It never asks for or stores a key.

Step 1 of 7: Python
  ok   Python 3.9.6 at /usr/bin/python3

Step 2 of 7: Finding the AI CLIs on this machine
  ok   Claude Code            2.1.347 (Claude Code), sign-in not checked, ~/.local/bin/claude
  ok   Codex CLI              codex-cli 0.177.3, signed in, ~/.local/bin/codex
  ok   Gemini CLI             0.46.0, signed in, /opt/homebrew/bin/gemini
  ok   Antigravity CLI (agy)  1.5.31, signed in, ~/.local/bin/agy

Step 3 of 7: The polycrew command on your PATH
  would link   ~/.local/bin/polycrew -> ~/polycrew-bridge/bin/polycrew
  ok   ~/.local/bin is on your PATH

Step 4 of 7: Reading every CLI into the registry
  would run  polycrew status --refresh (versions, sign-in, models, limits of each CLI; writes only ~/.polycrew)

Step 5 of 7: Which CLIs should use PolyCrew Bridge
  Connect polycrew to Claude Code? [Y/n]  (dry run: not asked)
  Connect polycrew to Codex CLI? [Y/n]  (dry run: not asked)
  Connect polycrew to Gemini CLI? (experimental) [Y/n]  (dry run: not asked)
  Connect polycrew to Antigravity CLI (agy)? [Y/n]  (dry run: not asked)

Step 6 of 7: Connecting

Connecting Claude Code
  would write ~/.polycrew/claude-plugin (marketplace polycrew-local, plugin polycrew-bridge: relay agents, the skill, a session-start status hook, the MCP server)
  would run   claude plugin marketplace add ~/.polycrew/claude-plugin
  would run   claude plugin install polycrew-bridge@polycrew-local
  Start a new Claude Code chat to load the plugin.
  dry run: nothing was changed

Connecting Codex CLI
  would copy  ~/.codex/config.toml to config.toml.polycrew-backup
  would run   codex mcp add polycrew -- ~/polycrew-bridge/bin/polycrew mcp
  would edit  ~/.codex/config.toml: [mcp_servers.polycrew] gets tool_timeout_sec 3600 (Codex's default of 60 s would cut a long wait), startup_timeout_sec 30, env_vars ["POLYCREW", "POLYCREW_DEPTH", "POLYCREW_HOME"] (every other line stays)
  would write ~/.codex/skills/polycrew/SKILL.md (a skill that says when to use the tools)
  dry run: nothing was changed

Connecting Gemini CLI (experimental: not yet proven by a live model round trip)
  would copy  ~/.gemini/settings.json to settings.json.polycrew-backup
  would run   gemini mcp add --scope user --description 'PolyCrew Bridge' polycrew ~/polycrew-bridge/bin/polycrew mcp
  would write ~/.gemini/skills/polycrew/SKILL.md (a skill that says when to use the tools)
  Gemini CLI lists a server as Disabled in a folder it does not trust yet; trust the folder where you work and it connects.
  Google no longer serves the Gemini CLI to individual Gemini Code Assist sign-ins; with one of those, use Antigravity (`polycrew connect antigravity`) or a Gemini API key.
  dry run: nothing was changed

Connecting Antigravity CLI (agy)
  would write ~/.polycrew/agy-plugin/polycrew (plugin.json, skills/polycrew/SKILL.md, mcp_config.json)
  would run   agy plugin validate ~/.polycrew/agy-plugin/polycrew (read-only; the install only follows when it passes)
  would run   agy plugin install ~/.polycrew/agy-plugin/polycrew
  Antigravity loads a plugin's MCP server only while you are signed in: agy login
  dry run: nothing was changed

Step 7 of 7: Check, and what to try next
  would run  polycrew doctor (the short table of what is ready)

+------------------------------------------------------------------------------------+
| Try this next  (what would be connected)                                           |
|                                                                                    |
| In a terminal:  polycrew status                                                    |
| In Claude Code, open a new chat and ask:                                           |
|     "how much limit is left on each of my AI CLIs?"                                |
| In Codex, open a new session and ask:                                              |
|     "Use the polycrew tools: which AI CLIs are ready, and how much limit is left?" |
| In Gemini CLI, open a new session and ask:                                         |
|     "Use the polycrew tools: which AI CLIs are ready, and how much limit is left?" |
| In Antigravity, signed in, open a new session and ask:                             |
|     "Use the polycrew tools: which AI CLIs are ready, and how much limit is left?" |
+------------------------------------------------------------------------------------+
Experimental: Gemini CLI. It is registered, but a model round trip from it is not proven yet.
```

### Connect or disconnect one CLI

```bash
polycrew connect codex --dry-run   # see what it would write
polycrew connect codex             # do it
polycrew connect codex --remove    # undo exactly what it added
```

Hosts are `claude`, `codex`, `gemini`, `antigravity` or `all`. Any config file it edits is backed up beside itself first. In Codex's app or TUI, Codex asks before each polycrew tool call; `codex exec` cannot ask, so for scripts add `default_tools_approval_mode = "approve"` under `[mcp_servers.polycrew]` in `~/.codex/config.toml` yourself if you want those calls to run unasked.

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
