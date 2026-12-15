"""Reading what the agents did: who is working right now, the whole record of a run or a session (when it started and
ended, what it was asked, what it answered, which files it changed, how much it used, how to open the same conversation
in the CLI by hand), a session's transcript, a live watch of a run, and totals per CLI."""
import json
import time

from . import brand, core, registry, runs

OPEN_BY_HAND = {"codex": "codex resume %s", "agy": "agy --conversation %s", "claude": "claude --resume %s",
                "gemini": "gemini --resume %s"}


def _clock(t):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)) if t else "-"


def _first_line(text, n=110):
    return core.clip(" ".join((text or "").split()), n)


def _prompt_of(run_id):
    try:
        return (runs.run_dir(run_id) / "prompt.md").read_text(encoding="utf-8")
    except OSError:
        return ""


def running(settle=True):
    """Every run that is waiting or working now, oldest first. `settle` False reads the records as they are (the
    session-start hook must answer at once and does not stop to settle a run whose worker is gone)."""
    rows = [runs._reap(r) if settle else r for r in runs.list_runs(limit=100000)]
    rows = [r for r in rows if r["state"] in ("queued", "running")]
    rows.sort(key=lambda r: r.get("created") or 0)
    return rows


def running_text(rows):
    if not rows:
        return "(no agent is working now)"
    out = []
    for r in rows:
        since = r.get("started") or r.get("created") or core.now()
        sess = runs.load_session(r.get("session") or "") or {}
        out.append("%s  %-7s %-7s %-22s %s%s  %s  %s" % (
            r["id"], r["state"], r["target"], r.get("model") or "-", r.get("session") or "-",
            " (%s)" % sess["name"] if sess.get("name") else "", core.span(core.now() - since),
            "now: %s" % r["activity"] if r.get("activity") else ("waiting for its turn or a free slot" if r["state"] == "queued" else "")) + (
                "  [%s priority]" % r["priority"] if r["state"] == "queued" and r.get("priority") in ("high", "low") else ""))
    return "\n".join(out)


def _files_text(files):
    if not isinstance(files, dict):
        return "not recorded"
    if files.get("note"):
        return files["note"]
    bits = []
    for k in ("created", "modified", "deleted"):
        if files.get(k):
            bits.append("%s %s" % (k, ", ".join(files[k][:12]) + (" (+%d)" % (len(files[k]) - 12) if len(files[k]) > 12 else "")))
    if files.get("more"):
        bits.append("%d more" % files["more"])
    return "; ".join(bits) or "none"


def _context_text(run):
    u = run.get("usage_last") or run.get("usage") or {}             # the last try's reading: a sum over tries is not the context
    if not isinstance(u.get("input"), (int, float)):
        return None
    win = None
    for m in ((registry.load()["targets"].get(run["target"]) or {}).get("models") or {}).get("items") or []:
        if m.get("id") == run.get("model"):
            win = m.get("context")
    return "%dk%s" % (round(u["input"] / 1000.0), " of %dk" % round(win / 1000.0) if isinstance(win, (int, float)) and win else "")


def show_run(run_id):
    """(record, text) of one run, everything a lead needs to judge it."""
    run = runs.result(run_id)
    sess = runs.load_session(run.get("session") or "") or {}
    prompt = _prompt_of(run["id"])
    run["prompt"] = prompt
    run["open_by_hand"] = (OPEN_BY_HAND.get(run["target"]) or "%s") % run["native_session"] if run.get("native_session") else None
    waited = (run["started"] - run["created"]) if run.get("started") and run.get("created") else None
    lines = [runs.headline(run) + (" | name %s" % sess["name"] if sess.get("name") else ""),
             "created %s | started %s | ended %s%s" % (_clock(run.get("created")), _clock(run.get("started")), _clock(run.get("ended")),
                                                      " | waited %s for its turn" % core.span(waited) if waited and waited >= 2 else ""),
             "access %s | folder %s" % (run.get("access"), core.short(run.get("cwd") or ""))]
    if run.get("agent"):
        lines.append("agent @%s" % run["agent"])
    if run.get("native_session"):
        lines.append("the CLI's own session %s | open it by hand: %s" % (run["native_session"], run["open_by_hand"]))
    u = run.get("usage") or {}
    if u:
        ctx = _context_text(run)
        lines.append("usage: %s%s%s" % (", ".join("%s %s" % (k, v) for k, v in sorted(u.items())),
                                        " | context %s" % ctx if ctx else "",
                                        " | cost $%.4f" % run["cost_usd"] if isinstance(run.get("cost_usd"), (int, float)) else ""))
    lines.append("files changed in the folder: %s" % _files_text(run.get("files")))
    if run.get("error"):
        lines.append("error: %s" % run["error"])
    if run["state"] in ("queued", "running") and run.get("activity"):
        lines.append("now: %s" % run["activity"])
    lines.append("task: %s" % _first_line(prompt, 400))
    if run.get("text"):
        lines.append("answer: %s" % _first_line(run["text"], 700))
    lines.append(f"record: %s (`{brand.COMMAND} result %s` the whole answer, `{brand.COMMAND} log %s` every step)" % (core.short(run["dir"]), run["id"], run["id"]))
    return run, "\n".join(lines)


def show_session(sess):
    """(record, text) of a session: its settings and every turn."""
    turns = []
    for rid in sess.get("turns") or []:
        try:
            r = runs._reap(runs.load(rid))
        except core.BridgeError:
            continue
        r["task"] = _first_line(_prompt_of(rid), 90)
        turns.append(r)
    data = dict(sess, turns_detail=turns)
    data["open_by_hand"] = (OPEN_BY_HAND.get(sess["target"]) or "%s") % sess["native_session"] if sess.get("native_session") else None
    lines = ["session %s%s | %s | %s%s | access %s | folder %s" % (
        sess["id"], " (%s)" % sess["name"] if sess.get("name") else "", sess["target"], sess.get("model") or "the CLI's default",
        " | effort %s" % sess["effort"] if sess.get("effort") else "", sess.get("access"), core.short(sess.get("cwd") or "")),
        "created %s | last turn %s | %d turns | last state %s" % (_clock(sess.get("created")), _clock(sess.get("updated")), len(turns),
                                                                 sess.get("last_state") or "-")]
    if data["open_by_hand"]:
        lines.append("the CLI's own session %s | open it by hand: %s" % (sess["native_session"], data["open_by_hand"]))
    for i, r in enumerate(turns, 1):
        took = core.span(r["duration_s"]) if r.get("duration_s") is not None else "-"
        lines.append("%2d. %s  %-9s %s  %-7s %s" % (i, r["id"], r["state"], _clock(r.get("started") or r.get("created")), took, r["task"]))
    lines.append(f"next turn: {brand.COMMAND} send %s \"...\" | the whole talk: {brand.COMMAND} transcript %s" % (sess["id"], sess["id"]))
    return data, "\n".join(lines)


def transcript(sess):
    """A session as one text: each turn's task and answer, in order."""
    out = ["# Session %s%s: %s %s" % (sess["id"], " (%s)" % sess["name"] if sess.get("name") else "", sess["target"], sess.get("model") or "")]
    for i, rid in enumerate(sess.get("turns") or [], 1):
        try:
            r = runs.result(rid)
        except core.BridgeError:
            continue
        out += ["", "## Turn %d: %s, %s, %s" % (i, rid, r["state"], _clock(r.get("started") or r.get("created"))), "",
                "### Task", "", _prompt_of(rid).strip() or "(no text)", "", "### Answer", "",
                (r.get("text") or "").strip() or "(%s)" % (r.get("error") or "no answer yet")]
    return "\n".join(out) + "\n"


def watch(run_id, write, line_of, timeout=None, poll=0.5):
    """Print a run's events as they come, until it ends or `timeout` seconds pass. Returns the run record."""
    rd = runs.run_dir(run_id)
    offset = 0
    end = None if not timeout else core.now() + timeout
    while True:
        run = runs._reap(runs.load(run_id))
        try:
            with (rd / "events.jsonl").open("rb") as f:
                f.seek(offset)
                for line in f:
                    if not line.endswith(b"\n"):
                        break                                      # the worker may still be writing this line
                    offset += len(line)
                    try:
                        event = json.loads(line.decode("utf-8", "replace"))
                    except ValueError:
                        continue
                    write(line_of(event))
        except FileNotFoundError:
            pass
        if run["state"] in core.TERMINAL or (end is not None and core.now() >= end):
            return run
        time.sleep(poll)


def stats(days=7):
    """Totals per target over the runs of the last `days` days."""
    since = core.now() - days * 86400
    rows = {}
    for r in runs.list_runs(limit=100000):
        if (r.get("created") or 0) < since:
            continue
        t = rows.setdefault(r["target"], {"runs": 0, "done": 0, "not_done": 0, "seconds": 0.0, "input": 0, "output": 0, "states": {}})
        t["runs"] += 1
        t["done" if r["state"] == "done" else "not_done"] += 1
        t["states"][r["state"]] = t["states"].get(r["state"], 0) + 1
        t["seconds"] += r.get("duration_s") or 0
        u = r.get("usage") or {}
        for k in ("input", "output"):
            if isinstance(u.get(k), (int, float)):
                t[k] += u[k]
    lines = ["the last %d days:" % days]
    for name in sorted(rows):
        t = rows[name]
        other = ", ".join("%s %d" % (k, v) for k, v in sorted(t["states"].items()) if k != "done")
        lines.append("%-7s %3d runs, %d done%s | working time %s | tokens in %dk, out %dk" % (
            name, t["runs"], t["done"], " (%s)" % other if other else "", core.span(t["seconds"]), round(t["input"] / 1000.0),
            round(t["output"] / 1000.0)))
    if len(lines) == 1:
        lines.append("(no runs)")
    return {"days": days, "targets": rows}, "\n".join(lines)


def why(run_id):
    """Why a run ended the way it did: its state and cause, what the bridge suggests, each try, the CLI's last error
    lines and the worker's own log. (data, text)"""
    run = runs._reap(runs.load(run_id))
    rd = runs.run_dir(run_id)
    events = core.read_lines(rd / "events.jsonl", tail=600)
    marks = [e for e in events if e.get("kind") in ("error", "attempt", "check", "state")][-10:]

    def tail(name, n):
        try:
            return [core.redact(l) for l in (rd / name).read_text(encoding="utf-8", errors="replace").strip().splitlines()[-n:]]
        except OSError:
            return []

    data = {"id": run["id"], "state": run["state"], "why": run.get("fail_kind"), "hint": run.get("hint"), "error": run.get("error"),
            "attempts": run.get("attempts"), "tries": run.get("tries"), "exit_code": run.get("exit_code"), "denied": run.get("denied"),
            "check": run.get("check"), "asks": run.get("asks"), "blocked": run.get("blocked"), "events": marks,
            "stderr": tail("stderr.txt", 8), "worker_log": tail("worker.log", 6), "dir": str(rd)}
    out = [runs.headline(run)]
    if run["state"] not in core.TERMINAL:
        out.append("it has not ended: %s" % (run.get("activity") or run["state"]))
    elif run["state"] == "done" and not run.get("fail_kind"):
        out.append("it ended with an answer%s" % ("" if not run.get("asks") else ", and the answer asks the lead something: %s" % run["asks"]))
    else:
        out.append("cause: %s" % (run.get("fail_kind") or run["state"]))
    for label, key in (("error", "error"), ("next", "hint")):
        if run.get(key):
            out.append("%s: %s" % (label, run[key]))
    if run.get("tries"):
        out.append("tries: %s (%d starts of the CLI)" % (", then ".join(run["tries"]), run.get("attempts") or 1))
    if run.get("denied"):
        out.append("denied by the CLI: %s" % ", ".join(run["denied"]))
    if (run.get("check") or {}).get("detail"):
        out.append("the lead's check: %s" % run["check"]["detail"])
    if run.get("exit_code") not in (None, 0):
        out.append("the CLI's exit code: %s" % run["exit_code"])
    if marks:
        out.append("last marks in its steps:")
        out += ["  %s %-8s %s" % ((e.get("t") or "")[11:19], e.get("kind"), core.clip(" ".join(str(
            e.get("text") or e.get("why") or e.get("state") or "").split()), 200)) for e in marks]
    for label, key in (("the CLI's last error lines (stderr.txt)", "stderr"), ("the worker's log", "worker_log")):
        if data[key]:
            out.append("%s:" % label)
            out += ["  " + core.clip(l, 240) for l in data[key]]
    out.append("folder: %s" % rd)
    return data, "\n".join(out)


def journal(n=30):
    """The last `n` lines of the bridge's journal (starts, tries, ends, fallbacks). (rows, text)"""
    rows = core.read_lines(core.home() / "journal.jsonl", tail=n)
    lines = []
    for r in rows:
        bits = [str(r.get(k)) for k in ("run", "target", "model", "state", "why") if r.get(k)]
        if r.get("attempts") and r["attempts"] > 1:
            bits.append("%d tries" % r["attempts"])
        if r.get("seconds") is not None:
            bits.append(core.span(r["seconds"]))
        if r.get("to"):
            bits.append("to %s" % r["to"])
        lines.append("%s %-8s %s" % ((r.get("t") or "")[:19].replace("T", " "), r.get("what"), "  ".join(bits)))
    return rows, "\n".join(lines) or "(the journal is empty)"
