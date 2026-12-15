"""`polycrew setup`: the guided first run after `pipx install` or `pip install`. Seven steps, each printed as "Step N of 7":
Python, the AI CLIs on this machine (installed, signed in, version, and the exact install and sign-in line of each missing
one), the `polycrew` command on the PATH, the registry, which host CLIs to connect (asked one by one), the connecting
itself (connect.py) and a short check with a "Try this next" box. `--dry-run` asks nothing and changes nothing: it
prints every file and command it would change. No key is asked for or stored. Standard library only."""
import argparse
import os
import shutil
import sys
import threading
from pathlib import Path

from . import brand, adapters, connect, core, hosts, registry

STEPS = 7


class Guide(object):
    def __init__(self, yes=False, dry=False, only=None, out=None, stdin=None):
        self.yes, self.dry = bool(yes), bool(dry)
        self.only = only
        self.out = out or sys.stdout
        self.stdin = stdin if stdin is not None else sys.stdin
        self.n = 0
        self.ctx = connect.Ctx(dry=dry, out=self.out)

    def say(self, text="", indent=2):
        self.out.write((" " * indent + text if text else "") + "\n")
        self.out.flush()

    def step(self, title):
        self.n += 1
        self.say()
        self.say("Step %d of %d: %s" % (self.n, STEPS, title), indent=0)

    def interactive(self):
        try:
            return self.stdin.isatty() and self.out.isatty()
        except (AttributeError, ValueError):
            return False

    def ask(self, question):
        """Y/n, Enter means yes. With --yes it is yes without asking; in a dry run it is never asked (and not done)."""
        if self.dry:
            self.say("%s [Y/n]  (dry run: not asked)" % question)
            return True
        if self.yes:
            self.say("%s [Y/n]  yes (--yes)" % question)
            return True
        if not self.interactive():
            self.say("%s [Y/n]  not asked: this is not a terminal (run with --yes, or `%s connect HOST` later)" % (question, brand.COMMAND))
            return False
        self.out.write("  %s [Y/n] " % question)
        self.out.flush()
        try:
            answer = self.stdin.readline()
        except (OSError, ValueError):
            answer = ""
        if not answer:
            self.say("no answer: skipped")
            return False
        return answer.strip().lower() in ("", "y", "yes")


# ------------------------------------------------------------------------------------------------------- the steps
def _python(g):
    g.step("Python")
    v = sys.version_info
    ok = v >= (3, 9)
    g.say("%s  Python %d.%d.%d at %s%s" % ("ok " if ok else "FIX", v[0], v[1], v[2], core.short(sys.executable),
                                           "" if ok else " (3.9 or newer is needed: install it, then run this again)"))
    return ok


def _probe_all(cfg):
    found = {}

    def one(target):
        try:
            found[target] = adapters.get(target, cfg).probe()
        except Exception as e:                                   # one broken CLI must not hide the others
            found[target] = {"installed": False, "error": "%s: %s" % (type(e).__name__, e)}
    threads = [threading.Thread(target=one, args=(t,)) for t in adapters.names()]
    for t in threads:
        t.daemon = True
        t.start()
    for t in threads:
        t.join(60)
    return found


def _clis(g, cfg):
    g.step("Finding the AI CLIs on this machine")
    probes = _probe_all(cfg)
    present = {}
    for host in connect.HOST_ORDER:
        target = connect.INFO[host]["target"]
        label = connect.INFO[host]["label"]
        p = probes.get(target) or {}
        if p.get("installed"):
            sign = {"ok": "signed in", "no": "SIGNED OUT"}.get(p.get("auth"), "sign-in not checked")
            g.say("ok   %-22s %s, %s, %s" % (label, p.get("version") or "version unknown", sign, p.get("path") or ""))
            if p.get("auth") == "no":
                g.say("       to sign in: %s" % hosts.signin_hint(target))
            present[host] = p
        else:
            g.say("--   %-22s not installed" % label)
            g.say("       to get it: %s" % hosts.install_hint(target))
            g.say("       then sign in: %s" % hosts.signin_hint(target))
    if not present:
        g.say("No AI CLI was found. Install at least one of the above, sign in, and run `%s setup` again." % brand.COMMAND)
    return present


def _rc_file():
    shell = os.path.basename(os.environ.get("SHELL") or "")
    home = Path.home()
    if shell == "zsh":
        return Path(os.environ.get("ZDOTDIR") or home) / ".zshrc", None
    if shell == "bash":
        return home / (".bash_profile" if sys.platform == "darwin" else ".bashrc"), None
    if shell == "fish":
        return None, "fish_add_path %s"
    return None, None


def _on_path(folder):
    real = os.path.realpath(folder)
    return any(os.path.realpath(p) == real for p in (os.environ.get("PATH") or "").split(os.pathsep) if p)


def _path_line(folder):
    home = str(Path.home())
    f = str(folder)
    if f == home or f.startswith(home + os.sep):
        return 'export PATH="$HOME%s:$PATH"' % f[len(home):]
    return 'export PATH="%s:$PATH"' % f


def _command_on_path(g):
    g.step("The %s command on your PATH" % brand.COMMAND)
    launcher = core.launcher()
    seen = shutil.which(brand.COMMAND)
    if seen:
        g.say("ok   %s is on your PATH: %s" % (brand.COMMAND, core.short(seen)))
        return
    if not launcher:
        g.say("%s was not found on the PATH and this run has no launcher file (it was started as `python -m`). "
              "Install it with `pipx install %s`." % (brand.COMMAND, brand.PACKAGE))
        return
    folder = Path(launcher).parent
    clone = Path(launcher) == core.ROOT / "bin" / brand.COMMAND
    if clone:                                                   # a clone: a link in ~/.local/bin, as setup.sh makes
        folder = Path.home() / ".local" / "bin"
        link = folder / brand.COMMAND
        if link.is_symlink() and os.readlink(str(link)) == launcher:
            g.say("ok   %s already links to this checkout" % core.short(link))
        elif link.exists() or link.is_symlink():
            g.say("%s already belongs to another installation. Keep it, or move it yourself, then run this again." % core.short(link))
            return
        elif g.dry:
            g.say("would link   %s -> %s" % (core.short(link), core.short(launcher)))
        else:
            folder.mkdir(parents=True, exist_ok=True)
            link.symlink_to(launcher)
            g.say("linked       %s -> %s" % (core.short(link), core.short(launcher)))
    if _on_path(folder):
        g.say("ok   %s is on your PATH" % core.short(folder))
        return
    line = _path_line(folder)
    rc, fish = _rc_file()
    g.say("%s is not on your PATH yet, so a new terminal would not find `%s`." % (core.short(folder), brand.COMMAND))
    if rc is None:
        g.say("add this to your shell's start-up file:  %s" % (fish % folder if fish else line))
        return
    existing = rc.read_text(encoding="utf-8", errors="replace") if rc.exists() else ""
    if line in existing:
        g.say("ok   %s already adds it (open a new terminal)" % core.short(rc))
        return
    if g.ask("Add %s to your PATH in %s?" % (core.short(folder), core.short(rc))):
        if g.dry:
            g.say("would add to %s:  %s" % (core.short(rc), line))
        else:
            with open(str(rc), "a", encoding="utf-8") as f:
                f.write(("" if existing.endswith("\n") or not existing else "\n") + "\n# added by `%s setup`\n%s\n" % (brand.COMMAND, line))
            g.say("added to %s:  %s  (open a new terminal)" % (core.short(rc), line))
    else:
        g.say("skipped. To do it yourself, add this to %s:  %s" % (core.short(rc), line))


def _registry(g, cfg):
    g.step("Reading every CLI into the registry")
    if g.dry:
        g.say("would run  %s status --refresh (versions, sign-in, models, limits of each CLI; writes only %s)" % (
            brand.COMMAND, core.short(brand.default_home())))
        return None
    snap = registry.snapshot(refresh=True)
    ready = [n for n, e in snap["targets"].items() if e.get("ready")]
    g.say("ok   %d of %d CLIs ready now%s" % (len(ready), len(snap["targets"]), (": " + ", ".join(ready)) if ready else ""))
    return snap


def _choose(g, present):
    g.step("Which CLIs should use %s" % brand.NAME)
    wanted = list(connect.HOST_ORDER)
    if g.only:
        wanted = [h for h in connect.HOST_ORDER if h in g.only]
    chosen = []
    for host in wanted:
        if host not in present:
            if g.only:
                g.say("%s is not installed: skipped (its install line is in step 2)" % connect.INFO[host]["label"])
            continue
        info = connect.INFO[host]
        q = "Connect %s to %s?%s" % (brand.COMMAND, info["label"], "" if info["tested"] else " (experimental)")
        if g.ask(q):
            chosen.append(host)
    if not chosen:
        g.say("Nothing to connect. Later: `%s connect HOST` (claude, codex, gemini, antigravity, or all)." % brand.COMMAND)
    return chosen


def _connect(g, chosen):
    g.step("Connecting")
    results = []
    if not chosen:
        g.say("nothing chosen")
        return results
    for host in chosen:
        results.append(connect.connect_host(host, g.ctx))
    return results


ASK = "Use the polycrew tools: which AI CLIs are ready, and how much limit is left?"
PROMPTS = {
    "claude": ("Claude Code", "open a new chat and ask:", "how much limit is left on each of my AI CLIs?"),
    "codex": ("Codex", "open a new session and ask:", ASK),
    "gemini": ("Gemini CLI", "open a new session and ask:", ASK),
    "antigravity": ("Antigravity, signed in", "open a new session and ask:", ASK),
}


def _box(lines):
    width = max(len(x) for x in lines)
    edge = "+" + "-" * (width + 2) + "+"
    return [edge] + ["| " + x.ljust(width) + " |" for x in lines] + [edge]


def _finish(g, results, snap):
    g.step("Check, and what to try next")
    if g.dry:
        g.say("would run  %s doctor (the short table of what is ready)" % brand.COMMAND)
    else:
        from . import cli
        code = cli.cmd_doctor(argparse.Namespace(json=False), snapshot=snap)
        if code:
            g.say("Rows marked FIX above say what is missing; the install lines are in step 2.")
    done = [r["host"] for r in results if r["status"] == "connected"]
    lines = ["Try this next" + ("  (what would be connected)" if g.dry else ""), ""]
    lines.append("In a terminal:  %s status" % brand.COMMAND)
    for host in done:
        name, how, ask = PROMPTS[host]
        lines.append("In %s, %s" % (name, how))
        lines.append('    "%s"' % ask)
    if not done:
        lines.append("Connect a host:  %s connect claude   (or codex, gemini, antigravity, all)" % brand.COMMAND)
    g.say()
    for row in _box(lines):
        g.say(row, indent=0)
    exp = [h for h in done if not connect.INFO[h]["tested"]]
    if exp:
        g.say("Experimental: %s. %s registered, but a model round trip from %s is not proven yet." % (
            ", ".join(connect.INFO[h]["label"] for h in exp), "They are" if len(exp) > 1 else "It is",
            "each" if len(exp) > 1 else "it"), indent=0)


def run(only=None, yes=False, dry=False, out=None, stdin=None):
    with connect.no_trace(dry):
        return _run(only, yes, dry, out, stdin)


def _run(only, yes, dry, out, stdin):
    g = Guide(yes=yes, dry=dry, only=only, out=out, stdin=stdin)
    g.say("%s setup%s" % (brand.NAME, " (dry run: nothing is changed)" if dry else ""), indent=0)
    g.say("It checks Python, finds your AI CLIs, and lets them use the bridge. It never asks for or stores a key.")
    if not _python(g):
        return 2
    cfg = core.config()
    present = _clis(g, cfg)
    _command_on_path(g)
    snap = _registry(g, cfg)
    chosen = _choose(g, present)
    results = _connect(g, chosen)
    _finish(g, results, snap)
    return 1 if any(r["status"] == "failed" for r in results) else 0
