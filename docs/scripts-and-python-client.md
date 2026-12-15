# Call Codex and Gemini from scripts and Python

To call Codex or Gemini from a script that needs another model's answer (a judge, a critic, a reader of a video), use
`polycrew ask` or the Python client. `ask` puts one read-only question to a CLI and prints one JSON object for an
answer or a failure (a usage error, such as a wrong flag, exits 2 with a message on stderr instead). `polycrew run` is for work with edits and follow-ups ([Use Codex from Claude Code](use-codex-from-claude-code.md)).

## `polycrew ask`

```bash
polycrew ask codex --schema verdict.schema.json -k review -f question.txt
polycrew ask agy -C /path/to/folder -a /path/to/folder/clip.mp4 -k video "What happens in this clip, shot by shot?"
polycrew ask codex --want-json "Which HTTP status codes should a client retry? Answer as a JSON object."
```

On success, stdout holds `"ok": true` and `"text"`, plus `"data"` with `--schema` or `--want-json`, and, where they
are known, `"target"`, `"model"`, `"effort"`, `"seconds"`, `"run"`, `"usage"` and `"tools"`. On failure it holds
`"ok": false` with `"kind"` and `"error"`. The exit code is 0 on success, 1 on a failure, 2 on a usage error, and 3 at
a usage limit.

What makes it a script's call:

- **Read access, always**, whatever the default access is. The agent works in an empty folder unless `-C` names one,
  so it reads the question and nothing else. `-a FILE` attaches an image, a video, an audio file or a document; a
  relative path is read from the folder you run the command in, not from `-C`.
- **No shared notes and no report line.** The prompt goes as you wrote it.
- **A lean start.** Codex starts without memories, apps or browser, as an ephemeral session. Antigravity starts in
  plan mode and is told in the first line that this is a question to answer, not a task to plan.
- **Structured answers.** With `--schema FILE`, the parsed object is in `data`. `--want-json` fails a call whose
  answer holds no JSON object, but does not tell the model to write one: ask for JSON in your question.
- **It waits, and stops with you.** When the caller is stopped or the wait runs out, the run is stopped too.
  `--queue-timeout` (600 s by default) is the wait for a free slot. `--timeout` (600 s) is the wait for the answer,
  plus 90 seconds for cleanup and recovery. A queue expiry returns `phase: queue` and `kind: timeout`.
- **Routing.** `polycrew ask auto -k review ...` lets the picker choose. `--fallback TARGET[:MODEL]` names where the
  question goes when the first CLI cannot go on: signed out, at its limit, a dead network, a stall or an account
  refusal.
- An explicit `BLOCKED:` line from the agent returns `ok: false`. From inside a bridge run, `ask` is refused.

## The Python client

The client is the standard-library module `polycrew_bridge.client` (Python 3.9 and newer). Use it from an environment
where the package is installed: `pip install git+https://github.com/developerjillur/polycrew-bridge` there, or
`pip install polycrew-bridge` once it is on PyPI. It calls the `polycrew` command, which has to be on the PATH, in
`~/.local/bin`, or named in `POLYCREW_BIN`.

```python
from polycrew_bridge import client

question = "Is ^(a+)+$ safe from catastrophic backtracking? Answer as a JSON object with keys safe and why."
res = client.ask("codex", question, want_json=True)
if res["ok"]:
    print(res["data"])
else:
    print("failed:", res["kind"], res["error"])
```

`ask` never raises for a failed call. A failure's `kind` is `rate`, `auth`, `timeout`, `transport`, `bad_answer`,
`refusal`, `unsupported`, or `unknown` for anything else, so a caller can tell a usage limit from a bad answer.

| Function | What it does |
|---|---|
| `ask(target, prompt, model=None, effort=None, schema=None, attach=(), cwd=None, add_dirs=(), kind=None, timeout=600, fallback=None, needs=None, want_json=False, priority=None, queue_timeout=600)` | one read-only question; `schema` is a dict or a path |
| `ask_model(name, prompt, **kw)` | `ask` for a model named with its CLI in front (`codex/MODEL`, `agy:MODEL`) or by its own prefix (`gpt-`, `gemini`); a Claude name is refused |
| `watch(path, question, schema=None, model=None, timeout=1800, want_json=False, extra=())` | a video, an audio file or a picture to Gemini on Antigravity, started in the file's own folder so the file is read in place (a smaller copy is made only when it is too large); `extra` adds more files to the same question |
| `answer(run)` | the whole answer of a finished run you started with `polycrew run`, every character; raises `RuntimeError` when there is none |
| `complete(payload, timeout=900, kind=None)` | an OpenAI-style chat completion (`{"model", "messages", "reasoning_effort"}`) answered through the bridge; returns `(status, body_text)`: 200, 429 at a usage limit, 504 on a timeout, 502 for anything else |
| `status()` | what the bridge says about each CLI |

`complete` is for an app whose model client already speaks the OpenAI chat shape. A model name that starts with
`codex/` or `gpt-` goes to Codex, and one that starts with `agy/` or `gemini` goes to Antigravity. Claude model names
are refused: the client is for the models that are not Claude. `max_tokens` and `temperature` mean nothing to an
agent CLI and are left out.

## Switches

| Environment variable | Effect |
|---|---|
| `POLYCREW=off` | `ask`, `watch`, `complete` and `status` do not call the bridge (`answer` still reads a finished run) |
| `POLYCREW_BIN` | the `polycrew` launcher, when it is not on the PATH or in `~/.local/bin` |
| `POLYCREW_FAKE=1` | `ask`, `watch` and `complete` start nothing and answer `ok: true` with `fake: true` and an empty object (for your tests) |
| `POLYCREW_FAKE_FILE=answers.json` | the same, with answers from `{"target": answer}` or `{"*": answer}`; an answer holding `"__error__"` fails |

## Keep long answers whole

A terminal shows a long answer cut, with a first line that says so and names the file that holds all of it. Into a
pipe or a file, `polycrew result`, `wait` and `run --wait` print every character. `--text` prints the answer alone,
and only for a run that ended well; check the exit code.

```bash
polycrew result RUN --text > answer.md
```

`polycrew result RUN --json` gives the failure details or partial output. A model can still report a blocker in
prose, so a script should check `blocked`, `denied` and the deliverable itself, or let `--expect` and `--check` do it.

## Runs from a script

A script that wants file edits, follow-ups or checks uses `polycrew run` with `--wait` and keeps the answer with
`client.answer(run)` or `polycrew result RUN --text`. Exit codes for `run`, `send` and `wait`: 0 done, 1 failed or
refused, 2 usage, 3 still running when the wait ended.
