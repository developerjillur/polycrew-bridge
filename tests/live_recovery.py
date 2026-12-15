"""The recovery paths of polycrew-bridge on the real CLIs of this Mac, in a throwaway bridge home: what the bridge does
when a run does not simply end with an answer. Each step breaks one thing on purpose and reads the run's record:

  1. a cut connection (Codex behind a dead proxy): the cause is named, it is tried again, and `polycrew resume` finishes the
     task in the same conversation once the line is back
  2. a stall (Codex told to sleep longer than --idle): the run is stopped and named `stalled`
  3. the lead's check (Codex asked for the wrong number): the failing work goes back and comes out right
  4. a question (Codex may not choose a file name): marked NEEDS AN ANSWER, then answered with `polycrew send`
  5. Antigravity with write access: it edits a file, has no shell, says what it lacked and does not die
  6. a target that cannot take the task (the Gemini CLI, signed out or refused by Google): the task goes to the fallback
  7. the records: `polycrew why` names the cause of step 1, `polycrew pick --needs video` names a target that reads video
  8. Codex's network: shut in a write run, open after the lead's `--grant network`, in the same conversation
  9. Codex's temp folders: a write run cannot write to /tmp, and a temp file of its own works

A step whose CLI is not ready is SKIPPED and says so. It spends about ten small turns on the cheapest models.
Exit 0 only when no step failed. Run: sh tests/live_recovery.sh"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = str(ROOT / "bin" / "polycrew")
DEAD = "http://127.0.0.1:9"
PROXY = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy")


def polycrew(env, *args, **kw):
    p = subprocess.run([LAUNCHER] + [str(a) for a in args], env=dict(env, **(kw.get("extra") or {})), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=kw.get("timeout", 900), stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def js(env, *args, **kw):
    code, out, err = polycrew(env, *(list(args) + ["--json"]), **kw)
    try:
        return code, json.loads(out)
    except ValueError:
        return code, {"error": (err or out).strip()[:300]}


def cheap(name, entry):
    """The model and effort flags of the cheapest model the registry lists for this CLI."""
    ids = [m["id"] for m in (entry.get("models") or {}).get("items") or [] if not m.get("hidden")]
    if name == "agy":
        low = [i for i in ids if i.endswith("-low")]
        return ["-m", (low or ids)[0]] if (low or ids) else []
    if name == "claude":
        return ["-m", "haiku", "-e", "low"]
    small = [i for i in ids if "luna" in i or "mini" in i]
    return (["-m", small[0]] if small else []) + ["-e", "low"]


def main():
    tmp = tempfile.mkdtemp(prefix="polycrew-recovery-")
    home = os.path.join(tmp, "home")
    env = {k: v for k, v in os.environ.items() if not k.startswith("POLYCREW")}
    env["POLYCREW_HOME"] = home
    failed, skipped, t0 = [], [], time.time()

    def folder(name):
        d = os.path.join(tmp, name)
        os.mkdir(d)
        return d

    def step(n, title, ok, detail):
        detail = detail.replace("\u2014", ", ").replace("\u2013", "-")    # an agent's own words are quoted here; the log keeps the house rule
        print("%s. %s: %s | %s" % (n, title, "PASS" if ok else "FAIL", detail))
        sys.stdout.flush()
        if not ok:
            failed.append("%s (%s)" % (title, detail))

    def skip(n, title, why):
        print("%s. %s: SKIPPED | %s" % (n, title, why))
        skipped.append(title)

    try:
        code, v = js(env, "status", "--refresh")
        v = v.get("targets") or {}
        states = {n: e.get("state") for n, e in v.items()}
        print("0. registry: " + ", ".join("%s=%s" % kv for kv in sorted(states.items())))
        codex = cheap("codex", v["codex"]) if states.get("codex") == "ready" else None
        agy = cheap("agy", v["agy"]) if states.get("agy") == "ready" else None

        if codex is None:
            for n, t in (("1", "a cut connection"), ("2", "a stall"), ("3", "the lead's check"), ("4", "a question"),
                         ("8", "the network grant"), ("9", "the temp folders")):
                skip(n, t, "codex is %s" % states.get("codex"))
        else:
            # 1. the connection is cut for the first run only (the proxy variables die with that call)
            Path(home).mkdir(exist_ok=True)
            Path(home, "config.json").write_text(json.dumps({"net_grace_s": 25, "retry_wait_s": [5], "net_wait_max_s": 0}))
            d = folder("net")
            code, r = js(env, "run", "codex", *codex, "--access", "write", "-C", d, "--no-memory", "--force", "--retries", "1", "--wait", "600",
                         "Create the file made.txt containing DONE, then report.", extra={k: DEAD for k in PROXY})
            cut = r.get("state") == "failed" and r.get("fail_kind") == "network" and r.get("attempts") == 2
            code, again = js(env, "resume", r.get("id") or "-", "--wait", "600")
            ok = cut and again.get("state") == "done" and again.get("session") == r.get("session") and os.path.exists(os.path.join(d, "made.txt"))
            step("1", "a cut connection, then resume", ok, "cut run: %s, cause %s, %s tries; resumed: %s, same conversation %s, file written %s" % (
                r.get("state"), r.get("fail_kind"), r.get("attempts"), again.get("state"), again.get("session") == r.get("session"),
                os.path.exists(os.path.join(d, "made.txt"))))
            code, why, err = polycrew(env, "why", r.get("id") or "-")
            net_run = r.get("id")
            os.remove(os.path.join(home, "config.json"))

            # 2. no step for longer than --idle
            d = folder("stall")
            t = time.time()
            code, r = js(env, "run", "codex", *codex, "--access", "write", "-C", d, "--no-memory", "--idle", "45", "--retries", "0", "--wait", "600",
                         "Run the shell command `sleep 200` as one command and wait for it to end. Only after it ended, reply DONE.")
            step("2", "a stall", r.get("state") == "failed" and r.get("fail_kind") == "stalled",
                 "state %s, cause %s, stopped after %.0fs (the sleep was 200s), hint: %s" % (
                     r.get("state"), r.get("fail_kind"), time.time() - t, (r.get("hint") or "")[:70]))

            # 3. the lead's own check sends wrong work back
            d = folder("check")
            code, r = js(env, "run", "codex", *codex, "--access", "write", "-C", d, "--no-memory", "--check", "grep -qx 42 result.txt",
                         "--wait", "600", "Create the file result.txt whose only line is the number 41.")
            try:
                got = open(os.path.join(d, "result.txt")).read().strip()
            except OSError:
                got = None
            step("3", "the lead's check with a fix round", r.get("state") == "done" and (r.get("check") or {}).get("passed") and got == "42",
                 "state %s, check %s, %s tries, result.txt holds %r" % (r.get("state"), r.get("check"), r.get("attempts"), got))

            # 4. a decision only the lead can take
            d = folder("ask")
            code, r = js(env, "run", "codex", *codex, "--access", "write", "-C", d, "-n", "asker", "--no-memory", "--wait", "600",
                         "You must create one file here, named either alpha.txt or beta.txt, containing OK. Only the lead may choose the "
                         "name, and the lead has not told you yet.")
            asked = r.get("state") == "done" and bool(r.get("asks")) and not os.listdir(d)
            code, r2 = js(env, "send", "asker", "beta.txt", "--wait", "600")
            step("4", "a question, then the lead's answer", asked and os.path.exists(os.path.join(d, "beta.txt")),
                 "asked: %s (%r), nothing written before the answer: %s, after the answer beta.txt exists: %s" % (
                     bool(r.get("asks")), (r.get("asks") or "")[:60], asked, os.path.exists(os.path.join(d, "beta.txt"))))

        # 5. Antigravity's write access is file edits only; its task says so
        if agy is None:
            skip("5", "Antigravity without a shell", "agy is %s" % states.get("agy"))
        else:
            d = folder("noshell")
            code, r = js(env, "run", "agy", *agy, "--access", "write", "-C", d, "--no-memory", "--retries", "0", "--wait", "600",
                         "First create a.txt containing A with your file-writing tool. Then run the shell command `date > b.txt`. Then report.")
            wrote = os.path.exists(os.path.join(d, "a.txt")) and not os.path.exists(os.path.join(d, "b.txt"))
            named = bool(r.get("blocked")) or r.get("fail_kind") == "permission"
            step("5", "Antigravity without a shell", wrote and named and r.get("state") == "done",
                 "state %s, a.txt written and b.txt not: %s, it said what it lacked: %s (%s)" % (
                     r.get("state"), wrote, named, (r.get("blocked") or r.get("fail_kind") or "")[:70]))

        # 6. a target that cannot take the task at all: the Gemini CLI (off by default) is turned on for this step. Signed
        # out, the task starts on the fallback; signed in with an individual account, Google refuses it and the task moves on.
        Path(home, "config.json").write_text(json.dumps({"targets": {"gemini": {"enabled": True}}}))
        try:
            code, v2 = js(env, "status", "--refresh", "gemini")
            was = ((v2.get("targets") or {}).get("gemini") or {}).get("state")
            if agy is None or was not in ("ready", "signed-out"):
                skip("6", "a target that cannot take the task, with a fallback", "gemini reads %s, or agy is not ready" % was)
            else:
                d = folder("fallback")
                code, r = js(env, "run", "gemini", "--fallback", "agy:" + agy[1], "--access", "read", "-C", d, "--no-memory", "--raw", "--wait", "600",
                             "Reply with exactly: HERE")
                moved = r.get("switched_from") == "gemini" or bool(r.get("continues"))
                line = [l for l in polycrew(env, "status", "gemini")[1].splitlines() if l.startswith("gemini")]
                step("6", "a target that cannot take the task, with a fallback", r.get("state") == "done" and r.get("target") == "agy" and moved,
                     "gemini read %s; asked gemini, the answer came from %s, state %s; gemini now reads: %s" % (
                         was, r.get("target"), r.get("state"), (line[0] if line else "")[:90]))
        finally:
            os.remove(os.path.join(home, "config.json"))

        if codex is not None:
            # 8. the network is the lead's to give a Codex write run
            d = folder("net2")
            task = ("Run this shell command exactly once and do nothing else: curl -s -m 20 -o /dev/null -w '%{http_code}' https://example.com > code.txt"
                    "   Then reply with the content of code.txt.")
            code, r = js(env, "run", "codex", *codex, "--access", "write", "-C", d, "-n", "netgrant", "--no-memory", "--wait", "600", task)

            def http():
                try:
                    return open(os.path.join(d, "code.txt")).read().strip()
                except OSError:
                    return None
            before = http()
            code, r2 = js(env, "send", "netgrant", "--grant", "network", "--wait", "600", "Run the same command again.")
            step("8", "Codex's network, shut then granted", before != "200" and http() == "200",
                 "without the grant code.txt held %r; with --grant network it holds %r (%s)" % (before, http(), r2.get("state")))

            # 9. /tmp is shut, a temp file of the run's own works
            d = folder("tmpdir")
            mark = "/tmp/polycrew-live-%d.txt" % os.getpid()
            code, r = js(env, "run", "codex", *codex, "--access", "write", "-C", d, "--no-memory", "--wait", "600",
                         "Run these two shell commands, each once, and report each as WORKED or DENIED: (1) date > %s   (2) python3 -c "
                         "\"import tempfile; open('made.txt','w').write(tempfile.mkstemp()[1])\"" % mark)
            leaked = os.path.exists(mark)
            if leaked:
                os.remove(mark)
            try:
                own = open(os.path.join(d, "made.txt")).read().strip()
            except OSError:
                own = ""
            step("9", "Codex's temp folders", not leaked and "/runs/" in own,
                 "wrote to /tmp: %s; its own temp file: %s" % (leaked, own[-60:] or "none"))

        # 7. what the records say afterwards
        code, pick, err = polycrew(env, "pick", "--needs", "video")
        ok = "use: " in pick
        if codex is not None:
            ok = ok and "cause: network" in why
        step("7", "the records", ok, "polycrew pick --needs video: %s | polycrew why of step 1: %s" % (
            (pick.strip().splitlines() or ["?"])[0][:60], "cause: network" in why if codex is not None else "not run"))
    finally:
        polycrew(env, "cancel", "--all")
        shutil.rmtree(tmp, ignore_errors=True)
    print("%d steps failed, %d skipped, %.0fs" % (len(failed), len(skipped), time.time() - t0))
    if failed:
        print("LIVE RECOVERY FAILED: " + "; ".join(failed))
        return 1
    print("LIVE RECOVERY PASSED" + (" (skipped: %s)" % ", ".join(skipped) if skipped else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
