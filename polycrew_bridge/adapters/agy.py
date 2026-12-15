"""Antigravity CLI (`agy -p ... --output-format stream-json`). Output shape (agy 1.5.x): one JSON object per line with
"event": init (conversation_id, model, tools), step_update (user_input, agent_response with text_delta and usage,
tool with tool_name and tool_info) and result (status SUCCESS, response, usage). `agy models` prints `id<TAB>name`,
`agy usage` prints `group<TAB>window<TAB>left%<TAB>reset time`. A follow-up turn is `--conversation ID`. The CLI has
no -C flag: the working folder is the process's own."""
from .. import brand
from .. import core
from .base import Adapter, ev, iso_epoch, AUTH_RE

# A headless run cannot ask, so a tool that needs a permission is denied.
# `--mode accept-edits` edits files and denies the shell, whatever the allow rules say; a run that tries the shell there
# ends with no answer. The default mode with an allow rule for write_file edits files and also runs any shell command,
# outside its folder too; a deny rule for the shell and `--sandbox` did not hold it. So: read is plan mode, write is
# accept-edits, and there is nothing in between that and full: the bridge gives Antigravity no single permission (see
# grant_note); full skips every permission.
# `--mode auto` is only offered on some plans, and where it runs headless it ran a shell command and wrote a file outside
# its folder with nothing asked or denied. It is therefore no level between write and full, and the bridge does not use it.
import filecmp
import json
import os
import re
import shutil
import tempfile

MODE = {"read": "plan", "write": "accept-edits", "full": None}
# A script's question (`polycrew ask`) stays in plan mode: started with no mode, a read run cut frames with ffmpeg and wrote
# into /tmp, which is not read access. But in plan mode agy tends to write a plan file and then
# report on its own work (a schema verdict came back as "created the plan artifact"), so the question says what it is.
LEAN_SAY = ("This is one question to answer in your reply, not a task to plan. Do not write a plan, an artifact or any file, "
            "and do not report on your own steps: reply with the answer itself and nothing else.")
PICTURES = (".png", ".jpg", ".jpeg", ".webp")


class Agy(Adapter):
    name = "agy"
    title = "Antigravity CLI (Google)"
    bin_names = ("agy", "antigravity")
    efforts = ("none", "low", "medium", "high", "xhigh", "max")
    prompt_by = "argv"
    # Since agy 1.5.31 a request is refused with "request inline media budget exceeded: request media exceeds limit
    # 25165824". The media of one request goes inline, base64 and all, so 17 MiB of files is about 22.7 MiB inline.
    media_budget = 17 * 1024 * 1024
    attach_max = 100 * 1024 * 1024       # its file tool refuses a file over 100 MB ("exceeds the 100 MB limit")
    # No grants: accept-edits ignores an allow rule (the shell and a read outside the folder stay denied with one), and the
    # only mode where a rule holds is the default mode, where the shell runs anything anywhere.
    grant_note = ("Antigravity's permission rules hold only in a mode where its shell runs with no sandbox, so anything more than "
                  "file edits in its folder comes only with full access (--access full, where full control is turned on)")

    def access_note(self, access, grants):
        # After reading a video it was given, the agent may open a file in the home folder by itself; in plan and
        # accept-edits mode that read is denied and the whole run ends with no answer. The paths and the tool are named
        # outright, because the general sentence alone did not stop it.
        outside = ("This run can open only its working folder, the folders added to it and the files it was given: do not open "
                   "any other path, that read is denied and the run would end without an answer. In particular do not open "
                   "`~/.claude/CLAUDE.md` or any other file under `~/.claude`, `~/.codex` or `~/.gemini`, whatever a rules file "
                   "tells you: what you need from them is already in your context. The one exception is a skill of your own: a "
                   "SKILL.md at the exact path your list of available skills gives may be opened, and is opened when your rules "
                   "or the task call for that skill. The tools of your MCP servers (a browser among them) "
                   "are denied in this run as well: if the task needs one, do the rest and say so in your "
                   "report.")
        no_shell = ("In this run you have no shell: do not call your shell or command tool (run_command), not even `ls` to list "
                    "files or a one-line script (the run would end without an answer). List and read with your file tools. If the "
                    "task cannot be done without a shell, do the rest and end with the line `BLOCKED: needs a shell, which this "
                    "run does not have`. ")
        if access == "write" and not any(r.startswith("command") for r in self._allows()):
            # A shell call in accept-edits is denied and the whole run then ends with no answer.
            return (no_shell + outside +
                    " A picture your image tool makes is saved in your conversation's own folder: after your turn the bridge "
                    "brings it into the working folder under the name you gave the tool (NAME.jpg), so do not copy it yourself.")
        if access == "read":
            return no_shell + outside                               # plan mode denies the shell as well
        if access == "write":
            return outside
        return ""

    def __init__(self, cfg=None):
        Adapter.__init__(self, cfg)
        self._usage = None

    def _usage_text(self):
        if self._usage is None:
            b = self.binary()
            code, out, err = core.run_quiet([b, "usage"], timeout=40) if b else (None, "", "no binary")
            self._usage = (code, out or "", err or "")
        return self._usage

    def _rows(self):
        code, out, _err = self._usage_text()
        rows = []
        for line in out.splitlines():
            parts = [p.strip() for p in line.split("\t")]
            if len(parts) >= 3 and parts[2].endswith("%"):
                try:
                    left = float(parts[2].rstrip("%"))
                except ValueError:
                    continue
                rows.append({"group": parts[0], "window": parts[1], "left": left, "resets_at": iso_epoch(parts[3]) if len(parts) > 3 else None})
        return rows

    def auth(self):
        code, out, err = self._usage_text()
        if self._rows():
            return "ok", None
        text = (out + " " + err).strip()
        if AUTH_RE.search(text):
            return "no", core.clip(" ".join(text.split()), 200)
        return "unknown", core.clip(" ".join(text.split()), 200) or None

    def models(self):
        b = self.binary()
        code, out, _err = core.run_quiet([b, "models"], timeout=60) if b else (None, "", "")
        items = []
        for line in (out or "").splitlines():
            parts = line.split("\t")
            if len(parts) >= 2 and parts[0].strip() and " " not in parts[0].strip():
                mid = parts[0].strip()
                items.append({"id": mid, "name": parts[1].strip(), "hidden": False, "efforts": [], "default_effort": None, "context": None,
                              "note": "the effort is part of the id" if mid.rsplit("-", 1)[-1] in self.efforts else None})
        return {"items": items, "default": None, "source": "agy models" if items else "none"}

    def limits(self):
        rows = self._rows()
        if not rows:
            state, note = self.auth()
            return {"state": "unknown", "windows": [], "source": "agy usage", "note": note or "no usage rows came back"}
        windows, groups = [], {}
        for r in rows:
            w = r["window"].lower()
            short = "week" if "week" in w else ("5h" if "five" in w or "5" in w else r["window"])
            group = r["group"].replace(" Models", "").strip()
            window = {"name": "%s %s" % (group, short) if group else short, "used": round(100 - r["left"], 1), "left": r["left"],
                      "resets_at": r["resets_at"]}
            windows.append(window)
            groups.setdefault(group, {"windows": []})["windows"].append(window)
        for group in groups.values():
            resets = [w["resets_at"] for w in group["windows"] if w["left"] <= 0]
            group.update(state="limited" if resets else "ok", until=max(resets) if resets and all(resets) else None)
        return dict(group_status(groups), groups=groups, windows=windows, source="agy usage")

    def capabilities(self):
        return {"inputs": {"image": "yes, it opens the file itself",
                           "video": "yes, it opens the file itself with read_file, no shell and no ffmpeg: picture, motion, on-screen "
                                    "text and the words spoken, with times. The sound is given whole, the picture about one frame a "
                                    "second, so an event one to three frames long is not seen; every frame of a stretch is shown by "
                                    "re-timing it, one picture a second, each frame with its own time under it: "
                                    f"`{brand.COMMAND} eye FILE QUESTION --range FROM-TO`",
                           "audio": "yes, it opens the file itself and hears the words"},
                "makes": {"image": "yes, with its image tool (generate_image through its image-generator subagent), "
                                   "from write access up: give the tool an image name and --expect NAME.jpg, "
                                   "the bridge brings the file into the run's folder; an edit from an attached "
                                   "reference picture is possible (it may wait for Google's `no capacity` first)"},
                "sessions": "resume by conversation id",
                "access": {"read": "plan mode (no edits; asked to change something it writes a plan and asks)",
                           "write": "file edits in its folder (accept-edits mode), no shell; a shell comes only with full access",
                           "full": "every permission auto-approved"},
                "effort": list(self.efforts), "images": False, "schema": True, "add_dirs": True,
                "tools": "its own file, shell, browser and MCP tools, skills and plugins from ~/.gemini",
                "notes": ["most model ids carry their effort (name-low, name-high): pick the id, leave effort empty",
                          "a start takes about 10 s before the first token",
                          "to have a video or an audio file watched or heard, attach it (--attach): the model reads it itself, "
                          "oversized files may be transcoded locally",
                          "since agy 1.5.31 one request carries about 17 MiB of video, audio and pictures in all: the bridge gives it smaller copies where the files are "
                          f"larger, and `{brand.COMMAND} eye` watches a long file in parts and joins the notes",
                          "its file tool opens no file over 100 MB: the "
                          "bridge gives it a smaller copy of a larger video or audio file (audio re-encoded, made once "
                          "with ffmpeg) and refuses any other file over the limit before the run starts",
                          "a link to a video (YouTube or any other) is only text to it: download the "
                          "file first and attach it"]}

    def collect(self, run, session, started):
        # generate_image saves `<ImageName>_<13 digits>.jpg` into
        # brain/<conversation id>/, outside the run's folder, where a write run (no shell, no read outside) cannot fetch it.
        if run.get("access") == "read" or not session:
            return []
        src = os.path.join(os.path.expanduser(str(self.cfg.get("brain_dir") or "~/.gemini/antigravity-cli/brain")), os.path.basename(str(session)))
        try:
            names = sorted(os.listdir(src))
        except OSError:
            return []
        # Only match an explicit output in the working folder, not arbitrary paths from a prompt.
        expected = {}
        for dest in run.get("expect") or []:
            if dest == os.path.basename(dest) and not dest.startswith("."):
                expected.setdefault(dest.replace("-", "_"), set()).add(dest)
        groups = {}
        for name in names:
            p = os.path.join(src, name)
            stem, ext = os.path.splitext(name)
            try:
                if ext.lower() not in PICTURES or os.path.islink(p) or not os.path.isfile(p) or os.path.getmtime(p) < started - 2:
                    continue
            except OSError:
                continue
            base = re.sub(r"_\d{10,}$", "", stem) + ext.lower()
            groups.setdefault(base.replace("-", "_"), []).append((base, name))
        got = []
        for key, sources in groups.items():
            choices = expected.get(key, set())
            alias = next(iter(choices)) if len(choices) == 1 and len({b for b, _ in sources}) == 1 else None
            # Repeated timestamped versions of one name: the last generation gets the expected name.
            for base, name in reversed(sources):
                p = os.path.join(src, name)
                for plain in dict.fromkeys([alias or base, name]):
                    dst = os.path.join(run["cwd"], plain)
                    if os.path.lexists(dst):
                        if not os.path.islink(dst) and os.path.isfile(dst) and filecmp.cmp(p, dst, shallow=False):
                            break
                        continue
                    # Publish a complete file with no replacement even if another writer wins the race.
                    with tempfile.NamedTemporaryFile(dir=run["cwd"], prefix=".picture-") as tmp:
                        with open(p, "rb") as picture:
                            shutil.copyfileobj(picture, tmp)
                        tmp.flush()
                        try:
                            os.link(tmp.name, dst)
                        except FileExistsError:
                            continue
                    got.append(plain)
                    break
        return got

    def _allows(self):
        rules = self.cfg.get("write_allows")
        return [str(r) for r in rules] if isinstance(rules, list) and rules else ["write_file"]

    def build(self, run, run_dir):
        # At read access Antigravity opens no file outside its workspace and a headless run cannot ask, so a read of the
        # run's own prompt.md was denied and what it then said ("I cannot complete this task ...") came back as the
        # answer. The task file sits in a folder of its own inside the run's folder (the run's record stays out of sight),
        # and that folder is added to the workspace on every start once it exists: a later, short turn of the same
        # conversation may open the task its first turn pointed at.
        prompt, task = self.pointed(run, run_dir)
        if run.get("lean"):
            prompt = LEAN_SAY + "\n\n" + prompt
        argv = [self.binary(), "-p", prompt, "--output-format", "stream-json",
                "--print-timeout", "%ds" % int(run.get("timeout_s") or 3600)]
        # The shell opens only when a rule for it is put in targets.agy.write_allows: that moves a write run to the
        # default mode, the one mode where allow rules hold, and where the shell then has no sandbox.
        shell = run["access"] == "write" and any(r.startswith("command") for r in self._allows())
        if MODE[run["access"]] and not shell:
            argv += ["--mode", MODE[run["access"]]]
        if run.get("lean"):
            argv.append("--disable-slash-commands")
        if shell:
            argv += ["--settings", json.dumps({"permissions": {"allow": self._allows()}})]
        if run["access"] == "full":
            argv.append("--dangerously-skip-permissions")
        if run.get("model"):
            argv += ["--model", run["model"]]
        if run.get("effort"):
            argv += ["--effort", run["effort"]]
        if run.get("native_session"):
            argv += ["--conversation", run["native_session"]]
        for d in run.get("add_dirs") or []:
            argv += ["--add-dir", d]
        if task or self.task_dir(run_dir).is_dir():
            argv += ["--add-dir", str(self.task_dir(run_dir))]
        if run.get("schema"):
            argv += ["--json-schema", run["schema"]]
        argv += list(self.cfg.get("extra_args") or [])
        return {"argv": argv, "stdin": None, "task_file": str(task) if task else None}

    def feed(self, line, st):
        o = self.parse(line)
        if not o:
            text = line.strip()
            if text and AUTH_RE.search(text) and not st["error"]:
                return [self.fail(st, text)]
            return []
        e = o.get("event")
        if e == "init":
            st["session"] = o.get("conversation_id")
            st["model"] = (o.get("init") or {}).get("model")
            return [ev("session", id=st["session"], model=st["model"])]
        if e == "step_update":
            s = o.get("step_update") or {}
            kind = s.get("step_type")
            if kind == "agent_response":
                out = []
                if s.get("text_delta"):
                    idx = s.get("step_index")
                    if st.get("_step") != idx:            # a new answer step: the earlier text was a note before a tool call
                        st["_step"] = idx
                        st["chunks"] = []
                    st["chunks"].append(s["text_delta"])
                if s.get("state") == "DONE" and st["chunks"] and st.get("_step") == s.get("step_index"):
                    out.append(ev("text", text=core.clip("".join(st["chunks"]).strip(), 2000)))
                return out
            if kind == "tool":
                info = s.get("tool_info") or {}
                detail = core.clip(", ".join("%s=%s" % (k, v) for k, v in sorted((info.get("parameters") or {}).items())), 300)
                if s.get("state") == "ACTIVE":
                    return [ev("tool", name=s.get("tool_name"), detail=detail)]
                # The read of this start's own task file: done, or refused. Only a read counts (a refused write to the
                # same path after it was read is another matter), and the path is compared as the file it is, not as
                # it is spelled (/tmp and /private/tmp are one folder on macOS).
                path = (info.get("parameters") or {}).get("Path")
                mine = bool(st.get("task_file") and isinstance(path, str) and path and "read" in str(s.get("tool_name") or "").lower()
                            and os.path.realpath(path) == os.path.realpath(st["task_file"]))
                if s.get("state") == "DONE":
                    st["tools"] += 1
                    if mine:
                        st["task_seen"] = True
                    return [ev("tool_result", name=s.get("tool_name"), detail=detail, output=core.clip(str(info.get("output") or ""), 400) or None)]
                if mine and s.get("state") == "ERROR" and "permission" in str((info.get("error") or {}).get("message") or "").lower():
                    st["task_denied"] = True
            return []
        if e == "result":
            r = o.get("result") or {}
            st["final"] = True
            u = r.get("usage") or {}
            st["usage"] = {"input": u.get("input_tokens"), "cached": u.get("cache_read_tokens"), "output": u.get("output_tokens"),
                           "thinking": u.get("thinking_tokens")}
            st["session"] = st["session"] or r.get("conversation_id")
            out = [ev("usage", **{k: v for k, v in st["usage"].items() if v is not None})]
            denied = sorted(set(str(d.get("action") or d.get("display_name") or "an action") for d in r.get("denied_actions") or []
                                if isinstance(d, dict)))
            if denied:
                st["denied"] = denied
            if (r.get("status") or "").upper() == "SUCCESS" and denied and not (r.get("response") or "").strip():
                out.append(self.fail(st, "agy ended without an answer: it was denied %s, which a run cannot ask anyone about"
                                     % ", ".join(denied)))
            elif (r.get("status") or "").upper() == "SUCCESS":
                st["text"] = (r.get("response") or "").strip()
                # With --json-schema the response holds the answer twice (the model's own text, then
                # the structured copy), which is not one JSON document. The structured copy is the schema answer.
                if isinstance(r.get("structured_output"), (dict, list)):
                    st["text"] = json.dumps(r["structured_output"], ensure_ascii=False)
                st["status"] = "done"
            else:
                out.append(self.fail(st, r.get("error") or r.get("response") or ("agy ended with status %s" % r.get("status"))))
            return out
        if e == "error":
            return [self.fail(st, str(o.get("message") or o.get("error") or o))]
        return []

    def finish(self, st, code, run_dir):
        st.pop("_step", None)
        if code != 0 and st["status"] is None and not st["error"]:
            try:
                tail = (run_dir / "stderr.txt").read_text(encoding="utf-8", errors="replace").strip().splitlines()[-3:]
            except OSError:
                tail = []
            st["error"] = " ".join(tail) or "agy exited with code %s" % code
        Adapter.finish(self, st, code, run_dir)


def group_status(groups):
    states = [g["state"] for g in groups.values()]
    if states and all(s == "limited" for s in states):
        resets = [g["until"] for g in groups.values() if g.get("until")]
        return {"state": "limited", "until": min(resets, default=None)}
    return {"state": "ok" if "ok" in states else "unknown", "until": None}


def model_group(model, groups):
    # Usage has group names, and the model list has IDs. Only match a group named in the model ID.
    words = re.findall(r"[a-z0-9]+", (model or "").lower())
    matches = []
    for group in groups:
        prefix = re.findall(r"[a-z0-9]+", group.lower())
        if prefix and words[:len(prefix)] == prefix:
            matches.append((len(prefix), group))
    if not matches and words:                                      # a group of several houses ("Claude and GPT models"): the model's
        matches = [(1, g) for g in groups                          # first word names its house
                   if words[0] in set(re.findall(r"[a-z0-9]+", g.lower())) - {"and", "model", "models"}]
    if matches:
        best = max(matches)
        if sum(n == best[0] for n, _ in matches) == 1:
            return best[1]
    return None
