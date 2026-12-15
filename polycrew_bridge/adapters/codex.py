"""Codex CLI (`codex exec --json`). Events thread.started, turn.started, item.completed,
turn.completed, turn.failed and error; the last message also lands in the -o file. A follow-up turn is
`codex exec resume THREAD -`, which has no -s or -C flag, so the sandbox goes in as -c sandbox_mode and the working
folder is the process's own. Models come from `codex debug models`; the usage limits and the plan from the app-server's
`account/rateLimits/read` (never the e-mail address). The user's own config.toml stays loaded so the user's MCP servers,
plugins and skills work as in their own Codex; only the sandbox, model and effort are set per run."""
import json
import os
import select
import subprocess
import tempfile
import shutil
import time

from .. import brand
from .. import core
from .base import Adapter, ev

SANDBOX = {"read": "read-only", "write": "workspace-write", "full": "danger-full-access"}
PICTURES = (".png", ".jpg", ".jpeg", ".webp")


LEAN = ["-c", "features.memories=false", "-c", "memories.generate_memories=false", "-c", "memories.use_memories=false",
        "-c", "features.chronicle=false", "-c", "features.apps=false", "-c", "features.browser_use=false",
        "-c", "features.computer_use=false", "-c", "features.in_app_browser=false"]


class Codex(Adapter):
    reads_anywhere = True
    name = "codex"
    title = "Codex CLI (OpenAI)"
    bin_names = ("codex",)
    efforts = ("low", "medium", "high", "xhigh", "max", "ultra")
    prompt_by = "stdin"
    grant_help = "network (its write sandbox has none by default)"

    def check_grant(self, grant):
        if grant != "network":
            raise core.BridgeError("%r is not something codex is granted: %s" % (grant, self.grant_help), code=2, kind="usage")


    def auth(self):
        code, _out, _err = core.run_quiet([self.binary(), "login", "status"], timeout=20)   # the text can name the account
        return ("unknown", None) if code is None else (("ok", None) if code == 0 else ("no", "run `codex login`"))

    def models(self):
        b = self.binary()
        items, default = [], None
        code, out, _err = core.run_quiet([b, "debug", "models"], timeout=40) if b else (None, "", "")
        try:
            data = json.loads(out) if code == 0 else {}
        except ValueError:
            data = {}
        for m in data.get("models") or []:
            if not m.get("slug"):
                continue
            items.append({"id": m["slug"], "name": m.get("display_name"), "hidden": m.get("visibility") != "list",
                          "efforts": [e.get("effort") for e in m.get("supported_reasoning_levels") or [] if e.get("effort")],
                          "default_effort": m.get("default_reasoning_level"), "context": m.get("context_window"),
                          "inputs": m.get("input_modalities") or None, "search": m.get("supports_search_tool"),
                          "note": core.clip(m.get("description") or "", 90) or None})
        cfg_model = self._config_model()
        if cfg_model:
            default = cfg_model
        elif items:
            default = items[0]["id"]
        return {"items": items, "default": default, "source": "codex debug models" if items else "none", "features": self._features(b)}

    @staticmethod
    def _features(binary):
        """The switches of `codex features list` a lead plans with: {name: {"stage", "on"}}."""
        want = ("image_generation", "memories", "multi_agent_v2", "in_app_voice")
        code, out, _err = core.run_quiet([binary, "features", "list"], timeout=20) if binary else (None, "", "")
        got = {}
        for line in (out or "").splitlines() if code == 0 else []:
            parts = line.split()
            if len(parts) >= 3 and parts[0] in want:
                got[parts[0]] = {"stage": " ".join(parts[1:-1]), "on": parts[-1] == "true"}
        return got

    def _config_model(self):
        """The top-level model = "..." line of ~/.codex/config.toml; nothing else of the file is read."""
        import os
        import re
        p = os.path.join(os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex"), "config.toml")
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line.strip().startswith("["):
                        break
                    m = re.match(r'^\s*model\s*=\s*"([^"]+)"', line)
                    if m:
                        return m.group(1)
        except OSError:
            pass
        return None

    def limits(self):
        b = self.binary()
        if not b:
            return {"state": "unknown", "windows": [], "source": "none"}
        got = self._app_server(b, [("account/rateLimits/read", None), ("account/read", {})])
        rl = ((got.get("account/rateLimits/read") or {}).get("rateLimits")) or {}
        acc = ((got.get("account/read") or {}).get("account")) or {}
        if not rl:
            return {"state": "unknown", "windows": [], "source": "codex app-server", "note": "no rate limit reading came back"}
        windows, until = [], None
        for key in ("primary", "secondary"):
            w = rl.get(key)
            if not isinstance(w, dict):
                continue
            mins = w.get("windowDurationMins") or 0
            used = w.get("usedPercent")
            name = "week" if mins >= 10000 else ("5h" if 290 <= mins <= 310 else "%dm" % mins)
            windows.append({"name": name, "used": used, "left": None if used is None else max(0, 100 - used), "resets_at": w.get("resetsAt")})
            if used is not None and used >= 100 and w.get("resetsAt"):
                until = max(until or 0, w["resetsAt"])
        hit = bool(rl.get("rateLimitReachedType")) or any(w["left"] == 0 for w in windows)
        credits = rl.get("credits") or {}
        out = {"state": "limited" if hit else "ok", "windows": windows, "plan": rl.get("planType") or acc.get("planType"),
               "until": until if hit else None, "source": "codex app-server account/rateLimits/read",
               "account": core.fingerprint(acc.get("email") or acc.get("accountId") or acc.get("id"))}
        if hit and (credits.get("hasCredits") or credits.get("unlimited")):
            # Paid credits would carry a run past the limit. Spending money is the user's call, so the target stays
            # limited and only a run that is forced goes through.
            out["note"] = "the plan's limit is spent and the account has paid credits: a forced run would spend them"
        return out

    @staticmethod
    def _app_server(binary, calls, timeout=25):
        """Answers of a few read-only requests to `codex app-server` on stdio, by method name."""
        try:
            # bufsize=0: select() below must see every line; a buffered reader could hold a reply back unseen
            p = subprocess.Popen([binary, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 env=core.child_env(), bufsize=0)
        except OSError:
            return {}
        out = {}

        def send(obj):
            p.stdin.write((json.dumps(obj) + "\n").encode("utf-8"))
            p.stdin.flush()

        def read(want, limit):
            end = core.now() + limit
            while core.now() < end:
                r, _w, _x = select.select([p.stdout], [], [], 0.25)
                if not r:
                    if p.poll() is not None:
                        return None
                    continue
                line = p.stdout.readline()
                if not line:
                    return None
                try:
                    o = json.loads(line.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if isinstance(o, dict) and o.get("id") == want:
                    return o
            return None

        try:
            send({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": brand.PLUGIN, "title": brand.NAME, "version": core.VERSION}}})
            if read(1, timeout) is None:
                return {}
            send({"method": "initialized"})
            for i, (method, params) in enumerate(calls, start=2):
                msg = {"id": i, "method": method}
                if params is not None:
                    msg["params"] = params
                send(msg)
                ans = read(i, timeout)
                if ans and isinstance(ans.get("result"), dict):
                    out[method] = ans["result"]
        except (OSError, ValueError):
            return out                                    # the server went away mid-talk: what was answered so far stands
        finally:
            try:
                p.terminate()
                p.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                p.kill()
                p.wait()
        return out

    def capabilities(self):
        return {"inputs": {"image": "yes, attached with --image (labelled frame "
                                    f"sheets are read exactly); each model's own list is in `{brand.COMMAND} models codex`",
                           "video": "no: neither the picture nor the sound of a video reaches the model through this CLI (the file given "
                                    f"with -i). It reads a video's frames as pictures: `{brand.COMMAND} eye FILE Q --by codex`",
                           "audio": "no through this CLI. The same model hears audio through an "
                                    f"API gateway: `{brand.COMMAND} eye FILE Q --by codex` once `gateway.url` is set"},
                "makes": {"image": "yes, with its built-in image generation tool (OpenAI's image model; which one is not selectable "
                                   "through this CLI) when the feature is on (see features below). Give the run write access and "
                                   "--expect NAME.png: the picture is saved in Codex's own folder, and the bridge brings it into the "
                                   f"run's folder (`{brand.COMMAND} image` does all of it)"},
                "sessions": "resume by thread id", "access": {"read": "sandbox read-only", "write": "sandbox workspace-write (no network)",
                                                              "full": "danger-full-access"},
                "effort": list(self.efforts), "images": True, "schema": True, "add_dirs": True,
                "tools": "its own shell, patch, web search, MCP servers, plugins and skills from ~/.codex",
                "notes": [f"a model's own effort list is in `{brand.COMMAND} models codex`", "in write access the sandbox blocks the network",
                          f"a video or an audio file: `{brand.COMMAND} eye` (frames as pictures; sound through the gateway where one is set)"]}

    def build(self, run, run_dir):
        b = self.binary()
        sb = SANDBOX[run["access"]]
        last = str(self._last_message(run_dir, run.get("attempt")))
        if run.get("native_session"):
            argv = [b, "exec", "resume", run["native_session"], "--json", "--skip-git-repo-check", "-c", 'sandbox_mode="%s"' % sb, "-o", last]
        else:
            argv = [b, "exec", "--json", "--skip-git-repo-check", "-s", sb, "-C", run["cwd"], "-o", last]
            if run.get("lean"):
                # A script's question (`polycrew ask`): no memories read or written, no apps, no browser. That also cuts
                # the start-up time, and a judge's session stays out of the user's Codex memory.
                argv += ["--ephemeral"] + LEAN
            for d in run.get("add_dirs") or []:
                argv += ["--add-dir", d]
        # Nobody sits at a headless run to answer an approval prompt, and `codex exec` rejects each one. The sandbox is
        # the guard here: with "never" a command the sandbox blocks fails back to the model instead of asking.
        argv += ["-c", 'approval_policy="never"']
        env = {}
        if sb == "workspace-write":
            # The write sandbox leaves /tmp and $TMPDIR open, and that is where a lead session keeps
            # its own scratch files. They are shut here, and the run gets a temp folder of its own instead.
            tmp = str(run_dir / "tmp")
            os.makedirs(tmp, exist_ok=True)
            argv += ["-c", "sandbox_workspace_write.exclude_slash_tmp=true", "-c", "sandbox_workspace_write.exclude_tmpdir_env_var=true",
                     "-c", "sandbox_workspace_write.writable_roots=%s" % json.dumps([tmp] + [d for d in run.get("add_dirs") or []])]
            env["TMPDIR"] = tmp
        if "network" in (run.get("grants") or []) and sb == "workspace-write":
            argv += ["-c", "sandbox_workspace_write.network_access=true"]      # the lead gave this session the network
        if run.get("model"):
            argv += ["-m", run["model"]]
        if run.get("effort"):
            argv += ["-c", 'model_reasoning_effort="%s"' % run["effort"]]
        if run.get("schema"):
            argv += ["--output-schema", run["schema"]]
        for img in run.get("images") or []:
            argv += ["-i", img]
        argv += list(self.cfg.get("extra_args") or [])
        argv.append("-")
        if run.get("lean"):
            env.setdefault("TZ", "UTC")                            # the user's place and clock stay out of a verdict
        return {"argv": argv, "stdin": run["prompt"], "env": env}

    def feed(self, line, st):
        o = self.parse(line)
        if not o:
            return []
        t = o.get("type")
        if t == "thread.started":
            st["session"] = o.get("thread_id")
            return [ev("session", id=st["session"])]
        if t in ("item.completed", "item.started", "item.updated"):
            item = o.get("item") or {}
            it = item.get("type")
            if t != "item.completed":
                if t == "item.started" and it == "command_execution":
                    return [ev("tool", name="shell", detail=core.clip(item.get("command") or "", 300))]
                return []
            if it == "agent_message":
                st["chunks"] = [item.get("text") or ""]          # the last agent message is the answer
                return [ev("text", text=core.clip(item.get("text") or "", 2000))]
            if it == "reasoning":
                return [ev("thinking", text=core.clip(item.get("text") or "", 400))]
            if it == "command_execution":
                st["tools"] += 1
                return [ev("tool_result", name="shell", detail=core.clip(item.get("command") or "", 300), exit=item.get("exit_code"),
                           output=core.clip(item.get("aggregated_output") or "", 500))]
            if it == "file_change":
                st["tools"] += 1
                paths = [c.get("path") for c in item.get("changes") or [] if isinstance(c, dict)]
                return [ev("tool_result", name="edit", detail=", ".join(p for p in paths if p)[:400])]
            if it in ("mcp_tool_call", "web_search", "todo_list", "collab_tool_call"):
                st["tools"] += 1
                return [ev("tool_result", name=it, detail=core.clip(str(item.get("tool") or item.get("query") or ""), 200))]
            if it == "error":
                return [ev("info", text=core.clip(item.get("message") or "", 300))]     # a warning item, not a failed turn
            return []
        if t == "turn.completed":
            u = o.get("usage") or {}
            st["usage"] = {"input": u.get("input_tokens"), "cached": u.get("cached_input_tokens"), "output": u.get("output_tokens"),
                           "thinking": u.get("reasoning_output_tokens")}
            st["status"] = "done"
            st["final"] = True
            return [ev("usage", **{k: v for k, v in st["usage"].items() if v is not None})]
        if t == "turn.failed":
            st["final"] = True
            return [self.fail(st, ((o.get("error") or {}).get("message")) or "the turn failed")]
        if t == "error":
            return [self.fail(st, o.get("message") or "error")]
        return []

    @staticmethod
    def _last_message(run_dir, attempt):
        return run_dir / ("last-message-%d.md" % attempt if attempt and attempt > 1 else "last-message.md")

    def collect(self, run, session, started):
        """Codex's image tool saves a picture in `$CODEX_HOME/generated_images/<thread id>/` (the folder may be a link to
        another disk), outside the run's folder. Each file the run expects (`--expect NAME.png`) that is still missing is
        filled with the newest pictures of that thread made after the run began, oldest first, never over an existing file."""
        if run.get("access") == "read" or not session:
            return []
        base = self.cfg.get("generated_dir") or os.path.join(os.environ.get("CODEX_HOME") or "~/.codex", "generated_images")
        src = os.path.realpath(os.path.join(os.path.expanduser(str(base)), os.path.basename(str(session))))
        want = []
        for dest in run.get("expect") or []:
            if dest == os.path.basename(dest) and not dest.startswith(".") and os.path.splitext(dest)[1].lower() in PICTURES \
                    and dest not in want and not os.path.lexists(os.path.join(run["cwd"], dest)):
                want.append(dest)
        if not want:
            return []
        try:
            names = os.listdir(src)
        except OSError:
            return []
        pics = []
        for name in names:
            p = os.path.join(src, name)
            try:
                if os.path.splitext(name)[1].lower() not in PICTURES or os.path.islink(p) or not os.path.isfile(p) \
                        or os.path.getmtime(p) < started - 2:
                    continue
                pics.append((os.path.getmtime(p), name))
            except OSError:
                continue
        pics.sort()
        got = []
        for dest, (_t, name) in zip(want, pics[-len(want):]):
            p = os.path.join(src, name)
            same = {".jpg": ".jpeg"}
            ext_a, ext_b = os.path.splitext(dest)[1].lower(), os.path.splitext(name)[1].lower()
            if same.get(ext_a, ext_a) != same.get(ext_b, ext_b):
                continue                                           # a PNG is never given a .jpg name: the check then says what is missing
            target = os.path.join(run["cwd"], dest)
            with tempfile.NamedTemporaryFile(dir=run["cwd"], prefix=".picture-") as tmp:   # a whole file or none, and no replacement
                with open(p, "rb") as picture:
                    shutil.copyfileobj(picture, tmp)
                tmp.flush()
                try:
                    os.link(tmp.name, target)
                except FileExistsError:
                    continue
            got.append(dest)
        return got

    def finish(self, st, code, run_dir):
        try:
            text = self._last_message(run_dir, st.get("attempt")).read_text(encoding="utf-8").strip()
        except OSError:
            text = ""
        if text and st["status"] != "limited":
            st["text"] = text
        if code != 0 and st["status"] == "done":
            st["status"] = None
        Adapter.finish(self, st, code, run_dir)
