"""A tour of polycrew-bridge's features on the real CLIs of this Mac, in a throwaway bridge home (your own records are
not touched). Where the test suite proves each feature on stand-in CLIs, this shows that the real ones answer it:
giving work with a check, a follow-up, a hand-over, steering, stopping and resuming, memory in both directions, a
review by two families, a council with its debate round, a reader and an asked question inside a run, the picker, the
book, the MCP server and the plugin. About twenty small turns of subscription quota on the cheapest models that can do
each step. One line per step: PASS or FAIL with what was seen. Exit 0 only when no step failed.

    python3 tests/live_tour.py            the whole tour
    python3 tests/live_tour.py mcp peer   only the steps whose names start with these words
"""
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = str(ROOT / "bin" / "polycrew")
RESULTS = []


class Tour:
    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix="polycrew-tour-")
        self.work = os.path.join(self.tmp, "work")
        os.mkdir(self.work)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("POLYCREW")}
        self.env.update(POLYCREW_HOME=os.path.join(self.tmp, "home"), PYTHONDONTWRITEBYTECODE="1")
        self.agy_low = None
        self.agy_high = None
        self.ready = {}
        self.first_run = None
        self.council = None

    def polycrew(self, *args, **kw):
        p = subprocess.run([LAUNCHER] + list(args), env=self.env, cwd=self.work, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=kw.get("timeout", 1200), stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")

    def js(self, *args, **kw):
        code, out, err = self.polycrew(*(list(args) + ["--json"]), **kw)
        try:
            return code, json.loads(out), err
        except ValueError:
            raise AssertionError("no JSON from `polycrew %s` (exit %d): %s" % (" ".join(args[:3]), code, (err or out).strip()[:300]))

    def cheap(self, target):
        """The cheapest way to ask `target` something."""
        if target == "agy":
            return ["-m", self.agy_low] if self.agy_low else []
        if target == "claude":
            return ["-m", "haiku"]
        if target == "codex":
            return ["-e", "low"]
        return []


def step(name, needs=()):
    def wrap(fn):
        fn.step_name, fn.needs = name, needs
        return fn
    return wrap


def said(run):
    return (run.get("text") or "").strip()


@step("status")
def s_status(t):
    code, v, err = t.js("status", "--refresh")
    t.ready = {n: e["state"] for n, e in v["targets"].items()}
    ids = [m["id"] for m in (v["targets"].get("agy", {}).get("models") or {}).get("items") or [] if not m.get("hidden")]
    t.agy_low = ([i for i in ids if i.endswith("-low")] or ids or [None])[0]
    t.agy_high = ([i for i in ids if i.endswith("neon-high")] or ids or [None])[0]
    for cmd in ("caps", "models", "usage"):
        c, out, e = t.polycrew(cmd)
        assert c == 0 and out.strip() and "Traceback" not in e, "`polycrew %s` exit %d: %s" % (cmd, c, e.strip()[:200])
    c, out, e = t.polycrew("doctor")
    assert out.strip() and "Traceback" not in e, "doctor: %s" % e.strip()[:200]
    return ", ".join("%s=%s" % kv for kv in sorted(t.ready.items()))


@step("pick")
def s_pick(t):
    seen = []
    for kind in ("code", "review", "plan", "write", "video", "image"):
        code, out, err = t.polycrew("pick", "--kind", kind)
        assert code == 0 and "use:" in out, "pick --kind %s exit %d: %s" % (kind, code, (err or out).strip()[:200])
        seen.append("%s: %s" % (kind, out.split("use:", 1)[1].strip().splitlines()[0][:40]))
    return "; ".join(seen)


@step("run with a check", needs=("codex",))
def s_run(t):
    code, r, err = t.js("run", "codex", "Create a file named hello.txt in this folder whose only content is the word OK.", "--access", "write",
                        "--kind", "code", "--expect", "hello.txt", "--check", "grep -q OK hello.txt", "--name", "tour", "--wait", "600", *t.cheap("codex"))
    t.first_run = r.get("id")
    assert r.get("state") == "done", "state %s: %s" % (r.get("state"), r.get("error"))
    assert (r.get("check") or {}).get("passed") is True, "the lead's check did not pass: %s" % r.get("check")
    assert os.path.exists(os.path.join(t.work, "hello.txt")), "hello.txt is not in the folder"
    assert "hello.txt" in json.dumps(r.get("files") or {}), "the record does not name the changed file: %s" % r.get("files")
    return "%s done in %.0fs, check passed, files %s" % (r["id"], r.get("duration_s") or 0, (r.get("files") or {}).get("created"))


@step("send a follow-up", needs=("codex",))
def s_send(t):
    code, r, err = t.js("send", "tour", "Which file did you create a moment ago? Reply with its name only.", "--wait", "600")
    assert "hello.txt" in said(r), "the follow-up did not know the first turn: %r" % said(r)[:120]
    return "same conversation: %r" % said(r)[:40]


@step("hand over to another CLI", needs=("codex", "agy"))
def s_handoff(t):
    assert t.first_run, "no first run to hand over"
    code, r, err = t.js("run", "agy", "Another agent worked in this folder before you (its report is above). Read the file it made and reply "
                        "with that file's content only.", "--from", t.first_run, "--access", "read", "--wait", "600", *t.cheap("agy"))
    assert r.get("state") == "done" and "OK" in said(r), "state %s, answer %r" % (r.get("state"), said(r)[:120])
    return "agy read what codex made: %r" % said(r)[:30]


@step("steer", needs=("claude",))
def s_steer(t):
    code, r, err = t.js("run", "claude", "Write the numbers from 1 to 300, one per line, each followed by a full sentence about that number.",
                        "--access", "read", "--name", "slow", *t.cheap("claude"))
    assert r.get("id"), "the run did not start: %s" % err.strip()[:200]
    time.sleep(10)
    code, r2, err = t.js("steer", "slow", "Stop counting. Reply with exactly: TURNED", "--wait", "600")
    assert "TURNED" in said(r2), "after the steer: state %s, answer %r, %s" % (r2.get("state"), said(r2)[:120], (r2.get("error") or err).strip()[:240])
    code, old, err = t.js("result", r["id"])
    return "the first turn ended %s, the new one answered TURNED" % old.get("state")


@step("cancel and resume", needs=("claude",))
def s_cancel(t):
    code, r, err = t.js("run", "claude", "Write the numbers from 1 to 300, one per line, each followed by a full sentence about that number.",
                        "--access", "read", "--name", "stopme", *t.cheap("claude"))
    time.sleep(8)
    code, out, err = t.polycrew("cancel", r["id"])
    assert code == 0, "cancel exit %d: %s" % (code, err.strip()[:200])
    code, got, err = t.js("result", r["id"])
    assert got.get("state") == "cancelled", "state after cancel: %s" % got.get("state")
    code, out, err = t.polycrew("ps")
    assert "no agent is working" in out, "ps after cancel: %s" % out.strip()[:200]
    code, back, err = t.js("resume", r["id"], "Do not count any further. Reply with exactly: BACK", "--wait", "600")
    assert "BACK" in said(back), "after resume: state %s, answer %r, %s" % (back.get("state"), said(back)[:100], err.strip()[:200])
    return "cancelled, nobody left working, resumed in the same conversation"


@step("memory both ways", needs=("agy",))
def s_memory(t):
    lane = "TEAL-%d" % random.randint(1000, 9999)
    fact = "the tour keeps its test file in hello-%d.txt" % random.randint(1000, 9999)
    code, out, err = t.polycrew("memory", "add", "The lane colour of this job is %s." % lane)
    assert code == 0, "memory add: %s" % err.strip()[:200]
    code, r, err = t.js("run", "agy", "Reply with the lane colour from the lead's notes. Then add, as the very last line of your answer, "
                        "exactly this line: LEARNED: %s" % fact, "--access", "read", "--wait", "600", *t.cheap("agy"))
    assert lane in said(r), "the lead's note did not reach the agent: %r" % said(r)[:160]
    code, props, err = t.js("memory", "proposed")
    items = props if isinstance(props, list) else props.get("proposed") or props.get("items") or []
    mine = [p for p in items if fact in json.dumps(p)]
    assert mine, "the agent's LEARNED line is not among the proposals: %s" % json.dumps(props)[:300]
    code, out, err = t.polycrew("memory", "accept", mine[0]["id"])
    assert code == 0, "memory accept: %s" % (err or out).strip()[:200]
    code, out, err = t.polycrew("memory", "list")
    assert fact in out, "the accepted note is not in the memory: %s" % out.strip()[:300]
    return "the note reached the agent; its LEARNED line came back as %s and was accepted" % mine[0]["id"]


@step("review by two families", needs=("codex", "agy"))
def s_review(t):
    with open(os.path.join(t.work, "calc.py"), "w") as f:
        f.write("def mean(xs):\n    return sum(xs) / len(xs)\n\n\ndef last(xs):\n    return xs[len(xs)]\n")
    code, v, err = t.js("review", "calc.py", "--by", "codex", "--by", "agy:%s" % t.agy_high, "--wait", "900")
    assert v.get("done"), "the review did not end in time: %s" % json.dumps(v)[:300]
    text = json.dumps(v.get("findings") or []).lower()
    assert v.get("findings"), "no findings on a file with two seeded faults (verdict %s)" % v.get("verdict")
    assert "len(xs)" in text or "index" in text, "the out-of-range index was not found: %s" % text[:400]
    return "verdict %s, %d findings, %d found by both" % (v.get("verdict"), len(v["findings"]), v.get("agreed") or 0)


@step("council with a debate", needs=("codex", "agy"))
def s_council(t):
    code, v, err = t.js("council", "A small Python 3.9 tool with no third-party packages reads one settings file that people edit by hand. "
                        "Should that file be JSON or INI (configparser)? Decide and give your reasons.", "--mode", "decide",
                        "--by", "codex", "--by", "agy:%s" % t.agy_low, "--wait", "1500")
    t.council = v.get("id")
    assert v.get("done"), "the council did not end in time: round %s of %s" % (v.get("round"), v.get("rounds"))
    assert v.get("answered") == 2, "answered %s of 2: %s" % (v.get("answered"), [(m["who"], m["state"], m.get("notes")) for m in v["members"]])
    assert v.get("round") == 2 and v.get("voted"), "no debate round: round %s, voted %s" % (v.get("round"), v.get("voted"))
    counted = [p for k in ("agreed", "contested", "open") for p in v[k] if (p.get("count") or {}).get("of")]
    assert counted, "no point carries a vote count"
    return "%s: %d agreed, %d disputed, %d nobody else voted on; positions changed: %s" % (
        v["id"], len(v["agreed"]), len(v["contested"]), len(v["open"]), [m["letter"] for m in v["members"] if m.get("changed")])


@step("peer review inside a run", needs=("codex", "agy"))
def s_peer(t):
    code, r, err = t.js("run", "codex", "Write div.py with one function safe_div(a, b) that returns a / b. Keep it to exactly that: one line "
                        "of logic, with no error handling and no checks of the arguments.", "--access", "write", "--kind", "code",
                        "--peer", "agy:%s" % t.agy_high, "--wait", "1500", *t.cheap("codex"))
    p = r.get("peered") or {}
    assert r.get("state") == "done", "state %s: %s" % (r.get("state"), r.get("error"))
    assert p.get("run") and p.get("verdict"), "nobody read the work: %s" % p
    if p.get("back"):
        assert p.get("answered"), "the findings went back but the author's answer is not on record: %s" % p
    return "read by %s: %s, %s findings, went back to the author: %s, answered: %s" % (
        p.get("who"), p.get("verdict"), p.get("findings"), p.get("back"), p.get("answered"))


@step("an agent asks another model", needs=("claude", "codex"))
def s_consult(t):
    code, r, err = t.js("run", "claude", "Name one good default port for a local development web server. Before you answer, ask your peer "
                        "once which port it would pick and why: end that turn with the ASK-PEER line you were told about. Then give "
                        "your final answer in one sentence and say whether you followed the peer.", "--access", "read",
                        "--consult", "1", "--consult-by", "codex", "--wait", "1200", *t.cheap("claude"))
    c = r.get("consulted") or []
    assert r.get("state") == "done", "state %s: %s" % (r.get("state"), r.get("error"))
    assert c and c[0].get("state") == "done", "no answered question on record: %s | answer %r" % (c, said(r)[:160])
    return "asked %s: %r; final answer: %r" % (c[0].get("who"), (c[0].get("q") or "")[:50], said(r)[:70])


@step("auto")
def s_auto(t):
    code, r, err = t.js("run", "auto", "Reply with exactly: AUTO-OK", "--kind", "data", "--access", "read", "--wait", "600")
    assert r.get("state") == "done" and "AUTO-OK" in said(r), "auto: state %s, %r, %s" % (r.get("state"), said(r)[:80], err.strip()[:200])
    return "auto picked %s" % (r.get("picked") or r.get("target"))


@step("the book and the records")
def s_book(t):
    assert t.first_run, "no run to grade"
    code, out, err = t.polycrew("grade", t.first_run, "4", "the tour checked the file")
    assert code == 0 and "4 of 5" in out, "grade: %s" % (err or out).strip()[:200]
    code, v, err = t.js("stats", "--by", "kind-model")
    assert "Traceback" not in err and v, "stats gave nothing"
    for args in (("profile", t.first_run), ("show", "tour"), ("log", t.first_run), ("why", t.first_run), ("inbox",), ("runs",), ("sessions",),
                 ("transcript", "tour"), ("journal",), ("bench", "--plan"), ("council", "--list"), ("review", "--list")):
        c, out, e = t.polycrew(*args)
        assert c == 0 and out.strip() and "Traceback" not in e, "`polycrew %s` exit %d: %s" % (" ".join(args), c, (e or out).strip()[:200])
    return "grade, stats, profile, show, log, why, inbox, runs, sessions, transcript, journal, bench --plan and the lists answer"


@step("relay", needs=("agy",))
def s_relay(t):
    path = os.path.join(t.tmp, "relay.txt")
    with open(path, "w") as f:
        f.write("model: %s\naccess: read\n\nReply with exactly: RELAY-OK\n" % t.agy_low)
    code, out, err = t.polycrew("relay", "agy", "-f", path, "--wait", "600")
    assert "RELAY-OK" in out, "relay exit %d: %s" % (code, (err or out).strip()[:300])
    return "option lines at the top of a prompt were read and the answer came back"


@step("mcp server", needs=("agy",))
def s_mcp(t):
    p = subprocess.Popen([LAUNCHER, "mcp"], cwd=t.work, env=t.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def rpc(i, method, params):
        p.stdin.write((json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n").encode())
        p.stdin.flush()
        while True:
            line = p.stdout.readline()
            assert line, "the server closed its output during %s" % method
            o = json.loads(line)
            if o.get("id") == i:
                return o

    def call(i, name, args):
        o = rpc(i, "tools/call", {"name": name, "arguments": args})
        return o["result"]["content"][0]["text"], o["result"].get("isError")

    try:
        rpc(1, "initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "tour", "version": "1"}})
        tools = [x["name"] for x in rpc(2, "tools/list", {})["result"]["tools"]]
        assert len(tools) == 16 and "bridge_council" in tools, "tools: %s" % tools
        text, bad = call(3, "bridge_status", {})
        assert not bad and "codex" in text, "bridge_status: %s" % text[:200]
        text, bad = call(4, "bridge_pick", {"kind": "review"})
        assert not bad and "use:" in text, "bridge_pick: %s" % text[:200]
        text, bad = call(5, "bridge_run", {"target": "agy", "model": t.agy_low, "prompt": "Reply with exactly: MCP-OK", "access": "read", "wait_s": 500})
        assert not bad and "MCP-OK" in text, "bridge_run: %s" % text[:300]
        text, bad = call(6, "bridge_council", {"action": "list"})
        assert not bad and (not t.council or t.council in text), "bridge_council list: %s" % text[:200]
        text, bad = call(7, "bridge_memory", {"action": "list"})
        assert not bad, "bridge_memory: %s" % text[:200]
        text, bad = call(8, "bridge_list", {})
        assert not bad and text.strip(), "bridge_list: %s" % text[:200]
    finally:
        p.stdin.close()
        p.wait(timeout=20)
        p.stdout.close()
    return "16 tools; status, pick, a real run, the council list, memory and the run list answer over the protocol"


@step("plugin")
def s_plugin(t):
    out_dir = os.path.join(t.tmp, "plugin")
    code, v, err = t.js("integrate", "--out", out_dir)
    assert code == 0, "integrate: %s" % err.strip()[:200]
    found = {}
    for base, _, names in os.walk(out_dir):
        for n in names:
            found[n] = os.path.join(base, n)
    assert "plugin.json" in found and "SKILL.md" in found, "plugin files: %s" % sorted(found)
    with open(found["plugin.json"]) as f:
        version = json.load(f)["version"]
    with open(found["SKILL.md"]) as f:
        skill = f.read()
    assert "polycrew council" in skill and "--peer" in skill and "ASK-PEER" in skill, "the skill text does not teach the council, peer and consult"
    agents = [n for n in found if n.endswith(".md") and n not in ("SKILL.md",)]
    return "plugin %s written: %d files, %d agent and doc pages, the skill teaches council, peer and consult" % (version, len(found), len(agents))


STEPS = [s_status, s_pick, s_run, s_send, s_handoff, s_steer, s_cancel, s_memory, s_review, s_council, s_peer, s_consult, s_auto, s_book,
         s_relay, s_mcp, s_plugin]


def main(argv):
    only = [a.lower() for a in argv]
    t = Tour()
    failed = skipped = 0
    try:
        for i, fn in enumerate(STEPS, 1):
            if only and fn is not s_status and not any(fn.step_name.startswith(o) for o in only):
                continue
            missing = [n for n in fn.needs if t.ready.get(n) != "ready"]
            began = time.time()
            if missing:
                skipped += 1
                line = "SKIP %2d. %s: %s is not ready (%s)" % (i, fn.step_name, ", ".join(missing), ", ".join(t.ready.get(n) or "unknown" for n in missing))
            else:
                try:
                    line = "PASS %2d. %s: %s" % (i, fn.step_name, fn(t))
                except AssertionError as e:
                    failed += 1
                    line = "FAIL %2d. %s: %s" % (i, fn.step_name, e)
                except (subprocess.TimeoutExpired, KeyError, IndexError, TypeError, ValueError, OSError) as e:
                    failed += 1
                    line = "FAIL %2d. %s: %s: %s" % (i, fn.step_name, type(e).__name__, e)
            print("%s  [%.0fs]" % (line, time.time() - began), flush=True)
            RESULTS.append(line)
    finally:
        subprocess.run([LAUNCHER, "cancel", "--all"], env=t.env, cwd=t.work, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        shutil.rmtree(t.tmp, ignore_errors=True)
    print("LIVE TOUR %s: %d steps, %d failed, %d skipped" % ("FAILED" if failed else "PASSED", len(RESULTS), failed, skipped))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
