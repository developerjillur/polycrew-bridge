"""polycrew: the command line of polycrew-bridge. Plain text by default (what an agent or a person reads), --json for the
whole record. Exit codes: 0 fine, 1 failed or refused, 2 usage, 3 still running when the wait ended."""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys

from . import brand, adapters, bench, book, core, council, design, eye, hosts, image, know, notes, registry, review, router, runs, truth, view


def _out(args, data, text):
    if getattr(args, "json", False):
        sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    else:
        sys.stdout.write((text or "").rstrip("\n") + "\n")


def _whole(args):
    """Whether an answer is printed with every character: always into a pipe or a file (a script keeps what it reads),
    on a terminal only when asked. `--short` asks for the cut view anywhere."""
    if getattr(args, "short", False):
        return False
    return bool(getattr(args, "full", False)) or not sys.stdout.isatty()


def _show(args, got, extra=""):
    """Print a run: its record as JSON, its answer alone and whole (`--text`), or the described view. Returns True when
    `--text` was asked of a run that has no answer to print (the exit code then says so)."""
    text = got.get("text") if got["state"] in core.TERMINAL else None
    if getattr(args, "text", False) and not getattr(args, "json", False):
        if got["state"] not in core.TERMINAL:
            sys.stderr.write(f"{brand.COMMAND}: %s is still %s: no answer yet (`{brand.COMMAND} wait %s --text`)\n" % (got["id"], got["state"], got["id"]))
            return True
        if got.get("blocked"):
            sys.stderr.write(f"{brand.COMMAND}: %s reported a blocker; inspect with `{brand.COMMAND} result %s --json`\n" % (got["id"], got["id"]))
            return True
        if got["state"] != "done" and (text or "").strip():
            sys.stderr.write(f"{brand.COMMAND}: %s ended %s; partial output withheld. Inspect with `{brand.COMMAND} result %s --json`\n" % (
                got["id"], got["state"], got["id"]))
            return True
        if not (text or "").strip():
            sys.stderr.write(f"{brand.COMMAND}: %s ended %s without an answer%s\n" % (got["id"], got["state"], ": %s" % core.flat(got["error"]) if got.get("error") else ""))
            return True
        sys.stdout.write(text if text.endswith("\n") else text + "\n")
        return False
    _out(args, got, runs.describe(got, text, whole=_whole(args)) + extra)
    return False


def _answer_flags(p):
    p.add_argument("--text", action="store_true",
                   help="only the whole answer of a successful run (no partial output on failure)")
    p.add_argument("--full", action="store_true", help="on a terminal: print a long answer whole (a pipe or a file always gets it whole)")
    p.add_argument("--short", action="store_true", help="in a pipe: show a long answer cut to its start and end, as a terminal does")


def _targets(args):
    t = getattr(args, "target", None)
    return [t] if t else None


# ------------------------------------------------------------------------------------------------------ registry
def cmd_status(args):
    if getattr(args, "background", False):
        # A session's start asks for this. One reading at a time for the whole Mac, at a low priority, of the stale parts
        # only, and not at all while the machine is busy unless what is known is over an hour old.
        core.be_nice(dict(core.config(), nice=15))
        with core.locked("refresh", wait=False) as held:
            if held is None:
                return 0
            a = registry.age(registry.load())
            if core.machine()["busy"] and a is not None and a < 3600:
                return 0
            registry.snapshot(refresh=False)
        return 0
    v = registry.snapshot(refresh=args.refresh, targets=_targets(args))
    if args.detail == "caps":
        return cmd_caps(args, v)
    if args.detail == "models":
        _out(args, {n: e.get("models") for n, e in v["targets"].items()}, registry.models_text(v))
        return 0
    if args.detail == "compact":
        args.compact = True
    if args.quiet:
        return 0
    text = registry.compact(v) if args.compact else registry.full_text(v)
    a = registry.age(v)
    if not args.compact:
        text += "\n" + registry.machine_line(core.machine())
    if a is not None and not args.compact:
        text += "\n(registry read %s ago; `--refresh` reads every CLI again)" % core.span(a)
    _out(args, v, text)
    return 0


def cmd_models(args):
    v = registry.snapshot(refresh=args.refresh, targets=_targets(args), parts=("probe", "models"))
    _out(args, {n: e.get("models") for n, e in v["targets"].items()}, registry.models_text(v, show_hidden=args.all))
    return 0


def cmd_usage(args):
    v = registry.snapshot(refresh=True, targets=_targets(args), parts=("probe", "limits"))
    lines = []
    for n, e in v["targets"].items():
        lim = e.get("limits") or {}
        lines.append("%s: %s%s" % (n, e.get("state"), " (plan %s)" % lim["plan"] if lim.get("plan") else ""))
        for w in lim.get("windows") or []:
            lines.append("  %-14s left %s%%%s" % (w["name"], "%g" % w["left"] if w.get("left") is not None else "?",
                                                 ", resets %s" % core.local(w["resets_at"]) if w.get("resets_at") else ""))
        if lim.get("until"):
            lines.append("  usable again: %s" % core.local(lim["until"]))
        if lim.get("note"):
            lines.append("  %s" % lim["note"])
    _out(args, {n: e.get("limits") for n, e in v["targets"].items()}, "\n".join(lines))
    return 0


def cmd_pick(args):
    plan = router.plan(args.kind, [n for n in (args.needs or "").split(",") if n.strip()], args.access,
                       [f for f in (args.not_family or "").split(",") if f.strip()], args.prefer, max(1, args.want), model=args.model)
    c = plan["choice"]
    got = dict(plan, target=c["target"] if c else None, model=c.get("model_used") if c else None, effort=c.get("effort") if c else None,
               defaults={"model": c.get("model_used"), "effort": c.get("effort")} if c else None)
    text = router.text(plan)
    if len(plan["choices"]) > 1:
        text += "\nthe %d asked for: %s" % (len(plan["choices"]), " | ".join(router.flags_of(x) for x in plan["choices"]))
    _out(args, got, text)
    return 0 if c else 1


# ---------------------------------------------------------------------------------------------------------- runs
def _prompt(args):
    parts = []
    if getattr(args, "prompt_file", None):
        if args.prompt_file == "-":
            parts.append(sys.stdin.read())
        else:
            try:
                with open(os.path.expanduser(args.prompt_file), encoding="utf-8") as f:
                    parts.append(f.read())
            except OSError as e:
                raise core.BridgeError("cannot read the prompt file: %s" % e, code=2, kind="usage")
            except UnicodeDecodeError:
                # `-f clip.mp4` (meant as an attachment) used to end in a traceback.
                raise core.BridgeError("the prompt file %s is not UTF-8 text: -f reads the task's words from a file; to give the agent "
                                       "a picture, a video, an audio file or a document, use --attach (-a)" % args.prompt_file, code=2, kind="usage")
    if getattr(args, "prompt", None):
        parts.append(" ".join(args.prompt))
    if not parts and not sys.stdin.isatty():
        parts.append(sys.stdin.read())
    return "\n\n".join(p.strip() for p in parts if p and p.strip())


class _Bound:
    """Ties a run to the command that waits for it: when the command is stopped, the run is stopped too. A relay agent
    the lead stops (or a session that ends) must not leave the other CLI working with nobody to read its answer. It
    listens from before the run starts: a stop that arrives while the worker is being started is kept and carried out as
    soon as the run has an id. The run it stops is the one being waited on now: a task that went on at a fallback
    target is stopped there."""

    def __init__(self):
        self.run_id, self.hit = None, False
        for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            signal.signal(s, self._stop)

    def arm(self, run_id):
        self.run_id = run_id
        if self.hit:
            self._stop(None, None)

    def _stop(self, signum, frame):
        if self.run_id is None:
            self.hit = True
            return
        for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            signal.signal(s, signal.SIG_IGN)                       # one stop is enough; the next signal must not cut it short
        rid = self.run_id
        try:
            for _ in range(4):                                     # the same hops `runs.wait` follows
                moved = runs.load(rid).get("fallback_run")
                if not moved:
                    break
                rid = moved
            runs.cancel(rid, settle=0)
        except core.BridgeError:
            pass
        os._exit(130)


def _finish_run(args, run):
    """Wait as asked, then print the run (with its answer when it is finished)."""
    if args.wait is not None:
        run = runs.wait(run["id"], timeout=args.wait if args.wait > 0 else None)
    got = runs.result(run["id"], events=getattr(args, "events", 0) or 0)
    if run.get("resumed") and not getattr(args, "json", False) and not getattr(args, "text", False):
        sys.stdout.write("resumed as %s\n" % run["resumed"])
    none = _show(args, got)
    if got["state"] in core.TERMINAL:
        runs.mark_seen(got["id"])
    if got["state"] == "done":
        return 1 if none else 0
    return 3 if got["state"] in ("queued", "running") else 1


def cmd_run(args):
    req = {"target": args.target, "prompt": _prompt(args), "model": args.model, "effort": args.effort, "access": args.access,
           "cwd": args.cwd, "session": getattr(args, "session", None), "name": args.name, "files": args.file, "add_dirs": args.add_dir,
           "images": args.image, "timeout_s": args.timeout, "schema": args.schema, "raw": args.raw, "force": args.force,
           "handoff": args.handoff, "no_memory": args.no_memory, "attach": args.attach, "check": args.check, "expect": args.expect,
           "fix_rounds": args.fix_rounds, "retries": args.retries, "idle_s": args.idle, "on_limit": args.on_limit,
           "fallback": args.fallback, "needs": [n for n in (args.needs or "").split(",") if n.strip()], "grants": args.grant,
           "kind": getattr(args, "kind", None), "priority": getattr(args, "priority", None),
           "peer": getattr(args, "peer", None), "consult": getattr(args, "consult", None), "consult_by": getattr(args, "consult_by", None), "eye": getattr(args, "eye", None)}
    bound = _Bound() if getattr(args, "bound", False) and args.wait is not None else None
    run = runs.start(req)
    if bound:
        bound.arm(run["id"])
    return _finish_run(args, run)


ASK_KEYS = ("state", "target", "model", "effort", "task_kind", "fail_kind", "limit_reset", "limit_until", "shrunk", "denied", "blocked", "switched_from", "switched_why", "attempts", "tools",
            "picked")


def _ask_data(text):
    """The JSON object in an answer: the whole text, a fenced block, or the outermost braces. None when there is none."""
    text = (text or "").strip()
    cands = [text]
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if m:
        cands.append(m.group(1))
    a, b = text.find("{"), text.rfind("}")
    if 0 <= a < b:
        cands.append(text[a:b + 1])
    for c in cands:
        try:
            v = json.loads(c)
        except ValueError:
            continue
        if isinstance(v, dict):
            return v
    return None


def _ask_wait(run, timeout, queue_timeout):
    """Bound admission separately. Once admitted, retries and fallbacks share the answer deadline."""
    until = run["created"] + queue_timeout
    while run["state"] == "queued":
        left = until - core.now()
        if left <= 0:
            return run
        run = runs.wait(run["id"], timeout=min(left, 2.0))
    if run["state"] in core.TERMINAL:
        return run
    remaining = (run.get("started") or core.now()) + timeout + 90 - core.now()
    return runs.wait(run["id"], timeout=max(0, remaining))


def cmd_ask(args):
    """One question from a script, one JSON answer on stdout. The call is read-only, carries no shared notes and no report
    line, starts in an empty folder unless one is named, waits for the answer and stops its run when the caller is
    stopped or the wait runs out: a script that gave up must not leave an agent working for nobody."""
    began = core.now()
    out = {"ok": False, "via": brand.PACKAGE, "version": core.VERSION}

    def done(code):
        out["seconds"] = round(core.now() - began, 1)
        sys.stdout.write(json.dumps(out, ensure_ascii=False, sort_keys=True) + "\n")
        return code

    if core.depth() > 0:
        out.update(kind="refused", error="this process is already inside a bridge run: a bridged agent's script asks its model by its own route")
        return done(1)
    try:
        if args.timeout <= 0 or args.queue_timeout <= 0:
            raise core.BridgeError("timeout and queue-timeout must be positive seconds", code=2, kind="usage")
        cwd = args.cwd
        if not cwd:
            spot = core.home() / "ask" / ("a-%d-%s" % (os.getpid(), os.urandom(3).hex()))
            spot.mkdir(parents=True, exist_ok=True)
            cwd = str(spot)
        req = {"target": args.target, "prompt": _prompt(args), "model": args.model, "effort": args.effort, "access": "read",
               "cwd": cwd, "add_dirs": args.add_dir, "attach": args.attach, "schema": args.schema, "raw": True, "no_memory": True,
               "timeout_s": args.timeout, "retries": args.retries, "on_limit": "stop", "fallback": args.fallback,
               "kind": args.kind, "needs": [n for n in (args.needs or "").split(",") if n.strip()],
               "priority": args.priority, "src": "script", "lean": True, "name": None, "fix_rounds": args.fix_rounds}
        bound = _Bound()
        run = runs.start(req)
        bound.arm(run["id"])
        run = _ask_wait(run, args.timeout, args.queue_timeout)
        got = runs.result(run["id"])
        out["queue_s"] = round(max(0, (got.get("started") or got.get("ended") or core.now()) - got["created"]), 1)
        if got["state"] not in core.TERMINAL:
            queued = got["state"] == "queued" and not got.get("started")
            reason = "queue" if queued else "answer"
            budget = args.queue_timeout if queued else args.timeout + 90
            try:
                stopped = runs.cancel(got["id"], settle=5)
                note = "state after stop request: %s" % stopped["state"]
            except core.BridgeError as exc:
                note = "stop not confirmed: %s" % core.flat(exc.message)
            out.update(kind="timeout", phase=reason, run=got["id"],
                       error="%s timeout after %d s for %s; %s" % (reason, budget, got["id"], note))
            return done(1)
        runs.mark_seen(got["id"])
        out.update({k: got.get(k) for k in ASK_KEYS if got.get(k) is not None}, run=got["id"], text=got.get("text") or "")
        usage = got.get("usage") or {}
        if usage:
            out["usage"] = usage
        if got["state"] != "done":
            out.update(kind={"limited": "limited", "cancelled": "cancelled"}.get(got["state"]) or got.get("fail_kind") or "error",
                       error=got.get("error") or "the run ended as %s" % got["state"])
            return done(3 if got["state"] == "limited" else 1)
        if got.get("blocked"):
            out.update(kind="blocked", error="agent reported a blocker: %s" % core.flat(got["blocked"]))
            return done(1)
        if args.schema or args.want_json:
            data = _ask_data(out["text"])
            if data is None:
                out.update(kind="bad_answer", error="the answer holds no JSON object")
                return done(1)
            out["data"] = data
        out["ok"] = True
        return done(0)
    except core.BridgeError as e:
        out.update(e.as_dict())
        return done(3 if e.kind == "limited" else (e.code or 1))
    finally:
        if not args.cwd:
            try:
                os.rmdir(cwd)                                      # the empty folder this call made, when nothing was written in it
            except (OSError, UnboundLocalError):
                pass


RELAY_BASIC = {"model": "--model", "effort": "--effort", "access": "--access", "cwd": "--cwd", "name": "--name", "kind": "--kind"}
RELAY_MORE = {"priority": "--priority", "attach": "--attach", "add-dir": "--add-dir", "file": "--file", "from": "--from", "expect": "--expect", "check": "--check",
              "schema": "--schema", "fix-rounds": "--fix-rounds", "grant": "--grant", "fallback": "--fallback", "on-limit": "--on-limit",
              "timeout": "--timeout", "no-memory": "--no-memory", "peer": "--peer", "consult": "--consult", "consult-by": "--consult-by"}
RELAY_LINE = re.compile(r"^([a-z][a-z-]*):[ \t]*(.*)$")


def relay_parse(text):
    """A relay agent's prompt as (options, task text, lines that looked like options and were left in the task).
    Options are `key: value` lines at the very top. The seven plain ones (model, effort, access, cwd, name, kind, session)
    count as they stand. The others (attach, expect, check and the rest: they open files or run a command) count only when
    the header is closed by a line `---`: a pasted task that happens to begin with `check: ...` stays a task."""
    lines = text.strip("\n").split("\n")
    known = set(RELAY_BASIC) | set(RELAY_MORE) | {"session"}
    head = []
    for line in lines:
        m = RELAY_LINE.match(line.strip())
        if not m or m.group(1) not in known:
            break
        head.append((m.group(1), m.group(2).strip()))
    closed = len(head) < len(lines) and lines[len(head)].strip() == "---"
    if closed:
        return head, "\n".join(lines[len(head) + 1:]).strip(), []
    keep = 0
    while keep < len(head) and head[keep][0] not in RELAY_MORE:
        keep += 1
    return head[:keep], "\n".join(lines[keep:]).strip(), [k for k, _v in head[keep:]]


def cmd_relay(args):
    """What a relay agent runs: the whole prompt comes in as it was written, the option lines are read here, by code,
    and never pass through a shell."""
    opts, task, left = relay_parse(_prompt(args))
    if not task:
        raise core.BridgeError("the prompt holds no task after its option lines", code=2, kind="usage")
    session = next((v for k, v in opts if k == "session" and v), None) or args.session
    argv = ["send", session] if session else ["run", args.target]
    for k, v in opts:
        if k == "session" or (session and k == "name"):
            continue
        if k == "no-memory":
            if v.lower() not in ("no", "false", "0", "off"):
                argv.append("--no-memory")
        elif k in ("peer", "consult") and v.lower() in ("", "yes", "true", "on"):
            argv.append("--peer=auto" if k == "peer" else "--consult=1")      # a bare `peer:` means what a bare --peer means
        elif v:
            argv.append("%s=%s" % ((RELAY_BASIC.get(k) or RELAY_MORE[k]), v))
    if args.wait is not None:
        argv.append("--wait=%d" % args.wait)
    if args.bound:
        argv.append("--bound")
    if args.json:
        argv.append("--json")
    ns = parser().parse_args(argv)
    ns.prompt, ns.prompt_file = [task], None
    if left:                                                       # said before the run: a long task must not hide it for an hour
        sys.stderr.write("note: these lines stayed in the task text and were not read as options: %s. Options beyond model, effort, "
                         "access, cwd, name, kind and session count only in a header closed by a line `---`.\n" % ", ".join("%s:" % k for k in left))
        sys.stderr.flush()
    return ns.fn(ns)


def cmd_priority(args):
    run = runs.set_priority(args.key, args.priority)
    _out(args, run, "%s now waits with priority %s" % (run["id"], run["priority"]))
    return 0


def cmd_resume(args):
    return _finish_run(args, runs.resume(args.key, extra=" ".join(args.prompt or []), grants=args.grant, access=args.access))


TRUST = ("codex", "agy", "gemini")
TRUST_TEXT = f"""Full control means: codex and agy (and gemini where that target is on) run with no sandbox and no approval step by default.
Each of them can then read, change and delete any file your user can, run any command and use the network, without asking.
What stays: the lead (Claude) decides every run and can still give less (--access write or read); the bridge follows what
each run changes in its folder; the model deny list holds; every full-access agent is told a short safety note (stay inside the
task's folders, publish, send or delete nothing unless the task says so). That note is an instruction to the agent, not
a lock. The Claude CLI target does not get full access by default: it keeps your own Claude Code
permission rules unless the lead names --access full for one run.
Turn it off any time: {brand.COMMAND} trust off"""


def cmd_trust(args):
    cfg = core.config()
    on = [t for t in TRUST if (cfg["targets"].get(t) or {}).get("default_access") == "full" and (cfg["targets"].get(t) or {}).get("enabled", True)]
    if args.action == "status":
        text = "full access may be used: %s\nfull access by default: %s\nevery other target and run: %s access unless the lead names one" % (
            "yes" if cfg.get("allow_full_access") else f"no (`{brand.COMMAND} trust on`, in your own terminal)", ", ".join(on) or "none",
            cfg.get("default_access") or "write")
        _out(args, {"allow_full_access": bool(cfg.get("allow_full_access")), "full_by_default": on}, text)
        return 0
    # The same guard as `polycrew config set`: this is the policy that holds agents back, so the user changes it, in a terminal.
    if core.depth() > 0 or not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise core.BridgeError(f"full control is turned on or off by the user, in a terminal of their own: `{brand.COMMAND} trust %s` does not run from "
                               "an agent's shell or inside a bridge run" % args.action, code=1, kind="refused")
    if args.action == "on":
        sys.stdout.write(TRUST_TEXT + "\n")
        if not args.yes:
            sys.stdout.write("Type yes to turn full control on: ")
            sys.stdout.flush()
            if sys.stdin.readline().strip().lower() != "yes":
                sys.stdout.write("nothing changed\n")
                return 1
        core.config_set("allow_full_access", True)
        for t in TRUST:
            core.config_set("targets.%s.default_access" % t, "full")
        on = [t for t in TRUST if (core.config()["targets"].get(t) or {}).get("enabled", True)]
        sys.stdout.write("full control is on for %s (saved in %s)\n" % (", ".join(on), core.short(core.config_path())))
    else:
        core.config_set("allow_full_access", False)
        for t in TRUST:
            core.config_set("targets.%s.default_access" % t, None)
        sys.stdout.write("full control is off: runs have write access in their folder unless the lead names another level\n")
    return 0


def cmd_inbox(args):
    rows = runs.inbox(days=args.days)
    if args.clear:
        for r in rows:
            runs.mark_seen(r["id"])
        _out(args, {"cleared": [r["id"] for r in rows]}, "marked %d result(s) as read" % len(rows))
        return 0
    lines = []
    for r in rows:
        try:
            first = next((l.strip() for l in (runs.run_dir(r["id"]) / "result.md").read_text(encoding="utf-8").splitlines() if l.strip()), "")
        except OSError:
            first = ""
        lines.append(runs.headline(r))
        lines.append("  %s" % core.clip(r.get("asks") and "asks: %s" % r["asks"] or r.get("error") or first or "(no answer)", 200))
    if lines:
        lines.append(f"read one: {brand.COMMAND} result RUN (it then leaves this list); all read: {brand.COMMAND} inbox --clear")
    lines += council.due()
    _out(args, rows, "\n".join(lines) or "(no unread results)")
    return 0


def cmd_why(args):
    data, text = view.why(runs.resolve(args.run))
    _out(args, data, text)
    return 0


def cmd_journal(args):
    rows, text = view.journal(args.tail)
    _out(args, rows, text)
    return 0


def cmd_send(args):
    args.target = None
    return cmd_run(args)


def cmd_wait(args):
    rid = runs.resolve(args.run)                                   # once: the run that is waited on is the run a stop cancels
    if getattr(args, "bound", False):
        _Bound().arm(rid)
    run = runs.wait(rid, timeout=args.timeout if args.timeout > 0 else None)
    got = runs.result(run["id"])
    none = _show(args, got)
    if got["state"] in core.TERMINAL:
        runs.mark_seen(got["id"])
    return (1 if none else 0) if got["state"] == "done" else (3 if got["state"] in ("queued", "running") else 1)


def cmd_result(args):
    got = runs.result(args.run, events=args.events)
    extra = "\n\nlast events:\n" + "\n".join(_event_line(e) for e in got.get("events") or []) if args.events else ""
    none = _show(args, got, extra)
    if got["state"] in core.TERMINAL:
        runs.mark_seen(got["id"])
    return (1 if none else 0) if got["state"] == "done" else (3 if got["state"] in ("queued", "running") else 1)


def _event_line(e):
    k = e.get("kind")
    body = e.get("text") or e.get("why") or e.get("detail") or e.get("id") or e.get("state") or ""
    if k in ("tool", "tool_result"):
        body = "%s %s" % (e.get("name") or "", e.get("detail") or "")
        if e.get("output"):
            body += " -> " + e["output"]
    if k == "usage":
        body = ", ".join("%s %s" % (a, b) for a, b in sorted(e.items()) if a not in ("t", "kind"))
    return "%s %-11s %s" % ((e.get("t") or "")[11:19], k, core.clip(" ".join(str(body).split()), 220))


def cmd_log(args):
    rid = runs.resolve(args.run)
    rd = runs.run_dir(rid)
    runs.load(rid)
    events = core.read_lines(rd / "events.jsonl", tail=args.tail)
    _out(args, events, "\n".join(_event_line(e) for e in events) or "(no events yet)")
    return 0


def cmd_runs(args):
    if args.running_only:
        rows = view.running()
        if args.session:
            session = runs.find_session(args.session)
            rows = [r for r in rows if session and r.get("session") == session["id"]]
        rows = rows[:max(0, args.limit)]
        _out(args, rows, view.running_text(rows))
        return 0
    items = [runs._reap(r) for r in runs.list_runs(limit=args.limit, session=args.session)]
    lines = ["%s  %-9s %-7s %-22s %-8s %s" % (r["id"], r["state"], r["target"], r.get("model") or "-", r.get("session") or "-",
                                             core.local(r.get("created"))) for r in items]
    _out(args, items, "\n".join(lines) or "(no runs yet)")
    return 0


def cmd_sessions(args):
    items = runs.list_sessions(limit=args.limit)
    lines = ["%s  %-7s %-22s turns %-3d %-9s %s  %s" % (s["id"], s["target"], s.get("model") or "-", len(s.get("turns") or []),
                                                       s.get("last_state") or "-", core.local(s.get("updated")), s.get("name") or "")
             for s in items]
    _out(args, items, "\n".join(lines) or "(no sessions yet)")
    return 0


def _stopped_line(run):
    return runs.headline(run) + (" | %s" % run["error"] if run["state"] not in core.TERMINAL and run.get("error") else "")


def cmd_cancel(args):
    if args.all:
        got = runs.cancel_all()
        _out(args, got, "\n".join(_stopped_line(r) for r in got) or "(nothing was running)")
        return 0 if all(r["state"] in core.TERMINAL for r in got) else 1
    if not args.run:
        raise core.BridgeError(f"usage: {brand.COMMAND} cancel RUN|SESSION, or {brand.COMMAND} cancel --all", code=2, kind="usage")
    run = runs.cancel(args.run)
    _out(args, run, runs.headline(run))
    return 0 if run["state"] in core.TERMINAL else 1


def cmd_steer(args):
    text = " ".join(args.prompt)
    if not text and not sys.stdin.isatty():
        text = sys.stdin.read()
    run = runs.steer(args.session, text, raw=args.raw)
    if run.get("stopped"):
        sys.stderr.write("stopped %s; the new instruction is the next turn\n" % ", ".join(run["stopped"]))
    return _finish_run(args, run)


# ------------------------------------------------------------------------------------------------------ watching
def cmd_ps(args):
    rows = view.running()
    _out(args, rows, view.running_text(rows))
    return 0


def cmd_show(args):
    key = (args.key or "").strip()
    if re.fullmatch(r"v-[0-9a-f]{4,32}", key) and not runs.find_session(key):
        data = review.collect(key)
        _out(args, data, review.text(data))
        return 0 if data["done"] else 3
    sess = None if runs.RUN_ID.match(key) else runs.find_session(key)
    if sess:
        data, text = view.show_session(sess)
    else:
        data, text = view.show_run(runs.resolve(key))
        runs.mark_seen(runs.resolve(key))
    _out(args, data, text)
    return 0


def cmd_watch(args):
    rid = runs.resolve(args.run)

    def write(line):
        sys.stdout.write(line + "\n")
        sys.stdout.flush()
    run = view.watch(rid, write, _event_line, timeout=args.timeout or None)
    write(runs.headline(run))
    return 0 if run["state"] == "done" else (3 if run["state"] in ("queued", "running") else 1)


def cmd_transcript(args):
    key = (args.session or "").strip()
    sess = runs.load_session(runs.load(key)["session"]) if runs.RUN_ID.match(key) else runs.find_session(key)
    if not sess:
        raise core.BridgeError(f"no session %r (see `{brand.COMMAND} sessions`)" % key, code=2, kind="usage")
    text = view.transcript(sess)
    if args.out:
        path = os.path.abspath(os.path.expanduser(args.out))
        try:
            with open(path, "x", encoding="utf-8") as f:           # "x": never through a link an agent left at that name
                f.write(text)
        except FileExistsError:
            raise core.BridgeError("%s exists: name a new file" % path, code=1, kind="refused")
        _out(args, {"file": path}, "written: %s" % path)
    else:
        _out(args, {"session": sess["id"], "text": text}, text)
    return 0


def cmd_stats(args):
    args.days = args.days or (7 if not (args.by or args.kind or args.bench) else 30)
    if not args.by and not args.kind and not args.bench:           # the short view: one line per CLI
        data, text = view.stats(args.days)
        _out(args, data, text + f"\nmore: {brand.COMMAND} stats --by model | --by kind | --kind review (who does that kind of task best)")
        return 0
    by = args.by or ("model" if args.kind else "kind-model")
    groups = book.table(args.days, by, args.kind, "bench" if args.bench else None)
    _out(args, {"days": args.days, "by": by, "kind": args.kind, "groups": groups}, book.table_text(groups, args.days, by, args.kind))
    return 0


def cmd_grade(args):
    rows = book.grade_any(args.run, args.grade, " ".join(args.note), args.kind)
    _out(args, rows[0] if len(rows) == 1 else rows, "\n".join("graded %s: %d of 5 (%s%s, %s task)" % (
        got["run"], got["grade"], got["target"], " " + got["model"] if got.get("model") else "", got.get("kind") or "other") for got in rows))
    return 0


def cmd_review(args):
    if args.list:
        rows = review.recent()
        _out(args, rows, "\n".join("%s  %s  %s  %s" % (r["id"], core.local(r["created"]), ", ".join(
            x["target"] for x in r["reviewers"] if x.get("run")), core.short(r["cwd"])) for r in rows) or "(no reviews)")
        return 0
    if args.show:
        rid = args.show
    else:
        rec = review.start(paths=args.paths, diff=args.diff, from_run=args.from_run, by=args.by, panel=args.panel, focus=args.focus,
                           rubric=args.rubric, rubric_text=args.rubric_text, cwd=args.cwd, author_family=args.author, timeout_s=args.timeout)
        rid = rec["id"]
        if args.wait is None:
            names = ", ".join("%s (%s)" % (" ".join(x for x in (s["target"], s.get("model")) if x), s["run"]) for s in rec["reviewers"] if s.get("run"))
            _out(args, rec, f"review %s started: %s\nnext: {brand.COMMAND} review --show %s --wait 540" % (rid, names, rid))
            return 0
    out = review.collect(rid, wait_s=args.wait or 0)
    _out(args, out, review.text(out))
    return 0 if out["done"] else 3


def cmd_council(args):
    if args.list:
        rows = council.recent()
        _out(args, rows, "\n".join("%s  %s  %s  round %d of %d%s  %s" % (
            r["id"], core.local(r["created"]), ", ".join(x["target"] for x in r["members"] if x.get("runs")), r["round"], r["rounds"],
            " ended" if r.get("done") else "", core.clip(core.flat(r["question"]), 70)) for r in rows) or "(no councils)")
        return 0
    if args.cancel:
        got = council.cancel(args.cancel)
        _out(args, got, "council %s stopped (%d runs cancelled)" % (got["id"], len(got["stopped"])))
        return 0
    if args.show:
        cid = args.show
    else:
        question, paths = args.question, list(args.paths)
        if args.question_file:
            try:
                with open(os.path.expanduser(args.question_file), encoding="utf-8") as f:
                    asked = f.read()
            except OSError as e:
                raise core.BridgeError("cannot read the question file %s: %s" % (args.question_file, e), code=2, kind="usage")
            if question:                                           # with -f every plain word names material
                paths.insert(0, question)
            question = asked
        rec = council.start(question, paths=paths, mode=args.mode, by=args.by, panel=args.panel, rounds=args.rounds, lens=args.lens,
                            from_run=args.from_run, cwd=args.cwd, timeout_s=args.timeout)
        cid = rec["id"]
        if args.wait is None:
            names = ", ".join("%s %s (%s)" % (m["letter"], " ".join(x for x in (m["target"], m.get("model")) if x), m["runs"][0])
                              for m in rec["members"] if m.get("runs"))
            _out(args, rec, f"council %s started, %d round%s: %s\nnext: {brand.COMMAND} council --show %s --wait 540" % (
                cid, rec["rounds"], "" if rec["rounds"] == 1 else "s", names, cid))
            return 0
    out = council.collect(cid, wait_s=args.wait or 0)
    _out(args, out, council.text(out))
    return 0 if out["done"] else 3


def cmd_bench(args):
    if args.tasks:
        _out(args, dict((k, {"kind": v[0], "measures": v[1]}) for k, v in bench.TASKS.items()),
             "\n".join("%-14s %-7s %s" % (k, v[0], v[1]) for k, v in bench.TASKS.items()))
        return 0
    names = [t for t in (args.task or "").split(",") if t.strip()] or None
    if args.void:
        got = [bench.void(r, args.why) for r in args.void]
        _out(args, got, "\n".join("verdict of %s (%s) taken back: it no longer counts in the book" % (g["run"], g["task"]) for g in got))
        return 0
    if args.show:
        bid = args.show
    elif args.plan:
        todo, skipped = bench.plan(names, args.who, args.per_kind)
        _out(args, {"runs": todo, "skipped": skipped}, "%d runs:\n%s%s" % (len(todo), "\n".join("  %-14s %s" % (
            t["task"], " ".join(x for x in (t["target"], t.get("model"), t.get("effort")) if x)) for t in todo),
            "".join("\nskipped: " + s for s in skipped)))
        return 0
    else:
        rec = bench.start(names, args.who, args.per_kind, args.timeout)
        bid = rec["id"]
        if args.wait is None:
            _out(args, rec, f"bench %s started: %d runs (the bridge starts them as the Mac allows)\nnext: {brand.COMMAND} bench --show %s --wait 540" % (
                bid, sum(1 for r in rec["rows"] if r.get("run")), bid))
            return 0
    rec = bench.collect(bid, wait_s=args.wait or 0)
    _out(args, rec, bench.text(rec))
    return 0 if rec.get("done") else 3


def cmd_profile(args):
    data, text = book.profile(args.run)
    _out(args, data, text)
    return 0


def cmd_eye(args):
    items = eye.start(args.file, " ".join(args.question), by=args.by, range_=args.range, at=args.at, pad=args.pad, step=args.step, tile=args.tile,
                      model=args.model, effort=args.effort, timeout_s=args.timeout, priority=args.priority)
    code, texts, data = 0, [], []
    for it in items:
        got = None
        if "long" in it:
            res = eye.collect_long(it, wait_s=(args.wait if args.wait else 86400) if args.wait is not None else 0)
            code = max(code, 0 if res["state"] == "done" else (3 if res["state"] == "working" else 1))
            data.append({"by": it["by"], "state": res["state"], "text": res.get("text"), "eye": it["long"]["id"], "parts": res["parts"],
                         "join": res.get("join"), "error": res.get("error")})
            texts.append(eye.long_text(it, res))
            continue
        if "run" in it:
            got = it["run"]
            if args.wait is not None:
                got = runs.wait(got["id"], timeout=args.wait if args.wait > 0 else None)
            got = runs.result(got["id"])
            if got["state"] in core.TERMINAL:
                runs.mark_seen(got["id"])
            code = max(code, 0 if got["state"] == "done" else (3 if got["state"] in ("queued", "running") else 1))
            if got["state"] == "done" and it.get("frames") and not frames_ok(it["frames"], got.get("text")):
                code = max(code, 1)
            data.append(dict(got, by=it["by"], frames=it.get("frames")))
        else:
            data.append({"by": "gpt", "state": "done", "text": it["answer"], "record": it["record"], "frames": it.get("frames")})
            if it.get("frames") and not frames_ok(it["frames"], it["answer"]):
                code = max(code, 1)
        texts.append(eye.text_of(it, got, whole=_whole(args)))
    if getattr(args, "text", False) and not getattr(args, "json", False):
        sys.stdout.write("\n\n".join((d.get("text") or "").rstrip() for d in data if (d.get("text") or "").strip()) + "\n")
        return code if all((d.get("text") or "").strip() and d.get("state") == "done" for d in data) else (code or 1)
    _out(args, data if len(data) > 1 else data[0], ("\n\n" + "-" * 78 + "\n\n").join(texts))
    return code


def cmd_image(args):
    act = args.image_cmd
    if act == "knowledge":
        if args.name:
            sys.stdout.write((know.read(args.name) if args.full else know.core_rules(args.name) or know.read(args.name)).rstrip("\n") + "\n")
        else:
            sys.stdout.write("\n".join(know.names() + ["presets (platform-presets.json)"]) + "\n")
        return 0
    if act == "lint":
        got = image.lint(" ".join(args.brief))
        lines = ["REFUSED: " + r for r in got["refuse"]] + ["warning: " + w for w in got["warn"]] or ["clean: nothing to say about this brief"]
        _out(args, got, "\n".join(lines))
        return 1 if got["refuse"] else 0
    if act == "resume":
        job = image.wait(args.job, wait_s=args.wait)
    else:
        common = dict(by=args.by, out=args.out, aspect=args.aspect, refs=args.ref, final=args.final, judge=args.judge)
        if act == "generate":
            kw = dict(common, mode="generate", n=args.n)
            text = " ".join(args.brief)
        else:
            kw = dict(common, mode="edit", edit_file=args.file, change=" ".join(args.change))
            text = None
        if args.dry_run:
            d = image.dry_run(text, **kw)
            _out(args, d, image.dry_text(d))
            return 0
        job = image.start(text, timeout_s=args.timeout, **kw)
        job = image.wait(job["dir"], wait_s=args.wait)
    _out(args, image.job_data(job), image.job_text(job))
    return image.exit_code(job)


def cmd_design(args):
    act = args.design_cmd
    if act == "presets":
        rows = [design.need_preset(args.id)] if args.id else design.find_presets(args.find)
        _out(args, rows, "\n".join([design.preset_line(p) for p in rows] + [
            "%d presets. Sizes and safe zones are as read on the dates shown (quarterly re-check advised); each row's source is in --json" % len(rows)]))
        return 0
    if act == "new":
        spec = design.starter(args.preset, plate=args.plate, logo=args.logo)
        out = os.path.abspath(os.path.expanduser(args.out or "design.json"))
        if os.path.exists(out) and not args.force:
            raise core.BridgeError("%s exists: name another file with --out, or --force to replace it" % out, code=1, kind="refused")
        with open(out, "w", encoding="utf-8") as f:
            f.write(json.dumps(spec, indent=1, ensure_ascii=False) + "\n")
        _out(args, {"spec": out, "preset": args.preset}, "wrote %s (%s)\nnext: edit the words, then `%s design lint %s` and `%s design render %s`" % (
            out, args.preset, brand.COMMAND, core.short(out), brand.COMMAND, core.short(out)))
        return 0
    if act == "fonts":
        if args.fonts_cmd == "list":
            try:
                rows = [f for f in design.catalog(os.getcwd()) if not args.find or args.find.lower() in f["family"].lower()]
                _out(args, rows, design.fonts_text(rows))
            except core.BridgeError:
                rows = [(l, p) for l, p in design.font_files(os.getcwd()) if not args.find or args.find.lower() in os.path.basename(p).lower()]
                _out(args, [{"source": l, "path": p} for l, p in rows], design.fonts_text(rows, plain=True))
            return 0
        got = design.fetch_font(args.url, args.licence, name=args.name, accept_unrecognised=args.accept_unrecognised_licence)
        _out(args, got, "saved %s (%s %s)\nlicence: %s\nsource note: %s\nuse it in a spec as \"%s:400\"" % (
            got["path"], got["family"], got["style"], got["licence"], got["source"], got["family"]))
        return 0
    if act == "lint":
        res = design.lint(args.spec, only=args.preset)
        _out(args, res, design.lint_text(res))
        return 1 if res["errors"] or (args.strict and res["warnings"]) else 0
    res = design.render(args.spec, out=args.out, only=args.preset, formats=args.format or ["png"], quality=args.quality, force=args.force)
    _out(args, res, design.render_text(res))
    return 0 if res["ok"] else 1


def cmd_check(args):
    name = args.file
    if args.file == "-":
        text, name = sys.stdin.read(), "stdin"
    else:
        try:
            with open(os.path.expanduser(args.file), encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError as e:
            raise core.BridgeError("cannot read %s: %s" % (args.file, e.strerror or e), code=2, kind="usage")
    root = args.root or os.getcwd()
    if not os.path.isdir(os.path.expanduser(root)):
        raise core.BridgeError("--root %s is not a folder" % root, code=2, kind="usage")
    res = truth.check(text, root=os.path.expanduser(root), kind=args.kind)
    _out(args, res, truth.text_of(res, name))
    return 0 if res["ok"] else 1


def frames_ok(meta, text):
    from . import frames
    return frames.coverage(meta, text)[0]


def cmd_caps(args, snapshot=None):
    v = snapshot or registry.snapshot(refresh=args.refresh, targets=_targets(args))
    _out(args, {k: {"state": e.get("state"), "caps": e.get("caps"), "features": (e.get("models") or {}).get("features")}
                for k, e in v["targets"].items()}, registry.caps_text(v))
    return 0


# ------------------------------------------------------------------------------------- shared notes, named agents
def cmd_memory(args):
    if args.action == "add":
        text = " ".join(args.rest)
        if not text and not sys.stdin.isatty():
            text = sys.stdin.read()
        n = notes.note_add(text, scope="global" if args.all_projects else "project", cwd=args.cwd, target=args.only_for)
        _out(args, n, "note %s saved (%s): every new %s session%s is given it" % (
            n["id"], n["scope"], n.get("for") or "agent", " in %s" % core.short(n["project"]) if n.get("project") else ""))
    elif args.action == "proposed":
        items = notes.proposed()
        _out(args, items, notes.proposed_text(items))
    elif args.action in ("accept", "drop"):
        if not args.rest:
            raise core.BridgeError(f"usage: {brand.COMMAND} memory %s ID [ID ...]%s" % (args.action, "" if args.action == "accept" else " | all"), code=2, kind="usage")
        got = notes.proposal_settle(list(args.rest), args.action == "accept", scope="global" if args.all_projects else "project", target=args.only_for)
        _out(args, got, "\n".join("note %s saved (%s): %s" % (g["id"], g["scope"], core.clip(g["text"], 120)) if g.get("id")
                                  else "dropped %s" % g["dropped"] for g in got))
    elif args.action == "rm":
        if len(args.rest) != 1:
            raise core.BridgeError(f"usage: {brand.COMMAND} memory rm NOTE_ID", code=2, kind="usage")
        _out(args, notes.note_remove(args.rest[0]), "removed %s" % args.rest[0])
    else:
        find = " ".join(args.rest) or args.find
        words = [w for w in (find or "").lower().split() if w]
        items = ([n for n in notes.all_notes() if all(w in n.get("text", "").lower() for w in words)] if args.all_projects
                 else notes.notes_for(os.path.abspath(os.path.expanduser(args.cwd or os.getcwd())), find=find))
        lines = ["%s  %-7s %s  %s%s%s" % (n["id"], n["scope"], core.local(n.get("created")), core.clip(" ".join(n["text"].split()), 150),
                                         "  (only for %s)" % n["for"] if n.get("for") else "",
                                         "  [%s]" % core.short(n["project"]) if n.get("project") else "") for n in items]
        open_ = len(notes.proposed())
        if open_ and not find:
            lines.append(f"%d notes proposed by agents wait for your word: {brand.COMMAND} memory proposed" % open_)
        _out(args, items, "\n".join(lines) or ("(no note holds %s)" % find if find else
                                               f"(no shared notes for this folder; `{brand.COMMAND} memory list --all` shows every one)"))
    return 0


def cmd_agent(args):
    if args.action == "add":
        if len(args.rest) != 1 or not args.target:
            raise core.BridgeError(f"usage: {brand.COMMAND} agent add NAME --target CLI [-m MODEL] [-e EFFORT] [--access A] [--role TEXT]", code=2, kind="usage")
        role = args.role
        if args.role_file:
            try:
                with open(os.path.expanduser(args.role_file), encoding="utf-8") as f:
                    role = f.read()
            except OSError as e:
                raise core.BridgeError("cannot read the role file: %s" % e, code=2, kind="usage")
        a = notes.agent_add(args.rest[0], args.target, model=args.model, effort=args.effort, access=args.access, role=role)
        _out(args, a, f"%s\nuse it: {brand.COMMAND} run @%s \"task\" (as a Claude subagent after the next ./setup.sh)" % (notes.agent_line(a), a["name"]))
    elif args.action == "rm":
        if len(args.rest) != 1:
            raise core.BridgeError(f"usage: {brand.COMMAND} agent rm NAME", code=2, kind="usage")
        _out(args, notes.agent_remove(args.rest[0]), "removed @%s" % args.rest[0].lstrip("@"))
    else:
        items = [dict(v, name=k) for k, v in sorted(notes.agents().items())]
        _out(args, items, "\n".join(notes.agent_line(a) for a in items) or f"(no named agents yet: `{brand.COMMAND} agent add NAME --target CLI ...`)")
    return 0


def cmd_prune(args):
    if args.yes and (core.depth() > 0 or not (sys.stdin.isatty() and sys.stdout.isatty())):
        raise core.BridgeError(f"removing records is done by the user, from a terminal: run `{brand.COMMAND} prune --older-than %d --yes` yourself" % args.older_than,
                               code=1, kind="refused")
    got = runs.prune(args.older_than, apply=args.yes)
    text = "%s %d ended runs older than %d days and %d sessions with no run left, %.1f MB in %s" % (
        "removed" if got["removed"] else "would remove", len(got["runs"]), args.older_than, len(got["sessions"]), got["bytes"] / 1e6,
        core.short(core.home()))
    if not got["removed"] and got["runs"]:
        text += f"\n%s\nremove them: {brand.COMMAND} prune --older-than %d --yes (from a terminal)" % (" ".join(got["runs"][:40]), args.older_than)
    _out(args, got, text)
    return 0


# ------------------------------------------------------------------------------------------------------- upkeep
def _studio_line(v):
    """The optional image, design and check features: Pillow, and which CLIs can make a picture now."""
    pil = design.pillow_status()
    if pil["present"]:
        left = "Pillow %s (webp %s, raqm %s)" % (pil["version"], "yes" if pil["webp"] else "no", "yes" if pil["raqm"] else "no: Bengali, Arabic and other joined scripts are refused")
    else:
        left = "Pillow not installed (only `design lint`, `design render` and `design fonts fetch` need it): %s" % design.INSTALL
    makers = []
    for n in ("codex", "agy"):
        e = v["targets"].get(n) or {}
        if not e.get("ready"):
            continue
        feat = ((e.get("models") or {}).get("features") or {}).get("image_generation")
        makers.append(n if feat is None or feat.get("on") else "%s (its image_generation feature is off)" % n)
    right = "image tools ready: %s" % (", ".join(makers) if makers else "none (`%s image` needs codex or agy ready)" % brand.COMMAND)
    return "%s; %s; `%s check` needs nothing" % (left, right, brand.COMMAND)


def cmd_doctor(args, snapshot=None):
    rows, bad = [], 0
    rows.append(("python", "%d.%d.%d" % sys.version_info[:3], sys.version_info >= (3, 9)))
    rows.append(("bridge home", core.short(core.home()), os.access(str(core.home()), os.W_OK)))
    v = snapshot or registry.snapshot(refresh=True)
    for n, e in v["targets"].items():
        val = "%s (%s)" % (e.get("state"), (e.get("probe") or {}).get("path") or "no binary")
        if e.get("state") == "missing" and hosts.install_hint(n):
            val += ": to get it, %s" % hosts.install_hint(n)
        elif e.get("state") == "signed-out" and e.get("gone"):
            val = "not served for this account (%s): signing in again does not help; %s" % (
                (e.get("probe") or {}).get("path") or "no binary", hosts.gone_hint(n))
        elif e.get("state") == "signed-out" and hosts.signin_hint(n):
            val += ": to sign in, %s" % hosts.signin_hint(n)
        rows.append((n, val, e.get("state") != "unread"))
    have_ff = shutil.which("ffmpeg") and shutil.which("ffprobe")
    rows.append(("ffmpeg", "found (%s)" % core.short(shutil.which("ffmpeg")) if have_ff
                 else "not found: only the media features need ffmpeg and ffprobe; %s" % hosts.FFMPEG, True))
    launcher = core.which([brand.COMMAND])
    rows.append((f"{brand.COMMAND} on PATH", core.short(launcher) if launcher else f"not on the PATH yet: run `{brand.COMMAND} setup`", bool(launcher)))
    ready = [n for n, e in v["targets"].items() if e.get("ready")]
    rows.append(("ready targets", ", ".join(ready) or "none: get and sign in to at least one of the CLIs above", bool(ready)))
    rows.append(("studio", _studio_line(v), True))                  # optional: never a failure
    made = core.home() / "claude-plugin" / brand.PLUGIN / ".claude-plugin" / "plugin.json"
    try:
        have = json.loads(made.read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError):
        have = None
    if have is None:
        rows.append(("claude plugin", f"not installed from this bridge home: run `{brand.COMMAND} connect claude` ({brand.COMMAND} itself works without it; Claude Code: {hosts.install_hint('claude')})", True))
    else:                                                          # a plugin older than the code tells Claude about commands that changed
        rows.append(("claude plugin", "made by %s%s" % (have, "" if have == core.VERSION else ", this code is %s: run setup.sh again" % core.VERSION),
                     have == core.VERSION))
    cfg = core.config()
    full = [t for t in TRUST if (cfg["targets"].get(t) or {}).get("default_access") == "full" and (cfg["targets"].get(t) or {}).get("enabled", True)]
    m = core.machine(cfg, fresh=True)
    rows.append(("machine", registry.machine_line(m)[len("machine: "):] + "; runs work at nice %s" % (cfg.get("nice") or 0), True))
    rows.append(("full control", "on: %s run without sandbox or approval by default" % ", ".join(full) if cfg.get("allow_full_access") and full
                 else f"off: runs have %s access unless the lead names another (`{brand.COMMAND} trust on`, in your own terminal)" % (cfg.get("default_access") or "write"), True))
    lines = []
    for name, val, ok in rows:
        bad += 0 if ok else 1
        lines.append("%-4s %-14s %s" % ("ok" if ok else "FIX", name, val))
    _out(args, {"rows": [{"name": a, "value": b, "ok": c} for a, b, c in rows], "ok": bad == 0}, "\n".join(lines))
    return 0 if bad == 0 else 1


def cmd_config(args):
    if args.action == "path":
        _out(args, {"path": str(core.config_path())}, str(core.config_path()))
    elif args.action == "set":
        if len(args.rest) != 2:
            raise core.BridgeError(f"usage: {brand.COMMAND} config set KEY VALUE (a dotted key, the value as JSON or plain text)", code=2, kind="usage")
        # The settings are the policy that holds agents back, so an agent must not be the one to change them: a bridged
        # agent never can, and anyone else needs a real terminal (an agent's shell tool has none). A guard rail for honest
        # agents, not a lock: the file is the user's and stays editable by them.
        if core.depth() > 0 or not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise core.BridgeError(f"the bridge settings are changed by the user, in a terminal of their own: `{brand.COMMAND} config set` does not run "
                                   "from an agent's shell or inside a bridge run", code=1, kind="refused")
        try:
            value = json.loads(args.rest[1])
        except ValueError:
            value = args.rest[1]
        core.config_set(args.rest[0], value)
        _out(args, core.config(), "%s = %s (saved in %s)" % (args.rest[0], json.dumps(value), core.short(core.config_path())))
    else:
        _out(args, core.config(), json.dumps(core.config(), indent=1, sort_keys=True))
    return 0


def cmd_hook(args):
    """SessionStart hook for Claude Code: a few lines of live status into the session's context. It answers from the
    cache at once and refreshes in the background, so it never slows a session's start, and it always exits 0."""
    try:
        data = registry.load()
        a = registry.age(data)
        if a is None or a > int((core.config().get("ttl") or {}).get("refresh_s") or 600):
            log = open(os.devnull, "wb")
            subprocess.Popen([sys.executable, "-I", core.entry_path(), "status", "--background"],
                             cwd=str(core.home()), env=dict(os.environ), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                             start_new_session=True)
        v = registry.view(data)
        body = registry.compact(v, models=5)
        head = (f"{brand.NAME}: other AI CLIs on this machine run as your subagents (skill `{brand.SKILL}`; `{brand.COMMAND} status` for the live "
                f"state, `{brand.COMMAND} run TARGET ...` to give work)")
        busy = view.running(settle=False)
        if busy:
            body += "\nworking now (%d): %s" % (len(busy), "; ".join("%s %s %s" % (r["id"], r["target"], r["state"]) for r in busy[:6]))
        named = sorted(notes.agents())
        if named:
            body += "\nnamed agents: %s" % ", ".join("@" + n for n in named[:12])
        try:
            first = router.digest(v)
            if first:
                body += f"\n%s (`{brand.COMMAND} pick --kind KIND` says why; `{brand.COMMAND} run auto --kind KIND ...` uses it)" % first
        except Exception as e:                                   # the digest is a convenience: the status lines stand without it
            core.journal("digest", error=core.clip("%s: %s" % (type(e).__name__, e), 200))
        cfg = core.config()
        full = [t for t in TRUST if (cfg["targets"].get(t) or {}).get("default_access") == "full" and (cfg["targets"].get(t) or {}).get("enabled", True)]
        m = core.machine(cfg)
        if m["busy"]:
            body += "\n" + registry.machine_line(m)
        if cfg.get("allow_full_access") and full:
            body += "\nfull control is on (the user's switch): %s run without sandbox or approval unless you give less with access" % ", ".join(full)
        waiting = len(notes.proposed())
        if waiting:
            body += f"\nnotes proposed by agents, waiting for your word: %d (`{brand.COMMAND} memory proposed`, then accept or drop)" % waiting
        unread = runs.inbox(settle=False)
        if unread:
            body += f"\nresults nobody has read yet (%d): %s (`{brand.COMMAND} inbox`)" % (
                len(unread), "; ".join("%s %s %s" % (r["id"], r["target"], r["state"]) for r in unread[:6]))
        waiting = council.due(6)
        if waiting:
            body += "\n" + "\n".join(waiting)
        if a is None:
            body = f"first reading in progress: run `{brand.COMMAND} status --refresh`" + body[len(registry.compact(v, models=5)):]
        elif a > 900:
            head += " [read %s ago, refreshing]" % core.span(a)
        sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": head + "\n" + body}}) + "\n")
    except Exception as e:                                       # a status hook never fails or delays a session's start
        sys.stderr.write("%s hook: %s: %s\n" % (brand.PACKAGE, type(e).__name__, e))
    return 0


def cmd_mcp(args):
    from . import mcp_server
    return mcp_server.serve()


def cmd_integrate(args):
    from . import integrate
    got = integrate.build(args.out, launcher=args.launcher, with_mcp=not args.no_mcp, with_hook=not args.no_hook)
    _out(args, got, "plugin written: %s\nmarketplace: %s" % (got["plugin"], got["marketplace"]))
    return 0


def _no_agent(what):
    if core.depth() > 0:
        raise core.BridgeError(f"{what} changes the user's own CLIs and their settings: it does not run from an agent's shell or inside a bridge run",
                               code=1, kind="refused")


def cmd_setup(args):
    from . import connect, guide
    only = [connect.resolve_host(h) for h in args.hosts.split(",") if h.strip()] if args.hosts else None
    if not args.dry_run:
        _no_agent(f"`{brand.COMMAND} setup`")
    return guide.run(only=only, yes=args.yes, dry=args.dry_run)


def cmd_connect(args):
    from . import connect
    if not args.dry_run:
        _no_agent(f"`{brand.COMMAND} connect`")
    ctx = connect.Ctx(dry=args.dry_run)
    names = list(connect.HOST_ORDER) if args.host == "all" else [connect.resolve_host(args.host)]
    opts = {"no_mcp": args.no_mcp, "no_hook": args.no_hook}
    with connect.no_trace(args.dry_run):
        results = [connect.connect_host(name, ctx, remove=args.remove, opts=opts) for name in names]
    ctx.say()
    bad = [r for r in results if r["status"] == "failed" or (r["status"] == "missing" and args.host != "all")]
    return 1 if bad else 0


def cmd_version(args):
    _out(args, {"version": core.VERSION}, "%s %s" % (brand.PACKAGE, core.VERSION))
    return 0


# -------------------------------------------------------------------------------------------------------- parser
def _run_flags(p, session):
    p.add_argument("prompt", nargs="*", help="the task (or use --prompt-file, or pipe it in)")
    p.add_argument("--prompt-file", "-f", help="read the task from this file (- for stdin)")
    p.add_argument("--model", "-m", help=f"a model id from `{brand.COMMAND} models`")
    p.add_argument("--effort", "-e", help="reasoning effort, when the CLI has one")
    p.add_argument("--access", choices=core.ACCESS, help="read (no edits), write (edits in the working folder) or full")
    p.add_argument("--cwd", "-C", help="the working folder of the agent (default: this folder)")
    if not session:
        p.add_argument("--session", "-s", help="continue this bridge session (id or name) instead of starting one")
    p.add_argument("--name", "-n", help=f"a name for a new session, usable in `{brand.COMMAND} send NAME`")
    p.add_argument("--file", action="append", default=[], help="a context file the agent is told to read first (repeatable)")
    p.add_argument("--add-dir", action="append", default=[], help="an extra folder the agent may use (repeatable)")
    p.add_argument("--attach", "-a", action="append", default=[], metavar="FILE",
                   help=f"a file for the agent: an image, video, audio or document (repeatable; `{brand.COMMAND} caps` says who reads what)")
    p.add_argument("--image", action="append", default=[], help="the same as --attach, kept for images")
    p.add_argument("--schema", help="a JSON Schema file the final answer must follow (codex, agy, claude)")
    p.add_argument("--check", metavar="COMMAND", help="your own check of the work, run in the agent's folder when it says it is done; "
                                                      "a failing check goes back to the agent with its output")
    p.add_argument("--expect", action="append", default=[], metavar="FILE", help="a file this task must write (repeatable)")
    p.add_argument("--fix-rounds", type=int, help="turns the agent gets to repair work that fails --check, --expect or --schema (default 1)")
    p.add_argument("--retries", type=int, help="further tries after a lost connection or a stall (default 2)")
    p.add_argument("--idle", type=int, metavar="SECONDS", help="stop and retry when the CLI gives no step for this long (default 1200, 0 never)")
    p.add_argument("--on-limit", choices=("stop", "wait"), help="at a usage limit: stop and say when it resets (default), or wait for the reset and go on")
    p.add_argument("--fallback", metavar="TARGET[:MODEL]", help="where the task goes, with what was done so far, when this CLI hits "
                                                                "its limit, is signed out or stays unreachable")
    p.add_argument("--needs", help="with target auto: what the task needs, comma separated (image, video, audio, make-image)")
    p.add_argument("--kind", "-k", choices=book.KINDS, metavar="KIND",
                   help="what kind of task this is, for the book and for target auto: " + book.KIND_HELP + " (not named: guessed from the task)")
    p.add_argument("--priority", choices=tuple(core.PRIORITY), help="its place among runs that wait for a free slot (default normal)")
    p.add_argument("--peer", nargs="?", const="auto", metavar="TARGET[:MODEL[:EFFORT]]",
                   help="when the work is done, a model of another family reads it and the author answers its findings once "
                        "(auto, the default, lets the bridge pick the reader)")
    p.add_argument("--consult", type=int, nargs="?", const=1, metavar="N",
                   help="the agent may ask a model of another family for an opinion up to N times (an `ASK-PEER:` line; default 1 when given, at most 5)")
    p.add_argument("--consult-by", metavar="TARGET[:MODEL[:EFFORT]]", help="who answers those questions (default: the bridge picks another family)")
    p.add_argument("--eye", type=int, metavar="N",
                   help="how often an agent that cannot watch or hear may have a video or an audio file watched for it (an `ASK-EYE:` line; "
                        "at most 5; default: 2 where the task names media, 0 turns it off)")
    p.add_argument("--grant", action="append", default=[], metavar="PERMISSION",
                   help="a permission the lead gives this session beyond its access level: codex takes network (its write "
                        "sandbox has none). Antigravity and Claude take none")
    p.add_argument("--timeout", type=int, help="the time limit of one try in seconds (default 3600)")
    p.add_argument("--wait", "-w", type=int, nargs="?", const=0, default=None,
                   help=f"wait for the answer; with a number, at most that many seconds (then exit 3 and `{brand.COMMAND} wait` continues)")
    p.add_argument("--bound", action="store_true", help="with --wait: stopping this waiting command (a signal, a relay agent the lead "
                                                        "stops) stops the run too; a wait that only runs out does not")
    p.add_argument("--from", dest="handoff", action="append", default=[], metavar="RUN",
                   help="give this agent the answer of an earlier run or session as context (repeatable, any CLI)")
    p.add_argument("--no-memory", action="store_true", help="do not put the lead's shared notes above the task")
    p.add_argument("--raw", action="store_true", help="send the task as it is, without the final-report line")
    p.add_argument("--force", action="store_true", help="try even when the registry says the target is limited or signed out")
    p.add_argument("--events", type=int, default=0, help="with --json: include the last N events")
    p.add_argument("--json", action="store_true")
    _answer_flags(p)


def parser():
    ap = argparse.ArgumentParser(prog=brand.COMMAND, description=f"{brand.NAME}: give work to the other AI CLIs on this machine and read their state.")
    ap.add_argument("--version", action="version", version=brand.PACKAGE + " " + core.VERSION)
    sp = ap.add_subparsers(dest="cmd")

    p = sp.add_parser("status", help="every target: ready, limited or signed out, limits, models, what it can do")
    p.add_argument("target", nargs="?")
    p.add_argument("--refresh", action="store_true", help="read every CLI again now")
    p.add_argument("--compact", action="store_true", help="one line per target")
    p.add_argument("--detail", choices=("caps", "models", "compact", "full"), nargs="?", const="full")
    p.add_argument("--quiet", action="store_true", help="refresh and print nothing")
    p.add_argument("--background", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_status)

    p = sp.add_parser("models", help="the models of each target with their effort levels")
    p.add_argument("target", nargs="?")
    p.add_argument("--all", action="store_true", help="hidden and denied models too")
    p.add_argument("--refresh", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_models)

    p = sp.add_parser("usage", help="the usage limits of each target, read now")
    p.add_argument("target", nargs="?")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_usage)

    p = sp.add_parser("pick", help="who should get a task: the best ready CLI and model for its kind, with the numbers behind the choice")
    p.add_argument("--kind", "-k", choices=book.KINDS, metavar="KIND", help="what kind of task: " + book.KIND_HELP)
    p.add_argument("--needs", help="comma separated: image, video, audio (to read), make-image")
    p.add_argument("--access", choices=core.ACCESS, help="the access the task will run with (a CLI without that level is passed over)")
    p.add_argument("--not-family", metavar="FAMILY", help="leave these model families out, comma separated (claude, gpt, gemini): "
                                                          "a review should not come from the author's own house")
    p.add_argument("--prefer", choices=("strong", "fast"), help="fast: among near-equal choices the quicker one first")
    p.add_argument("--model", "-m", help="a model you want to use: every candidate is judged with it (its usage group, its record)")
    p.add_argument("--want", type=int, default=1, help="how many agents the task will go to (different families first)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_pick)

    p = sp.add_parser("ask", help="for scripts: one read-only question to a target (or auto), one JSON object on stdout")
    p.add_argument("target")
    p.add_argument("prompt", nargs="*", help="the question (or use --prompt-file, or pipe it in)")
    p.add_argument("--prompt-file", "-f", help="read the question from this file (- for stdin)")
    p.add_argument("--model", "-m")
    p.add_argument("--effort", "-e")
    p.add_argument("--cwd", "-C", help="the folder the agent reads in (default: an empty folder, so it reads nothing but the question)")
    p.add_argument("--add-dir", action="append", default=[])
    p.add_argument("--attach", "-a", action="append", default=[], metavar="FILE", help="an image, video, audio file or document to read")
    p.add_argument("--schema", help="a JSON Schema file the answer must follow; the parsed object is returned as data")
    p.add_argument("--want-json", action="store_true", help="the answer must hold a JSON object (no schema file); it is returned as data")
    p.add_argument("--kind", "-k", choices=book.KINDS, help="what kind of task this is (the book, and the pick with target auto)")
    p.add_argument("--needs", help="with target auto: image, video, audio (comma separated)")
    p.add_argument("--fallback", metavar="TARGET[:MODEL]", help="where the question goes when this CLI is at its limit or signed out")
    p.add_argument("--priority", choices=("high", "normal", "low"))
    p.add_argument("--timeout", type=int, default=600, help="seconds the agent may take (default 600)")
    p.add_argument("--queue-timeout", type=int, default=600, help="seconds to wait for the initial slot, separate from --timeout")
    p.add_argument("--retries", type=int, default=1)
    p.add_argument("--fix-rounds", type=int, default=1)
    p.set_defaults(fn=cmd_ask, json=True)

    p = sp.add_parser("run", help="give a task to a target (codex, agy, gemini, claude, auto, or a named agent as @NAME)")
    p.add_argument("target")
    _run_flags(p, session=False)
    p.set_defaults(fn=cmd_run)

    p = sp.add_parser("send", help="a follow-up turn in an existing session (same CLI conversation, same context)")
    p.add_argument("session")
    _run_flags(p, session=True)
    p.set_defaults(fn=cmd_send)

    p = sp.add_parser("relay", help="what a relay agent runs: a prompt with option lines at its top, read here and never by a shell")
    p.add_argument("target")
    p.add_argument("prompt", nargs="*")
    p.add_argument("--prompt-file", "-f")
    p.add_argument("--session", help="continue this session (a `session:` line in the prompt wins)")
    p.add_argument("--wait", "-w", type=int, nargs="?", const=0, default=None)
    p.add_argument("--bound", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_relay)

    p = sp.add_parser("wait", help="wait for a run and print its answer")
    p.add_argument("run")
    p.add_argument("--timeout", type=int, default=0, help="seconds (0: until it ends)")
    p.add_argument("--bound", action="store_true", help="stopping this waiting command stops the run too")
    p.add_argument("--json", action="store_true")
    _answer_flags(p)
    p.set_defaults(fn=cmd_wait)

    p = sp.add_parser("result", help="a run's record and answer (whole into a pipe or a file; --text: the answer alone)")
    p.add_argument("run")
    p.add_argument("--events", type=int, default=0)
    p.add_argument("--json", action="store_true")
    _answer_flags(p)
    p.set_defaults(fn=cmd_result)

    p = sp.add_parser("log", help="what the agent did, step by step")
    p.add_argument("run")
    p.add_argument("--tail", type=int, default=40)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_log)

    p = sp.add_parser("resume", help="go on with work that stopped early (limit, network, stall, timeout, crash, cancel): same conversation")
    p.add_argument("key", help="a run id, a session id or a session name")
    p.add_argument("prompt", nargs="*", help="words to add for the agent (optional)")
    p.add_argument("--grant", action="append", default=[], metavar="PERMISSION", help=f"a permission the lead gives the session (see `{brand.COMMAND} run --help`)")
    p.add_argument("--access", choices=core.ACCESS, help="go on with another access level")
    p.add_argument("--wait", "-w", type=int, nargs="?", const=0, default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_resume)

    p = sp.add_parser("inbox", help="results of ended runs that nobody has read yet")
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--clear", action="store_true", help="mark them all as read")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_inbox)

    p = sp.add_parser("why", help="why a run ended the way it did: cause, tries, the CLI's last error lines, what to do next")
    p.add_argument("run")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_why)

    p = sp.add_parser("journal", help="the bridge's own journal: starts, tries, ends and fallbacks of runs")
    p.add_argument("--tail", type=int, default=30)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_journal)

    p = sp.add_parser("runs", aliases=["list"], help="recent runs")
    p.add_argument("--running-only", action="store_true", help="waiting or working now (like ps)")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--session")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_runs)

    p = sp.add_parser("sessions", help="recent sessions")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_sessions)

    p = sp.add_parser("cancel", help="stop a run the bridge started (a run id, a session, or --all)")
    p.add_argument("run", nargs="?")
    p.add_argument("--all", action="store_true", help="stop every run that is waiting or working")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_cancel)

    p = sp.add_parser("steer", help="turn a session while it works: stop its current turn and give a new instruction in the same talk")
    p.add_argument("session")
    p.add_argument("prompt", nargs="*")
    p.add_argument("--wait", "-w", type=int, nargs="?", const=0, default=None)
    p.add_argument("--raw", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_steer)

    p = sp.add_parser("eye", help="have a video or an audio file watched or heard: by Gemini (the file itself), by GPT (frames as pictures; "
                                  "sound through the gateway), frame by frame where every frame counts",
                      epilog=f"{brand.COMMAND} eye clip.mp4 \"what happens, shot by shot?\" --wait | {brand.COMMAND} eye clip.mp4 \"when does the logo flash?\" --range 3.2-3.6 "
                             f"--wait | {brand.COMMAND} eye clip.mp4 \"is the cut clean?\" --at 1:04.5 --by agy --by codex --wait | {brand.COMMAND} eye talk.mp3 \"transcribe it\" --wait")
    p.add_argument("file", help="the video or audio file")
    p.add_argument("question", nargs="+", help="what to look or listen for")
    p.add_argument("--by", action="append", metavar="WHO", help="agy (default: watches and hears the file itself) or codex (GPT: a video's frames "
                                                               "as pictures; the sound too where a gateway is set). Repeat for a second reader")
    p.add_argument("--range", metavar="FROM-TO", help="frame by frame between two times (seconds or M:SS): every frame, each with its own time")
    p.add_argument("--at", metavar="T", help="frame by frame around one moment (see --pad)")
    p.add_argument("--pad", type=float, help="seconds on each side of --at (default 0.25)")
    p.add_argument("--step", type=float, help="one frame every this many seconds instead of every frame (a long stretch, or the whole file)")
    p.add_argument("--tile", type=int, choices=(1, 4, 9), help="frames on one picture: 9 to find the frames (default), 1 to read what is in them")
    p.add_argument("--model", "-m")
    p.add_argument("--effort", "-e")
    p.add_argument("--timeout", type=int, help="the time limit of each reader in seconds")
    p.add_argument("--priority", choices=("high", "normal", "low"))
    p.add_argument("--wait", "-w", type=int, nargs="?", const=0, default=None, help="wait for the answer, at most this many seconds")
    p.add_argument("--json", action="store_true")
    _answer_flags(p)
    p.set_defaults(fn=cmd_eye)

    p = sp.add_parser("image", help="make or edit a picture with the image tool of Codex or Antigravity, verified and judged",
                      epilog=f"{brand.COMMAND} image generate \"a red apple on a wooden table, window light\" --dry-run | {brand.COMMAND} image generate "
                             f"\"BRIEF\" --by agy --aspect 4:5 --n 2 | {brand.COMMAND} image edit pic.png \"make the cup blue\" | "
                             f"{brand.COMMAND} image lint \"BRIEF\" | {brand.COMMAND} image knowledge image-craft")
    isp = p.add_subparsers(dest="image_cmd")
    for name, what in (("generate", "make one or more pictures from a brief"), ("edit", "change one thing in a picture")):
        q = isp.add_parser(name, help=what)
        if name == "generate":
            q.add_argument("brief", nargs="+", help="what the picture shows, as a camera would record it")
            q.add_argument("--n", type=int, default=1, help="how many takes, 1 to 4 (more than one turns the judge on)")
        else:
            q.add_argument("file", help="the picture to edit (kept as NAME-raw.* in the job folder)")
            q.add_argument("change", nargs="+", help="the one change to make")
        q.add_argument("--by", choices=("auto", "codex", "agy"), default="auto", help="the CLI whose image tool draws (auto: the router's first ready one)")
        q.add_argument("--out", metavar="DIR", help="the job folder (default ./polycrew-images/<time>-<name>/)")
        q.add_argument("--aspect", metavar="W:H", help="for example 4:5, 16:9, 1:1 (the tools take it as words and cannot set a size)")
        q.add_argument("--ref", action="append", default=[], metavar="FILE[=ROLE]", help="a reference picture, up to 4 (repeatable)")
        q.add_argument("--final", action="store_true", help="a picture that will be used: the judge is on")
        q.add_argument("--judge", action=argparse.BooleanOptionalAction, default=None,
                       help="a model of another family looks at the picture against the brief (default: off for one draft, on for edit, --n above 1 and --final)")
        q.add_argument("--dry-run", action="store_true", help="print the prompt and the plan; start nothing and probe no CLI")
        q.add_argument("--timeout", type=int, help="the time limit of one try in seconds")
        q.add_argument("--wait", "-w", type=int, default=1800, help="seconds to wait for the picture (default 1800; 0 starts it and returns: `resume` goes on)")
        q.add_argument("--json", action="store_true")
        q.set_defaults(fn=cmd_image)
    q = isp.add_parser("resume", help="go on with a job that was still working when a wait ended (nothing is started twice)")
    q.add_argument("job", help="the job folder")
    q.add_argument("--wait", "-w", type=int, default=1800)
    q.add_argument("--json", action="store_true")
    q.set_defaults(fn=cmd_image)
    q = isp.add_parser("lint", help="what a brief says about itself, by code alone: no model, no CLI")
    q.add_argument("brief", nargs="+")
    q.add_argument("--json", action="store_true")
    q.set_defaults(fn=cmd_image)
    q = isp.add_parser("knowledge", help="the knowledge pack: its files, or one file's Core rules (the slice that goes into a prompt)")
    q.add_argument("name", nargs="?")
    q.add_argument("--full", action="store_true", help="the whole file, not only its Core rules")
    q.set_defaults(fn=cmd_image)
    p.set_defaults(fn=lambda a: (p.print_help(), 2)[1])

    p = sp.add_parser("design", help="logos, banners and social cards as layers of data: typeset from real fonts, rendered with Pillow, linted "
                                     "(contrast, safe zone, overflow, small text); needs the studio extra except for new and fonts list",
                      epilog=f"{brand.COMMAND} design new --preset og-image --out card.json | {brand.COMMAND} design lint card.json | "
                             f"{brand.COMMAND} design render card.json --preset og-image --preset ig-portrait --format png --format jpg | "
                             f"{brand.COMMAND} design presets --find youtube | {brand.COMMAND} design fonts list")
    dsp = p.add_subparsers(dest="design_cmd")
    q = dsp.add_parser("new", help="write a starter spec for a platform preset")
    q.add_argument("--preset", required=True, metavar="ID", help=f"a preset id (`{brand.COMMAND} design presets`)")
    q.add_argument("--out", metavar="FILE", help="the spec file to write (default design.json)")
    q.add_argument("--plate", metavar="FILE", help="a text-free picture to lay under the words (for example one made by `%s image`)" % brand.COMMAND)
    q.add_argument("--logo", metavar="FILE", help="a logo picture to place inside the safe zone")
    q.add_argument("--force", action="store_true", help="replace an existing file")
    q.add_argument("--json", action="store_true")
    q.set_defaults(fn=cmd_design)
    q = dsp.add_parser("render", help="render a spec to PNG (and JPEG or WebP) for each preset it exports")
    q.add_argument("spec", help="the design spec (JSON)")
    q.add_argument("--out", metavar="PATH", help="one image file, or a folder (default ./polycrew-design/<spec name>/)")
    q.add_argument("--preset", action="append", metavar="ID", help="render for this preset instead of the spec's exports (repeatable)")
    q.add_argument("--format", action="append", choices=("png", "jpg", "jpeg", "webp"), help="a file format (repeatable; default png)")
    q.add_argument("--quality", type=int, default=90, help="JPEG and WebP quality (default 90)")
    q.add_argument("--force", action="store_true", help="render a target even when the lint finds errors")
    q.add_argument("--json", action="store_true")
    q.set_defaults(fn=cmd_design)
    q = dsp.add_parser("lint", help="check a spec: overflow, safe zone, contrast on the pixels behind the text, small text, fonts, logo space; writes no file")
    q.add_argument("spec")
    q.add_argument("--preset", action="append", metavar="ID", help="check for this preset instead of the spec's exports (repeatable)")
    q.add_argument("--strict", action="store_true", help="warnings fail too (exit 1)")
    q.add_argument("--json", action="store_true")
    q.set_defaults(fn=cmd_design)
    q = dsp.add_parser("presets", help="the platform presets: size, safe zone, source and the date it was read")
    q.add_argument("--find", metavar="WORDS", help="words in the id, platform or use")
    q.add_argument("--id", metavar="ID")
    q.add_argument("--json", action="store_true")
    q.set_defaults(fn=cmd_design)
    q = dsp.add_parser("fonts", help="list the usable fonts, or save an open-licence font")
    fsp = q.add_subparsers(dest="fonts_cmd")
    r = fsp.add_parser("list", help="the fonts a spec can use: its fonts/ folder, the fetched ones, the system's")
    r.add_argument("--find", metavar="NAME")
    r.add_argument("--json", action="store_true")
    r.set_defaults(fn=cmd_design, design_cmd="fonts")
    r = fsp.add_parser("fetch", help="download a .ttf or .otf font and its licence text into %s's fonts folder (https only)" % brand.NAME)
    r.add_argument("url", help="the font file (.ttf or .otf)")
    r.add_argument("--licence", "--license", required=True, metavar="URL", help="the licence text, saved beside the font")
    r.add_argument("--name", metavar="FAMILY", help="the folder name (default: the family in the file)")
    r.add_argument("--accept-unrecognised-licence", action="store_true", help="keep a font whose licence text is not a known open licence (you have read it)")
    r.add_argument("--json", action="store_true")
    r.set_defaults(fn=cmd_design, design_cmd="fonts")
    q.set_defaults(fn=lambda a: (q.print_help(), 2)[1])
    p.set_defaults(fn=lambda a: (p.print_help(), 2)[1])

    p = sp.add_parser("check", help="read a report or an answer and flag claims with no evidence beside them (tests pass, done, pushed, "
                                    "paths, numbers and quotes of cited files); exit 0 clean, 1 with findings",
                      epilog=f"{brand.COMMAND} check REPORT.md --root . | cat answer.txt | {brand.COMMAND} check - --json | {brand.COMMAND} check REPORT.md --kind delivery")
    p.add_argument("file", help="the text to read, or - for standard input")
    p.add_argument("--root", metavar="DIR", help="the folder relative paths are read from (default: the current folder)")
    p.add_argument("--kind", choices=("answer", "report", "delivery"), default="answer",
                   help="delivery also requires the closing block (Status, Evidence, Not verified, Next)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_check)

    p = sp.add_parser("ps", help="the agents that are waiting or working right now")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_ps)

    p = sp.add_parser("show", help="everything about a run or a session: times, task, answer, files changed, usage")
    p.add_argument("key")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_show)

    p = sp.add_parser("watch", help="follow a run's steps live until it ends")
    p.add_argument("run")
    p.add_argument("--timeout", type=int, default=0, help="stop watching after this many seconds (the run goes on)")
    p.set_defaults(fn=cmd_watch)

    p = sp.add_parser("transcript", help="a session as one text: every task and answer in order")
    p.add_argument("session")
    p.add_argument("--out", help="write it to this new file")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_transcript)

    p = sp.add_parser("stats", help="what the bridge's own runs show: per CLI, per model, per kind of task")
    p.add_argument("--days", type=int, default=None, help="how far back (default 7 for the short view, 30 for a table)")
    p.add_argument("--by", choices=sorted(book.BY), help="a table grouped by this (good ends, checks, grades, times, tokens, cost to the Mac)")
    p.add_argument("--kind", "-k", choices=book.KINDS, metavar="KIND", help="only tasks of this kind, best first")
    p.add_argument("--bench", action="store_true", help=f"only the runs of `{brand.COMMAND} bench`")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_stats)

    p = sp.add_parser("grade", help="your own mark for an answer you checked, 1 (useless) to 5: it counts when the bridge picks an agent")
    p.add_argument("run", help="a run id, a session id or a session name (its last turn), or a review id (v-...: every reviewer's run)")
    p.add_argument("grade", type=int)
    p.add_argument("note", nargs="*", help="why, in a few words")
    p.add_argument("--kind", "-k", choices=book.KINDS, metavar="KIND", help="the task's kind, where the bridge's guess was wrong")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_grade)

    p = sp.add_parser("review", help="a review by other model families: reviewers picked outside the author's house, one blind brief, "
                                     "their findings merged into one list")
    p.add_argument("paths", nargs="*", help="files or folders to review, in the working folder")
    p.add_argument("--diff", nargs="?", const="", metavar="REF", help="review the git diff against REF (default HEAD)")
    p.add_argument("--from", dest="from_run", metavar="RUN", help="review what an earlier run changed; its report is given as claims to check")
    p.add_argument("--by", action="append", metavar="TARGET[:MODEL[:EFFORT]]", help="name the reviewers yourself (repeatable)")
    p.add_argument("--panel", type=int, default=1, help="how many reviewers, from different families where possible (default 1)")
    p.add_argument("--author", metavar="FAMILY", help="the family that wrote the work (claude, gpt, gemini): no reviewer comes from it "
                                                      "(default: claude, or the family of the --from run)")
    p.add_argument("--focus", help="what to look at hardest")
    p.add_argument("--rubric", metavar="FILE", help="a file with the points to judge by")
    p.add_argument("--rubric-text", help="the actual criteria, not a path")
    p.add_argument("--cwd", "-C", help="the folder the work is in (default: this folder)")
    p.add_argument("--timeout", type=int, help="the time limit of each reviewer in seconds")
    p.add_argument("--wait", "-w", type=int, nargs="?", const=0, default=None, help="wait for the reviewers, at most this many seconds")
    p.add_argument("--show", metavar="REVIEW", help="the state and merged findings of a review started earlier")
    p.add_argument("--list", action="store_true", help="recent reviews")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_review)

    p = sp.add_parser("council", help="a council of models from different families: each answers the question alone, then all see "
                                      "each other's points and vote on them; the votes are tallied for you to decide")
    p.add_argument("question", nargs="?", help="what the council is asked")
    p.add_argument("paths", nargs="*", help="the material: files or folders in the working folder (a plan, a design, code)")
    p.add_argument("-f", "--question-file", metavar="FILE", help="read the question from a file (plain words then name the material)")
    p.add_argument("--mode", choices=tuple(council.MODES), default="consult",
                   help="consult (advise, the default), plan (judge a plan), gaps (what is missing), improve (what would make it better), "
                        "decide (choose between options)")
    p.add_argument("--panel", type=int, default=2, help="how many members, from different families first (default 2)")
    p.add_argument("--by", action="append", metavar="TARGET[:MODEL[:EFFORT]]", help="name the members yourself (repeatable)")
    p.add_argument("--rounds", type=int, choices=(1, 2, 3), help="1: independent answers only; 2: they vote on each other's points "
                                                                 "(default); 3: one more vote on what stays disputed")
    p.add_argument("--lens", action="append", metavar="VIEW", help="a seat to argue from (security, cost, the user, ...); repeat for "
                                                                   "one per member")
    p.add_argument("--from", dest="from_run", metavar="RUN", help="the council looks at what an earlier run did; its report is given as claims")
    p.add_argument("--cwd", "-C", help="the folder the material is in (default: this folder)")
    p.add_argument("--timeout", type=int, help="the time limit of each member's turn in seconds")
    p.add_argument("--wait", "-w", type=int, nargs="?", const=0, default=None, help="wait for the council, at most this many seconds")
    p.add_argument("--show", metavar="COUNCIL", help="the state and tally of a council; this also starts its next round when one is due")
    p.add_argument("--cancel", metavar="COUNCIL", help="stop a council and its runs")
    p.add_argument("--list", action="store_true", help="recent councils")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_council)

    p = sp.add_parser("priority", help="move a run that still waits forward or back in the line for the parallel slots")
    p.add_argument("key", metavar="RUN|SESSION")
    p.add_argument("priority", choices=tuple(core.PRIORITY))
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_priority)

    p = sp.add_parser("bench", help="small tasks with checkable answers, given to the CLIs and models of each kind's order: what comes "
                                    "back is counted in the book (subscription quota only)")
    p.add_argument("--task", help=f"only these tasks, comma separated (`{brand.COMMAND} bench --tasks` lists them)")
    p.add_argument("--who", action="append", metavar="TARGET[:MODEL[:EFFORT]]", help="give every task to this one (repeatable) "
                                                                                    "in place of the kinds' own orders")
    p.add_argument("--per-kind", type=int, default=3, help="how many places of each kind's order are measured (default 3)")
    p.add_argument("--plan", action="store_true", help="only show which runs it would start")
    p.add_argument("--tasks", action="store_true", help="list the tasks")
    p.add_argument("--timeout", type=int, default=900, help="the time limit of each run in seconds")
    p.add_argument("--wait", "-w", type=int, nargs="?", const=0, default=None, help="wait for the runs, at most this many seconds")
    p.add_argument("--show", metavar="BENCH", help="judge what has ended of a bench started earlier and show it")
    p.add_argument("--void", metavar="RUN", action="append", help="take a verdict back when the task, not the model, was at fault")
    p.add_argument("--why", help="with --void: what was wrong with the task")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_bench)

    p = sp.add_parser("profile", help="where one run's time went: queue, first step, steps, recovery waits, check, tokens, cost to the Mac")
    p.add_argument("run")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_profile)

    p = sp.add_parser("caps", help="what each target can read (image, video, audio), make and do")
    p.add_argument("target", nargs="?")
    p.add_argument("--refresh", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_caps)

    p = sp.add_parser("memory", help="the lead's shared notes, given to every new agent session")
    p.add_argument("action", nargs="?", choices=("list", "add", "rm", "proposed", "accept", "drop"), default="list",
                   help="list [WORDS] | add TEXT | rm ID | proposed (what agents marked as learned) | accept ID [ID ...] | drop ID [ID ...]|all")
    p.add_argument("rest", nargs="*")
    p.add_argument("--all", dest="all_projects", action="store_true", help="add, accept: a note for every folder; list: every note")
    p.add_argument("--cwd", "-C", help="the project folder the note belongs to (default: this folder)")
    p.add_argument("--for", dest="only_for", metavar="TARGET", help="add, accept: a note only this CLI's sessions are given")
    p.add_argument("--find", help="list: only the notes that hold these words")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_memory)

    p = sp.add_parser("agent", help=f"named agents: a CLI, model, effort, access and role under one name (`{brand.COMMAND} run @NAME`)")
    p.add_argument("action", nargs="?", choices=("list", "add", "rm"), default="list")
    p.add_argument("rest", nargs="*")
    p.add_argument("--target", "-t")
    p.add_argument("--model", "-m")
    p.add_argument("--effort", "-e")
    p.add_argument("--access", choices=core.ACCESS)
    p.add_argument("--role", help="what this agent is for, put above its first task")
    p.add_argument("--role-file")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_agent)

    p = sp.add_parser("prune", help="list the old run records, or remove them with --yes (from a terminal)")
    p.add_argument("--older-than", type=int, default=30, metavar="DAYS")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_prune)

    p = sp.add_parser("trust", help="full control: codex, agy and gemini run without sandbox or approval by default (from a terminal)")
    p.add_argument("action", nargs="?", choices=("status", "on", "off"), default="status")
    p.add_argument("--yes", action="store_true", help="with on: do not ask again (still needs a terminal)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_trust)

    p = sp.add_parser("doctor", help="check the setup")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_doctor)

    p = sp.add_parser("config", help="show, locate or set the bridge config")
    p.add_argument("action", nargs="?", choices=("show", "path", "set"), default="show")
    p.add_argument("rest", nargs="*")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_config)

    p = sp.add_parser("hook", help="hook entry points for Claude Code")
    p.add_argument("event", choices=("session-start",))
    p.set_defaults(fn=cmd_hook)

    p = sp.add_parser("mcp", help="run the MCP server on stdio")
    p.set_defaults(fn=cmd_mcp)

    p = sp.add_parser("integrate", help="write the Claude Code plugin (agents, skill, hook, MCP server) into a folder")
    p.add_argument("--out", required=True)
    p.add_argument("--launcher", help=f"the absolute path of {brand.COMMAND} the plugin calls (default: this checkout's bin/{brand.COMMAND}, else the {brand.COMMAND} command this process was started with)")
    p.add_argument("--no-mcp", action="store_true")
    p.add_argument("--no-hook", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_integrate)

    p = sp.add_parser("setup", help="the guided first run: checks Python, finds the AI CLIs (with the install and sign-in line of each missing one), "
                                    "puts the command on the PATH, reads the registry and connects the CLIs you choose")
    p.add_argument("--yes", "-y", action="store_true", help="answer yes to every question (connect every CLI found)")
    p.add_argument("--hosts", help="only these hosts, comma separated: claude, codex, gemini, antigravity")
    p.add_argument("--dry-run", action="store_true", help="ask nothing and change nothing: print every file and command it would change")
    p.set_defaults(fn=cmd_setup)

    p = sp.add_parser("connect", help="let an AI CLI use the bridge: claude, codex, gemini, antigravity or all (--remove undoes it)")
    p.add_argument("host", choices=("claude", "codex", "gemini", "antigravity", "agy", "all"))
    p.add_argument("--dry-run", action="store_true", help="print every file and command, change nothing")
    p.add_argument("--remove", action="store_true", help="undo exactly what connect added, and nothing else")
    p.add_argument("--no-mcp", action="store_true", help="claude only: the plugin without its MCP server")
    p.add_argument("--no-hook", action="store_true", help="claude only: the plugin without the session-start status lines")
    p.set_defaults(fn=cmd_connect)

    p = sp.add_parser("version")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_version)
    return ap


# Flags whose value may be left out. Standing before the task, such a flag would take the task as its value: it is given
# its own value here, unless the next word is one it can mean.
_OPTIONAL = {"--wait": ("--wait=0", "int"), "-w": ("--wait=0", "int"), "--consult": ("--consult=1", "int"), "--peer": ("--peer=auto", "spec")}


def _own_value(kind, word):
    if kind == "int":
        return bool(re.match(r"^\d+\Z", word))
    return bool(re.match(r"^[A-Za-z][\w.-]*(:[^\s:]*){0,2}\Z", word))   # one word: a name (a wrong one is refused as such), never a task


def spell_out(argv):
    out, words = [], list(argv)
    for i, a in enumerate(words):
        if a in _OPTIONAL and (i + 1 >= len(words) or not _own_value(_OPTIONAL[a][1], words[i + 1])):
            out.append("--wait=540" if a in ("--wait", "-w") and words[0] in ("review", "council") else
                       "--wait=1800" if a in ("--wait", "-w") and words[0] in ("eye", "image") else _OPTIONAL[a][0])
        else:
            out.append(a)
    return out


def main(argv=None):
    ap = parser()
    args, extra = ap.parse_known_args(spell_out(sys.argv[1:] if argv is None else argv))
    if extra:
        words = "prompt" if hasattr(args, "prompt") else ("rest" if hasattr(args, "rest") else None)
        if not words or any(w.startswith("-") and " " not in w for w in extra):
            ap.error("unrecognized arguments: %s" % " ".join(extra))
        setattr(args, words, list(getattr(args, words) or []) + extra)
    if not getattr(args, "fn", None):
        ap.print_help()
        return 2
    try:
        return args.fn(args)
    except core.BridgeError as e:
        if getattr(args, "json", False):
            sys.stdout.write(json.dumps(e.as_dict(), ensure_ascii=False) + "\n")
        else:
            sys.stderr.write("%s: %s\n" % (e.kind, e.message))
        return e.code
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 0
