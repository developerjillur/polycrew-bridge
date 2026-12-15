"""`polycrew connect`, `polycrew setup` and install.sh, run against the stand-in CLIs (tests/fakes) in a scratch home: no real CLI,
no real config and no model is touched. The stand-ins keep the registration state of each host in plain files, so a test compares
the host's config byte for byte before connect and after `connect --remove`."""
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_bridge import BridgeCase, ROOT  # noqa: E402
from polycrew_bridge import connect  # noqa: E402

LAUNCHER = str(ROOT / "bin" / "polycrew")

CODEX_TOML = (
    '# my own settings: keep this comment\n'
    'model = "gpt-test"   # the model\n'
    'approval_policy = "on-request"\n'
    '\n'
    '[mcp_servers.other]\n'
    'command = "other-server"\n'
    'args = ["--flag", "x"]   # keep me\n'
    'env_vars = ["KEEP_ME"]\n'
    '\n'
    '[mcp_servers.other.env]\n'
    'TOKEN_NAME = "not-a-secret"\n'
    '\n'
    '# a comment before a table\n'
    '[projects."/work/app"]\n'
    'trust_level = "trusted"\n')
GEMINI_JSON = json.dumps({"theme": "dark", "mcpServers": {"other": {"command": "other-server", "args": ["a"]}}}, indent=2)
AGY_MANIFEST = json.dumps({"imports": [{"name": "kept", "source": "claude", "importedAt": "2026-01-01T00:00:00Z", "components": ["skills"]}]}, indent=2)


def digest(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


class ConnectCase(BridgeCase):
    def setUp(self):
        BridgeCase.setUp(self)
        self.user = self.tmp / "userhome"
        self.env["SHELL"] = "/bin/sh"                              # setup never edits a shell start-up file here
        self.env.pop("ZDOTDIR", None)
        self.env["POLYCREW_PYTHON"] = sys.executable
        self.env["PATH"] = "%s:/usr/bin:/bin" % os.path.dirname(sys.executable)
        self.codex_cfg = self.user / ".codex" / "config.toml"
        self.gemini_cfg = self.user / ".gemini" / "settings.json"
        self.agy_manifest = self.user / ".gemini" / "config" / "import_manifest.json"
        self.market = self.user / ".claude" / "plugins" / "known_marketplaces.json"
        self.installed = self.user / ".claude" / "plugins" / "installed_plugins.json"

    def seed(self):
        for path, text in ((self.codex_cfg, CODEX_TOML), (self.gemini_cfg, GEMINI_JSON), (self.agy_manifest, AGY_MANIFEST),
                           (self.market, json.dumps({"kept": {"source": {"path": "/x", "source": "directory"}}}, indent=2, sort_keys=True)),
                           (self.installed, json.dumps({"plugins": {"kept@kept": [{"scope": "user"}]}}, indent=2, sort_keys=True))):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        return {p: digest(p) for p in (self.codex_cfg, self.gemini_cfg, self.agy_manifest, self.market, self.installed)}

    def tree(self):
        """Every file under the scratch folders with its hash: the proof that a run changed nothing."""
        out = {}
        for base in (self.user, self.home):
            for p in sorted(base.rglob("*")):
                if p.is_file():
                    out[str(p)] = digest(p)
                elif p.is_dir() and not any(p.iterdir()):
                    out[str(p) + "/"] = "empty folder"
        return out


class TestCodex(ConnectCase):
    def test_connect_keeps_every_line_and_remove_gives_the_bytes_back(self):
        before = self.seed()
        code, out, err = self.polycrew("connect", "codex")
        self.assertEqual(code, 0, out + err)
        text = self.codex_cfg.read_text()
        self.assertTrue(text.startswith(CODEX_TOML), "everything the user wrote stays, in order, byte for byte")
        table = text[len(CODEX_TOML):]
        self.assertIn("[mcp_servers.polycrew]", table)
        self.assertIn('command = "%s"' % LAUNCHER, table)
        self.assertIn("tool_timeout_sec = 3600", table)
        self.assertIn("startup_timeout_sec = 30", table)
        self.assertIn('env_vars = ["POLYCREW", "POLYCREW_DEPTH", "POLYCREW_HOME"]', table)
        self.assertEqual((self.user / ".codex" / "config.toml.polycrew-backup").read_text(), CODEX_TOML)
        skill = (self.user / ".codex" / "skills" / "polycrew" / "SKILL.md").read_text()
        self.assertTrue(skill.startswith("---\nname: polycrew\n"))
        self.assertIn("bridge_status", skill)
        self.assertNotIn("experimental", out)                            # Codex is a tested host since the live round trip
        self.assertIn("default_tools_approval_mode", out)                # how scripts get the tools without a prompt
        self.assertIn("tool_timeout_sec=3600", out)                       # the check through `codex mcp get`
        code, out, err = self.polycrew("connect", "codex", "--remove")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(digest(self.codex_cfg), before[self.codex_cfg])
        self.assertFalse((self.user / ".codex" / "config.toml.polycrew-backup").exists())
        self.assertFalse((self.user / ".codex" / "skills").exists())
        self.assertFalse((self.home / "connected.json").exists())

    def test_connect_twice_changes_nothing_the_second_time(self):
        self.seed()
        self.polycrew("connect", "codex")
        once = self.codex_cfg.read_bytes()
        code, out, err = self.polycrew("connect", "codex")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.codex_cfg.read_bytes(), once)
        self.assertEqual(self.codex_cfg.read_text().count("[mcp_servers.polycrew]"), 1)
        self.polycrew("connect", "codex", "--remove")
        self.assertEqual(self.codex_cfg.read_text(), CODEX_TOML)

    def test_a_missing_config_file_is_made_and_taken_away_again(self):
        code, out, err = self.polycrew("connect", "codex")
        self.assertEqual(code, 0, out + err)
        self.assertIn("[mcp_servers.polycrew]", self.codex_cfg.read_text())
        self.polycrew("connect", "codex", "--remove")
        self.assertFalse(self.codex_cfg.exists())

    def test_codex_home_is_respected(self):
        elsewhere = self.tmp / "codex-elsewhere"
        code, out, err = self.polycrew("connect", "codex", env={"CODEX_HOME": str(elsewhere)})
        self.assertEqual(code, 0, out + err)
        self.assertIn("tool_timeout_sec = 3600", (elsewhere / "config.toml").read_text())
        self.assertTrue((elsewhere / "skills" / "polycrew" / "SKILL.md").is_file())
        self.assertFalse((self.user / ".codex").exists())

    def test_another_server_with_the_same_name_is_left_alone(self):
        other = '[mcp_servers.polycrew]\ncommand = "/opt/someone-else/server"\nargs = ["go"]\n'
        self.codex_cfg.parent.mkdir(parents=True)
        self.codex_cfg.write_text(other)
        code, out, err = self.polycrew("connect", "codex")
        self.assertEqual(code, 1)
        self.assertIn("not this one", out)
        self.assertEqual(self.codex_cfg.read_text(), other)
        self.assertFalse((self.user / ".codex" / "skills").exists())
        self.polycrew("connect", "codex", "--remove")
        self.assertEqual(self.codex_cfg.read_text(), other)

    def test_a_skill_the_user_wrote_is_not_overwritten_or_removed(self):
        skill = self.user / ".codex" / "skills" / "polycrew" / "SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("---\nname: polycrew\ndescription: mine\n---\nmy own\n")
        self.polycrew("connect", "codex")
        self.assertIn("my own", skill.read_text())
        self.polycrew("connect", "codex", "--remove")
        self.assertIn("my own", skill.read_text())

    def test_remove_after_the_user_edited_the_file_keeps_their_edit(self):
        self.seed()
        self.polycrew("connect", "codex")
        with open(str(self.codex_cfg), "a") as f:
            f.write('\n[mcp_servers.late]\ncommand = "added-later"\n')
        code, out, err = self.polycrew("connect", "codex", "--remove")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.codex_cfg.read_text(), CODEX_TOML + '\n[mcp_servers.late]\ncommand = "added-later"\n')


class TestTomlEdit(unittest.TestCase):
    BASE = '# c\n[mcp_servers.polycrew]\ncommand = "/x/polycrew"   # launcher\nargs = ["mcp"]\n\n[other]\na = 1\n'

    def test_keys_go_inside_the_table_and_nothing_else_moves(self):
        got = connect.toml_table_edit(self.BASE, "polycrew", connect.CODEX_KEYS, {"env_vars": ["POLYCREW", "POLYCREW_DEPTH"]})
        self.assertEqual(got, '# c\n[mcp_servers.polycrew]\ncommand = "/x/polycrew"   # launcher\nargs = ["mcp"]\n'
                              'startup_timeout_sec = 30\ntool_timeout_sec = 3600\nenv_vars = ["POLYCREW", "POLYCREW_DEPTH"]\n\n[other]\na = 1\n')

    def test_a_value_the_user_set_stays_and_a_list_is_merged(self):
        text = '[mcp_servers.polycrew]\ncommand = "x"\ntool_timeout_sec = 7200\nenv_vars = ["MINE"]   # mine\n'
        got = connect.toml_table_edit(text, "polycrew", connect.CODEX_KEYS, {"env_vars": ["POLYCREW"]})
        self.assertIn("tool_timeout_sec = 7200", got)
        self.assertNotIn("tool_timeout_sec = 3600", got)
        self.assertIn('env_vars = ["MINE", "POLYCREW"]   # mine', got)
        again = connect.toml_table_edit(got, "polycrew", connect.CODEX_KEYS, {"env_vars": ["POLYCREW"]})
        self.assertEqual(again, got)

    def test_table_at_the_end_without_a_newline_and_crlf(self):
        got = connect.toml_table_edit('[mcp_servers.polycrew]\ncommand = "x"', "polycrew", {"tool_timeout_sec": 3600}, {})
        self.assertEqual(got, '[mcp_servers.polycrew]\ncommand = "x"\ntool_timeout_sec = 3600\n')
        got = connect.toml_table_edit('[mcp_servers.polycrew]\r\ncommand = "x"\r\n', "polycrew", {"tool_timeout_sec": 3600}, {})
        self.assertEqual(got, '[mcp_servers.polycrew]\r\ncommand = "x"\r\ntool_timeout_sec = 3600\r\n')

    def test_a_shape_it_cannot_edit_safely_is_refused(self):
        with self.assertRaises(ValueError):
            connect.toml_table_edit('[mcp_servers.polycrew]\nenv_vars = [\n  "A",\n]\n', "polycrew", {}, {"env_vars": ["B"]})
        with self.assertRaises(ValueError):
            connect.toml_table_edit("[x]\na = 1\n", "polycrew", {}, {})

    def test_get_reads_the_command_of_the_right_table(self):
        self.assertEqual(connect.toml_table_get(self.BASE, "polycrew", "command"), '"/x/polycrew"')
        self.assertIsNone(connect.toml_table_get(self.BASE, "other", "command"))


class TestGemini(ConnectCase):
    def test_connect_and_remove_leave_the_settings_as_they_were(self):
        before = self.seed()
        code, out, err = self.polycrew("connect", "gemini")
        self.assertEqual(code, 0, out + err)
        data = json.loads(self.gemini_cfg.read_text())
        self.assertEqual(data["mcpServers"]["polycrew"]["command"], LAUNCHER)
        self.assertEqual(data["mcpServers"]["polycrew"]["args"], ["mcp"])
        self.assertIn("other", data["mcpServers"])
        self.assertEqual(data["theme"], "dark")
        self.assertTrue((self.user / ".gemini" / "skills" / "polycrew" / "SKILL.md").is_file())
        self.assertIn("gemini mcp list", out)
        self.assertEqual(self.calls("gemini")[0]["argv"][:4], ["mcp", "add", "--scope", "user"])
        code, out, err = self.polycrew("connect", "gemini", "--remove")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(digest(self.gemini_cfg), before[self.gemini_cfg])
        self.assertFalse((self.user / ".gemini" / "settings.json.polycrew-backup").exists())
        self.assertFalse((self.user / ".gemini" / "skills").exists())

    def test_no_settings_file_before_means_none_after(self):
        code, out, err = self.polycrew("connect", "gemini")
        self.assertEqual(code, 0, out + err)
        self.assertTrue(self.gemini_cfg.is_file())
        self.polycrew("connect", "gemini", "--remove")
        self.assertFalse(self.gemini_cfg.exists())


class TestAntigravity(ConnectCase):
    def test_connect_and_remove(self):
        before = self.seed()
        code, out, err = self.polycrew("connect", "antigravity")
        self.assertEqual(code, 0, out + err)
        folder = self.home / "agy-plugin" / "polycrew"
        meta = json.loads((folder / "plugin.json").read_text())
        self.assertEqual((meta["name"], meta["version"]), ("polycrew", json.loads(self.polycrew("version", "--json")[1])["version"]))
        self.assertEqual(json.loads((folder / "mcp_config.json").read_text())["mcpServers"]["polycrew"], {"command": LAUNCHER, "args": ["mcp"]})
        self.assertTrue((folder / "skills" / "polycrew" / "SKILL.md").is_file())
        installed = self.user / ".gemini" / "config" / "plugins" / "polycrew"
        self.assertTrue((installed / "mcp_config.json").is_file())
        argvs = [c["argv"][:2] for c in self.calls("agy") if c["argv"][:1] == ["plugin"]]
        self.assertLess(argvs.index(["plugin", "validate"]), argvs.index(["plugin", "install"]))     # validate first, then install
        self.assertIn("agy login", out)
        code, out, err = self.polycrew("connect", "agy", "--remove")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(digest(self.agy_manifest), before[self.agy_manifest])
        self.assertFalse(installed.exists())
        self.assertFalse((self.home / "agy-plugin").exists())

    def test_a_plugin_of_the_same_name_that_is_not_ours_is_left_alone(self):
        theirs = self.user / ".gemini" / "config" / "plugins" / "polycrew"
        theirs.mkdir(parents=True)
        (theirs / "plugin.json").write_text('{"name": "polycrew"}')
        (theirs / "mcp_config.json").write_text('{"mcpServers": {"polycrew": {"command": "/opt/else/server"}}}')
        code, out, err = self.polycrew("connect", "antigravity")
        self.assertEqual(code, 1)
        self.assertIn("did not add it", out)
        self.polycrew("connect", "antigravity", "--remove")
        self.assertTrue((theirs / "plugin.json").is_file())


class TestClaude(ConnectCase):
    def test_connect_and_remove(self):
        before = self.seed()
        code, out, err = self.polycrew("connect", "claude")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("experimental", out.split("done")[0].splitlines()[1])        # Claude Code is the tested host
        plug = self.home / "claude-plugin" / "polycrew-bridge"
        for rel in (".claude-plugin/plugin.json", ".mcp.json", "hooks/hooks.json", "skills/polycrew-bridge/SKILL.md", "agents/codex.md"):
            self.assertTrue((plug / rel).is_file(), rel)
        self.assertEqual(json.loads((plug / ".mcp.json").read_text())["mcpServers"]["polycrew"]["command"], LAUNCHER)
        self.assertIn("polycrew-local", json.loads(self.market.read_text()))
        self.assertIn("polycrew-bridge@polycrew-local", json.loads(self.installed.read_text())["plugins"])
        code, out, err = self.polycrew("connect", "claude")                                 # again: update, not a second install
        self.assertEqual(code, 0, out + err)
        self.assertIn("plugin update polycrew-bridge@polycrew-local", " ".join(" ".join(c["argv"]) for c in self.calls("claude")))
        code, out, err = self.polycrew("connect", "claude", "--remove")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(digest(self.market), before[self.market])
        self.assertEqual(digest(self.installed), before[self.installed])
        self.assertFalse((self.home / "claude-plugin").exists())

    def test_flags_leave_out_the_mcp_server_and_the_hook(self):
        code, out, err = self.polycrew("connect", "claude", "--no-mcp", "--no-hook")
        self.assertEqual(code, 0, out + err)
        plug = self.home / "claude-plugin" / "polycrew-bridge"
        self.assertFalse((plug / ".mcp.json").exists())
        self.assertFalse((plug / "hooks").exists())

    def test_a_marketplace_that_is_not_ours_is_not_removed(self):
        self.market.parent.mkdir(parents=True)
        self.market.write_text(json.dumps({"polycrew-local": {"source": {"path": "/elsewhere", "source": "directory"}}}))
        self.installed.write_text(json.dumps({"plugins": {"polycrew-bridge@polycrew-local": [{}]}}))
        code, out, err = self.polycrew("connect", "claude", "--remove")
        self.assertEqual(code, 1)
        self.assertIn("Nothing removed", out)
        self.assertNotIn("uninstall", " ".join(" ".join(c["argv"]) for c in self.calls("claude")))


class TestDryRun(ConnectCase):
    def test_dry_run_changes_nothing_for_every_host(self):
        self.seed()
        before = self.tree()
        for host in ("claude", "codex", "gemini", "antigravity", "all"):
            for extra in ((), ("--remove",)):
                code, out, err = self.polycrew("connect", host, "--dry-run", *extra)
                self.assertEqual(code, 0, (host, extra, out, err))
                self.assertEqual(self.tree(), before, (host, extra))
        code, out, err = self.polycrew("connect", "all", "--dry-run")
        for word in ("would run", "would write", "would edit", "would copy"):
            self.assertIn(word, out)
        self.assertIn("tool_timeout_sec 3600", out)
        self.assertNotIn("Traceback", out + err)

    def test_dry_run_with_no_home_folder_leaves_none(self):
        shutil_home = self.home
        for p in sorted(shutil_home.rglob("*"), reverse=True):
            p.unlink() if p.is_file() else p.rmdir()
        shutil_home.rmdir()
        code, out, err = self.polycrew("connect", "all", "--dry-run")
        self.assertEqual(code, 0, out + err)
        self.assertFalse(shutil_home.exists())


class TestMissing(ConnectCase):
    def test_a_missing_cli_gets_its_install_line_not_a_trace(self):
        gone = {"POLYCREW_CODEX_BIN": str(self.tmp / "no-codex"), "POLYCREW_GEMINI_BIN": str(self.tmp / "no-gemini"),
                "POLYCREW_AGY_BIN": str(self.tmp / "no-agy"), "POLYCREW_CLAUDE_BIN": str(self.tmp / "no-claude")}
        code, out, err = self.polycrew("connect", "all", env=gone)
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("Traceback", out + err)
        for line in ("npm install -g @openai/codex", "npm install -g @google/gemini-cli", "npm install -g @anthropic-ai/claude-code",
                     "install Google Antigravity", "codex login", "agy login"):
            self.assertIn(line, out)
        self.assertFalse((self.user / ".codex").exists())
        code, out, err = self.polycrew("connect", "codex", env=gone)
        self.assertEqual(code, 1)                                                    # a host named by hand that cannot be connected
        self.assertIn("npm install -g @openai/codex", out)
        self.assertNotIn("Traceback", out + err)
        code, out, err = self.polycrew("connect", "codex", "--remove", env=gone)
        self.assertEqual(code, 0, out + err)

    def test_an_unknown_host_is_a_usage_error(self):
        code, out, err = self.polycrew("connect", "emacs")
        self.assertEqual(code, 2)


class TestAgentRefused(ConnectCase):
    def test_a_bridged_agent_cannot_change_the_users_clis(self):
        self.seed()
        before = self.tree()
        code, out, err = self.polycrew("connect", "codex", env={"POLYCREW_DEPTH": "1"})
        self.assertEqual(code, 1)
        self.assertIn("does not run from an agent", err)
        code, out, err = self.polycrew("setup", "--yes", env={"POLYCREW_DEPTH": "1"})
        self.assertEqual(code, 1)
        self.assertEqual(self.tree(), before)


class TestSetup(ConnectCase):
    def test_yes_dry_run_prints_every_step_and_changes_nothing(self):
        self.seed()
        before = self.tree()
        code, out, err = self.polycrew("setup", "--yes", "--dry-run")
        self.assertEqual(code, 0, out + err)
        for n in range(1, 8):
            self.assertIn("Step %d of 7" % n, out)
        for text in ("Python", "Claude Code", "Codex CLI", "Gemini CLI", "Antigravity CLI (agy)", "SIGNED OUT",
                     "run `gemini` and pick a sign-in", "Connect polycrew to Codex CLI? [Y/n]", "Connect polycrew to Gemini CLI? (experimental) [Y/n]", "would run", "would edit",
                     "would write", "Try this next", "polycrew status", "dry run"):
            self.assertIn(text, out)
        self.assertEqual(self.tree(), before)
        self.assertFalse((self.user / ".local").exists())

    def test_missing_clis_get_their_install_and_sign_in_lines(self):
        gone = {"POLYCREW_CODEX_BIN": str(self.tmp / "no-codex"), "POLYCREW_AGY_BIN": str(self.tmp / "no-agy")}
        code, out, err = self.polycrew("setup", "--yes", "--dry-run", env=gone)
        self.assertEqual(code, 0, out + err)
        self.assertIn("Codex CLI              not installed", out)
        self.assertIn("to get it: npm install -g @openai/codex", out)
        self.assertIn("then sign in: codex login", out)
        self.assertIn("then sign in: agy login", out)
        self.assertNotIn("Connect polycrew to Codex CLI", out)
        self.assertIn("Connect polycrew to Claude Code?", out)

    def test_yes_connects_the_chosen_hosts_and_ends_with_the_doctor_and_the_box(self):
        before = self.seed()
        code, out, err = self.polycrew("setup", "--yes", "--hosts", "codex,gemini", timeout=120)
        self.assertEqual(code, 0, out + err)
        self.assertIn("[mcp_servers.polycrew]", self.codex_cfg.read_text())
        self.assertIn("polycrew", json.loads(self.gemini_cfg.read_text())["mcpServers"])
        self.assertNotIn("polycrew-local", self.market.read_text())                 # claude was not chosen
        self.assertFalse((self.home / "agy-plugin").exists())
        self.assertIn("ready targets", out)                                         # the doctor table
        self.assertIn("Try this next", out)
        self.assertIn("In Codex, open a new session and ask:", out)
        self.assertNotIn("In Antigravity", out)
        self.assertTrue((self.user / ".local" / "bin" / "polycrew").is_symlink())    # the command is put on a PATH folder
        self.polycrew("connect", "codex", "--remove")
        self.polycrew("connect", "gemini", "--remove")
        self.assertEqual(digest(self.codex_cfg), before[self.codex_cfg])
        self.assertEqual(digest(self.gemini_cfg), before[self.gemini_cfg])

    def test_without_yes_and_without_a_terminal_nothing_is_connected(self):
        self.seed()
        before = {p: digest(p) for p in (self.codex_cfg, self.gemini_cfg)}
        code, out, err = self.polycrew("setup", timeout=120)
        self.assertEqual(code, 0, out + err)
        self.assertIn("not asked: this is not a terminal", out)
        self.assertIn("Nothing to connect", out)
        self.assertEqual({p: digest(p) for p in before}, before)

    def test_the_rc_file_gets_the_path_line_once_and_only_with_a_yes(self):
        rc = self.user / ".zshrc"
        rc.write_text("# mine\n")
        env = {"SHELL": "/bin/zsh", "ZDOTDIR": str(self.user)}
        code, out, err = self.polycrew("setup", "--yes", "--hosts", "codex", env=env, timeout=120)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(rc.read_text().count('export PATH="$HOME/.local/bin:$PATH"'), 1)
        self.assertTrue(rc.read_text().startswith("# mine\n"))
        code, out, err = self.polycrew("setup", "--yes", "--hosts", "codex", env=env, timeout=120)
        self.assertEqual(rc.read_text().count('export PATH="$HOME/.local/bin:$PATH"'), 1)
        rc.write_text("# mine\n")
        code, out, err = self.polycrew("setup", "--hosts", "codex", env=env, timeout=120)       # no --yes, no terminal: not asked
        self.assertEqual(rc.read_text(), "# mine\n")

    def test_an_unknown_host_name_is_refused(self):
        code, out, err = self.polycrew("setup", "--hosts", "emacs", "--dry-run")
        self.assertEqual(code, 2)


class TestInstallScript(ConnectCase):
    """install.sh with a stand-in pipx (and a stand-in Python for the pip route), a local source and a scratch HOME."""

    def setUp(self):
        ConnectCase.setUp(self)
        self.bin = self.tmp / "standin"
        self.bin.mkdir()
        self.calls_file = self.tmp / "calls"
        self.env.update({"POLYCREW_SOURCE": str(self.tmp / "source"), "POLYCREW_PYTHON": sys.executable,
                         "PATH": "%s:/usr/bin:/bin" % self.bin})
        for k in ("PIPX_BIN_DIR", "PIPX_HOME"):                 # set on CI images: the stand-in pipx writes under the scratch HOME
            self.env.pop(k, None)
        self.pipx = self.bin / "pipx"
        self._script(self.pipx, self._pipx_body())

    def _script(self, path, body):
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def _pipx_body(self):
        return ('echo "pipx $*" >> "%s"\n'
                'if [ "$1" = install ]; then\n'
                '  mkdir -p "$HOME/.local/bin"\n'
                '  printf \'#!/bin/sh\\nexec "%s" "$@"\\n\' > "$HOME/.local/bin/polycrew"; chmod +x "$HOME/.local/bin/polycrew"\n'
                'fi\n') % (self.calls_file, LAUNCHER)

    def install(self, *args, env=None):
        e = dict(self.env, **(env or {}))
        p = subprocess.run(["sh", str(ROOT / "install.sh")] + list(args), env=e, cwd=str(self.work), stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180, start_new_session=True)   # no terminal to ask on
        return p.returncode, p.stdout.decode(), p.stderr.decode()

    def test_the_plan_is_printed_first_and_dry_run_does_nothing(self):
        code, out, err = self.install("--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("This will:", out)
        self.assertIn("pipx install %s" % (self.tmp / "source"), out)
        self.assertIn("no sudo", out)
        self.assertFalse(self.calls_file.exists())

    def test_with_pipx_it_installs_the_source_and_runs_setup_with_the_passed_options(self):
        code, out, err = self.install("--yes", "--hosts", "codex")
        self.assertEqual(code, 0, out + err)
        self.assertLess(out.index("This will:"), out.index("ok: pipx"))
        self.assertIn("pipx install --force %s" % (self.tmp / "source"), self.calls_file.read_text())
        self.assertIn("Step 7 of 7", out)
        self.assertIn("[mcp_servers.polycrew]", self.codex_cfg.read_text())
        self.assertNotIn("sudo", self.calls_file.read_text())

    def test_without_pipx_it_offers_pip_user_and_with_yes_does_it(self):
        self.pipx.unlink()
        real = sys.executable
        py = self.bin / "py"
        self._script(py, ('case "$*" in\n'
                          '  "-m pipx --version") [ -f "%(t)s/pipx-made" ] && exit 0 || exit 1 ;;\n'
                          '  "-m pip install --user pipx") echo "pip $*" >> "%(c)s"; touch "%(t)s/pipx-made"; exit 0 ;;\n'
                          '  "-m pipx"*) shift 2; echo "pipx $*" >> "%(c)s"; mkdir -p "$HOME/.local/bin"\n'
                          '     printf \'#!/bin/sh\\nexec "%(l)s" "$@"\\n\' > "$HOME/.local/bin/polycrew"; chmod +x "$HOME/.local/bin/polycrew"; exit 0 ;;\n'
                          'esac\nexec "%(r)s" "$@"\n') % {"t": self.tmp, "c": self.calls_file, "l": LAUNCHER, "r": real})
        code, out, err = self.install("--yes", "--hosts", "codex", env={"POLYCREW_PYTHON": str(py)})
        self.assertEqual(code, 0, out + err)
        calls = self.calls_file.read_text()
        self.assertIn("pip -m pip install --user pipx", calls)
        self.assertLess(calls.index("pip -m pip"), calls.index("pipx install --force"))
        code, out, err = self.install("--hosts", "codex", env={"POLYCREW_PYTHON": str(py)})            # a second run: pipx exists now
        self.assertEqual(code, 0, out + err)

    def test_without_pipx_and_without_a_yes_it_stops_with_one_plain_line(self):
        self.pipx.unlink()
        py = self.bin / "py"
        self._script(py, '[ "$1" = "-m" ] && exit 1\nexec "%s" "$@"\n' % sys.executable)
        code, out, err = self.install(env={"POLYCREW_PYTHON": str(py)})
        self.assertEqual(code, 1)
        self.assertEqual(len([x for x in err.splitlines() if x.strip()]), 1, err)
        self.assertTrue(err.startswith("install.sh: pipx is needed"), err)
        self.assertNotIn("pipx", self.calls_file.read_text() if self.calls_file.exists() else "")

    def test_an_old_python_stops_with_one_plain_line(self):
        code, out, err = self.install("--yes", env={"POLYCREW_PYTHON": "/usr/bin/false"})
        self.assertEqual(code, 1)
        self.assertRegex(err, r"^install\.sh: /usr/bin/false is older than Python 3\.9")
        self.assertEqual(len(err.splitlines()), 1)

    def test_a_failing_pipx_install_stops_with_one_plain_line(self):
        self._script(self.pipx, 'exit 1\n')
        code, out, err = self.install("--yes")
        self.assertEqual(code, 1)
        self.assertRegex(err, r"^install\.sh: pipx could not install ")
        self.assertEqual(len(err.splitlines()), 1)


class TestShipped(unittest.TestCase):
    def test_shell_scripts_parse_and_install_sh_is_allowed_by_gitignore(self):
        for name in ("install.sh", "setup.sh"):
            self.assertEqual(subprocess.run(["sh", "-n", str(ROOT / name)]).returncode, 0, name)
        ignore = (ROOT / ".gitignore").read_text()
        self.assertIn("!/install.sh", ignore)
        self.assertIn("!/tests/fakes/_hosts.py", ignore)
        self.assertTrue(os.access(str(ROOT / "install.sh"), os.X_OK))

    def test_no_em_dash_in_the_new_files(self):
        for rel in ("install.sh", "polycrew_bridge/connect.py", "polycrew_bridge/guide.py", "tests/test_connect.py", "tests/fakes/_hosts.py"):
            self.assertNotIn("\u2014", (ROOT / rel).read_text(), rel)
            self.assertIsNone(re.search(r" \u2013 ", (ROOT / rel).read_text()), rel)


if __name__ == "__main__":
    unittest.main()
