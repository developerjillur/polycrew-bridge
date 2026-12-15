"""The MCP server of polycrew-bridge on stdio: newline-delimited JSON-RPC 2.0, written by hand on the standard library so
it needs no install. It gives a host agent (Claude Code) the bridge as tools: read the live status, give a task to a
CLI, wait for it, send a follow-up in the same session, list and cancel. A tool call never blocks the server: each runs
in its own thread, and a long wait sends progress notes when the host asked for them."""
import hashlib
import json
import os
import subprocess
import sys
import threading

from . import brand, book, core, council, design, eye, frames, image, notes, registry, review, router, runs, truth, view

PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_WAIT = 600
_out_lock = threading.Lock()


def _send(obj):
    with _out_lock:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()


RUN_PROPS = {
    "prompt": {"type": "string", "description": "The task, complete and self-contained: goal, files or folders, what done looks like. The agent sees nothing of your conversation."},
    "model": {"type": "string", "description": "A model id from bridge_status (leave empty for the target's default)."},
    "effort": {"type": "string", "description": "Reasoning effort, when the target has one (see bridge_status). Empty for the default."},
    "access": {"type": "string", "enum": list(core.ACCESS), "description": "read: no edits. write: edits in the working folder (default). full: no sandbox, only when full control is turned on."},
    "cwd": {"type": "string", "description": "Absolute path of the agent's working folder."},
    "files": {"type": "array", "items": {"type": "string"}, "description": "Absolute paths the agent is told to read first."},
    "timeout_s": {"type": "integer", "description": "The run's time limit in seconds (default 3600)."},
    "handoff": {"type": "array", "items": {"type": "string"}, "description": "Run or session ids whose answers this agent is given as context: how one agent's result goes to another, on any CLI. A session id hands over every turn's answer."},
    "attach": {"type": "array", "items": {"type": "string"}, "description": "Absolute paths of files for the agent: images, video, audio, documents. A target that cannot read that kind refuses and names one that can (bridge_status detail caps)."},
    "add_dirs": {"type": "array", "items": {"type": "string"}, "description": "Extra folders the agent may use."},
    "schema": {"type": "string", "description": "Absolute path of a JSON Schema file the final answer must follow (codex, agy, claude)."},
    "no_memory": {"type": "boolean", "description": "true: do not put the shared notes above the task."},
    "check": {"type": "string", "description": "Your own check of the work: a shell command run in the agent's folder when it says it is done. A failing check goes back to the agent with its output (fix_rounds times), and the run ends as failed if it still fails."},
    "expect": {"type": "array", "items": {"type": "string"}, "description": "Files this task must write (relative to cwd or absolute); checked like check."},
    "fix_rounds": {"type": "integer", "description": "Turns the agent gets to repair work that fails check, expect or schema (default 1, at most 3)."},
    "retries": {"type": "integer", "description": "Further tries after a lost connection or a stall, each continuing the same conversation (default 2)."},
    "idle_s": {"type": "integer", "description": "Stop and retry when the CLI gives no step for this many seconds (default 1200; 0 never)."},
    "on_limit": {"type": "string", "enum": ["stop", "wait"], "description": "At a usage limit: stop and say when it resets (default), or wait for the reset and go on in the same conversation."},
    "fallback": {"type": "string", "description": "TARGET or TARGET:MODEL the task goes to, with what was done so far, when this CLI hits its limit, is signed out or stays unreachable. Only a target the user's rules allow; never a costlier model on your own."},
    "grants": {"type": "array", "items": {"type": "string"}, "description": "A permission you, the lead, give this session beyond its access level. Codex takes `network` (its write sandbox has none). Antigravity and Claude take none: more than their access level gives comes only with access full, where full control is turned on. It stays with the session."},
    "needs": {"type": "array", "items": {"type": "string", "enum": ["image", "video", "audio", "make-image"]}, "description": "With target auto: what the task needs; attached files add their kind by themselves."},
    "wait_s": {"type": "integer", "description": "How long this call waits for the answer (default 45, at most 600). A longer run returns state running: call bridge_wait."},
    "priority": {"type": "string", "enum": list(core.PRIORITY), "description": "Its place among runs that wait for a free slot: high goes first (default normal)."},
    "peer": {"type": "string", "description": "auto or TARGET[:MODEL[:EFFORT]]: when the work is done, a model of another family reads it and the author answers its findings once. For work that matters."},
    "consult": {"type": "integer", "minimum": 0, "maximum": 5, "description": "How often the agent itself may ask a model of another family for an opinion mid-task (default 0)."},
    "eye": {"type": "integer", "minimum": 0, "maximum": 5, "description": "How often an agent that cannot watch or hear may have a video or an audio file watched for it by the model that can (an ASK-EYE line). Left out: 2 where the task names media. 0 turns it off."},
    "consult_by": {"type": "string", "description": "With consult: TARGET[:MODEL[:EFFORT]] the agent's questions go to (default: the best ready model of another family)."},
    "kind": {"type": "string", "enum": list(book.KINDS), "description": "What kind of task this is: the book counts the run under it and target auto picks by it. Unnamed, it is guessed from the task."},
}

TOOLS = [
    {"name": "bridge_status",
     "description": "Live state of the other AI CLIs on this machine (codex, agy, gemini, claude): ready, limited or signed out, "
                    "usage limits with reset times, models with their effort levels, defaults and capabilities. Call it before "
                    "choosing a target or a model. refresh=true reads every CLI again (about 10 s).",
     "inputSchema": {"type": "object", "properties": {"target": {"type": "string"}, "refresh": {"type": "boolean"},
                                                      "detail": {"type": "string", "enum": ["compact", "full", "models", "caps"],
                                                                 "description": "caps: what each target can read (image, video, audio), make and do."}}}},
    {"name": "bridge_run",
     "description": "Give a task to another AI CLI as a subagent and get its answer. Starts a new bridge session; the result names "
                    "the run id and the session id. target is codex, agy, gemini, claude, auto (the bridge picks the CLI and "
                    "the model for the task's kind and says why: see bridge_pick) or a named agent as @NAME (see bridge_agents). The lead's shared notes (bridge_memory) are put above the task.",
     "inputSchema": {"type": "object", "required": ["target", "prompt"],
                     "properties": dict(RUN_PROPS, target={"type": "string"}, name={"type": "string", "description": "A name for the session."})}},
    {"name": "bridge_send",
     "description": "A follow-up turn in an existing bridge session: the same CLI conversation, so the agent keeps its whole earlier "
                    "context. Use it to correct, continue or ask about work that session did.",
     "inputSchema": {"type": "object", "required": ["session", "prompt"],
                     "properties": dict(RUN_PROPS, session={"type": "string", "description": "The session id (s-...) or name."})}},
    {"name": "bridge_wait",
     "description": "Wait for a run that was still working and return its answer when it is finished.",
     "inputSchema": {"type": "object", "required": ["run"], "properties": {"run": {"type": "string"}, "wait_s": {"type": "integer"}}}},
    {"name": "bridge_result",
     "description": "Read a run and its last events, or page through a successful answer as JSON. Start at offset 0, then use the returned run, next_offset and sha256 until next_offset is null.",
     "inputSchema": {"type": "object", "required": ["run"], "properties": {
         "run": {"type": "string"}, "events": {"type": "integer"},
         "offset": {"type": "integer", "minimum": 0}, "limit": {"type": "integer", "minimum": 1, "maximum": 12000},
         "sha256": {"type": "string", "description": "Digest of the first page's whole answer. Required after offset zero."}}}},
    {"name": "bridge_eye",
     "description": "Have a video or an audio file watched or heard and get the answer. by agy (default): Gemini opens the file itself, "
                    "the sound whole, the picture about one frame a second. Frame by frame (range FROM-TO, or at T): the file is re-made "
                    "so every frame carries its own time and none is skipped; use it for a flash, a cut, a glitch, anything a few frames "
                    "long. by codex: GPT reads a video's frames as pictures, a second family on the same frames, and where a gateway "
                    "is set it also hears the sound itself. The result says whether the reader's own first counter, last counter "
                    "and picture count match what was sent. A long file is watched in parts by itself; a call that returns while it "
                    "still works is given again unchanged and goes on where it stood.",
     "inputSchema": {"type": "object", "required": ["file", "question"], "properties": {
         "file": {"type": "string", "description": "Absolute path of the video or audio file."},
         "question": {"type": "string", "description": "What to look or listen for."},
         "by": {"type": "array", "items": {"type": "string"}, "description": "agy, codex; both for two readers."},
         "range": {"type": "string", "description": "Frame by frame between two times: \"3.2-3.6\" or \"1:02-1:04\"."},
         "at": {"type": "string", "description": "Frame by frame around one moment (a quarter second each side unless pad is given)."},
         "pad": {"type": "number"}, "step": {"type": "number", "description": "One frame every this many seconds instead of every frame."},
         "tile": {"type": "integer", "enum": [1, 4, 9], "description": "Frames on one picture: 9 to find frames, 1 to read what is in them."},
         "model": {"type": "string"}, "wait_s": {"type": "integer", "description": "How long this call waits (default 540, at most 600)."}}}},
    {"name": "bridge_image",
     "description": "Make or edit a picture with the image tool of Codex or Antigravity (Google's image model) when this host cannot draw. "
                    "action generate (brief) or edit (file and change, one change only). The tool builds the prompt from your brief plus "
                    "the pack's craft rules, refuses a brief that names a real person, starts a write run on the chosen CLI, brings the "
                    "picture into the job folder, verifies it by code (header, size, dimensions, sha256), writes NAME.meta.json beside it "
                    "and, where the judge is on (edit, n above 1, final, or judge true), has a model of another family judge it against "
                    "the brief with one retry on a FAIL. Where no other family is ready the result says needs_host_look: open the picture "
                    "and judge it yourself with the checklist it names. Words in a picture are better typeset with bridge_design. A call "
                    "that returns while the CLI still works is continued with action resume and the job folder; dry_run true prints the "
                    "prompt and the plan and starts nothing.",
     "inputSchema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["generate", "edit", "resume"], "description": "Default generate."},
         "brief": {"type": "string", "description": "generate: what the picture shows, as a camera would record it."},
         "file": {"type": "string", "description": "edit: absolute path of the picture to edit."},
         "change": {"type": "string", "description": "edit: the one change to make."},
         "job": {"type": "string", "description": "resume: the job folder."},
         "by": {"type": "string", "enum": ["auto", "codex", "agy"], "description": "The CLI whose image tool draws (default auto)."},
         "n": {"type": "integer", "minimum": 1, "maximum": 4, "description": "Takes of a generate (default 1)."},
         "out": {"type": "string", "description": "The job folder (default ./polycrew-images/<time>-<name>/ under the working folder)."},
         "aspect": {"type": "string", "description": "W:H, for example 4:5 or 16:9."},
         "refs": {"type": "array", "items": {"type": "string"}, "description": "Reference pictures, up to 4 (PATH or PATH=ROLE)."},
         "final": {"type": "boolean"}, "judge": {"type": "boolean", "description": "Default: off for one draft, on for edit, n above 1 and final."},
         "dry_run": {"type": "boolean"}, "wait_s": {"type": "integer", "description": "How long this call waits (default 540, at most 600)."}}}},
    {"name": "bridge_check",
     "description": "Check your own report or answer before you say done: it flags claims with no evidence beside them (tests pass, all "
                    "green, done, fixed, pushed, committed, released), paths that do not exist under root, file:line references beyond "
                    "the file, versions, percentages and counts a cited file does not hold, quoted lines a cited file does not hold, "
                    "certainty words and unnamed authorities, and placeholders. Each finding has its line, its kind and a suggested "
                    "wording. Give the text, or a file; kind delivery also requires the closing Status, Evidence, Not verified, Next "
                    "lines. Matching is by place, not meaning, and English only: a clean result is not proof.",
     "inputSchema": {"type": "object", "properties": {
         "text": {"type": "string", "description": "The report or answer to check."},
         "file": {"type": "string", "description": "Absolute path of a file to check instead of text."},
         "root": {"type": "string", "description": "Absolute path of the folder relative paths are read from (default: the server's working folder)."},
         "kind": {"type": "string", "enum": ["answer", "report", "delivery"]}}}},
    {"name": "bridge_design",
     "description": "Logos, banners and social cards as layers of data, typeset from real fonts and rendered with Pillow (the optional studio "
                    "extra; without it every action except new, presets and fonts_list says what to install). A spec holds a canvas "
                    "(a platform preset id or a size), a palette, fonts and layers: fills, a text-free plate picture (make one with "
                    "bridge_image), a scrim, shapes, text blocks and a logo. Words are always typeset here, never drawn by an image "
                    "model. Actions: new (a starter spec for a preset), lint (overflow, safe zone, contrast against the pixels behind the "
                    "text, small text, fonts, logo space; writes nothing), render (PNG, JPG or WebP for each preset; a target with lint "
                    "errors is skipped unless force), presets (sizes and safe zones with their source and read date), fonts_list, "
                    "fonts_fetch (an open-licence .ttf or .otf at an https address and its licence text).",
     "inputSchema": {"type": "object", "required": ["action"], "properties": {
         "action": {"type": "string", "enum": ["new", "lint", "render", "presets", "fonts_list", "fonts_fetch"]},
         "spec": {"description": "lint, render: the spec as an object, or the absolute path of a spec file."},
         "preset": {"type": "string", "description": "new: the preset id. presets: one id."},
         "presets": {"type": "array", "items": {"type": "string"}, "description": "lint, render: preset ids to use instead of the spec's exports."},
         "out": {"type": "string", "description": "new: the spec file to write. render: one image file or a folder."},
         "plate": {"type": "string"}, "logo": {"type": "string"}, "find": {"type": "string"},
         "format": {"type": "array", "items": {"type": "string", "enum": ["png", "jpg", "webp"]}}, "quality": {"type": "integer"},
         "force": {"type": "boolean"}, "url": {"type": "string", "description": "fonts_fetch: the font file address."},
         "licence": {"type": "string", "description": "fonts_fetch: the licence text address."}}}},
    {"name": "bridge_list",
     "description": "Recent bridge sessions and runs. running_only=true: only the agents that are waiting or working right now, "
                    "with how long and what each is doing.",
     "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer"}, "running_only": {"type": "boolean"},
                                                      "inbox": {"type": "boolean", "description": "true: only ended runs whose result nobody has read yet."}}}},
    {"name": "bridge_resume",
     "description": "Go on with work that stopped before its end (a usage limit, a lost network, a stall, a timeout, a crash, a "
                    "cancel): the next turn of the same conversation, so nothing the agent did is lost. key is a run id, a "
                    "session id or a session name; prompt adds words for the agent.",
     "inputSchema": {"type": "object", "required": ["key"], "properties": {
         "key": {"type": "string"}, "prompt": {"type": "string"}, "wait_s": {"type": "integer"},
         "grants": {"type": "array", "items": {"type": "string"}, "description": "A permission given now (see bridge_run grants)."},
         "access": {"type": "string", "enum": list(core.ACCESS), "description": "Go on with another access level."}}}},
    {"name": "bridge_cancel",
     "description": "Stop a run the bridge started (a run id or a session), or every running one with all=true.",
     "inputSchema": {"type": "object", "properties": {"run": {"type": "string"}, "all": {"type": "boolean"}}}},
    {"name": "bridge_show",
     "description": "Everything about one run or one session: when it was created, started and ended, the task, the answer, the "
                    "files it changed in its folder, tokens and context used, the CLI's own session id and the command that opens "
                    "the same conversation by hand. key is a run id, a session id or a session name. transcript=true returns a "
                    "session's whole talk (every task and answer).",
     "inputSchema": {"type": "object", "required": ["key"], "properties": {
         "key": {"type": "string"}, "transcript": {"type": "boolean"},
         "why": {"type": "boolean", "description": "true with a run id: why it ended the way it did (cause, tries, the CLI's last error lines, what to do next)."}}}},
    {"name": "bridge_steer",
     "description": "Turn an agent while it works: stops the session's current turn and gives the new instruction as the next turn "
                    "of the same conversation, so it keeps what it read and did.",
     "inputSchema": {"type": "object", "required": ["session", "prompt"],
                     "properties": {"session": {"type": "string"}, "prompt": {"type": "string"}, "wait_s": {"type": "integer"}}}},
    {"name": "bridge_pick",
     "description": "Who should get a task now: the best ready CLI, model and effort for its kind, with the numbers behind the "
                    "choice (runs of that kind in the bridge's book, how many ended well, your own grades, time, quota left) and "
                    "who comes next. It leaves out what is at its limit, signed out, denied or unable to do it. table true adds "
                    "the book's ranking of every model for that kind. Use it before you choose a target yourself.",
     "inputSchema": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": list(book.KINDS)},
         "needs": {"type": "array", "items": {"type": "string", "enum": ["image", "video", "audio", "make-image"]}},
         "access": {"type": "string", "enum": list(core.ACCESS)},
         "not_family": {"type": "array", "items": {"type": "string", "enum": ["claude", "gpt", "gemini"]},
                        "description": "Model families to leave out (a review should not come from the author's own house)."},
         "prefer": {"type": "string", "enum": ["strong", "fast"]},
         "want": {"type": "integer", "description": "How many agents the task goes to (different families first)."},
         "table": {"type": "boolean"}}}},
    {"name": "bridge_review",
     "description": "A review by other model families. Name what to review (paths in cwd, diff: a git ref or \"\" for HEAD, or "
                    "from_run: what an earlier run changed); the bridge picks reviewers outside the author's house (author "
                    "defaults to claude, you), gives each the same blind brief with read access and merges their findings: what "
                    "two reviewers found independently comes first. panel 2 asks two houses. A call that returns before the "
                    "reviewers ended names the review id: call again with show. Check each finding before acting on it, then "
                    "grade the reviewers with bridge_grade.",
     "inputSchema": {"type": "object", "properties": {
         "paths": {"type": "array", "items": {"type": "string"}}, "diff": {"type": "string"}, "from_run": {"type": "string"},
         "by": {"type": "array", "items": {"type": "string"}, "description": "Reviewers named by you: TARGET[:MODEL[:EFFORT]]."},
         "panel": {"type": "integer"}, "author": {"type": "string", "enum": ["claude", "gpt", "gemini"]},
         "focus": {"type": "string"}, "rubric": {"type": "string", "description": "Path to the criteria file. For inline criteria use rubric_text."},
         "rubric_text": {"type": "string", "maxLength": 20000}, "cwd": {"type": "string"},
         "show": {"type": "string", "description": "A review id (v-...): its state and merged findings."},
         "wait_s": {"type": "integer", "description": "How long this call waits (default 45, at most 600)."}}}},
    {"name": "bridge_council",
     "description": "A council of models from different families, for a plan, a design choice, a gap hunt or any question where "
                    "one model's view is not enough. Each member answers alone (round 1), then each sees the others' points and "
                    "votes agree, disagree or unsure on every one (round 2); the bridge tallies: disputed points first, then what "
                    "was agreed. action start (question; paths: the material in cwd; mode consult, plan, gaps, improve or decide; "
                    "panel, default 2; by: members named by you; rounds 1 to 3; lens: a seat per member, such as security or "
                    "cost; from_run: an earlier run's work), show (id: the tally; it also starts the next round when one is due, "
                    "so call it until the council has ended), list, cancel (id). You are the chair: the tally is other models' "
                    "claims, check what you act on.",
     "inputSchema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["start", "show", "list", "cancel"]},
         "question": {"type": "string"}, "paths": {"type": "array", "items": {"type": "string"}},
         "mode": {"type": "string", "enum": list(council.MODES)}, "panel": {"type": "integer", "minimum": 1, "maximum": 4},
         "by": {"type": "array", "items": {"type": "string"}, "description": "Members named by you: TARGET[:MODEL[:EFFORT]]."},
         "rounds": {"type": "integer", "minimum": 1, "maximum": 3}, "lens": {"type": "array", "items": {"type": "string"}},
         "from_run": {"type": "string"}, "cwd": {"type": "string"}, "id": {"type": "string", "description": "A council id (k-...)."},
         "wait_s": {"type": "integer", "description": "How long this call waits (default 45, at most 600)."}}}},
    {"name": "bridge_grade",
     "description": "Your own mark for an answer you have checked, 1 (useless) to 5 (as good as it gets). It is the strongest "
                    "signal bridge_pick has: grade after verifying the work. kind corrects a wrong guess of the task's kind.",
     "inputSchema": {"type": "object", "required": ["run", "grade"], "properties": {
         "run": {"type": "string", "description": "A run or a session, or a review id (v-...): the mark then goes to every reviewer's run."},
         "grade": {"type": "integer", "minimum": 1, "maximum": 5}, "note": {"type": "string"},
         "kind": {"type": "string", "enum": list(book.KINDS)}}}},
    {"name": "bridge_memory",
     "description": "The shared notes of the lead: short facts every new agent session is given above its task (decisions, "
                    "constraints, where things are). action list (default), add (text; scope project or global; cwd for the "
                    "project folder; only_for one CLI) or remove (id). The CLIs share no memory with each other: this is how they "
                    "get the same facts. It works both ways: an agent ends its answer with `LEARNED: a fact` lines, the bridge keeps "
                    "them as proposals (action proposed lists them; no agent is given one), and you settle each after checking it "
                    "against the files: accept (id, or several separated by spaces; scope) makes it a note, drop (id or all) removes it. find narrows list.",
     "inputSchema": {"type": "object", "properties": {"action": {"type": "string", "enum": ["list", "add", "remove", "proposed", "accept", "drop"]},
                                                      "text": {"type": "string"}, "scope": {"type": "string", "enum": ["project", "global"]},
                                                      "cwd": {"type": "string"}, "id": {"type": "string"}, "find": {"type": "string"},
                                                      "only_for": {"type": "string", "description": "A CLI name: only its sessions are given the note."}}}},
    {"name": "bridge_agents",
     "description": "Named agents: a target, model, effort, access and role under one name, used as target @NAME in bridge_run. "
                    "action list (default), add (name, target, model, effort, access, role) or remove (name).",
     "inputSchema": {"type": "object", "properties": {"action": {"type": "string", "enum": ["list", "add", "remove"]},
                                                      "name": {"type": "string"}, "target": {"type": "string"},
                                                      "model": {"type": "string"}, "effort": {"type": "string"},
                                                      "access": {"type": "string", "enum": list(core.ACCESS)}, "role": {"type": "string"}}}},
]


def _instructions():
    try:
        body = registry.compact(registry.view(), models=5)
    except Exception:
        body = ""
    return (f"{brand.PACKAGE} runs the other AI CLIs on this machine as subagents of this session. Call bridge_status first: it says which "
            "target is ready, which is at its limit and which models and effort levels exist. Give work with bridge_run (a complete, "
            "self-contained task), continue the same conversation with bridge_send, and check a finished agent's work before you "
            "report it as done. bridge_list running_only shows who is working now, bridge_show a run's times, files and usage, "
            "bridge_steer turns an agent mid-work, bridge_memory holds the notes every agent is given, handoff passes one "
            "agent's answer to another, and bridge_status detail caps says who reads images, video or audio. A run recovers by itself "
            "from a lost connection, a stall and an empty answer; check and expect make it prove its work and repair it; a result that "
            "says NEEDS AN ANSWER is answered with bridge_send; bridge_resume goes on after a limit or a crash; bridge_list inbox "
            "shows results nobody has read. Codex gets the network when you put network in grants (you decide it, as the lead); anything else a CLI denied "
            "comes only with access full, where full control is turned on. Never move work to a costlier model because one hit a limit; say it and pick with the user's rules. "
            "Name a task's kind (kind: code, review, plan, script, video ...): bridge_pick says who is best for that kind now and why, "
            "target auto takes that choice, bridge_review gets a review from another model family with merged findings, and "
            "bridge_grade (1 to 5, after you checked an answer) is what moves the order. For a plan, a design choice or a gap hunt "
            "where one view is not enough, bridge_council seats models of different families: they answer alone, then vote on each "
            "other's points, and you decide as the chair. peer on bridge_run has another family read the finished work and the "
            "author answer it once; consult lets the agent ask another model mid-task. A video or an audio file to understand goes "
            "to bridge_eye without being asked: plain for what happens and what is said, with range or at for frame-by-frame work "
            "(every frame with its own time; the result says whether the reader's counters match what was sent), by agy and codex for two families on "
            "the same frames. A run that names no model gets the model set in the config (`prefer`), else the CLI's own default.\n"
            + body + _digest())


def _digest():
    try:
        line = router.digest(registry.view())
        return "\n" + line if line else ""
    except Exception:
        return ""


class _WaitEnded(Exception):
    pass


def _ticker(progress, cancelled):
    """What a long wait calls with each run it looks at: a progress note to the host when the run's activity changed."""
    state = {"n": 0, "last": None}

    def tick(run):
        act = "%s %s: %s" % (run.get("target"), run.get("id"), run.get("activity") or run.get("state"))
        if cancelled.is_set() or progress is None or act == state["last"]:
            return
        state["last"] = act
        state["n"] += 1
        _send({"jsonrpc": "2.0", "method": "notifications/progress",
               "params": {"progressToken": progress, "progress": state["n"], "message": core.clip(act, 160)}})
    return tick


def _wait(run_id, wait_s, progress, cancelled, own=True):
    """Wait for a run and describe it. A call the client cancels stops the run it started (`own`), the way a stopped
    relay does; a cancelled bridge_wait on a run started earlier only stops waiting, and the run goes on."""
    wait_s = max(0, min(int(wait_s if wait_s is not None else 45), MAX_WAIT))
    state = {"n": 0, "last": None}

    def tick(run):
        if cancelled.is_set() and not own:
            raise _WaitEnded()
        act = run.get("activity") or run.get("state")
        if cancelled.is_set() or progress is None or act == state["last"]:
            return
        state["last"] = act
        state["n"] += 1
        _send({"jsonrpc": "2.0", "method": "notifications/progress",
               "params": {"progressToken": progress, "progress": state["n"], "message": core.clip(str(act), 160)}})

    try:
        run = runs.wait(run_id, timeout=wait_s, on_tick=tick, cancelled=cancelled.is_set if own else None)
    except _WaitEnded:
        return "", "cancelled"
    if cancelled.is_set():
        return "", "cancelled"
    got = runs.result(run["id"])
    if got["state"] in core.TERMINAL:
        runs.mark_seen(got["id"])
    return runs.describe(got, got.get("text") if got["state"] in core.TERMINAL else None), got["state"]


def _page(got, args):
    offset, limit = args.get("offset", 0), args.get("limit", 6000)
    text = got.get("text") or ""
    if got["state"] != "done" or got.get("blocked") or not text:
        raise core.BridgeError("no successful answer to page: %s is %s" % (got["id"], got["state"]))
    if (type(offset) is not int or not 0 <= offset < len(text) or type(limit) is not int
            or not 1 <= limit <= 12000 or args.get("events")):
        raise core.BridgeError("use a character offset within the answer, limit 1..12000 and no events", code=2, kind="usage")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if (offset or args.get("sha256") is not None) and digest != args.get("sha256"):
        raise core.BridgeError("missing or changed answer digest: start at offset 0 with the run id", code=2, kind="usage")
    end = min(offset + limit, len(text))
    return json.dumps({"run": got["id"], "offset": offset, "next_offset": end if end < len(text) else None,
                       "total": len(text), "sha256": digest, "text": text[offset:end]}, ensure_ascii=False)


def _call(name, a, progress, cancelled):
    """(text, is_error) of one tool call."""
    if name == "bridge_status":
        v = registry.snapshot(refresh=bool(a.get("refresh")), targets=[a["target"]] if a.get("target") else None)
        detail = a.get("detail") or "full"
        if detail == "caps":
            return registry.caps_text(v), False
        text = registry.compact(v) if detail == "compact" else (registry.models_text(v) if detail == "models" else
                                                                registry.full_text(v) + "\n\n" + registry.models_text(v))
        return text, False
    if name == "bridge_pick":
        plan = router.plan(a.get("kind"), a.get("needs"), a.get("access"), a.get("not_family"), a.get("prefer"), max(1, int(a.get("want") or 1)))
        text = router.text(plan)
        if len(plan["choices"]) > 1:
            text += "\nthe %d asked for: %s" % (len(plan["choices"]), " | ".join(router.flags_of(c) for c in plan["choices"]))
        if a.get("table"):
            text += "\n\n" + book.table_text(book.table(30, "model", plan["kind"]), 30, "model", plan["kind"])
        return text, not plan["choice"]
    if name == "bridge_review":
        wait_s = min(600, max(0, int(a.get("wait_s") if a.get("wait_s") is not None else 45)))
        if a.get("show"):
            rid = a["show"]
        else:
            rid = review.start(paths=a.get("paths"), diff=a.get("diff"), from_run=a.get("from_run"), by=a.get("by"), panel=a.get("panel") or 1,
                               focus=a.get("focus"), rubric=a.get("rubric"), rubric_text=a.get("rubric_text"), cwd=a.get("cwd"), author_family=a.get("author"))["id"]
        # a call the host cancels stops waiting; the reviewers go on, and `show` reads them later
        return review.text(review.collect(rid, wait_s=wait_s, stop=cancelled.is_set, on_tick=_ticker(progress, cancelled))), False
    if name == "bridge_council":
        action = a.get("action") or ("show" if a.get("id") else "start")
        if action == "list":
            rows = council.recent()
            return "\n".join("%s  %s  round %d of %d%s  %s" % (r["id"], ", ".join(x["target"] for x in r["members"] if x.get("runs")), r["round"],
                                                              r["rounds"], " ended" if r.get("done") else "", core.clip(core.flat(r["question"]), 80))
                             for r in rows) or "(no councils)", False
        if action == "cancel":
            got = council.cancel(a.get("id") or "")
            return "council %s stopped (%d runs cancelled)" % (got["id"], len(got["stopped"])), False
        wait_s = min(600, max(0, int(a.get("wait_s") if a.get("wait_s") is not None else 45)))
        if action == "show":
            cid = a.get("id") or ""
        else:
            cid = council.start(a.get("question"), paths=a.get("paths"), mode=a.get("mode") or "consult", by=a.get("by"), panel=a.get("panel") or 2,
                                rounds=a.get("rounds"), lens=a.get("lens"), from_run=a.get("from_run"), cwd=a.get("cwd"))["id"]
        # a call the host cancels stops waiting; the council goes on (action cancel stops it), and `show` reads it later
        return council.text(council.collect(cid, wait_s=wait_s, stop=cancelled.is_set, on_tick=_ticker(progress, cancelled))), False
    if name == "bridge_eye":
        items = eye.start(a.get("file"), a.get("question"), by=a.get("by"), range_=a.get("range"), at=a.get("at"), pad=a.get("pad"),
                          step=a.get("step"), tile=a.get("tile"), model=a.get("model"), stop=cancelled.is_set)
        texts, bad = [], False
        for it in items:
            if "long" in it:
                res = eye.collect_long(it, wait_s=min(MAX_WAIT, int(a.get("wait_s") if a.get("wait_s") is not None else 540)),
                                       stop=cancelled.is_set, on_tick=_ticker(progress, cancelled))
                bad = bad or res["state"] == "failed"
                texts.append(eye.long_text(it, res))
                continue
            if "run" in it:
                text, state = _wait(it["run"]["id"], a.get("wait_s") if a.get("wait_s") is not None else 540, progress, cancelled)
                bad = bad or state not in ("done", "queued", "running")
                texts.append(text)
            else:
                texts.append(eye.text_of(it))
        return ("\n\n" + "-" * 78 + "\n\n").join(texts), bad
    if name == "bridge_image":
        action = a.get("action") or "generate"
        wait_s = min(MAX_WAIT, max(0, int(a.get("wait_s") if a.get("wait_s") is not None else 540)))
        if action == "resume":
            job = image.wait(a.get("job") or "", wait_s=wait_s, stop=cancelled.is_set, on_tick=None)
        else:
            kw = dict(by=a.get("by") or "auto", out=a.get("out"), aspect=a.get("aspect"), refs=a.get("refs"), final=bool(a.get("final")),
                      judge=a.get("judge"), mode=action)
            if action == "edit":
                kw.update(edit_file=a.get("file"), change=a.get("change"))
            else:
                kw["n"] = a.get("n") or 1
            if a.get("dry_run"):
                d = image.dry_run(a.get("brief"), **kw)
                return image.dry_text(d), False
            job = image.start(a.get("brief"), **kw)
            job = image.wait(job["dir"], wait_s=wait_s, stop=cancelled.is_set)
        return image.job_text(job), image.exit_code(job) == 1
    if name == "bridge_check":
        text, label = a.get("text"), "the text"
        if a.get("file"):
            try:
                with open(os.path.expanduser(a["file"]), encoding="utf-8", errors="replace") as f:
                    text, label = f.read(), os.path.basename(a["file"])
            except OSError as e:
                raise core.BridgeError("cannot read %s: %s" % (a["file"], e.strerror or e), code=2, kind="usage")
        if not isinstance(text, str) or not text.strip():
            raise core.BridgeError("give the text to check (text) or a file", code=2, kind="usage")
        root = os.path.expanduser(a.get("root") or os.getcwd())
        if not os.path.isdir(root):
            raise core.BridgeError("root %s is not a folder" % root, code=2, kind="usage")
        return truth.text_of(truth.check(text, root=root, kind=a.get("kind") or "answer"), label), False
    if name == "bridge_design":
        act = a.get("action")
        if act == "presets":
            rows = [design.need_preset(a["preset"])] if a.get("preset") else design.find_presets(a.get("find"))
            return "\n".join(design.preset_line(p) for p in rows) or "(no preset matches)", False
        if act == "new":
            spec = design.starter(a.get("preset") or "", plate=a.get("plate"), logo=a.get("logo"))
            if a.get("out"):
                out = os.path.abspath(os.path.expanduser(a["out"]))
                if os.path.exists(out):
                    raise core.BridgeError("%s exists: name another file" % out, code=1, kind="refused")
                with open(out, "w", encoding="utf-8") as f:
                    f.write(json.dumps(spec, indent=1, ensure_ascii=False) + "\n")
                return "wrote %s" % out, False
            return json.dumps(spec, indent=1, ensure_ascii=False), False
        if act == "fonts_list":
            try:
                rows = [f for f in design.catalog(os.getcwd()) if not a.get("find") or a["find"].lower() in f["family"].lower()]
                return design.fonts_text(rows), False
            except core.BridgeError:
                return design.fonts_text(design.font_files(os.getcwd()), plain=True), False
        if act == "fonts_fetch":
            got = design.fetch_font(a.get("url"), a.get("licence"))
            return "saved %s (%s %s); licence %s; use it as \"%s:400\"" % (got["path"], got["family"], got["style"], got["licence"], got["family"]), False
        if act in ("lint", "render"):
            if a.get("spec") is None:
                raise core.BridgeError("give the spec: an object, or the path of a spec file", code=2, kind="usage")
            if act == "lint":
                res = design.lint(a["spec"], only=a.get("presets"))
                return design.lint_text(res), not res["ok"]
            res = design.render(a["spec"], out=a.get("out"), only=a.get("presets"), formats=a.get("format") or ["png"],
                                quality=int(a.get("quality") or 90), force=bool(a.get("force")))
            return design.render_text(res), not res["ok"]
        raise core.BridgeError("action is new, lint, render, presets, fonts_list or fonts_fetch", code=2, kind="usage")
    if name == "bridge_grade":
        rows = book.grade_any(a.get("run") or "", a.get("grade"), a.get("note"), a.get("kind"))
        return "\n".join("graded %s: %d of 5 (%s%s, %s task)" % (got["run"], got["grade"], got["target"], " " + got["model"] if got.get("model") else "",
                                                                 got.get("kind") or "other") for got in rows), False
    if name in ("bridge_run", "bridge_send"):
        req = {k: a.get(k) for k in ("prompt", "model", "effort", "access", "cwd", "files", "timeout_s", "name", "handoff", "attach",
                                     "add_dirs", "schema", "no_memory", "check", "expect", "fix_rounds", "retries", "idle_s",
                                     "on_limit", "fallback", "needs", "grants", "kind", "priority", "peer", "consult", "consult_by", "eye")}
        if name == "bridge_run":
            req["target"] = a.get("target")
        else:
            req["session"] = a.get("session")
            if not req["session"]:
                raise core.BridgeError("bridge_send needs a session", code=2, kind="usage")
        run = runs.start(req)
        text, state = _wait(run["id"], a.get("wait_s"), progress, cancelled)
        return text, state not in ("done", "queued", "running")
    if name == "bridge_wait":
        text, state = _wait(a.get("run") or "", a.get("wait_s"), progress, cancelled, own=False)
        return text, state not in ("done", "queued", "running")
    if name == "bridge_result":
        if any(k in a for k in ("offset", "limit", "sha256")):
            got = runs.result(a.get("run") or "")
            page = _page(got, a)
            runs.mark_seen(got["id"])
            return page, False
        got = runs.result(a.get("run") or "", events=int(a.get("events") or 0))
        text = runs.describe(got, got.get("text"))
        if got["state"] in core.TERMINAL:
            runs.mark_seen(got["id"])
        if got.get("events"):
            from .cli import _event_line
            text += "\n\nlast events:\n" + "\n".join(_event_line(e) for e in got["events"])
        return text, False
    if name == "bridge_list" and a.get("running_only"):
        return view.running_text(view.running()), False
    if name == "bridge_list" and a.get("inbox"):
        rows = runs.inbox()
        return "\n".join("%s%s" % (runs.headline(r), " | %s" % core.clip(r.get("asks") and "asks: %s" % r["asks"] or r.get("error") or "", 160)
                                    if r.get("asks") or r.get("error") else "") for r in rows) or "(no unread results)", False
    if name == "bridge_resume":
        run = runs.resume(a.get("key") or "", extra=a.get("prompt"), grants=a.get("grants"), access=a.get("access"))
        text, state = _wait(run["id"], a.get("wait_s"), progress, cancelled)
        return "resumed as %s\n%s" % (run.get("resumed"), text), state not in ("done", "queued", "running")
    if name == "bridge_show":
        key = str(a.get("key") or "").strip()
        sess = None if runs.RUN_ID.match(key) else runs.find_session(key)
        if key.startswith("v-") and not sess and not a.get("transcript") and not a.get("why"):
            return review.text(review.collect(key)), False
        if a.get("transcript"):
            sess = sess or runs.load_session(runs.load(runs.resolve(key))["session"])
            return view.transcript(sess), False
        if a.get("why") and not sess:
            return view.why(runs.resolve(key))[1], False
        if not sess:
            runs.mark_seen(runs.resolve(key))
        if sess:
            return view.show_session(sess)[1], False
        rid = runs.resolve(key)
        return view.show_run(rid)[1] + "\n\nwhere its time went:\n" + book.profile(rid)[1], False
    if name == "bridge_steer":
        run = runs.steer(a.get("session") or "", a.get("prompt") or "")
        text, state = _wait(run["id"], a.get("wait_s"), progress, cancelled)
        if run.get("stopped"):
            text = "stopped %s; the new instruction is the next turn\n%s" % (", ".join(run["stopped"]), text)
        return text, state not in ("done", "queued", "running")
    if name == "bridge_memory":
        action = a.get("action") or "list"
        if action == "add":
            n = notes.note_add(a.get("text"), scope=a.get("scope") or "project", cwd=a.get("cwd"), target=a.get("only_for"))
            return "note %s saved (%s%s)" % (n["id"], n["scope"], ": %s" % core.short(n["project"]) if n.get("project") else ""), False
        if action == "remove":
            notes.note_remove(a.get("id") or "")
            return "removed %s" % a.get("id"), False
        if action == "proposed":
            return notes.proposed_text(notes.proposed()), False
        if action in ("accept", "drop"):
            got = notes.proposal_settle(str(a.get("id") or "").split(), action == "accept", scope=a.get("scope") or "project", target=a.get("only_for"))
            return "\n".join("note %s saved (%s): %s" % (g["id"], g["scope"], core.clip(g["text"], 120)) if g.get("id")
                             else "dropped %s" % g["dropped"] for g in got), False
        words = [w for w in (a.get("find") or "").lower().split() if w]
        items = notes.notes_for(a["cwd"], find=a.get("find")) if a.get("cwd") else [
            n for n in notes.all_notes() if all(w in n.get("text", "").lower() for w in words)]
        return "\n".join("%s %s %s%s" % (n["id"], n["scope"], " ".join(n["text"].split()),
                                          " [%s]" % core.short(n["project"]) if n.get("project") else "") for n in items) or "(no shared notes)", False
    if name == "bridge_agents":
        action = a.get("action") or "list"
        if action == "add":
            return notes.agent_line(notes.agent_add(a.get("name"), a.get("target"), model=a.get("model"), effort=a.get("effort"),
                                                    access=a.get("access"), role=a.get("role"))), False
        if action == "remove":
            notes.agent_remove(a.get("name") or "")
            return "removed @%s" % str(a.get("name")).lstrip("@"), False
        return "\n".join(notes.agent_line(dict(v, name=k)) for k, v in sorted(notes.agents().items())) or "(no named agents yet)", False
    if name == "bridge_list":
        limit = int(a.get("limit") or 10)
        lines = ["sessions:"]
        for s in runs.list_sessions(limit=limit):
            lines.append("  %s %s %s turns %d %s %s" % (s["id"], s["target"], s.get("model") or "-", len(s.get("turns") or []),
                                                       s.get("last_state") or "-", s.get("name") or ""))
        lines.append("runs:")
        for r in runs.list_runs(limit=limit):
            lines.append("  " + runs.headline(runs._reap(r)))
        return "\n".join(lines), False
    if name == "bridge_cancel":
        if a.get("all"):
            got = runs.cancel_all()
            return ("\n".join(runs.headline(r) + (" | %s" % r["error"] if r["state"] not in core.TERMINAL and r.get("error") else "")
                              for r in got) or "(nothing was running)"), any(r["state"] not in core.TERMINAL for r in got)
        return runs.headline(runs.cancel(a.get("run") or "")), False
    raise core.BridgeError("unknown tool %s" % name, code=2, kind="usage")


def _handle_call(msg, cancelled):
    params = msg.get("params")
    meta = params.get("_meta") if isinstance(params, dict) else None
    args = params.get("arguments") if isinstance(params, dict) else None
    if not isinstance(params, dict) or not isinstance(args if args is not None else {}, dict) or not isinstance(params.get("name"), str):
        _send({"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32602, "message": "tools/call needs params {name, arguments}"}})
        return
    progress = meta.get("progressToken") if isinstance(meta, dict) else None
    try:
        text, is_error = _call(params["name"], args or {}, progress, cancelled)
    except core.BridgeError as e:
        text, is_error = "%s: %s" % (e.kind, e.message), True
    except Exception as e:
        text, is_error = "bridge error: %s: %s" % (type(e).__name__, e), True
    if not cancelled.is_set():
        _send({"jsonrpc": "2.0", "id": msg.get("id"), "result": {"content": [{"type": "text", "text": text}], "isError": bool(is_error)}})


PKG = os.path.dirname(os.path.abspath(__file__))


def _code_stamp():
    """What the bridge's own code looks like on disk now, so a server that started before an update notices the update."""
    seen = []
    for base, dirs, files in os.walk(PKG):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for f in files:
            if f.endswith(".py"):
                try:
                    st = os.stat(os.path.join(base, f))
                    seen.append((os.path.join(base, f), st.st_mtime_ns, st.st_size))
                except OSError:
                    pass
    return tuple(sorted(seen))


class _Reader:
    """Lines from stdin, read by hand: nothing sits in a buffer the server would lose when it starts its new code."""

    def __init__(self):
        self.rest = b""
        replay = os.environ.pop(brand.env("MCP_REPLAY"), None)
        # the server before this one (the same process, so the same pid) handed over what it had read: only that file
        if replay and os.path.realpath(replay) == os.path.realpath(_replay_path()):
            try:
                with open(replay, "rb") as f:
                    self.rest = f.read()
                os.unlink(replay)
            except OSError:
                pass

    def __iter__(self):
        fd = sys.stdin.fileno()
        while True:
            while b"\n" in self.rest:
                line, self.rest = self.rest.split(b"\n", 1)
                yield line
            chunk = os.read(fd, 65536)
            if not chunk:
                if self.rest.strip():
                    line, self.rest = self.rest, b""
                    yield line
                return
            self.rest += chunk


def _replay_path():
    return os.path.join(str(core.home()), "mcp-replay-%d.jsonl" % os.getpid())


def _restart(pending):
    """The bridge's code changed since this server started. Start the new code in this same process, with the request in
    hand and everything already read given to it: the host keeps its connection and notices nothing. Returns only when
    the new code could not be started (it does not import, the hand-over file could not be written): the old code goes on.
    Without it, long-lived sessions would keep serving old code while the code under them changed."""
    try:                                                           # the server itself, on the new code, with nothing to read: it must start and end cleanly
        env = {k: v for k, v in os.environ.items() if k != brand.env("MCP_REPLAY")}
        ok = subprocess.run([sys.executable, "-I", core.entry_path(), "mcp"], stdin=subprocess.DEVNULL, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        return
    path = _replay_path()
    argv = list(getattr(sys, "orig_argv", None) or [])
    if not argv:                                                   # Python 3.9 has no sys.orig_argv
        argv = ([sys.executable, "-I", sys.argv[0]] + sys.argv[1:] if os.path.basename(sys.argv[0]) == "_entry.py"
                else [sys.executable, "-m", brand.IMPORT, "mcp"])
    try:
        with open(path, "wb") as f:
            f.write(pending)
        os.environ[brand.env("MCP_REPLAY")] = path
        sys.stdout.flush()
        os.execv(sys.executable, argv)
    except OSError:
        if os.environ.pop(brand.env("MCP_REPLAY"), None):
            try:
                os.unlink(path)
            except OSError:
                pass


def serve():
    calls = {}
    reader = _Reader()
    started = tried = _code_stamp()
    for line in reader:
        raw = line.decode("utf-8", "replace").strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            _send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
            continue
        if not isinstance(msg, dict):
            continue
        method, mid = msg.get("method"), msg.get("id")
        try:
            if method == "notifications/cancelled":
                params = msg.get("params")
                key = params.get("requestId") if isinstance(params, dict) else None
                call = calls.get(key) if isinstance(key, (str, int)) else None
                if call and call[0].is_alive():
                    call[1].set()
                continue
            if method is None or mid is None:
                continue                                               # a notification or a reply: nothing to answer
            if method == "initialize":
                p = msg.get("params")
                asked = p.get("protocolVersion") if isinstance(p, dict) else None
                _send({"jsonrpc": "2.0", "id": mid, "result": {
                    "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0], "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": brand.MCP_SERVER, "title": brand.NAME, "version": core.VERSION}, "instructions": _instructions()}})
            elif method == "ping":
                _send({"jsonrpc": "2.0", "id": mid, "result": {}})
            elif method == "tools/list":
                _send({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
            elif method == "tools/call":
                if not isinstance(mid, (str, int)):
                    _send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32600, "message": "request id must be an integer or a string"}})
                    continue
                calls = {key: c for key, c in calls.items() if c[0].is_alive()}
                now = _code_stamp() if not calls else started      # never under a call that is still being answered
                if now != started and now != tried:
                    tried = now                                    # code that does not start is not tried again until it changes
                    _restart(line + b"\n" + reader.rest)
                cancelled = threading.Event()
                t = threading.Thread(target=_handle_call, args=(msg, cancelled))
                t.daemon = True
                calls[mid] = (t, cancelled)
                t.start()
            elif method in ("resources/list", "prompts/list", "resources/templates/list"):
                key = {"resources/list": "resources", "prompts/list": "prompts", "resources/templates/list": "resourceTemplates"}[method]
                _send({"jsonrpc": "2.0", "id": mid, "result": {key: []}})
            else:
                _send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found: %s" % method}})
        except Exception as e:                                     # one bad request never ends the server
            _send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": "internal error: %s: %s" % (type(e).__name__, e)}})
    # The host closed its side: calls already taken still answer, for a short while (a host that only closed its input
    # reads them). The runs those calls started are not stopped: they are detached, their results wait in the inbox, and
    # the next session is told. (A relay agent the lead stops is different: its command waits with --bound and takes its
    # run with it.)
    end = core.now() + 45
    for t, _ in calls.values():
        t.join(max(0, end - core.now()))
    return 0
