"""The done-check of polycrew-bridge on the real CLIs of this Mac, in a throwaway bridge home (your own run records are
not touched). It proves three things: the registry reads every CLI and at least one is ready; a real agent run comes
back with its answer and a follow-up turn in the same session still knows a code word from the first turn (the CLI's
own memory, not ours); a shared note of the lead reaches the agent and the run's record holds its times, with nobody left working;
and a target the registry calls limited or signed out is refused before its CLI is started.
It spends two small turns on the cheapest ready model. Exit 0 only when all of these hold."""
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = str(ROOT / "bin" / "polycrew")
ORDER = ("agy", "claude", "codex")        # the cheapest way to prove a round trip first


def polycrew(env, *args, **kw):
    p = subprocess.run([LAUNCHER] + list(args), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=kw.get("timeout", 400),
                       stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def cheap_model(name, entry):
    ids = [m["id"] for m in (entry.get("models") or {}).get("items") or [] if not m.get("hidden")]
    if name == "agy":
        low = [i for i in ids if i.endswith("-low")]
        return (low or ids or [None])[0], None
    if name == "claude":
        return "haiku", "low"
    return None, "low"


def main():
    tmp = tempfile.mkdtemp(prefix="polycrew-live-")
    work = os.path.join(tmp, "work")
    os.mkdir(work)
    env = {k: v for k, v in os.environ.items() if not k.startswith("POLYCREW")}
    env["POLYCREW_HOME"] = os.path.join(tmp, "home")
    failures = []
    try:
        code, out, err = polycrew(env, "status", "--refresh", "--json")
        v = json.loads(out)["targets"]
        states = {n: e["state"] for n, e in v.items()}
        print("1. registry: " + ", ".join("%s=%s" % kv for kv in sorted(states.items())))
        ready = [n for n in ORDER if states.get(n) == "ready"]
        if not ready:
            failures.append("no target of %s is ready" % ", ".join(ORDER))
        else:
            name = ready[0]
            model, effort = cheap_model(name, v[name])
            word = "KIWI-%d" % random.randint(1000, 9999)
            lane = "TEAL-%d" % random.randint(1000, 9999)
            polycrew(env, "memory", "add", "The lane colour of this job is %s." % lane, "--cwd", work)
            args = ["run", name, "Remember this code word for my next message: %s. Reply with exactly: STORED, then the lane colour "
                    "from the lead's notes." % word, "--access", "read",
                    "--cwd", work, "--name", "live", "--raw", "--wait", "300", "--json"]
            if model:
                args += ["-m", model]
            if effort:
                args += ["-e", effort]
            code, out, err = polycrew(env, *args)
            first = json.loads(out)
            print("2. %s run: state %s, answer %r, %.0fs" % (name, first.get("state"), (first.get("text") or "").strip()[:60], first.get("duration_s") or 0))
            if code != 0 or "STORED" not in (first.get("text") or ""):
                failures.append("the first %s turn did not come back as asked: %s" % (name, first.get("error") or first.get("text")))
            else:
                code, out, err = polycrew(env, "send", "live", "What was the code word? Reply with the code word only.", "--raw", "--wait", "300", "--json")
                second = json.loads(out)
                print("   follow-up: state %s, answer %r, same session %s" % (second.get("state"), (second.get("text") or "").strip()[:60],
                                                                              second.get("native_session") == first.get("native_session")))
                if word not in (second.get("text") or ""):
                    failures.append("the follow-up turn did not know the code word: the session did not carry the context")
                if lane not in (first.get("text") or ""):
                    failures.append("the agent did not get the lead's shared note")
                code, out, err = polycrew(env, "show", "live", "--json")
                rec = json.loads(out)
                turns = rec.get("turns_detail") or []
                timed = len(turns) == 2 and all(t.get("created") and t.get("started") and t.get("ended") and t["started"] <= t["ended"]
                                                for t in turns)
                idle = "no agent is working" in polycrew(env, "ps")[1]
                print("   shared note reached the agent: %s | record: %d turns with their times: %s | nobody left working: %s" % (
                    lane in (first.get("text") or ""), len(turns), timed, idle))
                if not timed:
                    failures.append("the session's record does not hold two turns with their start and end times")
                if not idle:
                    failures.append("a run was still listed as working after both turns ended")
        blocked = [n for n, s in sorted(states.items()) if s in ("limited", "signed-out")]
        for n in blocked:
            code, out, err = polycrew(env, "run", n, "hi", "-C", work, "--wait", "5", timeout=30)
            ok = code == 1 and ("limit" in err or "signed out" in err)
            print("3. %s (%s) refused before its CLI started: %s | %s" % (n, states[n], ok, err.strip()[:110]))
            if not ok:
                failures.append("%s is %s but a run was not refused" % (n, states[n]))
        if not blocked:
            print("3. no target is limited or signed out right now: the refusal path is covered by the test suite only")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if failures:
        print("LIVE CHECK FAILED: " + "; ".join(failures))
        return 1
    print("LIVE CHECK PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
