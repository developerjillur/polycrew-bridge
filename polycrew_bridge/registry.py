"""The live registry: for every target, whether it is installed and signed in, its models and efforts, its usage
limits and what it can do. Each part has its own age limit (config `ttl`), every target is read in its own thread, and
the result is kept in registry.json so a status line costs no CLI call. A run's outcome also lands here: a run that hit
a limit marks its target limited until the reset time the CLI named."""
import threading

from . import brand, adapters, core, hosts
from .adapters.agy import group_status, model_group

PARTS = ("probe", "models", "limits")


def _path():
    return core.home() / "registry.json"


def load():
    data = core.read_json(_path(), {}) or {}
    data.setdefault("targets", {})
    return data


def _fresh(entry, part, ttl, now):
    got = entry.get(part)
    return isinstance(got, dict) and (now - (got.get("at") or 0)) < ttl


def _read_target(name, cfg, entry, force, out, parts):
    ad = adapters.get(name, cfg)
    now = core.now()
    ttl = cfg["ttl"]
    fresh = {}
    try:
        if "probe" in parts and (force or not _fresh(entry, "probe", ttl["probe"], now)):
            fresh["probe"] = dict(ad.probe(), at=now)
            if fresh["probe"].get("auth_note"):
                fresh["probe"]["auth_note"] = core.redact(fresh["probe"]["auth_note"])
        installed = (fresh.get("probe") or entry.get("probe") or {}).get("installed")
        if installed:
            if "models" in parts and (force or not _fresh(entry, "models", ttl["models"], now)):
                fresh["models"] = dict(ad.models(), at=now)
            if "limits" in parts and (force or not _fresh(entry, "limits", ttl["limits"], now)):
                fresh["limits"] = dict(ad.limits(), at=now)
        fresh["caps"] = ad.capabilities()
        fresh["title"] = ad.title
    except Exception as e:                                   # one broken CLI must never hide the others
        fresh["read_error"] = "%s: %s" % (type(e).__name__, e)
    out[name] = fresh


def snapshot(refresh=False, targets=None, parts=PARTS):
    """The registry, with every stale part read again (all of it with refresh=True)."""
    cfg = core.config()
    data = load()
    wanted = [adapters.resolve(t) for t in (targets or adapters.names())]
    out, threads = {}, []
    for name in wanted:
        if name not in adapters.CLASSES:
            raise core.BridgeError("unknown target %r: the bridge knows %s" % (name, ", ".join(adapters.names())), code=2, kind="usage")
        if not (cfg["targets"].get(name) or {}).get("enabled", True):
            continue                                              # a target that is off costs nothing: its CLI is not started
        t = threading.Thread(target=_read_target, args=(name, cfg, data["targets"].get(name) or {}, refresh, out, parts))
        t.daemon = True
        t.start()
        threads.append(t)
    for t in threads:
        t.join(90)
    got = dict(out)                                           # a late thread may still write into `out`
    late = [n for n in wanted if n not in got and (cfg["targets"].get(n) or {}).get("enabled", True)]
    if any(got.values()) or late:
        with core.locked("registry"):
            data = load()                                     # another process may have written while we read the CLIs
            changed = data.get("version") != core.VERSION
            for name in [n for n in data["targets"] if n not in adapters.CLASSES]:
                del data["targets"][name]                     # the reading of a CLI the bridge no longer has
                changed = True
            for name, fresh in got.items():
                old = data["targets"].get(name) or {}
                entry = dict(old)
                entry.pop("read_error", None)
                entry.update(fresh)
                if entry != old:
                    data["targets"][name] = entry
                    changed = True
            for name in late:                                 # its earlier reading stays, marked as not read this time
                entry = data["targets"].setdefault(name, {})
                reason = "no answer within 90 s: what is shown is the earlier reading"
                if entry.get("read_error") != reason:
                    entry["read_error"] = reason
                    changed = True
            if changed:
                data.update(at=core.now(), version=core.VERSION)
                core.write_json(_path(), data)
    return view(data, cfg, wanted)


def _limit_view(lim, last, cfg, now):
    lim = dict(lim)
    if last.get("status") == "limited":
        until = last.get("until") or 0
        if not until:
            cleared = lim.get("state") == "ok" and (lim.get("at") or 0) > (last.get("at") or 0)
            until = 0 if cleared else (last.get("at") or 0) + int((cfg.get("ttl") or {}).get("limit_hold") or 3600)
        if until > now:
            lim.update(state="limited", until=until, note=last.get("message"))
    if lim.get("state") == "limited" and lim.get("until") and lim["until"] <= now:
        lim.update(state="unknown", note="the reset time passed; not read again yet")
    return lim


def model_state(entry, model=None):
    """The state and limits of the named model, or those of its target when its group is unknown."""
    state, lim = entry.get("state"), entry.get("limits") or {}
    group = model_group(model, lim.get("groups") or {})
    if group and state in ("ready", "limited", "unread"):
        lim = lim["groups"][group]
        if lim["state"] == "limited":
            state = "limited"
        elif state == "limited":
            state = "ready"
    elif not group and lim.get("groups") and state in ("ready", "unread") and (entry.get("ungrouped") or {}).get("state") == "limited":
        return "limited", entry["ungrouped"]                    # a model outside every usage group that met a limit itself
    return state, lim


def view(data=None, cfg=None, wanted=None):
    """The registry as callers read it: one entry per target with a derived `state` and `ready`."""
    cfg = cfg or core.config()
    data = data or load()
    now = core.now()
    res = {"at": data.get("at"), "targets": {}}
    for name in (wanted or adapters.names()):
        e = dict(data["targets"].get(name) or {})
        tcfg = cfg["targets"].get(name) or {}
        probe, lim = e.get("probe") or {}, dict(e.get("limits") or {})
        last = e.get("last_outcome") or {}
        # A run that was refused for a limit is the CLI's own word: it holds until the reset time it named, whatever a
        # usage reading says meanwhile (the reading can cover another window or model). A later finished run clears it.
        # It was said about one account: after the user signs in to another, the fresh reading decides again.
        # When the CLI named no reset time, the hold lasts ttl.limit_hold (an hour) unless a later reading says ok: a
        # reading that knows nothing (claude and gemini have no usage reader) must not clear it.
        moved = bool(last.get("account") and lim.get("account") and last["account"] != lim["account"])
        if lim.get("groups"):
            outcomes = e.get("group_outcomes") or {}
            groups = {g: _limit_view(dict(info, at=lim.get("at")), outcomes.get(g) or {}, cfg, now)
                      for g, info in lim["groups"].items()}
            lim.update(group_status(groups), groups=groups)
            e["ungrouped"] = _limit_view({"at": lim.get("at")}, e.get("ungrouped_outcome") or {}, cfg, now)
        else:
            lim = _limit_view(lim, {} if moved else last, cfg, now)
        if not tcfg.get("enabled", True):
            state = "disabled"
        elif probe and not probe.get("installed"):
            state = "missing"
        elif e.get("gone"):                                    # the vendor refused this client for the account: a status
            state = "signed-out"                               # probe cannot see that, so it holds until a run ends well
            e["probe"] = probe = dict(probe, auth_note=e["gone"].get("note"))
        elif probe.get("auth") == "no" or (last.get("status") == "auth" and (last.get("at") or 0) >= (probe.get("at") or 0)):
            state = "signed-out"
        elif lim.get("state") == "limited":
            state = "limited"                                  # also when a run found the limit before any status reading
        elif not probe:
            state = "unread"
        else:
            state = "ready"
        e["limits"] = lim
        e["state"] = state
        e["ready"] = state == "ready"
        pm, pe, psrc = preferred(name, cfg, data)
        e["defaults"] = {"model": pm, "effort": pe, "from": psrc}
        e["deny_models"] = tcfg.get("deny_models") or []
        res["targets"][name] = e
    return res


def preferred(target, cfg=None, data=None):
    """(model, effort, where from) of a run of `target` whose lead names no model: the user's own setting
    (targets.NAME.default_model: "config"), else the configured choice (config `prefer`) where the CLI lists that model today
    ("prefer"), else the CLI's own default with no effort named ("cli"). The house effort goes along only where that
    model has it. `data` is a registry reading; without one the kept reading is used, read again when it has aged out."""
    cfg = cfg or core.config()
    tcfg = cfg["targets"].get(target) or {}
    if tcfg.get("default_model"):
        return tcfg["default_model"], tcfg.get("default_effort"), "config"
    if data is None:
        data = load()
        entry = (data.get("targets") or {}).get(target) or {}
        ttl = int((cfg.get("ttl") or {}).get("models") or 21600)
        if (tcfg.get("enabled", True) and core.depth() == 0 and isinstance(entry.get("models"), dict)
                and not _fresh(entry, "models", ttl, core.now())):
            try:                                                   # a model the CLI dropped must not stay the default on an old list.
                # (A registry that was never read is left alone: setup and a session's start read it; until then the CLI's own default runs.)
                data = snapshot(targets=[target], parts=("probe", "models"))
            except (core.BridgeError, OSError):
                pass
    models = ((data.get("targets") or {}).get(target) or {}).get("models") or {}
    want = (cfg.get("prefer") or {}).get(target) or {}
    item = next((m for m in models.get("items") or [] if m.get("id") == want.get("model") and not m.get("hidden")), None)
    if want.get("model") and item:
        effort = tcfg.get("default_effort") or want.get("effort")
        if effort and item.get("efforts") is not None and effort not in (item.get("efforts") or []):
            effort = None                                          # the model has no such effort: its own default runs
        return want["model"], effort, "prefer"
    return models.get("default"), tcfg.get("default_effort"), "cli"


def note_outcome(target, status, until=None, message=None, limits_seen=None, model=None):
    """Record how a run ended, so the next status line knows a limit or a sign-out without asking the CLI."""
    with core.locked("registry"):
        data = load()
        entry = data["targets"].setdefault(target, {})
        entry["last_outcome"] = {"status": status, "at": core.now(), "until": until, "message": core.clip(core.redact(message or ""), 300) or None,
                                 "account": (entry.get("limits") or {}).get("account") or (entry.get("last_outcome") or {}).get("account")}
        if limits_seen:
            entry["limits_seen"] = dict(limits_seen, at=core.now())
        lim = entry.get("limits") or {}
        if lim.get("groups"):
            group = model_group(model, lim["groups"])
            if group and status in ("limited", "done"):
                entry.setdefault("group_outcomes", {})[group] = entry["last_outcome"]
            elif not group and status in ("limited", "done"):   # a model no group's name covers: its limit is held for itself
                entry["ungrouped_outcome"] = entry["last_outcome"]
            if status == "limited":
                lim["at"] = 0                                  # refresh without losing what is known of the other groups
        elif status == "limited":
            entry.pop("limits", None)                          # force a fresh reading next time
        if status == "auth" and core.GONE in (message or ""):
            entry["gone"] = {"at": core.now(), "note": core.clip(message, 300)}
        elif status == "done":
            entry.pop("gone", None)
        ref = entry.get("refused")
        if status == "done" and ref:
            if not ref.get("model") or not model or model == ref["model"]:
                entry.pop("refused", None)                     # the refused model answered (or nobody knows which it was)
            else:
                ref["other_ok"] = model                        # another model answered: the sign-in is good, that model is not
        core.write_json(_path(), data)


def note_refusal(target, model, message):
    """The account refused a model on this target: held for the status line until that model answers there, the account
    read from the CLI is another one, or a day has gone (`refusal_shown`)."""
    with core.locked("registry"):
        data = load()
        entry = data["targets"].setdefault(target, {})
        entry["refused"] = {"at": core.now(), "model": model, "note": core.clip(core.redact(message or ""), 200) or None,
                            "account": (entry.get("limits") or {}).get("account")}
        core.write_json(_path(), data)


def refusal(entry, cfg=None):
    """The refusal still worth showing on a target's line, or None: not one of another account, not an old one."""
    r = entry.get("refused")
    if not r:
        return None
    hold = int(((cfg or core.config()).get("ttl") or {}).get("refusal_shown") or 86400)
    now_acct = (entry.get("limits") or {}).get("account")
    if core.now() - (r.get("at") or 0) > hold or (r.get("account") and now_acct and r["account"] != now_acct):
        return None
    return r


def age(data):
    return None if not data.get("at") else core.now() - data["at"]


# ------------------------------------------------------------------------------------------------------------ text
def _limit_text(lim):
    bits = []
    for w in lim.get("windows") or []:
        if w.get("left") is None:
            continue
        s = "%s %s%% left" % (w["name"], ("%g" % w["left"]))
        if w.get("resets_at") and w["left"] < 25:
            s += " (resets %s)" % core.local(w["resets_at"])
        bits.append(s)
    return ", ".join(bits)


def machine_line(m):
    """One line on the Mac's own state, as the bridge acts on it."""
    mem = {1: "normal", 2: "warning", 4: "critical"}.get(m.get("memory"), "not read")
    tail = "busy (%s): one agent at a time" % m["why"] if m.get("busy") else "room for agents%s" % (" (%s)" % m["note"] if m.get("note") else "")
    return "machine: load %s on %d cores, memory %s: %s" % (("%g" % m["load"]), m["cores"], mem, tail)


def target_line(name, e, models=6):
    probe = e.get("probe") or {}
    lim = e.get("limits") or {}
    head = "%s %s" % (name, probe.get("version") or "")
    st = e.get("state")
    if st == "ready":
        tail = "ready"
        lt = _limit_text(lim)
        if lt:
            tail += ", " + lt
    elif st == "limited":
        tail = "LIMITED" + (" until %s" % core.local(lim["until"]) if lim.get("until") else "")
        lt = _limit_text(lim)
        if lt:
            tail += " (%s)" % lt
    elif st == "signed-out":
        note = probe.get("auth_note") or ""
        hint = hosts.signin_hint(name)
        tail = ("NOT SERVED" if e.get("gone") else "SIGNED OUT") + (": %s" % note if note else "")
        if hint and not e.get("gone") and hint.split(" (")[0] not in note and "sign in" not in note.lower():
            tail += " (sign in: %s)" % hint
    elif st == "missing":
        hint = hosts.install_hint(name)
        return "%s: not installed%s" % (name, " (to get it: %s)" % hint if hint else "")
    elif st == "disabled":
        return "%s: off in the bridge config" % name
    else:
        tail = f"not read yet (run `{brand.COMMAND} status --refresh`)"
    items = [m for m in ((e.get("models") or {}).get("items") or []) if not m.get("hidden")]
    ids = [m["id"] for m in items[:models]]
    more = len(items) - len(ids)
    line = "%s: %s" % (head.strip(), tail)
    if ids and st in ("ready", "limited"):
        line += " | models: %s%s" % (", ".join(ids), " (+%d)" % more if more > 0 else "")
        d = (e.get("defaults") or {}).get("model")
        if d:
            line += " | default %s" % d
    if e.get("read_error"):
        line += " [not read this time: %s]" % core.clip(e["read_error"], 80)
    r = refusal(e) if st == "ready" else None
    if r and r.get("other_ok"):
        line += " [its account refused %s at %s; %s answered since: the sign-in is good, pick another model]" % (
            r.get("model") or "a model", core.local(r.get("at")), r["other_ok"])
    elif r:
        line += " [ITS ACCOUNT REFUSED %s at %s: if a second model is refused too, the sign-in is at fault]" % (
            r.get("model") or "a model", core.local(r.get("at")))
    return line


def compact(v, models=6):
    """A few lines for a session's context: one per target."""
    lines = [target_line(n, e, models) for n, e in v["targets"].items() if e.get("state") not in ("missing", "disabled")]
    absent = [n for n, e in v["targets"].items() if e.get("state") in ("missing", "disabled")]
    if absent:
        gets = ["%s: %s" % (n, hosts.install_hint(n)) for n in absent if v["targets"][n].get("state") == "missing" and hosts.install_hint(n)]
        lines.append("not available: %s" % ", ".join(absent) + (" (to get: %s)" % "; ".join(gets) if gets else ""))
    return "\n".join(lines)


def full_text(v, show_hidden=False):
    out = []
    for name, e in v["targets"].items():
        out.append(target_line(name, e, models=99))
        if e.get("state") in ("missing", "disabled", "unread"):
            continue
        lim = e.get("limits") or {}
        if lim.get("plan"):
            out.append("  plan: %s" % lim["plan"])
        for w in lim.get("windows") or []:
            out.append("  limit %-14s used %s%%, left %s%%%s" % (w["name"], "%g" % w["used"] if w.get("used") is not None else "?",
                                                                "%g" % w["left"] if w.get("left") is not None else "?",
                                                                ", resets %s" % core.local(w["resets_at"]) if w.get("resets_at") else ""))
        if lim.get("note"):
            out.append("  limits: %s" % lim["note"])
        caps = e.get("caps") or {}
        if caps:
            out.append("  sessions: %s | effort: %s" % (caps.get("sessions"), ", ".join(caps.get("effort") or []) or "no effort flag"))
            for k in ("read", "write", "full"):
                out.append("  access %-5s %s" % (k, (caps.get("access") or {}).get(k)))
            out.append("  tools: %s" % caps.get("tools"))
            for n in caps.get("notes") or []:
                out.append("  note: %s" % n)
        if e.get("read_error"):
            out.append("  read error: %s" % e["read_error"])
    return "\n".join(out)


def models_text(v, show_hidden=False):
    out = []
    for name, e in v["targets"].items():
        m = e.get("models") or {}
        items = [i for i in m.get("items") or [] if show_hidden or not i.get("hidden")]
        out.append("%s (%s)%s" % (name, e.get("state"), " default: %s" % (e.get("defaults") or {}).get("model") if (e.get("defaults") or {}).get("model") else ""))
        for i in items:
            eff = ", ".join(i.get("efforts") or [])
            line = "  %-28s %s" % (i["id"], i.get("name") or "")
            if eff:
                line += " | effort: %s%s" % (eff, " (default %s)" % i["default_effort"] if i.get("default_effort") else "")
            if i.get("context"):
                line += " | context %dk" % (i["context"] // 1000)
            if i.get("inputs"):
                line += " | takes %s%s" % (", ".join(i["inputs"]), ", web search" if i.get("search") else "")
            if i.get("note"):
                line += " | %s" % i["note"]
            out.append(line)
        if not items:
            out.append("  (no model list: %s)" % (m.get("source") or "not read"))
    return "\n".join(out)


def caps_text(v):
    """What each target can take in, make and do: the sheet a lead reads before it chooses who gets a task."""
    out = []
    for name, e in v["targets"].items():
        caps = e.get("caps") or {}
        out.append("%s (%s)" % (name, e.get("state")))
        if e.get("state") in ("missing", "disabled"):
            continue
        for kind in ("image", "video", "audio"):
            out.append("  reads %-5s %s" % (kind, (caps.get("inputs") or {}).get(kind) or "not measured"))
        for kind, text in sorted((caps.get("makes") or {}).items()):
            out.append("  makes %-5s %s" % (kind, text))
        feats = (e.get("models") or {}).get("features") or {}
        if feats:
            out.append("  features (the CLI's own list): %s" % ", ".join(
                "%s %s (%s)" % (k, "on" if f.get("on") else "off", f.get("stage")) for k, f in sorted(feats.items())))
        out.append("  answer in a JSON Schema: %s | extra folders: %s | attach an image by flag: %s" % (
            "yes" if caps.get("schema") else "no", "yes" if caps.get("add_dirs") else "no", "yes" if caps.get("images") else "no"))
        out.append("  effort: %s | sessions: %s" % (", ".join(caps.get("effort") or []) or "no effort flag", caps.get("sessions")))
        out.append("  tools: %s" % caps.get("tools"))
        out.extend("  note: " + core.flat(n) for n in caps.get("notes") or [])
    return "\n".join(out)
