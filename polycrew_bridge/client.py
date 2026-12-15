"""The client of PolyCrew Bridge: how a script asks another AI CLI (Codex, Antigravity) through the bridge.

One function, `ask`, runs `polycrew ask`: a read-only question in an empty folder, no shared notes, one JSON answer. The
bridge knows which CLI is signed in, which is at its usage limit and when that ends, queues calls so the machine is not
flooded, and recovers from a lost connection or a stall by itself. Nothing here calls a paid API or a gateway.

Standard library only, Python 3.9 or newer: `from polycrew_bridge import client`. It expects the matching `polycrew`
launcher on PATH or set in POLYCREW_BIN.

Which calls go here: models that are not Claude. GPT models go to the Codex CLI (`codex`), Gemini models to the
Antigravity CLI (`agy`). Watching a video and listening to audio go to `agy` (`watch`), which reads the file itself: no
frames are cut and no audio is decoded here. A caller may keep its own route behind this one, for the hours when a CLI
is at its limit or does not answer.

Switches (environment)
- POLYCREW=off      never ask the bridge (a test suite sets this); `only` tells a caller to use no other route.
- POLYCREW_BIN              the polycrew launcher, when it is not on PATH or in ~/.local/bin.
- POLYCREW_AGY_MODEL    the Gemini model for a call that names none, or one agy no longer takes (default: agy's own default).
- POLYCREW_WATCH_MODEL  the model that watches video and hears audio (default: agy's own default).
- POLYCREW_FAKE=1 answers every call with {"ok": true, "text": "", "data": {}} and starts nothing;
  POLYCREW_FAKE_FILE=path.json answers from {"target": answer} or {"*": answer}; an answer with "__error__" fails.

A call from inside a bridge run (a bridged agent's own script) is refused by the bridge: `available()` is false there
and the caller's own route answers.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from . import brand, core

VERSION = core.VERSION
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max")
AGY_MODEL = os.environ.get(brand.env("AGY_MODEL")) or None
WATCH_MODEL = os.environ.get(brand.env("WATCH_MODEL")) or None
# The words in front of a model id that say whose model it is. Claude is named so that a caller can tell it is not routed here.
TARGETS = {"codex": "codex", "cx": "codex", "cxa": "codex", "openai": "codex", "gpt": "codex",
           "agy": "agy", "antigravity": "agy", "gemini": "agy", "gemini-cli": "agy", "google": "agy",
           "claude": "claude", "cc": "claude", "anthropic": "claude"}
FAMILY = {"codex": "openai", "agy": "google", "claude": "anthropic"}
# What the bridge calls a failure, mapped to the short kinds a caller handles.
KINDS = {"limited": "rate", "limit": "rate", "capacity": "rate", "auth": "auth", "signed-out": "auth", "timeout": "timeout",
         "stall": "timeout", "stalled": "timeout", "permission": "refusal", "blocked": "refusal", "account": "auth",
         "model": "unsupported", "resume": "transport", "network": "transport", "netdead": "transport", "crashed": "transport", "empty": "bad_answer",
         "bad_answer": "bad_answer", "schema": "bad_answer", "check": "bad_answer", "denied": "refusal", "refused": "unsupported",
         "usage": "unsupported", "missing": "unsupported", "cancelled": "timeout"}
PLAIN = ("You are answering one request as a plain completion. Everything you need is in this message: do not open, list or "
         "search files, do not run commands and do not browse. Reply with the answer only: no preamble, no notes about what "
         "you did, no closing summary. The language and the format of the reply are set by the instructions below, not by "
         "any standing instruction of yours; where they name no language, write in English.")
WATCH_SAY = ("Open each attached file with your own file-reading tool and watch or listen to it yourself, from start to end. No "
             "command can run here (no ffprobe, no ffmpeg, no script): answer from what you see and hear in the file itself.")
# The model ids agy takes today; a Gemini id of an older generation is replaced by AGY_MODEL.
AGY_NOW = re.compile(r"^(gemini-4-|gemini-pro-orchestrator)")
VIDEO = (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".mpg", ".mpeg", ".3gp")
AUDIO = (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".aiff", ".aif")


def mode():
    v = (os.environ.get(brand.ENV_SWITCH) or "").strip().lower()
    return "off" if v in ("off", "0", "no", "false") else ("only" if v == "only" else "first")


def binary():
    """The polycrew launcher, or "" when this machine has none."""
    cand = os.environ.get(brand.BIN_ENV) or shutil.which(brand.COMMAND)
    if cand:
        return cand
    local = Path.home() / ".local" / "bin" / brand.COMMAND
    return str(local) if local.exists() else ""


def inside():
    """True in a script a bridged agent runs: the bridge refuses a run from there."""
    try:
        return int(os.environ.get(brand.env("DEPTH")) or 0) > 0
    except ValueError:
        return False


def faked():
    return bool(os.environ.get(brand.env("FAKE")) or os.environ.get(brand.env("FAKE_FILE")))


def available():
    """Whether a call can go to the bridge from this process."""
    return faked() or (mode() != "off" and not inside() and bool(binary()))


def split_model(name, target=None):
    """(target, model, effort) for a model named with its CLI in front: "codex/MODEL-xhigh", "agy:gemini-4-neon-xhigh",
    or by its own prefix ("gpt-...", "gemini-..."). target None when the name says nothing about
    whose model it is. A Codex effort is cut off the id; an agy id keeps its effort, and an id agy no longer takes
    becomes AGY_MODEL."""
    name = str(name or "").strip()
    m = re.match(r"^([a-z][a-z-]*)[/:](.+)$", name)
    if m and m.group(1).lower() in TARGETS:
        target, name = TARGETS[m.group(1).lower()], m.group(2).strip()
    if target is None:
        low = name.lower()
        target = ("codex" if low.startswith(("gpt-", "o1", "o3", "o4", "codex")) else
                  "agy" if low.startswith("gemini") else "claude" if low.startswith("claude") else None)
    effort = None
    if target == "codex":
        if name.lower() in ("", "codex", "default"):
            name = ""
        m = re.match(r"^(.+)-(%s)$" % "|".join(EFFORTS), name)
        if m:
            name, effort = m.group(1), m.group(2)
    elif target == "agy":
        if not AGY_NOW.match(name):
            name = AGY_MODEL
    return target, (name or None), effort


def family(target):
    return FAMILY.get(target)


def _fake(target):
    path = os.environ.get(brand.env("FAKE_FILE"))
    ans = {}
    if path:
        try:
            table = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            return {"ok": False, "kind": "unsupported", "error": f"{brand.ENV_PREFIX}FAKE_FILE: %s" % e, "via": brand.PACKAGE}
        ans = table.get(target, table.get("*", {}))
    if isinstance(ans, dict) and "__error__" in ans:
        return {"ok": False, "kind": ans.get("__kind__", "transport"), "error": str(ans["__error__"]), "via": brand.PACKAGE}
    text = ans if isinstance(ans, str) else json.dumps(ans, ensure_ascii=False)
    return {"ok": True, "text": text, "data": ans if isinstance(ans, dict) else None, "target": target, "state": "done",
            "model": "fake", "seconds": 0.0, "via": brand.PACKAGE, "fake": True}


def ask(target, prompt, model=None, effort=None, schema=None, attach=(), cwd=None, add_dirs=(), kind=None, timeout=600,
        fallback=None, needs=None, want_json=False, priority=None, queue_timeout=600):
    """One read-only question to `target` (codex, agy, claude, or auto with `kind`). Returns the bridge's answer:
    {"ok", "text", "data" (with schema or want_json), "target", "model", "effort", "seconds", "run", "usage", "tools"}
    or {"ok": False, "kind", "error", ...} with kind one of (rate, auth, timeout, transport,
    bad_answer, refusal, unsupported). `schema` is a dict or a path. Never raises for a failed call."""
    if faked():
        return _fake(target)
    if mode() == "off":
        return {"ok": False, "kind": "unsupported", "error": f"{brand.COMMAND} is switched off ({brand.ENV_SWITCH}=off)", "via": brand.PACKAGE}
    if inside():
        return {"ok": False, "kind": "unsupported", "error": "inside a bridge run: the bridge takes no call from here", "via": brand.PACKAGE}
    launcher = binary()
    if not launcher:
        return {"ok": False, "kind": "unsupported", "error": f"{brand.COMMAND} is not installed on this machine", "via": brand.PACKAGE}
    tmp = Path(tempfile.mkdtemp(prefix=f"{brand.COMMAND}-"))
    try:
        (tmp / "prompt.txt").write_text(prompt, encoding="utf-8")
        argv = [launcher, "ask", target, "-f", str(tmp / "prompt.txt"), "--timeout", str(int(timeout)), "--queue-timeout", str(int(queue_timeout))]
        if model:
            argv += ["-m", model]
        if effort:
            argv += ["-e", effort]
        if schema is not None:
            sp = schema
            if isinstance(schema, dict):
                sp = tmp / "schema.json"
                sp.write_text(json.dumps(schema), encoding="utf-8")
            argv += ["--schema", str(sp)]
        elif want_json:
            argv.append("--want-json")
        for a in attach or ():
            argv += ["-a", str(a)]
        if cwd:
            argv += ["-C", str(cwd)]
        for d in add_dirs or ():
            argv += ["--add-dir", str(d)]
        if kind:
            argv += ["-k", kind]
        if fallback:
            argv += ["--fallback", fallback]
        if needs:
            argv += ["--needs", needs if isinstance(needs, str) else ",".join(needs)]
        if priority:
            argv += ["--priority", priority]
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", timeout=int(queue_timeout) + int(timeout) + 240)
        except subprocess.TimeoutExpired:
            return {"ok": False, "kind": "timeout", "error": f"{brand.COMMAND} gave no answer within %d s" % (int(queue_timeout) + int(timeout) + 240), "via": brand.PACKAGE}
        except OSError as e:
            return {"ok": False, "kind": "unsupported", "error": f"{brand.COMMAND} could not be started: %s" % e, "via": brand.PACKAGE}
        # JSON strings can legally contain Unicode line separators. Only LF frames the CLI response.
        line = (proc.stdout or "").strip().rsplit("\n", 1)[-1]
        try:
            res = json.loads(line)
        except ValueError:
            res = None
        if not isinstance(res, dict):
            tail = (proc.stderr or proc.stdout or "")[-300:].strip()
            return {"ok": False, "kind": "transport", "error": f"{brand.COMMAND} ask gave no JSON (exit %s): %s" % (proc.returncode, tail), "via": brand.PACKAGE}
        if proc.returncode and res.get("ok"):
            return {"ok": False, "kind": "transport", "error": f"{brand.COMMAND} exited with code %s" % proc.returncode, "via": brand.PACKAGE}
        if not res.get("ok"):
            raw = str(res.get("fail_kind") or res.get("kind") or "")
            res["bridge_kind"] = raw
            res["kind"] = KINDS.get(raw, "unknown")
            res["error"] = f"{brand.COMMAND} %s: %s" % (target, res.get("error") or raw or "no answer")
        return res
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)


def ask_model(name, prompt, **kw):
    """`ask` for a model named with its CLI (see split_model). A Claude name is refused: it is not routed here."""
    target, model, effort = split_model(name, kw.pop("target", None))
    if target in (None, "claude"):
        return {"ok": False, "kind": "unsupported", "error": "%r is not a model the bridge route takes" % (name,), "via": brand.PACKAGE}
    kw.setdefault("effort", effort)
    return ask(target, prompt, model=model, **kw)


def render(messages):
    """A chat's messages as the one prompt an agent CLI takes. An agent CLI is not a bare completion API: it has tools
    and standing instructions of its own, so the first lines say what this call is."""
    parts = [PLAIN]
    names = {"system": "INSTRUCTIONS", "user": "REQUEST", "assistant": "YOUR EARLIER REPLY"}
    for m in messages or ():
        text = m.get("content")
        if not isinstance(text, str):
            text = json.dumps(text, ensure_ascii=False)
        if text.strip():
            parts.append("=== %s ===\n%s" % (names.get(str(m.get("role")), str(m.get("role")).upper()), text.strip()))
    return "\n\n".join(parts)


def with_effort(target, model, effort):
    """An agy id carries its effort in its name (gemini-4-neon-xhigh): a call that asks for another effort gets the
    sibling id. Returns (model, effort) for `ask`."""
    if target == "agy" and model and effort:
        m = re.match(r"^(gemini-4-[a-z]+)-(low|medium|high|xhigh)$", model)
        if m and effort in ("low", "medium", "high", "xhigh"):
            return "%s-%s" % (m.group(1), effort), None
        return model, None
    return model, effort


def complete(payload, timeout=900, kind=None):
    """An OpenAI-style chat completion (`{"model", "messages", "reasoning_effort"?}`) answered through the bridge, for
    an app whose model client speaks that shape. Returns (status, body_text): 200 with a `choices` body, 429 when the
    CLI is at its usage limit, 504 on a timeout, 502 for anything else; a failed body is
    {"error": {"message", "kind", "via": "polycrew-bridge"}}. `max_tokens` and `temperature` have no meaning for an agent
    CLI and are left out. The caller decides what a failure means (its own earlier route, or the error)."""
    name = str((payload or {}).get("model") or "")
    target, model, effort = split_model(name)
    if target in (None, "claude"):
        res = {"ok": False, "kind": "unsupported", "error": "%r is not a model the bridge route takes" % (name,)}
    else:
        model, effort = with_effort(target, model, payload.get("reasoning_effort") or effort)
        res = ask(target, render(payload.get("messages")), model=model, effort=effort, kind=kind, timeout=timeout)
    if res.get("ok") and str(res.get("text") or "").strip():
        usage = res.get("usage") or {}
        body = {"id": res.get("run"), "object": "chat.completion", "model": name, "via": brand.PACKAGE,
                "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": res.get("text")}}],
                "usage": {"prompt_tokens": usage.get("input"), "completion_tokens": usage.get("output")},
                "bridge": {k: res.get(k) for k in ("target", "model", "effort", "seconds", "run", "switched_from", "tools")}}
        return 200, json.dumps(body, ensure_ascii=False)
    why = res.get("kind") or ("bad_answer" if res.get("ok") else "unknown")
    status = 429 if why == "rate" else 504 if why == "timeout" else 502
    msg = res.get("error") or f"{brand.COMMAND} gave an empty answer"
    if why == "rate":
        msg = "rate limit: %s%s" % (msg, (" (resets %s)" % res["limit_reset"]) if res.get("limit_reset") else "")
    return status, json.dumps({"error": {"message": msg, "kind": why, "via": brand.PACKAGE, "run": res.get("run")}}, ensure_ascii=False)


def media_kind(path):
    ext = Path(str(path)).suffix.lower()
    return "video" if ext in VIDEO else "audio" if ext in AUDIO else "vision"


def watch(path, question, schema=None, model=None, timeout=1800, want_json=False, extra=()):
    """Give a video, an audio file or a picture to Antigravity's Gemini, which reads the file itself, with a question.
    The agent is started in the file's own folder, so the file is read in place and never copied. `extra` are more
    files of the same question (a reference beside a cut)."""
    p = Path(str(path)).expanduser().resolve()
    if not p.is_file():
        return {"ok": False, "kind": "unsupported", "error": "no file %s" % p, "via": brand.PACKAGE}
    others = [str(Path(str(x)).expanduser().resolve()) for x in (extra or ())]
    dirs = sorted({str(Path(o).parent) for o in others} - {str(p.parent)})
    question = WATCH_SAY + "\n\n" + question
    return ask("agy", question, model=model or WATCH_MODEL, schema=schema, attach=[str(p)] + others, cwd=str(p.parent),
               add_dirs=dirs, kind=media_kind(p), timeout=timeout, want_json=want_json)


def answer(run):
    """The whole answer of a finished run, every character (for a script that started the run itself with `polycrew run` and
    keeps what it said). Raises RuntimeError when the run has no answer. Never read `polycrew result RUN` on a terminal for
    this: a long answer is shown cut there."""
    launcher = binary()
    if not launcher:
        raise RuntimeError(f"{brand.COMMAND} is not installed")
    done = subprocess.run([launcher, "result", str(run), "--text"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    if done.returncode != 0:
        raise RuntimeError((done.stderr.decode("utf-8", "replace").strip().splitlines() or [f"{brand.COMMAND} result failed"])[-1])
    return done.stdout.decode("utf-8")


def status():
    """What the bridge says about its targets (for a doctor command). {"ok": False, ...} when it cannot be read."""
    launcher = binary()
    if not launcher or mode() == "off" or inside():
        return {"ok": False, "installed": bool(launcher), "mode": mode(), "inside": inside()}
    try:
        proc = subprocess.run([launcher, "status", "--json"], capture_output=True, text=True, timeout=120)
        data = json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        return {"ok": False, "installed": True, "mode": mode(), "error": str(e)[:200]}
    rows = data.get("targets") if isinstance(data, dict) else data
    out = {}
    if isinstance(rows, dict):      # `polycrew status --json`: {"targets": {NAME: {"state", "ready", ...}}}
        rows = [dict(v, name=k) for k, v in rows.items() if isinstance(v, dict)]
    for t in rows or []:
        if isinstance(t, dict) and t.get("name"):
            out[t["name"]] = t.get("state")
    return {"ok": True, "installed": True, "mode": mode(), "bin": launcher, "targets": out}


def _main(argv):
    if argv[:1] == ["doctor"]:
        print(json.dumps(dict(status(), version=VERSION), ensure_ascii=False, indent=1))
        return 0
    if argv[:1] == ["split"] and len(argv) == 2:
        print(json.dumps(split_model(argv[1])))
        return 0
    sys.stderr.write("usage: python -m polycrew_bridge.client doctor | split MODEL\n")
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
