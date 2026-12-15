"""`polycrew connect HOST`: lets an AI CLI use the bridge. Each host registers the bridge's MCP server its own way (Claude
Code through a local plugin, Codex through its config.toml, Gemini CLI through its user settings, Antigravity through a
plugin folder) and gets a skill that says when to call it. `--dry-run` prints every file and command and changes nothing;
`--remove` undoes exactly what connect added. Where a host's config file is touched, it is copied beside itself first
(`NAME.polycrew-backup`) and, when nothing else changed it since, put back byte for byte on removal. No key is asked for
or kept. Standard library only."""
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import brand, adapters, core, hosts, integrate

HOST_ORDER = ("claude", "codex", "gemini", "antigravity")
INFO = {
    "claude": {"label": "Claude Code", "target": "claude", "tested": True},
    "codex": {"label": "Codex CLI", "target": "codex", "tested": True},
    "gemini": {"label": "Gemini CLI", "target": "gemini", "tested": False},
    "antigravity": {"label": "Antigravity CLI (agy)", "target": "agy", "tested": True},
}
ALIASES = {"agy": "antigravity", "claude-code": "claude", "gemini-cli": "gemini"}
NAME = brand.MCP_SERVER                                         # the MCP server's name in every host
BACKUP = ".polycrew-backup"
MARK = "written by `%s connect`" % brand.COMMAND
CODEX_KEYS = {"startup_timeout_sec": 30, "tool_timeout_sec": 3600}   # a bridge_wait can run for minutes; Codex's default is 60 s
TIMEOUT_NOTE = "tool_timeout_sec 3600 (Codex's default of 60 s would cut a long wait)"


class no_trace(object):
    """In a dry run, the bridge home that reading the settings made (an empty folder) is taken away again."""

    def __init__(self, dry):
        self.dry = dry
        self.home = Path(brand.default_home())
        self.existed = self.home.exists()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self.dry and not self.existed:
            try:
                self.home.rmdir()
            except OSError:
                pass
        return False


def resolve_host(name):
    n = (name or "").strip().lower()
    n = ALIASES.get(n, n)
    if n not in INFO:
        raise core.BridgeError("unknown host %r: the bridge connects to %s (or all)" % (name, ", ".join(HOST_ORDER)), code=2, kind="usage")
    return n


def label(host):
    return INFO[host]["label"] + ("" if INFO[host]["tested"] else " (experimental)")


# ------------------------------------------------------------------------------------------------------ skill text
HOST_SKILL = """---
name: %(name)s
description: "Give work to the other AI CLIs on this machine (Claude Code, Codex, Antigravity for Google's models, Gemini CLI) as subagents, through %(product)s: a second opinion or a review from another model family, a parallel worker, a video or an audio file watched or heard, a live reading of which CLI is ready or at its limit. Use when the user asks to have another model do or check something, asks which models are available or how much limit is left, or says '%(cmd)s'."
---
<!-- %(mark)s; remove it with `%(cmd)s connect %(host)s --remove` -->

# %(name)s

%(product)s runs the other AI CLIs as subagents of this session and brings their answers back. It is an MCP server named
`%(name)s`; its tools are `bridge_status`, `bridge_run`, `bridge_send`, `bridge_wait`, `bridge_result`, `bridge_list`,
`bridge_show`, `bridge_cancel`, `bridge_steer`, `bridge_resume`, `bridge_pick`, `bridge_review`, `bridge_council`,
`bridge_eye`, `bridge_grade`, `bridge_memory` and `bridge_agents`. The same commands exist in a shell as `%(cmd)s`.

## When to use it

- A second opinion or a review from another model family: `bridge_review`, or `bridge_run` with a target of another family.
- A task that can run on its own while you go on: `bridge_run`, then `bridge_wait` or `bridge_result` later.
- A video or an audio file that has to be understood: `bridge_eye` (Gemini on Antigravity opens the file itself).
- A plan or a choice that needs several views: `bridge_council`.
- Not for a plain question or one small edit: answer those yourself.

## How

1. Call `bridge_status` first. It says per CLI: ready, limited (with the reset time) or signed out, the models and the default.
2. `bridge_run` with `target` (codex, agy, claude, gemini or auto), `prompt` and, where the task needs it, `cwd` and `access`
   (read, write). The prompt must be complete and self-contained: the other agent sees nothing of this conversation.
3. A run that is still working is waited for with `bridge_wait` (it never starts the task again). A follow-up in the same
   conversation is `bridge_send` with the session id.
4. An agent's report is a claim: check the files or the diff before you tell the user the work is done.

## Rules

- Limits are facts: when a CLI is limited or signed out, say so with the reset time and use another ready one, or wait.
  Never move work to a costlier model because the first choice is at its limit.
- One level only: an agent started through the bridge cannot start further bridge runs.
- Every run counts against that CLI's subscription limits: one well-written task beats many small probes.
"""


def host_skill(host):
    return HOST_SKILL % {"name": NAME, "product": brand.NAME, "cmd": brand.COMMAND, "mark": MARK, "host": host}


# --------------------------------------------------------------------------------------------------------- context
class Ctx(object):
    """What a connect run does with files and commands. In a dry run every change is only printed."""

    def __init__(self, dry=False, out=None, launcher=None):
        self.dry = bool(dry)
        self.out = out or sys.stdout
        self.launcher = launcher or core.launcher()

    def say(self, text="", indent=2):
        self.out.write(" " * indent + text + "\n" if text else "\n")
        self.out.flush()

    PAST = {"write": "wrote", "edit": "edited", "delete": "deleted", "restore": "restored"}

    def act(self, word, text):
        self.say("%-11s %s" % (("would " + word) if self.dry else self.PAST[word], text))

    def run(self, argv, timeout=120, changes=True, env=None):
        """(exit code or None, stdout, stderr). A command that changes something is only printed in a dry run; one that
        only reads (changes=False) runs in both."""
        shown = [os.path.basename(str(argv[0]))] + [str(a) for a in argv[1:]]      # the CLI by its name, the rest as given
        line = " ".join(shlex.quote(a) for a in shown).replace(str(Path.home()), "~")
        if self.dry and changes:
            self.say("%-11s %s" % ("would run", line))
            return 0, "", ""
        e = dict(os.environ)
        e["PATH"] = core.search_path()
        e.update(env or {})
        try:
            p = subprocess.run([str(a) for a in argv], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               timeout=timeout, env=e)
            code, out, err = p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
        except subprocess.TimeoutExpired:
            code, out, err = None, "", "timed out after %ss" % timeout
        except OSError as ex:
            code, out, err = None, "", str(ex)
        if changes:
            self.say("%-11s %s" % ("ran", line))
        return code, out, err

    def write(self, path, text, what=None):
        path = Path(path)
        if self.dry:
            self.say("%-11s %s%s" % ("would write", core.short(path), (" (%s)" % what) if what else ""))
            return
        atomic_write(path, text)
        self.say("%-11s %s%s" % ("wrote", core.short(path), (" (%s)" % what) if what else ""))


def atomic_write(path, text, data=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data if data is not None else text.encode("utf-8"))
        if path.exists():
            shutil.copymode(str(path), tmp)
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _bytes(path):
    try:
        return Path(path).read_bytes()
    except OSError:
        return None


def _sha(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def _binary(host):
    try:
        return adapters.get(INFO[host]["target"], core.config()).binary()
    except core.BridgeError:
        return None


def _missing(ctx, host):
    h = hosts.known(INFO[host]["target"])
    ctx.say("%s is not installed on this machine, so there is nothing to connect yet." % INFO[host]["label"])
    ctx.say("To get it:  %s" % h.get("install", "see its vendor's page"))
    ctx.say("Then sign in: %s" % h.get("signin", "in a terminal"))
    ctx.say("Then run:   %s connect %s" % (brand.COMMAND, host))
    return {"host": host, "status": "missing"}


# ---------------------------------------------------------------------------------------- the saved before-state
def _state_path():
    return Path(brand.default_home()) / "connected.json"


def _state():
    data = core.read_json(_state_path(), {})
    return data if isinstance(data, dict) else {}


def _state_set(host, entry):
    data = _state()
    if entry is None:
        data.pop(host, None)
    else:
        data[host] = entry
    if data:
        core.write_json(_state_path(), data)
    elif _state_path().exists():
        _state_path().unlink()


def _backup_once(ctx, path):
    """Copy a config file beside itself before the first change; the first copy (the state before connect) is kept."""
    path = Path(path)
    bak = Path(str(path) + BACKUP)
    if not path.exists():
        return False
    if bak.exists():
        return True
    if ctx.dry:
        ctx.say("%-11s %s" % ("would copy", "%s to %s" % (core.short(path), bak.name)))
    else:
        shutil.copy2(str(path), str(bak))
        ctx.say("%-11s %s" % ("backed up", "%s to %s" % (core.short(path), bak.name)))
    return True


def _undo_file(ctx, path, entry):
    """After the host's own removal: when nothing but connect touched the file since (its hash is the one connect saved),
    put the first copy back byte for byte, or delete a file connect made; then drop the backup once it equals the file."""
    path = Path(path)
    bak = Path(str(path) + BACKUP)
    entry = entry or {}
    untouched = bool(entry.get("after_sha")) and entry.get("pre_remove_sha") == entry["after_sha"]
    if untouched and entry.get("existed") and bak.exists():
        if _bytes(path) != _bytes(bak):
            ctx.act("restore", "%s to its state before connect" % core.short(path))
            if not ctx.dry:
                atomic_write(path, "", data=_bytes(bak))
    elif untouched and not entry.get("existed") and path.exists():
        ctx.act("delete", "%s (connect made it)" % core.short(path))
        if not ctx.dry:
            path.unlink()
    if bak.exists() and (ctx.dry and untouched or _bytes(bak) == _bytes(path)):
        ctx.act("delete", core.short(bak))
        if not ctx.dry:
            bak.unlink()


# ----------------------------------------------------------------------------------------------------- text edits
def _table_span(lines, name):
    head = re.compile(r"""^\s*\[\s*mcp_servers\s*\.\s*(?:"%s"|'%s'|%s)\s*\]\s*(?:#.*)?$""" % ((re.escape(name),) * 3))
    for i, line in enumerate(lines):
        if head.match(line.rstrip("\r\n")):
            end = len(lines)
            for j in range(i + 1, len(lines)):
                if lines[j].lstrip().startswith("["):
                    end = j
                    break
            return i, end
    return None


def toml_table_get(text, name, key):
    """The raw value text of `key = value` inside [mcp_servers.NAME], or None."""
    lines = text.splitlines(True)
    span = _table_span(lines, name)
    if not span:
        return None
    for i in range(span[0] + 1, span[1]):
        m = re.match(r"^\s*%s\s*=\s*(.*?)\s*(?:#.*)?$" % re.escape(key), lines[i].rstrip("\r\n"))
        if m:
            return m.group(1)
    return None


def toml_table_edit(text, name, ints, lists):
    """`text` with keys added inside [mcp_servers.NAME]: every other line, comment and blank is kept byte for byte.
    ints: {key: number} added only when the key is missing (a value the user set stays). lists: {key: [strings]} added,
    or merged into an existing one-line list. Raises ValueError when the table is missing or a line is in a shape this does
    not edit safely."""
    lines = text.splitlines(True)
    span = _table_span(lines, name)
    if not span:
        raise ValueError("the table [mcp_servers.%s] is not in the file" % name)
    s, e = span
    eol = "\r\n" if lines[s].endswith("\r\n") else "\n"

    def find(key):
        for i in range(s + 1, e):
            if re.match(r"^\s*%s\s*=" % re.escape(key), lines[i]):
                return i
        return None
    adds = []
    for key in sorted(ints):
        if find(key) is None:
            adds.append("%s = %s" % (key, ints[key]))
    for key in sorted(lists):
        i = find(key)
        names = ", ".join('"%s"' % n for n in lists[key])
        if i is None:
            adds.append("%s = [%s]" % (key, names))
            continue
        m = re.match(r"^(\s*%s\s*=\s*)\[([^\]]*)\](\s*(?:#.*)?)(\r?\n?)$" % re.escape(key), lines[i])
        if not m:
            raise ValueError("`%s` in [mcp_servers.%s] is written over several lines or in another shape" % (key, name))
        have = re.findall(r"""["']([^"']*)["']""", m.group(2))
        missing = [n for n in lists[key] if n not in have]
        if missing:
            lines[i] = "%s[%s]%s%s" % (m.group(1), ", ".join('"%s"' % n for n in have + missing), m.group(3), m.group(4))
    if adds:
        last = s
        for i in range(s + 1, e):
            if lines[i].strip():
                last = i
        if not lines[last].endswith("\n"):
            lines[last] += eol
        lines[last + 1:last + 1] = [a + eol for a in adds]
    return "".join(lines)


def toml_table_drop(text, name):
    """`text` without [mcp_servers.NAME] and its body (only for a stand-in test; the real Codex removes its own table)."""
    lines = text.splitlines(True)
    span = _table_span(lines, name)
    if not span:
        return text
    s, e = span
    while e > s and not lines[e - 1].strip():
        e -= 1
    del lines[s:e + (1 if e < len(lines) and not lines[e].strip() else 0)]
    return "".join(lines)


def _ours(command):
    """A registered command counts as this tool's when it is a `polycrew` launcher (a clone's, a pipx one, a moved one)."""
    return bool(command) and os.path.basename(str(command)) == brand.COMMAND


def _unquote(raw):
    m = re.match(r'''^["'](.*)["']$''', raw or "")
    return m.group(1) if m else raw


# ------------------------------------------------------------------------------------------------------ Claude Code
def _plugin_lines(claude, ctx, *args):
    return ctx.run([claude, "plugin"] + list(args), changes=False, timeout=60)


def _claude_market_is_ours(root, launcher):
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    try:
        source = json.loads((config / "plugins" / "known_marketplaces.json").read_bytes())[integrate.MARKETPLACE]["source"]
        launch = json.loads((Path(root) / integrate.PLUGIN / ".mcp.json").read_bytes())["mcpServers"][NAME]["command"]
        return (source["source"] == "directory" and Path(source["path"]).resolve() == Path(root).resolve()
                and (Path(root) / ("." + brand.COMMAND + "-generated")).is_file() and _ours(launch))
    except (OSError, ValueError, TypeError, KeyError):
        return False


def claude_connect(ctx, opts):
    claude = _binary("claude")
    if not claude:
        return _missing(ctx, "claude")
    root = Path(brand.default_home()) / "claude-plugin"
    plugin_id = "%s@%s" % (integrate.PLUGIN, integrate.MARKETPLACE)
    parts = "relay agents, the skill%s%s" % ("" if opts.get("no_hook") else ", a session-start status hook",
                                              "" if opts.get("no_mcp") else ", the MCP server")
    if ctx.dry:
        ctx.act("write", "%s (marketplace %s, plugin %s: %s)" % (core.short(root), integrate.MARKETPLACE, integrate.PLUGIN, parts))
    else:
        integrate.build(str(root), launcher=ctx.launcher, with_mcp=not opts.get("no_mcp"), with_hook=not opts.get("no_hook"))
        ctx.act("write", "%s (marketplace %s, plugin %s: %s)" % (core.short(root), integrate.MARKETPLACE, integrate.PLUGIN, parts))
    market = integrate.MARKETPLACE in _plugin_lines(claude, ctx, "marketplace", "list")[1]
    if market:
        code = ctx.run([claude, "plugin", "marketplace", "update", integrate.MARKETPLACE])[0]
    else:
        code = ctx.run([claude, "plugin", "marketplace", "add", str(root)])[0]
    if code != 0:
        return {"host": "claude", "status": "failed", "detail": "claude plugin marketplace %s failed" % ("update" if market else "add")}
    have = plugin_id in _plugin_lines(claude, ctx, "list")[1]
    code = ctx.run([claude, "plugin", "update" if have else "install", plugin_id])[0]
    if code != 0:
        return {"host": "claude", "status": "failed", "detail": "claude plugin %s failed" % ("update" if have else "install")}
    ctx.say("Start a new Claude Code chat to load the plugin.")
    return {"host": "claude", "status": "connected"}


def claude_remove(ctx, opts):
    claude = _binary("claude")
    root = Path(brand.default_home()) / "claude-plugin"
    plugin_id = "%s@%s" % (integrate.PLUGIN, integrate.MARKETPLACE)
    if not claude:
        ctx.say("Claude Code is not installed: nothing to remove through it.")
        return {"host": "claude", "status": "missing"}
    have = plugin_id in _plugin_lines(claude, ctx, "list")[1]
    market = integrate.MARKETPLACE in _plugin_lines(claude, ctx, "marketplace", "list")[1]
    if not have and not market:
        ctx.say("The %s plugin is not installed: nothing to remove." % brand.NAME)
        return {"host": "claude", "status": "absent"}
    if not _claude_market_is_ours(root, ctx.launcher):
        ctx.say("Cannot verify that marketplace %s and its launcher belong to this %s. Nothing removed." % (integrate.MARKETPLACE, brand.NAME))
        return {"host": "claude", "status": "failed", "detail": "marketplace not verified"}
    if have and ctx.run([claude, "plugin", "uninstall", plugin_id])[0] != 0:
        return {"host": "claude", "status": "failed", "detail": "claude plugin uninstall failed"}
    if market and ctx.run([claude, "plugin", "marketplace", "remove", integrate.MARKETPLACE])[0] != 0:
        return {"host": "claude", "status": "failed", "detail": "claude plugin marketplace remove failed"}
    if root.exists() and (root / ("." + brand.COMMAND + "-generated")).is_file():
        ctx.act("delete", "%s (the plugin folder %s wrote)" % (core.short(root), brand.COMMAND))
        if not ctx.dry:
            shutil.rmtree(str(root))
    return {"host": "claude", "status": "removed"}


# ----------------------------------------------------------------------------------------------------------- Codex
def _codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _depth_vars():
    return [brand.ENV_SWITCH, brand.env("DEPTH"), brand.HOME_ENV]


def codex_connect(ctx, opts):
    codex = _binary("codex")
    if not codex:
        return _missing(ctx, "codex")
    home = _codex_home()
    cfg = home / "config.toml"
    skill = home / "skills" / NAME / "SKILL.md"
    before = _bytes(cfg)
    text = before.decode("utf-8", "replace") if before is not None else ""
    entry = toml_table_get(text, NAME, "command")
    was_there = entry is not None
    if entry is not None and _unquote(entry) != ctx.launcher:
        if not _ours(_unquote(entry)):
            ctx.say("%s already has an MCP server named %s that is not this one (%s). Left as it is." % (core.short(cfg), NAME, entry))
            return {"host": "codex", "status": "failed", "detail": "a different server of that name exists"}
        _backup_once(ctx, cfg)
        ctx.run([codex, "mcp", "remove", NAME])
        entry = None
    if entry is None:
        _backup_once(ctx, cfg)
        code, out, err = ctx.run([codex, "mcp", "add", NAME, "--", ctx.launcher, "mcp"])
        if code != 0:
            return {"host": "codex", "status": "failed", "detail": "codex mcp add failed: %s" % (err or out).strip()[:200]}
    what = "[mcp_servers.%s] gets %s, startup_timeout_sec 30, env_vars %s (every other line stays)" % (
        NAME, TIMEOUT_NOTE, json.dumps(_depth_vars()))
    if ctx.dry:
        if entry is None or toml_table_edit(text, NAME, CODEX_KEYS, {"env_vars": _depth_vars()}) != text:
            ctx.act("edit", "%s: %s" % (core.short(cfg), what))
    else:
        text = cfg.read_text(encoding="utf-8")
        try:
            new = toml_table_edit(text, NAME, CODEX_KEYS, {"env_vars": _depth_vars()})
        except ValueError as e:
            return {"host": "codex", "status": "failed", "detail": "%s: add `tool_timeout_sec = 3600` there yourself" % e}
        if new != text:
            atomic_write(cfg, new)
            ctx.act("edit", "%s: %s" % (core.short(cfg), what))
    _write_skill(ctx, skill, "codex")
    if not ctx.dry:
        prior = _state().get("codex") or {}
        existed = prior["existed"] if (was_there and "existed" in prior) else before is not None
        _state_set("codex", {"config": str(cfg), "existed": existed, "after_sha": _sha(_bytes(cfg)), "skill": str(skill)})
        _verify_codex(ctx, codex)
    return {"host": "codex", "status": "connected"}


def _verify_codex(ctx, codex):
    code, out, err = ctx.run([codex, "mcp", "get", NAME, "--json"], changes=False, timeout=60)
    try:
        got = json.loads(out)
        ctx.say("checked     codex mcp get %s: enabled=%s, tool_timeout_sec=%s, startup_timeout_sec=%s" % (
            NAME, got.get("enabled"), got.get("tool_timeout_sec"), got.get("startup_timeout_sec")))
    except ValueError:
        ctx.say("could not check it with `codex mcp get %s --json` (%s)" % (NAME, (err or out).strip()[:120] or "no answer"))
    ctx.say("In the Codex app or TUI, Codex asks before each %s tool call. `codex exec` cannot ask, so for scripts add default_tools_approval_mode = \"approve\" under [mcp_servers.%s] yourself, if you want those calls to run unasked." % (NAME, NAME))


def _write_skill(ctx, path, host):
    """Write the skill unless another file is there that connect did not write. True when it wrote."""
    old = _bytes(path)
    text = host_skill(host)
    if old is not None and MARK not in old.decode("utf-8", "replace"):
        ctx.say("%s exists and was not written by %s: left as it is." % (core.short(path), brand.COMMAND))
        return False
    if old is not None and old.decode("utf-8", "replace") == text:
        return False
    ctx.write(path, text, "a skill that says when to use the tools")
    return True


def _remove_skill(ctx, path):
    path = Path(path)
    old = _bytes(path)
    if old is None:
        return False
    if MARK not in old.decode("utf-8", "replace"):
        ctx.say("%s was not written by %s: left as it is." % (core.short(path), brand.COMMAND))
        return False
    ctx.act("delete", core.short(path))
    if not ctx.dry:
        path.unlink()
        for folder in (path.parent, path.parent.parent):          # the folders connect made, only while they are empty
            try:
                folder.rmdir()
            except OSError:
                break
    return True


def codex_remove(ctx, opts):
    codex = _binary("codex")
    cfg = _codex_home() / "config.toml"
    skill = _codex_home() / "skills" / NAME / "SKILL.md"
    entry = toml_table_get((_bytes(cfg) or b"").decode("utf-8", "replace"), NAME, "command")
    done = False
    if entry is not None:
        if not _ours(_unquote(entry)):
            ctx.say("The MCP server %s in %s is not this one (%s): left as it is." % (NAME, core.short(cfg), entry))
        elif not codex:
            ctx.say("Codex CLI is not installed: remove [mcp_servers.%s] from %s by hand." % (NAME, core.short(cfg)))
        else:
            pre = _sha(_bytes(cfg))
            if ctx.run([codex, "mcp", "remove", NAME])[0] != 0:
                return {"host": "codex", "status": "failed", "detail": "codex mcp remove failed"}
            _undo_file(ctx, cfg, dict(_state().get("codex") or {}, pre_remove_sha=pre))
            done = True
    done = _remove_skill(ctx, skill) or done
    if done and not ctx.dry:
        _state_set("codex", None)
    return {"host": "codex", "status": "removed" if done else "absent"}


# ---------------------------------------------------------------------------------------------------------- Gemini
def _gemini_settings():
    return Path.home() / ".gemini" / "settings.json"


def _gemini_server(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        server = (data.get("mcpServers") or {}).get(NAME)
        return server if isinstance(server, dict) else None
    except (OSError, ValueError, AttributeError):
        return None


def gemini_connect(ctx, opts):
    gemini = _binary("gemini")
    if not gemini:
        return _missing(ctx, "gemini")
    settings = _gemini_settings()
    skill = Path.home() / ".gemini" / "skills" / NAME / "SKILL.md"
    before = _bytes(settings)
    server = _gemini_server(settings)
    was_there = server is not None
    if server is not None and server.get("command") != ctx.launcher:
        if not _ours(server.get("command")):
            ctx.say("%s already has an MCP server named %s that is not this one. Left as it is." % (core.short(settings), NAME))
            return {"host": "gemini", "status": "failed", "detail": "a different server of that name exists"}
        _backup_once(ctx, settings)
        ctx.run([gemini, "mcp", "remove", "--scope", "user", NAME])
        server = None
    if server is None:
        _backup_once(ctx, settings)
        code, out, err = ctx.run([gemini, "mcp", "add", "--scope", "user", "--description", brand.NAME, NAME, ctx.launcher, "mcp"])
        if code != 0:
            return {"host": "gemini", "status": "failed", "detail": "gemini mcp add failed: %s" % (err or out).strip()[:200]}
    _write_skill(ctx, skill, "gemini")
    if not ctx.dry:
        prior = _state().get("gemini") or {}
        existed = prior["existed"] if (was_there and "existed" in prior) else before is not None
        _state_set("gemini", {"config": str(settings), "existed": existed, "after_sha": _sha(_bytes(settings)), "skill": str(skill)})
        # trust is assumed for this one process only, so the list shows whether the server starts (Connected), not "Disabled"
        code, out, err = ctx.run([gemini, "mcp", "list"], changes=False, timeout=90, env={"GEMINI_CLI_TRUST_WORKSPACE": "true"})
        line = next((x.strip() for x in (out + "\n" + err).splitlines() if NAME + ":" in x), "")
        ctx.say("checked     gemini mcp list: %s" % (line.replace(str(Path.home()), "~") if line else "%s was not in the list" % NAME))
    ctx.say("Gemini CLI lists a server as Disabled in a folder it does not trust yet; trust the folder where you work and it connects.")
    ctx.say("Google no longer serves the Gemini CLI to individual Gemini Code Assist sign-ins; with one of those, use Antigravity "
            "(`%s connect antigravity`) or a Gemini API key." % brand.COMMAND)
    return {"host": "gemini", "status": "connected"}


def gemini_remove(ctx, opts):
    gemini = _binary("gemini")
    settings = _gemini_settings()
    skill = Path.home() / ".gemini" / "skills" / NAME / "SKILL.md"
    server = _gemini_server(settings)
    done = False
    if server is not None:
        if not _ours(server.get("command")):
            ctx.say("The MCP server %s in %s is not this one: left as it is." % (NAME, core.short(settings)))
        elif not gemini:
            ctx.say("Gemini CLI is not installed: remove %s from %s by hand." % (NAME, core.short(settings)))
        else:
            pre = _sha(_bytes(settings))
            if ctx.run([gemini, "mcp", "remove", "--scope", "user", NAME])[0] != 0:
                return {"host": "gemini", "status": "failed", "detail": "gemini mcp remove failed"}
            _undo_file(ctx, settings, dict(_state().get("gemini") or {}, pre_remove_sha=pre))
            done = True
    done = _remove_skill(ctx, skill) or done
    if done and not ctx.dry:
        _state_set("gemini", None)
    return {"host": "gemini", "status": "removed" if done else "absent"}


# ---------------------------------------------------------------------------------------------------- Antigravity
def agy_plugin_dir():
    return Path(brand.default_home()) / "agy-plugin"


def build_agy_plugin(launcher, root=None):
    """The Antigravity plugin folder: plugin.json, skills/NAME/SKILL.md and mcp_config.json. Returns its path."""
    root = Path(root or agy_plugin_dir())
    plug = root / NAME
    marker = root / ("." + brand.COMMAND + "-generated")
    if plug.exists():
        if not marker.exists():
            raise core.BridgeError("%s exists and was not written by %s: choose another place" % (plug, brand.PACKAGE), kind="refused")
        shutil.rmtree(str(plug))
    root.mkdir(parents=True, exist_ok=True)
    marker.write_text("written by %s connect %s\n" % (brand.COMMAND, core.VERSION), encoding="utf-8")
    atomic_write(plug / "plugin.json", json.dumps({
        "name": NAME, "version": core.VERSION, "displayName": brand.NAME, "author": {"name": brand.AUTHOR},
        "description": "Give work to the other AI CLIs on this machine as subagents: Codex, Claude Code and Gemini models."}, indent=2) + "\n")
    atomic_write(plug / "skills" / NAME / "SKILL.md", host_skill("antigravity"))
    atomic_write(plug / "mcp_config.json", json.dumps({"mcpServers": {NAME: {"command": launcher, "args": ["mcp"]}}}, indent=2) + "\n")
    return plug


def _agy_installed(agy, ctx):
    code, out, err = ctx.run([agy, "plugin", "list", "--json"], changes=False, timeout=60)
    try:
        for item in json.loads(out) or []:
            if item.get("name") == NAME:
                return item
    except (ValueError, AttributeError):
        pass
    return None


def _agy_is_ours(item):
    try:
        cfg = json.loads((Path(item["path"]) / "mcp_config.json").read_text(encoding="utf-8"))
        return _ours(cfg["mcpServers"][NAME]["command"])
    except (OSError, ValueError, KeyError, TypeError):
        return False


def antigravity_connect(ctx, opts):
    agy = _binary("antigravity")
    if not agy:
        return _missing(ctx, "antigravity")
    root = agy_plugin_dir()
    plug = root / NAME
    here = _agy_installed(agy, ctx)
    if here is not None and not _agy_is_ours(here):
        ctx.say("A plugin named %s is already installed in Antigravity and %s did not add it. Left as it is." % (NAME, brand.COMMAND))
        return {"host": "antigravity", "status": "failed", "detail": "a different plugin of that name exists"}
    if ctx.dry:
        ctx.act("write", "%s (plugin.json, skills/%s/SKILL.md, mcp_config.json)" % (core.short(plug), NAME))
    else:
        build_agy_plugin(ctx.launcher, root)
        ctx.act("write", "%s (plugin.json, skills/%s/SKILL.md, mcp_config.json)" % (core.short(plug), NAME))
    if ctx.dry:
        ctx.say("%-11s %s" % ("would run", "%s plugin validate %s (read-only; the install only follows when it passes)" % (os.path.basename(agy), core.short(plug))))
    else:
        code, out, err = ctx.run([agy, "plugin", "validate", str(plug)], changes=False, timeout=60)
        if code != 0:
            return {"host": "antigravity", "status": "failed", "detail": "agy plugin validate did not pass: %s" % (out or err).strip()[-200:]}
        ctx.say("checked     agy plugin validate: passed")
    if here is not None:
        ctx.run([agy, "plugin", "uninstall", NAME])
    code, out, err = ctx.run([agy, "plugin", "install", str(plug)])
    if code != 0:
        return {"host": "antigravity", "status": "failed", "detail": "agy plugin install failed: %s" % (err or out).strip()[:200]}
    if not ctx.dry:
        item = _agy_installed(agy, ctx)
        ctx.say("checked     agy plugin list: %s" % ("%s is installed (%s)" % (NAME, "enabled" if item.get("enabled") else "disabled") if item
                                                      else "%s was not in the list" % NAME))
    ctx.say("Antigravity loads a plugin's MCP server only while you are signed in: %s" % hosts.signin_hint("agy"))
    return {"host": "antigravity", "status": "connected"}


def antigravity_remove(ctx, opts):
    agy = _binary("antigravity")
    root = agy_plugin_dir()
    status = "absent"
    if agy:
        here = _agy_installed(agy, ctx)
        if here is not None:
            if not _agy_is_ours(here):
                ctx.say("The plugin %s in Antigravity is not the one %s added: left as it is." % (NAME, brand.COMMAND))
                return {"host": "antigravity", "status": "failed", "detail": "not ours"}
            if ctx.run([agy, "plugin", "uninstall", NAME])[0] != 0:
                return {"host": "antigravity", "status": "failed", "detail": "agy plugin uninstall failed"}
            status = "removed"
    else:
        ctx.say("Antigravity CLI is not installed: nothing to remove through it.")
    if (root / ("." + brand.COMMAND + "-generated")).is_file():
        ctx.act("delete", "%s (the plugin folder %s wrote)" % (core.short(root), brand.COMMAND))
        if not ctx.dry:
            shutil.rmtree(str(root))
        status = "removed"
    return {"host": "antigravity", "status": status}


# -------------------------------------------------------------------------------------------------------- the door
CONNECT = {"claude": claude_connect, "codex": codex_connect, "gemini": gemini_connect, "antigravity": antigravity_connect}
REMOVE = {"claude": claude_remove, "codex": codex_remove, "gemini": gemini_remove, "antigravity": antigravity_remove}


def connect_host(host, ctx, remove=False, opts=None):
    """Connect (or remove) one host. Returns {"host", "status": connected|removed|absent|missing|failed, ...}. Never raises
    for a missing CLI or a failed host command: the reason is in `detail`."""
    host = resolve_host(host)
    info = INFO[host]
    ctx.say()
    ctx.say("%s %s%s" % ("Removing" if remove else "Connecting", info["label"],
                         "" if info["tested"] else " (experimental: not yet proven by a live model round trip)"), indent=0)
    if not ctx.launcher and not remove:
        ctx.say("The %s command was not found, so there is nothing to register." % brand.COMMAND)
        return {"host": host, "status": "failed", "detail": "no launcher"}
    try:
        got = (REMOVE if remove else CONNECT)[host](ctx, opts or {})
    except core.BridgeError as e:
        ctx.say("%s" % e.message)
        got = {"host": host, "status": "failed", "detail": e.message}
    except OSError as e:
        ctx.say("could not write: %s" % e)
        got = {"host": host, "status": "failed", "detail": str(e)}
    if got["status"] == "failed":
        ctx.say("not done: %s" % got.get("detail", ""))
    elif got["status"] == "connected":
        ctx.say("%s" % ("dry run: nothing was changed" if ctx.dry else "done%s" % ("" if info["tested"] else " (experimental)")))
    elif got["status"] in ("removed", "absent"):
        ctx.say("%s" % ("dry run: nothing was changed" if ctx.dry else "done" if got["status"] == "removed" else "nothing of %s was found here" % brand.COMMAND))
    return got
