"""One door for anything that has to be watched or heard: `polycrew eye FILE "QUESTION"`.

What each family really takes in:

- Gemini on Antigravity (`--by agy`, the default) opens a video or an audio file itself: the sound whole, the picture at
  about one frame a second.
- GPT (`--by codex`, or `--by gpt`) takes pictures through the Codex CLI and nothing else: neither the picture nor the
  sound of a video or an audio file reaches the model there. Through an API gateway, when one is set, the same
  model hears audio itself, exactly (no video part exists there either, and pictures were read less surely through it
  than through the CLI). So GPT gets a video as labelled frame sheets through the CLI, with its own
  listening notes of the sound track from the gateway above the question; an audio file is heard through the gateway.

Frame by frame (`--range FROM-TO`, `--at T`, `--step S`): the file is re-made so that every frame carries its own time
and none is skipped (frames.py). Two families can read the same frames: `--by agy --by codex`."""
import os
import re
import tempfile

import hashlib

from . import brand, adapters, core, frames, gateway, router, runs, shrink

WATCH_SAY = ("Open the attached file with your own file-reading tool and watch or listen to it yourself, from start to end. "
             "Answer from what you see and hear in the file itself; give times as minutes and seconds of the file.")
HEAR = ("You hear part %d of %d of one recording's sound, from %s to %s of the whole. Write down what is said, word for word where you "
        "can, with the time of each passage counted from the start of the whole recording (this part begins at %s), and name music, "
        "noises, tone and pauses where they matter for the question below. Do not answer the question yet.\n\nThe question:\n%s")
PART = ("You are given part %d of %d of one longer %s, from %s to %s of the whole. %s Write careful notes of this part for the question "
        "below: what is shown and said, in order, with times counted from the start of the WHOLE file (this part begins at %s, so add "
        "that to the times you see). Do not answer the question yet and do not guess about the other parts.\n\nThe question:\n%s")
WHOLE = ("Below are the notes of every part of one %s, in order, each made by watching or hearing that part itself; times count from the "
         "start of the whole file. Answer the question from them, for the whole file. Where the notes of two parts meet, treat it as one "
         "continuous file.\n\n%s\n\nThe question:\n%s")
JOIN = ("Below are your own listening notes of every part of one recording's sound, in order%s. Answer the question from them%s. "
        "Give times counted from the start of the recording.\n\n%s\n\nThe question:\n%s")


def seconds_of(word):
    """A time as a person writes it: 83.5, 1:23.5 or 0:01:23.5."""
    w = str(word).strip().lower().rstrip("s")
    if not re.fullmatch(r"(\d+:){0,2}\d+(\.\d+)?", w):
        raise core.BridgeError("%r is not a time (seconds, or M:SS, or H:MM:SS, decimals allowed)" % (word,), code=2, kind="usage")
    total = 0.0
    for piece in w.split(":"):
        total = total * 60 + float(piece)
    return total


def clock(t):
    return "%d:%04.1f" % (int(t // 60), t - 60 * int(t // 60))


def window(range_=None, at=None, pad=None):
    """(start, end) in seconds from --range FROM-TO or --at T (with --pad on each side), or (None, None)."""
    if range_ and at is not None:
        raise core.BridgeError("name a range or a moment, not both", code=2, kind="usage")
    if range_:
        m = re.fullmatch(r"\s*([0-9:.]+)\s*(?:-|to|\.\.)\s*([0-9:.]+)\s*", str(range_))
        if not m:
            raise core.BridgeError("a range is FROM-TO in seconds or M:SS (for example 3.2-3.5 or 1:02-1:04), not %r" % (range_,), code=2, kind="usage")
        return seconds_of(m.group(1)), seconds_of(m.group(2))
    if at is not None:
        t = seconds_of(at)
        pad = 0.25 if pad is None else float(pad)
        return max(0.0, t - pad), t + pad
    return None, None


def start(path, question, by=None, range_=None, at=None, pad=None, step=None, tile=None, model=None, effort=None, timeout_s=None,
          priority=None, cfg=None, stop=None):
    """Start one reader per name in `by`. Returns a list of {"by", "run" (a run record) or "answer" (a gateway answer),
    "frames" (what was built, when frame by frame)}."""
    runs.lead_only("have a file watched")
    cfg = cfg or core.config()
    path = os.path.realpath(os.path.expanduser(str(path or "")))
    if not os.path.isfile(path):
        raise core.BridgeError("%s does not exist or is not a file" % core.short(path), code=2, kind="usage")
    question = (question or "").strip()
    if not question:
        raise core.BridgeError(f"say what to look or listen for: {brand.COMMAND} eye FILE \"QUESTION\"", code=2, kind="usage")
    kind = core.media_kind(path)
    if kind not in ("video", "audio"):
        raise core.BridgeError("%s is no video or audio file by its ending: give a picture or a document to a run with --attach" % core.short(path),
                               code=2, kind="usage")
    a, b = window(range_, at, pad)
    step = float(step) if step else 0.0
    exact = a is not None or step > 0
    if exact and kind != "video":
        raise core.BridgeError("frame by frame is for a video; an audio file is heard whole", code=2, kind="usage")
    tile = int(tile or 9)
    out = []
    gate = bool((cfg.get("gateway") or {}).get("url"))
    for who in (by or ["agy"]):
        who = str(who).strip().lower()
        target, m, e = router.parse(who)
        target = adapters.resolve(target)
        ad = adapters.get(target, cfg)
        _allowed(target, cfg)
        caps = ad.capabilities().get("inputs") or {}
        reads = str(caps.get(kind) or "").startswith("yes")
        # the reader's model, settled once for every path (plain, frame by frame, in parts): the lead's, else the eye
        # setting's where that names this CLI and the CLI lists it today, else the run's own default
        use = model or m
        if not use and reads:
            et, em, _ee = router.parse(str(cfg.get("eye") or ""))
            if adapters.resolve(et) == target and em and _listed(target, em):
                use = em
        if use and runs.denied(target, use, cfg):
            raise core.BridgeError("model %s is denied for %s by the bridge policy" % (use, target), code=1, kind="refused")
        req = {"target": target, "model": use, "effort": effort or e, "access": "read", "raw": True, "no_memory": True,
               "timeout_s": timeout_s, "priority": priority, "eye": 0, "tools_note": True}
        meta = None
        if reads:
            if exact:
                meta = frames.build(path, a, b, step, tile, want=("video",), cfg=cfg)
                req.update(prompt=frames.preface(meta) + "\n" + question, attach=[meta["video"]], cwd=meta["dir"], kind="video", watch=_lite(meta))
            else:
                budget = _budget(target, ad, cfg)
                if budget and os.path.getsize(path) > budget and not _fits(path, kind, budget):
                    out.append(_long(path, question, kind, who, target, req, budget, cfg))
                    continue
                req.update(prompt=WATCH_SAY + "\n\n" + question, attach=[path], cwd=os.path.dirname(path), kind=kind)
        elif kind == "audio" and target == "codex":
            out.append(_heard(path, question, model, cfg, timeout_s, stop))   # refused there, with the way on, when no gateway is set
            continue
        elif kind == "video" and str(caps.get("image") or "").startswith("yes"):
            # it reads pictures, not video: the frames go to it as labelled sheets
            most = int((cfg.get("watch") or {}).get("sheets_max") or 24)
            if not exact:
                info = frames.probe(path)
                auto = max(info["seconds"] / float(min(most, 4) * tile), 1.0 / info["fps"] if info["fps"] else 0.04)
                meta = frames.build(path, None, None, auto, tile, want=("sheets",), cfg=cfg, pictures_max=most)
            else:
                meta = frames.build(path, a, b, step, tile, want=("sheets",), cfg=cfg, pictures_max=most)
            sound = ""
            if target == "codex" and gate and a is None and frames.probe(path)["audio"]:
                runs.prepare(dict(req, prompt=question, images=list(meta["sheets"]), cwd=meta["dir"], kind="vision"))   # the run may start: only then is sound sent
                notes, _calls = _listen(path, question, model, cfg, timeout_s, stop)   # the whole file: its sound belongs to the answer
                sound = ("\nThe sound of the same video, as the same model heard it through the API gateway (times count from the start of "
                         "the video):\n<sound>\n%s\n</sound>\n" % notes)
            req.update(prompt=frames.preface(meta, sound="heard" if sound else "sheets") + sound + "\n" + question, images=list(meta["sheets"]),
                       cwd=meta["dir"], kind="vision", watch=_lite(meta))
        else:
            raise core.BridgeError("%s does not take this file in (%s): `--by agy` watches and hears it" % (target, caps.get(kind) or "not measured"),
                                   code=1, kind="refused")
        out.append({"by": who, "run": runs.start(req), "frames": meta})
    return out


def _budget(target, ad, cfg):
    b = (cfg.get("targets") or {}).get(target, {}).get("media_budget_mb")
    return int(float(b) * 1048576) if isinstance(b, (int, float)) and b > 0 else getattr(ad, "media_budget", None)


def _fits(path, kind, budget):
    """True when one smaller copy of the whole file stays readable (a 480-line picture, or sound at 64 kbit/s)."""
    info = frames.probe(path)
    p = shrink.plan(kind, info["seconds"], budget, os.path.getsize(path), info.get("height")) if info["seconds"] > 0 else None
    return bool(p and (kind == "audio" and p["audio_k"] >= 64 or kind == "video" and p.get("height", 0) >= 480))


LONG_VERSION = 2


def _long(path, question, kind, who, target, req, budget, cfg):
    """A file too long for one request: a run per part, then one run that answers from the notes. The whole list of
    parts is on record before the first run starts; asking again with the same file, question and settings starts only
    what is missing or failed, and nothing twice."""
    st = os.stat(path)
    key = hashlib.sha1(("%s|%d|%d|%s|%s|%s|%s|%d|%d" % (path, st.st_size, st.st_mtime_ns, question, target, req.get("model") or "", req.get("effort") or "",
                                                         budget, LONG_VERSION)).encode("utf-8")).hexdigest()[:12]
    file = core.sub("eye") / ("w-%s.json" % key)
    with core.locked("eye-" + key) as lock:
        if lock is None:
            raise core.BridgeError("the record of this watch could not be locked: nothing was started", code=1, kind="error")
        rec = core.read_json(file)
        if not (isinstance(rec, dict) and rec.get("version") == LONG_VERSION and rec.get("parts")):
            cut = shrink.parts(path, kind, budget, target, cfg)
            rec = {"id": "w-" + key, "version": LONG_VERSION, "file": path, "question": question, "kind": kind, "by": who, "target": target,
                   "model": req.get("model"), "created": core.now(), "join": None,
                   "parts": [{"n": i, "path": p["path"], "from": p["from"], "to": p["to"], "run": None} for i, p in enumerate(cut, 1)]}
            core.write_json(file, rec)                              # the whole list, before anything runs
        for part in rec["parts"]:
            if part.get("run") and _alive(part["run"]):
                continue
            name = "%s-%d" % (rec["id"], part["n"])
            known = runs.find_session(name)                         # a run that was started and not yet written down is found by its name
            last = (known.get("turns") or [None])[-1] if known and not part.get("run") else None
            if last and _alive(last):
                part["run"] = last
            else:
                say = PART % (part["n"], len(rec["parts"]), "video" if kind == "video" else "recording", clock(part["from"]), clock(part["to"]),
                              "Open the attached file with your own file-reading tool and watch or listen to it yourself, from start to end.",
                              clock(part["from"]), question)
                send = dict(req, prompt=say, attach=[part["path"]], cwd=os.path.dirname(part["path"]), kind=kind)
                if known:                                           # a part that failed is asked again in a new conversation
                    send["name"] = None
                else:
                    send["name"] = name
                part["run"] = runs.start(send)["id"]
                rec["join"] = None                                  # a part that was started again makes an earlier answer stale
            core.write_json(file, rec)
    return {"by": who, "long": rec, "frames": None, "req": {k: req.get(k) for k in ("target", "model", "effort", "timeout_s", "priority")}}


def _alive(run_id):
    try:
        return runs.load(run_id)["state"] not in ("failed", "cancelled", "timeout", "refused", "auth", "limited")
    except core.BridgeError:
        return False


def collect_long(item, wait_s=0, stop=None, on_tick=None):
    """The state of a watch in parts: waits for the parts, starts the joining run once when every part of the list has
    answered, waits for it. Returns {"state": working | done | failed, "text", "parts": [(run, state)], "join"}."""
    rec = item["long"]
    file = core.sub("eye") / (rec["id"] + ".json")
    deadline = core.now() + max(0, wait_s or 0)
    rec = core.read_json(file) or rec
    states = []
    for p in rec["parts"]:
        if not p.get("run"):
            states.append(("(not started)", "missing"))
            continue
        left = deadline - core.now()
        got = runs.wait_some(p["run"], left, stop, on_tick) if left > 0 else runs._reap(runs.load(p["run"]))
        states.append((p["run"], got["state"]))
    bad = [(r, s) for r, s in states if s == "missing" or (s in core.TERMINAL and s != "done")]
    if bad:
        return {"state": "failed", "text": "", "parts": states, "join": None,
                "error": "%d of %d parts did not end with notes (%s): give the same command again, it starts only those again" % (
                    len(bad), len(states), ", ".join("%s %s" % (r, s) for r, s in bad))}
    if any(s != "done" for _r, s in states):
        return {"state": "working", "text": "", "parts": states, "join": None}
    with core.locked("eye-" + rec["id"][2:]) as lock:
        if lock is None:
            return {"state": "working", "text": "", "parts": states, "join": None}
        now = core.read_json(file) or rec
        if [p.get("run") for p in now["parts"]] != [r for r, _s in states]:
            return {"state": "working", "text": "", "parts": states, "join": None}    # the list changed meanwhile: looked at again next time
        rec = now
        if not rec.get("join") or not _alive(rec["join"]):
            notes = []
            for p in rec["parts"]:
                said = (runs.result(p["run"]).get("text") or "").strip()
                if not said:
                    return {"state": "failed", "text": "", "parts": states, "join": None, "error": "part %d (%s) ended without notes" % (p["n"], p["run"])}
                runs.mark_seen(p["run"])
                notes.append("[part %d of %d, %s to %s]\n%s" % (p["n"], len(rec["parts"]), clock(p["from"]), clock(p["to"]), said))
            q = item.get("req") or {}
            name = "%s-whole" % rec["id"]
            known = runs.find_session(name)
            last = (known.get("turns") or [None])[-1] if known else None
            if last and _alive(last):
                rec["join"] = last
            else:
                run = runs.start({"target": rec["target"], "model": q.get("model") or rec.get("model"), "effort": q.get("effort"), "access": "read",
                                  "raw": True, "no_memory": True, "timeout_s": q.get("timeout_s"), "priority": q.get("priority"), "eye": 0,
                                  "tools_note": True, "kind": rec["kind"], "cwd": str(core.sub("ask")), "name": None if known else name,
                                  "prompt": WHOLE % ("video" if rec["kind"] == "video" else "recording", "\n\n".join(notes), rec["question"])})
                rec["join"] = run["id"]
            core.write_json(file, rec)
    left = deadline - core.now()
    got = runs.wait_some(rec["join"], left, stop, on_tick) if left > 0 else runs._reap(runs.load(rec["join"]))
    if got["state"] not in core.TERMINAL:
        return {"state": "working", "text": "", "parts": states, "join": rec["join"]}
    got = runs.result(rec["join"])
    runs.mark_seen(rec["join"])
    if got["state"] != "done":
        return {"state": "failed", "text": "", "parts": states, "join": rec["join"],
                "error": "the answering run %s ended %s: give the same command again" % (rec["join"], got["state"])}
    return {"state": "done", "text": got.get("text") or "", "parts": states, "join": rec["join"]}


def long_text(item, got):
    rec = item["long"]
    head = "eye %s | %s | watched in %d parts%s | %s" % (rec["id"], rec["by"], len(rec["parts"]), ", joined by %s" % got["join"] if got.get("join") else "", got["state"])
    lines = [head, "parts: " + ", ".join("%s %s" % (r, s) for r, s in got["parts"])]
    if got["state"] == "working":
        lines.append("next: the same command again (it goes on where it stands, nothing is started twice)")
    if got.get("error"):
        lines.append("error: " + got["error"])
    if got.get("text"):
        lines += ["the picture of each part was read at about one frame a second: for a cut time or anything shorter than a second, "
                  f"`{brand.COMMAND} eye FILE \"...\" --range FROM-TO` shows every frame", "", got["text"].rstrip()]
    return "\n".join(lines)


def _lite(meta):
    return {k: meta[k] for k in ("frames", "pictures", "tile", "first", "last", "step", "every", "source")}


def _allowed(target, cfg):
    if not (cfg["targets"].get(target) or {}).get("enabled", True):
        raise core.BridgeError("%s is switched off in the bridge's settings (targets.%s.enabled)" % (target, target), code=1, kind="refused")


def _listed(target, model):
    from . import registry
    items = ((((registry.load().get("targets") or {}).get(target) or {}).get("models") or {}).get("items")) or []
    return not items or any(i.get("id") == model for i in items)


def _listen(path, question, model, cfg, timeout_s=None, stop=None):
    """(listening notes of the whole sound track, gateway calls made): each part heard by the gateway's model itself.
    The calls are made here, one after the other: `timeout_s` bounds each, and `stop()` is asked before each."""
    g = gateway.settings(cfg)
    where = core.sub("eye")
    notes, calls = [], 0
    with tempfile.TemporaryDirectory(dir=str(where)) as tmp:
        sound = gateway.audio_parts(path, tmp, g.get("part_s"))
        for i, (f, t0, t1) in enumerate(sound, 1):
            if stop and stop():
                raise core.BridgeError("stopped before part %d of %d of the sound was sent" % (i, len(sound)), code=1, kind="cancelled")
            got = gateway.ask(HEAR % (i, len(sound), clock(t0), clock(t1), clock(t0), question), audios=[f], cfg=cfg, model=model, timeout=timeout_s)
            notes.append("[part %d of %d, %s to %s]\n%s" % (i, len(sound), clock(t0), clock(t1), got["text"]))
            calls += 1
    core.journal("eye", by="gateway", model=model or g.get("model"), calls=calls)
    return "\n\n".join(notes), calls


def _heard(path, question, model, cfg, timeout_s=None, stop=None):
    """An audio file answered by GPT itself through the gateway: one call for a short file, listening notes then one
    answering call for a long one."""
    g = gateway.settings(cfg)
    where = core.sub("eye") / core.new_id("e", 8)
    where.mkdir(parents=True, exist_ok=True)
    began = core.now()
    with tempfile.TemporaryDirectory(dir=str(where)) as tmp:
        sound = gateway.audio_parts(path, tmp, g.get("part_s"))
        if len(sound) == 1:
            got = gateway.ask(question, audios=[sound[0][0]], cfg=cfg, model=model, timeout=timeout_s)
            calls, text = 1, got["text"]
    if len(sound) > 1:
        notes, calls = _listen(path, question, model, cfg, timeout_s, stop)
        (where / "listening-notes.md").write_text(notes + "\n", encoding="utf-8")
        if stop and stop():
            raise core.BridgeError("stopped before the answer was asked for; the listening notes are in %s" % core.short(str(where)), code=1, kind="cancelled")
        got = gateway.ask(JOIN % ("", "", notes, question), cfg=cfg, model=model, timeout=timeout_s)
        calls, text = calls + 1, got["text"]
    (where / "answer.md").write_text(text + "\n", encoding="utf-8")
    rec = {"id": where.name, "by": "gpt", "model": model or g.get("model"), "file": path, "kind": "audio", "calls": calls,
           "seconds": round(core.now() - began, 1), "sound_parts": len(sound), "answer_file": str(where / "answer.md")}
    core.write_json(where / "eye.json", rec)
    core.journal("eye", by="gpt", model=rec["model"], kind="audio", calls=calls, seconds=rec["seconds"], id=where.name)
    return {"by": "gpt", "answer": text, "record": rec, "frames": None}


def text_of(item, waited=None, whole=False):
    """One reader's part of the command's output."""
    if "answer" in item:
        r = item["record"]
        lines = ["eye %s | gpt through the gateway | %s | %d call%s | %s" % (r["id"], r["model"], r["calls"], "" if r["calls"] == 1 else "s", core.span(r["seconds"]))]
        if item.get("frames"):
            lines.append(frames.coverage(item["frames"], item["answer"])[1])
        return "\n".join(lines + ["", item["answer"], "", "kept in %s" % core.short(r["answer_file"])])
    got = waited or item["run"]
    return runs.describe(got, got.get("text") if got["state"] in core.TERMINAL else None, whole=whole)
