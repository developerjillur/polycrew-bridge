"""Who gets a task. For each kind of task the bridge holds an order of CLIs and models (config `routes`, the user's to
change). It starts from what the CLIs are known to take in and, where that is not known, from a plain starting order.
The book then moves it: every ended run of that kind counts for or against the model that did it, and the lead's own
grades count most. A choice is always explained, with the numbers it stands on, and nothing is picked that is at its
limit, signed out, denied or unable to do what the task needs."""
from . import brand, adapters, book, core, registry

# TARGET[:MODEL[:EFFORT]], best first. Where a line names no model, the target's own default is used.
ROUTES = {
    "video": ["agy"],
    "audio": ["agy"],
    "vision": ["agy", "codex", "claude:sonnet"],
    "image": ["agy", "codex"],
    "review": ["codex", "agy", "claude:opus"],
    "debug": ["codex", "agy", "claude:sonnet"],
    "code": ["codex", "claude:sonnet", "agy"],
    "plan": ["codex", "agy", "claude:opus"],
    "research": ["agy", "codex"],
    "browse": ["agy"],
    "script": ["agy", "claude:opus", "codex"],
    "write": ["agy", "claude:sonnet", "codex"],
    "data": ["codex", "agy", "claude:sonnet"],
    "other": ["codex", "agy", "claude:sonnet"],
}
# Where an order comes from. "measured" lines were seen on real CLIs; the rest is a starting order the book corrects.
BASIS = {
    "video": "measured on one account: of the CLIs here only Antigravity's Gemini models take a video file as it is; "
             f"GPT reads a video's picture as labelled frame sheets (`{brand.COMMAND} eye FILE Q --by codex`)",
    "audio": "measured on one account: of the CLIs here only Antigravity's Gemini models hear an audio file; GPT "
             f"hears one through an API gateway only (`{brand.COMMAND} eye FILE Q --by codex`)",
    "image": "measured on one account: Antigravity's image tool made and edited pictures; Codex has an image tool of its own",
}
NEEDS_OF = {"video": ["video"], "audio": ["audio"], "vision": ["image"], "image": ["make-image"]}
MIN_RUNS = 3          # runs of a kind a model needs in the book before it may enter an order by its numbers alone
PRIOR_WEIGHT = 3.0    # how many runs the starting order is worth against the book
RESERVE = 10.0        # percent of a usage window: a model with less left is tried after the others


def family(target, model):
    """The house a model comes from, by its name: a review should not come from the author's own house."""
    m = (model or "").lower()
    for name, marks in (("claude", ("claude", "sonnet", "opus", "haiku", "fable", "mythos")), ("gemini", ("gemini",)),
                        ("gpt", ("gpt", "codex", "o3", "o4"))):
        if any(k in m for k in marks):
            return name
    return {"codex": "gpt", "agy": "gemini", "gemini": "gemini", "claude": "claude"}.get(target, target)


def family_named(target, model=None, cfg=None):
    """The family of a model named by its CLI alone: the model that CLI would start (the user's default, else its own)."""
    if not model:
        cfg = cfg or core.config()
        model = registry.preferred(target, cfg)[0]
    return family(target, model)


def parse(spec):
    parts = (str(spec).strip().split(":") + [None, None])[:3]
    return parts[0], parts[1] or None, parts[2] or None


def headroom(limits):
    """(percent left in the tightest usage window, its name), or (None, None) when unread. `limits` is what
    `registry.model_state` gives for the model: its own usage group where the CLI has groups, else the CLI's windows."""
    if (limits or {}).get("groups"):
        return None, None                                          # the CLI has usage groups and this model's is not known
    windows = [w for w in (limits or {}).get("windows") or [] if isinstance(w.get("left"), (int, float))]
    if not windows:
        return None, None
    low = min(windows, key=lambda w: w["left"])
    return float(low["left"]), low.get("name")


def _prior(place):
    return max(0.3, 0.75 - 0.06 * place)


def plan(kind=None, needs=None, access=None, exclude_family=None, prefer=None, want=1, v=None, model=None):
    """The candidates for a task, best first, each with why it stands where it stands; `choice` is the first that can
    take the task now, `choices` the first `want` of different families where that is possible. `model` is a model the
    lead named itself: every candidate is judged with it (its usage group, its record), not with the route's."""
    model_named = model
    from . import runs
    cfg = core.config()
    kind = kind or "other"
    if kind not in book.KINDS:
        raise core.BridgeError("a task's kind is one of %s, not %r" % (", ".join(book.KINDS), kind), code=2, kind="usage")
    needs = _unique([str(n).strip().lower() for n in needs or [] if str(n).strip()] + list(NEEDS_OF.get(kind, [])))    # an attached picture adds "image", it does not drop "make-image"
    bad = [n for n in needs if n not in runs.NEEDS]
    if bad:
        raise core.BridgeError("a need is one of %s, not %s" % (", ".join(runs.NEEDS), ", ".join(bad)), code=2, kind="usage")
    route = list((cfg.get("routes") or {}).get(kind) or ROUTES.get(kind) or ROUTES["other"])
    if kind == "other" and not (cfg.get("routes") or {}).get(kind) and cfg.get("auto_order"):
        route = list(cfg["auto_order"])                            # the older setting still orders a task of no named kind
    v = v or registry.snapshot()
    listed = [parse(s) for s in route]
    seen = set((t, m) for t, m, _e in listed)
    rows = book.rows(90, kind)
    by_model = {}
    for r in rows:
        by_model.setdefault((r.get("target"), r.get("model")), []).append(r)
    cands = []
    for place, (target, model, effort) in enumerate(listed):
        cands.append({"target": target, "model": model, "effort": effort, "place": place + 1})
    for (target, model), group in sorted(by_model.items(), key=lambda kv: -len(kv[1])):   # a model the book knows and the order does not
        s = book.summary(group)
        # The user named a model for this CLI (config `prefer`, or its default_model): another model of the same CLI
        # does not come in on its numbers alone (a model other callers happened to run could otherwise take the lead
        # from the one the user chose).
        held = not cfg.get("book_adds_models") and registry.preferred(target, cfg, v if "targets" in v else None)[2] != "cli"
        if not held and s["counted"] >= MIN_RUNS and target in adapters.names() and not any(
                c["target"] == target and (c["model"] == model or (c["model"] is None and (v["targets"].get(target) or {}).get(
                    "defaults", {}).get("model") == model)) for c in cands):
            cands.append({"target": target, "model": model, "effort": None, "place": None})
    excluded = set(str(x).strip().lower() for x in exclude_family or [] if str(x).strip())
    for c in cands:
        target = c["target"]
        e = v["targets"].get(target) or {}
        tcfg = cfg["targets"].get(target) or {}
        items = ((e.get("models") or {}).get("items") or [])
        if model_named:
            c["model"] = None                                       # the lead's model stands; the route's is not judged
            c["unlisted"] = bool(items) and not any(m.get("id") == model_named for m in items)
        elif c["model"] and items and not any(m.get("id") == c["model"] for m in items):
            c["renamed"] = c["model"]                              # the order names a model the CLI no longer lists: its default
            c["model"] = None
        if not model_named and c["model"] is None and not c["effort"] and (e.get("defaults") or {}).get("from") == "prefer":
            c["effort"] = (e.get("defaults") or {}).get("effort")  # the house choice comes with its effort
        model = model_named or c["model"] or (e.get("defaults") or {}).get("model")
        c["model_used"] = model
        c["family"] = family(target, model)
        why = None
        if target not in adapters.names():
            why = "no such target"
        elif registry.model_state(e, model)[0] != "ready":      # the CLI, or the usage group this model draws on
            why = registry.model_state(e, model)[0] or "not ready"
        else:
            ad = adapters.get(target, cfg)
            want_access = access or tcfg.get("default_access") or cfg.get("default_access") or "write"
            verdict = runs._meets(ad.capabilities(), needs) if needs else "yes"
            if want_access not in ad.access_levels:
                why = "runs only with %s access" % " or ".join(ad.access_levels)
            elif want_access == "full" and not cfg.get("allow_full_access"):
                why = "full access is off"
            if why:
                pass
            elif model and runs.denied(target, model, cfg):
                why = "model %s is denied by the bridge policy" % model
            elif c["effort"] and c["effort"] not in next(
                    (m.get("efforts") or list(ad.efforts or ()) for m in items if m.get("id") == model), list(ad.efforts or ())):
                c["effort"] = None                                 # the order names an effort this model no longer has: its default
            if not why and verdict not in ("yes", "unknown"):
                why = verdict
            elif not why and verdict == "unknown":
                c["unmeasured_need"] = True
            if not why and c["family"] in excluded:
                why = "the %s family is left out of this choice" % c["family"]
        c["passed"] = why
        left, window = headroom(registry.model_state(e, model)[1])
        c["left"], c["window"] = left, window
        group = by_model.get((target, model)) or []
        pooled = False
        if c["effort"] and group:                                  # an order that names an effort is judged on runs at that effort
            same = [r for r in group if r.get("effort") == c["effort"]]
            if book.summary(same)["counted"] >= MIN_RUNS:
                group = same
            else:
                pooled = any(r.get("effort") != c["effort"] for r in group)
        s = book.summary(group) if group else None
        c["evidence"] = dict((k, s[k]) for k in ("runs", "counted", "good", "grades", "grade", "seconds_mid", "checked", "check_passed",
                                                 "unchecked")) if s else None
        if c["evidence"]:
            c["evidence"]["any_effort"] = pooled or None
        prior = _prior((c["place"] or len(listed) + 1) - 1)
        if s and s["counted"]:
            seen_score = s["worth"]
            c["score"] = round((s["weight"] * seen_score + PRIOR_WEIGHT * prior) / (s["weight"] + PRIOR_WEIGHT), 3)
        else:
            c["score"] = round(prior, 3)
        c["low"] = left is not None and left < float(cfg.get("limit_reserve_pct", RESERVE))
    open_ = [c for c in cands if not c["passed"]]
    top = max([c["score"] for c in open_ if not c["low"] and not c.get("unmeasured_need")] or [c["score"] for c in open_] or [0])

    def key(c):
        fast = c["evidence"] and c["evidence"].get("seconds_mid")
        near = prefer == "fast" and top - c["score"] <= 0.1 and fast is not None
        return (bool(c.get("unlisted")), bool(c.get("unmeasured_need")), bool(c["low"]), 0 if near else 1, fast if near else 0, -c["score"], c["place"] or 99)

    open_.sort(key=key)
    choices, fams = [], set()
    for c in open_:                                                # several agents for one task: different houses first
        if len(choices) < want and c["family"] not in fams:
            choices.append(c)
            fams.add(c["family"])
    for c in open_:
        if len(choices) < want and c not in choices:
            choices.append(c)
    ranked = open_ + [c for c in cands if c["passed"]]
    return {"kind": kind, "needs": needs, "access": access, "prefer": prefer, "choice": choices[0] if choices else None,
            "choices": choices, "candidates": ranked, "basis": BASIS.get(kind) or "a starting order, not a measurement: the book corrects it",
            "route": route, "route_from": "config" if (cfg.get("routes") or {}).get(kind) else "default",
            "passed_over": _unique("%s: %s" % (name_of(c) if c.get("model") else c["target"], c["passed"]) for c in ranked if c["passed"])}


def _unique(items):
    out = []
    for i in items:
        if i not in out:
            out.append(i)
    return out


def name_of(c):
    return " ".join(x for x in (c["target"], c.get("model_used") or c.get("model"), c.get("effort")) if x)


def flags_of(c):
    """The same choice as the flags of `polycrew run`."""
    return "%s%s%s" % (c["target"], " -m %s" % c["model_used"] if c.get("model_used") else "", " -e %s" % c["effort"] if c.get("effort") else "")


def why_of(c):
    bits = []
    bits.append("place %d in the order" % c["place"] if c.get("place") else "not in the order: in on its numbers")
    ev = c.get("evidence")
    if ev and ev["counted"]:
        said = "%d runs of this kind: %d good" % (ev["counted"], ev["good"])
        if ev["checked"]:
            said += ", checks %d/%d" % (ev["check_passed"], ev["checked"])
        if ev["grades"]:
            said += ", grade %.1f" % ev["grade"]
        if ev.get("unchecked"):
            said += ", %d nobody checked" % ev["unchecked"]
        if ev.get("any_effort"):
            said += ", at any effort"
        if ev.get("seconds_mid") is not None:
            said += ", about %s" % core.span(ev["seconds_mid"])
        bits.append(said)
    else:
        bits.append("no runs of this kind in the book yet")
    if c.get("left") is not None:
        bits.append("%s %d%% left%s" % (c.get("window") or "limit", round(c["left"]), " (low: tried after the others)" if c.get("low") else ""))
    else:
        bits.append("limit not readable")
    if c.get("unmeasured_need"):
        bits.append("its ability for this was never measured")
    if c.get("renamed"):
        bits.append("the order names %s, which it no longer lists: its default instead" % c["renamed"])
    return "; ".join(bits)


def text(p):
    c = p["choice"]
    if not c:
        return "no target can take a %s task now%s" % (p["kind"], ": " + "; ".join(p["passed_over"]) if p["passed_over"] else "")
    lines = ["use: %s   (%s task%s)" % (flags_of(c), p["kind"], ", needs " + ", ".join(p["needs"]) if p["needs"] else ""),
             "why: " + why_of(c)]
    rest = [x for x in p["candidates"] if x is not c and not x["passed"]]
    for i, x in enumerate(rest[:4]):
        lines.append("%s %s (%s)" % ("then:" if i == 0 else "     ", flags_of(x), why_of(x)))
    if p["passed_over"]:
        lines.append("passed over: " + "; ".join(p["passed_over"]))
    lines.append(f"basis: %s. The order: %s (%s; you change it with `{brand.COMMAND} config set routes.%s ...`). The numbers: "
                 f"`{brand.COMMAND} stats --kind %s`." % (p["basis"], ", ".join(p["route"]), "from the config" if p["route_from"] == "config" else
                                             "the bridge's own", p["kind"], p["kind"]))
    return "\n".join(lines)


def digest(v=None, kinds=("code", "review", "plan", "script", "video", "image")):
    """One line for the lead's session start: who is first for the common kinds of task right now."""
    out = []
    for k in kinds:
        try:
            c = plan(k, v=v)["choice"]
        except core.BridgeError:
            c = None
        if c:
            out.append("%s: %s" % (k, flags_of(c)))
    return "first choice by task: " + "; ".join(out) if out else ""
