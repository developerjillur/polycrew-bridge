"""An account that refuses a model is not a lost connection and not an unknown model (seen live 2026-12-12: after a broken
sign-in Codex said "The 'gpt-6.2-sol' model is not supported when using Codex with a ChatGPT account" on every model)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_bridge import BridgeCase  # noqa: E402

from polycrew_bridge import recover  # noqa: E402


class TestAccount(BridgeCase):
    def setUp(self):
        super().setUp()
        self.polycrew("status", "--refresh")

    def test_the_refusal_is_filed_as_the_accounts_and_is_not_tried_again(self):
        code, out, err = self.polycrew("run", "codex", "say hi", "--wait", "90", env={"FAKE_MODE": "account"})
        got = self.js("runs")[1][0]
        self.assertEqual((got["state"], got["attempts"], got["fail_kind"]), ("failed", 1, "account"), got)   # once: asking again changes nothing
        self.assertIn("why: account", out)
        self.assertIn("sign-in is at fault", out)
        self.assertIn("not supported when using Codex with a ChatGPT account", out)
        code, out, err = self.polycrew("status")
        line = [l for l in out.splitlines() if l.startswith("codex")][0]
        self.assertIn("ITS ACCOUNT REFUSED", line)
        self.assertIn("ready", line)                                   # the target is not marked signed out on one refusal
        code, got = self.js("run", "codex", "say hi", "--wait", "90")
        self.assertEqual(got["state"], "done", got)
        code, out, err = self.polycrew("status")
        self.assertNotIn("ITS ACCOUNT REFUSED", out)                   # a run that ended well takes the mark away

    def test_a_named_fallback_takes_the_task_over(self):
        code, got = self.js("run", "codex", "say hi", "--fallback", "agy", "--wait", "120", env={"FAKE_MODE": "account", "FAKE_SAY_AGY": "hi from agy"})
        self.assertEqual((got["state"], got["target"]), ("done", "agy"), got)
        self.assertIn("hi from agy", got["text"])

    def test_the_words_that_mean_the_account_and_those_that_do_not(self):
        yes = ("The 'gpt-6.2-sol' model is not supported when using Codex with a ChatGPT account.",
               "model gemini-x is not available for your plan", "The model o9 is not enabled for this organization")
        no = ("unknown model gpt-9", "model gpt-9 does not exist", "stream disconnected before completion", "usage limit reached")
        for text in yes:
            self.assertEqual(recover.diagnose({"target": "codex", "model": "m"}, {"status": "failed", "error": text}, 1, {}, ""), "account", text)
        for text in no:
            self.assertNotEqual(recover.diagnose({"target": "codex", "model": "m"}, {"status": "failed", "error": text}, 1, {}, ""), "account", text)
        run, refusal = {"target": "codex", "model": "m"}, yes[0]
        # 0.9's review: wording met elsewhere, and what a watchdog did to the attempt does not make the refusal a lost line
        self.assertEqual(recover.diagnose(run, {"status": "failed", "error": "Your account does not have access to model gpt-test."}, 1, {}, ""), "account")
        for marks in ({"net": True}, {"stalled": True}, {"timeout": True}):
            self.assertEqual(recover.diagnose(run, {"status": "failed", "error": refusal}, 1, marks, ""), "account", marks)
        # ... and the refusal has to be this attempt's own word: one quoted, or left in stderr by an earlier try, is not
        old = refusal + "\nretrying\nline two\nstream disconnected before completion"
        self.assertNotEqual(recover.diagnose(run, {"status": "failed", "error": "stream disconnected before completion"}, 1, {}, old), "account")
        self.assertEqual(recover.diagnose(run, {"status": "failed", "error": ""}, 1, {}, "starting\n" + refusal), "account")
        self.assertEqual(recover.diagnose(run, {"status": "done", "text": "It printed: " + refusal, "error": ""}, 0, {}, ""), None)

    def test_the_mark_goes_when_that_model_answers_another_account_is_read_or_a_day_has_passed(self):
        from polycrew_bridge import core, registry
        import os
        os.environ["POLYCREW_HOME"] = str(self.home)
        try:
            registry.note_refusal("codex", "model-a", "refused")
            line = lambda: registry.target_line("codex", registry.view(registry.load(), core.config(), ["codex"])["targets"]["codex"])
            self.assertIn("ITS ACCOUNT REFUSED model-a", line())
            registry.note_outcome("codex", "done", model="model-b")            # another model answers: the mark stays, said otherwise
            self.assertIn("its account refused model-a", line())
            self.assertIn("model-b answered since", line())
            self.assertNotIn("sign-in is at fault", line())
            registry.note_outcome("codex", "done", model="model-a")
            self.assertNotIn("refused", line())
            registry.note_refusal("codex", "model-a", "refused")
            data = registry.load()
            data["targets"]["codex"]["refused"]["at"] -= 2 * 86400
            core.write_json(registry._path(), data)
            self.assertNotIn("REFUSED", line())                                 # a day old: no longer said
            registry.note_refusal("codex", "model-a", "refused")
            data = registry.load()
            data["targets"]["codex"]["refused"]["account"] = "one@example.test"
            data["targets"]["codex"].setdefault("limits", {})["account"] = "two@example.test"
            core.write_json(registry._path(), data)
            self.assertNotIn("REFUSED", line())                                 # the CLI is on another account now
        finally:
            os.environ.pop("POLYCREW_HOME", None)


if __name__ == "__main__":
    unittest.main()
