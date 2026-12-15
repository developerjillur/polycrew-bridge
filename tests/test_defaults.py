"""The defaults of a fresh install are neutral: no preset models, no deny list, full control off, and no brand word outside
brand.py in what the tool prints or gives to agents."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from polycrew_bridge import brand, core, router  # noqa: E402


class TestNeutralDefaults(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = {k: v for k, v in os.environ.items() if not k.startswith(brand.ENV_PREFIX)}
        env[brand.HOME_ENV] = self.tmp.name
        patcher = patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_no_preset_models_no_deny_list_full_control_off(self):
        cfg = core.config()
        self.assertEqual(cfg["prefer"], {})
        self.assertEqual(cfg["eye"], "agy")
        self.assertIs(cfg["allow_full_access"], False)
        for name, target in cfg["targets"].items():
            self.assertEqual(target["deny_models"], [], name)
            self.assertTrue(target["enabled"], name)
        gw = cfg["gateway"]
        self.assertEqual((gw["url"], gw["model"], gw["key_env"], gw["audio_form"]), (None, None, "OPENAI_API_KEY", "openai"))

    def test_routes_name_targets_and_claude_aliases_only(self):
        for kind, route in router.ROUTES.items():
            for spec in route:
                target, model, effort = router.parse(spec)
                self.assertIn(target, ("agy", "codex", "claude", "gemini"), spec)
                self.assertIsNone(effort, spec)
                self.assertTrue(model is None or (target == "claude" and model in ("sonnet", "opus", "haiku")), spec)

    def test_the_home_folder_and_the_environment_names_come_from_brand(self):
        self.assertEqual(core.home(), Path(self.tmp.name))
        env = {k: v for k, v in os.environ.items() if k != brand.HOME_ENV}
        with patch.dict(os.environ, dict(env, HOME=self.tmp.name), clear=True):
            self.assertEqual(core.home(), Path(self.tmp.name) / brand.HOME_DIR)
        self.assertEqual((brand.COMMAND, brand.HOME_DIR, brand.ENV_PREFIX), ("polycrew", ".polycrew", "POLYCREW_"))
        self.assertEqual(brand.env("DEPTH"), "POLYCREW_DEPTH")
        self.assertEqual(core.child_env()[brand.ENV_SWITCH], "1")
        self.assertEqual(core.child_env()[brand.env("DEPTH")], "1")


if __name__ == "__main__":
    unittest.main()
