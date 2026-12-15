"""The worker of one run, started detached by runs.start: it waits for its session's turn and a free slot, starts the
CLI in a process group of its own, reads its output line by line into raw.jsonl and events.jsonl, keeps run.json current
while the CLI works, and settles the run (answer, state, usage, the CLI's own session id, the registry).

A run is one or more tries of the CLI. The worker watches each try (the run's time limit, no step for too long, only
connection errors, a CLI that stays alive after its final result) and decides what follows: a network cut or a stall is
tried again in the same conversation, an empty answer is asked for once, work that fails the lead's check goes back to
the agent, a usage limit is waited out when the lead asked for that, and a run that still cannot go on names its cause
and, when the lead named one, hands the task to the fallback target. SIGTERM ends the CLI and settles the run as
cancelled."""
import errno
import os
import resource
import signal
import subprocess
import sys
import threading
import time

from . import brand, adapters, book, core, notes, recover, registry, review, router, runs

PROGRESS = ("text", "tool", "tool_result", "thinking", "session", "usage")


def _update(run_id, **fields):
    with core.locked("run-" + run_id):
        run = runs.load(run_id)
        run.update(fields)
        runs.save(run)
        return run


def _activity(event):
    k = event.get("kind")
    if k in ("tool", "tool_result"):
        return "%s %s" % (core.flat(event.get("name") or "tool"), core.clip(core.flat(event.get("detail") or ""), 120))
    if k == "text":
        return "writing: %s" % core.clip(" ".join((event.get("text") or "").split()), 120)
    if k == "thinking":
        return "thinking"
    if k == "error":
        return "error: %s" % core.clip(event.get("text") or "", 120)
    return None


def _tail(path, lines=6):
    try:
        with open(str(path), "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 6000))
            return "\n".join(f.read().decode("utf-8", "replace").strip().splitlines()[-lines:])
    except OSError:
        return ""


class _Stopped(Exception):
    """The run was cancelled while it waited, before any attempt."""


def main(run_id):
    rd = runs.run_dir(run_id)
    run = runs.load(run_id)
    flags = {"cancel": False, "refused": None}
    child = {"p": None, "gone": True}

    def end_child():
        """End the CLI and everything it started. It leads its own process group: a launcher that hands the work to a child
        of its own (gemini does) would otherwise leave that child working after the launcher was signalled."""
        p = child["p"]
        if p is None or child["gone"]:
            return
        for sig, grace in ((signal.SIGTERM, 5.0), (signal.SIGKILL, 2.0)):
            try:
                os.killpg(p.pid, sig)
            except OSError:
                break                                            # nobody is left in the group
            end = core.now() + grace
            while core.now() < end:
                p.poll()                                         # collect the leader, or its group never reads as empty
                try:
                    os.killpg(p.pid, 0)
                except OSError:
                    child["gone"] = True
                    return
                time.sleep(0.1)
        child["gone"] = True

    def on_term(_sig, _frame):
        flags["cancel"] = True
        recover.stop_checks()
        threading.Thread(target=end_child, daemon=True).start()

    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)
    _update(run_id, worker_ready=True, worker_pid=os.getpid())                            # a waiting client can now stop the worker safely
    cfg = core.config()
    core.be_nice(cfg)                                              # the CLI and everything it starts inherit it
    held = {}
    said = {"why": None, "line": None}
    waiting = {"capped": False}

    def open_slots(names):
        """The slots a run may take right now: all of them, or fewer while the Mac is busy (never none for long)."""
        m = core.machine(cfg)
        if not m["busy"]:
            return names
        n = max(1, int(cfg.get("busy_parallel") or 1))
        hold = m["critical"] and core.now() - core.critical_since() < int(cfg.get("mem_hold_s") or 0)
        free = []
        for name in ([] if hold else names):                       # counted, not numbered: a slot taken before the Mac got busy counts
            ctx = core.locked(name, wait=False)
            if ctx.__enter__() is not None:
                free.append(name)
            ctx.__exit__(None, None, None)
        n = 0 if hold else max(0, n - (len(names) - len(free)))
        why = "queued: the Mac is busy (%s), %s" % (m["why"], "no new agent starts for now" if hold else "one agent at a time"
                                                     if int(cfg.get("busy_parallel") or 1) <= 1 else "%d agents at a time" % int(cfg.get("busy_parallel")))
        if why != said["why"]:
            said["why"] = why
            _update(run_id, activity=why, last_activity=core.now())
        return free[:n]

    line = core.sub("queue") / (run_id + ".json")

    def ahead():
        """How many live runs wait for a slot before this one: a higher priority first, then the earlier one. The
        priority is read again each time, because the lead may change it while the run waits."""
        try:
            mine = (core.PRIORITY.get(runs.load(run_id).get("priority") or "normal", 1), run["created"], run_id)
        except core.BridgeError:
            return 0
        if not line.exists():
            core.write_json(line, {"run": run_id, "pid": os.getpid(), "created": run["created"], "target": run["target"],
                                   "capped": waiting["capped"]})
        n = 0
        for p in line.parent.glob("r-*.json"):
            if p.name == line.name:
                continue
            d = core.read_json(p) or {}
            if not core.pid_alive(d.get("pid")):
                try:
                    p.unlink()                                   # a waiter that died: the bridge's own marker, nothing else
                except OSError:
                    pass
                continue
            try:
                their = runs.load(d.get("run"))
            except core.BridgeError:
                continue
            if their.get("state") in core.TERMINAL:                # its process id went to another program: the run itself has ended
                try:
                    p.unlink()
                except OSError:
                    pass
                continue
            if d.get("capped") and d.get("target") != run["target"]:
                continue                                         # it waits for its own CLI's cap: no reason for another CLI's run to wait
            other = (core.PRIORITY.get(their.get("priority") or "normal", 1), d.get("created") or 0, d.get("run") or "")
            n += other < mine
        return n

    def capped(now):
        """Say in the line whether this run waits for its own CLI's cap: such a run does not hold up another CLI's."""
        if now != waiting["capped"]:
            waiting["capped"] = now
            if line.exists():
                core.write_json(line, {"run": run_id, "pid": os.getpid(), "created": run["created"], "target": run["target"], "capped": now})

    def take(names, limited=False, queued=False):
        """Hold the first free lock of `names`, waiting while none is free; None when the run was cancelled meanwhile.
        With `queued`, the run stands in the line for the parallel slots and tries only when nobody is before it; where
        a cap is set on its CLI, it takes that CLI's slot in the same step, so it holds neither while it waits."""
        try:
            while not flags["cancel"]:
                door = core.locked("admission") if queued else None
                if door:
                    door.__enter__()
                try:
                    before = ahead() if queued else 0
                    own = None
                    if queued and mine and not before:
                        for name in mine:
                            ctx = core.locked(name, wait=False)
                            if ctx.__enter__() is not None:
                                own = (name, ctx)
                                break
                            ctx.__exit__(None, None, None)
                        capped(own is None)
                    if not before and (own or not (queued and mine)):
                        for name in (open_slots(names) if limited else names):
                            ctx = core.locked(name, wait=False)
                            f = ctx.__enter__()
                            if f is not None:
                                held[name] = ctx
                                if own:
                                    held[own[0]] = own[1]
                                return name
                            ctx.__exit__(None, None, None)
                        if own:
                            own[1].__exit__(None, None, None)    # no parallel slot yet: the CLI's slot is not kept meanwhile
                finally:
                    if door:
                        door.__exit__(None, None, None)
                why = None
                if queued and before:
                    why = "queued: %d %s before it" % (before, "run is" if before == 1 else "runs are")
                elif queued and waiting["capped"]:
                    why = "queued: %s runs at most %d at once here (the configured cap)" % (run["target"], len(mine))
                if why and why != said["line"]:
                    said["line"] = why
                    _update(run_id, activity=why, last_activity=core.now())
                time.sleep(0.5)
            return None
        finally:
            if queued:
                try:
                    line.unlink()
                except OSError:
                    pass

    def drop(prefix):
        for name in [k for k in held if k.startswith(prefix)]:
            held.pop(name).__exit__(None, None, None)

    slots = ["slot-%d" % i for i in range(max(1, int(cfg.get("max_parallel") or 4)))]
    cap = (cfg["targets"].get(run["target"]) or {}).get("max_parallel")        # a CLI the user wants few of at once
    mine = ["target-%s-%d" % (run["target"], i) for i in range(max(1, int(cap)))] if cap else None

    def aside():
        """Give the parallel slot and the CLI's own slot back for a long wait: nobody else waits because this run does."""
        drop("slot-")
        drop("target-")

    def rejoin():
        """Take them again through the line; False when the run was cancelled meanwhile."""
        return bool(take(slots, limited=True, queued=True))

    def my_turn():
        """Turns of one session run in the order they were sent: wait until the turn before this one has ended. (The lock
        alone would hand the session to whichever waiting turn asked next.)"""
        gone_since = None
        while not flags["cancel"]:
            turns = (runs.load_session(run["session"]) or {}).get("turns") or []
            i = turns.index(run_id) if run_id in turns else 0
            if i == 0:
                return True
            try:
                if runs._reap(runs.load(turns[i - 1]))["state"] in core.TERMINAL:
                    return True
                gone_since = None
            except core.BridgeError:                             # no record: it is being written, or it was pruned long ago
                gone_since = gone_since or core.now()
                if core.now() - gone_since > 20:
                    return True                                  # a pruned turn must not hold its session for ever
            time.sleep(0.5)
        return False

    def peer_turn(what, brief):
        """One read-only run on a model of another family, waited for: {"id", "who", "state", "text"}, {"note"} when none
        could start, None when this run was cancelled meanwhile. The agent never starts it: this worker does, so the
        one-level rule holds. The worker gives its parallel slot back while it waits, or a busy Mac would hold both."""
        if flags["cancel"]:
            return None
        fam = router.family(run["target"], run.get("model") or (st or {}).get("model"))
        spec = run.get("peer") if what == "review" else run.get("consult_by")
        if spec and spec != "auto":
            t, m, e = router.parse(spec)
            pick = {"target": adapters.resolve(t), "model": m, "effort": e}
            if router.family_named(pick["target"], m) == fam:           # the point is another family's view: the same one is not asked
                return {"note": "%s is of the author's own model family (%s): name a model of another family, or auto" % (spec, fam)}
        else:
            plan = router.plan("review" if what == "review" else "plan", access="read", exclude_family=[fam])
            if not plan["choice"]:
                return {"note": "no model of another family is ready: %s" % core.clip("; ".join(plan["passed_over"]), 300)}
            pick = plan["choice"]
        req = {"target": pick["target"], "model": pick.get("model"), "effort": pick.get("effort"), "access": "read", "cwd": run["cwd"],
               "prompt": brief, "kind": "review" if what == "review" else "plan", "no_memory": True, "raw": True, "src": "peer" if what == "review" else "consult",
               "priority": run.get("priority"), "name": "%s-%s" % (run_id, what), "on_limit": "stop",
               "timeout_s": min(int(run.get("timeout_s") or 900), int(cfg.get("peer_timeout_s") or 900))}
        return side_run(req, what, "it reads the work" if what == "review" else "it answers a question",
                        "reads the work" if what == "review" else "is asked a question")

    def eye_turn(path, question, tag):
        """One read-only run on the model that reads video and audio, with the file attached, waited for: the same answer
        shape as `peer_turn`. The file has to be one this run may read: in its folders, or a file it was given. The agent
        never starts it: this worker does."""
        if flags["cancel"]:
            return None
        p = os.path.realpath(os.path.expanduser(path if os.path.isabs(os.path.expanduser(path)) else os.path.join(run["cwd"], path)))
        roots = [os.path.realpath(d) for d in [run["cwd"]] + list(run.get("add_dirs") or [])]
        # A given file counts as it resolved when the lead gave it (`given_real`, written at admission): a link the agent
        # puts at that path afterwards points at something that was never given.
        given = list(run.get("given_real") or [])
        inside = any(p == r or p.startswith(r + os.sep) for r in roots)
        if not (p in given or inside):
            return {"note": "%s is not in this run's folders and was not given to it" % core.short(p)}
        if not os.path.isfile(p):
            return {"note": "there is no file %s" % core.short(p)}
        kind = core.media_kind(p)
        if kind not in ("video", "audio"):
            return {"note": "%s is not a video or an audio file" % core.short(p)}
        t, m, e = router.parse(str(cfg.get("eye") or ""))
        target = adapters.resolve(t or "")
        if target not in adapters.CLASSES or target == run["target"]:
            return {"note": "no model that reads video and audio is set for this (the `eye` setting)"}
        # In the run's own folders the watcher starts in the file's folder (the CLI then opens the file where it lies, no
        # copy). A file that was only given gets a folder of its own: what lies beside it was not given.
        if inside:
            where = os.path.dirname(p)
        else:
            where = str(rd / "eye")
            os.makedirs(where, exist_ok=True)
        req = {"target": target, "model": m, "effort": e, "access": "read", "cwd": where, "attach": [p],
               "prompt": recover.EYE_BRIEF % (tag, recover.PEER_TAG.sub("[tag removed]", question), tag), "kind": kind,
               "no_memory": True, "src": "eye", "priority": run.get("priority"), "name": "%s-eye" % run_id, "on_limit": "stop",
               "timeout_s": int(cfg.get("eye_timeout_s") or 1800)}
        got = side_run(req, "eye", "it watches %s" % os.path.basename(p), "watches %s" % os.path.basename(p))
        if got is not None:
            got["file"] = p
        return got

    def side_run(req, what, doing, told):
        """Start one helper run, wait for it and give its result back; None when this run was cancelled meanwhile."""
        aside()
        out = None
        try:
            other = runs.start(req)
            who = " ".join(x for x in (other["target"], other.get("model")) if x)
            _update(run_id, activity="waiting for %s (%s): %s" % (who, other["id"], doing), last_activity=core.now(),
                    helper=other["id"])                            # named in the record: stopping this run stops it too
            note("peer", what=what, run=other["id"], text="%s %s" % (who, told))
            # its own time limit starts when it leaves the line: this one covers the line too, so the author never waits for ever
            until = core.now() + req["timeout_s"] + int(cfg.get("peer_queue_s") or 600)
            late = False
            while not flags["cancel"]:
                if runs.wait(other["id"], timeout=2)["state"] in core.TERMINAL:
                    break
                if core.now() > until:
                    late = True
                    break
            if flags["cancel"] or late:
                try:
                    runs.cancel(other["id"])
                except core.BridgeError as e:
                    note("peer", what=what, run=other["id"], text=f"could not be stopped (%s): `{brand.COMMAND} cancel %s`" % (
                        core.clip(getattr(e, "message", None) or str(e), 160), other["id"]))
                if flags["cancel"]:
                    return None
            got = runs.result(other["id"])
            runs.mark_seen(other["id"])                            # this run carries its result: it is not one more unread run
            out = {"id": got["id"], "who": who, "state": got["state"], "text": got.get("text"),
                   "note": ("it gave no answer in time and was stopped" if late else None) or core.clip(core.flat(got.get("error") or ""), 200) or None}
        except core.BridgeError as e:
            out = {"note": core.clip(str(e), 300)}
        _update(run_id, helper=None)
        if not rejoin():
            return None
        return out

    def limited_now():
        """(when the limit resets or None,) when the registry says this run's model is at its limit right now, else None."""
        try:
            e = registry.view(wanted=[run["target"]])["targets"][run["target"]]
            state_now, lim = registry.model_state(e, run.get("model") or (e.get("defaults") or {}).get("model"))
        except (core.BridgeError, KeyError, OSError, ValueError):
            return None
        if state_now != "limited":
            return None
        until = (lim or {}).get("until")
        if isinstance(until, (int, float)) and until <= core.now():
            return None
        return (until if isinstance(until, (int, float)) else None,)

    def pause(seconds, why):
        """Wait `seconds`, showing why in the run record; False when the run was cancelled meanwhile."""
        end = core.now() + max(0, seconds)
        _update(run_id, activity=why, last_activity=core.now())
        while core.now() < end and not flags["cancel"]:
            time.sleep(0.5)
        return not flags["cancel"]

    def note(kind, **fields):
        core.append_line(rd / "events.jsonl", dict({"t": core.iso(), "kind": kind}, **fields))

    idle_s = int(run["idle_s"] if run.get("idle_s") is not None else cfg.get("idle_s") or 0)
    net_grace = int(cfg.get("net_grace_s") or 150)
    linger = int(cfg.get("linger_s") or 45)
    margin = int(cfg.get("limit_margin_s") or 0)
    first = {"started": None}

    def attempt(ad, n, prompt, native):
        """One start of the CLI. Returns (the adapter's state, the exit code, what the worker did to the try, the session
        id the bridge chose for it)."""
        marks = {"timeout": False, "stalled": False, "net": False, "lingered": False}
        spec_run = dict(run, prompt=prompt, native_session=native, resume=bool(native), attempt=n)
        spec = ad.build(spec_run, rd)
        planned = spec_run.get("planned_session")
        stdin = subprocess.DEVNULL
        if spec.get("stdin") is not None:
            name = "stdin.txt" if n == 1 else "stdin-%d.txt" % n
            (rd / name).write_text(spec["stdin"], encoding="utf-8")
            stdin = open(str(rd / name), "rb")                    # a file reaches its end; an open pipe would leave the CLI waiting
        errf = open(str(rd / "stderr.txt"), "ab")
        began = core.now()
        first["started"] = first["started"] or began
        def launch(spec):
            return subprocess.Popen(spec["argv"], cwd=run["cwd"], env=core.child_env(dict(spec.get("env") or {}, **{brand.env("RUN_ID"): run_id}), target=run["target"], access=run["access"]), stdin=stdin,
                                    stdout=subprocess.PIPE, stderr=errf, start_new_session=True)

        try:
            try:
                p = launch(spec)
            except OSError as e:
                # The room of one argument is an estimate (other arguments, the child's environment): when the system
                # refuses the command line after all, the same start goes again with the prompt in a file.
                if e.errno != errno.E2BIG or spec.get("stdin") is not None or ad.spill:
                    raise
                ad.spill = True
                spec = ad.build(spec_run, rd)
                note("attempt", n=n, why="the command line was too long for this system: the prompt goes by file")
                p = launch(spec)
        finally:
            if stdin is not subprocess.DEVNULL:
                stdin.close()
            errf.close()
        child["p"], child["gone"] = p, False
        if flags["cancel"]:
            end_child()
        _update(run_id, state="running", started=first["started"], child_pid=p.pid, native_session=native, planned_session=planned,
                attempts=n, activity="started %s%s" % (os.path.basename(spec["argv"][0]), " (try %d)" % n if n > 1 else ""))
        if n == 1 and run.get("notes_cut"):                       # the CLI has the task: later turns get only newer notes
            with core.locked("session-meta-" + run["session"]):
                cur = runs.load_session(run["session"])
                if cur and (cur.get("notes_at") or 0) < run["notes_cut"]:
                    cur["notes_at"] = run["notes_cut"]
                    runs.save_session(cur)
        st = ad.new_state()
        st["task_file"] = spec.get("task_file")
        st["attempt"] = n
        clock = {"progress": began, "neterr": 0, "final_at": None}
        over = threading.Event()

        def watch():
            while not over.wait(1.0):
                t = core.now()
                if t - began > run["timeout_s"]:
                    marks["timeout"] = True
                elif clock["final_at"] and t - clock["final_at"] > linger:
                    marks["lingered"] = True                      # it gave its final result and did not exit
                elif clock["neterr"] >= 3 and t - clock["progress"] > net_grace:
                    marks["net"] = True                           # it only reports a dead connection
                elif idle_s and not clock["final_at"] and t - clock["progress"] > idle_s:
                    marks["stalled"] = True
                else:
                    continue
                end_child()
                return

        threading.Thread(target=watch, daemon=True).start()
        last_write, activity, model_checked = 0.0, None, False
        try:
            with p.stdout as output, open(str(rd / "raw.jsonl"), "ab") as rawf:
                for raw in output:
                    rawf.write(raw)
                    rawf.flush()
                    line = raw.decode("utf-8", "replace")
                    try:
                        events = ad.feed(line, st)
                    except Exception as e:                       # a line the reader did not expect must not end the run
                        events = [{"t": core.iso(), "kind": "info", "text": "unread line: %s" % e}]
                    for e in events:
                        core.append_line(rd / "events.jsonl", e)
                        activity = _activity(e) or activity
                        if e.get("kind") in PROGRESS:
                            clock["progress"], clock["neterr"] = core.now(), 0
                            if n == 1 and first.get("step") is None and e.get("kind") != "session":
                                first["step"] = round(core.now() - began, 1)      # how long the CLI took to show work
                        elif e.get("kind") == "error" and recover.NET_RE.search(e.get("text") or ""):
                            clock["neterr"] += 1
                            st["net_errors"] = st.get("net_errors", 0) + 1
                    if line.strip() and not any(e.get("kind") == "error" for e in events):
                        clock["progress"] = core.now()           # any line it writes is a sign of life (an error line is not)
                    if st.get("final") and not clock["final_at"]:
                        clock["final_at"] = core.now()
                    if not model_checked and st.get("model"):
                        model_checked = True                     # the model the CLI itself reports, whatever name was typed
                        pat = runs.denied(run["target"], st["model"], cfg)
                        if pat:
                            flags["refused"] = ("%s started model %s, which the bridge policy denies (targets.%s.deny_models holds %r): "
                                                "the run was stopped at its start" % (run["target"], st["model"], run["target"], pat))
                            end_child()
                    if events and core.now() - last_write > 1.5:
                        last_write = core.now()
                        _update(run_id, last_activity=last_write, activity=activity, tools=st.get("tools"),
                                native_session=st.get("session") or native)
            code = p.wait()
            end_child()                                          # what the CLI left running in its group ends with the turn: the
        finally:                                                 # group's id is not asked about again after a long wait
            over.set()
        ad.finish(st, 0 if marks["lingered"] and st.get("status") else code, rd)
        return st, code, marks, planned

    st = None
    code = None
    kind = None
    tries = []
    n = 0
    native = None
    best_text = ""
    usage_sum, usage_last, cost, tools = {}, {}, None, 0
    check = None
    files = None
    consulted, peered, stood, eyed = [], None, None, []
    try:
        start_after = run.get("start_after")
        if start_after and start_after > core.now():             # the target is at its limit and the lead asked to wait
            why = "waiting for the %s limit to reset at %s" % (run["target"], core.local(start_after))
            _update(run_id, state="running", started=core.now())
            pause(start_after - core.now() + margin, why)
        ok = my_turn() and take(["session-" + run["session"]]) and rejoin()
        if ok:
            ad = adapters.get(run["target"], cfg)
            if ad.quiet and run.get("idle_s") is None:
                idle_s = 0                                         # it shows nothing until it ends: only the run's time limit applies
            sess = runs.load_session(run["session"]) or {}
            if run.get("resume"):
                native = sess.get("native_session")
                if not native:                                     # the turn before may have ended a moment before it wrote the session
                    for rid in reversed([t for t in sess.get("turns") or [] if t != run_id]):
                        try:
                            native = runs.load(rid).get("native_session")
                        except core.BridgeError:
                            continue
                        if native:
                            break
                if not native:
                    raise core.BridgeError("session %s has no conversation to continue: its first turn did not get as far as a session id; "
                                           "start a new session" % run["session"])
            prompt0 = (rd / "prompt.md").read_text(encoding="utf-8")
            if run.get("notes_block") and (sess.get("notes_at") or 0) > (run.get("notes_since") or 0):
                # a turn sent before this one has given the conversation these notes meanwhile: only newer ones go now
                newer = notes.notes_block(notes.notes_for(run["cwd"], since=sess.get("notes_at"), target=run["target"]))
                prompt0 = prompt0.replace(run["notes_block"] + "\n\n", newer + "\n\n" if newer else "", 1)
            prompt = prompt0
            at_limit = None
            if not run.get("forced") and core.now() - run["created"] > 2:
                at_limit = limited_now()                           # it waited in the line: the limit may have been met meanwhile
            if at_limit and at_limit[0] and run.get("on_limit") == "wait" and 0 < at_limit[0] - core.now() <= int(cfg.get("limit_wait_max_s") or 0):
                why = "waiting for the %s limit to reset at %s" % (run["target"], core.local(at_limit[0]))
                note("attempt", n=1, why=why, wait_s=int(at_limit[0] - core.now()))
                aside()
                if not pause(at_limit[0] - core.now() + margin, why) or not rejoin():
                    raise _Stopped()
                at_limit = None
            if at_limit:
                st = dict(ad.new_state(), status="limited", limit_reset=at_limit[0],
                          error="%s met its usage limit while this run waited in the line%s: it was not started" % (
                              run["target"], " (until %s)" % core.local(at_limit[0]) if at_limit[0] else ""))
                kind = "limit"
            tracked = run["access"] != "read"
            before = core.tree_snapshot(run["cwd"]) if tracked else None
            retries = int(run["retries"] if run.get("retries") is not None else cfg.get("retries") or 0)
            fix_left = int(run["fix_rounds"] if run.get("fix_rounds") is not None else cfg.get("fix_rounds") or 0)
            ask_left, limit_waits, deny_left, fresh_left = 1, 2, 1, 1
            consult_left, peer_left, consult_over = int(run.get("consult") or 0), 1 if run.get("peer") else 0, False
            eye_left, eye_over = int(run.get("eye") or 0), False
            owed = None                                            # a failure a later turn was asked to make good: (kind, words, denied)
            cap_waits = [w for w in cfg.get("capacity_wait_s") or [] if isinstance(w, (int, float))]
            rounds = 0
            checked = bool(run.get("check_cmd") or run.get("expect") or run.get("schema"))
            while not at_limit:
                n += 1
                st, code, marks, planned = attempt(ad, n, prompt, native)
                for k, v in (st.get("usage") or {}).items():
                    if isinstance(v, (int, float)):
                        usage_sum[k] = usage_sum.get(k, 0) + v
                usage_last = {k: v for k, v in (st.get("usage") or {}).items() if v is not None} or usage_last
                if st.get("cost_usd") is not None:
                    cost = (cost or 0) + st["cost_usd"]
                tools += st.get("tools") or 0
                # a session id the bridge chose itself counts only when the turn finished: a CLI that failed early never made it
                native = st.get("session") or (planned if st.get("status") == "done" else None) or native
                if st.get("task_denied") and not st.get("task_seen"):
                    # The read that was refused was this start's own task file. Whatever it said
                    # then ("I cannot complete this task ...") is no answer, and a second turn has nothing to finish:
                    # the run fails, before its words are kept and before the cause is looked for.
                    st["status"], st["text"], kind = "failed", "", "permission"
                    st["error"] = ("it was denied the read of its own task file (%s), so the task never reached it; nothing was "
                                   "answered" % core.short(st["task_file"]))
                    break
                if (st.get("text") or "").strip():
                    best_text = st["text"].strip()
                if flags["cancel"] or flags["refused"]:
                    break
                kind = recover.diagnose(run, st, code, marks, _tail(rd / "stderr.txt"), cfg)
                if kind is None:                                   # an answer: does the work pass what the lead asked to be checked?
                    owed = None
                    try:
                        brought = ad.collect(run, native, first["started"])
                    except OSError as e:
                        brought = []
                        note("collected", error=core.clip(str(e), 200))
                    if brought:
                        note("collected", files=brought, text="made by the CLI outside the run's folder, brought into it")
                    asked = recover.peer_ask(st.get("text")) if run.get("consult") else None
                    if asked and native and consult_left == 0 and not consult_over:
                        consult_over = True                        # one turn to finish without it; after that the answer stands as it is
                        note("attempt", n=n + 1, why="it asked another model once more than this run allows: told to finish")
                        prompt = recover.PEER_NONE % "this run's consultations are used up"
                        continue
                    if asked and native and consult_left > 0:      # the agent wants a second opinion before it goes on
                        consult_left -= 1
                        tag = core.new_id("x", 8)[2:]
                        got = peer_turn("consult", recover.CONSULT_BRIEF % (
                            tag, recover.PEER_TAG.sub("[tag removed]", asked), tag, tag, recover.PEER_TAG.sub("[tag removed]", run.get("task_head") or ""), tag))
                        if got is None:
                            break
                        consulted.append({"q": asked, "who": got.get("who"), "run": got.get("id"), "state": got.get("state")})
                        _update(run_id, consulted=consulted)
                        note("attempt", n=n + 1, why="it asked another model (%s) and goes on with the answer" % (got.get("who") or "none was ready"))
                        reply = (got.get("text") or "").strip() if got.get("state") == "done" else ""
                        prompt = (recover.PEER_ANSWER % (asked, got["who"], "" if consult_left else " You cannot ask again in this run.",
                                                         tag, recover.PEER_TAG.sub("[tag removed]", core.cut_told(
                                                             reply, 16000, runs.run_dir(got["id"]) / "result.md", "answer")), tag)
                                  if reply else recover.PEER_NONE % core.clip(got.get("note") or "it ended %s" % got.get("state"), 200))
                        continue
                    look = recover.eye_ask(st.get("text")) if run.get("eye") or run.get("eye_told") else None
                    if look and native and eye_left == 0 and eye_over:
                        # told to finish without it and it asked again: that line is no report. The run ends with the
                        # block said plainly, so nobody reads a request as an answer.
                        note("attempt", n=n + 1, why="it asked again for a file to be watched after it was told to finish without")
                        best_text = (st.get("text") or "").rstrip() + (
                            "\n\nBLOCKED: it asked for %s to be watched after this run's looks were used up; that was not done"
                            % core.short(look[0]))
                        st["text"] = best_text
                    if look and native and eye_left == 0 and not eye_over:
                        eye_over = True                            # one turn to finish without it
                        note("attempt", n=n + 1, why="it asked for a file to be watched once more than this run allows: told to finish")
                        prompt = recover.EYE_NONE % "this run's looks are used up"
                        continue
                    if look and native and eye_left > 0:           # the agent cannot watch or hear: another model does it for it
                        eye_left -= 1
                        tag = core.new_id("x", 8)[2:]
                        got = eye_turn(look[0], look[1], tag)
                        if got is None:
                            break
                        eyed.append({"file": got.get("file") or look[0], "q": look[1], "who": got.get("who"), "run": got.get("id"), "state": got.get("state")})
                        _update(run_id, eyed=eyed)
                        note("attempt", n=n + 1, why="it had a file watched (%s) and goes on with the report" % (got.get("who") or "nobody could"))
                        reply = (got.get("text") or "").strip() if got.get("state") == "done" else ""
                        prompt = (recover.EYE_ANSWER % (core.short(got.get("file") or look[0]), look[1], got["who"],
                                                        "" if eye_left else " You cannot ask for another look in this run.",
                                                        tag, recover.PEER_TAG.sub("[tag removed]", core.cut_told(
                                                            reply, 60000, runs.run_dir(got["id"]) / "result.md", "report")), tag)
                                  if reply else recover.EYE_NONE % core.clip(got.get("note") or "it ended %s" % got.get("state"), 300))
                        continue
                    check_at = core.now()
                    problem = recover.verify(run, best_text, first["started"]) if checked else None
                    first["check_s"] = round((first.get("check_s") or 0) + core.now() - check_at, 1) if checked else None
                    if flags["cancel"]:                            # stopped while the check ran: no further turn
                        break
                    if stood is not None:
                        stood["seen"] = True                       # the author did answer the review
                    if not problem:
                        if checked:
                            check = {"passed": True, "rounds": rounds}
                        if stood is not None:                      # and the answer stands: it is the run's report now
                            stood = None
                            peered["answered"] = True
                            _update(run_id, peered=peered)
                        if peer_left > 0 and (recover.asks(best_text)[1] or recover.blocked(best_text)):
                            peer_left = 0                          # it stopped to ask the lead: there is no finished work to read yet
                            peered = {"note": "not read: the author stopped with a question or a block"}
                        if peer_left > 0:                          # the work stands: one reader of another family, one answer to it
                            peer_left -= 1
                            snap = core.tree_snapshot(run["cwd"]) if tracked and before is not None else None
                            now = core.tree_diff(before, snap) if snap is not None else {}   # a folder too large to follow: no file list
                            changed = ([f for k in ("created", "modified") for f in ((now or {}).get(k) or [])]
                                       + ["%s (deleted)" % f for f in ((now or {}).get("deleted") or [])])
                            (rd / "report-for-review.md").write_text(best_text + "\n", encoding="utf-8")   # the whole report, where the brief cuts it
                            got = peer_turn("review", review.brief_for(changed, best_text, whole=rd / "report-for-review.md"))
                            if got is None:
                                break
                            parsed = review.parse_answer(got.get("text")) if got.get("state") == "done" else None
                            if not parsed and got.get("id") and got.get("state") == "done":
                                book.unusable(got["id"], "a peer review that is not in the asked shape")
                            found = review.merge([(got.get("who") or "reviewer", parsed)]) if parsed else []
                            # back to the author only on a verdict that asks for it and a finding that weighs: a reviewer that
                            # failed, or one that says ship, sends nothing back
                            weighs = bool(parsed) and parsed.get("verdict") in ("rework", "fix-first") and any(
                                f["severity"] in ("blocker", "major") for f in found)
                            back = weighs and bool(native)
                            peered = {"who": got.get("who"), "run": got.get("id"), "verdict": (parsed or {}).get("verdict"), "findings": len(found),
                                      "back": back, "answered": False,
                                      "note": got.get("note") or (None if parsed or not got.get("id") else "its answer could not be read as a review")
                                      or ("its findings could not go back: the CLI left no conversation to go on in" if weighs and not back else None)}
                            _update(run_id, peered=peered)
                            if back:
                                stood = {"text": best_text}        # the report that passed, should the answer to the review not come
                                lines = ["%d. [%s] %s%s: %s%s%s" % (i, f["severity"], f["file"] or "(no file)", ":%d" % f["line"] if f["line"] else "",
                                                                    f["claim"], " | breaks: " + f["breaks"] if f["breaks"] else "",
                                                                    " | fix: " + f["fix"] if f["fix"] else "") for i, f in enumerate(found[:20], 1)]
                                note("attempt", n=n + 1, why="%s read the work (%s, %d findings): back to the author once" % (
                                    got["who"], parsed["verdict"], len(found)))
                                tag = core.new_id("x", 8)[2:]
                                prompt = recover.PEER_REVIEW % (got["who"], parsed["verdict"], tag, recover.PEER_TAG.sub("[tag removed]", "\n".join(lines)), tag)
                                if checked:
                                    fix_left = max(fix_left, 1)    # the answer to the review is checked again, with one round to mend it
                                continue
                        break
                    check = {"passed": False, "rounds": rounds, "what": problem["what"], "code": problem.get("code"),
                             "detail": core.clip(problem["detail"], 3000)}
                    note("check", passed=False, what=problem["what"], text=core.clip(problem["detail"], 600))
                    # the agent's own words name the service, and the work that is missing is a file or fails the lead's
                    # command: an answer in the wrong shape that merely mentions a 503 is repaired, not waited for
                    no_room = problem["what"] != "schema" and bool(recover.CAPACITY_RE.search(st.get("text") or ""))
                    if no_room and cap_waits and native:
                        # the work is missing because a service had no room: a fix round at once would meet the same answer
                        delay = cap_waits.pop(0)
                        tries.append("capacity")
                        note("attempt", n=n + 1, why="a service the agent called had no capacity: asked again after a wait", wait_s=delay)
                        aside()                                    # minutes of waiting hold nobody else up
                        if not pause(delay, "waiting %s: a service the agent called had no capacity (try %d follows)" % (core.span(delay), n + 1)) or not rejoin():
                            break
                        prompt = recover.CAPACITY % core.span(delay)
                        owed = ("capacity", problem["detail"], None)
                        continue
                    if no_room:
                        kind = "capacity"
                        st["error"] = problem["detail"]
                        break
                    if fix_left > 0 and native:
                        fix_left -= 1
                        rounds += 1
                        tries.append(problem["what"])
                        _update(run_id, activity="the %s failed: back to the agent (fix round %d)" % (problem["what"], rounds))
                        prompt = recover.fix_prompt(problem)
                        owed = ("check", problem["detail"], None)
                        continue
                    kind = "check"
                    st["error"] = problem["detail"]
                    break
                tries.append(kind)
                if kind == "empty" and ask_left and native:
                    ask_left -= 1
                    note("attempt", n=n + 1, why="it ended without an answer: asked for the final report")
                    prompt = recover.ANSWER
                    continue
                if kind == "permission" and deny_left and native:
                    # Antigravity may read the video it was given, then open a file in the home folder by
                    # itself; that read was denied and the whole turn ended with no answer. One more turn, told to go without.
                    deny_left -= 1
                    what = ", ".join(st.get("denied") or []) or "an action"
                    note("attempt", n=n + 1, why="it was denied %s and ended without an answer: told to finish without it" % what)
                    prompt = recover.DENIED % what
                    owed = ("permission", st.get("error") or "it was denied %s and gave no answer" % what, st.get("denied"))
                    continue
                if kind == "resume" and native and not run.get("resume") and fresh_left:
                    # A first try may die before the CLI has written its conversation: the next try asks the CLI to
                    # continue it, and the CLI knows no such conversation. Nothing was in it, so the
                    # task starts again as a new conversation; a real earlier conversation (`send`) is never dropped.
                    fresh_left -= 1
                    native = None
                    why = "the CLI kept no conversation of the first try"
                    note("attempt", n=n + 1, why=why + ": the task starts again")
                    prompt = recover.FRESH % why + prompt0
                    continue
                if kind in recover.RETRY and retries > 0:
                    retries -= 1
                    done_before = len([t for t in tries if t in recover.RETRY])
                    waits = [w for w in cfg.get("retry_wait_s") or [] if isinstance(w, (int, float))] or list(recover.BACKOFF)
                    delay = waits[min(done_before - 1, len(waits) - 1)]
                    why = "the connection was lost" if kind == "network" else "the CLI gave no step for %s" % core.span(idle_s)
                    note("attempt", n=n + 1, why=why, wait_s=delay)
                    core.journal("retry", run=run_id, target=run["target"], why=kind, attempt=n + 1)
                    if not pause(delay, "try %d in %s (%s)" % (n + 1, core.span(delay), why)):
                        break
                    if kind == "network" and not recover.online():   # no use starting the CLI into a dead line
                        end = core.now() + int(cfg.get("net_wait_max_s") or 0)
                        aside()                                    # up to half an hour: the slots go to runs that need no network
                        while not flags["cancel"] and core.now() < end and not recover.online():
                            pause(15, "waiting for the network to come back (try %d follows)" % (n + 1))
                        if flags["cancel"] or not rejoin():
                            break
                    prompt = recover.CONTINUE % why if native else recover.FRESH % why + prompt0
                    continue
                if kind == "limit" and run.get("on_limit") == "wait" and limit_waits > 0:
                    until = st.get("limit_reset") or (st.get("limits_seen") or {}).get("resets_at")
                    if isinstance(until, (int, float)) and 0 < until - core.now() <= int(cfg.get("limit_wait_max_s") or 0):
                        limit_waits -= 1
                        registry.note_outcome(run["target"], "limited", until=until, message=st.get("error"), limits_seen=st.get("limits_seen"),
                                              model=run.get("model") or st.get("model"))
                        why = "waiting for the %s limit to reset at %s" % (run["target"], core.local(until))
                        note("attempt", n=n + 1, why=why, wait_s=int(until - core.now()))
                        aside()                                    # a wait of hours holds neither a parallel slot nor the CLI's
                        if not pause(until - core.now() + margin, why) or not rejoin():
                            break
                        why = "the usage limit was reached"
                        prompt = recover.CONTINUE % why if native else recover.FRESH % why + prompt0
                        continue
                break
            if not tracked:
                files = {"note": "none expected: the run had read access"}
            else:
                after = core.tree_snapshot(run["cwd"]) if before is not None else None
                files = core.tree_diff(before, after) if after is not None else {
                    "note": "not followed: the folder holds more than %d files (give the agent a narrower folder with -C)" % core.TREE_CAP}
    except _Stopped:
        pass                                                       # cancelled while it waited: the end below says so
    except core.BridgeError as e:
        st = st or {"text": "", "usage": {}, "session": None, "tools": 0}
        st["status"], st["error"], kind = "failed", e.message, "cli"
    except Exception as e:
        st = st or {"text": "", "usage": {}, "session": None, "tools": 0}
        st["status"], st["error"], kind = "failed", "the bridge worker failed: %s: %s" % (type(e).__name__, e), "cli"
    finally:
        end_child()
        st = st or {"text": "", "usage": {}, "session": None, "tools": 0, "status": None, "error": None}
        if flags["cancel"]:
            state, kind = "cancelled", None
        elif flags["refused"]:
            state, kind = "refused", None
            st["error"], best_text = flags["refused"], ""
        elif kind is None:
            state = st.get("status") or "failed"
        elif kind == "timeout":
            state = "timeout"
            st["error"] = "no result within %s (the time limit of this run)" % core.span(run["timeout_s"])
        elif kind == "limit":
            state = "limited"
        elif kind == "auth":
            state = "auth"
        elif kind == "empty" and owed:                             # the turn that had to make a failure good said nothing
            state, kind = "failed", owed[0]
            st["error"] = owed[1]
            st["denied"] = st.get("denied") or owed[2]
        elif kind == "empty":                                      # asked again and still nothing said
            did = bool(isinstance(files, dict) and any(files.get(k) for k in ("created", "modified", "deleted")))
            best_text = ""                                         # a fragment of an earlier, broken attempt is not this run's answer
            if did and not checked:
                state = "done"                                     # changed files without words stand; the lead reads the files
            else:
                state = "failed"
                st["error"] = ("the CLI ended without an answer, also when asked again%s" % (
                    ": what this run had to prove (check, expect or schema) cannot be judged without one" if checked
                    else ", and changed nothing"))
        else:
            state = "failed"
            if kind == "stalled":
                st["error"] = "the CLI gave no step for %s and was stopped%s" % (
                    core.span(idle_s), " (%d times)" % tries.count("stalled") if tries.count("stalled") > 1 else "")
            elif kind == "network" and not (st.get("error") or "").strip():
                st["error"] = "the CLI could not reach its service"
        if state == "failed" and not (st.get("error") or "").strip():   # a failed run always says why
            st["error"] = recover.last_words(_tail(rd / "stderr.txt"), code)
        if stood is not None and state not in ("cancelled", "refused"):
            # the review's findings went back and no answer to them came: the report that passed is the run's report, not a
            # fragment of the turn that broke. The state stays what that turn ended as: the files may be half changed.
            best_text = stood["text"]
            peered["note"] = ("the author's answer to the review did not pass what the lead asked: the report is the one from before the review"
                              if stood.get("seen") else "the author's answer to the review did not come: the report is the one from before the review")
            if state != "done":
                st["error"] = "after the peer review went back to the author: %s. The report kept is the one that passed before it; the files may have changed since" % (
                    core.clip(st.get("error") or state, 600))
        text = best_text if state != "refused" else ""
        (rd / "result.md").write_text(text + ("\n" if text else ""), encoding="utf-8")
        ended = core.now()
        fields = dict(state=state, ended=ended, duration_s=round(ended - (first["started"] or run["created"]), 1), exit_code=code,
                      usage=usage_sum, usage_last=usage_last, cost_usd=cost, model=run.get("model") or st.get("model"),
                      model_seen=st.get("model"), error=(core.redact(core.clip(st.get("error") or "", 1600)) or None) if state != "done" else None,
                      text_chars=len(text), tools=tools, native_session=native or run.get("native_session"),
                      limit_until=st.get("limit_reset") or ((st.get("limits_seen") or {}).get("resets_at") if state == "limited" else None),
                      denied=st.get("denied") or None, attempts=n, tries=tries or None, fail_kind=kind, check=check,
                      activity=None, last_activity=ended, first_step_s=first.get("step"), check_s=first.get("check_s"),
                      consulted=consulted or None, peered=peered, eyed=eyed or None)
        try:                                                       # what the run cost the Mac: every process the CLI started and waited for
            ru = resource.getrusage(resource.RUSAGE_CHILDREN)
            fields["cpu_s"] = round(ru.ru_utime + ru.ru_stime, 1)
            fields["peak_mb"] = int(ru.ru_maxrss / (1048576.0 if sys.platform == "darwin" else 1024.0))
        except (OSError, ValueError):
            pass
        if files is not None:
            fields["files"] = files
        if state == "done":
            q, sure = recover.asks(text)
            fields.update(asks=q, asks_sure=sure if q else None, blocked=recover.blocked(text))
            if run.get("footer") and run.get("src") != "bench":     # only an agent that was asked for LEARNED lines can propose
                try:                                               # what the agent marked as learned: kept apart for the lead's word
                    fields["proposed_notes"] = [p["id"] for p in notes.propose(dict(run, model=fields["model"]), text)] or None
                except Exception as e:                             # the memory file's trouble must not fail a finished run
                    core.journal("proposals", run=run_id, error=core.clip("%s: %s" % (type(e).__name__, e), 200))
        fields["hint"] = recover.hint(kind, dict(run, **fields), cfg) if kind else None
        fb = run.get("fallback")
        goes_on = bool(fb and not flags["cancel"] and (state in ("limited", "auth") or kind in ("network", "stalled", "account")))
        # Said in the same write as the final state: a lead that waits must not take this run as the end of the task in
        # the moment before the fallback run exists (under load, `wait` could return "limited" with no fallback yet).
        fields["fallback_pending"] = True if goes_on else None
        final = _update(run_id, **fields)
        note("state", state=state, why=kind)
        tok = sum(v for k, v in usage_sum.items() if k in ("input", "output"))
        core.journal("end", run=run_id, session=run["session"], target=run["target"], model=final.get("model"), state=state, why=kind,
                     attempts=n, seconds=final.get("duration_s"), tokens=tok or None)
        try:
            with core.locked("session-meta-" + run["session"]):
                sess = runs.load_session(run["session"]) or {}
                if sess:
                    if final.get("native_session"):
                        sess["native_session"] = final["native_session"]
                    sess["updated"] = ended
                    sess["last_state"] = state
                    sess["model"] = sess.get("model") or final.get("model")
                    runs.save_session(sess)
            if kind == "account":                              # shown on the status line until a run on this target ends well
                registry.note_refusal(run["target"], final.get("model") or run.get("model"), st.get("error"))
            if state in ("done", "limited", "auth"):
                until = st.get("limit_reset") or (st.get("limits_seen") or {}).get("resets_at")
                registry.note_outcome(run["target"], state, until=until, message=st.get("error"), limits_seen=st.get("limits_seen"), model=final.get("model"))
        finally:
            for ctx in reversed(list(held.values())):
                ctx.__exit__(None, None, None)
        if goes_on:
            try:                                                   # the lead named where the task goes when this CLI cannot go on
                attached, context = run.get("attached"), run.get("context_files")
                task = (rd / "prompt.md").read_text(encoding="utf-8")
                given = runs.file_context(attached, context)
                if given and given in task:
                    before, _, after = task.rpartition(given)      # prepare will name the files as the fallback can read them
                    task = before + after
                if run.get("notes_block"):                         # notes chosen for this CLI do not travel to another one
                    task = task.replace(run["notes_block"] + "\n\n", "", 1)
                copy_dir = os.path.realpath(rd / "attach")
                dirs = [d for d in run.get("add_dirs") or [] if os.path.realpath(d) != copy_dir]
                # The access the lead named goes along. Where none was named, the fallback CLI's own default counts, and
                # never more than this run had: a read-only conversation must not come out writing at another CLI, and one
                # CLI's full-access default is not another's.
                most = run.get("access_named") or min(
                    ((cfg["targets"].get(fb["target"]) or {}).get("default_access") or cfg.get("default_access") or "write", run["access"]),
                    key=core.ACCESS.index)
                can = [a for a in core.ACCESS if a in adapters.get(fb["target"], cfg).access_levels
                       and core.ACCESS.index(a) <= core.ACCESS.index(most)]
                if not can:
                    raise core.BridgeError("%s cannot be held to %s access, the most this task may have there: it did not go there" % (
                        fb["target"], most))
                if flags["cancel"] or runs.load(run_id).get("fallback_cancelled"):
                    raise core.BridgeError("the run was stopped before its fallback started")
                new = runs.start({"target": fb["target"], "model": fb.get("model"), "access": can[-1], "cwd": run["cwd"],
                                  "effort": runs.fallback_effort(fb, run.get("effort"), cfg), "add_dirs": dirs,
                                  "attach": attached, "images": run.get("images"), "files": context, "schema": run.get("schema"),
                                  "timeout_s": run["timeout_s"], "raw": True, "footer_kept": run.get("footer"),
                                  "no_memory": not run.get("memory"), "kind": run.get("task_kind"), "priority": run.get("priority"),
                                  "handoff": [run_id], "check": run.get("check_cmd"), "expect": run.get("expect"),
                                  "fix_rounds": run.get("fix_rounds"), "retries": run.get("retries"), "idle_s": run.get("idle_s"),
                                  "continues": run_id, "peer": None if peered else run.get("peer"),
                                  "consult": run.get("consult"), "consult_by": run.get("consult_by"),
                                  # the task text it is handed already tells how to ask for a look: the looks left go along
                                  "eye": max(0, int(run.get("eye") or 0) - len(eyed)) if run.get("eye") else None,
                                  "eye_told": bool(run.get("eye") or run.get("eye_told")) or None,
                                  "prompt": recover.FRESH % ("%s could not go on: %s" % (run["target"], kind or state)) + task})
                _update(run_id, fallback_run=new["id"], fallback_pending=None)
                core.journal("fallback", run=run_id, to=new["id"], target=fb["target"], why=kind or state)
                if flags["cancel"] or runs.load(run_id).get("fallback_cancelled"):
                    runs.cancel(new["id"], settle=0)               # the stop came in the moment the fallback run started
            except (core.BridgeError, OSError) as e:
                _update(run_id, fallback_error=core.clip(getattr(e, "message", None) or str(e), 400), fallback_pending=None)
            except BaseException:
                _update(run_id, fallback_error="the bridge stopped before the fallback run started", fallback_pending=None)
                raise
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.stderr.write("usage: _entry.py --worker RUN_ID\n")
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
