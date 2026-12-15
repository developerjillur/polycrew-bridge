"""The book: one line per ended run, kept when the run's own folder is pruned. It is what the bridge knows from its own
work about each CLI and model: how often a kind of task ended well, how long it took, what it cost the Mac, and what
the lead thought of the answer. `polycrew stats`, `polycrew pick` and `polycrew profile` read it. Nothing in it is an opinion of the
bridge: every number is counted from runs."""
import re

from . import brand, core

# What a task is, in the lead's words. A closed list, so the book can be grouped by it.
KINDS = ("code", "debug", "review", "plan", "research", "write", "script", "data", "vision", "video", "audio", "image", "browse", "other")
KIND_HELP = ("code (write or change code), debug (find a fault), review (judge work, a second opinion), plan (a design or an approach), "
             "research (find out, with sources), write (prose, a summary, a translation), script (words to be spoken or shown: scripts, "
             "hooks, captions), data (tables, JSON, extraction), vision (read a picture), video (watch a video), audio (listen), "
             "image (make or edit a picture), browse (work in a browser), other")
# A task whose kind the lead did not name is sorted by its words. A guess, and marked as one in the book.
GUESS = (
    ("image", r"image generation tool|\b(make|generate|create|draw|edit)\b[^.\n]{0,40}\b(picture|image|illustration|thumbnail)\b"),
    ("review", r"\b(review|audit|critique|second opinion|find (the )?(bugs|faults|problems)|judge)\b"),
    ("debug", r"\b(debug|traceback|stack trace|failing test|root cause|why does|why is|crash(es|ed)?|bug)\b"),
    ("code", r"\b(implement|refactor|write (a |the )?(function|script|test|class|module|program)|add (a |the )?(flag|command|endpoint|test)|"
             r"fix (the )?(code|function|test)|code|compile|unit tests?)\b"),
    ("plan", r"\b(plan|design|architecture|approach|trade-?offs?|roadmap|steps to)\b"),
    ("browse", r"\b(browser|open (the |this )?(page|site|url|website)|click|log ?in to|https?://)"),
    ("research", r"\b(research|find out|look up|sources?|search the web|what is known|compare (the )?(tools|options|products))\b"),
    ("script", r"\b(script|voice-?over|narration|hook|caption|story|dialogue|lyrics|ad copy)\b"),
    ("data", r"\b(csv|json|spreadsheet|table|parse|extract|dataset|rows?|columns?)\b"),
    ("write", r"\b(write|draft|rewrite|summari[sz]e|translate|explain|describe|email|article|report)\b"),
)
_GUESS = [(k, re.compile(p, re.I)) for k, p in GUESS]
# "Write a script for a reel" is words to be spoken, "write a script in Python" is code: the first is told by what the
# script is for, unless the task also names a programming tool.
SPOKEN = re.compile(r"\b(script|hook|caption|narration)s?\b[^.\n]{0,60}\b(for|of)\b[^.\n]{0,40}\b(reel|video|shorts?|youtube|tiktok|"
                    r"instagram|ad|advert|podcast|voice-?over|episode|film|documentary|drama|tutorial)s?\b|"
                    r"\b(video|reel|youtube|shorts?|voice-?over|podcast|ad|film|documentary|drama)\s+scripts?\b", re.I)
CODEY = re.compile(r"\b(python|bash|shell|zsh|node|javascript|typescript|ffmpeg|regex|cli|function|class|module|compile|unit tests?|"
                   r"\w+\.(py|sh|js|ts|rb|go))\b", re.I)
NOT_QUALITY = ("cancelled", "refused", "limited", "auth")   # ends that say nothing about how well the model works
# ...and neither does a failure of something around the model: the provider had no room, the line dropped, the bridge's
# own worker died. They are counted as trouble of the route (see `recovered`, the journal), not as bad work.
NOT_QUALITY_WHY = ("capacity", "network", "crashed")
HELPER_SRC = ("bench", "council", "peer", "review", "consult", "script")   # runs nobody read as work: half a run each until graded
UNCHECKED = 0.8                                                # a "done" that no check and no grade stands behind


def guess_kind(prompt, attached=(), needs=()):
    """The kind of a task from what it carries and what it says. A file to watch or hear decides first."""
    kinds = set(core.media_kind(str(p)) for p in attached or ())
    needs = set(needs or ())
    if "make-image" in needs:
        return "image"
    head = (prompt or "")[:4000]
    if "image" in kinds and _GUESS[0][1].search(head):
        return "image"
    for media, kind in (("video", "video"), ("audio", "audio"), ("image", "vision")):
        if media in kinds or media in needs:
            return kind
    if SPOKEN.search(head) and not CODEY.search(head):
        return "script"
    for kind, rx in _GUESS:
        if rx.search(head):
            return "code" if kind == "script" and CODEY.search(head) else kind    # "a Python script" is a program
    return "other"


def _path():
    return core.home() / "book.jsonl"


def row_of(run):
    u = run.get("usage") or {}
    check = run.get("check") or {}
    started, created = run.get("started"), run.get("created")
    return {"t": core.iso(run.get("ended") or core.now()), "ended": run.get("ended") or core.now(), "run": run["id"],
            "session": run.get("session"), "target": run["target"], "model": run.get("model") or run.get("model_seen"),
            "effort": run.get("effort"), "kind": run.get("task_kind") or "other", "kind_src": run.get("task_kind_src") or "guessed",
            "access": run.get("access"), "agent": run.get("agent"), "src": run.get("src"), "state": run.get("state"),
            "why": run.get("fail_kind"), "attempts": run.get("attempts"), "tries": run.get("tries"),
            "seconds": run.get("duration_s"), "queue_s": round(started - created, 1) if started and created else None,
            "first_step_s": run.get("first_step_s"), "in": u.get("input"), "out": u.get("output"), "tools": run.get("tools"),
            "check": check.get("passed") if check else None, "rounds": check.get("rounds") if check else None,
            "cpu_s": run.get("cpu_s"), "peak_mb": run.get("peak_mb"), "asks": bool(run.get("asks")) or None,
            "blocked": bool(run.get("blocked")) or None}


def _lines():
    return [r for r in core.read_lines(_path()) if isinstance(r, dict)]


def sync():
    """Write a line for every ended run that has none yet. Called before the book is read and before runs are pruned, so
    a run that ended in any way (its worker, a reaped orphan, a cancel) is counted once."""
    from . import runs
    with core.locked("book"):
        have = set(r.get("run") for r in _lines() if not r.get("what"))
        added = 0
        for d in core.sub("runs").glob("r-*"):                     # only a run the book has not seen is opened
            if d.name in have:
                continue
            run = core.read_json(d / "run.json")
            if not isinstance(run, dict) or run.get("id") != d.name or run.get("state") not in core.TERMINAL or (
                    run.get("fallback_pending") and core.now() - (run.get("ended") or 0) < 300):
                continue
            row = row_of(run)
            if not row.get("model"):                               # the CLI ran its default and did not name it: named now, once
                row["model"], row["model_src"] = _default_model(row["target"]), "default"
            core.append_line(_path(), row)
            added += 1
        lines = _lines()                                           # rows from before 0.5.0 wrote no model: pinned once, at first sight
        pinned = set(r.get("run") for r in lines if r.get("what") == "model")
        for r in lines:
            if not r.get("what") and not r.get("model") and r.get("run") not in pinned and _default_model(r.get("target")):
                core.append_line(_path(), {"what": "model", "t": core.iso(), "run": r["run"], "model": _default_model(r["target"])})
    return added


def _default_model(target):
    from . import registry
    return registry.preferred(target)[0]


def grade(run_id, value, note=None, kind=None):
    """The lead's own mark for an answer it has checked: 1 (useless) to 5 (as good as it gets). The picker counts it."""
    from . import runs
    runs.lead_only("grade a run")
    run = runs.load(runs.resolve(run_id))
    if run.get("state") not in core.TERMINAL:
        raise core.BridgeError("%s is still %s: grade it when it has ended" % (run["id"], run.get("state")), code=2, kind="usage")
    try:
        value = int(value)
    except (TypeError, ValueError):
        value = 0
    if not 1 <= value <= 5:
        raise core.BridgeError("a grade is a whole number from 1 (useless) to 5 (as good as it gets)", code=2, kind="usage")
    if kind and kind not in KINDS:
        raise core.BridgeError("a task's kind is one of %s, not %r" % (", ".join(KINDS), kind), code=2, kind="usage")
    sync()
    with core.locked("book"):
        core.append_line(_path(), {"what": "grade", "t": core.iso(), "run": run["id"], "grade": value, "kind": kind or None,
                                   "note": core.clip(core.flat(note or ""), 300) or None})
    return {"run": run["id"], "grade": value, "target": run["target"], "model": run.get("model"), "kind": kind or run.get("task_kind")}


def grade_any(key, value, note=None, kind=None):
    """`grade` for what a lead names after its work: a run, a session, or a review (v-...), whose mark goes to each
    reviewer's run. A lead that graded the review it had just read by the review's id was told no such run
    exists; the mark was lost. A council's members did different work, so they are graded one by one."""
    key = (key or "").strip()
    if key.startswith("v-"):
        from . import review
        rec = review._load(key)
        ids = [x["run"] for x in rec.get("reviewers") or [] if x.get("run")]
        if not ids:
            raise core.BridgeError("review %s has no reviewer run to grade" % key, code=2, kind="usage")
        from . import runs
        late = [rid for rid in ids if runs.load(runs.resolve(rid)).get("state") not in core.TERMINAL]
        if late:                                                   # all or none: a mark for half a review would read as the whole review's
            raise core.BridgeError("review %s is still running (%s): grade it when every reviewer has ended; nothing was graded" % (
                key, ", ".join(late)), code=2, kind="usage")
        return [grade(rid, value, note, kind or "review") for rid in ids]
    if key.startswith("k-"):
        from . import council
        rec = council._load(key)
        seats = ", ".join("%s %s %s" % (m.get("letter"), m.get("target"), (m.get("runs") or ["no run"])[-1]) for m in rec.get("members") or [])
        raise core.BridgeError(f"a council's members are graded one by one, each for its own answer: {brand.COMMAND} grade RUN GRADE (%s)" % seats,
                               code=2, kind="usage")
    return [grade(key, value, note, kind)]


def bench_mark(run_id, passed, score, task):
    """A bench task's verdict on a run: it stands in the book as the run's check."""
    with core.locked("book"):
        core.append_line(_path(), {"what": "bench", "t": core.iso(), "run": run_id, "passed": bool(passed), "score": round(float(score), 2), "task": task})


def bench_void(run_id, why):
    """A bench verdict that was the task's own fault (a check that could not judge the answer): the run leaves the tables."""
    with core.locked("book"):
        core.append_line(_path(), {"what": "bench", "t": core.iso(), "run": run_id, "void": True, "why": core.clip(why or "", 300)})


def rows(days=None, kind=None, src=None):
    """The book's runs, newest last, each with the lead's last grade where one was given."""
    sync()
    since = core.now() - days * 86400 if days else 0
    grades, out = {}, []
    lines = _lines()
    pins = dict((r.get("run"), r.get("model")) for r in lines if r.get("what") == "model")
    for r in lines:
        if not r.get("what") and not r.get("model"):               # named when the book first saw it, never by today's default
            r["model"] = pins.get(r.get("run"))
    for r in lines:
        if r.get("what") == "grade":
            grades[r.get("run")] = dict(grades.get(r.get("run")) or {}, **dict((k, v) for k, v in r.items() if v is not None))
    marks = dict((r.get("run"), r) for r in lines if r.get("what") == "bench")
    bad = dict((r.get("run"), r.get("why")) for r in lines if r.get("what") == "unusable")
    for r in lines:
        if r.get("what"):
            continue
        if r["run"] in bad and r.get("check") is None:
            r["check"], r["unusable"] = False, bad[r["run"]] or "its answer could not be used"
        if r["run"] in marks and marks[r["run"]].get("void"):
            continue                                              # the task misjudged it: no evidence either way
        if r.get("src") == "bench" and r["run"] not in marks:
            continue                                              # ended, not judged yet: "done" alone would count a wrong answer as good
        if r["run"] in marks:
            r["check"], r["bench_task"], r["bench_score"] = marks[r["run"]].get("passed"), marks[r["run"]].get("task"), marks[r["run"]].get("score")
        g = grades.get(r["run"])
        if g:                                                      # the lead's word on a run: its mark, and its kind where the guess was wrong
            r["grade"], r["grade_note"] = g.get("grade"), g.get("note")
            if g.get("kind"):
                r["kind"], r["kind_src"] = g["kind"], "named"
        if (r.get("ended") or 0) >= since and (not kind or r.get("kind") == kind) and (src is None or (r.get("src") or "") == src):
            out.append(r)
    return out


def _mid(values, share=0.5):
    values = sorted(v for v in values if isinstance(v, (int, float)))
    if not values:
        return None
    if share == 0.5 and len(values) % 2 == 0:
        return round((values[len(values) // 2 - 1] + values[len(values) // 2]) / 2.0, 1)
    return values[min(len(values) - 1, int(share * (len(values) - 1) + 0.5))]


def judged(r):
    """True (it ended well), False (it did not), None (the end says nothing about the model: a limit, a cancel)."""
    if r.get("blocked") and not r.get("grade") and r.get("check") is None:
        return None
    if r.get("state") in NOT_QUALITY or (r.get("state") != "done" and r.get("why") in NOT_QUALITY_WHY):
        return None
    return r.get("state") == "done" and r.get("check") is not False


GRADE_VALUE = {5: 1.0, 4: 0.9, 3: 0.6, 2: 0.3, 1: 0.0}             # the lead's grade is that run's worth


def value(r):
    """What one run counts for, 0 to 1; None when its end says nothing about the model. The lead's grade decides; without
    one a passed check is 1, and a "done" nobody checked is less than a checked grade of 4: a model must not rise above
    the ones the lead looked at by never being looked at."""
    m = judged(r)
    if m is None:
        return None
    if r.get("grade"):
        return GRADE_VALUE.get(int(round(r["grade"])), 0.6)
    if not m:
        return 0.0
    return 1.0 if r.get("check") is True and r.get("src") != "bench" else UNCHECKED


def weight(r):
    """How much one run weighs as evidence: a bench task (a floor about time and cost) or a helper's answer (a council
    seat, a review, a peer's reading) is half a run until the lead grades it."""
    return 1.0 if r.get("grade") or r.get("src") not in HELPER_SRC else 0.5


def unusable(run_id, why):
    """Say in the book that a helper's answer could not be used (not in the asked shape, no answer): the run is not a
    good one, whatever its state says."""
    with core.locked("book"):
        core.append_line(_path(), {"what": "unusable", "t": core.iso(), "run": run_id, "why": core.clip(core.flat(why or ""), 200)})


def summary(group):
    """What a set of the book's runs says, in numbers."""
    marks = [judged(r) for r in group]
    counted = [m for m in marks if m is not None]
    checked = [r for r in group if r.get("check") is not None]
    graded = [r["grade"] for r in group if r.get("grade") and judged(r) is not None]
    good = sum(1 for m in counted if m)
    n = len(counted)
    # The lower end of what the share of good ends could be: three out of three counts for less than thirty out of thirty.
    low, worth = 0.0, None
    heavy = sum(weight(r) for r in group if judged(r) is not None)
    if n:                                                          # a grade weighs as the one run it is on, never as a share of the score
        worth = sum(value(r) * weight(r) for r in group if judged(r) is not None) / float(heavy)
        p, z, n = worth, 1.0, heavy
        low = (p + z * z / (2 * n) - z * ((p * (1 - p) + z * z / (4 * n)) / n) ** 0.5) / (1 + z * z / n)
    score = low
    return {"runs": len(group), "counted": len(counted), "weight": round(heavy, 1), "good": good,
            "unchecked": sum(1 for r in group if judged(r) and r.get("check") is None and not r.get("grade")), "limited": sum(1 for r in group if r.get("state") in ("limited", "auth")),
            "checked": len(checked), "check_passed": sum(1 for r in checked if r.get("check")),
            "recovered": sum(1 for r in group if r.get("tries")), "asked": sum(1 for r in group if r.get("asks")),
            "seconds_mid": _mid(r.get("seconds") for r in group if judged(r)), "seconds_p90": _mid((r.get("seconds") for r in group if judged(r)), 0.9),
            "first_step_mid": _mid(r.get("first_step_s") for r in group), "queue_mid": _mid(r.get("queue_s") for r in group),
            "in": sum(r.get("in") or 0 for r in group), "out": sum(r.get("out") or 0 for r in group),
            "cpu_mid": _mid(r.get("cpu_s") for r in group), "peak_mid": _mid(r.get("peak_mb") for r in group),
            "grades": len(graded), "grade": round(sum(graded) / float(len(graded)), 2) if graded else None,
            "score": round(score, 3), "worth": round(worth, 3) if worth is not None else None, "last": max((r.get("ended") or 0) for r in group) if group else None}


BY = {"target": ("target",), "model": ("target", "model"), "effort": ("target", "model", "effort"), "kind": ("kind",),
      "kind-model": ("kind", "target", "model"), "agent": ("agent",)}


def table(days=30, by="model", kind=None, src=None):
    keys = BY.get(by)
    if not keys:
        raise core.BridgeError("group by one of %s, not %r" % (", ".join(sorted(BY)), by), code=2, kind="usage")
    groups = {}
    for r in rows(days, kind, src):
        if by == "agent" and not r.get("agent"):
            continue
        groups.setdefault(tuple(str(r.get(k) or "-") for k in keys), []).append(r)
    out = [dict(dict(zip(keys, key)), **summary(g)) for key, g in groups.items()]
    out.sort(key=lambda g: (-g["score"], -g["runs"]) if kind else tuple(str(g[k]) for k in keys))
    return out


def _tok(n):
    return "%.1fM" % (n / 1e6) if n >= 1e6 else "%dk" % round(n / 1000.0)


def table_text(groups, days, by, kind=None):
    keys = BY[by]
    head = "the last %d days%s, by %s (%d groups):" % (days, ", %s tasks" % kind if kind else "", by.replace("-", " and "), len(groups))
    if not groups:
        return head + "\n(no runs)"
    names = [" ".join(str(g[k]) for k in keys) for g in groups]
    wide = max(len(n) for n in names)
    lines = [head, "%-*s  runs  good  checks  grade   time mid/p90   first step  queue  tokens in/out  cpu   peak" % (wide, "")]
    for name, g in zip(names, groups):
        lines.append("%-*s  %4d  %4s  %6s  %-6s  %-13s  %-10s  %-5s  %-13s  %-4s  %s" % (
            wide, name, g["runs"],
            "%d/%d" % (g["good"], g["counted"]) if g["counted"] else "-",
            "%d/%d" % (g["check_passed"], g["checked"]) if g["checked"] else "-",
            "%.1f(%d)" % (g["grade"], g["grades"]) if g["grades"] else "-",
            "%s/%s" % (core.span(g["seconds_mid"]), core.span(g["seconds_p90"])) if g["seconds_mid"] is not None else "-",
            core.span(g["first_step_mid"]) if g["first_step_mid"] is not None else "-",
            core.span(g["queue_mid"]) if g["queue_mid"] is not None else "-",
            "%s/%s" % (_tok(g["in"]), _tok(g["out"])),
            "%ds" % g["cpu_mid"] if g["cpu_mid"] is not None else "-",
            "%dMB" % g["peak_mid"] if g["peak_mid"] is not None else "-"))
    lines.append("good: ended done and passed the lead's check where one ran (limits, sign-outs and cancels are not counted). "
                 f"grade: the lead's own marks, 1 to 5 (`{brand.COMMAND} grade RUN N`). cpu and peak: the CLI's processor seconds and its largest process.")
    return "\n".join(lines)


def evidence(kind, target, model=None, days=90):
    """What the book holds for one CLI (and model) on one kind of task. None when it holds nothing."""
    group = [r for r in rows(days, kind) if r.get("target") == target and (not model or r.get("model") == model)]
    return summary(group) if group else None


def profile(run_id):
    """Where one run's time went: waiting to start, the CLI's first step, its steps, the waits of a recovery, the check."""
    from . import runs
    run = runs.load(runs.resolve(run_id))
    events = [e for e in core.read_lines(runs.run_dir(run["id"]) / "events.jsonl") if isinstance(e, dict) and e.get("t")]

    def at(e):
        import calendar
        import time
        try:
            return calendar.timegm(time.strptime(e["t"], "%Y-%m-%dT%H:%M:%SZ"))
        except (ValueError, TypeError):
            return None

    tools, gaps, waits, prev = {}, [], 0, None
    for e in events:
        t = at(e)
        if e.get("kind") == "tool":
            tools[e.get("name") or "?"] = tools.get(e.get("name") or "?", 0) + 1
        if e.get("kind") == "attempt" and e.get("wait_s"):
            waits += e["wait_s"]
        if prev and t is not None and prev[0] is not None and e.get("kind") != "attempt" and prev[1].get("kind") != "attempt":
            what = prev[1]
            label = what.get("name") or what.get("kind") or "step"
            if what.get("detail"):
                label += " " + core.clip(core.flat(what["detail"]), 70)
            gaps.append((t - prev[0], label))
        prev = (t, e)
    gaps.sort(key=lambda g: -g[0])
    created, started, ended = run.get("created"), run.get("started"), run.get("ended")
    data = {"run": run["id"], "target": run["target"], "model": run.get("model"), "effort": run.get("effort"),
            "kind": run.get("task_kind"), "state": run.get("state"),
            "queue_s": round(started - created, 1) if started and created else None,
            "first_step_s": run.get("first_step_s"), "seconds": run.get("duration_s"), "attempts": run.get("attempts"),
            "tries": run.get("tries"), "recovery_wait_s": waits or None, "tools": tools, "tool_calls": sum(tools.values()),
            "slowest": [{"seconds": g[0], "after": g[1]} for g in gaps[:3] if g[0] > 0], "check": run.get("check"),
            "check_s": run.get("check_s"), "usage": run.get("usage"), "cpu_s": run.get("cpu_s"), "peak_mb": run.get("peak_mb"),
            "prompt_chars": run.get("prompt_chars"), "answer_chars": run.get("text_chars")}
    name = " ".join(str(x) for x in (run["target"], run.get("model"), run.get("effort")) if x)
    lines = ["run %s | %s | %s | %s%s" % (run["id"], name, run.get("task_kind") or "kind not set", run.get("state"),
                                         " in %s" % core.span(run["duration_s"]) if run.get("duration_s") is not None else "")]

    def row(label, value, more=""):
        lines.append("%-14s %-9s %s" % (label, value, more))

    if data["queue_s"] is not None:
        row("queued", core.span(data["queue_s"]), "from the request to the CLI's start (a busy Mac starts one run at a time)")
    if data["first_step_s"] is not None:
        row("first step", core.span(data["first_step_s"]), "from the CLI's start to its first sign of work")
    if ended and started:
        work = max(0, (ended - started) - (waits or 0) - (run.get("check_s") or 0))
        row("working", core.span(work), "%d tool calls%s" % (data["tool_calls"], ": " + ", ".join(
            "%s %d" % kv for kv in sorted(tools.items(), key=lambda kv: -kv[1])[:6]) if tools else ""))
    for g in data["slowest"]:
        row("  slow step", core.span(g["seconds"]), "after " + g["after"])
    if run.get("tries"):
        row("recovery", core.span(waits) if waits else "-", "%d tries: %s" % (run.get("attempts") or 1, ", ".join(run["tries"])))
    if run.get("check"):
        row("check", core.span(run["check_s"]) if run.get("check_s") is not None else "-",
            "passed" if run["check"].get("passed") else "failed (%s)" % run["check"].get("what"))
    u = run.get("usage") or {}
    if u:
        row("tokens", "", "in %s, out %s%s" % (_tok(u.get("input") or 0), _tok(u.get("output") or 0),
                                              ", cached %s" % _tok(u["cached"]) if u.get("cached") else ""))
    if run.get("cpu_s") is not None:
        row("the Mac", "", "%s processor seconds, largest process %s MB" % (run["cpu_s"], run.get("peak_mb") or "?"))
    row("task, answer", "", "%s characters in, %s out" % (run.get("prompt_chars") or 0, run.get("text_chars") or 0))
    return data, "\n".join(lines)
