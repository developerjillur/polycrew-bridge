"""A review by other model families. The lead names what to review (files, a diff, or what an earlier run changed);
the bridge picks reviewers from houses other than the author's, gives each the same blind brief with read access, and
merges their findings into one list: what two reviewers found independently comes first. The author's own notes and
verdict are never passed on; an author's report is handed over as claims to check."""
import json
import os
import re
import subprocess

from . import brand, adapters, book, core, router, runs

SEVERITIES = ("blocker", "major", "minor")
VERDICTS = ("rework", "fix-first", "ship")           # worst first
DIFF_MAX = 4000000  # separate attachment, not an inline prompt
BRIEF = """You are an independent reviewer. You did not write this work and you owe its author nothing. Answer in English.
Do not change any file.

What to review:
%(what)s
%(focus)s%(claims)s
How to review:
- Read the material itself before you judge. Check every claim you make against the code or text: name the file and the
  line, and say what input or situation breaks it. A doubt you could not confirm is a `minor` finding that says so.
- Look for what is wrong, fragile, unsafe or untested, and for claims the material does not support. Praise is not needed.
- Do not report style or taste unless it hides a fault.

End your answer with one JSON object in a ```json block, in exactly this shape, and nothing after it:
{"verdict": "ship" | "fix-first" | "rework",
 "summary": "two or three sentences",
 "findings": [{"severity": "blocker" | "major" | "minor", "file": "path as given", "line": 0,
               "claim": "what is wrong, in one or two sentences", "breaks": "the input or situation that shows it",
               "fix": "the smallest change that makes it right"}]}
Use "line": 0 when a finding has no single line. An empty findings list is a valid answer when you found nothing."""


def _dir():
    return core.sub("reviews")


def _load(review_id):
    if not re.fullmatch(r"v-[0-9a-f]{4,32}", str(review_id or "")):
        raise core.BridgeError("%r is not a review id (v-...)" % (review_id,), code=2, kind="usage")
    data = core.read_json(_dir() / (review_id + ".json"))
    if not isinstance(data, dict):
        raise core.BridgeError(f"no review %s (see `{brand.COMMAND} review --list`)" % review_id, code=2, kind="usage")
    return data


def recent(limit=10):
    out = [d for d in (core.read_json(p) for p in _dir().glob("v-*.json")) if isinstance(d, dict) and "reviewers" in d and "created" in d]
    out.sort(key=lambda d: d.get("created") or 0, reverse=True)
    return out[:limit]


def _diff(cwd, ref):
    try:
        p = subprocess.run(["git", "-C", cwd, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--end-of-options", ref or "HEAD", "--"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        raise core.BridgeError("git could not make the diff: %s" % e, kind="usage", code=2)
    if p.returncode != 0:
        raise core.BridgeError("git could not make the diff in %s: %s (name the files to review instead)" % (
            core.short(cwd), core.flat(p.stderr.decode("utf-8", "replace"))[:300]), kind="usage", code=2)
    text = p.stdout.decode("utf-8", "replace")
    if not text.strip():
        raise core.BridgeError("the diff against %s is empty: nothing to review" % (ref or "HEAD"), kind="usage", code=2)
    if len(text) > DIFF_MAX:
        raise core.BridgeError("the diff is %d characters, more than one review takes (%d): name the changed files instead" % (
            len(text), DIFF_MAX), kind="usage", code=2)
    return text


def start(paths=None, diff=None, from_run=None, by=None, panel=1, focus=None, rubric=None, cwd=None, author_family=None,
          timeout_s=None, rubric_text=None):
    """Start the reviewers. Returns the review's record; `collect` reads and merges their answers."""
    runs.lead_only("start a review")
    cwd = os.path.realpath(os.path.expanduser(cwd or os.getcwd()))
    rid = core.new_id("v", 8)
    what, claims, attach = [], "", []
    author = author_family
    if from_run:
        src = runs.result(runs.resolve(from_run))
        if src["state"] not in core.TERMINAL:
            raise core.BridgeError("%s is still %s: review it when it has ended" % (src["id"], src["state"]), code=2, kind="usage")
        cwd = src.get("cwd") or cwd
        changed = [f for k in ("created", "modified") for f in ((src.get("files") or {}).get(k) or [])]
        if changed:
            what.append("The files an agent changed in the folder you are in:\n" + "\n".join("- " + f for f in changed[:200]))
        said = (src.get("text") or "").strip()
        if said:
            claims = ("\nThe author's own report follows. These are claims to check against the files, not facts:\n<author-report>\n%s\n"
                      "</author-report>\n" % re.sub(r"(?i)<\s*/?\s*author-report[^>]*>", "[tag removed]", core.cut_told(
                          said, 12000, runs.run_dir(src["id"]) / "result.md", "report")))
        author = author or router.family(src["target"], src.get("model"))
    if diff is not None:
        text = _diff(cwd, diff or None)
        folder = _dir() / rid
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "change.diff").write_text(text, encoding="utf-8")
        attach.append(str(folder / "change.diff"))
        what.append("The change in the attached file change.diff (a git diff against %s). The whole files are in the folder you "
                    "are in: read around each change." % (diff or "HEAD"))
    listed = []
    for p in paths or []:
        full = p if os.path.isabs(os.path.expanduser(p)) else os.path.join(cwd, p)
        if not os.path.exists(os.path.expanduser(full)):
            raise core.BridgeError("%s does not exist" % p, code=2, kind="usage")
        listed.append(p)
    if listed:
        what.append("These files and folders, in the folder you are in:\n" + "\n".join("- " + p for p in listed))
    if not what:
        raise core.BridgeError("name what to review: files or folders, --diff [REF], or --from RUN", code=2, kind="usage")
    focus_text = ""
    if focus:
        focus_text += "\nLook hardest at: %s\n" % focus.strip()
    if rubric_text is not None:
        if rubric or not isinstance(rubric_text, str) or not rubric_text.strip() or len(rubric_text) > 20000:
            raise core.BridgeError("use one rubric file or 1..20000 characters of rubric text", code=2, kind="usage")
        focus_text += "\nThe rubric to judge by:\n%s\n" % rubric_text
    if rubric:
        try:
            with open(os.path.expanduser(rubric), encoding="utf-8") as f:
                focus_text += "\nThe rubric to judge by:\n%s\n" % core.cut_told(
                    f.read(), 20000, os.path.abspath(os.path.expanduser(rubric)), "rubric")
        except (OSError, UnicodeError, ValueError) as e:
            raise core.BridgeError("cannot read the rubric file (%s); use --rubric-text or rubric_text for inline criteria" % type(e).__name__, code=2, kind="usage")
    author = author or "claude"                                    # the lead is a Claude session: its work is the usual subject
    if by:
        picks = []
        for spec in by:
            t, m, e = router.parse(spec)
            t = adapters.resolve(t)                                # another name of a CLI is that CLI
            if router.family_named(t, m) == author:
                raise core.BridgeError("%s is of the author's own family (%s): a review comes from another one (name the real author "
                                       "with --author, or another reviewer with --by)" % (spec, author), code=2, kind="usage")
            picks.append({"target": t, "model": m, "effort": e})
    else:
        plan = router.plan("review", access="read", exclude_family=[author], want=max(1, int(panel or 1)))
        if not plan["choices"]:
            raise core.BridgeError("no reviewer outside the %s family is ready: %s" % (author, "; ".join(plan["passed_over"])),
                                   kind="limited", passed_over=plan["passed_over"])
        picks = [{"target": c["target"], "model": c.get("model"), "effort": c.get("effort"), "why": router.why_of(c)} for c in plan["choices"]]
    brief = BRIEF % {"what": "\n\n".join(what), "focus": focus_text, "claims": claims}
    started = []
    for i, pk in enumerate(picks):
        req = {"target": pk["target"], "model": pk.get("model"), "effort": pk.get("effort"), "access": "read", "cwd": cwd,
               "prompt": brief, "attach": list(attach), "kind": "review", "no_memory": True, "raw": True, "src": "review",
               "name": "%s-%d" % (rid, i + 1), "timeout_s": timeout_s}
        try:
            run = runs.start(req)
            started.append({"run": run["id"], "session": run["session"], "target": run["target"], "model": run.get("model"),
                            "effort": run.get("effort"), "why": pk.get("why")})
        except core.BridgeError as e:
            started.append({"run": None, "target": pk["target"], "model": pk.get("model"), "refused": str(e)})
    if not any(s.get("run") for s in started):
        raise core.BridgeError("no reviewer could start: %s" % "; ".join("%s: %s" % (s["target"], s.get("refused")) for s in started),
                               kind="refused")
    rec = {"id": rid, "created": core.now(), "cwd": cwd, "author_family": author, "from_run": from_run, "diff": diff,
           "paths": listed, "focus": focus, "reviewers": started}
    core.write_json(_dir() / (rid + ".json"), rec)
    core.journal("review", review=rid, reviewers=[s["target"] for s in started if s.get("run")], author=author)
    return rec


def find_json(text, shaped):
    """The last JSON object in an answer that `shaped` accepts, however it was wrapped. None when there is none."""
    text = (text or "")[:400000]
    tries = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S | re.I)[::-1]
    for t in tries:
        try:
            got = json.loads(t)
        except (ValueError, RecursionError):
            continue
        if shaped(got):
            return got
    dec = json.JSONDecoder()
    for m in list(re.finditer(r"\{\s*\"", text))[-60:][::-1]:      # an object somewhere in prose that also uses braces
        try:
            got = dec.raw_decode(text, m.start())[0]
        except (ValueError, RecursionError):
            continue
        if shaped(got):
            return got
    return None


def parse_answer(text):
    """The reviewer's JSON object. None when the answer holds none in the asked shape."""
    return find_json(text, _shaped)


def _note_unusable(run_id):
    """Once per run: the book learns that this reviewer's answer could not be read as a review."""
    with core.locked("run-" + run_id):
        cur = runs.load(run_id)
        if cur.get("unusable_noted"):
            return
        cur["unusable_noted"] = True
        runs.save(cur)
    book.unusable(run_id, "a review that is not in the asked shape")


def brief_for(changed, said, focus=None, whole=None):
    """The blind brief for one agent's work that is still open: the files it changed and its own answer, as claims.
    `whole` is the file that holds the answer in full, named where the answer is cut here."""
    what = ("The files an agent changed in the folder you are in (a deleted one is named as such):\n" + "\n".join("- " + f for f in changed[:200]) if changed
            else "An agent's answer, given below. It changed no files: check what it says against the files in the folder you are in.")
    claims = ("\nThe author's own report follows. These are claims to check against the files, not facts:\n<author-report>\n%s\n"
              "</author-report>\n" % re.sub(r"(?i)<\s*/?\s*author-report[^>]*>", "[tag removed]", core.cut_told(said or "", 12000, whole, "report")))
    return BRIEF % {"what": what, "focus": ("\nLook hardest at: %s\n" % focus.strip()) if focus else "", "claims": claims}


def _shaped(got):
    return isinstance(got, dict) and isinstance(got.get("findings"), list) and got.get("verdict") in VERDICTS


def _words(s):
    return set(w for w in re.findall(r"[a-z_][a-z0-9_]{3,}", (s or "").lower()))


def _same(a, b):
    """Two findings are one when they point at the same place or say the same thing about the same file."""
    pa, pb = (os.path.normpath(str(x.get("file") or "")).lstrip("./") for x in (a, b))
    if os.path.basename(pa) != os.path.basename(pb):
        return False
    if "/" in pa and "/" in pb and not (pa.endswith("/" + pb) or pb.endswith("/" + pa) or pa == pb):
        return False                                               # two files of one name in different folders
    la, lb = a.get("line") or 0, b.get("line") or 0
    wa, wb = _words(a.get("claim")), _words(b.get("claim"))
    share = len(wa & wb) / float(len(wa | wb)) if wa and wb else 0.0
    if pa and la and lb and abs(la - lb) <= 6:                     # near each other, and about the same thing
        return la == lb or share >= 0.12
    return share >= 0.34


def merge(answers):
    """answers: [(reviewer name, parsed answer)]. One list, what several found first, then by severity."""
    merged = []
    for who, got in answers:
        for f in got.get("findings") or []:
            if not isinstance(f, dict) or not str(f.get("claim") or "").strip():
                continue
            f = {"severity": f.get("severity") if f.get("severity") in SEVERITIES else "minor", "file": str(f.get("file") or ""),
                 "line": f.get("line") if isinstance(f.get("line"), int) and not isinstance(f.get("line"), bool) else 0,
                 "claim": core.flat(str(f.get("claim"))), "breaks": core.flat(str(f.get("breaks") or "")),
                 "fix": core.flat(str(f.get("fix") or ""))}
            for m in merged:
                if who not in m["by"] and _same(m, f):
                    m["by"].append(who)
                    m["also"].append({"by": who, "severity": f["severity"], "claim": f["claim"], "breaks": f["breaks"], "fix": f["fix"]})
                    if SEVERITIES.index(f["severity"]) < SEVERITIES.index(m["severity"]):
                        m["severity"] = f["severity"]
                    break
            else:
                merged.append(dict(f, by=[who], also=[]))
    merged.sort(key=lambda m: (-len(m["by"]), SEVERITIES.index(m["severity"]), m["file"], m["line"]))
    return merged


def collect(review_id, wait_s=0, stop=None, on_tick=None):
    """The review as it stands: every reviewer's state, and the merged findings of those that ended with an answer in
    the asked shape."""
    rec = _load(review_id)
    deadline = core.now() + max(0, wait_s or 0)
    answers, states, verdicts, summaries, raw = [], [], [], [], []
    for s in rec["reviewers"]:
        if not s.get("run"):
            states.append({"reviewer": s["target"], "state": "refused", "note": s.get("refused")})
            continue
        left = deadline - core.now()
        if left > 0 and not (stop and stop()):
            runs.wait_some(s["run"], left, stop, on_tick)
        got = runs.result(s["run"])
        if got.get("fallback_run"):
            got = runs.result(got["fallback_run"])
        who = " ".join(x for x in (got["target"], got.get("model")) if x)
        if who in [r["reviewer"] for r in states]:                 # two reviewers of one model are still two
            who += " #%d" % (1 + sum(1 for r in states if r["reviewer"].split(" #")[0] == who))
        row = {"reviewer": who, "run": got["id"], "session": got.get("session"), "state": got["state"], "seconds": got.get("duration_s")}
        if got["state"] in core.TERMINAL:
            runs.mark_seen(got["id"])
            parsed = parse_answer(got.get("text")) if got["state"] == "done" else None
            if parsed:
                answers.append((who, parsed))
                row["findings"] = len(parsed.get("findings") or [])
                row["verdict"] = parsed.get("verdict") if parsed.get("verdict") in VERDICTS else None
                if row["verdict"]:
                    verdicts.append(row["verdict"])
                if parsed.get("summary"):
                    summaries.append((who, core.flat(str(parsed["summary"]))))
            else:
                row["note"] = ("it ended %s%s" % (got["state"], ": " + core.clip(core.flat(got.get("error") or ""), 200) if got.get("error") else "")
                               if got["state"] != "done" else f"its answer is not in the asked shape: read it with `{brand.COMMAND} result %s`" % got["id"])
                raw.append(got["id"])
                if got["state"] == "done" and not got.get("unusable_noted"):
                    _note_unusable(got["id"])
        states.append(row)
    findings = merge(answers)
    done = all(r["state"] in core.TERMINAL or r["state"] == "refused" for r in states)
    verdict = min(verdicts, key=VERDICTS.index) if verdicts else None
    missing = sum(1 for r in states if "findings" not in r)
    if missing and verdict == "ship" and not done:
        verdict = None
    if done and missing and verdict in (None, "ship"):
        verdict = "incomplete"                                     # nobody may read "ship" from a panel that did not all answer
    out = {"id": rec["id"], "done": done, "verdict": verdict, "missing": missing, "reviewers": states, "findings": findings, "summaries": summaries,
           "agreed": sum(1 for f in findings if len(f["by"]) > 1), "cwd": rec["cwd"], "unread": raw}
    if done:
        core.write_json(_dir() / (rec["id"] + ".result.json"), out)
    return out


def text(out):
    lines = ["review %s | %s | verdict: %s | %d findings%s" % (
        out["id"], "ended" if out["done"] else "still working", out["verdict"] or "none yet", len(out["findings"]),
        ", %d found by more than one reviewer" % out["agreed"] if out["agreed"] else "")]
    for r in out["reviewers"]:
        lines.append("  %s: %s%s%s%s" % (r["reviewer"], r["state"], " in %s" % core.span(r["seconds"]) if r.get("seconds") else "",
                                        ", %d findings, says %s" % (r["findings"], r.get("verdict") or "nothing") if "findings" in r else "",
                                        " (%s)" % r["note"] if r.get("note") else ""))
    for who, s in out["summaries"]:
        lines.append("%s: %s" % (who, s))
    for i, f in enumerate(out["findings"], 1):
        where = "%s%s" % (f["file"] or "(no file)", ":%d" % f["line"] if f["line"] else "")
        lines.append("%d. [%s] %s | %s%s" % (i, f["severity"], where, f["claim"], " | found by %d: %s" % (len(f["by"]), ", ".join(f["by"])) if len(f["by"]) > 1 else " | " + f["by"][0]))
        if f["breaks"]:
            lines.append("   breaks: " + f["breaks"])
        if f["fix"]:
            lines.append("   fix: " + f["fix"])
        for o in f["also"]:                                        # the other reviewer's own words: the two may not mean the same thing
            lines.append("   %s says [%s]: %s" % (o["by"], o.get("severity") or "?", o["claim"]))
            for field in ("breaks", "fix"):
                if o.get(field):
                    lines.append("      %s: %s" % (field, o[field]))
    if out["done"] and out.get("missing"):
        lines.append("%d of %d reviewers gave no usable answer: the verdict covers only the others." % (out["missing"], len(out["reviewers"])))
    if not out["done"]:
        lines.append(f"next: {brand.COMMAND} review --show %s --wait 540" % out["id"])
    elif out["findings"]:
        lines.append("Check each finding against the code before you act on it: a reviewer can be wrong. Grade a reviewer's work "
                     f"with `{brand.COMMAND} grade RUN 1-5`: the picker counts it.")
    return "\n".join(lines)
