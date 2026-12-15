"""Runs and sessions. A run is one turn given to one CLI: a folder under runs/ with run.json (the record), prompt.md,
raw.jsonl (the CLI's own lines), events.jsonl (the bridge's plain events), stderr.txt and result.md (the answer). A
session is a named line of turns on one CLI that keeps the CLI's own conversation id, so a follow-up turn carries the
whole earlier context natively. The policy lives here: which model may run, which access, how deep, how many at once."""
import os
import re
import shutil
import signal
import subprocess
import sys
import time

from . import brand, adapters, book, core, hosts, notes, recover, registry

ATTACH_COPY_MAX = 300 * 1000 * 1000      # a larger file is named by its folder, never copied

FOOTER = ("When you finish, end with a short final report: what you did, the files you changed (full paths), "
          "and anything you could not do or could not verify. If you found a lasting fact about this project that the "
          "next agent would otherwise have to find again (where something lives, a trap, a command that works), add it "
          "after the report as a line `LEARNED: the fact` (at most three such lines, one fact each; none is fine).")


CONSULT_LINE = (" If a second opinion from a model of another family would change what you do (a design choice, a risk you "
                "cannot weigh, a fact you cannot check), end a turn with one line `ASK-PEER: your question` in place of the "
                "report: the bridge asks another model and gives you its answer, and you go on (at most %d times in this run).")


# ------------------------------------------------------------------------------------------------------- storage
WORKER_FLAG = "--worker"                                        # how a worker shows in `ps`, with its run id
RUN_ID = re.compile(r"^r-[0-9a-f]{4,32}\Z")
SESSION_ID = re.compile(r"^s-[0-9a-f]{4,32}\Z")


def run_dir(run_id):
    if not RUN_ID.match(str(run_id or "")):                     # an id is never a path: nothing outside runs/ is read
        raise core.BridgeError(f"no run %r (see `{brand.COMMAND} runs`)" % run_id, code=2, kind="usage")
    return core.sub("runs") / run_id


def resolve(key):
    """A run id from what the caller typed: the id itself, or a session's id or name (its newest turn)."""
    key = (key or "").strip()
    if RUN_ID.match(key):
        return key
    sess = find_session(key)
    if sess and sess.get("turns"):
        return sess["turns"][-1]
    raise core.BridgeError(f"no run or session %r (see `{brand.COMMAND} runs`, `{brand.COMMAND} sessions`)" % key, code=2, kind="usage")


def load(run_id):
    run = core.read_json(run_dir(run_id) / "run.json")
    if not isinstance(run, dict):
        raise core.BridgeError(f"no run %r (see `{brand.COMMAND} runs`)" % run_id, code=2, kind="usage")
    return run


def save(run):
    core.write_json(run_dir(run["id"]) / "run.json", {k: v for k, v in run.items() if k != "prompt"})


def _session_path(sid):
    if not isinstance(sid, str) or not SESSION_ID.match(sid):      # an id is never a path
        raise core.BridgeError("%r is not a session id" % (sid,), code=2, kind="usage")
    return core.sub("sessions") / (sid + ".json")


def load_session(sid):
    if not isinstance(sid, str) or not SESSION_ID.match(sid):
        return None
    return core.read_json(_session_path(sid))


def lead_only(what):
    """Stopping, steering and clearing are the lead's: an agent the bridge started does not manage the other agents."""
    if core.depth() > 0:
        _refuse("%s is the lead's to do: this process is inside a bridge run" % what)


def save_session(sess):
    core.write_json(_session_path(sess["id"]), sess)


def list_sessions(limit=20):
    out = []
    for p in core.sub("sessions").glob("s-*.json"):
        s = core.read_json(p)
        if isinstance(s, dict) and s.get("id") == p.stem:           # a record is its file: an id written inside it is not trusted
            out.append(s)
    out.sort(key=lambda s: s.get("updated") or s.get("created") or 0, reverse=True)
    return out[:limit]


def list_runs(limit=20, session=None):
    out = []
    for p in core.sub("runs").glob("r-*/run.json"):
        r = core.read_json(p)
        if isinstance(r, dict) and (not session or r.get("session") == session):
            out.append(r)
    out.sort(key=lambda r: r.get("created") or 0, reverse=True)
    return out[:limit]


def find_session(key):
    """A session by its id, or the newest one with that name."""
    key = (key or "").strip()
    if not key:
        return None
    s = load_session(key) if SESSION_ID.match(key) else None
    if s:
        return s
    for s in list_sessions(limit=10000):
        if s.get("name") == key:
            return s
    return None


# -------------------------------------------------------------------------------------------------------- policy
NEEDS = ("image", "video", "audio", "make-image")


def _meets(caps, needs):
    """yes, unknown or the first thing the target is known not to do."""
    verdict = "yes"
    for need in needs:
        said = str(((caps.get("makes") or {}).get("image") if need == "make-image" else (caps.get("inputs") or {}).get(need)) or "")
        if _says_no(said):
            return "no %s" % need.replace("make-image", "image making")
        if not said.startswith("yes"):
            verdict = "unknown"
    return verdict


def pick(need_ready=True, needs=None, model=None):
    """The first target of config `auto_order` that is ready and does what the task needs (reading an image, a video or
    audio, making an image), with the reason each earlier one was passed over. A target whose ability was never measured
    is taken only when none with a measured yes is ready."""
    cfg = core.config()
    needs = [str(n).strip().lower() for n in needs or [] if str(n).strip()]
    bad = [n for n in needs if n not in NEEDS]
    if bad:
        raise core.BridgeError("a need is one of %s, not %s" % (", ".join(NEEDS), ", ".join(bad)), code=2, kind="usage")
    v = registry.snapshot()
    passed, maybe = [], None
    for name in cfg.get("auto_order") or adapters.names():
        e = v["targets"].get(name) or {}
        state, _ = registry.model_state(e, model or (e.get("defaults") or {}).get("model"))
        if state != "ready":
            passed.append("%s: %s" % (name, state or "unknown"))
            continue
        verdict = _meets(adapters.get(name, cfg).capabilities(), needs) if needs else "yes"
        if verdict == "yes":
            return {"target": name, "passed_over": passed, "defaults": e.get("defaults"), "needs": needs}
        if verdict == "unknown":
            maybe = maybe or {"target": name, "defaults": e.get("defaults")}
            passed.append("%s: not measured for %s" % (name, ", ".join(needs)))
        else:
            passed.append("%s: %s" % (name, verdict))
    if maybe:
        return dict(maybe, passed_over=[p for p in passed if not p.startswith(maybe["target"] + ":")], needs=needs,
                    note="its ability for %s was never measured" % ", ".join(needs))
    if need_ready:
        raise core.BridgeError("no target is ready%s: %s" % (" for %s" % ", ".join(needs) if needs else "", "; ".join(passed)),
                               kind="limited", passed_over=passed)
    return {"target": None, "passed_over": passed, "needs": needs}


def _needs(req):
    """What the task needs of a target: what the caller named, and the kinds of the files it attached."""
    needs = [str(n).strip().lower() for n in req.get("needs") or [] if str(n).strip()]
    for f in list(req.get("images") or []) + list(req.get("attach") or []):
        kind = core.media_kind(os.path.expanduser(f))
        if kind and kind not in needs:
            needs.append(kind)
    return needs


def _int(req, key, low, high):
    if req.get(key) is None:
        return None
    try:
        v = int(req[key])
    except (TypeError, ValueError):
        raise core.BridgeError("%s must be a whole number" % key, code=2, kind="usage")
    if not low <= v <= high:
        raise core.BridgeError("%s is between %d and %d, not %d" % (key, low, high, v), code=2, kind="usage")
    return v


def _refuse(msg, **extra):
    raise core.BridgeError(msg, code=1, kind="refused", **extra)


def denied(target, model, cfg=None):
    """The deny_models entry of this target that `model` falls under, or None."""
    low = (model or "").lower()
    for pat in (((cfg or core.config())["targets"].get(target) or {}).get("deny_models")) or []:
        if low and str(pat).lower() in low:
            return pat
    return None


def _efforts(ad, model):
    models = (registry.load()["targets"].get(ad.name) or {}).get("models") or {}
    for item in models.get("items") or []:
        if item.get("id") == model and item.get("efforts"):
            return item["efforts"]
    return list(ad.efforts)


def fallback_effort(fallback, effort, cfg):
    if effort:
        target = fallback["target"]
        model = fallback.get("model") or registry.preferred(target, cfg)[0]
        if effort in _efforts(adapters.get(target, cfg), model):
            return effort
    return None


def _says_no(said):
    """A measured no on a capability sheet: "no", "no (seen ...)", "no: ...", "no through this CLI ..."; never "not measured"."""
    return bool(re.match(r"no(\b|$)", str(said or "").strip().lower())) and not str(said).strip().lower().startswith("not ")


def file_context(attached, files, shrunk=None):
    text = ""
    if attached:
        small = {s["path"]: s for s in shrunk or []}
        text += "\n\nAttached files (open each one yourself with your file tool before you start):\n" + "\n".join(
            "- %s%s" % (f, " (a smaller copy of %s, which is %s and over the %s your file tool opens: duration checked, "
                           "audio re-encoded where present, %s; times in it are the original's times)" % (
                               small[f]["from"], core.megabytes(small[f]["bytes_from"]), core.megabytes(small[f]["limit"]), small[f]["how"])
                        if f in small else "") for f in attached)
    if files:
        text += "\n\nContext files (read these first):\n" + "\n".join("- %s" % f for f in files)
    return text


def prepare(req):
    """A request checked against the policy and turned into a run record (not yet written). Raises BridgeError with the
    plain reason when the run may not start."""
    cfg = core.config()
    if core.depth() > 0:       # a fixed rule, not a setting: a bridged agent's shell could point POLYCREW_HOME at a config of its own
        _refuse("this process is already inside a bridge run (depth %d): a bridged agent does not start further bridge runs. To "
                "have a video or an audio file understood, end your turn with one line `ASK-EYE: /full/path/to/the/file | your "
                "question`; for another model's opinion, `ASK-PEER: your question` (each where this run was told it may)" % core.depth())
    sess = None
    if req.get("session"):
        sess = find_session(req["session"])
        if not sess:
            raise core.BridgeError(f"no session %r (see `{brand.COMMAND} sessions`)" % req["session"], code=2, kind="usage")
    preset = None
    if str(req.get("target") or "").startswith("@"):               # a named agent: its settings stand where the caller named none
        preset = notes.agent(req["target"])
        req = dict(req, target=preset["target"], model=req.get("model") or preset.get("model"),
                   effort=req.get("effort") or preset.get("effort"), access=req.get("access") or preset.get("access"),
                   name=req.get("name") or preset["name"])
    target = adapters.resolve(req.get("target") or (sess or {}).get("target") or "")
    if sess and target != sess["target"]:
        _refuse("session %s belongs to %s: a session stays on its own CLI (start a new one on %s)" % (sess["id"], sess["target"], target))
    if target == "auto":                                           # the router's first choice for this kind of task, with its model
        from . import router
        kind0 = (req.get("kind") or "").strip().lower() or book.guess_kind(
            req.get("prompt") or "", list(req.get("attach") or []) + list(req.get("images") or []), _needs(req))
        plan = router.plan(kind0, _needs(req), req.get("access"), model=req.get("model"))
        c = plan["choice"]
        if not c:
            raise core.BridgeError("no target is ready for this %s task: %s" % (kind0, "; ".join(plan["passed_over"])),
                                   kind="limited", passed_over=plan["passed_over"])
        target = c["target"]
        req = dict(req, model=req.get("model") or c.get("model"), effort=req.get("effort") or c.get("effort"),
                   picked="%s for a %s task: %s" % (router.name_of(c), kind0, router.why_of(c)))
    ad = adapters.get(target, cfg)
    tcfg = cfg["targets"].get(target) or {}
    if not tcfg.get("enabled", True):
        _refuse("%s is off in the bridge config (targets.%s.enabled)%s" % (
            target, target, ": " + adapters.CLASSES[target].off_note if getattr(adapters.CLASSES.get(target), "off_note", "") else ""))
    if not ad.binary():
        raise core.BridgeError(hosts.missing_text(target, ad.bin_names), kind="missing")

    prompt = (req.get("prompt") or "").strip()
    if not prompt:
        raise core.BridgeError("the prompt is empty", code=2, kind="usage")

    pref_model, pref_effort, pref_from = registry.preferred(target, cfg)
    named = req.get("model") or (sess or {}).get("model")
    model = named or (pref_model if pref_from != "cli" else None)    # the CLI's own default is started by naming none
    if model and not notes.MODEL_ID.fullmatch(str(model)):          # it becomes an argument of the CLI: never a flag of its own
        raise core.BridgeError("%r is not a model id (letters, digits and . _ : / [ ] - , starting with a letter or digit)" % model,
                               code=2, kind="usage")
    if tcfg.get("deny_models"):
        # With no model named the CLI starts its own default, so that is the one to check. An alias whose model only
        # the CLI knows (claude's `best`, `default`) is checked again by the worker, on the model the CLI reports.
        known = model or ((registry.load()["targets"].get(target) or {}).get("models") or {}).get("default")
        pat = denied(target, known, cfg)
        if pat:
            _refuse("model %s is denied for %s by the bridge policy (targets.%s.deny_models holds %r); only the user changes "
                    "that list" % (known, target, target, pat))
        if not known:
            _refuse("%s has a deny list and no model was named: name one with -m, so the bridge can check it" % target)
    effort = req.get("effort") or (sess or {}).get("effort") or tcfg.get("default_effort") or (pref_effort if not named else None)
    if effort:
        if not ad.efforts:
            _refuse("%s has no effort setting; leave effort empty" % target)
        allowed = _efforts(ad, model)
        if effort not in allowed:
            _refuse("effort %r is not one of %s for %s%s" % (effort, ", ".join(allowed), target, " model %s" % model if model else ""))

    access = req.get("access") or (sess or {}).get("access") or tcfg.get("default_access") or cfg.get("default_access") or "write"
    if access not in core.ACCESS:
        raise core.BridgeError("access is read, write or full, not %r" % access, code=2, kind="usage")
    if access not in ad.access_levels:
        _refuse("%s cannot run with %s access: %s" % (target, access, ad.access_why or "the CLI has no such level"))
    if access == "full" and not cfg.get("allow_full_access"):
        _refuse("full access (no sandbox, no approval) is off, and only the user turns it on, in a terminal of their own: "
                f"`{brand.COMMAND} trust on` (`{brand.COMMAND} trust` says what that opens)")
    new_grants = [str(g).strip() for g in req.get("grants") or [] if str(g).strip()]
    for g in new_grants:
        ad.check_grant(g)                                           # refused for a CLI whose permissions are not the bridge's to give
    grants = sorted(set(list((sess or {}).get("grants") or []) + new_grants))
    for g in grants:
        ad.check_grant(g)                                           # the ones kept with the session too: its file is only a file

    cwd = os.path.realpath(os.path.expanduser(req.get("cwd") or (sess or {}).get("cwd") or os.getcwd()))
    if not os.path.isdir(cwd):
        raise core.BridgeError("the working folder %s does not exist" % cwd, code=2, kind="usage")
    files = []
    for f in req.get("files") or []:
        p = os.path.abspath(os.path.expanduser(f))
        if not os.path.exists(p):
            raise core.BridgeError("context file %s does not exist" % p, code=2, kind="usage")
        files.append(p)
    images, attached, copies, shrunk = [], [], [], []
    caps = ad.capabilities()
    # the largest file this CLI's own file tool opens, where that is known (`targets.NAME.attach_max_mb` overrides it)
    attach_max = (cfg.get("targets") or {}).get(target, {}).get("attach_max_mb")
    attach_max = int(float(attach_max) * 1048576) if isinstance(attach_max, (int, float)) and attach_max > 0 else getattr(ad, "attach_max", None)
    budget = (cfg.get("targets") or {}).get(target, {}).get("media_budget_mb")
    budget = int(float(budget) * 1048576) if isinstance(budget, (int, float)) and budget > 0 else getattr(ad, "media_budget", None)
    media = [os.path.abspath(os.path.expanduser(f)) for f in list(req.get("images") or []) + list(req.get("attach") or [])
             if core.media_kind(f) in ("video", "audio", "image") and os.path.isfile(os.path.abspath(os.path.expanduser(f)))]
    share = None
    if budget and media and sum(os.path.getsize(f) for f in media) > budget and not req.get("force"):
        # Pictures go in as they are; the rest of the room is shared by the videos and audio files, the small ones first
        # as they are, the larger ones each cut to an equal share of what is left.
        left = budget - sum(os.path.getsize(f) for f in media if core.media_kind(f) == "image")
        soft = sorted((os.path.getsize(f) for f in media if core.media_kind(f) != "image"))
        if left <= 0 or (not soft and left < budget):
            raise core.BridgeError("the attached pictures weigh %s, more than the %s of media one request of %s carries: give fewer or "
                                   "smaller pictures" % (core.megabytes(budget - left), core.megabytes(budget), target), code=1, kind="refused")
        n = len(soft)
        for size in soft:
            if size * n <= left:
                left, n = left - size, n - 1
            else:
                break
        share = left // n if n else None
        if share is not None and share < 65536:                    # no readable copy fits what the pictures leave: never sent as it is
            raise core.BridgeError("%d video or audio files would each get %s of the %s of media one request of %s carries: give fewer "
                                   f"files to one run (one `{brand.COMMAND} eye` per file watches each)" % (n, core.megabytes(max(0, share)), core.megabytes(budget), target),
                                   code=1, kind="refused")
    # A video or an audio file given to a CLI that cannot read one is still let in where this run can have it watched
    # (ASK-EYE): the agent is told the path and asks the bridge for a look. `--eye 0` keeps the refusal.
    eye_req = _int(req, "eye", 0, 5)
    looker = adapters.resolve(str(cfg.get("eye") or "").split(":")[0].strip())
    try:
        eye_before = int(load(sess["turns"][-1]).get("eye") or 0) if sess and sess.get("turns") else None
    except (core.BridgeError, OSError, ValueError, TypeError, AttributeError):
        eye_before = 0
    eye_can = bool(looker and looker != target and looker in adapters.CLASSES and not req.get("lean") and not req.get("raw")
                   and not req.get("src")
                   and (eye_req or (eye_req is None and (eye_before or (eye_before is None and (_int(cfg, "eye_default", 0, 5) or 0))))))
    rid = core.new_id("r")
    roots = [cwd] + [os.path.realpath(os.path.expanduser(d)) for d in req.get("add_dirs") or []]
    for f in list(req.get("images") or []) + list(req.get("attach") or []):
        p = os.path.abspath(os.path.expanduser(f))
        if not os.path.isfile(p) or not os.access(p, os.R_OK):
            raise core.BridgeError("attached file %s does not exist, is a folder or cannot be read" % p, code=2, kind="usage")
        real = os.path.realpath(p)
        kind = core.media_kind(p)
        reads = str((caps.get("inputs") or {}).get(kind) or "") if kind else ""
        if (_says_no(reads) and not req.get("force")   # a measured no; "not measured" is let through
                and not (eye_can and kind in ("video", "audio"))):
            can = [n for n in adapters.names() if str((adapters.get(n).capabilities().get("inputs") or {}).get(kind) or "").startswith("yes")]
            raise core.BridgeError("%s does not read %s files (%s)%s; --force sends it anyway" % (
                target, kind, reads, ": give it to %s" % " or ".join(can) if can else ""), code=1, kind="refused")
        limit = min([x for x in (attach_max, share if kind in ("video", "audio") else None) if x] or [0]) or None
        if limit and os.path.getsize(p) > limit and not req.get("force") and (reads.startswith("yes") or not kind):
            # it would start, fail to open the file and answer that it cannot: a smaller copy, or no run at all
            from . import shrink
            small = shrink.fit(p, kind, limit, target, cfg)
            shrunk.append(small)
            p = small["path"]
            real = os.path.realpath(p)
            roots.append(os.path.dirname(real))                     # the copy's own folder joins the run's folders: nothing is copied twice
        if kind == "image" and caps.get("images"):
            images.append(p)                                        # the CLI takes it as a real attachment
        elif ad.reads_anywhere or any(real == r or real.startswith(r.rstrip(os.sep) + os.sep) for r in roots):
            attached.append(p)                                      # the CLI opens it with its own file tool
        else:                                                       # outside its folder: it gets a copy in the run's own folder
            if os.path.getsize(p) > ATTACH_COPY_MAX:
                raise core.BridgeError("%s is over %d MB and outside the agent's folder: name its folder with --add-dir instead" % (
                    p, ATTACH_COPY_MAX // 1000000), code=2, kind="usage")
            dst = str(run_dir(rid) / "attach" / ("%d-%s" % (len(copies), os.path.basename(p))))
            copies.append([p, dst])
            attached.append(dst)
    add_dirs = []
    for d in req.get("add_dirs") or []:
        p = os.path.realpath(os.path.expanduser(d))
        if not os.path.isdir(p):
            raise core.BridgeError("extra folder %s does not exist" % p, code=2, kind="usage")
        add_dirs.append(p)
    if access == "write":
        # A write run must not hold the bridge's own code or its home: an agent that can edit them edits its own guard (the
        # code runs unsandboxed at the next `polycrew` call, the home holds the settings, the sessions and each run's record).
        for d in [cwd] + add_dirs:
            real = os.path.realpath(d)
            for what, guard in (("the bridge's own code", os.path.realpath(str(core.PKG_DIR))), ("the bridge's home", os.path.realpath(str(core.home())))):
                if real == guard or guard.startswith(real + os.sep) or real.startswith(guard + os.sep):
                    _refuse("a run with write access cannot have %s inside its folder (%s holds or is in %s): an agent that can "
                            "edit it can edit its own guard. Name a narrower folder with -C, or use --access read" % (
                                what, core.short(d), core.short(guard)))
    if copies:
        add_dirs.append(str(run_dir(rid) / "attach"))
    for s in shrunk:
        if os.path.dirname(s["path"]) not in add_dirs:
            add_dirs.append(os.path.dirname(s["path"]))
    schema = None
    if req.get("schema"):
        if not caps.get("schema"):
            _refuse("%s does not support --schema" % target)
        schema = os.path.abspath(os.path.expanduser(req["schema"]))
        if not os.path.isfile(schema):
            raise core.BridgeError("schema file %s does not exist" % schema, code=2, kind="usage")
        try:
            recover.read_schema(schema)
        except (OSError, ValueError) as e:
            raise core.BridgeError("schema file %s is not a readable JSON Schema: %s" % (schema, e), code=2, kind="usage")

    on_limit = req.get("on_limit") or cfg.get("on_limit") or "stop"
    if on_limit not in ("stop", "wait"):
        raise core.BridgeError("on-limit is stop or wait, not %r" % on_limit, code=2, kind="usage")
    fallback, start_after = None, None
    if req.get("fallback"):
        name, _, fmodel = str(req["fallback"]).partition(":")
        ft = adapters.resolve(name)
        adapters.get(ft, cfg)                                       # an unknown name is refused here
        if ft == target:
            raise core.BridgeError("the fallback is the same target (%s): name another CLI" % target, code=2, kind="usage")
        pat = denied(ft, fmodel or registry.preferred(ft, cfg)[0], cfg)
        if pat:
            _refuse("the fallback model is denied for %s by the bridge policy (%r)" % (ft, pat))
        fallback = {"target": ft, "model": fmodel or None}
    retries, fix_rounds = _int(req, "retries", 0, 5), _int(req, "fix_rounds", 0, 3)
    idle_s = _int(req, "idle_s", 0, 86400)
    expect = [str(x) for x in req.get("expect") or [] if str(x).strip()]
    check_cmd = (req.get("check") or "").strip() or None
    if check_cmd and recover.check_sandboxed(access, cfg) and not os.path.exists(recover.SANDBOX):
        _refuse("--check runs confined to the run's folder and this system has no %s to do that: run the check yourself after the "
                "run (or set check_sandbox to false to run the check without confinement)" % recover.SANDBOX)
    if not req.get("force"):
        e = registry.view(wanted=[target])["targets"][target]
        state, limits = registry.model_state(e, model or (e.get("defaults") or {}).get("model"))
        if state in ("signed-out", "limited") and fallback and not sess:
            why = "is signed out" if state == "signed-out" else "is at its usage limit"
            return prepare(dict(req, target=fallback["target"], model=fallback.get("model"), fallback=None, switched_from=target,
                                effort=fallback_effort(fallback, req.get("effort"), cfg), switched_why=why))
        if state == "signed-out":
            raise core.BridgeError("%s %s: %s" % (target, "cannot be used" if e.get("gone") else "is signed out",
                                                  (e.get("probe") or {}).get("auth_note") or hosts.signed_out_text(target)), kind="auth")
        if state == "limited":
            until = limits.get("until")
            if on_limit == "wait" and until and until - core.now() <= int(cfg.get("limit_wait_max_s") or 0):
                start_after = until
            else:
                raise core.BridgeError(f"%s is at its usage limit%s; pick another target (`{brand.COMMAND} pick`), or start it with "
                                       "--on-limit wait (it waits for the reset) or --fallback TARGET (it goes there instead)" % (
                                           target, " until %s" % core.local(until) if until else ""), kind="limited", until=until)

    window = next((m.get("context") for m in ((registry.load()["targets"].get(target) or {}).get("models") or {}).get("items") or []
                   if m.get("id") == model), None)
    window = window if isinstance(window, (int, float)) and window > 0 else None
    # models differ in how much they hold: what is handed over is cut to a share of this model's window, where it is known
    hand_max = int(min(20000, window * 3 * 0.15)) if window else 20000
    handed, handed_cut = [], []
    for key in req.get("handoff") or []:                           # an earlier agent's answer, given to this one as context
        key = (key or "").strip()
        # a session's turns are read once: a follow-up that lands meanwhile changes neither which answers go nor their numbers
        turns = [] if RUN_ID.match(key) else list((find_session(key) or {}).get("turns") or [])
        got = result(turns[-1] if turns else key)
        if got["state"] not in core.TERMINAL:
            _refuse(f"%s is still %s: its result can be handed over once it has ended (`{brand.COMMAND} wait %s`)" % (got["id"], got["state"], got["id"]))
        body = (got.get("text") or "").strip() or "(it gave no answer: %s)" % (got.get("error") or got["state"])
        body = re.sub(r"(?mi)^(\s*)LEARNED:", r"\1(a note that agent proposed) ", body)
        if len(turns) > 1:                                         # a session was named: every turn's answer, the last one in full
            # A session of several turns hands on every turn's answer, not only the last.
            room, n = int(hand_max * 0.4), len(turns)
            each, said, used = max(300, room // (n - 1)), [], 0
            for i in range(n - 1, 0, -1):                          # the newest earlier turn first, while there is room
                try:
                    piece = "[turn %d of %d]\n%s" % (i, n, core.cut_told((result(turns[i - 1]).get("text") or "").strip() or "(no answer)", each,
                                                                           run_dir(turns[i - 1]) / "result.md", "answer"))
                except core.BridgeError:
                    continue
                if said and used + len(piece) > room:
                    break
                said.insert(0, piece)
                used += len(piece) + 2
            left = (n - 1) - len(said)
            head = ["(%d earlier turn%s left out for room)" % (left, "" if left == 1 else "s")] if left > 0 else []
            last_max = max(600, hand_max - used - 80)
            if len(body) > last_max:
                handed_cut.append("%s: %d of %d characters" % (got["id"], last_max, len(body)))
            body = "\n\n".join(head + said + ["[turn %d of %d, the last]\n%s" % (
                n, n, core.cut_told(body, last_max, run_dir(got["id"]) / "result.md", "answer"))])
        elif len(body) > hand_max:
            handed_cut.append("%s: %d of %d characters" % (got["id"], hand_max, len(body)))
            body = core.cut_told(body, hand_max, run_dir(got["id"]) / "result.md", "answer")
        did = files_line(got)
        handed.append("Result handed over from an earlier agent (%s on %s, %s, state %s%s):\n<<<\n%s\n>>>%s" % (
            got["id"], got["target"], got.get("model") or "its default model", got["state"],
            ", stopped by: %s" % got["fail_kind"] if got.get("fail_kind") else "", body,
            "\nIn %s that agent's run left these changes: %s" % (got.get("cwd"), did[len("files changed: "):]) if did else ""))
    head = []
    if preset and preset.get("role") and not sess:
        head.append("Your role in this job: %s" % preset["role"])
    notes_cut = None if req.get("no_memory") else core.now()      # the worker hands this to the session once the CLI has the task
    block = None
    if not req.get("no_memory"):
        block = notes.notes_block(notes.notes_for(cwd, since=(sess or {}).get("notes_at"), target=target)) or None
        if block:
            head.append(block)
    text = "\n\n".join(head + [prompt] + handed)
    given = [g for g in new_grants if g not in ((sess or {}).get("grants") or [])]
    wider = sess and access != sess.get("access") and core.ACCESS.index(access) > core.ACCESS.index(sess.get("access") or access)
    if sess and (given or wider):                                  # or it answers from memory that it was denied
        text = recover.GRANTED % " and ".join(x for x in ("the permission " + ", ".join(given) if given else "",
                                                          "%s access" % access if wider else "") if x) + "\n\n" + text
    text += file_context(attached, files, shrunk)
    consult = _int(req, "consult", 0, 5) or 0                      # how often the agent itself may ask another model
    eye = eye_req                                                  # how often it may have a video or an audio file watched for it
    if eye is None:                                                # not named: given where the model cannot watch and the task names media
        eye = 0
        blind = not all(str((caps.get("inputs") or {}).get(k) or "").lower().startswith("yes") for k in ("video", "audio"))
        if (blind and looker and looker != target and looker in adapters.CLASSES and not req.get("lean") and not req.get("raw")
                and not req.get("src") and not (sess and sess.get("turns"))
                and (recover.EYE_HINT.search(text) or any(core.media_kind(f) in ("video", "audio") for f in attached + list(files or [])))):
            eye = _int(cfg, "eye_default", 0, 5) or 0
    if sess and sess.get("turns") and req.get("eye") is None:      # a follow-up keeps what the conversation was told at its start
        eye = eye_before or 0
    if cfg.get("report_footer") and not req.get("raw"):
        text += "\n\n" + FOOTER + (CONSULT_LINE % consult if consult else "")
        if eye and not eye_before:                                 # said once: at the start, or on the turn that first allows it
            text += recover.EYE_LINE % eye
        if not sess:                                               # said once per conversation
            text += "\n\n" + recover.PROTOCOL
            if access == "full":
                text += "\n\n" + recover.FULL_RULES
            if ad.access_note(access, grants):
                text += "\n\n" + ad.access_note(access, grants)
    elif consult and "ASK-PEER:" not in text:                      # a handed-over task carries the line already
        text += "\n\n" + CONSULT_LINE.strip() % consult
    if (req.get("raw") and (req.get("src") or req.get("lean") or req.get("tools_note")) and not sess
            and ad.access_note(access, grants)):
        # A task the bridge itself hands on raw (a script's question, a reviewer's or a council member's brief, a look) was
        # given no word about what its tools may do, and could lose a whole turn to a denied read or shell call. The note stands before the task, so the task's
        # own last words stay last. A lead's own `--raw` run goes as it was written, as before.
        text = "About this run's tools, before the task: " + ad.access_note(access, grants) + "\n\nThe task:\n" + text
    share = float(cfg.get("prompt_context_share") or 0)
    if window and share and len(text) / 3.0 > window * share and not req.get("force"):
        _refuse("the task is about %dk tokens, more than %d%% of the context window of %s (%dk): put the material in a file and "
                f"name it with --file or --attach, or pick a model with a larger window (`{brand.COMMAND} models %s`); --force sends it anyway" % (
                    round(len(text) / 3000.0), round(share * 100), model, round(window / 1000.0), target))
    try:
        timeout_s = int(req.get("timeout_s") or cfg.get("default_timeout_s") or 3600)
    except (TypeError, ValueError):
        raise core.BridgeError("timeout must be a number of seconds", code=2, kind="usage")
    kind, kind_src = (req.get("kind") or "").strip().lower() or None, "named"
    if kind and kind not in book.KINDS:
        raise core.BridgeError("a task's kind is one of %s, not %r" % (", ".join(book.KINDS), kind), code=2, kind="usage")
    peer = str(req.get("peer") or "").strip() or None             # another family reads the finished work; the author answers once
    consult_by = str(req.get("consult_by") or "").strip() or None
    for spec in (peer, consult_by):
        if spec and spec != "auto" and adapters.resolve(spec.split(":")[0]) not in adapters.CLASSES:
            raise core.BridgeError("unknown target in %r: the bridge knows %s (or auto)" % (spec, ", ".join(adapters.names())), code=2, kind="usage")
    priority = req.get("priority") or ("low" if req.get("src") == "bench" else "normal")
    if priority not in core.PRIORITY:
        raise core.BridgeError("priority is high, normal or low, not %r" % (priority,), code=2, kind="usage")
    if not kind and sess and sess.get("turns"):                    # a follow-up is the same kind of work as the task it follows
        try:
            kind, kind_src = load(sess["turns"][0]).get("task_kind"), "session"
        except core.BridgeError:
            pass
    if not kind:
        kind, kind_src = book.guess_kind(prompt, attached, _needs(req)), "guessed"
    return {"id": rid, "attach_copy": copies, "target": target, "state": "queued", "created": core.now(), "prompt": text, "prompt_chars": len(text),
            "task_kind": kind, "task_kind_src": kind_src, "src": req.get("src"), "lean": bool(req.get("lean")), "picked": req.get("picked"), "priority": priority,
            "model": model, "effort": effort, "access": access, "access_named": req.get("access"), "cwd": cwd, "add_dirs": add_dirs, "images": images, "attached": attached,
            "schema": schema, "context_files": files, "timeout_s": max(1, timeout_s), "session": (sess or {}).get("id"), "resume": bool(sess),
            "name": req.get("name") or (sess or {}).get("name"), "depth": core.depth(),
            "agent": (preset or {}).get("name") or (sess or {}).get("agent"), "memory": not req.get("no_memory"),
            "footer": bool(cfg.get("report_footer") and (not req.get("raw") or req.get("footer_kept"))),
            "notes_block": block, "notes_since": (sess or {}).get("notes_at") if block else None, "forced": bool(req.get("force")) or None,
            "peer": peer, "consult": consult or None, "consult_by": consult_by, "eye": eye or None, "watch": req.get("watch") if isinstance(req.get("watch"), dict) else None, "task_head": core.clip(prompt, 2000),
            # the files this run was given, as they resolved when the lead gave them: what the agent later puts at such a
            # path is not what was given
            "given_real": sorted({os.path.realpath(f) for f in list(images) + list(attached)}),
            "eye_told": bool(eye) or bool(req.get("eye_told")) or None,
            "handed_cut": handed_cut or None, "shrunk": shrunk or None,
            "notes_cut": notes_cut, "check_cmd": check_cmd, "expect": expect, "fix_rounds": fix_rounds, "retries": retries,
            "idle_s": idle_s, "on_limit": on_limit, "fallback": fallback, "start_after": start_after,
            "check_timeout_s": int(cfg.get("check_timeout_s") or 600), "context_window": window,
            "continues": req.get("continues"), "switched_from": req.get("switched_from"), "switched_why": req.get("switched_why"),
            "grants": grants}


def start(req):
    """Check the request, write the run and its session, start the detached worker; returns the run record at once."""
    run = prepare(req)
    rd = run_dir(run["id"])
    rd.mkdir(parents=True, exist_ok=True)
    try:
        for src, dst in run.get("attach_copy") or []:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
    except OSError as e:
        shutil.rmtree(str(rd), ignore_errors=True)                 # no half-made run folder that no list would show
        raise core.BridgeError("could not copy an attachment for the agent: %s" % e, code=2, kind="usage")
    (rd / "prompt.md").write_text(run["prompt"], encoding="utf-8")
    run["worker_ready"] = False
    if not run["session"]:
        sess = {"id": core.new_id("s", 6), "name": run.get("name"), "target": run["target"], "model": run["model"], "effort": run["effort"],
                "access": run["access"], "cwd": run["cwd"], "native_session": None, "created": core.now(), "updated": core.now(), "turns": [],
                "agent": run.get("agent")}
        run["session"] = sess["id"]
    else:
        sess = load_session(run["session"])
    with core.locked("session-meta-" + sess["id"]):
        sess = load_session(sess["id"]) or sess
        sess["turns"] = (sess.get("turns") or []) + [run["id"]]
        if run.get("grants"):
            sess["grants"] = run["grants"]                          # what the lead gave stays with the conversation
        if run.get("access") and sess.get("access") != run["access"]:
            sess["access"] = run["access"]                          # a later turn the lead gave more (or less) room
        sess["updated"] = core.now()
        save(run)                                                  # a turn in the session must already have its run record
        save_session(sess)
    log = open(str(rd / "worker.log"), "ab")
    env = dict(os.environ)
    env[brand.HOME_ENV] = str(core.home())
    try:
        p = subprocess.Popen([sys.executable, "-I", core.entry_path(), WORKER_FLAG, run["id"]], cwd=str(core.home()),
                             env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    finally:
        log.close()
    with core.locked("run-" + run["id"]):
        cur = load(run["id"])                                   # the worker may already have written its first state
        cur["worker_pid"] = p.pid
        save(cur)
    core.journal("start", run=run["id"], session=run["session"], target=run["target"], model=run.get("model"), access=run["access"],
                 turn=len(sess.get("turns") or []), continues=run.get("continues"))
    return cur


# ----------------------------------------------------------------------------------------------------- reading
def _ps(pid):
    """(exit code or None, command line) of a process, as `ps` shows it."""
    code, out, _err = core.run_quiet(["ps", "-p", str(pid), "-o", "command="], timeout=10)
    return code, out


def _worker_alive(run):
    """True while the process under the run's worker pid is that worker: a pid the system gave to another process after a
    crash or a reboot is not, and neither is a worker that ended and was not collected yet."""
    pid = run.get("worker_pid")
    if not core.pid_alive(pid):
        return False
    code, out = _ps(pid)
    if code is None:
        return True                                              # ps did not answer: never settle a live run on that
    return code == 0 and WORKER_FLAG in out and run["id"] in out


def _end_orphan(run):
    """The CLI of a worker that died keeps working with nobody reading it. It leads its own process group, so it is ended
    as a group, and only while its pid still shows that CLI."""
    pid = run.get("child_pid")
    if not core.pid_alive(pid):
        return
    code, out = _ps(pid)
    if code == 0 and any(n in out for n in adapters.get(run["target"], core.config()).bin_names):
        try:
            os.killpg(int(pid), signal.SIGTERM)
            for _ in range(16):                                  # a CLI that ignores the request is ended for good
                time.sleep(0.25)
                if not core.pid_alive(pid):
                    return
            os.killpg(int(pid), signal.SIGKILL)
        except OSError:
            return


def _reap(run):
    """A run whose worker is gone without a final state is settled as failed (a crash, a reboot, a kill -9)."""
    if run["state"] in core.TERMINAL:
        if run.get("fallback_pending") and not _worker_alive(run):
            with core.locked("run-" + run["id"]):
                run = load(run["id"])
                if run.get("fallback_pending") and not _worker_alive(run):
                    run.update({"fallback_pending": None, "fallback_error": "the bridge stopped before the fallback run started"})
                    save(run)
        return run
    if not run.get("worker_pid"):                                  # its starter died before it could name the worker
        if core.now() - (run.get("created") or 0) < 60:
            return run
    elif _worker_alive(run):
        return run
    time.sleep(0.6)
    with core.locked("run-" + run["id"]):
        run = load(run["id"])
        if run["state"] not in core.TERMINAL and not (run.get("worker_pid") and _worker_alive(run)):
            _end_orphan(run)
            run.update({"state": "failed", "error": "the bridge worker ended without a result (see worker.log in the run folder)",
                        "ended": core.now(), "fail_kind": "crashed"})
            run["hint"] = recover.hint("crashed", run)
            save(run)
            core.journal("end", run=run["id"], session=run.get("session"), target=run.get("target"), state="failed", why="crashed")
    return run


def wait(run_id, timeout=None, poll=0.4, on_tick=None, cancelled=None):
    """The run record once it reached a final state, or as it stands when `timeout` seconds passed."""
    run_id = resolve(run_id)
    end = None if timeout is None else core.now() + max(0, timeout)
    hops = 0
    began = core.now()
    while True:
        run = _reap(load(run_id))
        if run["state"] in core.TERMINAL and run.get("fallback_run") and hops < 4:
            run_id, hops = run["fallback_run"], hops + 1          # the task went on at the fallback target: that is the answer
            continue
        moving = (run["state"] in core.TERMINAL and run.get("fallback_pending")
                  and core.now() - (run.get("ended") or core.now()) < 120)     # its worker is starting the fallback run
        stopping = cancelled and cancelled()
        if stopping and not moving:
            if run["state"] in core.TERMINAL:
                return run
            if run.get("worker_ready", True) and run.get("worker_pid"):
                return cancel(run_id, settle=0)
        if not stopping and ((run["state"] in core.TERMINAL and not moving) or (end is not None and core.now() >= end)):
            return run
        if on_tick:
            on_tick(run)
        waited = core.now() - began
        time.sleep(poll if waited < 20 else max(poll, 1.0) if waited < 180 else max(poll, 2.0))    # a long run is not asked 150 times a minute


def wait_some(run_id, timeout, stop=None, on_tick=None):
    """wait(), given up early when `stop()` says so. The run itself is not touched: a caller that stops waiting for a
    council or a review leaves its members at work."""
    end = core.now() + max(0, timeout or 0)
    while True:
        run = wait(run_id, timeout=min(2.0, max(0, end - core.now())), on_tick=on_tick)
        if run["state"] in core.TERMINAL or core.now() >= end or (stop and stop()):
            return run


def result(run_id, events=0):
    """The run record with its answer text (and the last `events` bridge events)."""
    run_id = resolve(run_id)
    run = _reap(load(run_id))
    rd = run_dir(run_id)
    try:
        run["text"] = (rd / "result.md").read_text(encoding="utf-8")
    except OSError:
        run["text"] = ""
    if events:
        run["events"] = core.read_lines(rd / "events.jsonl", tail=events)
    run["dir"] = str(rd)
    return run


def mark_seen(run_id):
    """The lead has read this run's result: it leaves the inbox."""
    if core.depth() > 0:
        return
    try:
        with core.locked("run-" + run_id):
            run = load(run_id)
            if run["state"] in core.TERMINAL and not run.get("seen"):
                run["seen"] = core.now()
                save(run)
    except (core.BridgeError, OSError):
        pass


def inbox(days=7, settle=True):
    """Runs that ended and whose result the lead has not read yet (newest first): what a lead finds after it was away,
    after its own session ended, or after it started runs without waiting."""
    since = core.now() - days * 86400
    out = []
    for r in list_runs(limit=400):
        r = _reap(r) if settle else r
        if r["state"] in core.TERMINAL and not r.get("seen") and (r.get("ended") or r.get("created") or 0) >= since:
            out.append(r)
    return out


def resume(key, extra=None, grants=None, access=None):
    """Go on with work that stopped before its end (a limit, a lost network, a stall, a timeout, a crash, a cancel): the
    next turn of the same conversation when the CLI opened one, else the same task again as a new session."""
    lead_only("resuming a run")
    key = (key or "").strip()
    sess = load_session(load(resolve(key))["session"]) if RUN_ID.match(key) else find_session(key)
    if not sess:
        raise core.BridgeError(f"no session or run %r (see `{brand.COMMAND} sessions`)" % key, code=2, kind="usage")
    turns = []
    for rid in sess.get("turns") or []:
        try:
            turns.append(_reap(load(rid)))
        except core.BridgeError:
            continue
    if not turns:
        raise core.BridgeError("session %s has no run left to resume" % sess["id"], code=2, kind="usage")
    live = [r["id"] for r in turns if r["state"] not in core.TERMINAL]
    if live:
        _refuse(f"session %s is still working (%s): `{brand.COMMAND} wait %s`, or `{brand.COMMAND} steer %s \"...\"` to turn it" % (
            sess["id"], ", ".join(live), live[-1], sess["id"]))
    last = turns[-1]
    why = last.get("fail_kind") or last["state"]
    more = ("\n\n" + extra.strip()) if (extra or "").strip() else ""
    native = sess.get("native_session") or next((r["native_session"] for r in reversed(turns) if r.get("native_session")), None)
    carry = {"check": last.get("check_cmd"), "expect": last.get("expect"), "fix_rounds": last.get("fix_rounds"), "schema": last.get("schema"),
             "retries": last.get("retries"), "idle_s": last.get("idle_s"), "timeout_s": last.get("timeout_s"),
             "on_limit": last.get("on_limit"), "raw": True, "footer_kept": last.get("footer"), "force": last["state"] != "limited",
             "grants": grants, "access": access, "priority": last.get("priority"),
             "fallback": ":".join(x for x in ((last.get("fallback") or {}).get("target"), (last.get("fallback") or {}).get("model")) if x) or None,
             "peer": None if last.get("peered") else last.get("peer"), "consult": last.get("consult"), "consult_by": last.get("consult_by")}
    if native:
        run = start(dict(carry, session=sess["id"], prompt=recover.CONTINUE % ("it ended as %s" % why) + more))
        run["resumed"] = "the same conversation"
        if RUN_ID.match(key) and key != last["id"]:                # a conversation goes on from where it is, not from an older turn
            run["resumed"] += " (from its last turn %s, with that turn's checks, not from %s)" % (last["id"], key)
        return run
    try:
        task = (run_dir(turns[0]["id"]) / "prompt.md").read_text(encoding="utf-8")
    except OSError:
        raise core.BridgeError(f"the first task of session %s is no longer on disk: start it again with `{brand.COMMAND} run`" % sess["id"])
    run = start(dict(carry, target=sess["target"], model=sess.get("model"), effort=sess.get("effort"),
                     access=access or sess.get("access"), cwd=sess.get("cwd"), name=None, no_memory=True, continues=last["id"], add_dirs=turns[0].get("add_dirs"),
                     images=turns[0].get("images"),
                     prompt=recover.FRESH % ("it ended as %s before the CLI opened a conversation" % why) + task + more))
    run["resumed"] = "a new session (the CLI had not opened a conversation)"
    return run


def cancel(run_id, settle=20):
    """Stop a run. A session's name or id stops every turn of it that waits or works, the waiting ones first (or the
    one that works would hand the session to them). A run whose task went on at a fallback is stopped there."""
    lead_only("stopping a run")
    key = (run_id or "").strip()
    if not RUN_ID.match(key):
        sess = find_session(key)
        live = []
        for rid in (sess or {}).get("turns") or []:
            try:
                if _reap(load(rid))["state"] not in core.TERMINAL:
                    live.append(rid)
            except core.BridgeError:
                continue
        if len(live) > 1:
            out = None
            for rid in reversed(live):
                out = cancel(rid, settle=settle)
            out["stopped"] = live
            return out
        if live:
            key = live[0]
    run_id = resolve(key)
    run = _reap(load(run_id))
    if run["state"] in core.TERMINAL:
        if run.get("fallback_pending"):                            # its worker is about to start the fallback run: tell it not to
            with core.locked("run-" + run_id):
                cur = load(run_id)
                cur["fallback_cancelled"] = True
                save(cur)
            end = core.now() + 15
            while core.now() < end:
                run = _reap(load(run_id))
                if not run.get("fallback_pending"):
                    break
                time.sleep(0.3)
        helper = run.get("helper")                                 # a run it had started for itself (a reader, a look) and was waiting for
        if helper:
            try:
                if _reap(load(helper))["state"] not in core.TERMINAL:
                    cancel(helper, settle=settle)
            except core.BridgeError:
                pass
        nxt = run.get("fallback_run")
        if nxt:
            try:
                if _reap(load(nxt))["state"] not in core.TERMINAL:
                    return cancel(nxt, settle=settle)
            except core.BridgeError:
                pass
        return run
    pid = run.get("worker_pid")
    code, out = _ps(pid) if pid else (1, "")
    if code != 0 or WORKER_FLAG not in out or run_id not in out:
        _refuse("the worker of %s could not be identified (pid %s): nothing was stopped" % (run_id, pid))
    try:
        os.killpg(int(pid), signal.SIGTERM)                      # the worker ends the CLI's own process group, then settles
    except OSError as e:
        _refuse("could not signal the worker of %s: %s" % (run_id, e))
    return wait(run_id, timeout=settle)


def steer(key, text, **req):
    """Turn a session while it works: stop its running and waiting turns, then give the new instruction as the next turn
    of the same conversation, so the agent keeps what it had read and done."""
    lead_only("steering an agent")
    key = (key or "").strip()
    sess = load_session(load(key)["session"]) if RUN_ID.match(key) else find_session(key)
    if not sess:
        raise core.BridgeError(f"no session or run %r (see `{brand.COMMAND} sessions`)" % key, code=2, kind="usage")
    if not (text or "").strip():
        raise core.BridgeError("the new instruction is empty", code=2, kind="usage")
    prepare(dict(req, session=sess["id"], prompt=text.strip()))    # every refusal comes before anything is stopped
    turns = []
    for rid in sess.get("turns") or []:
        try:
            turns.append(_reap(load(rid)))
        except core.BridgeError:
            continue
    def conversation():
        return sess.get("native_session") or next((r["native_session"] for r in reversed(turns) if r.get("native_session")), None)

    native = conversation()
    end = core.now() + int(core.config().get("steer_open_wait_s") or 0)
    while not native and core.now() < end and any(r["state"] not in core.TERMINAL for r in turns):
        time.sleep(1.0)                                            # its CLI is starting: the conversation opens in a moment
        sess = load_session(sess["id"]) or sess
        turns = [_reap(load(r["id"])) for r in turns]
        native = conversation()
    if not native:
        _refuse("session %s has no conversation to continue yet (its CLI has not opened one): nothing was stopped; wait a moment, or "
                "cancel it and start a new run with the full task" % sess["id"])
    stopped = []
    for r in reversed(turns):                                      # newest first: a waiting turn never gets to start
        if r["state"] not in core.TERMINAL:
            got = cancel(r["id"])
            if got["state"] not in core.TERMINAL:
                _refuse("%s did not stop within 20 seconds (it is %s): the new instruction was not sent, so it cannot start behind a "
                        f"turn that still works; `{brand.COMMAND} cancel %s` again, then `{brand.COMMAND} send`" % (r["id"], got["state"], r["id"]))
            stopped.append(got["id"])
    with core.locked("session-meta-" + sess["id"]):
        cur = load_session(sess["id"]) or sess
        if not cur.get("native_session"):                          # the stopped worker may not have written it yet
            cur["native_session"] = native
            save_session(cur)
    lead = "The lead stopped your previous turn before it finished. Keep what you learned and did, and follow this now:\n\n" if stopped else ""
    run = start(dict(req, session=sess["id"], prompt=lead + text.strip()))
    run["stopped"] = stopped
    return run


def cancel_all():
    """Stop every run that is waiting or working. Returns their records; one that could not be stopped says why."""
    lead_only("stopping the runs")
    out = []
    for r in list_runs(limit=100000):
        r = _reap(r)
        if r["state"] in core.TERMINAL:
            continue
        try:
            out.append(cancel(r["id"]))
        except core.BridgeError as e:
            out.append(dict(r, error="not stopped: %s" % e.message))
    return out


def prune(days, apply=False):
    """The ended runs older than `days` days, and the sessions left with no run; with `apply`, their records are removed
    from the bridge's own folder (the agents' work in the project folders is never touched). What the runs showed stays in
    the book."""
    every = [_reap(r) for r in list_runs(limit=100000)]            # a crashed run is settled first, so the book gets its row
    book.sync()
    cutoff = core.now() - max(0, days) * 86400
    old = [r for r in every if r["state"] in core.TERMINAL and (r.get("ended") or r.get("created") or 0) < cutoff]
    gone = set(r["id"] for r in old)
    size = 0
    for r in old:
        for base, _dirs, names in os.walk(str(run_dir(r["id"]))):
            for n in names:
                try:
                    size += os.lstat(os.path.join(base, n)).st_size
                except OSError:
                    continue

    def left(s):
        return [t for t in s.get("turns") or [] if isinstance(t, str) and RUN_ID.match(t) and t not in gone and (run_dir(t) / "run.json").exists()]

    empty = [s["id"] for s in list_sessions(limit=100000) if not left(s)]
    out = {"days": days, "runs": [r["id"] for r in old], "sessions": empty, "bytes": size, "removed": False}
    if apply:
        lead_only("removing records")
        for r in old:
            shutil.rmtree(str(run_dir(r["id"])), ignore_errors=True)
        for s in list_sessions(limit=100000):                       # under the session's own lock: a send at this moment is kept
            with core.locked("session-meta-" + s["id"]):
                cur = load_session(s["id"])
                if not cur:
                    continue
                kept = left(cur)
                if not kept:
                    _session_path(s["id"]).unlink()
                elif len(kept) != len(cur.get("turns") or []):
                    cur["turns"] = kept
                    save_session(cur)
        out["removed"] = True
    return out


# -------------------------------------------------------------------------------------------------------- text
def headline(run):
    """One line a caller reads first: ids, state, target, model, time, tokens."""
    bits = ["run %s" % run["id"], "session %s" % run.get("session"), "state %s" % run["state"], run["target"]]
    if run.get("model"):
        bits.append(run["model"])
    if run.get("effort"):
        bits.append("effort %s" % run["effort"])
    if run.get("duration_s") is not None:
        bits.append(core.span(run["duration_s"]))
    u = run.get("usage") or {}
    tok = sum(v for k, v in u.items() if k in ("input", "output") and isinstance(v, (int, float)))
    if tok:
        bits.append("%dk tokens" % round(tok / 1000.0) if tok >= 1000 else "%d tokens" % tok)
    if run.get("tools"):
        bits.append("%d tool calls" % run["tools"])
    if (run.get("attempts") or 1) > 1:
        bits.append("%d tries" % run["attempts"])
    if run.get("asks"):
        bits.append("NEEDS AN ANSWER" if run.get("asks_sure") else "ends on a question")
    return " | ".join(bits)


def cut_answer(run, text, most=None):
    """A long answer as a person at a terminal or a lead's tool call is shown it: its start and end, with a first line
    that says it is cut and the path of the whole text. What goes to a pipe or a file is never cut (`describe(whole=True)`):
    a runner that kept the cut text as the answer lost the middle of its files, and the author was asked again for parts it
    had already written."""
    most = int(most if most is not None else core.config().get("answer_max_chars") or 0)
    text = text or ""
    if most <= 0 or len(text) <= most:
        return text
    head, tail = int(most * 0.75), int(most * 0.2)
    first, last = text[:head].rstrip(), text[-tail:].lstrip() if tail else ""
    shown = len(first) + len(last)
    whole = run_dir(run["id"]) / "result.md"
    return ("[ANSWER SHOWN CUT: %d of its %d characters, the middle is left out. The whole answer is in %s; "
            f"`{brand.COMMAND} result %s --text` prints all of it]\n\n%s\n\n[... %d characters left out: the whole answer is in %s ...]\n\n%s" % (
                shown, len(text), whole, run["id"], first, len(text) - shown, whole, last))


def files_line(run):
    """One line on what the run changed in its folder, or None when that was not followed (read access, still working)."""
    files = run.get("files")
    if not isinstance(files, dict) or run.get("access") == "read":
        return None
    if files.get("note"):
        return "files changed: %s" % files["note"]
    bits = []
    for k in ("created", "modified", "deleted"):
        if files.get(k):
            bits.append("%s %s%s" % (k, ", ".join(core.flat(f) for f in files[k][:8]), " (+%d)" % (len(files[k]) - 8) if len(files[k]) > 8 else ""))
    if files.get("more"):
        bits.append("%d more" % files["more"])
    return "files changed: %s" % ("; ".join(bits) or "none in %s (not followed: %s)" % (
        core.short(run.get("cwd") or ""), ", ".join(sorted(core.SKIP_DIRS))))


def set_priority(key, priority):
    """Move a waiting run forward or back in the line for the parallel slots. A run that has started is not touched."""
    lead_only("change a run's priority")
    if priority not in core.PRIORITY:
        raise core.BridgeError("priority is high, normal or low, not %r" % (priority,), code=2, kind="usage")
    rid = resolve(key)
    with core.locked("run-" + rid):
        run = load(rid)
        if run["state"] != "queued" and not (run["state"] == "running" and not run.get("child_pid")):
            raise core.BridgeError("%s is %s: only a run that still waits can change its place" % (rid, run["state"]), code=1, kind="refused")
        run["priority"] = priority
        save(run)
    return run


def describe(run, text=None, whole=False):
    """The headline, the reason a run did not finish, the answer and what to do next. `whole` prints every character of
    the answer: the caller is a pipe, a file or somebody who asked for all of it."""
    out = [headline(run)]
    st = run["state"]
    if st in core.TERMINAL and files_line(run):
        out.append(files_line(run))
    if run.get("denied"):
        way = ""
        if run.get("access") == "read":
            way = f". It ran with read access: `{brand.COMMAND} send %s --access write \"go on\"` lets it change files in its folder" % run.get("session")
        elif run.get("access") != "full":
            way = (f". More than its access level gives comes only with full access (`{brand.COMMAND} send %s --access full \"go on\"`, where "
                   f"full control is turned on: `{brand.COMMAND} trust`)" % run.get("session"))
        out.append("denied by the CLI (a run cannot ask anyone): %s; the answer may lack that part%s" % (
            ", ".join(core.flat(d) for d in run["denied"]), way))
    if run.get("switched_from"):
        out.append("started on %s because %s %s (the fallback the lead named)" % (
            run["target"], run["switched_from"], run.get("switched_why") or "could not take it"))
    if run.get("continues"):
        out.append("this run goes on with the task of %s" % run["continues"])
    if run.get("handed_cut"):
        out.append("what was handed over with --from was longer than this model's share for it and went in cut, with the path of "
                   "the whole answer (%s)" % "; ".join(run["handed_cut"]))
    for s in run.get("shrunk") or []:
        out.append("%s is %s, over the %s this CLI opens: the agent got a smaller copy (%s), same length and sound" % (
            core.short(s["from"]), core.megabytes(s["bytes_from"]), core.megabytes(s["limit"]), s["how"]))
    if run.get("picked"):
        out.append("picked by the bridge: " + run["picked"])
    for c in run.get("consulted") or []:
        out.append("it asked another model (%s, %s): %s" % (c.get("who") or "nobody was ready", c.get("run") or "no run", core.clip(c.get("q") or "", 160)))
    for c in run.get("eyed") or []:
        out.append("it had a file watched (%s, %s): %s: %s" % (c.get("who") or "nobody could", c.get("run") or "no run",
                                                                core.short(c.get("file") or ""), core.clip(c.get("q") or "", 120)))
    if run.get("peered"):
        p = run["peered"]
        out.append("read by %s (%s): %s" % (p.get("who") or "no reviewer", p.get("run") or "no run", (
            "%s, %d findings, %s" % (p.get("verdict") or "no verdict", p.get("findings") or 0,
                                     ("the author answered them in one more turn" if p.get("answered") else
                                      "they went back to the author, whose answer did not come") if p.get("back")
                                     else "nothing went back to the author"))
            if p.get("run") else (p.get("note") or "it did not start")) + (
                " (%s)" % p["note"] if p.get("run") and p.get("note") else ""))
    if run.get("proposed_notes"):
        out.append(f"the agent proposed %d notes for the shared memory: {brand.COMMAND} memory proposed (accept or drop each after checking it)" % len(run["proposed_notes"]))
    if run.get("tries"):
        out.append("tries: %d (%s)" % (run.get("attempts") or 1, ", then ".join(run["tries"])))
    if run.get("access") == "full" or run.get("grants"):
        out.append("ran with %s" % " and ".join(x for x in ("full access (no sandbox, no approval)" if run.get("access") == "full" else "",
                                                          "the lead's grants: %s" % ", ".join(run.get("grants") or []) if run.get("grants") else "") if x))
    chk = run.get("check")
    if chk:
        out.append("the lead's check passed%s" % (" after %d fix round(s)" % chk["rounds"] if chk.get("rounds") else "") if chk.get("passed")
                   else "the lead's check FAILED (%s) after %d fix round(s)" % (chk.get("what"), chk.get("rounds") or 0))
    if st == "done" and text is not None and not text.strip():
        out.append(f"the agent ended without an answer, also when asked again: `{brand.COMMAND} log %s` shows its steps" % run["id"])
    if st in ("queued", "running"):
        if run.get("activity"):
            out.append("now: %s" % run["activity"])
        out.append(f"next: {brand.COMMAND} wait %s --timeout 540" % run["id"])
    elif st != "done":
        if run.get("error"):
            out.append("error: %s" % run["error"])
        if run.get("hint"):
            out.append("why: %s. next: %s" % (run.get("fail_kind"), run["hint"]))
        elif st == "limited":
            out.append(f"next: `{brand.COMMAND} status` shows which target is ready%s" % (
                "; %s resets %s" % (run["target"], core.local(run["limit_until"])) if run.get("limit_until") else ""))
        elif st == "auth":
            out.append("next: sign in to %s in a terminal (%s)" % (run["target"], hosts.signin_hint(run["target"]) or "see its documentation"))
        elif st == "timeout":
            out.append(f"next: the session keeps what was done; `{brand.COMMAND} resume %s` picks it up" % run["id"])
        if run.get("fallback_run"):
            out.append(f"the task went on at the fallback target as %s: {brand.COMMAND} wait %s" % (run["fallback_run"], run["fallback_run"]))
        elif run.get("fallback_error"):
            out.append("the fallback could not start: %s" % run["fallback_error"])
        elif run.get("fallback_pending"):
            out.append(f"the task is moving to the fallback target the lead named: `{brand.COMMAND} wait %s` follows it" % run["id"])
    if st == "done":
        if run.get("asks"):
            out.append("%s: %s" % ("the agent stopped and needs an answer from the lead" if run.get("asks_sure")
                                   else "the answer ends on a question", run["asks"]))
            out.append(f"answer in the same conversation: {brand.COMMAND} send %s \"...\"" % run.get("session"))
        if run.get("blocked"):
            out.append("the agent says it was blocked: %s" % run["blocked"])
        used, win = (run.get("usage_last") or {}).get("input"), run.get("context_window")
        if isinstance(used, (int, float)) and win and used >= 0.8 * win:
            out.append(f"its context is %d%% full: start a fresh session that carries this result over with `{brand.COMMAND} run %s --from %s \"...\"`" % (
                round(100.0 * used / win), run["target"], run.get("session")))
    if text and st == "done" and not run.get("watch") and run.get("task_kind") == "video" and any(
            core.media_kind(f) == "video" for f in run.get("attached") or []):
        out.append("the picture was read at about one frame a second: for a cut time or anything shorter than a second, "
                   f"`{brand.COMMAND} eye FILE \"...\" --range FROM-TO` shows every frame")
    if text and st == "done" and run.get("watch"):
        from . import frames
        out.append(frames.coverage(run["watch"], text)[1])
    if text:
        out.append("")
        out.append(text.rstrip() if whole else cut_answer(run, text.rstrip()))
    if st == "done" and not run.get("asks"):
        out.append("")
        out.append(f"follow-up in the same context: {brand.COMMAND} send %s \"...\"" % run.get("session"))
    return "\n".join(out)
