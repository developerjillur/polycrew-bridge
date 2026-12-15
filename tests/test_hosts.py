"""Every message that says a CLI is missing or signed out says how to get it, from the one table in hosts.py."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_bridge import BridgeCase  # noqa: E402
from polycrew_bridge import hosts  # noqa: E402


class TestHosts(BridgeCase):
    def test_the_table_names_an_install_and_a_sign_in_line_for_every_target(self):
        from polycrew_bridge import adapters
        for name in adapters.names():
            self.assertTrue(hosts.install_hint(name), name)
            self.assertTrue(hosts.signin_hint(name), name)
        self.assertEqual(hosts.install_hint("codex"), "npm install -g @openai/codex")
        self.assertEqual(hosts.signin_hint("codex"), "codex login")
        self.assertEqual(hosts.install_hint("nobody"), "")

    def test_a_missing_cli_says_how_to_get_it(self):
        env = {"POLYCREW_CODEX_BIN": str(self.tmp / "no-such-codex")}
        code, out, err = self.polycrew("run", "codex", "hi", "--wait", "20", env=env)
        self.assertEqual(code, 1)
        self.assertIn("not installed", err)
        self.assertIn("npm install -g @openai/codex", err)
        self.assertIn("codex login", err)
        code, out, err = self.polycrew("status", "--refresh", "--compact", env=env)
        self.assertIn("not available: codex (to get: codex: npm install -g @openai/codex)", out)

    def test_doctor_prints_the_hints_and_an_ffmpeg_row(self):
        env = {"POLYCREW_CODEX_BIN": str(self.tmp / "no-such-codex")}
        code, out, err = self.polycrew("doctor", env=env)
        self.assertIn("ffmpeg", out)
        self.assertIn("to get it, npm install -g @openai/codex", out)
        self.assertIn("to sign in, run `gemini`", out)                                  # the stand-in Gemini CLI is signed out
        code, out, err = self.polycrew("doctor", env=dict(env, PATH=str(self.tmp)))        # no ffmpeg on the PATH
        self.assertRegex(out, r"(?m)^ok\s+ffmpeg\s+(found|not found: only the media features need ffmpeg)")


if __name__ == "__main__":
    unittest.main()
