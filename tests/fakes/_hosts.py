"""The registration commands of the stand-in CLIs, for the connect tests only: `codex mcp`, `gemini mcp` and `gemini skills`,
`agy plugin`, `claude plugin`. They keep their state in plain files under the HOME (or CODEX_HOME, CLAUDE_CONFIG_DIR) the
test gives them, in the shapes recorded from the real CLIs, so a test can compare the files byte for byte."""
import json
import os
import re
import shutil
import sys


def _out(text=""):
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def _read(path):
    try:
        with open(path, "r") as f:
            return f.read()
    except OSError:
        return None


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def _home():
    return os.environ.get("HOME") or os.path.expanduser("~")


# ------------------------------------------------------------------------------------------------------------ codex
def _codex_cfg():
    return os.path.join(os.environ.get("CODEX_HOME") or os.path.join(_home(), ".codex"), "config.toml")


def _codex_span(lines, name):
    for i, line in enumerate(lines):
        if line.strip() == "[mcp_servers.%s]" % name:
            j = i + 1
            while j < len(lines) and not lines[j].lstrip().startswith("["):
                j += 1
            return i, j
    return None


def codex_mcp(argv):
    cfg = _codex_cfg()
    text = _read(cfg) or ""
    lines = text.splitlines(True)
    sub = argv[0] if argv else ""
    if sub == "add":
        name = argv[1]
        cmd = argv[argv.index("--") + 1:]
        if _codex_span(lines, name):
            sys.stderr.write("Error: MCP server '%s' already exists\n" % name)
            return 1
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        if lines and lines[-1].strip():
            lines.append("\n")                                 # the real CLI leaves one blank line before a new table
        lines += ["[mcp_servers.%s]\n" % name, 'command = "%s"\n' % cmd[0], "args = [%s]\n" % ", ".join('"%s"' % a for a in cmd[1:])]
        _write(cfg, "".join(lines))
        _out("Added global MCP server '%s'." % name)
        return 0
    if sub == "remove":
        name = argv[1]
        span = _codex_span(lines, name)
        if not span:
            _out("No MCP server named '%s' found." % name)
            return 0
        s, e = span
        while e > s and not lines[e - 1].strip():
            e -= 1
        if s > 0 and not lines[s - 1].strip():
            s -= 1                                              # the blank line that `add` put before the table
        rest = lines[:s] + lines[e:]
        _write(cfg, "".join(rest))
        _out("Removed global MCP server '%s'." % name)
        return 0
    if sub in ("get", "list"):
        if sub == "list":
            for line in lines:
                m = re.match(r"^\[mcp_servers\.([\w-]+)\]", line)
                if m:
                    _out(m.group(1))
            return 0
        name = argv[1]
        span = _codex_span(lines, name)
        if not span:
            sys.stderr.write("Error: no MCP server named '%s' found\n" % name)
            return 1
        body = "".join(lines[span[0] + 1:span[1]])

        def val(key):
            m = re.search(r"(?m)^%s\s*=\s*(.*?)\s*$" % key, body)
            return m.group(1) if m else None
        listed = lambda raw: re.findall(r'"([^"]*)"', raw or "")   # noqa: E731
        _out(json.dumps({"name": name, "enabled": True, "transport": {
            "type": "stdio", "command": (val("command") or '').strip('"'), "args": listed(val("args")), "env": None,
            "env_vars": listed(val("env_vars")), "cwd": None},
            "startup_timeout_sec": float(val("startup_timeout_sec") or 10), "tool_timeout_sec": float(val("tool_timeout_sec") or 60)}, indent=2))
        return 0
    return 2


# ---------------------------------------------------------------------------------------------------------- gemini
def _gemini_settings():
    return os.path.join(_home(), ".gemini", "settings.json")


def gemini_mcp(argv):
    path = _gemini_settings()
    raw = _read(path)
    data = json.loads(raw) if raw else {}
    servers = data.setdefault("mcpServers", {})
    sub = argv[0] if argv else ""
    if sub == "add":
        flags, rest, i = {}, [], 1
        while i < len(argv):
            a = argv[i]
            if a in ("-s", "--scope", "--description", "-t", "--transport", "--type", "-e", "--env", "--timeout"):
                flags[a] = argv[i + 1]
                i += 2
            else:
                rest.append(a)
                i += 1
        if flags.get("-s", flags.get("--scope", "project")) != "user":
            sys.stderr.write("the stand-in only keeps user scope\n")
            return 1
        entry = {"command": rest[1], "args": rest[2:]}
        if "--description" in flags:
            entry["description"] = flags["--description"]
        servers[rest[0]] = entry
        _write(path, json.dumps(data, indent=2))
        _out('MCP server "%s" added to user settings. (stdio)' % rest[0])
        return 0
    if sub == "remove":
        name = argv[-1]
        if name not in servers:
            _out('Server "%s" not found in user settings.' % name)
            return 1
        del servers[name]
        _write(path, json.dumps(data, indent=2))
        _out('Server "%s" removed from user settings.' % name)
        return 0
    if sub == "list":
        if not servers:
            _out("No MCP servers configured.")
        else:
            _out("Configured MCP servers:")
            _out("")
            for name, e in servers.items():
                _out("○ %s: %s %s (stdio) - Disabled" % (name, e.get("command"), " ".join(e.get("args") or [])))
        return 0
    return 2


def gemini_skills(argv):
    if argv[:1] != ["list"]:
        return 2
    root = os.path.join(_home(), ".gemini", "skills")
    _out("Discovered Agent Skills:")
    for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        _out("")
        _out("%s [Enabled]" % name)
        _out("  Location:    %s" % os.path.join(root, name, "SKILL.md"))
    return 0


# ------------------------------------------------------------------------------------------------------------- agy
def _agy_root():
    return os.path.join(_home(), ".gemini", "config")


def _agy_manifest(imports):
    return json.dumps({"imports": imports or None}, indent=2)       # the real file has no final newline


def _agy_plugins():
    root = os.path.join(_agy_root(), "plugins")
    found = []
    for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        meta = json.loads(_read(os.path.join(root, name, "plugin.json")) or "{}")
        mcp = json.loads(_read(os.path.join(root, name, "mcp_config.json")) or "{}").get("mcpServers") or {}
        skills = sorted(os.listdir(os.path.join(root, name, "skills"))) if os.path.isdir(os.path.join(root, name, "skills")) else []
        found.append({"name": name, "enabled": True, "version": meta.get("version", ""), "source": "antigravity",
                      "path": os.path.join(root, name), "skills": skills, "mcpServers": sorted(mcp)})
    return found


def agy_plugin(argv):
    sub = argv[0] if argv else ""
    manifest = os.path.join(_agy_root(), "import_manifest.json")
    if sub == "list":
        found = _agy_plugins()
        if "--json" in argv:
            _out(json.dumps(found, indent=2))
        else:
            _out("Installed plugins:" if found else "No plugins installed.")
        return 0
    if sub == "validate":
        target = argv[1]
        try:
            meta = json.loads(_read(os.path.join(target, "plugin.json")))
            assert meta["name"]
        except (TypeError, ValueError, KeyError, AssertionError):
            _out("Error: no valid plugin.json in %s" % target)
            return 1
        _out("Validating %s (%s/plugin.json)" % (meta["name"], target))
        _out("✔ Validation passed")
        return 0
    if sub == "install":
        target = argv[1]
        if not os.path.isdir(target):
            sys.stderr.write("Error: install target must be a directory: %s\n" % target)
            return 1
        name = json.loads(_read(os.path.join(target, "plugin.json")))["name"]
        dest = os.path.join(_agy_root(), "plugins", name)
        if os.path.exists(dest):
            shutil.rmtree(dest)
        shutil.copytree(target, dest)
        data = json.loads(_read(manifest) or '{"imports": null}')
        imports = [i for i in (data.get("imports") or []) if i.get("name") != name]
        imports.append({"name": name, "source": "antigravity", "importedAt": "2026-12-15T00:00:00Z", "components": ["skills", "mcpServers"]})
        _write(manifest, _agy_manifest(imports))
        _out("  [ok]    %s" % name)
        _out("          Installed to %s" % dest)
        return 0
    if sub == "uninstall":
        name = argv[1]
        dest = os.path.join(_agy_root(), "plugins", name)
        if os.path.isdir(dest):
            shutil.rmtree(dest)
        data = json.loads(_read(manifest) or '{"imports": null}')
        _write(manifest, _agy_manifest([i for i in (data.get("imports") or []) if i.get("name") != name]))
        _out('Uninstalled plugin "%s"' % name)
        return 0
    return 2


# ---------------------------------------------------------------------------------------------------------- claude
def _claude_dir():
    return os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(_home(), ".claude"), "plugins")


def _jload(path, default):
    raw = _read(path)
    return json.loads(raw) if raw else default


def claude_plugin(argv):
    known = os.path.join(_claude_dir(), "known_marketplaces.json")
    installed = os.path.join(_claude_dir(), "installed_plugins.json")
    if argv[:1] == ["marketplace"]:
        sub = argv[1] if len(argv) > 1 else ""
        data = _jload(known, {})
        if sub == "list":
            _out("Configured marketplaces:" if data else "No marketplaces configured")
            for name in data:
                _out("  ❯ %s" % name)
            return 0
        if sub == "add":
            path = argv[2]
            name = json.loads(_read(os.path.join(path, ".claude-plugin", "marketplace.json")))["name"]
            data[name] = {"source": {"source": "directory", "path": path}, "installLocation": path}
            _write(known, json.dumps(data, indent=2, sort_keys=True))
            _out("Successfully added marketplace: %s" % name)
            return 0
        if sub == "update":
            _out("Successfully updated marketplace: %s" % argv[2])
            return 0
        if sub == "remove":
            data.pop(argv[2], None)
            _write(known, json.dumps(data, indent=2, sort_keys=True))
            _out("Successfully removed marketplace: %s" % argv[2])
            return 0
        return 2
    sub = argv[0] if argv else ""
    data = _jload(installed, {"plugins": {}})
    if sub == "list":
        for pid in data["plugins"]:
            _out("  ❯ %s" % pid)
        return 0
    if sub == "install":
        data["plugins"][argv[1]] = [{"scope": "user"}]
        _write(installed, json.dumps(data, indent=2, sort_keys=True))
        _out("Successfully installed plugin: %s" % argv[1])
        return 0
    if sub == "update":
        _out("%s is at the latest version" % argv[1])
        return 0
    if sub == "uninstall":
        data["plugins"].pop(argv[1], None)
        _write(installed, json.dumps(data, indent=2, sort_keys=True))
        _out("Successfully uninstalled plugin: %s" % argv[1])
        return 0
    return 2


def handle(name, argv):
    """The exit code of a registration command, or None when argv is not one of them."""
    table = {("codex", "mcp"): codex_mcp, ("gemini", "mcp"): gemini_mcp, ("gemini", "skills"): gemini_skills,
             ("agy", "plugin"): agy_plugin, ("claude", "plugin"): claude_plugin}
    fn = table.get((name, argv[0] if argv else ""))
    return fn(argv[1:]) if fn else None
