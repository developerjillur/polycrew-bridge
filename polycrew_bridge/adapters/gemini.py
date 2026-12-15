"""Gemini CLI (`gemini -p ... -o stream-json`). Its run path is checked against a stand-in CLI and against the
signed-out answer (exit 41 and a JSON error "Please set an Auth method ..."). The stream reader below follows the CLI's documented events (init, message, tool_use, tool_result, error, result) and is
tolerant: unknown lines are kept as text. The model aliases are the CLI's own constants (auto, pro, flash, flash-lite).
The CLI has no usage command, so limits are known only from a run that hits one."""
import json
import os
import re
import uuid

from .. import core
from .base import Adapter, ev

APPROVAL = {"read": "plan", "write": "auto_edit", "full": "yolo"}
GONE_RE = re.compile(r"IneligibleTierError|no longer supported for Gemini Code Assist", re.I)
AUTH_ENV = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_GCA")


class Gemini(Adapter):
    name = "gemini"
    title = "Gemini CLI (Google)"
    bin_names = ("gemini",)
    off_note = ("Google's models come through the agy target; this one is turned off in the config (targets.gemini.enabled) and "
                "needs an API key or a Workspace account when it is on")
    efforts = ()
    prompt_by = "argv"

    def auth(self):
        if any(os.environ.get(k) for k in AUTH_ENV):
            return "ok", "an auth variable is set in the environment"
        settings = core.read_json(os.path.expanduser("~/.gemini/settings.json"), {}) or {}
        sec = (settings.get("security") or {}).get("auth") or {}
        if sec.get("selectedType") or settings.get("selectedAuthType"):
            return "ok", None
        return "no", "no auth method in ~/.gemini/settings.json: open `gemini` once and sign in"

    def models(self):
        items = [{"id": a, "name": n, "hidden": False, "efforts": [], "default_effort": None, "context": None, "note": None}
                 for a, n in (("auto", "the CLI picks pro or flash per request"), ("pro", "the current Pro model"),
                              ("flash", "the current Flash model"), ("flash-lite", "the current Flash-Lite model"))]
        return {"items": items, "default": "auto", "source": "the CLI's own aliases (a full model id also works with -m)"}

    def capabilities(self):
        return {"inputs": {"image": "not measured (the CLI is not signed in)", "video": "not measured", "audio": "not measured"},
                "makes": {"image": "not measured"},
                "sessions": "resume by session id", "access": {"read": "plan mode (read only)", "write": "auto_edit",
                                                               "full": "yolo (every tool auto-approved)"},
                "effort": [], "images": False, "schema": False, "add_dirs": True,
                "tools": "its own file, shell and web tools, MCP servers, extensions and skills from ~/.gemini",
                "notes": ["no effort flag", "Google no longer accepts individual accounts in this CLI (it moved them to Antigravity): agy is the "
                          "Google target for those; this one is for an API key or a Workspace account"]}

    def build(self, run, run_dir):
        # `--prompt=TEXT`, never `-p TEXT`: the CLI's parser refuses a separate value that starts with a dash, and a task
        # often does (a Markdown list, a front-matter line). After `=` the text is taken as it is.
        argv = [self.binary(), "--prompt=" + self.argv_prompt(run, run_dir), "-o", "stream-json", "--approval-mode",
                APPROVAL[run["access"]], "--skip-trust"]
        if run.get("model"):
            argv.append("--model=" + run["model"])
        if run.get("native_session"):
            argv += ["--resume", run["native_session"]]
        else:
            run["planned_session"] = str(uuid.uuid4())
            argv += ["--session-id", run["planned_session"]]
        dirs = run.get("add_dirs") or []
        if dirs:
            argv += ["--include-directories", ",".join(dirs)]
        argv += list(self.cfg.get("extra_args") or [])
        return {"argv": argv, "stdin": None}

    def new_state(self):
        st = Adapter.new_state(self)
        st["_raw"] = []
        return st

    def feed(self, line, st):
        o = self.parse(line)
        if not o:
            if line.strip():
                st["_raw"].append(line.rstrip("\n"))
            return []
        t = o.get("type")
        if t == "init":
            st["session"] = o.get("session_id") or st["session"]
            st["model"] = o.get("model")
            return [ev("session", id=st["session"], model=st["model"])]
        if t == "message":
            if o.get("role") != "assistant":
                return []
            text = o.get("content") or ""
            if o.get("delta"):
                st["chunks"].append(text)
                return []
            st["chunks"] = [text]
            return [ev("text", text=core.clip(text, 2000))]
        if t == "tool_use":
            return [ev("tool", name=o.get("tool_name") or o.get("name"), detail=core.clip(json.dumps(o.get("parameters") or o.get("args") or {}), 300))]
        if t == "tool_result":
            st["tools"] += 1
            st["chunks"] = []                                  # text before a tool call was a note, not the answer
            return [ev("tool_result", name=o.get("tool_name") or o.get("tool_id"), output=core.clip(str(o.get("output") or o.get("status") or ""), 400))]
        if t == "error" or (t is None and isinstance(o.get("error"), dict)):
            err = o.get("error") if isinstance(o.get("error"), dict) else o
            return [self.fail(st, str(err.get("message") or err))]
        if t == "result":
            st["final"] = True
            stats = o.get("stats") or {}
            st["usage"] = {"input": stats.get("input_tokens"), "output": stats.get("output_tokens"), "cached": stats.get("cached"),
                           "total": stats.get("total_tokens")}
            if (o.get("status") or "success") == "success":
                st["status"] = "done"
            else:
                return [self.fail(st, str(o.get("error") or "gemini ended with status %s" % o.get("status")))]
            return [ev("usage", **{k: v for k, v in st["usage"].items() if v is not None})]
        if t is None and "response" in o:                       # the single object of -o json
            st["text"] = (o.get("response") or "").strip()
            st["session"] = o.get("session_id") or st["session"]
            st["status"] = "done"
        return []

    def finish(self, st, code, run_dir):
        raw = st.pop("_raw", [])
        if code != 0 and st["status"] is None and not st["error"]:
            blob = "\n".join(raw)
            try:
                blob += "\n" + (run_dir / "stderr.txt").read_text(encoding="utf-8", errors="replace")
            except OSError:
                pass
            msg = None
            start = blob.find("{")
            if start >= 0:
                try:
                    msg = ((json.loads(blob[start:blob.rfind("}") + 1]).get("error") or {}).get("message"))
                except ValueError:
                    msg = None
            st["error"] = msg or core.clip(" ".join(blob.split()), 400) or "gemini exited with code %s" % code
            if code == 41:
                st["status"] = "auth"
            if GONE_RE.search(blob):
                # An individual account is refused: "IneligibleTierError: This client is no longer
                # supported for Gemini Code Assist for individuals ... migrate to the Antigravity suite".
                st["status"] = "auth"
                st["error"] = ("the Gemini CLI %s (Google: IneligibleTierError, it moved individual accounts to Antigravity): "
                               "give the task to the agy target" % core.GONE)
        elif not st["text"] and not st["chunks"] and raw:
            st["text"] = "\n".join(raw).strip()
        Adapter.finish(self, st, code, run_dir)
