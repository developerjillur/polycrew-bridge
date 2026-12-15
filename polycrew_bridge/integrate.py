"""Writes the Claude Code side of the bridge into a folder: a local marketplace with one plugin that holds the relay
agents (one per CLI), the skill, a SessionStart hook that puts the live status into a session's context, and the MCP
server (names: brand.py). Claude Code copies an installed plugin into its own cache, so every command in it calls the
launcher by its absolute path; the Python code stays where it is installed and a code change needs no reinstall."""
import json
import os
import shlex
import shutil
from pathlib import Path

from . import brand, adapters, core, notes

MARKETPLACE = brand.MARKETPLACE
PLUGIN = brand.PLUGIN

AGENTS = {
    "codex": ("codex", "Codex CLI (OpenAI GPT models)",
              "a second opinion or a review from the GPT family, a hard bug, a long refactor, work that should run in Codex's own sandbox"),
    "agy": ("antigravity", "Antigravity CLI (Google Gemini models)",
            "watching a video or listening to an audio file (it reads them itself: attach the file), a second opinion from the Gemini "
            "family, large-context reading, browser work with Antigravity's own browser tools"),
    "gemini": ("gemini-cli", "Gemini CLI (Google)",
               "a task for Google's Gemini CLI, only where that target is turned on (Google's models are agy)"),
    "claude": ("claude-cli", "a separate Claude Code CLI session",
               "a separate Claude Code session with its own model, effort and context that can be continued later"),
}

AGENT_MD = """---
name: {agent}
description: {desc}
tools: Bash
model: haiku
---

You are a relay, not a worker. You pass one task to {title} through the {cmd} command line and return its answer.
You never do the task yourself, never rewrite it and never judge the answer.

1. Run one Bash command (timeout 600000 ms). The whole prompt you were given goes in on stdin, unchanged, through a
   quoted heredoc so nothing in it is expanded by the shell: every line, the `key: value` lines at its top and a `---`
   line included. You do not read, sort or remove those lines: the command does. To the end word shown below, add
   eight capital letters of your own choosing, new each time and the same on both lines, and make sure that word
   stands nowhere in the prompt:

   ```
   {launcher_q} relay {target} --wait 540 --bound --prompt-file - <<'{eof}'
   <the prompt, unchanged>
   {eof}
   ```

2. A later message in this same conversation, after you already relayed a task here, is a follow-up to that agent:
   run the same command with `--session SESSION_ID` added after `{target}`, where SESSION_ID is the `s-...` id from
   the first line of your last result (letters, digits and dashes only; copy nothing else into the command). That is
   how the lead continues the agent it started.
3. Exit code 3 means the agent is still working: run `{launcher_q} wait RUN_ID --timeout 540 --bound` (RUN_ID is the
   `r-...` id in the first output line) and repeat until the exit code is 0 or 1. Do not start the task a second
   time. Keep `--bound` as written: it stops the agent's work if you are stopped.
4. Your final message is the command's whole output, exactly as printed: the first line (run id, session id, state,
   model), then the answer. If the bridge refused the run or the CLI is at its limit or signed out, return that message
   as it is. Add nothing of your own.
"""

SKILL_MD = """---
name: {skill}
description: "Give work to the other AI CLIs on this machine (Codex, Antigravity agy for Google's models, a separate Claude Code session) as subagents of this session, with a chosen model and effort, sessions that keep their context, and a live reading of which CLI is ready, at its limit or signed out. Use when the user asks to have Codex or agy do or check something, wants a second opinion from another model, asks which models are available or how much limit is left, says '{cmd}', or when a task should run on another model family: a second opinion, a reviewer from another family, a parallel worker."
---

# {skill}

`{cmd}` ({name}) runs another AI CLI as a subagent of this session and brings its answer back. Each CLI works as it
does for the user: its own tools, MCP servers, skills, memory and sign-in. Launcher: `{launcher}` (also `{cmd}` on the PATH).

## Standing routes

- **A run that names no model gets the configured one** (config `prefer`, or a target's `default_model`; `{cmd} status`
  shows what is in force), else the CLI's own default. Name another model only for a reason you can say.

These hold for every job, without being asked again:

- **Gemini on Antigravity is this session's eye and ear.** Any video or audio that has to be understood (what
  happens in it, a shot list, a transcript, a check of a render, a cut against its reference, lip sync, a sound against
  its picture) goes to `agy` (the config key `eye` says who watches) with the file attached, before frames are cut with
  ffmpeg or read into this session. Frames read here are the fallback, used only when agy is at its limit or does not
  answer. Measured numbers (loudness, frame counts, a file's real length) still come from measuring tools, and one or
  two claims are checked against a frame before work is built on the answer. It is given a video's sound whole and its
  picture about one frame a second. Frame-by-frame work (the exact frame of a cut, a one-frame fault, a flicker, a label that pops)
  goes through `{cmd} eye FILE "QUESTION" --range FROM-TO` (or `--at T`): the bridge re-makes those frames into a file
  whose every second is one picture with the frame's own time under it, sends it the same way, and says whether the
  reader confirmed what it was shown.
- **Every model that is not Claude is reached through the bridge.** A review, an analysis, a council, a consultation,
  a plan check or a debate by GPT or Gemini runs through `{cmd}` (`run`, `review`, `council`, `--peer`, `--consult`),
  not through a model gateway.
- **A script or an app asks with `{cmd} ask`** (one read-only question, one JSON answer; `{import_name}.client` is its
  Python side).
- **A script that keeps an answer keeps all of it.** `{cmd} result RUN --text` prints the answer alone and whole, and
  `{cmd} result RUN` into a pipe or a file is never cut (a terminal and a tool call show a long answer cut, and say so on
  the first line, with the file of the whole text). Before an answer is judged incomplete, look for the cut line; never
  ask a model again for what `result.md` already holds. With `bridge_result`, request offset 0, then use the returned
  run id, sha256 and next_offset as offset until next_offset is null. `--text` requires success, not just an ended run.
- **Antigravity's file tool opens no file over 100 MB.** A larger video or audio file is given to it as a smaller copy
  (duration checked, sound re-encoded, made once with ffmpeg; the run says so); any other file over the limit is refused before the
  run starts. A link to a video is only text to it: download the file and attach it.

## Pictures, designs and checks (use them without being asked)

- **A picture is needed and this host cannot draw one:** `{cmd} image generate "BRIEF" --aspect 4:5` makes it with the
  image tool of Codex or Antigravity (Google's image model), checks the file (real header, size, dimensions, hash), writes
  `NAME.meta.json` beside it and, for an edit, for more than one take or with `--final`, has a model of another family judge it
  against the brief, with one retry on a fail. `{cmd} image edit FILE "CHANGE"` changes one thing. Write the brief as a camera
  would record the scene (`{cmd} image knowledge image-craft` prints the craft rules that go into the prompt). A brief that
  names a real person is refused. Where no other family is ready the result says `needs_host_look`: open the picture and
  judge it yourself against the checklist it names. `--dry-run` prints the prompt and starts nothing.
- **A logo, a banner, a card, or any picture that carries words:** `{cmd} design`. Words are typeset from real fonts by
  `design`, never drawn by the image model. Make a text-free plate with `image generate` if the layout needs a picture, then
  `{cmd} design new --preset og-image`, edit the spec, `{cmd} design lint SPEC` (contrast on the pixels behind the text, safe zone,
  overflow, small text), `{cmd} design render SPEC`. It needs the studio extra: `pip install "{package}[studio]"`.
- **Before you say a task is done:** write the report with the evidence beside each claim, then run `{cmd} check REPORT.md`
  (or pipe the text to `{cmd} check -`; `--kind delivery` also asks for Status, Evidence, Not verified and Next). Fix what it
  finds. It matches a claim to its evidence by place and not by meaning, so a clean result is not proof.

## Fast path

1. **Read the state first**: `{cmd} status` (cached, instant) or `{cmd} status --refresh` (reads every CLI, about 10 s).
   It says per target: ready, LIMITED (with the reset time) or SIGNED OUT, the usage left in each window, the models
   and the default. `{cmd} models [TARGET]` lists every model with its effort levels.
2. **Give the task**: write it complete and self-contained (goal, folder and files, what done looks like, what to hand
   back); the agent sees nothing of this conversation.

   ```
   {cmd} run codex -m MODEL -e EFFORT --access write -C /abs/folder -n short-name --prompt-file task.md --wait 540
   ```

   Targets: `codex`, `agy` (Google's models: never the Gemini CLI, which is off), `claude`, or `auto` with
   `--kind KIND` (the bridge picks the CLI and the model for that kind of task and says why; see "Who should get it").
   The task can also be piped in (`--prompt-file -` with a quoted heredoc) or given as words after the target.
3. **Read the answer**: the first line is `run r-... | session s-... | state ... | target | model | time | tokens`,
   then the agent's answer. Exit 0 done, 1 failed or refused (the reason is printed), 3 still working: `{cmd} wait
   RUN --timeout 540` continues the wait, it never starts the task again.
4. **Follow up in the same context**: `{cmd} send SESSION "the correction or the next step" --wait 540`. The session is
   the CLI's own conversation, so the agent remembers everything it read and did.

## Long and parallel work

- A task longer than a few minutes: start it with Bash `run_in_background` and `--wait` with no number; the harness
  wakes you when it ends. Or start without `--wait` (prints the run id at once) and call `{cmd} wait` later.
- Several agents at once: start each without `--wait`, then wait for each. The bridge runs at most `max_parallel`
  (default 4) CLIs at a time and queues the rest. Two agents never write the same files. The line moves by
  priority, then by age: `--priority high` on the run the user is waiting for, `--priority low` on background
  work, `{cmd} priority RUN high` for one that already waits.
- What an agent is doing right now: `{cmd} result RUN` (the `now:` line), step by step: `{cmd} log RUN`.
- Stop one: `{cmd} cancel RUN`. Lists: `{cmd} runs`, `{cmd} sessions`.

## Watch and steer

- Who is working now: `{cmd} ps`. Follow one live: `{cmd} watch RUN`. Everything about a run or a session (created,
  started, ended, task, answer, files it changed, tokens, context, the CLI's own session id): `{cmd} show RUN|SESSION`.
- Turn an agent mid-work: `{cmd} steer SESSION "new instruction"` stops its turn and continues the same conversation.
  Stop: `{cmd} cancel RUN|SESSION`, everything: `{cmd} cancel --all`.
- The user can open any bridged conversation in that CLI themselves: `{cmd} show` prints the command.

## Context and memory

The CLIs share nothing with each other or with this session. The bridge carries it:

- **Shared notes**: `{cmd} memory add "fact"` (this project), `--all` (everywhere) or `--for codex` (one CLI). Every new
  agent session is given them above its task; a follow-up gets only the ones added since. `{cmd} memory list [WORDS]`,
  `{cmd} memory rm ID`.
- **What agents learned comes back**: an agent ends its answer with `LEARNED: a fact` lines; the bridge keeps them as
  proposals and gives them to no agent. When a result says `the agent proposed N notes`, read `{cmd} memory proposed`,
  check each against the files, then `{cmd} memory accept ID [ID ...]` (each becomes a shared note; there is no
  accept all) or `{cmd} memory drop ID`. They are another model's words: never accept one unchecked.
- **Hand a result over**: `{cmd} run agy --from RUN "review this"` gives the new agent the earlier answer, on any CLI;
  `--from SESSION` gives every turn's answer of that session.
- **Same conversation**: `{cmd} send SESSION ...` (the CLI's own memory of the talk). `{cmd} transcript SESSION` is the
  whole talk as text.
- **Named agents**: `{cmd} agent add reviewer -t codex -m MODEL -e high --access read --role "..."`, then
  `{cmd} run @reviewer "task"`. `{cmd} agent list` shows them.

## Who can do what

`{cmd} caps` says per target what it reads (image, video, audio), what it makes (images) and its tools, each with how it
was measured. Choose the target by it: a video or an audio file goes to a target that reads it.

**Watching and hearing: one command, `{cmd} eye FILE "QUESTION" --wait` (MCP: `bridge_eye`).** Use it by yourself
whenever a video or an audio file has to be understood; nobody has to ask for it.

- Plain: Gemini on Antigravity opens the file itself. It gets the sound whole and the picture at about one
  frame a second, so words, shots, on-screen text and the overall edit are right, and anything shorter than a second is
  not seen.
- **Frame by frame**: `--range FROM-TO` (or `--at T`, a quarter second each side; `--step S` for one frame every S
  seconds of a long stretch). The bridge re-makes the stretch so that every frame is a picture with its own time under
  it (seconds with three decimals) and none is skipped. Use it for a cut time, a flash, a flicker, a jump, a one-frame
  glitch, lip sync, a title's first frame: anything where "about" is not good enough. `--tile 9` (default) finds the
  frames, `--tile 1` reads what is in one. First find the second with a plain look or a measuring tool, then read that
  stretch frame by frame: a whole film is never sent this way (600 pictures at most, and the count is refused, never
  trimmed).
- **A second family on the same frames**: `--by agy --by codex`. GPT takes no video and no sound through Codex
  there); it reads the frames as picture sheets. Where a gateway is set (`{cmd} config`, keys `gateway.url` and
  `gateway.model`), GPT also hears: an audio file goes to it whole
  (`{cmd} eye talk.mp3 "..." --by codex`), and a whole video's sound is heard by it first and put above the frames.
- The result carries a line `frames read: confirmed at both ends ...` or `NOT CONFIRMED`: the reader has to name the
  first and the last counter and the number of pictures itself, and the task does not tell it those. It shows that
  both ends and the count were read, not that every frame between them was looked at: check a claim against a frame
  (`--tile 1`) before you build on it. NOT CONFIRMED is no answer to build on: ask again, or narrow the range.
- **A long or heavy file needs nothing from you.** Since agy 1.5.31 one request carries about 17 MiB of media; `{cmd} eye`
  gives a smaller copy where that stays readable and otherwise watches the file in parts (five minutes each) and
  answers from the notes of all parts. It takes several runs: wait for it (`--wait`), and if the wait ends first, give
  the same command again: it goes on where it stood. Several clips for one question: one `{cmd} eye` per clip, or attach
  them to one run only when together they are under that size (the bridge shrinks them to fit, or says no).
- Measured numbers (loudness, exact length, the frame count, where the cuts are) still come from measuring tools.

The same through a plain run: **give the file to Antigravity instead of decoding it here.** `{cmd} run agy
--access read -C FOLDER --attach FILE "what you need: shot list with times, the words spoken, on-screen text"`. The
model opens the file itself: no ffmpeg, no frames in this session's context. With read access no command runs there,
so say in the task that it is to watch the file with its own file tool (it reaches for ffprobe first and loses a turn). Name the file's own folder with `-C` (or
`--add-dir`) so it is read in place; a file from elsewhere is copied into the run's folder (300 MB at most). Check a
claim or two against a frame before you build on the answer.

**An agent that cannot watch or hear asks by itself.** A Codex or Claude run whose task names a video or an
audio file (or has one attached) is told it may end a turn with `ASK-EYE: /full/path/to/the/file | question`. The
bridge then has the file watched by the `eye` setting's target (agy by default, read access, the file
attached), gives the report back and the agent goes on: no relay by you. Twice a run by default; `--eye N` gives more
or, with 0, none. The file has to lie in the run's folder, an `--add-dir` folder or its attached files, and be a
video or an audio file. So a video or an audio file can be attached to a CLI that cannot read one (`--attach`): it is
let in where the run can ask for a look, and refused as before with `--eye 0`. A file that was only attached is watched
in a folder of its own, by copy: for a large one name its folder with `--add-dir`. The result's line `it had a file
watched (...)` names the watcher's run; an agent that asks again after its looks are used up ends with a `BLOCKED:`
line, never with the request as its answer. An agent inside a bridge run cannot call `{cmd}` itself (one level, a fixed
rule): this line is its way.

**Pictures from Antigravity's image tool (Google's image model).** `{cmd} run agy -m IMAGE_MODEL --access write
-C FOLDER --expect NAME.jpg "Make one picture with your image generation tool, with the image name NAME: ..."`. To edit
or to keep a look, `--attach` the reference picture and tell it to give the tool that file's path as the picture to edit.
The tool saves a JPEG in the CLI's own folder; the bridge brings it into FOLDER as `NAME.jpg`. When Google's image model
has no capacity the bridge waits 1, 3 and 5 minutes and asks again by itself, so start such a run in the background.
Aspect ratio is the only setting; size, transparency and the model cannot be chosen there.

A task larger than half a model's context window is refused with the way out (`--file`, or a model with a larger
window); what is handed over with `--from` is cut to that model's size.

## Who should get it: the picker, the book, reviews

Every task has a kind: code, debug, review, plan, research, write, script, data, vision, video, audio, image, browse or
other. Name it with `--kind` (a relay prompt: a `kind:` line); unnamed, the bridge guesses it from the task.

- **`{cmd} pick --kind review`** says who should get such a task now: the CLI, the model and the effort, the numbers behind
  the choice and who comes next. It leaves out what is at its limit, signed out, denied or unable to do it (`--needs
  video`), and tries a model with little quota left after the others. `--not-family claude` keeps a house out,
  `--want 2` names two from different houses, `--prefer fast` takes the quicker of near-equal choices.
  **`{cmd} run auto --kind review ...`** takes that first choice; the result says `picked by the bridge: ...`.
- **The book** is where the numbers come from: every ended run is counted by kind and model (ended well or not, the
  lead's check, time, tokens, what it cost the machine). `{cmd} stats --kind review` ranks the models for a kind,
  `{cmd} stats --by model|kind|kind-model|target|agent` gives the tables, `{cmd} profile RUN` shows where one run's time went.
  Where the book has few runs of a kind, the order is a starting order and says so.
- **Grade what you checked: `{cmd} grade RUN 1-5 "why"`** (a review id, `v-...`, marks every reviewer's run). It is the strongest signal the picker has: a model whose
  answers you keep marking low moves down that kind's order. Grade after you have verified the work, not before.
  `--kind` corrects a wrong guess of the task's kind.
- **`{cmd} review FILES... --wait 540`** (or `--diff [REF]`, or `--from RUN` for what an agent changed) gets a review from
  another model family: reviewers are picked outside the author's house (the author is you, a Claude model, unless
  `--author` or `--from` says otherwise), each gets the same blind brief with read access, and their findings come
  back as one list, what two reviewers found independently first. `--panel 2` asks two houses, `--by codex --by
  agy:MODEL` names them, `--focus "..."` and `--rubric FILE` aim it. Check each finding against the code before you
  act on it, then grade the reviewers.
- **`{cmd} bench`** gives eight small tasks with checkable answers to the models of each kind's order and writes the
  verdicts into the book (`{cmd} bench --plan` shows the runs first; it uses the subscriptions' quota, so run it when
  the user asks how the models compare, or after a CLI's models changed).

Never move a task to a costlier model because the first choice is at its limit: say so and let the user decide.

## More than one mind: council, peer review, an agent's own question

One model's view is one view. When the answer matters and is not obvious, let the other families argue it out before
you decide. You are the chair every time: what comes back are other models' claims, and an agreed point is still a
claim until you checked it.

- **A council** (`{cmd} council "QUESTION" [FILES...] --wait 540`): each member answers alone, then each sees the others'
  points (as "Member B said", never a brand) and votes agree, disagree or unsure on every one, and a program tallies:
  disputed points first, then what was agreed, with the votes counted. Modes: `--mode consult` (advise, the default),
  `plan` (judge the plan in the files), `gaps` (what is missing), `improve` (what would make it better), `decide`
  (choose between options). `--panel 3` seats three, `--by codex --by agy:MODEL` names them, `--lens security --lens
  cost` gives each a seat to argue from, `--rounds 1` skips the debate, `--rounds 3` votes once more on what stays
  disputed, `--from RUN` puts an agent's finished work on the table. A long question goes in a file: `-f QUESTION.md`.
  Use it before you commit to a plan or a design, when you are choosing between approaches, when you hunt for gaps
  in something finished, or when the user asks what the other models think. Do not use it for a question you can
  settle by reading the code: a council of two with a debate is four runs.
- **Peer review inside a run** (`{cmd} run codex "..." --peer`): when the author's work is done and passed your check, a
  model of another family reads it; findings that weigh go back to the author once, in the same conversation, and the
  check runs again. The result says who read it, the verdict and whether anything went back. Use it for work you
  would otherwise send to `{cmd} review` yourself; `--peer agy:MODEL` names the reader.
- **An agent's own question** (`{cmd} run codex "..." --consult 2`): the agent may end a turn with `ASK-PEER: question`;
  the bridge asks a model of another family (read access, the question and the start of the task) and gives the
  answer back, and the agent goes on. Give it for long or open tasks where a wrong early choice is costly.
  `--consult-by TARGET` names who answers. The agent's question and the start of its task go to that other provider.
- **One more word with a member**: every member and reader has a session; `{cmd} send SESSION "..."` asks it more.
- A reviewer, a member and an answerer always run with read access, get no shared notes and cannot ask on.

## When a run does not just end with an answer

You do not babysit a run: the bridge handles these itself and says what it did (`tries:` under the headline).

| What happens | What the bridge does | What you do |
|---|---|---|
| The connection drops, or the CLI only reports a dead line | stops it, waits for the network, continues the same conversation (2 more tries) | nothing; if it still fails: `{cmd} resume RUN` |
| The CLI gives no step for 20 minutes | stops it and continues the same conversation | nothing (`--idle SECONDS` changes the time) |
| The CLI answers and does not exit | ends it after 45 s; the answer counts | nothing |
| The agent ends without an answer | asks once for the final report | nothing |
| The headline says `NEEDS AN ANSWER` | the agent stopped on a question | `{cmd} send SESSION "the answer"` |
| `denied by the CLI: X`, or the agent says `BLOCKED` | names what it lacked | after a read run: `--access write`; Codex's network: `{cmd} send SESSION --grant network "go on"`; anything else: `--access full`, only where full control is on |
| The agent quotes a service with no capacity (503) and the expected file is missing | waits 1, 3 and 5 minutes and asks again each time | nothing; after `why: capacity`: `{cmd} send SESSION "try that step again"` later |
| A usage limit mid-task | ends as `limited` with the reset time | `{cmd} resume RUN` after it, or start with `--on-limit wait` |
| The target is limited or signed out and work must go on | with `--fallback TARGET[:MODEL]` the task moves there with what was done | name a fallback the user's rules allow |
| A time limit, a crash, a reboot, a cancel | the session keeps the conversation | `{cmd} resume RUN` |

Make an agent prove its work: `--check "COMMAND"` runs your command in its folder when it says it is done, `--expect FILE`
names a file it must write, `--schema FILE` an answer that must be JSON. What fails goes back to the agent with the
output (one fix round; `--fix-rounds N`), and a run whose work still fails ends as `failed`, never as done.
`{cmd} why RUN` explains any ending (cause, tries, the CLI's last error lines). `{cmd} inbox` lists results nobody has read
yet: look there when you started runs without waiting, or when a session before you did.

## The machine comes first

Every run works at a lower priority, and while the machine is busy (the `machine:` line of `{cmd} status`) the bridge starts
one run at a time: a second run then shows `queued: the Mac is busy ...` and starts when the first ends. That is not a
fault and needs no action. Do not start many runs at once on a busy machine, and prefer one agent with a complete task to
several small ones.

## The same agents as native subagents

The plugin's relay agents (`{plugin}:codex`, `{plugin}:antigravity`, `{plugin}:claude-cli`)
are started with the Agent tool like any subagent: several in one message run side by side, each comes back as its own
notification, a later message to the same relay continues that CLI's conversation, and a relay you stop stops the
work behind it. Option lines at the top of the prompt choose the run. Seven count as they stand: `model:`, `effort:`,
`access:`, `cwd:`, `name:`, `kind:`, `session:`. The others count only when the header is closed by a line `---` (they open
files or run a command, so a pasted text that begins with one is never taken for an option): `attach:`, `add-dir:`,
`file:`, `from:`, `expect:`, `check:`, `schema:`, `fix-rounds:`, `grant:`, `fallback:`, `on-limit:`, `timeout:`, `priority:`,
`peer:`, `consult:`, `consult-by:`, `no-memory:`. Example:

```
model: MODEL_ID
access: read
cwd: /abs/folder
attach: /abs/folder/film.mp4
---
Watch the attached film and give a shot list with times.
```

The bridge_* tools do the same without a relay and are the shorter way for one run.

## Access

`--access read` (no edits: reviews, research, second opinions), `write` (edits inside the working folder: Codex in a
sandbox with no network and a temp folder of its own; Antigravity with its file tools only, no shell), `full` (no
sandbox, no approval). Where full control is turned on (`{cmd} trust`, shown in the status lines), codex, agy
and gemini run with `full` by default: you are the one in control, so give less (`--access write` or `read`)
whenever the task does not need it, and keep to the user's own limits. Without full control: an Antigravity task that
must run commands, tests or git cannot be done by agy (give it to Codex, which has a sandboxed shell); Codex gets the
network with `--grant network`, your decision as the lead. A write run's folder cannot hold the bridge's own code or
home: name the project folder with `-C`. Your `--check` command runs confined to the run's folder with no network.
The Claude CLI target follows the user's own Claude Code permission rules.
`--file PATH` (repeatable) names context files the agent is told to read first; `--add-dir` gives an extra folder.

## Rules

- **Limits are facts, not obstacles.** When a target is LIMITED or SIGNED OUT, say so with the reset time and use
  another ready target the user's rules allow, or wait. Never move work to a costlier model because one hit a limit.
- **An account that refuses a model** (`why: account`, and `[ITS ACCOUNT REFUSED model ...]` on that target's status
  line until that model answers there, another account is read, or a day has passed) is not tried again: with one
  model refused pick another (the line says so once another model has answered); when a second is refused too the
  sign-in is at fault, and the user signs in again in a terminal.
- **Models named in `targets.TARGET.deny_models` are refused** by the bridge; the list is empty unless the user filled it.
- **An agent's report is a claim.** Check the files or the diff before you tell the user the work is done.
- **One level only.** A bridged agent cannot start further bridge runs (the bridge refuses at depth 1).
- Every run counts against that CLI's subscription limits: prefer one well-written task to many small probes.
- The relay agents (`{plugin}:codex`, `{plugin}:antigravity`, `{plugin}:claude-cli`)
  do the same through the Agent tool; the MCP tools (`bridge_status`, `bridge_run`, `bridge_send`,
  `bridge_wait`, `bridge_result`, `bridge_list`, `bridge_cancel`, `bridge_show`, `bridge_steer`, `bridge_resume`,
  `bridge_memory`, `bridge_agents`, and `bridge_image`, `bridge_design` and `bridge_check`) do it without a shell.

## Commands

| Command | What it does |
|---|---|
| `{cmd} ask TARGET [-m M] [-e E] [--schema FILE or --want-json] [-a FILE] [-C DIR] [-k KIND] [--timeout S] "QUESTION"` | for a script or an app: one read-only question with no notes, started lean, one JSON object back (`ok`, `text`, `data`, or `kind` and `error`) |
| `{cmd} status [TARGET] [--refresh] [--compact] [--json]` | state, limits, models, capabilities |
| `{cmd} models [TARGET] [--all]` / `{cmd} usage [TARGET]` | models with effort levels / limits read now |
| `{cmd} run TARGET ...` / `{cmd} send SESSION ...` | a new session's first turn / a follow-up turn |
| `{cmd} wait RUN [--timeout S]` / `{cmd} result RUN [--events N]` / `{cmd} log RUN` | the answer / the record / the steps |
| `{cmd} result RUN --text` (also on `wait`, `run`, `send`) | the answer alone, every character: what a script keeps; `--full` whole on a terminal, `--short` cut in a pipe |
| `{cmd} runs` / `{cmd} sessions` / `{cmd} cancel RUN\\|--all` | lists / stop a run or all |
| `{cmd} ps` / `{cmd} watch RUN` / `{cmd} show RUN\\|SESSION` | working now / live steps / the whole record |
| `{cmd} steer SESSION "..."` / `{cmd} transcript SESSION` | turn it mid-work / the whole talk |
| `{cmd} memory [add\\|list\\|rm\\|proposed\\|accept\\|drop]` / `{cmd} agent [add\\|list\\|rm]` | shared notes and what agents proposed / named agents |
| `{cmd} caps [TARGET]` | what each can read and make |
| `{cmd} pick [--kind K] [--needs ...] [--not-family F] [--want N]` | who should get a task now, with the numbers behind it |
| `{cmd} stats [--by model\\|kind\\|kind-model] [--kind K] [--bench]` / `{cmd} profile RUN` | the book's tables / where a run's time went |
| `{cmd} eye FILE "QUESTION" [--by agy\\|codex] [--range FROM-TO \\| --at T] [--step S] [--tile 1\\|4\\|9] --wait` | a video or an audio file watched or heard; frame by frame where every frame counts |
| `{cmd} image generate "BRIEF" [--by codex\\|agy] [--n N] [--aspect W:H] [--ref FILE] [--final] [--judge\\|--no-judge] [--dry-run]` / `{cmd} image edit FILE "CHANGE"` | a picture made by Codex's or Antigravity's image tool, verified by code, with `meta.json`, judged by another family where asked |
| `{cmd} design new --preset ID` / `lint SPEC` / `render SPEC [--preset ID]` / `presets` / `fonts list\\|fetch` | logos, banners and cards as layers, typeset and rendered with Pillow (studio extra) |
| `{cmd} check FILE\\|- [--root DIR] [--kind delivery] [--json]` | a report or an answer read for claims with no evidence beside them, paths that do not exist, numbers and quotes a cited file does not hold |
| `{cmd} grade RUN\\|REVIEW 1-5 ["why"] [--kind K]` | your mark for an answer you checked: the picker counts it |
| `{cmd} review [FILES] [--diff REF] [--from RUN] [--panel N] [--wait S]` | a review by other model families, findings merged |
| `{cmd} bench [--plan] [--task T] [--who SPEC] [--wait S]` | small checkable tasks across the models, into the book |
| `{cmd} council "Q" [FILES] [--mode M] [--panel N] [--by SPEC] [--lens V] [--rounds N] [--wait S]` / `--show ID` / `--cancel ID` | a council of other families: alone first, then votes on each other's points, tallied |
| `{cmd} run ... --peer [SPEC]` / `--consult N [--consult-by SPEC]` | another family reads the finished work and the author answers once / the agent may ask another model mid-task |
| `{cmd} run ... --eye N` | how often an agent that cannot watch may have a video or audio file watched for it (`ASK-EYE:`; default 2 where the task names media, 0 off) |
| `{cmd} resume RUN\\|SESSION [--access L] [--grant network]` | go on after a limit, a lost network, a stall, a timeout, a crash |
| `{cmd} why RUN` / `{cmd} inbox` / `{cmd} journal` | why it ended so / unread results / starts, tries and ends |
| `{cmd} trust [status]` | whether full control is turned on |
| `{cmd} doctor` / `{cmd} config [show\\|path\\|set KEY VALUE]` | setup check / the bridge's settings |

Run records (prompt, raw output, events, answer) live in `{home}/runs/RUN/`.
"""


DESC = (f"Relay to %s through {brand.NAME}: hands the task over unchanged and returns that CLI's answer. Use for %s. Put `model:`, "
        "`effort:`, `access:` (read, write, full), `kind:`, `cwd:` or `session:` lines at the top of the prompt to choose them. More lines "
        "count when the header ends with a line `---`: `attach:` for a file it must see, `expect:` or `check:` for work it must "
        "prove, `from:` for an earlier agent's answer. The rest is the task, complete and self-contained.")


def _agent_md(agent, title, use, target, launcher):
    """One relay agent file. The description is written as a JSON string (a valid YAML value whatever a role holds), and
    the heredoc ends on a word made for this file, so no line of a task can end it and reach the relay's shell."""
    plain = " ".join(str(title).split()), " ".join(str(use).split())
    return AGENT_MD.format(agent=agent, title=plain[0], desc=json.dumps(DESC % plain, ensure_ascii=False), target=target,
                           launcher_q=shlex.quote(launcher), cmd=brand.COMMAND, eof=brand.env("TASK_") + os.urandom(8).hex().upper())


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def build(out, launcher=None, with_mcp=True, with_hook=True):
    out = Path(os.path.abspath(os.path.expanduser(out)))
    launcher = os.path.abspath(os.path.expanduser(launcher)) if launcher else core.launcher()
    if not launcher or not os.path.isfile(launcher):
        raise core.BridgeError("the launcher %s does not exist (pass --launcher with the absolute path of the %s command)" % (
            launcher or brand.COMMAND, brand.COMMAND), code=2, kind="usage")
    plug = out / PLUGIN
    marker = out / ("." + brand.COMMAND + "-generated")
    if plug.exists():
        if not marker.exists():
            raise core.BridgeError("%s exists and was not written by %s: choose another --out" % (plug, brand.PACKAGE), kind="refused")
        shutil.rmtree(str(plug))                                  # our own generated folder, named by our own marker file
    out.mkdir(parents=True, exist_ok=True)
    marker.write_text("written by %s integrate %s\n" % (brand.COMMAND, core.VERSION), encoding="utf-8")
    desc = ("Run the other AI CLIs on this machine (Codex, Antigravity for Google's models, Claude Code) as subagents: relay agents, "
            "a skill, live status and an MCP server.")
    _write(out / ".claude-plugin" / "marketplace.json", json.dumps({
        "name": MARKETPLACE, "owner": {"name": brand.AUTHOR},
        "description": "Local plugins generated by %s." % brand.NAME,
        "plugins": [{"name": PLUGIN, "source": "./" + PLUGIN, "description": desc, "version": core.VERSION}]}, indent=2) + "\n")
    _write(plug / ".claude-plugin" / "plugin.json", json.dumps({
        "name": PLUGIN, "description": desc, "version": core.VERSION, "author": {"name": brand.AUTHOR},
        "homepage": brand.URL}, indent=2) + "\n")
    cfg = core.config()
    for target, (agent, title, use) in AGENTS.items():
        if target in adapters.CLASSES and (cfg["targets"].get(target) or {}).get("enabled", True):
            _write(plug / "agents" / (agent + ".md"), _agent_md(agent, title, use, target, launcher))
    for name, a in sorted(notes.agents().items()):                # the user's named agents become subagents of their own
        if name in core.RELAYS.values():                          # agent_add refuses these; a hand-edited record is passed over
            continue
        title = "the named agent @%s (%s%s)" % (name, a["target"], ", %s" % a["model"] if a.get("model") else "")
        use = core.clip(" ".join((a.get("role") or "the work its role names").split()), 160)
        _write(plug / "agents" / (name + ".md"), _agent_md(name, title, use, "@" + name, launcher))
    _write(plug / "README.md", "# %s\n\n%s\n\nGenerated by `%s integrate`; run it again (or `setup.sh`) after the bridge is moved or "
           "upgraded. The agents, the skill, the hook and the MCP server all call the launcher `%s`. Use: ask Claude to give a "
           "task to Codex, Antigravity, Gemini or another Claude session, or read `skills/%s/SKILL.md`.\n" % (
               brand.NAME, desc, brand.COMMAND, launcher, brand.SKILL))
    _write(plug / "skills" / brand.SKILL / "SKILL.md", SKILL_MD.format(
        launcher=launcher, plugin=PLUGIN, home=core.short(core.home()), cmd=brand.COMMAND, name=brand.NAME, skill=brand.SKILL,
        import_name=brand.IMPORT, package=brand.PACKAGE))
    if with_hook:
        q = shlex.quote(launcher)                                 # the path may hold spaces, quotes or a dollar sign
        cmd = "[ ! -x %s ] || %s hook session-start" % (q, q)     # a missing launcher must never fail a session's start
        _write(plug / "hooks" / "hooks.json", json.dumps({"hooks": {"SessionStart": [{"hooks": [
            {"type": "command", "command": cmd, "timeout": 10}]}]}}, indent=2) + "\n")
    if with_mcp:
        _write(plug / ".mcp.json", json.dumps({"mcpServers": {brand.MCP_SERVER: {"command": launcher, "args": ["mcp"]}}}, indent=2) + "\n")
    return {"marketplace": str(out), "plugin": str(plug), "launcher": launcher, "marketplace_name": MARKETPLACE,
            "plugin_id": "%s@%s" % (PLUGIN, MARKETPLACE), "mcp": bool(with_mcp), "hook": bool(with_hook)}
