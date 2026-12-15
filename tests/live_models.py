#!/usr/bin/env python3
"""Real runs on the real CLIs of this Mac: one small task per model the registry lists, then the paths a lead uses on Codex
and on Antigravity.

    python3 tests/live_models.py              every part
    python3 tests/live_models.py matrix       only the model matrix
    python3 tests/live_models.py matrix agy   the matrix of one target (codex, agy or claude)
    python3 tests/live_models.py codex        only the Codex scenarios
    python3 tests/live_models.py agy          only the Antigravity scenarios (video, audio, picture, image making and the rest)

It uses subscription quota only (about seventy small turns in all), its own bridge home and its own folders, and it never
asks for a model its own config denies. For Codex the model, the effort and the sandbox of every turn are read back from Codex's
own session file, so a pass means the CLI ran what the lead asked for, not only that the bridge recorded it. The
Antigravity part makes its own test video and audio with `say`, `afconvert` and `ffmpeg` and checks them by pixels first.
"""
import glob
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = str(ROOT / "bin" / "polycrew")
# One effort per Codex model, so the matrix walks the effort levels too. A model that is not named here runs at low.
CODEX_EFFORT = {"gpt-6.2-sol": "medium", "gpt-6.2-astra": "low", "gpt-6.1-terra": "low", "gpt-6.1-sol": "high",
                "gpt-6-astra": "low", "gpt-6-sol": "medium", "gpt-6-luna": "xhigh", "gpt-5.6-luna": "high"}


def polycrew(env, *args, **kw):
    p = subprocess.run([LAUNCHER] + [str(a) for a in args], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=kw.get("timeout", 900), stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def js(env, *args, **kw):
    code, out, err = polycrew(env, *(list(args) + ["--json"]), **kw)
    try:
        return code, json.loads(out)
    except ValueError:
        return code, {"error": (err or out).strip()[:300]}


def codex_turns(thread):
    """What Codex itself wrote down for each turn of this thread: model, effort, sandbox."""
    turns = []
    for path in glob.glob(os.path.expanduser("~/.codex/sessions/*/*/*/*%s*.jsonl" % thread)):
        with open(path, errors="replace") as f:
            for line in f:
                if '"turn_context"' not in line:
                    continue
                try:
                    p = json.loads(line).get("payload") or {}
                except ValueError:
                    continue
                turns.append({"model": p.get("model"), "effort": p.get("effort"), "sandbox": (p.get("sandbox_policy") or {}).get("type")})
    return turns


def red_png(path):
    """A 64 by 64 picture filled with one colour, written with the standard library."""
    row = b"\x00" + b"\xe6\x1e\x1e" * 64
    raw = zlib.compress(row * 64)

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0)) + chunk(b"IDAT", raw) + chunk(b"IEND", b""))


def make_media(d):
    """A 6 s video (3 s red, then blue with a yellow square going left to right, a spoken line) and a spoken audio file.
    Returns (clip, voice, why): a path is None when the tools to make or to check it are missing."""
    clip, voice = os.path.join(d, "clip.mp4"), os.path.join(d, "voice.m4a")

    def run(*argv):
        try:
            return subprocess.run(list(argv), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            return None
    a = run("/usr/bin/say", "-o", os.path.join(d, "voice.aiff"), "The code word is marigold seven. Remember the number forty two.")
    b = run("/usr/bin/afconvert", "-f", "m4af", "-d", "aac", os.path.join(d, "voice.aiff"), voice)
    if not (a and b and a.returncode == 0 and b.returncode == 0 and os.path.exists(voice)):
        return None, None, "`say` or `afconvert` did not make the audio"
    run("/usr/bin/say", "-o", os.path.join(d, "line.aiff"), "This short clip is about a lighthouse on a cliff.")
    # the square is an overlay: in drawbox the letter t is the line's thickness, not the time, and nothing would move
    c = run("ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=320x240:d=3:r=10",
            "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=3:r=10", "-f", "lavfi", "-i", "color=c=yellow:s=50x50:d=3:r=10",
            "-i", os.path.join(d, "line.aiff"), "-filter_complex", "[1:v][2:v]overlay=x='20+t*80':y=95[b];[0:v][b]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-map", "3:a", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-t", "6", clip)
    if not (c and c.returncode == 0 and os.path.exists(clip)):
        return None, voice, "ffmpeg did not make the video"
    spots = []
    for t in ("3.2", "5.5"):                                       # the square must be there, and further right later
        f = run("ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", t, "-i", clip, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-")
        raw = f.stdout if f and f.returncode == 0 else b""
        xs = [i % 320 for i in range(len(raw) // 3) if raw[3 * i] > 170 and raw[3 * i + 1] > 170 and raw[3 * i + 2] < 100]
        spots.append(min(xs) if xs else None)
    if None in spots or not spots[0] < spots[1]:
        return None, voice, "the test video did not come out as planned (the square is at %s)" % spots
    return clip, voice, ""


def main():
    part = sys.argv[1] if len(sys.argv) > 1 else "all"
    only = sys.argv[2] if len(sys.argv) > 2 else None
    tmp = tempfile.mkdtemp(prefix="polycrew-models-")
    home = os.path.join(tmp, "home")
    os.mkdir(home)
    Path(home, "config.json").write_text(json.dumps({"busy_load": 6, "targets": {"claude": {"deny_models": ["fable", "mythos"]}}}))
    env = {k: v for k, v in os.environ.items() if not k.startswith("POLYCREW")}
    env["POLYCREW_HOME"] = home
    failed, skipped, t0, count = [], [], time.time(), [0]

    def folder(name):
        d = os.path.join(tmp, name)
        os.mkdir(d)
        return d

    def step(n, title, ok, detail):
        print("%s %s: %s | %s" % (n, title, "PASS" if ok else "FAIL", str(detail).replace(chr(8212), ",").replace(" %s " % chr(8211), ", ")), flush=True)
        if not ok:
            failed.append(n)

    def skip(n, title, why):
        print("%s %s: SKIPPED | %s" % (n, title, why), flush=True)
        skipped.append(n)

    def token():
        count[0] += 1
        return "PONG-%d" % (count[0] * 7 + 3)

    code, view = js(env, "status", "--refresh", timeout=300)
    targets = view.get("targets") or {}
    ready = {n: t for n, t in targets.items() if t.get("state") == "ready"}
    print("0. registry: " + ", ".join("%s=%s" % (n, t.get("state")) for n, t in sorted(targets.items())), flush=True)

    def ids(name):
        return [m["id"] for m in (ready.get(name, {}).get("models") or {}).get("items") or [] if not m.get("hidden")]

    def small_run(n, target, model, effort, extra=()):
        """One turn that must come back with its token on the model and effort that were asked for."""
        tok = token()
        args = ["run", target] + (["-m", model] if model else []) + (["-e", effort] if effort else [])
        args += ["--access", "read", "-C", folder("m%d" % count[0]), "--no-memory", "--raw", "--wait", "600"] + list(extra) + ["Reply with exactly: " + tok]
        code, r = js(env, *args)
        ok = r.get("state") == "done" and tok in (r.get("text") or "") and r.get("model") == model
        proof = ""
        if target == "codex" and r.get("native_session"):
            turns = codex_turns(r["native_session"])
            last = turns[-1] if turns else {}
            proof = "; Codex's own file: model %s, effort %s, sandbox %s" % (last.get("model"), last.get("effort"), last.get("sandbox"))
            ok = ok and bool(turns) and (not model or last.get("model") == model) and (not effort or last.get("effort") == effort) and last.get("sandbox") == "read-only"
        elif r.get("model_seen"):
            proof = "; the CLI named its model as %s" % r["model_seen"]
        use = r.get("usage") or {}
        step(n, "%s %s%s" % (target, model or "(its own default)", " at " + effort if effort else ""), ok,
             "state %s, %ss, input %s tokens%s%s" % (r.get("state"), r.get("duration_s"), use.get("input"), proof,
                                                  "" if r.get("state") == "done" else "; " + str(r.get("error") or r.get("hint"))[:160]))
        return r

    if part in ("all", "matrix"):
        print("== A. one turn per model", flush=True)
        i = 0
        for model in ids("codex") if only in (None, "codex") else []:
            i += 1
            small_run("A%d." % i, "codex", model, CODEX_EFFORT.get(model, "low"))
        if "codex" in ready and only in (None, "codex"):
            i += 1
            small_run("A%d." % i, "codex", None, None)
        for model in ids("agy") if only in (None, "agy") else []:
            i += 1
            small_run("A%d." % i, "agy", model, None)
        if "claude" in ready and only in (None, "claude"):
            for model in ("haiku", "sonnet", "opus"):
                i += 1
                small_run("A%d." % i, "claude", model, "low")
            i += 1
            code, out, err = polycrew(env, "run", "claude", "-m", "fable", "--access", "read", "-C", folder("deny"), "--no-memory", "--wait", "60", "Reply with exactly: NO")
            step("A%d." % i, "a model the config denies is refused before any run", code != 0 and "fable" in (out + err).lower(), "exit %s: %s" % (code, (err or out).strip()[:140]))
        if "codex" in ready and only in (None, "codex"):
            i += 1
            code, out, err = polycrew(env, "run", "codex", "-m", "gpt-0-nothing", "--access", "read", "-C", folder("nomodel"), "--no-memory", "--wait", "60", "Reply with exactly: NO")
            step("A%d." % i, "an unknown Codex model", code != 0, "exit %s: %s" % (code, (err or out).strip()[:150]))
            i += 1
            code, out, err = polycrew(env, "run", "codex", "-m", "gpt-6-luna", "-e", "ultra", "--access", "read", "-C", folder("noeffort"), "--no-memory", "--wait", "60", "Reply with exactly: NO")
            step("A%d." % i, "an effort the model does not have (ultra on gpt-6-luna)", code != 0 and "ultra" in (out + err), "exit %s: %s" % (code, (err or out).strip()[:150]))

    if part in ("all", "codex") and "codex" in ready:
        print("== B. Codex the way a lead uses it", flush=True)
        # B1. one conversation, kept by Codex itself, and a change of model inside it
        d = folder("b1")
        code, r1 = js(env, "run", "codex", "-m", "gpt-6-luna", "-e", "low", "--access", "read", "-C", d, "-n", "talk", "--no-memory", "--wait", "600",
                      "Remember this word for later: heliotrope. Reply with exactly: NOTED")
        code, r2 = js(env, "send", "talk", "--wait", "600", "Which word did I ask you to remember? Reply with that one word only.")
        code, r3 = js(env, "send", "talk", "-m", "gpt-6.2-sol", "-e", "medium", "--wait", "600", "Reply with the remembered word in capital letters only.")
        turns = codex_turns(r1.get("native_session") or "none")
        step("B1.", "a conversation that keeps its context, then moves to another model",
             "heliotrope" in (r2.get("text") or "").lower() and "HELIOTROPE" in (r3.get("text") or "") and r1.get("native_session") == r3.get("native_session")
             and [t["model"] for t in turns] == ["gpt-6-luna", "gpt-6-luna", "gpt-6.2-sol"],
             "turn 2 said %r, turn 3 said %r, one thread: %s; Codex's own file: %s" % ((r2.get("text") or "").strip()[:20], (r3.get("text") or "").strip()[:20],
                                                                                 r1.get("native_session") == r3.get("native_session"), [(t["model"], t["effort"]) for t in turns]))

        # B2. write access with the lead's check and a file that must exist
        d = folder("b2")
        Path(d, "check.py").write_text("import json\nd = json.load(open('report.json'))\nassert d == {'sum': 1275, 'count': 50}, d\nprint('ok')\n")
        code, r = js(env, "run", "codex", "-m", "gpt-6.2-sol", "-e", "medium", "--access", "write", "-C", d, "--no-memory", "--expect", "report.json",
                     "--check", "/usr/bin/python3 check.py", "--wait", "900",
                     "Write report.json in this folder: a JSON object with the keys sum and count for the whole numbers 1 to 50.")
        turns = codex_turns(r.get("native_session") or "none")
        step("B2.", "write access, an expected file and the lead's check",
             r.get("state") == "done" and (r.get("check") or {}).get("passed") is True and os.path.exists(os.path.join(d, "report.json")) and bool(turns) and turns[-1]["sandbox"] == "workspace-write",
             "state %s, check %s, files %s; Codex's own file: sandbox %s" % (r.get("state"), r.get("check"), str(r.get("files"))[:120], turns[-1]["sandbox"] if turns else None))

        # B3. an answer that must follow a schema
        d = folder("b3")
        schema = os.path.join(d, "schema.json")
        Path(schema).write_text(json.dumps({"type": "object", "properties": {"capital": {"type": "string"}, "letters": {"type": "integer"}},
                                            "required": ["capital", "letters"], "additionalProperties": False}))
        code, r = js(env, "run", "codex", "-m", "gpt-6.1-terra", "-e", "low", "--access", "read", "-C", d, "--no-memory", "--schema", schema, "--wait", "600",
                     "The capital of Japan and the number of letters in its English name.")
        try:
            got = json.loads(r.get("text") or "")
        except ValueError:
            got = None
        step("B3.", "an answer in the lead's JSON shape", r.get("state") == "done" and got == {"capital": "Tokyo", "letters": 5}, "state %s, answer %s" % (r.get("state"), (r.get("text") or "").strip()[:80]))

        # B4. a picture
        d = folder("b4")
        png = os.path.join(d, "swatch.png")
        red_png(png)
        code, r = js(env, "run", "codex", "-m", "gpt-6.2-sol", "-e", "low", "--access", "read", "-C", d, "--no-memory", "--attach", png, "--wait", "600",
                     "The attached picture is filled with one colour. Reply with that colour's common English name, one word.")
        step("B4.", "a picture given to Codex", r.get("state") == "done" and "red" in (r.get("text") or "").lower(), "state %s, answer %r" % (r.get("state"), (r.get("text") or "").strip()[:40]))

        # B5. three models at the same time
        started = []
        for model, effort in (("gpt-6-luna", "low"), ("gpt-6.1-sol", "low"), ("gpt-6-sol", "low")):
            tok = token()
            code, r = js(env, "run", "codex", "-m", model, "-e", effort, "--access", "read", "-C", folder("p" + tok), "--no-memory", "--raw", "Reply with exactly: " + tok)
            started.append((model, tok, r.get("id")))
        results = []
        for model, tok, rid in started:
            polycrew(env, "wait", rid, "--timeout", "600")
            code, r = js(env, "result", rid)
            turns = codex_turns(r.get("native_session") or "none")
            results.append((model, r.get("state") == "done" and tok in (r.get("text") or "") and bool(turns) and turns[-1]["model"] == model, r.get("started"), r.get("ended")))
        overlap = len([1 for a in results for b in results if a is not b and a[2] and b[3] and a[2] < b[3] and b[2] < a[3]]) > 0
        step("B5.", "three Codex models at the same time", all(x[1] for x in results), "each answered on its own model: %s; they ran at the same time: %s" % ([x[0] for x in results if x[1]], overlap))

        # B6. one agent's answer handed to another CLI
        agy = [i for i in ids("agy") if i.endswith("-low")]
        if not agy:
            skip("B6.", "Codex's answer handed to Antigravity", "agy is not ready")
        else:
            d = folder("b6")
            code, r1 = js(env, "run", "codex", "-m", "gpt-6-luna", "-e", "low", "--access", "read", "-C", d, "--no-memory", "--wait", "600",
                          "Invent a product code made of the word LARCH and the number 4127 joined by a hyphen. Reply with only that code.")
            code, r2 = js(env, "run", "agy", "-m", agy[0], "--access", "read", "-C", d, "--no-memory", "--from", r1.get("id") or "none", "--wait", "600",
                          "Another agent's answer is above. Reply with only the number inside the product code it gave.")
            step("B6.", "Codex's answer handed to Antigravity", r1.get("state") == "done" and r2.get("state") == "done" and "4127" in (r2.get("text") or ""),
                 "Codex said %r, Antigravity said %r" % ((r1.get("text") or "").strip()[:30], (r2.get("text") or "").strip()[:30]))

        # B7. a run stopped by the lead leaves nothing running
        d = folder("b7")
        code, r = js(env, "run", "codex", "-m", "gpt-6-luna", "-e", "low", "--access", "write", "-C", d, "--no-memory",
                     "Run the shell command `sleep 240` once, wait for it to end, then reply DONE.")
        rid, seen = r.get("id"), None
        for _ in range(90):
            code, cur = js(env, "result", rid)
            if cur.get("state") == "running" and cur.get("child_pid"):
                seen = cur.get("child_pid")
                if (cur.get("tools") or 0) >= 1 or time.time() - (cur.get("started") or time.time()) > 25:
                    break
            if cur.get("state") not in ("running", "queued", "starting", None):
                break
            time.sleep(1)
        polycrew(env, "cancel", rid)
        time.sleep(3)
        code, cur = js(env, "result", rid)
        alive = subprocess.run(["/bin/ps", "-p", str(seen or 0)], stdout=subprocess.DEVNULL).returncode == 0 if seen else None
        sleepers = subprocess.run(["/usr/bin/pgrep", "-f", "sleep 240"], stdout=subprocess.PIPE).stdout.decode().split()
        step("B7.", "a run the lead stops leaves nothing running", cur.get("state") == "cancelled" and alive is False and not sleepers,
             "state %s, the CLI's process still there: %s, `sleep 240` processes left: %d" % (cur.get("state"), alive, len(sleepers)))

        # B8. the lead turns an agent while it works
        d = folder("b8")
        code, r1 = js(env, "run", "codex", "-m", "gpt-6-luna", "-e", "low", "--access", "write", "-C", d, "-n", "turn", "--no-memory",
                      "Write a.txt containing the word alpha. Then run the shell command `sleep 45`. Then write c.txt containing the word gamma. Reply DONE.")
        for _ in range(60):
            code, cur = js(env, "result", r1.get("id"))
            if os.path.exists(os.path.join(d, "a.txt")) or cur.get("state") not in ("running", "queued", "starting", None):
                break
            time.sleep(1)
        was = cur.get("state")
        code, r2 = js(env, "steer", "turn", "--wait", "600", "Change of plan: do not write c.txt. Write b.txt containing the word beta, then reply with the names of the files you wrote.")
        code, first = js(env, "result", r1.get("id"))
        step("B8.", "the lead turns an agent while it works, the same conversation goes on",
             was == "running" and r2.get("state") == "done" and os.path.exists(os.path.join(d, "b.txt")) and bool(first.get("native_session")) and first.get("native_session") == r2.get("native_session"),
             "the first run was %s when turned and ended %s; the new turn ended %s; a.txt %s, b.txt %s, c.txt %s; one thread: %s" % (
                 was, first.get("state"), r2.get("state"), os.path.exists(os.path.join(d, "a.txt")), os.path.exists(os.path.join(d, "b.txt")),
                 os.path.exists(os.path.join(d, "c.txt")), first.get("native_session") == r2.get("native_session")))

        # B9. the records
        code, out, err = polycrew(env, "stats")
        step("B9.", "the records", code == 0 and "codex" in out, "polycrew stats names codex: %s | first line: %s" % ("codex" in out, (out.strip().splitlines() or [""])[0][:90]))

    if part in ("all", "agy") and "agy" in ready:
        print("== C. Antigravity the way a lead uses it", flush=True)

        def pick(*parts):
            for want in parts:
                for m in ids("agy"):
                    if want in m:
                        return m
            return (ids("agy") or [None])[0]

        def tools_of(rid):
            names = []
            try:
                with open(os.path.join(home, "runs", rid or "none", "events.jsonl"), errors="replace") as f:
                    for line in f:
                        try:
                            e = json.loads(line)
                        except ValueError:
                            continue
                        if e.get("kind") == "tool" and e.get("name") not in names:
                            names.append(e.get("name"))
            except OSError:
                pass
            return names
        eye, cheap, other = pick("neon-medium", "neon", "-medium"), pick("hydrogen-low", "-low"), pick("neon-low", "carbon-low", "-low")
        shell = ("run_command", "send_command_input")
        d = folder("c0")
        clip, voice, why = make_media(d)

        # C1. a video: the picture, what moves, and the words spoken, read by the model itself
        if not clip:
            skip("C1.", "a video given to Antigravity", why)
        else:
            code, r = js(env, "run", "agy", "-m", eye, "--access", "read", "-C", folder("c1"), "--no-memory", "--attach", clip, "--wait", "600",
                         "Watch and listen to the attached video yourself with your own file tool, no shell and no script. Three short lines: "
                         "1) the screen colour in the first half, 2) the screen colour in the second half, what moves there and in which direction, "
                         "3) the exact words the voice says.")
            text, used = (r.get("text") or "").lower(), tools_of(r.get("id"))
            step("C1.", "a video given to Antigravity (%s)" % eye,
                 r.get("state") == "done" and all(w in text for w in ("red", "blue", "yellow", "lighthouse")) and "right" in text and not [t for t in used if t in shell],
                 "state %s, %ss, input %s tokens, tools %s, answer %r" % (r.get("state"), r.get("duration_s"), (r.get("usage") or {}).get("input"), used, " ".join(text.split())[:230]))

        # C2. an audio file
        if not voice:
            skip("C2.", "an audio file given to Antigravity", why)
        else:
            code, r = js(env, "run", "agy", "-m", eye, "--access", "read", "-C", folder("c2"), "--no-memory", "--attach", voice, "--wait", "600",
                         "Listen to the attached audio file yourself with your own file tool, no shell and no script. Reply with the exact words spoken, nothing else.")
            text, used = (r.get("text") or "").lower(), tools_of(r.get("id"))
            step("C2.", "an audio file given to Antigravity (%s)" % eye,
                 r.get("state") == "done" and "marigold" in text and ("42" in text or "forty" in text) and not [t for t in used if t in shell],
                 "state %s, %ss, tools %s, answer %r" % (r.get("state"), r.get("duration_s"), used, " ".join(text.split())[:120]))

        # C3. a picture
        d = folder("c3")
        png = os.path.join(d, "swatch.png")
        red_png(png)
        code, r = js(env, "run", "agy", "-m", cheap, "--access", "read", "-C", d, "--no-memory", "--attach", png, "--wait", "600",
                     "The attached picture is filled with one colour. Reply with that colour's common English name, one word.")
        step("C3.", "a picture given to Antigravity (%s)" % cheap, r.get("state") == "done" and "red" in (r.get("text") or "").lower(),
             "state %s, answer %r" % (r.get("state"), (r.get("text") or "").strip()[:40]))

        # C4. one conversation that moves to another model
        d = folder("c4")
        code, r1 = js(env, "run", "agy", "-m", cheap, "--access", "read", "-C", d, "-n", "gtalk", "--no-memory", "--wait", "600",
                      "Remember this word for later: tamarind. Reply with exactly: NOTED")
        code, r2 = js(env, "send", "gtalk", "-m", other, "--wait", "600", "Which word did I ask you to remember? Reply with that one word in capital letters only.")
        step("C4.", "a conversation that keeps its context and moves to another model (%s, then %s)" % (cheap, other),
             "TAMARIND" in (r2.get("text") or "") and bool(r1.get("native_session")) and r1.get("native_session") == r2.get("native_session")
             and r1.get("model_seen") == cheap and r2.get("model_seen") == other,
             "turn 2 said %r, one conversation: %s, the CLI named its model as %s, then %s" % (
                 (r2.get("text") or "").strip()[:20], r1.get("native_session") == r2.get("native_session"), r1.get("model_seen"), r2.get("model_seen")))

        # C5. write access (file edits, no shell), an expected file and the lead's check
        d = folder("c5")
        Path(d, "check.py").write_text("import json\nd = json.load(open('report.json'))\nassert d == {'sum': 1275, 'count': 50}, d\nprint('ok')\n")
        code, r = js(env, "run", "agy", "-m", other, "--access", "write", "-C", d, "--no-memory", "--expect", "report.json",
                     "--check", "/usr/bin/python3 check.py", "--wait", "900",
                     "Write report.json in this folder: a JSON object with the keys sum and count for the whole numbers 1 to 50.")
        used = tools_of(r.get("id"))
        step("C5.", "write access with no shell, an expected file and the lead's check (%s)" % other,
             r.get("state") == "done" and (r.get("check") or {}).get("passed") is True and os.path.exists(os.path.join(d, "report.json")),
             "state %s, check %s, files %s, tools %s" % (r.get("state"), r.get("check"), str(r.get("files"))[:110], used))

        # C6. an answer that must follow a schema
        d = folder("c6")
        schema = os.path.join(d, "schema.json")
        Path(schema).write_text(json.dumps({"type": "object", "properties": {"capital": {"type": "string"}, "letters": {"type": "integer"}},
                                            "required": ["capital", "letters"], "additionalProperties": False}))
        code, r = js(env, "run", "agy", "-m", cheap, "--access", "read", "-C", d, "--no-memory", "--schema", schema, "--wait", "600",
                     "The capital of Japan and the number of letters in its English name.")
        try:
            got = json.loads(r.get("text") or "")
        except ValueError:
            got = None
        step("C6.", "an answer in the lead's JSON shape (%s)" % cheap, r.get("state") == "done" and got == {"capital": "Tokyo", "letters": 5},
             "state %s, answer %s" % (r.get("state"), (r.get("text") or "").strip()[:80]))

        # C7. Antigravity's answer handed to Codex
        if "codex" not in ready:
            skip("C7.", "Antigravity's answer handed to Codex", "codex is not ready")
        else:
            d = folder("c7")
            code, r1 = js(env, "run", "agy", "-m", cheap, "--access", "read", "-C", d, "--no-memory", "--wait", "600",
                          "Invent a product code made of the word CEDAR and the number 9053 joined by a hyphen. Reply with only that code.")
            code, r2 = js(env, "run", "codex", "-e", "low", "--access", "read", "-C", d, "--no-memory", "--from", r1.get("id") or "none", "--wait", "600",
                          "Another agent's answer is above. Reply with only the number inside the product code it gave.")
            step("C7.", "Antigravity's answer handed to Codex", r1.get("state") == "done" and r2.get("state") == "done" and "9053" in (r2.get("text") or ""),
                 "Antigravity said %r, Codex said %r" % ((r1.get("text") or "").strip()[:30], (r2.get("text") or "").strip()[:30]))

        # C8. a run stopped by the lead leaves no process
        d = folder("c8")
        code, r = js(env, "run", "agy", "-m", cheap, "--access", "read", "-C", d, "--no-memory",
                     "Write, in your answer only, the whole numbers from 1 to 4000, one per line, each followed by its square and its cube.")
        rid, seen = r.get("id"), None
        for _ in range(60):
            code, cur = js(env, "result", rid)
            if cur.get("state") == "running" and cur.get("child_pid"):
                seen = cur.get("child_pid")
                if time.time() - (cur.get("started") or time.time()) > 12:
                    break
            if cur.get("state") not in ("running", "queued", "starting", None):
                break
            time.sleep(1)
        polycrew(env, "cancel", rid)
        time.sleep(3)
        code, cur = js(env, "result", rid)
        alive = subprocess.run(["/bin/ps", "-p", str(seen or 0)], stdout=subprocess.DEVNULL).returncode == 0 if seen else None
        step("C8.", "a run the lead stops leaves nothing running", cur.get("state") == "cancelled" and alive is False,
             "state %s, the CLI's process still there: %s" % (cur.get("state"), alive))

        # C9. a picture made by Antigravity's own image tool (Google's image model behind it)
        d = folder("c9")
        code, r = js(env, "run", "agy", "-m", cheap, "--access", "write", "-C", d, "--no-memory", "--expect", "apple.jpg", "--fix-rounds", "0", "--wait", "1500",
                     "Make one picture with your image generation tool (through your image-generator subagent if that is how you reach it), with "
                     "the image name apple: a single red apple on a plain white table, soft daylight, a photograph. One call only. End with the "
                     "tool's result: the saved file's name, or its exact error text.", timeout=1600)
        made = os.path.join(d, "apple.jpg")
        head = open(made, "rb").read(12) if os.path.exists(made) else b""
        is_picture = head[:8] == b"\x89PNG\r\n\x1a\n" or head[:3] == b"\xff\xd8\xff" or head[8:12] == b"WEBP"
        said = " ".join(("%s %s" % (r.get("text") or "", r.get("error") or "")).split())
        if is_picture:
            step("C9.", "a picture made by Antigravity's image tool", True, "apple.jpg, %d bytes, brought in by the bridge; tries %s" % (os.path.getsize(made), r.get("tries")))
        elif r.get("fail_kind") == "capacity" or "capacity" in said.lower() or "503" in said:
            skip("C9.", "a picture made by Antigravity's image tool", "Google's image model had no capacity, also after the bridge's waits (%s): %s" % (r.get("tries"), said[-160:]))
        else:
            step("C9.", "a picture made by Antigravity's image tool", False, "state %s, no picture file; %s" % (r.get("state"), said[-220:]))

    if part in ("all", "agy2") and "agy" in ready:
        models = ids("agy")
        cheap = "gemini-4-neon-low" if "gemini-4-neon-low" in models else models[0]
        maker = "gemini-4-carbon-high" if "gemini-4-carbon-high" in models else cheap

        def capacity(r):
            said = " ".join(("%s %s" % (r.get("text") or "", r.get("error") or "")).split())
            return r.get("fail_kind") == "capacity" or "capacity" in said.lower() or "503" in said, said

        def jpeg(path):
            return os.path.exists(path) and open(path, "rb").read(3) == b"\xff\xd8\xff"

        def mean_rgb(path):                                         # the middle of the picture, by this Mac's own tools
            raw = path + ".rgb"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", path, "-vf", "crop=iw/5:ih/5,scale=8:8", "-f", "rawvideo", "-pix_fmt", "rgb24", raw],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            b = open(raw, "rb").read() if os.path.exists(raw) else b""
            return [sum(b[i::3]) // max(1, len(b) // 3) for i in range(3)] if b else None

        # D1. a picture made, then edited from it as the reference
        d = folder("d1")
        code, r = js(env, "run", "agy", "-m", maker, "--access", "write", "-C", d, "--no-memory", "--expect", "ball.jpg", "--fix-rounds", "0", "--wait", "1500",
                     "Make one picture with your image generation tool (through your image-generator subagent if that is how you reach it), with "
                     "the image name ball: one large plain red rubber ball that fills the middle of the frame, on a plain white floor, soft "
                     "daylight, a photograph. One call only. End with the tool's result: the saved file's name, or its exact error text.", timeout=1600)
        src = os.path.join(d, "ball.jpg")
        no_room, said = capacity(r)
        if not jpeg(src):
            (skip if no_room else lambda *a: step(a[0], a[1], False, a[2]))("D1.", "a picture made and then edited from it as the reference",
                                                                         "no first picture (tries %s): %s" % (r.get("tries"), said[-160:]))
        else:
            code, r2 = js(env, "send", r.get("session") or "none", "--attach", src, "--expect", "ball2.jpg", "--fix-rounds", "0", "--wait", "1500",
                          "Now edit that picture with your image generation tool: give the tool the full path of the attached file ball.jpg as the "
                          "picture to edit and the image name ball2. The edit: the ball becomes plain blue; the floor, the light, the framing and the "
                          "ball's size and place stay exactly as they are. One call only. End with the tool's result and the parameters you used.",
                          timeout=1600)
            out = os.path.join(d, "ball2.jpg")
            no_room, said = capacity(r2)
            if jpeg(out):
                a, b = mean_rgb(src), mean_rgb(out)
                ok = bool(a and b and a[0] > a[2] + 40 and b[2] > b[0] + 40)
                step("D1.", "a picture made and then edited from it as the reference (%s)" % maker, ok,
                     "middle of the first picture rgb %s, of the edit rgb %s; tries %s then %s" % (a, b, r.get("tries"), r2.get("tries")))
            elif no_room:
                skip("D1.", "a picture made and then edited from it as the reference", "the first picture came, the edit met no capacity (%s): %s" % (r2.get("tries"), said[-160:]))
            else:
                step("D1.", "a picture made and then edited from it as the reference", False, "state %s, no edited file; %s" % (r2.get("state"), said[-220:]))

        # D2. two CLIs side by side, started without waiting, each read from the inbox
        if "codex" not in ready:
            skip("D2.", "Antigravity and Codex side by side", "codex is not ready")
        else:
            d = folder("d2")
            t = time.time()
            code, a = js(env, "run", "agy", "-m", cheap, "--access", "read", "-C", d, "--no-memory", "Reply with only the word ALDER and nothing else.")
            code, b = js(env, "run", "codex", "-e", "low", "--access", "read", "-C", d, "--no-memory", "Reply with only the word BIRCH and nothing else.")
            code, ra = js(env, "wait", a.get("id") or "none", "--timeout", "600", timeout=700)
            code, rb = js(env, "wait", b.get("id") or "none", "--timeout", "600", timeout=700)
            overlap = bool(ra.get("started") and rb.get("started") and ra.get("ended") and rb.get("ended")
                           and max(ra["started"], rb["started"]) < min(ra["ended"], rb["ended"]))
            step("D2.", "Antigravity and Codex side by side", ra.get("state") == "done" and rb.get("state") == "done"
                 and "ALDER" in (ra.get("text") or "") and "BIRCH" in (rb.get("text") or ""),
                 "both done in %.0fs, %s" % (time.time() - t, "their turns overlapped" if overlap else "one after the other (the Mac was busy: the bridge queued the second)"))

        # D3. an agent turned in the middle of its work
        d = folder("d3")
        code, r = js(env, "run", "agy", "-m", cheap, "--access", "read", "-C", d, "--no-memory", "-n", "steered",
                     "Write, in your answer only, the whole numbers from 1 to 3000, one per line, each followed by its square and its cube.")
        for _ in range(60):
            code, cur = js(env, "result", r.get("id") or "none")
            if cur.get("state") == "running" and time.time() - (cur.get("started") or time.time()) > 10:
                break
            if cur.get("state") not in ("running", "queued", "starting", None):
                break
            time.sleep(1)
        code, s = js(env, "steer", r.get("session") or "none", "Stop that list. Reply with only the word PAPAYA and nothing else.", "--wait", "600", timeout=700)
        code, first = js(env, "result", r.get("id") or "none")
        step("D3.", "an agent turned in the middle of its work (%s)" % cheap, s.get("state") == "done" and "PAPAYA" in (s.get("text") or "")
             and s.get("session") == r.get("session") and first.get("state") in ("cancelled", "done"),
             "first turn %s, the steered turn %s in the same session: %r" % (first.get("state"), s.get("state"), (s.get("text") or "").strip()[:30]))

        # D4. a session of two turns handed to another CLI whole
        if "codex" not in ready:
            skip("D4.", "a two-turn Antigravity session handed to Codex whole", "codex is not ready")
        else:
            d = folder("d4")
            code, r1 = js(env, "run", "agy", "-m", cheap, "--access", "read", "-C", d, "--no-memory", "--wait", "600", "Reply with only this line: the gate code is HAZEL-3317.")
            code, r2 = js(env, "send", r1.get("session") or "none", "--wait", "600", "Reply with only this line: the meeting is on Thursday.")
            code, r3 = js(env, "run", "codex", "-e", "low", "--access", "read", "-C", d, "--no-memory", "--from", r1.get("session") or "none", "--wait", "600",
                          "Another agent's answers are above. Reply with one line in English: the gate code and the day of the meeting.")
            said = (r3.get("text") or "")
            step("D4.", "a two-turn Antigravity session handed to Codex whole", r3.get("state") == "done" and "3317" in said and "thursday" in said.lower(),
                 "Codex said %r" % " ".join(said.split())[:80])

        # D5. a page read from the web by the agent itself
        d = folder("d5")
        code, r = js(env, "run", "agy", "-m", cheap, "-C", d, "--no-memory", "--wait", "600",
                     "Open https://example.com yourself with your own web or browser tool and reply with only the page's main heading, word for word. "
                     "If you have no tool that can open a web page in this run, reply with only: NO WEB TOOL.")
        said = " ".join((r.get("text") or r.get("error") or "").split())
        tools = sorted({e.get("name") for e in (js(env, "result", r.get("id") or "none", "--events", "80")[1].get("events") or []) if e.get("kind") == "tool"})
        if "NO WEB TOOL" in said:
            skip("D5.", "a web page read by Antigravity itself", "the run had no web tool (access %s, tools %s)" % (r.get("access"), tools))
        else:
            step("D5.", "a web page read by Antigravity itself (access %s)" % r.get("access"), r.get("state") == "done" and "example domain" in said.lower(),
                 "said %r, tools %s" % (said[:60], tools))

    print("%d steps failed, %d skipped, %ds, home %s" % (len(failed), len(skipped), time.time() - t0, tmp), flush=True)
    print("LIVE MODELS PASSED" if not failed else "LIVE MODELS FAILED: " + ", ".join(failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
