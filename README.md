<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/banner-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="docs/media/banner-light.png">
    <img alt="PolyCrew Bridge: hand off work between AI coding CLIs." src="docs/media/banner-light.png" width="100%">
  </picture>
</h1>

<p align="center">Claude Code hands tasks to Codex and Gemini (through Antigravity) as subagents, under the plans you already have. No extra API key.</p>

<p align="center">
  <a href="https://github.com/developerjillur/polycrew-bridge/actions/workflows/tests.yml"><img alt="Tests" src="https://github.com/developerjillur/polycrew-bridge/actions/workflows/tests.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue.svg"></a>
  <a href="https://www.python.org/downloads/"><img alt="Python 3.9+" src="https://img.shields.io/badge/python-3.9%2B-blue.svg"></a>
  <img alt="Platform: macOS, Linux in progress" src="https://img.shields.io/badge/platform-macOS%20%7C%20Linux%20in%20progress-lightgrey.svg">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> · <a href="#features">Features</a> · <a href="#gallery">Gallery</a> · <a href="#how-it-works">How it works</a> · <a href="#docs">Docs</a> · <a href="#faq">FAQ</a>
</p>

Each coding CLI is built around one vendor's models: Claude in Claude Code, GPT in Codex, Gemini in Antigravity.
Claude Code can't watch a video and has no built-in image tool, and a second opinion from another model family, or a
council of several, means another CLI. PolyCrew Bridge lets the CLI you work in hand that task to another one as a
subagent. The other CLI works in its own session, with its own tools and permission rules, and its answer comes back
to your conversation, with the whole text kept on disk.

<p align="center"><img src="docs/media/demo.gif" alt="A replay of a real run: polycrew review on stats.py with Codex as the reviewer. After 36 seconds Codex’s three findings come back, each with what breaks and a fix." width="820"></p>

<p align="center"><sub>A replay of a real run: polycrew asks Codex to review a file with two planted bugs. Codex finds both in 36 seconds.</sub></p>

## Quick start

Four steps. Each one says what it needs and how to tell it worked.

### Step 1. Have at least one AI coding CLI, signed in

PolyCrew Bridge runs the CLIs you already have, under your own plans. One is enough to start; two from different
vendors open up reviews, councils and second opinions across model families.

| CLI | Install | Sign in |
|---|---|---|
| Claude Code | `npm install -g @anthropic-ai/claude-code` | `claude auth login` (or run `claude` and type `/login`) |
| Codex CLI | `npm install -g @openai/codex` | `codex login` |
| Gemini CLI | `npm install -g @google/gemini-cli` | a Gemini API key (`GEMINI_API_KEY`); Google no longer serves it to individual Gemini Code Assist sign-ins |
| Antigravity (`agy`) | from Google's Antigravity download page | `agy login` |

You also need Python 3.9 or newer (`python3 --version`). Nothing else: no API key, no account with us.

### Step 2. Install PolyCrew Bridge

One line. It checks Python, installs the bridge with pipx (and pipx itself for your user if it is missing, never with
sudo), then starts the guided setup:

```bash
curl -fsSL https://raw.githubusercontent.com/developerjillur/polycrew-bridge/main/install.sh | sh
```

Prefer to see each command? Do the same by hand:

```bash
pipx install git+https://github.com/developerjillur/polycrew-bridge
polycrew setup
```

(`pipx install polycrew-bridge` will work once the package is on PyPI. From a clone, `./setup.sh` does the same.)

### Step 3. Let the guided setup connect your CLIs

`polycrew setup` walks through seven numbered steps: it finds every AI CLI on the machine, prints the install or
sign-in command for any that is missing or signed out, puts `polycrew` on your PATH, and asks for each CLI it found:
"Connect polycrew to Codex CLI? [Y/n]". A yes registers the bridge in that CLI (its MCP tools and a short skill), with a
backup of any config file it edits. Add `--dry-run` to see every file and command first without changing anything, and
`--yes` to answer yes to all. One CLI at a time: `polycrew connect codex`, and `--remove` undoes exactly what it added.
The whole output of a real dry run is in [Getting started](docs/getting-started.md#what-the-guided-setup-does).

| Host | Status | What `connect` adds |
|---|---|---|
| Claude Code | tested | a local plugin: relay agents, the skill, a session-start status line, the MCP server |
| Codex CLI | tested (MCP round trip) | the MCP server with long-call timeouts in `config.toml`, a skill in `~/.codex/skills` |
| Gemini CLI | experimental | the MCP server at user scope, a skill in `~/.gemini/skills` |

| Antigravity | tested (MCP round trip) | a plugin folder installed with `agy plugin install` |

When setup ends, check the result at any time:

```bash
polycrew doctor
```

Every row says `ok` or names its fix. A missing CLI gets the way to install it and a signed-out one its sign-in
command, printed, never run for you.

### Step 4. Try it

Open a new chat in the CLI you connected and ask in plain words:

| In | Ask |
|---|---|
| Claude Code | "Get a review of my uncommitted changes from Codex." |
| Codex | "Use the polycrew tools to ask Gemini for a second opinion on this file." |
| Antigravity or Gemini CLI | "Use the polycrew tools: which AI CLIs are ready, and how much limit is left?" |
| Any terminal | `polycrew review --diff --wait 540` |

Real output of a terminal review, on a small `stats.py` with two planted bugs (the demo folder shortened to `~/demo`):

```text
review v-e4b55be8 | ended | verdict: fix-first | 3 findings
  codex: done in 36s, 3 findings, says fix-first
codex: top_three returns the lowest scores in ascending order, directly contradicting its documented behavior. average crashes on empty input and can produce incorrect results for floating-point scores. All three failures were reproduced without modifying any files.
1. [major] stats.py:6 | An empty list causes division by zero. The function neither documents a nonempty-input requirement nor explicitly handles empty input. | codex
   breaks: average([]) raises ZeroDivisionError.
   fix: Check for an empty list before dividing, raise a descriptive ValueError, and document that behavior.
2. [major] stats.py:11 | Sorting in ascending order and taking the first three elements returns the lowest scores, contradicting the docstring on line 10. | codex
   breaks: top_three([1, 4, 2, 3]) returns [1, 2, 3] instead of [4, 3, 2].
   fix: Replace the return statement with return sorted(scores, reverse=True)[:3].
3. [minor] stats.py:5 | Naive floating-point accumulation can overflow or lose significant values even when the correct mean is representable. | codex
   breaks: average([1e308, 1e308]) returns infinity instead of 1e308. average([1e16, 1.0, -1e16]) returns 0.0 instead of approximately 0.3333333333333333.
   fix: Import statistics and replace the manual accumulation and division with return statistics.mean(scores). This also handles empty input by raising StatisticsError, a subclass of ValueError.
Check each finding against the code before you act on it: a reviewer can be wrong. Grade a reviewer's work with `polycrew grade RUN 1-5`: the picker counts it.
```

### Or let your AI CLI install it for you

Paste one of these into the CLI you use. It runs the same steps and tells you what it found. Each CLI asks before a
command that needs the network or writes outside your project: say yes to the install commands it names.

<details>
<summary><b>Prompt for Claude Code</b></summary>

```text
Install PolyCrew Bridge (https://github.com/developerjillur/polycrew-bridge) for me, step by step:
1. Check that python3 is 3.9 or newer. Check that pipx is installed; if it is not, install it for my user with
   `python3 -m pip install --user pipx` and run `python3 -m pipx ensurepath`. Never use sudo.
2. Run `pipx install git+https://github.com/developerjillur/polycrew-bridge`.
3. Run `polycrew setup --yes` and show me its output.
4. Run `polycrew doctor`. Tell me in plain words which AI CLIs are ready, which are missing or signed out, and the
   exact command that fixes each one. Do not run any sign-in command for me.
5. Tell me to start a new chat so the plugin loads, and give me one thing to try first.
```
</details>

<details>
<summary><b>Prompt for Codex CLI</b></summary>

```text
Install PolyCrew Bridge (https://github.com/developerjillur/polycrew-bridge) for me, step by step. Ask me before each
command that needs the network or writes outside this folder.
1. Check that python3 is 3.9 or newer. Check that pipx is installed; if it is not, install it for my user with
   `python3 -m pip install --user pipx` and run `python3 -m pipx ensurepath`. Never use sudo.
2. Run `pipx install git+https://github.com/developerjillur/polycrew-bridge`.
3. Run `polycrew setup --yes` and show me its output, including what it wrote to my Codex config.
4. Run `polycrew doctor`. Tell me in plain words which AI CLIs are ready, which are missing or signed out, and the
   exact command that fixes each one. Do not run any sign-in command for me.
5. Tell me to start a new Codex session so the polycrew tools load, and give me one thing to try first.
```
</details>

<details>
<summary><b>Prompt for Antigravity or Gemini CLI</b></summary>

```text
Install PolyCrew Bridge (https://github.com/developerjillur/polycrew-bridge) for me, step by step. Ask me before each
command that needs the network or writes outside this folder.
1. Check that python3 is 3.9 or newer. Check that pipx is installed; if it is not, install it for my user with
   `python3 -m pip install --user pipx` and run `python3 -m pipx ensurepath`. Never use sudo.
2. Run `pipx install git+https://github.com/developerjillur/polycrew-bridge`.
3. Run `polycrew setup --yes` and show me its output.
4. Run `polycrew doctor`. Tell me in plain words which AI CLIs are ready, which are missing or signed out, and the
   exact command that fixes each one. Do not run any sign-in command for me.
5. Tell me to start a new session (in Gemini CLI, in a folder I trust) so the polycrew tools load, and give me one
   thing to try first.
```
</details>

## Features

Every command explains itself with `polycrew COMMAND --help`.

| Hand off work | Why it helps you | Command |
|---|---|---|
| Gives a task to Codex, Antigravity, Claude Code, the Gemini CLI, `auto` or a named agent | Another model works in its own CLI, with its own tools and permission rules, and you get its answer | `polycrew run codex "TASK" --wait` |
| Continues the same conversation | The agent keeps what it read and did, so a follow-up is one line | `polycrew send NAME "..."` |
| Turns an agent while it works: its current turn stops, your instruction is the next turn | You change course without starting over | `polycrew steer NAME "..."` |
| Stops one run, or every run | One command ends what you started | `polycrew cancel RUN`, `polycrew cancel --all` |
| Saves a CLI, model, effort, access and role under one name | Set up a reviewer once, call it as `@reviewer` | `polycrew agent add NAME -t codex` |
| Puts your shared notes (for a project, or for one CLI) above a new session's task | Agents start with your project's facts and decisions | `polycrew memory add "..."` |
| Hands an earlier answer to another CLI (a long one is cut to fit) | Work moves between vendors without copy and paste | `polycrew run agy --from RUN "..."` |

| Second opinions from another model family | Why it helps you | Command |
|---|---|---|
| Reviewers from outside the author's family (Claude unless you pass `--author gpt` or `gemini`), one blind brief, findings merged | A second family can catch what the first missed | `polycrew review --diff --wait 540` |
| A council: members answer alone, then vote on each other's points | You see what is disputed and what is agreed, then you decide | `polycrew council "QUESTION" --wait 540` |
| A peer read by another family when the work is done; a serious finding goes back to the author once | A review built into the task | `polycrew run codex "TASK" --peer` |
| Lets an agent ask another family for an opinion mid-task | A stuck agent can get a second view without you | `polycrew run codex "TASK" --consult 2` |

| Video, audio, pictures and checks | Why it helps you | Command |
|---|---|---|
| Has a video or an audio file watched or heard (Gemini opens the file itself) | Claude Code can't watch a video; it can ask a CLI that can | `polycrew eye demo.mp4 "QUESTION" --wait` |
| Shows the model every frame of a stretch, each with its own time drawn on it (needs ffmpeg) | Find the exact frame where a bug shows | `polycrew eye bug.mov "..." --range 0:41-0:43 --wait` |
| Makes or edits a picture with Codex's or Antigravity's image tool, checked by code | Pictures from a CLI that cannot draw, with the brief kept beside them | `polycrew image generate "BRIEF"` |
| Lays out logos, banners and cards as layers, with a contrast and safe-zone lint (needs Pillow) | Words are typeset from real fonts, never drawn by an image model | `polycrew design new --preset og-image` |
| Flags claims with no evidence beside them: tests pass, pushed, missing paths, numbers a cited file does not hold | Catch an unbacked "done" before you send it | `polycrew check REPORT.md --root .` |

| Know who is ready and who is best | Why it helps you | Command |
|---|---|---|
| Every CLI's state: ready, at its limit (with the reset time when the CLI gives one), signed out or missing | No guessing which CLI can take work now | `polycrew status` |
| The models with their effort levels, the usage left, what each CLI can read and make | You choose a model knowing its limits | `polycrew models`, `usage`, `caps` |
| Checks the setup, with the install or sign-in command for what is missing | One command says what to fix | `polycrew doctor` |
| Suggests a ready CLI, model and effort for a kind of task, from a starting order and your own record | `polycrew run auto` routes for you and says why | `polycrew pick --kind review` |
| Your 1 to 5 mark for an answer you checked | Your grades move the picker's order | `polycrew grade RUN 4 "why"` |
| What your runs show per CLI, model and kind; small tasks with known answers to measure them (uses your quota) | You choose from your own record | `polycrew stats`, `bench` |

| Runs you can leave alone | Why it helps you | Command |
|---|---|---|
| Proof before "done": your test command, a file the task has to write, a JSON Schema (types, fields, nesting) | Failed work goes back to the agent; a check that still fails ends the run `failed`, never `done` | `--check "make test"`, `--expect`, `--schema` |
| A queue: four runs at once by default, a lower CPU priority (nice 5), one at a time on a busy machine | Helps keep your machine usable | `polycrew ps`, `priority RUN high` |
| Retries after a lost connection or a stall (two by default), in the same conversation where the CLI allows; a usage limit stops with the reset time or waits | A network cut doesn't end a long task on the first try | `--on-limit wait`, `--fallback agy`, `polycrew resume RUN` |
| Explains how a run ended, from its record: cause, tries, the CLI's last error lines, what to do next | No digging through logs | `polycrew why RUN` |
| Follows and reads back a run: live steps, the whole answer, the event log, a session as one text, where the time went | Long answers stay whole, also in pipes and files | `polycrew watch`, `wait`, `result`, `log`, `transcript`, `profile` |
| Lists recent runs and sessions, one run's summary, recent unread results and the bridge's own journal | You find a run again while you work on other things | `polycrew runs` (or `list`), `sessions`, `show`, `inbox`, `journal` |

| Use it from your tools | Why it helps you | Command |
|---|---|---|
| One read-only question from a script, one JSON object on stdout for an answer or a failure (a usage error exits 2) | A script can call Codex or Gemini and tell a limit from a bad answer | `polycrew ask codex --want-json "..."` |
| A Python client that needs only the standard library | Ask from your own code: `client.ask("codex", prompt)` | `from polycrew_bridge import client` |
| An MCP server with 20 tools (`bridge_run`, `bridge_review`, `bridge_council`, `bridge_eye` and more) | Your MCP host calls the bridge as tools | `polycrew mcp` |
| A Claude Code plugin: relay subagents per CLI (`polycrew relay`), a skill, the MCP server, status lines at session start (`polycrew hook`) | You ask in plain words from Claude Code | `./setup.sh` (or `polycrew integrate --out DIR`, then `claude plugin install`) |
| An optional API gateway: an OpenAI-compatible endpoint that takes audio | GPT can hear an audio file; nothing else needs it | `polycrew config set gateway.url URL` |

| Safety and upkeep | Why it helps you | Command |
|---|---|---|
| Three access levels: `read`, `write` (the default) and `full`, which stays off until you turn it on in your own terminal | You give each run the access it needs | `--access read`, `polycrew trust on` |
| Settings that refuse a bridged agent's shell (a rail for honest agents, not a lock) | A well-behaved agent can't change its own settings | `polycrew config show` |
| Lists old run records, removes them with `--yes` | Your history stays tidy | `polycrew prune` |
| Prints the version | Bug reports name the build | `polycrew version` |

## Gallery

<table>
  <tr><td width="50%"><img src="docs/media/card-doctor.png" alt="Terminal output of polycrew doctor on a first run: four CLIs ready, one item marked FIX with the command that fixes it."><br><code>polycrew doctor</code>: what is ready, and the command that fixes what is not.</td>
      <td width="50%"><img src="docs/media/card-review.png" alt="Terminal output of polycrew review: Codex, a reviewer from another model family, returns three findings on stats.py, each with what breaks and a fix."><br><code>polycrew review</code>: three findings from Codex, each with what breaks and a fix.</td></tr>
  <tr><td width="50%"><img src="docs/media/card-council.png" alt="Terminal output of polycrew council: Codex and Antigravity answer a design question alone, keep their positions, and the disputed and agreed points are counted."><br><code>polycrew council</code>: two families answer alone, then vote on each other's points.</td>
      <td width="50%"><img src="docs/media/card-eye.png" alt="Antigravity answers polycrew eye: the green square shows only at 0003.333 and 0003.367, beside the labelled frame sheet it read."><br><code>polycrew eye</code>: every frame of a stretch, each with its own time.</td></tr>
  <tr><td width="50%"><img src="docs/media/card-image.png" alt="A photo of a sourdough loaf cooling on a wire rack by a window, made by polycrew image with Antigravity's image tool and judged PASS by Codex, beside the brief it was made from."><br><code>polycrew image</code>: Antigravity draws, Codex judges, the brief stays beside it.</td>
      <td width="50%"><img src="docs/media/card-design.png" alt="An example of layered design: this project's social preview shown as its fill, shapes, text and logo layers, and the finished 1280 by 640 image."><br><code>polycrew design</code>: a social card built from layers, typeset from real fonts.</td></tr>
  <tr><td width="50%"><img src="docs/media/card-check.png" alt="An example report checked by polycrew check: two claims, &quot;All tests pass&quot; and &quot;Pushed to main&quot;, are flagged because no evidence backs them."><br><code>polycrew check</code>: two claims flagged because nothing beside them backs them.</td>
      <td width="50%"><img src="docs/media/card-hosts.png" alt="Four tiles: the four CLIs, with what each does as a target today and how far each is as a host."><br>Claude Code, Codex and Antigravity host the bridge today; Gemini CLI is an experimental host.</td></tr>
</table>

## How it works

![How PolyCrew Bridge works: a host such as Claude Code calls polycrew, which picks a ready CLI, starts it headless in its own session with checks and recovery, and returns the whole answer.](docs/media/diagram.svg)

1. You, a script or Claude Code call `polycrew run`, `review`, `council`, `eye` or one of the MCP tools.
2. The bridge reads which CLI is installed, signed in or at its limit, and takes the one you named or the best ready one.
3. It starts that CLI headless in its own session, at the access level you gave, through a queue.
4. A worker reads the CLI's events, recovers from a lost connection or a stall, and runs your checks.
5. The whole answer comes back with a session to follow up in (and the files changed, for a run that may edit), and
   the record stays in `~/.polycrew`.

## Use cases

- **Review before you merge.** A model from another family reads the branch's diff cold and names file and line:
  `polycrew review --diff main --wait 540`. Add `--panel 2` for up to two reviewers.
- **A second opinion on a hard bug.** Give Codex the failing case at read access and keep the session for questions:
  `polycrew run codex "Why does test_retry fail one run in ten?" --access read -n flaky --wait`.
- **A council on a design choice.** `polycrew council "Postgres or Redis for the job queue? Choose one." docs/queue.md --mode decide --wait 540`.
  Read the disputed points first. You decide.
- **Check a screen recording frame by frame.** Find the second with a plain look, then read every frame of it:
  `polycrew eye bug.mov "When does the error banner first appear?" --wait`, then show it every frame with `--range 0:41-0:43`.
- **A picture for your README from a CLI that cannot draw.** Claude Code has no built-in image tool. Codex and
  Antigravity have one: `polycrew image generate "BRIEF" --by codex --final`, where `--final` asks another family to
  judge it.
- **A banner in layers.** Start from a platform preset, edit the words, then lint and render:
  `polycrew design new --preset og-image --out card.json`, `polycrew design lint card.json`, `polycrew design render card.json`.
- **Check a report before you say "done".** `polycrew check REPORT.md --root .` flags "tests pass" with no test
  result beside it, paths that do not exist and numbers a cited file does not hold.
- **Run Codex from a script.** One read-only question, one JSON object on stdout:
  `polycrew ask codex --schema verdict.schema.json -f question.txt`.

## What it is not

It is not a hosted model API or an API gateway. It starts the vendors' own agent CLIs on your machine: the other
agent reads your repository, uses its own tools under its own permission rules, edits files at the access level you
give it and keeps its own conversation for follow-ups. Its limits, before you install it:

| CLI | As a target (takes tasks) | As a host (calls the bridge) |
|---|---|---|
| Claude Code (`claude`) | yes; reads images | tested, through the plugin and MCP |
| Codex CLI (`codex`) | yes; reads images, reads video as frame pictures, makes images | tested: `polycrew connect codex`, an MCP round trip from Codex proven |
| Antigravity (`agy`) | yes; reads images, watches video, hears audio, makes images | tested: `polycrew connect antigravity`, an MCP round trip from Antigravity proven |
| Gemini CLI (`gemini`) | experimental: needs a Gemini API key (Google refuses individual Code Assist sign-ins); `polycrew doctor` says so | experimental: `polycrew connect gemini`, the server connects, no model round trip yet ([help wanted](https://github.com/developerjillur/polycrew-bridge/issues?q=is%3Aissue+label%3A%22help+wanted%22)) |

- **Hosts.** Claude Code, Codex and Antigravity are tested hosts. Gemini CLI is connected by `polycrew connect`, but
  Google no longer serves it to individual Gemini Code Assist sign-ins, so a model round trip from it needs a Gemini
  API key and is not proven yet. Any shell can run `polycrew`.
- **Platforms.** CI runs on macOS. Linux is in progress: four tests need macOS's sandbox, because below full access
  `--check` runs confined under `sandbox-exec`. Windows is not supported.
- **Setup.** You install each CLI and sign in to it yourself. `polycrew doctor` says how to get and sign in to each.
- **Vendor limits.** Each vendor's rate and usage limits apply to every run. The bridge can wait for a reset or hand
  the task to another CLI. It can't raise a limit.
- **Findings.** A review finding, a council point and a `polycrew check` result are claims to check, not facts.

## FAQ

**Do I need an API key?** No. The bridge starts each CLI under the sign-in it already has. The one optional key
belongs to an [API gateway](docs/gateway-optional.md).

**What does it cost?** The bridge is free (MIT) and spends nothing itself. Each run counts against the plan that CLI
is signed in to, so your own plans and their terms apply. If you set up the optional gateway, whoever runs that
endpoint bills its calls. `polycrew usage` shows what is left where a CLI reports it; the Claude CLI doesn't.

**Which CLIs does it drive?** The Codex CLI, Antigravity (`agy`) for Google's Gemini models, Claude Code as a
separate session, and the Gemini CLI as an experimental target.

**Does it send my code anywhere new?** The bridge has no hosted server and no telemetry. It hands a task only to agent
CLIs on your machine: the ones you name or let it pick (`auto`, a review, a council), and Antigravity when an agent
that can't watch video asks for a look at a file it was given (`--eye 0` turns that off). Each CLI talks to its own
vendor as it always does, so that vendor sees what you hand over. The bridge itself connects out only for a
connection test after a network cut, the optional gateway (which gets the audio you send it) and a font you ask
`polycrew design` to fetch.

**Does it work on Windows?** No. macOS is supported today, and Linux is in progress.

**Do I need the gateway?** No. Without one, Gemini on Antigravity watches video and hears audio, and GPT reads a
video's frames as pictures. A gateway adds one thing: GPT hearing an audio file.

**How is it different from calling the CLI myself?** You can run `codex exec` yourself. The bridge adds what a script
around it would need: which CLI is ready or at its limit, a queue that keeps the machine usable, the same
conversation continued after a network cut, your test command run on the work, every answer kept whole on disk,
follow-ups by session name, and reviews and councils merged into one list.

**Can it run unattended?** Yes, inside your CLIs' limits. Without `--wait`, `polycrew run` returns and the work goes on
in the background. `--on-limit wait` waits for a usage reset up to six hours away by default, and `--fallback agy`
hands the task to another CLI when this one is limited, signed out or unreachable. A run never waits for an approval:
what its access level doesn't allow is denied. When an agent stops to ask you something, the run says so
(`NEEDS AN ANSWER`, or `ends on a question`); reply with `polycrew send`. `polycrew inbox` lists recent unread results.

**Where are my runs kept, and who can read them?** In `~/.polycrew` (or `POLYCREW_HOME`), set to your account only
(mode 700): each run's task, raw output and answer. Treat it like the CLIs' own history. `polycrew prune` lists old records.

**What if only one CLI is installed?** `polycrew run` still works on it. A review needs a reviewer outside the
author's family (Claude unless you say otherwise) and a council needs two members to vote, so a second vendor's CLI
opens those up.

## Docs

- [Getting started](docs/getting-started.md): install, the plugin, doctor's rows, a first task and follow-up
- [Use Codex from Claude Code](docs/use-codex-from-claude-code.md): relay subagents, checks, access, recovery
- [Use Gemini from Claude Code](docs/use-gemini-from-claude-code.md): video, audio, frame by frame
- [Cross-model code review](docs/cross-model-code-review.md) and [Council](docs/council.md)
- [Images, design and checks](docs/images-design-check.md): `polycrew image`, `design` and `check`
- [Scripts and the Python client](docs/scripts-and-python-client.md)
- [The API gateway is optional](docs/gateway-optional.md)
- [Safety and trust](docs/safety.md): access levels, what leaves your machine, rails and locks

## Contributing

Issues and pull requests are welcome, above all for Gemini CLI as a host and for Linux. The offline tests
need no account and spend nothing: stand-in CLIs under `tests/fakes/` replay the real CLIs' event shapes.

```bash
python3 -m unittest discover -s tests -p 'test_*.py'    # the media tests also need ffmpeg and ffprobe
```

## Security and licence

Report a vulnerability privately, as [SECURITY.md](SECURITY.md) explains. MIT licence, see [LICENSE](LICENSE).

If PolyCrew Bridge saves you a trip between terminals, a star helps other developers find it.
