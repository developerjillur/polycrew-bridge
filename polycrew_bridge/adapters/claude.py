"""Claude Code CLI (`claude -p --output-format stream-json --verbose`). Output: system lines (hook_started,
hook_response, init with session_id and model), assistant lines whose message.content holds text, thinking and
tool_use blocks, user lines with tool results, and one result line (result, is_error, usage, total_cost_usd). A
follow-up turn is `--resume SESSION`. The child loads the user's own settings, CLAUDE.md, skills, hooks and MCP
servers, so it works as the user's own Claude Code does. `targets.claude.deny_models` (empty by default) names models the
bridge refuses here."""
import uuid

from .. import core
from .base import Adapter, ev

PERMISSION = {"read": "manual", "write": "acceptEdits", "full": "bypassPermissions"}
ALIASES = (("sonnet", "the current Sonnet"), ("opus", "the current Opus"), ("haiku", "the current Haiku"))


class Claude(Adapter):
    name = "claude"
    title = "Claude Code CLI (Anthropic)"
    bin_names = ("claude",)
    efforts = ("low", "medium", "high", "xhigh", "max")
    prompt_by = "stdin"
    grant_note = "the Claude CLI's permissions are the user's own rules in their Claude Code settings; the bridge does not approve tools for it"


    def models(self):
        deny = [d.lower() for d in self.cfg.get("deny_models") or []]
        items = []
        for alias, name in ALIASES:
            denied = any(d in alias for d in deny)
            items.append({"id": alias, "name": name, "hidden": denied, "efforts": list(self.efforts), "default_effort": None,
                          "context": None, "note": "denied by policy" if denied else None})
        return {"items": items, "default": self.cfg.get("default_model") or "sonnet",
                "source": "the CLI's own aliases (a full model id also works with --model)"}

    def limits(self):
        return {"state": "unknown", "windows": [], "source": "none",
                "note": "the claude CLI prints no usage; the Claude Code app's own usage view has the session and week numbers"}

    def capabilities(self):
        return {"inputs": {"image": "yes, it opens the file itself", "video": "no",
                           "audio": "no"},
                "makes": {"image": "no built-in image tool (it can call the user's own MCP tools and skills)"},
                "sessions": "resume by session id", "access": {"read": "manual mode, nothing that needs a prompt runs",
                                                               "write": "acceptEdits (shell commands follow the user's permission rules)",
                                                               "full": "bypassPermissions"},
                "effort": list(self.efforts), "images": False, "schema": True, "add_dirs": True,
                "tools": "all of Claude Code: the user's CLAUDE.md, skills, hooks, plugins and MCP servers",
                "notes": ["the default model is sonnet at high effort", "models named in targets.claude.deny_models are refused"]}

    def build(self, run, run_dir):
        argv = [self.binary(), "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", PERMISSION[run["access"]],
                "--permission-prompts", "none"]
        if run.get("model"):
            argv += ["--model", run["model"]]
        if run.get("effort"):
            argv += ["--effort", run["effort"]]
        if run.get("native_session"):
            argv += ["--resume", run["native_session"]]
        else:
            run["planned_session"] = str(uuid.uuid4())
            argv += ["--session-id", run["planned_session"]]
            if run.get("name"):
                argv += ["-n", "bridge: %s" % run["name"]]
        for d in run.get("add_dirs") or []:
            argv += ["--add-dir", d]
        if run.get("schema"):
            try:
                with open(run["schema"], encoding="utf-8") as f:
                    argv += ["--json-schema", f.read()]
            except OSError as e:
                raise core.BridgeError("the schema file %s could not be read: %s" % (run["schema"], e))
        argv += list(self.cfg.get("extra_args") or [])
        return {"argv": argv, "stdin": run["prompt"]}

    def feed(self, line, st):
        o = self.parse(line)
        if not o:
            return []
        t = o.get("type")
        if t == "system":
            if o.get("subtype") == "init":
                st["session"] = o.get("session_id")
                st["model"] = o.get("model")
                return [ev("session", id=st["session"], model=st["model"])]
            if o.get("subtype") == "api_retry":                    # the CLI's own retries of a request that did not get through
                return [ev("error", status="retrying", text="api retry %s of %s (%s)" % (
                    o.get("attempt"), o.get("max_retries"), o.get("error") or o.get("error_status") or "no answer"))]
            return []
        if t == "assistant":
            if o.get("parent_tool_use_id"):
                return []                                           # a subagent's own words, not this agent's answer
            out = []
            for block in ((o.get("message") or {}).get("content")) or []:
                bt = block.get("type")
                if bt == "text" and block.get("text"):
                    st["chunks"] = [block["text"]]
                    out.append(ev("text", text=core.clip(block["text"], 2000)))
                elif bt == "thinking" and block.get("thinking"):
                    out.append(ev("thinking", text=core.clip(block["thinking"], 400)))
                elif bt == "tool_use":
                    st["tools"] += 1
                    inp = block.get("input") or {}
                    detail = inp.get("command") or inp.get("file_path") or inp.get("pattern") or inp.get("description") or inp.get("url") or ""
                    out.append(ev("tool", name=block.get("name"), detail=core.clip(str(detail), 300)))
            return out
        if t == "rate_limit_event":
            info = o.get("rate_limit_info") or {}
            st["limits_seen"] = {"status": info.get("status"), "resets_at": info.get("resetsAt"), "type": info.get("rateLimitType"),
                                 "used": info.get("utilization")}
            return []
        if t == "result":
            u = o.get("usage") or {}
            st["final"] = True
            denied = sorted(set(str(d.get("tool_name") or "a tool") for d in o.get("permission_denials") or [] if isinstance(d, dict)))
            if denied:
                st["denied"] = denied
            st["usage"] = {"input": u.get("input_tokens"), "cached": u.get("cache_read_input_tokens"), "output": u.get("output_tokens"),
                           "cache_write": u.get("cache_creation_input_tokens")}
            st["cost_usd"] = o.get("total_cost_usd")
            st["session"] = st["session"] or o.get("session_id")
            out = [ev("usage", **{k: v for k, v in st["usage"].items() if v is not None})]
            text = o.get("result") if isinstance(o.get("result"), str) else ""
            if o.get("is_error") or (o.get("subtype") or "success") != "success":
                out.append(self.fail(st, text or "claude ended with %s" % o.get("subtype")))
            else:
                st["text"] = text.strip()
                st["status"] = "done"
            return out
        return []
