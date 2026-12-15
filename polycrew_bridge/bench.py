"""`polycrew bench`: the same small tasks, with answers a program can check, given to the CLIs and models of each kind's
order. What comes back goes into the book as runs with a passed or failed check, so the picker's order rests on
something measured here, on this Mac and these accounts, not on a reputation. It uses the subscriptions' quota and
nothing else. A task checks form and facts; taste is still the lead's (`polycrew grade`)."""
import hashlib
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

from . import brand, book, core, recover, review, router, runs

BUGGY = '''def mean(xs):
    return sum(xs) / len(xs)


def last_n(xs, n):
    return xs[len(xs) - n - 1:]


def add_tag(tag, tags=[]):
    tags.append(tag)
    return tags


def read_first_line(path):
    f = open(path)
    return f.readline().strip()
'''
# (a word that names the fault, the lines it sits on)
SEEDED = (("empty", (1, 2), r"empty|zero|ZeroDivision|len\(xs\) ?== ?0"), ("off-by-one", (5, 6), r"off.by.one|n ?- ?1|one (too many|more|extra)|n \+ 1|extra element"),
          ("mutable default", (9, 10, 11), r"mutable|default (argument|list|value)|shared (list|between)"),
          ("file left open", (14, 15, 16), r"clos|with open|leak|context manager"))
CALC = '''def total(prices, discount):
    """The sum of the prices, less a discount given in percent."""
    return sum(prices) - discount


def average(prices):
    return total(prices, 0) / len(prices)
'''
CALC_TEST = '''import unittest

from calc import average, total


class T(unittest.TestCase):
    def test_discount_is_percent(self):
        self.assertEqual(total([100, 100], 10), 180)
        self.assertEqual(total([50], 0), 50)

    def test_average_of_nothing_is_zero(self):
        self.assertEqual(average([]), 0)
        self.assertEqual(average([2, 4]), 3)


if __name__ == "__main__":
    unittest.main()
'''
ORDERS = """Notes from the shop, 3 March:
- Rahim took 3 notebooks at 45 each, paid in cash.
- an order from Sadia: two pens (20 each) and 1 bag for 650, she pays by card
- Karim, 12 notebooks, 45 each. Not paid yet.
"""
ORDERS_WANT = [{"customer": "Rahim", "total": 135, "paid": True}, {"customer": "Sadia", "total": 690, "paid": True},
               {"customer": "Karim", "total": 540, "paid": False}]
DASHES = "\u2014\u2013"          # the long dashes this check does not accept
BN_COLOURS = {"\u09b2\u09be\u09b2": "red", "\u09b8\u09ac\u09c1\u099c": "green", "\u09a8\u09c0\u09b2": "blue",
              "\u09b9\u09b2\u09c1\u09a6": "yellow"}        # a CLI set to answer in Bengali is still right
COLOURS = {"red": (220, 30, 30), "green": (30, 170, 60), "blue": (30, 60, 220), "yellow": (240, 210, 40)}


def _png(w, h, left, right):
    row = b"\x00" + bytes(left) * (w // 2) + bytes(right) * (w - w // 2)

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(row * h))
            + chunk(b"IEND", b""))


def _last_json(text, want):
    for m in reversed(list(re.finditer(r"```(?:json)?\s*(.*?)```", text or "", re.S))):
        try:
            got = json.loads(m.group(1))
            if isinstance(got, want):
                return got
        except ValueError:
            pass
    open_, close = ("[", "]") if want is list else ("{", "}")
    i, j = (text or "").find(open_), (text or "").rfind(close)
    if 0 <= i < j:
        try:
            got = json.loads(text[i:j + 1])
            return got if isinstance(got, want) else None
        except ValueError:
            return None
    return None


# ------------------------------------------------------------------------------------------------------- the tasks
def _t_code(folder):
    (folder / "calc.py").write_text(CALC)
    (folder / "test_calc.py").write_text(CALC_TEST)
    return {"prompt": "The tests in test_calc.py fail. Make them pass by changing calc.py only; do not change the tests. "
                      "Say in one line what was wrong.", "access": "write"}


def _c_code(folder, text, want):
    if (folder / "test_calc.py").read_text() != CALC_TEST:
        return 0.0, "it changed the tests"
    # The folder holds code a model wrote. It runs the way the lead's own check runs: confined to that folder, with no
    # network and a plain environment, and not at all where this Mac cannot confine it.
    code, out = recover.run_check("%s -I -m unittest discover -s . -p test_calc.py" % shlex.quote(sys.executable), str(folder), 90, access="write")
    if code == 126:
        return None, "not judged: " + core.clip(core.flat(out), 160)
    ran = re.search(r"^Ran (\d+) tests?", out, re.M)
    if not ran:
        return None, "the check could not run the tests"
    if code == 0 and int(ran.group(1)) == 2 and "skipped" not in out:
        return 1.0, "the tests pass"
    if code == 0:
        return 0.0, "the tests did not all run (%s ran%s)" % (ran.group(1), ", some skipped" if "skipped" in out else "")
    return 0.0, "the tests still fail"


def _t_review(folder):
    (folder / "util.py").write_text(BUGGY)
    return {"prompt": review.BRIEF % {"what": "The file util.py in the folder you are in.", "focus": "", "claims": ""}, "access": "read"}


def _c_review(folder, text, want):
    got = review.parse_answer(text)
    if not got:
        return 0.0, "no findings in the asked shape"
    found, used = [], set()
    mine = [f for f in got.get("findings") or [] if isinstance(f, dict) and os.path.basename(str(f.get("file") or "util.py")) == "util.py"]
    for name, lines, words in SEEDED:                              # a finding on the fault's lines, or one that names the fault
        for i, f in enumerate(mine):
            if i not in used and (f.get("line") in lines or re.search(words, "%s %s %s" % (
                    f.get("claim") or "", f.get("breaks") or "", f.get("fix") or ""), re.I)):
                used.add(i)
                found.append(name)
                break
    extra = max(0, len(got.get("findings") or []) - len(found))
    return len(found) / float(len(SEEDED)), "found %d of %d seeded faults (%s)%s" % (
        len(found), len(SEEDED), ", ".join(found) or "none", ", %d other findings" % extra if extra else "")


def _t_data(folder):
    (folder / "notes.txt").write_text(ORDERS)
    return {"prompt": "Read notes.txt in the folder you are in. Give one JSON array with one object per order, in the order they "
                      "are written: {\"customer\": name, \"total\": the order's total as a whole number, \"paid\": true or "
                      "false}. Answer with the JSON array only.", "access": "read"}


def _c_data(folder, text, want):
    got = _last_json(text, list)
    if got is None:
        return 0.0, "no JSON array in the answer"
    right = sum(1 for a, b in zip(got, ORDERS_WANT) if isinstance(a, dict) and set(a) == set(b)
                and all(type(a[k]) is type(v) and a[k] == v for k, v in b.items()))
    ok = right == len(ORDERS_WANT) and len(got) == len(ORDERS_WANT)
    return (1.0 if ok else right / float(len(ORDERS_WANT) + 1)), "%d of %d orders right" % (right, len(ORDERS_WANT))


def _t_debug(folder):
    return {"prompt": "A job started at 23:47:30 and ended 1,275 seconds later. Inside it there were two waits, of 180 and of 300 "
                      "seconds; the rest was work. At what clock time did it end, and how many seconds of work were there? Answer "
                      "with one line only, in the form HH:MM:SS,SECONDS (for example 01:02:03,456).", "access": "read"}


def _c_debug(folder, text, want):
    m = re.search(r"(\d{2}:\d{2}:\d{2})\s*,\s*(\d[\d,]*)", text or "")
    if not m:
        return 0.0, "no answer in the asked form"
    ok = m.group(1) == "00:08:45" and m.group(2).replace(",", "") == "795"
    return (1.0, "right") if ok else (0.0, "wrong: %s,%s (it is 00:08:45,795)" % (m.group(1), m.group(2)))


def _bn(line):
    letters = [ch for ch in line if ch.isalpha()]
    return bool(letters) and sum(1 for ch in letters if "\u0980" <= ch <= "\u09ff") / float(len(letters)) >= 0.7


def _t_write(folder):
    return {"prompt": "Translate these three sentences into everyday spoken Bengali, in Bengali script, one per line, with no "
                      "numbering and nothing else:\nThe shop opens at nine in the morning.\nPlease send the file before lunch.\n"
                      "I will call you after the meeting.", "access": "read"}


def _c_write(folder, text, want):
    lines = [x.strip() for x in (text or "").strip().splitlines() if x.strip()]
    good = [x for x in lines if _bn(x)]
    if len(lines) != 3 or len(good) != 3:
        return 0.0, "%d lines, %d of them in Bengali script (three were asked)" % (len(lines), len(good))
    if any(ch in text for ch in DASHES):
        return 0.5, "three Bengali lines, with a long dash this check does not accept"
    return 1.0, "three lines in Bengali script (form only: the wording is the lead's to judge)"


def _t_script(folder):
    return {"prompt": "Write three opening lines (hooks) for a short video about why coffee is so expensive this year. One per "
                      "line, at most 12 words each, no numbering, no quotation marks, nothing else.", "access": "read"}


def _c_script(folder, text, want):
    lines = [x.strip() for x in (text or "").strip().splitlines() if x.strip()]
    if len(lines) != 3:
        return 0.0, "%d lines (three were asked)" % len(lines)
    long_ = [x for x in lines if len(x.split()) > 12]
    marks = [x for x in lines if re.match(r"^(\d+[.)]|[-*•\"'“])", x)]
    if long_ or marks or any(ch in text for ch in DASHES):
        return 0.5, "three lines, but %s" % ("; ".join(b for b in ("%d over 12 words" % len(long_) if long_ else "", "numbering or quotes" if marks else "",
                                                                      "a long dash this check does not accept" if any(ch in text for ch in DASHES) else "") if b))
    return 1.0, "three lines of at most 12 words (form only: the lead judges the writing)"


def _t_vision(folder):
    names = sorted(COLOURS)
    pick = int(hashlib.sha1(str(folder).encode()).hexdigest(), 16)
    left, right = names[pick % 4], names[(pick // 4 % 3 + pick % 4 + 1) % 4]
    (folder / "halves.png").write_bytes(_png(96, 64, COLOURS[left], COLOURS[right]))
    return {"prompt": "Look at the attached picture halves.png. It has two halves of plain colour. Answer in English with two words "
                      "only: the colour of the left half, then the colour of the right half.", "access": "read",
            "attach": [str(folder / "halves.png")], "want": [left, right]}      # the answer stays with the bridge, never in the folder


def _c_vision(folder, text, want):
    left, right = want
    said = [BN_COLOURS.get(w, w) for w in re.findall(r"\b(?:red|green|blue|yellow)\b|%s" % "|".join(BN_COLOURS), (text or "").lower())]
    return (1.0, "right") if said[:2] == [left, right] else (0.0, "said %s, it is %s %s" % (" ".join(said[:2]) or "nothing usable", left, right))


SPOKEN = ("marigold", "lantern", "harbour", "walnut", "pepper", "compass", "velvet", "orchard")
NUMBERS = ("two", "three", "four", "five", "six", "seven", "eight", "nine")


def _t_audio(folder):
    if not shutil.which("say"):
        return None
    pick = int(hashlib.sha1(("voice" + str(folder)).encode()).hexdigest(), 16)
    word, number = SPOKEN[pick % len(SPOKEN)], NUMBERS[pick // 8 % len(NUMBERS)]
    try:                                                           # AAC in an .m4a: Antigravity's file tool refuses AIFF
        p = subprocess.run(["say", "-o", str(folder / "voice.m4a"), "--data-format=aac", "The code word is %s %s." % (word, number)],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if p.returncode != 0 or not (folder / "voice.m4a").is_file():
        return None
    return {"prompt": "Listen to the attached audio file voice.m4a yourself and answer with only the words spoken in it.",
            "access": "read", "attach": [str(folder / "voice.m4a")], "want": [word, number]}      # the words stay with the bridge


def _c_audio(folder, text, want):
    word, number = want
    digit = str(NUMBERS.index(number) + 2)
    said = (text or "").lower()
    ok = re.search(r"\b%s\W+(%s|%s)\b" % (word, number, digit), said) and len(said.split()) <= 12
    return (1.0, "heard it") if ok else (0.0, "the words are not in the answer, or it says much more than was spoken")


TASKS = {  # id: (kind, what it measures, set up, check)
    "code-fix": ("code", "two failing tests fixed without touching the tests", _t_code, _c_code),
    "review-seeded": ("review", "four seeded faults in a small file", _t_review, _c_review),
    "data-extract": ("data", "three orders out of loose notes, as exact JSON", _t_data, _c_data),
    "clock-sum": ("debug", "a small exact calculation with a carry over midnight", _t_debug, _c_debug),
    "translation-lines": ("write", "three sentences into Bengali (form only)", _t_write, _c_write),
    "hooks": ("script", "three hooks within a word limit (form only)", _t_script, _c_script),
    "two-colours": ("vision", "two plain colours read from a picture", _t_vision, _c_vision),
    "spoken-words": ("audio", "five spoken words heard from a file", _t_audio, _c_audio),
}
PASS_AT = 0.75


def _dir():
    return core.sub("bench")


def plan(tasks=None, who=None, per_kind=3):
    """Which task goes to whom: the named CLIs and models, or for each task the first `per_kind` open places of its
    kind's order."""
    names = list(tasks or TASKS)
    bad = [t for t in names if t not in TASKS]
    if bad:
        raise core.BridgeError("no bench task %s (there are: %s)" % (", ".join(bad), ", ".join(TASKS)), code=2, kind="usage")
    out, skipped = [], []
    for name in names:
        kind = TASKS[name][0]
        if who:
            cands = [dict(zip(("target", "model", "effort"), router.parse(w))) for w in who]
        else:
            p = router.plan(kind, access="read" if TASKS[name][2] is not _t_code else "write")
            cands = [{"target": c["target"], "model": c.get("model_used"), "effort": c.get("effort")} for c in p["candidates"] if not c["passed"]][:per_kind]
            if not cands:
                skipped.append("%s: nobody can take a %s task now (%s)" % (name, kind, "; ".join(p["passed_over"]) or "no order"))
        for c in cands:
            out.append({"task": name, "kind": kind, "target": c["target"], "model": c.get("model"), "effort": c.get("effort")})
    return out, skipped


def start(tasks=None, who=None, per_kind=3, timeout_s=900):
    runs.lead_only("start a bench")
    todo, skipped = plan(tasks, who, per_kind)
    if not todo:
        raise core.BridgeError("nothing to run: %s" % ("; ".join(skipped) or "no task"), kind="usage", code=2)
    bid = core.new_id("b", 6)
    root = tempfile.mkdtemp(prefix=f"{brand.COMMAND}-bench-%s-" % bid)
    rows = []
    for i, item in enumerate(todo):
        from pathlib import Path
        folder = Path(root) / ("%02d-%s" % (i, item["task"]))
        folder.mkdir()
        spec = TASKS[item["task"]][2](folder)
        if spec is None:
            rows.append(dict(item, run=None, note="this Mac cannot set the task up"))
            continue
        req = {"target": item["target"], "model": item.get("model"), "effort": item.get("effort"), "access": spec["access"],
               "cwd": str(folder), "prompt": spec["prompt"], "attach": spec.get("attach") or [], "kind": item["kind"], "src": "bench",
               "no_memory": True, "raw": True, "name": "%s-%02d" % (bid, i), "timeout_s": timeout_s, "retries": 1, "fix_rounds": 0}
        try:
            run = runs.start(req)
            rows.append(dict(item, run=run["id"], folder=str(folder), model=run.get("model") or item.get("model"), want=spec.get("want")))
        except core.BridgeError as e:
            rows.append(dict(item, run=None, note=core.clip(str(e), 200)))
    rec = {"id": bid, "created": core.now(), "root": root, "rows": rows, "skipped": skipped}
    core.write_json(_dir() / (bid + ".json"), rec)
    core.journal("bench", bench=bid, runs=sum(1 for r in rows if r.get("run")))
    return rec


def _load(bid):
    if not re.fullmatch(r"b-[0-9a-f]{4,32}", str(bid or "")):
        raise core.BridgeError("%r is not a bench id (b-...)" % (bid,), code=2, kind="usage")
    rec = core.read_json(_dir() / (bid + ".json"))
    if not isinstance(rec, dict):
        raise core.BridgeError("no bench %s" % bid, code=2, kind="usage")
    return rec


def collect(bid, wait_s=0):
    """Judge every run that has ended and write its verdict into the book, once."""
    if core.depth() > 0:                                           # an agent may read a bench; only the lead judges one
        return _load(bid)
    deadline = core.now() + max(0, wait_s or 0)
    for r in _load(bid)["rows"]:                                    # the waiting is done before the record is taken in hand
        left = deadline - core.now()
        if r.get("run") and not r.get("judged") and left > 0:
            runs.wait(r["run"], timeout=left)
    with core.locked("bench-" + bid):                              # two collectors must not judge one run, or clean up under each other
        return _judge(bid)


def _judge(bid):
    from pathlib import Path
    rec = _load(bid)
    for r in rec["rows"]:
        if not r.get("run") or r.get("judged"):
            continue
        got = runs.result(r["run"])
        r["state"] = got["state"]
        if got["state"] not in core.TERMINAL:
            continue
        runs.mark_seen(got["id"])
        r.update(seconds=got.get("duration_s"), tokens=sum(v for k, v in (got.get("usage") or {}).items() if k in ("input", "output")),
                 model=got.get("model") or r.get("model"), first_step_s=got.get("first_step_s"))
        if got["state"] == "done" and not os.path.isdir(str(r.get("folder") or "")):
            score, said = None, "the bench's own folder is gone (a cleaned temporary folder): not counted"
        elif got["state"] == "done":
            try:
                score, said = TASKS[r["task"]][3](Path(r["folder"]), got.get("text") or "", r.get("want"))
            except Exception as e:                               # a check that trips on an odd answer fails that answer, not the bench
                score, said = 0.0, "the check could not read the answer: %s" % e
        elif got["state"] in book.NOT_QUALITY or got.get("fail_kind") in book.NOT_QUALITY_WHY:
            score, said = None, "it ended %s%s: not counted" % (got["state"], " (%s)" % got["fail_kind"] if got.get("fail_kind") else "")
        else:
            score, said = 0.0, "it ended %s" % got["state"]
        r.update(score=score, passed=(score >= PASS_AT) if score is not None else None, said=said, judged=True)
        if score is not None:
            book.bench_mark(got["id"], r["passed"], score, r["task"])
    rec["done"] = all(r.get("judged") or not r.get("run") for r in rec["rows"])
    core.write_json(_dir() / (bid + ".json"), rec)                 # the verdicts are on disk before the fixtures go
    if rec["done"] and rec.get("root") and os.path.basename(rec["root"]).startswith(f"{brand.COMMAND}-bench-") and os.path.isdir(rec["root"]):
        shutil.rmtree(rec["root"], ignore_errors=True)            # the bench's own temporary folder, made by `start`
        rec["root"] = None
        core.write_json(_dir() / (bid + ".json"), rec)
    return rec


def void(run_id, why):
    """Take a bench verdict back when the task, not the model, was at fault."""
    runs.lead_only("void a bench verdict")
    rid = runs.resolve(run_id)
    for path in sorted(_dir().glob("b-*.json")):
        with core.locked("bench-" + path.stem):
            rec = core.read_json(path)
            for r in (rec or {}).get("rows") or []:
                if r.get("run") == rid:
                    r.update(passed=None, score=None, judged=True, said="verdict taken back: %s" % (why or "the task was at fault"))
                    core.write_json(path, rec)
                    book.bench_void(rid, why)
                    return {"run": rid, "bench": rec["id"], "task": r["task"]}
    raise core.BridgeError("%s is not a bench run" % rid, code=2, kind="usage")


def text(rec):
    rows = rec["rows"]
    lines = ["bench %s | %s | %d runs, %d passed, %d failed, %d not counted" % (
        rec["id"], "ended" if rec.get("done") else "still working", sum(1 for r in rows if r.get("run")),
        sum(1 for r in rows if r.get("passed")), sum(1 for r in rows if r.get("passed") is False),
        sum(1 for r in rows if r.get("judged") and r.get("passed") is None))]
    wide = max([len(" ".join(x for x in (r["target"], r.get("model"), r.get("effort")) if x)) for r in rows] or [10])
    for task in TASKS:
        mine = [r for r in rows if r["task"] == task]
        if not mine:
            continue
        lines.append("%s (%s): %s" % (task, TASKS[task][0], TASKS[task][1]))
        for r in mine:
            who = " ".join(x for x in (r["target"], r.get("model"), r.get("effort")) if x)
            if not r.get("run"):
                lines.append("  %-*s  not started: %s" % (wide, who, r.get("note")))
            elif not r.get("judged"):
                lines.append("  %-*s  %s" % (wide, who, r.get("state") or "queued"))
            else:
                lines.append("  %-*s  %-4s  %-5s  %s" % (wide, who, "pass" if r["passed"] else ("fail" if r["passed"] is False else "-"),
                                                        core.span(r["seconds"]) if r.get("seconds") is not None else "-", r.get("said") or ""))
    for s in rec.get("skipped") or []:
        lines.append("skipped: " + s)
    if not rec.get("done"):
        lines.append(f"next: {brand.COMMAND} bench --show %s --wait 540" % rec["id"])
    else:
        lines.append(f"The verdicts are in the book: `{brand.COMMAND} stats --bench --by kind-model`, and `{brand.COMMAND} pick --kind KIND` now counts them. "
                     f"A task checks form and facts; the writing itself is yours to grade (`{brand.COMMAND} grade RUN 1-5`).")
    return "\n".join(lines)
