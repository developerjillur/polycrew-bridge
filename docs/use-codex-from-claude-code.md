# Use Codex from Claude Code

To use Codex from Claude Code, PolyCrew Bridge hands a task to OpenAI's Codex CLI and brings the answer back, the way
Claude Code uses any subagent. Codex works in its own session, under its own sign-in, with its own sandbox, config and
tools. Follow-ups go to the same Codex conversation.

You need Codex installed and signed in (`codex login`), and PolyCrew Bridge installed ([Getting started](getting-started.md)).

## Four ways to call it

1. **Plain words.** With the plugin installed, ask Claude Code: "Have Codex fix the failing test in
   tests/test_api.py." The plugin's skill tells Claude Code when and how to call the bridge.
2. **The relay subagent `polycrew-bridge:codex`.** Lines at the top of its prompt choose the run:

   ```text
   access: write
   cwd: /path/to/app
   name: api-fix
   Fix the failing test in tests/test_api.py. Run that test file before you report.
   ```

   Seven header lines count as they stand: `model:`, `effort:`, `access:`, `cwd:`, `name:`, `kind:`, `session:`. Lines that
   open files or run a command (`attach:`, `check:`, `expect:`, `schema:`, `fallback:` and others) count only when
   the header ends with a line `---`, so pasted text that happens to start with one stays text. A later message to the
   same relay continues the same Codex conversation.
3. **MCP tools.** `bridge_run`, `bridge_send`, `bridge_wait`, `bridge_result` and the rest do the same work without a
   relay turn, with progress notes while a run works.
4. **The shell.** Claude Code runs `polycrew run codex ...` with its Bash tool. This needs no plugin.

## A task, then a follow-up

```bash
polycrew run codex "Fix the failing test in tests/test_api.py" --access write -C ~/code/app -n api-fix --wait
polycrew send api-fix "Now add a test for the empty list case" --wait
```

`-n` names the session, and `send` continues the same native Codex conversation. Choose a model and effort with
`-m` and `-e`; `polycrew models codex` lists the models your account offers, with their effort levels (`--all` adds
hidden and denied ones). A run that names no model gets Codex's own default.

## Keep working while Codex works

Without `--wait`, `run` returns at once and the work goes on.

```bash
polycrew run codex "Split app.py into one module per resource. Keep behaviour the same." --access write -n split --check "make test"
polycrew ps                                              # who is waiting or working, for how long, doing what
polycrew watch split                                     # follow its steps live
polycrew steer split "Keep the public function names as they are."
polycrew result split --text                             # the whole answer, once it has ended
```

`steer` stops the running turn and gives the new instruction as the next turn of the same conversation, so Codex
keeps what it already did. Results nobody has read wait in `polycrew inbox`.

## Make it prove the work

| Flag | Checked when Codex says it is done |
|---|---|
| `--check "COMMAND"` | your command, run in the agent's folder; below full access it runs confined on macOS (writes only there and in a temp folder of its own, no network) |
| `--expect FILE` | a file the task has to write (repeatable) |
| `--schema FILE` | a JSON Schema the final answer has to follow |

A failure goes back to Codex with the output, for one repair turn by default (`--fix-rounds N`). Work that still
fails ends `failed`, never `done`. A check that needs the network or a package cache is better run by you after the
run.

## Access and network

| Option | What Codex gets |
|---|---|
| `--access read` | the `read-only` sandbox |
| `--access write` (default) | the `workspace-write` sandbox: edits inside the working folder, no network |
| `--grant network` | the network for a write run, kept with that session |
| `--access full` | `danger-full-access`; refused until you run `polycrew trust on` in your own terminal |

A Codex write run cannot write to `/tmp` or `$TMPDIR`. It gets a temp folder of its own inside the run's record.

## Pictures, video and audio

Codex takes an image as a real attachment: `--attach screenshot.png`. It can also make pictures with its built-in
image tool: `polycrew image generate "BRIEF" --by codex` ([Images, design and checks](images-design-check.md)). It
gets no video or sound through its CLI. A
Codex run whose task names a video or an audio file may ask for a look by ending a turn with
`ASK-EYE: /full/path/to/file | question`; the bridge has Gemini watch it and hands the report back. See
[Use Gemini from Claude Code](use-gemini-from-claude-code.md).

## Hand work across CLIs

```bash
polycrew run agy --from api-fix "Review what this agent changed and list anything that breaks." --access read --wait
```

`--from` puts an earlier answer into the new task. With a session, its turns' answers go over, the last one given the
most room. What does not fit (20,000 characters at most, less for a model with a small context) is cut, with a note
that names the file holding the whole text. For a full review by another family, use [`polycrew review`](cross-model-code-review.md).

## Named agents

```bash
polycrew agent add reviewer -t codex --access read --role "You review code for correctness. Name the file and line."
polycrew run @reviewer "Review src/cache.py" --wait
```

A flag on the run wins over the agent's setting. After the next `./setup.sh`, a named agent is also a Claude Code
subagent (`polycrew-bridge:reviewer`).

## When a run does not end with an answer

| What happened | What the bridge does | What is left to you |
|---|---|---|
| the connection dropped | waits, then continues the same conversation (twice by default) | `polycrew resume RUN` if it still fails |
| no step for 20 minutes | stops it and continues the same conversation | `--idle SECONDS` per run |
| a usage limit mid-task | ends `limited` with the reset time | `polycrew resume RUN` after it, or `--on-limit wait` |
| Codex needs a decision | marks the run `NEEDS AN ANSWER` with the question | `polycrew send SESSION "the answer"` |
| Codex is signed out | refuses before starting | `codex login` in a terminal |
| a crash, a reboot, a cancel | keeps the session | `polycrew resume RUN` |

`polycrew why RUN` explains any ending: the cause, each try, the CLI's last error lines and what to do next.
`polycrew show RUN` prints the `codex resume ID` command, so you can open the same conversation in Codex yourself.
