"""What the lead shares with its agents, kept by the bridge because the CLIs share nothing with each other: shared
notes (a small memory every new agent session is given at its start) and named agents (a target, model, effort, access
and role under one name, so the lead assigns work to "@reviewer" the way it names a subagent). Both are written only by
the lead: a bridged agent reads its notes in its prompt and answers in its report. What an agent learned comes back as
`LEARNED:` lines at the end of its answer: the bridge keeps them apart as proposals, no agent is given one, and a
proposal becomes a note only when the lead accepts it."""
import os
import re

from . import brand, adapters, core

NOTE_MAX = 2000                 # one note
NOTES_MAX = 6000                # what one prompt is given, newest first
LESSONS_PER_RUN = 3             # `LEARNED:` lines taken from one answer
LESSON_MAX = 400                # one of them
PROPOSED_MAX = 200              # proposals kept; the oldest leave first
LESSON_RE = re.compile(r"^[ \t>*-]*LEARNED:[ \t]*(\S.*)$", re.M)
AGENT_NAME = re.compile(r"[a-z][a-z0-9-]{1,30}")              # used with fullmatch: no line break slips past the end
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/\[\]-]{0,79}")
EFFORT = re.compile(r"[a-z]{1,12}")


def _lead_only(what):
    if core.depth() > 0:
        raise core.BridgeError("%s is the lead's to change: a bridged agent reports in its answer instead" % what, code=1, kind="refused")


# ---------------------------------------------------------------------------------------------------- shared notes
def _notes_path():
    return core.home() / "memory.json"


def all_notes():
    data = core.read_own_json(_notes_path())
    return [n for n in data.get("notes") or [] if isinstance(n, dict)]


def note_add(text, scope="project", cwd=None, target=None):
    _lead_only("the shared memory")
    if target and target not in adapters.names():
        raise core.BridgeError("a note is for one CLI (%s) or for all of them" % ", ".join(adapters.names()), code=2, kind="usage")
    text = (text or "").strip()
    if not text:
        raise core.BridgeError("the note is empty", code=2, kind="usage")
    if len(text) > NOTE_MAX:
        raise core.BridgeError("a note holds at most %d characters (this one has %d): keep the fact, point to the file" % (NOTE_MAX, len(text)),
                               code=2, kind="usage")
    if scope not in ("project", "global"):
        raise core.BridgeError("scope is project or global", code=2, kind="usage")
    note = {"id": core.new_id("n", 6), "text": text, "scope": scope, "created": core.now(),
            "project": os.path.realpath(os.path.expanduser(cwd or os.getcwd())) if scope == "project" else None}
    if target:
        note["for"] = target
    with core.locked("memory"):
        data = core.read_own_json(_notes_path())
        data["notes"] = [n for n in data.get("notes") or [] if isinstance(n, dict)] + [note]
        core.write_json(_notes_path(), data)
    return note


def note_remove(note_id):
    _lead_only("the shared memory")
    with core.locked("memory"):
        data = core.read_own_json(_notes_path())
        keep = [n for n in data.get("notes") or [] if isinstance(n, dict) and n.get("id") != note_id]
        if len(keep) == len(data.get("notes") or []):
            raise core.BridgeError(f"no note %r (see `{brand.COMMAND} memory list`)" % note_id, code=2, kind="usage")
        data["notes"] = keep
        core.write_json(_notes_path(), data)
    return {"removed": note_id}


def notes_for(cwd, since=None, target=None, find=None):
    """The notes a run in `cwd` is given: every global one and those of this folder or a folder above it, oldest first;
    with `since`, only the ones written after that time (a follow-up turn already has the earlier ones); with `target`,
    not the ones written for another CLI; with `find`, only the ones that hold every one of its words."""
    cwd = os.path.realpath(cwd)
    words = [w for w in (find or "").lower().split() if w]
    out = []
    for n in all_notes():
        proj = os.path.realpath(n["project"]) if n.get("project") else None
        if target and n.get("for") and n["for"] != target:
            continue
        if words and not all(w in n.get("text", "").lower() for w in words):
            continue
        if n.get("scope") == "project" and not (proj and (cwd == proj or cwd.startswith(proj.rstrip(os.sep) + os.sep))):
            continue
        if since and (n.get("created") or 0) <= since:
            continue
        out.append(n)
    out.sort(key=lambda n: n.get("created") or 0)
    return out


# --------------------------------------------------------------------------------- what the agents propose back
def _norm(text):
    return " ".join(re.sub(r"[^\w\s]", " ", (text or "").lower()).split())


def lessons_from(text):
    """The `LEARNED:` lines of an answer: at most a few, each short, none twice."""
    out = []
    for m in LESSON_RE.finditer(text or ""):
        one = " ".join(m.group(1).split()).strip("`*_ ")
        if 12 <= len(one) <= LESSON_MAX and _norm(one) not in [_norm(x) for x in out]:
            out.append(one)
    return out[-LESSONS_PER_RUN:]


def proposed():
    data = core.read_own_json(_notes_path())
    return [p for p in data.get("proposed") or [] if isinstance(p, dict)]


def propose(run, text):
    """Keep what a run's answer marked as learned, apart from the notes. Called by the worker, never by an agent's own
    command: the words are another model's, so nobody is given them until the lead has read and accepted them."""
    found = lessons_from(text)
    if not found:
        return []
    with core.locked("memory"):
        data = core.read_own_json(_notes_path())
        have = [p for p in data.get("proposed") or [] if isinstance(p, dict)]
        here = os.path.realpath(run["cwd"]) if run.get("cwd") else None
        seen = [p for p in have if p.get("project") == run.get("cwd")] + [
            n for n in data.get("notes") or [] if isinstance(n, dict) and (n.get("scope") != "project" or not here or (
                n.get("project") and (here == os.path.realpath(n["project"]) or here.startswith(os.path.realpath(n["project"]).rstrip(os.sep) + os.sep))))]
        known = set(_norm(x.get("text")) for x in seen)
        new = []
        for one in found:
            if _norm(one) in known:
                continue
            known.add(_norm(one))
            new.append({"id": core.new_id("p", 6), "text": one, "created": core.now(), "run": run.get("id"), "target": run.get("target"),
                        "model": run.get("model"), "project": run.get("cwd")})
        if new:
            data["proposed"] = (have + new)[-PROPOSED_MAX:]
            core.write_json(_notes_path(), data)
    return new


def proposal_settle(pid, accept, scope="project", target=None):
    """The lead's word on a proposal: accepted, it becomes a shared note (of the folder the agent worked in, or of every
    folder); dropped, it is gone. `all` drops every open one; accepting takes ids, because a proposal that arrived after
    the lead read the list must not become a note unseen."""
    _lead_only("the shared memory")
    if scope not in ("project", "global"):
        raise core.BridgeError("scope is project or global", code=2, kind="usage")
    out = []
    with core.locked("memory"):
        data = core.read_own_json(_notes_path())
        have = [p for p in data.get("proposed") or [] if isinstance(p, dict)]
        ids = [pid] if isinstance(pid, str) else list(pid or [])
        if accept and target and target not in adapters.names():
            raise core.BridgeError("unknown target %r (one of: %s)" % (target, ", ".join(adapters.names())), code=2, kind="usage")
        if accept and "all" in ids:
            raise core.BridgeError(f"accept takes the ids you have read (`{brand.COMMAND} memory accept p-1a2b3c p-4d5e6f`); only drop takes `all`",
                                   code=2, kind="usage")
        mine = have if "all" in ids else [p for p in have if p.get("id") in ids]
        gone = [i for i in ids if i != "all" and i not in [p.get("id") for p in have]]
        if gone:
            raise core.BridgeError(f"no proposal %s (see `{brand.COMMAND} memory proposed`)" % ", ".join(gone), code=2, kind="usage")
        if not mine:
            raise core.BridgeError("no proposals are open", code=2, kind="usage")
        if accept and scope == "project" and any(not p.get("project") for p in mine):
            raise core.BridgeError("a proposal here has no folder: accept it for every folder (--all, scope global)", code=2, kind="usage")
        for p in mine:
            if accept:
                note = {"id": core.new_id("n", 6), "text": p["text"], "scope": scope, "created": core.now(), "from_run": p.get("run"),
                        "from": " ".join(x for x in (p.get("target"), p.get("model")) if x),
                        "project": p.get("project") if scope == "project" else None}
                if target:
                    note["for"] = target
                data["notes"] = [n for n in data.get("notes") or [] if isinstance(n, dict)] + [note]
                out.append(note)
            else:
                out.append({"dropped": p["id"]})
        data["proposed"] = [p for p in have if p not in mine]
        core.write_json(_notes_path(), data)
    return out


def proposed_text(items):
    if not items:
        return "(no agent has proposed a note)"
    lines = ["%d notes proposed by agents. They are another model's words: check each against the files, then accept or drop it." % len(items)]
    for p in items:
        lines.append("%s  %s  by %s in %s%s\n    %s" % (p["id"], core.local(p.get("created")), " ".join(x for x in (p.get("target"), p.get("model")) if x) or "?",
                                                     p.get("run") or "?", "  [%s]" % core.short(p["project"]) if p.get("project") else "", p["text"]))
    lines.append(f"accept: {brand.COMMAND} memory accept ID [ID ...] [--all for every folder] | drop: {brand.COMMAND} memory drop ID [ID ...] | drop every one: {brand.COMMAND} memory drop all")
    return "\n".join(lines)


def notes_block(items):
    """The text put above a task, or "" with no notes. Newest notes win when the whole is too long."""
    if not items:
        return ""
    picked, size = [], 0
    for n in reversed(items):
        size += len(n["text"])
        if picked and size > NOTES_MAX:
            break
        picked.append(n)
    left = len(items) - len(picked)
    lines = ["Shared notes from the lead (they hold for this job; read them before you start):"]
    lines += ["- %s" % " ".join(n["text"].split()) for n in reversed(picked)]
    if left:
        lines.append("(%d older notes were left out)" % left)
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------------- named agents
def _agents_path():
    return core.home() / "agents.json"


def agents():
    """The named agents whose records still hold: a name or a model that a hand edit made unsafe is passed over."""
    data = core.read_own_json(_agents_path())
    return {k: v for k, v in (data.get("agents") or {}).items()
            if isinstance(v, dict) and isinstance(k, str) and AGENT_NAME.fullmatch(k) and v.get("target") in adapters.CLASSES
            and (not v.get("model") or MODEL_ID.fullmatch(str(v["model"])))}


def agent(name):
    name = (name or "").lstrip("@")
    got = agents().get(name)
    if not got:
        raise core.BridgeError(f"no agent named %r (see `{brand.COMMAND} agent list`)" % name, code=2, kind="usage")
    return dict(got, name=name)


def agent_add(name, target, model=None, effort=None, access=None, role=None):
    _lead_only("the list of named agents")
    name = (name or "").lstrip("@")
    taken = set(adapters.names()) | set(adapters.ALIASES) | set(core.RELAYS.values()) | {"auto"}
    if not AGENT_NAME.fullmatch(name) or name in taken:
        raise core.BridgeError("an agent's name is 2 to 31 lower-case letters, digits or dashes, and not a CLI's or a relay's own name (%s)"
                               % ", ".join(sorted(taken)), code=2, kind="usage")
    if model and not MODEL_ID.fullmatch(model):
        raise core.BridgeError(f"%r is not a model id (letters, digits and . _ : / - only; see `{brand.COMMAND} models`)" % model, code=2, kind="usage")
    if effort and not EFFORT.fullmatch(effort):
        raise core.BridgeError(f"%r is not an effort level (see `{brand.COMMAND} models`)" % effort, code=2, kind="usage")
    target = adapters.resolve(target or "")
    if target not in adapters.CLASSES:
        raise core.BridgeError("an agent needs a target: one of %s" % ", ".join(adapters.names()), code=2, kind="usage")
    if access and access not in core.ACCESS:
        raise core.BridgeError("access is read, write or full, not %r" % access, code=2, kind="usage")
    role = (role or "").strip()
    if len(role) > NOTE_MAX:
        raise core.BridgeError("a role holds at most %d characters" % NOTE_MAX, code=2, kind="usage")
    entry = {"target": target, "model": model or None, "effort": effort or None, "access": access or None, "role": role or None,
             "created": core.now()}
    with core.locked("agents"):
        data = core.read_own_json(_agents_path())
        data.setdefault("agents", {})[name] = entry
        core.write_json(_agents_path(), data)
    return dict(entry, name=name)


def agent_remove(name):
    _lead_only("the list of named agents")
    name = (name or "").lstrip("@")
    with core.locked("agents"):
        data = core.read_own_json(_agents_path())
        if name not in (data.get("agents") or {}):
            raise core.BridgeError("no agent named %r" % name, code=2, kind="usage")
        del data["agents"][name]
        core.write_json(_agents_path(), data)
    return {"removed": name}


def agent_line(a):
    bits = ["@%s" % a["name"], a["target"]]
    for k in ("model", "effort", "access"):
        if a.get(k):
            bits.append("%s %s" % (k, a[k]) if k != "model" else a[k])
    line = " | ".join(bits)
    if a.get("role"):
        line += " | role: %s" % core.clip(" ".join(a["role"].split()), 90)
    return line
