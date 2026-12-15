# Safety and trust

What a delegated agent can read, write and reach, which sandbox each CLI runs in at each access level, what leaves
your machine, and which guards are locks and which are rails for well-behaved agents.

## Access levels

Every run has one of three levels. `write` is the default.

| Level | Meaning | Codex | Antigravity | Claude Code | Gemini CLI |
|---|---|---|---|---|---|
| `read` | no edits | sandbox `read-only` | `--mode plan` | permission mode `manual` | approval mode `plan` |
| `write` | edits inside the working folder | sandbox `workspace-write`, no network | `--mode accept-edits`: file edits, no shell | `acceptEdits`; shell commands follow your own Claude Code permission rules | `auto_edit` |
| `full` | no sandbox, no approval step | `danger-full-access` | permissions skipped | `bypassPermissions` | `yolo` |

Beyond the level there is one grant: `--grant network` gives a Codex write run the network, kept with that session.
Antigravity and Claude Code take no grant; what they deny at one level comes only with the next.

One setting changes the Antigravity row: with `"command"` in `targets.agy.write_allows`, its write runs use the
default mode, which has an open shell. Leave it out to keep `write` free of a shell.

## Full control is off

`full` is refused until you run `polycrew trust on` yourself, in a real terminal. It prints what it opens and asks
for a typed yes (`--yes` skips the question, not the terminal). From then on `full` is the default for Codex and
Antigravity (and the Gemini CLI, where it is on). You can still give less for one run with `--access write` or
`--access read`. The Claude Code target does not get `full` by default: it keeps your own Claude Code permission
rules unless you name `--access full` for one run. `polycrew trust status` shows the switch, and `polycrew trust off`
ends it.

At the start of a new full-access conversation (not in `--raw` runs), the agent is told: no sandbox, nobody approves
a step; stay inside the task's folders, delete or overwrite nothing outside them, and publish, send or delete nothing
unless the task says so; when that stands in the way, stop on a `BLOCKED:` line. These are instructions to the agent,
not a lock. Antigravity has no confined shell, so at `full` its shell can write wherever your account can.

## What a delegated agent can touch

- Its working folder (`-C`, or the folder you run from), any folder you add with `--add-dir`, and files you attach.
- An attached file outside the agent's folder is read where it is by a CLI that can read anywhere (Codex). For the
  others it is copied into the run's own folder first (300 MB at most) and stays there until `polycrew prune`.
- An Antigravity read or write run is told not to open paths outside its folder.
- A Codex write run has no network unless you grant it, and cannot write to `/tmp` or `$TMPDIR`: it gets a temp folder
  of its own inside the run's record.
- A run with write access cannot have the bridge's own code or the bridge's home folder inside its folder, since an
  agent that could edit them could edit its own guard.
- The `files changed:` line under the answer of a run that may edit is read from the working folder before and after
  the run. It does not follow `--add-dir` folders, `.git` or `node_modules`, and it stops at 20,000 files.

## One level only

An agent the bridge started cannot start bridge runs of its own. This is a fixed rule, not a setting, and it holds
whatever settings file or home folder the agent points at. "Started by the bridge" is read from the process table (a
bridge worker among the caller's ancestors), not only from an environment variable, so an agent's shell cannot claim
to be you by changing one.

Shared notes, named agents, settings, `cancel`, `steer` and `prune --yes` are yours: a bridged agent is refused.
`polycrew config set`, `polycrew trust on` and `off`, and `prune --yes` also need a real terminal.

## Credentials

- By default each CLI keeps its own vendor's variables. Other variables named like a credential (`*_API_KEY`,
  `*_TOKEN`, `*_SECRET`, `*_PASSWORD`, `*_CREDENTIALS`, `*_ACCESS_KEY`, `AWS_*`, `GH_*`, `GITHUB_*`) are held back, and so are the Claude Code session's
  `ANTHROPIC_*` and `CLAUDE_*` variables (except `CLAUDE_CONFIG_DIR`) and, below full access, your ssh agent.
- `targets.NAME.pass_env` names prefixes one CLI may keep. `pass_lead_env` turns the filter off and passes your
  environment through; leave it off unless you need it.
- An account's e-mail address is never stored: only the plan name and a one-way mark that shows when the account
  changed.
- The optional gateway's key is read for each call and never written, logged or shown. Once a gateway is set, its
  key variable is held back from every agent CLI ([The API gateway is optional](gateway-optional.md)).

## Your `--check` command

`--check` runs what the agent just wrote. Below full access it runs under macOS `sandbox-exec`: writes only in the
run's folder, a temp folder of its own and any folders you list in `check_writable`; no network; a handful of plain
environment variables. At full access, or with `check_sandbox` set to false, it runs unconfined. A check that needs
more (a package cache, the network) is better run by you after the run. On Linux there is no `sandbox-exec`, so a
check does not run by default; a confined check for Linux is on the roadmap.

## Pictures, designs and checks

- `polycrew image` starts the chosen CLI (Codex or Antigravity) at `write` access in the job folder, so its image
  tool can save the picture there. The judge, a model of another family, reads it at `read` access.
- `polycrew design` renders on your machine with Pillow and calls no model. `polycrew design fonts fetch` downloads a
  font and its licence over https only (http only for a local test server).
- `polycrew check` reads a file on your machine and calls no model.

See [Images, design and checks](images-design-check.md).

## What leaves your machine

- The bridge has no hosted server and no telemetry (its MCP server is a local process on stdio). It starts the CLIs
  you signed in to, and each one talks to its own vendor as it always does.
- The bridge's own network use is a plain connection test after a network cut, to see whether the network is back (a
  TCP connection, no data sent), the optional gateway if you set one (it gets the audio and the question you send
  it), and `polycrew design fonts fetch` when you ask for a font.
- Handing work across CLIs moves text between vendors: the task itself, an answer you hand over with `--from`, a
  council member's view of the other members' points, a peer reader's view of the author's report, a consult
  answerer's view of the agent's question, and a media file an agent asks Antigravity to look at (`--eye 0` turns
  that off). Hand over only what the other vendor may see.

## What is kept on your machine

`~/.polycrew` (mode 700, readable by your account only) holds every run's prompt, answer, tool events and errors. Keep
it private, and keep credentials out of prompts and command arguments. `polycrew prune` lists old records, and
`polycrew prune --yes` removes them.

## Rails, not locks

The guards that keep settings and control with you hold against a sandboxed agent, because the sandbox holds. An agent
that already has an unsandboxed shell (full access, or the Claude Code target under your own shell permission rules)
can get around them: the settings are a plain file in your account. Treat `full` as lending an agent your account.

## The machine

Runs work at a lower CPU priority (nice 5). At most four run at once by default (`max_parallel`), and the rest wait in
a queue in order of priority. When the machine is busy (a high load average while most cores are really in use, or
memory pressure on macOS), new runs start one at a time. A CLI that is turned off is never started, not even to read
its version.

## Reporting a security problem

See [SECURITY.md](../SECURITY.md).
