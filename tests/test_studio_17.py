"""The studio features as a package: the extra, the knowledge files in the wheel's package data, the skill text, the doctor row,
and the rule that no private name is anywhere in what ships."""
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_bridge import BridgeCase  # noqa: E402
from polycrew_bridge import integrate, know  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PRIVATE = re.compile("(?i)" + "|".join(("ne" "xa", "nx" "b", "omni" "route", "story" " os", "the" " owner")))   # in parts: the brand scan finds nothing


class TestPackaging(unittest.TestCase):
    def test_pillow_is_only_an_optional_extra_and_the_knowledge_files_are_package_data(self):
        text = (ROOT / "pyproject.toml").read_text()
        self.assertRegex(text, r"(?m)^dependencies = \[\]$")                                  # the core stays standard library
        self.assertRegex(text, r'(?m)^\[project\.optional-dependencies\]\nstudio = \["Pillow>=9"\]$')
        self.assertIn('polycrew_bridge = ["knowledge/*.md", "knowledge/*.json"]', text)
        for name in ("image-craft", "people", "physics-and-world", "photo-look", "judge-checklist", "design-layers", "truth-rules"):
            self.assertTrue((ROOT / "polycrew_bridge" / "knowledge" / (name + ".md")).is_file(), name)
            self.assertTrue(know.core_rules(name) or name == "judge-checklist", name)
        self.assertTrue((ROOT / "polycrew_bridge" / "knowledge" / "platform-presets.json").is_file())
        self.assertFalse((ROOT / "polycrew_bridge" / "knowledge" / "SOURCES.md").exists())    # it names private folders

    def test_no_font_picture_or_private_name_ships_in_the_package(self):
        shipped = [p for p in (ROOT / "polycrew_bridge").rglob("*") if p.is_file() and "__pycache__" not in p.parts]
        self.assertFalse([p for p in shipped if p.suffix.lower() in (".ttf", ".otf", ".woff", ".woff2", ".png", ".jpg", ".jpeg", ".webp", ".svg")])
        for p in shipped + [ROOT / "README.md", ROOT / "CHANGELOG.md", ROOT / "pyproject.toml"]:
            if p.suffix in (".py", ".md", ".json", ".toml"):
                self.assertFalse(PRIVATE.search(p.read_text(encoding="utf-8")), p)

    def test_the_presets_file_is_valid_and_dated(self):
        rows = json.loads((ROOT / "polycrew_bridge" / "knowledge" / "platform-presets.json").read_text())
        self.assertGreaterEqual(len(rows), 50)
        self.assertTrue(all(r["read_on"] and r["source_url"] for r in rows))

    def test_the_skill_text_says_when_to_use_the_three_commands_without_being_asked(self):
        text = integrate.SKILL_MD
        self.assertIn("## Pictures, designs and checks (use them without being asked)", text)
        for want in ("A picture is needed and this host cannot draw one", "A logo, a banner, a card, or any picture that carries words",
                     "Before you say a task is done", "{cmd} image generate", "{cmd} design lint", "{cmd} check REPORT.md", "needs_host_look",
                     'pip install "{package}[studio]"', "bridge_image", "bridge_design", "bridge_check"):
            self.assertIn(want, text)
        self.assertFalse(PRIVATE.search(text))


class TestInstalledText(BridgeCase):
    def test_the_generated_skill_carries_the_section_with_the_real_command_name(self):
        launcher = self.tmp / "bin" / "polycrew"                                              # a path of its own: the checkout's folder may hold any name
        launcher.parent.mkdir()
        launcher.write_text("#!/bin/sh\n")
        launcher.chmod(0o755)
        code, out, err = self.polycrew("integrate", "--out", self.tmp / "plug", "--launcher", launcher)
        self.assertEqual(code, 0, err)
        skill = (self.tmp / "plug" / "polycrew-bridge" / "skills" / "polycrew-bridge" / "SKILL.md").read_text()
        self.assertIn("`polycrew image generate", skill)
        self.assertIn('pip install "polycrew-bridge[studio]"', skill)
        self.assertNotIn("{cmd}", skill)
        self.assertNotIn("{package}", skill)
        self.assertFalse(PRIVATE.search(skill))

    def test_doctor_has_a_studio_row_that_is_never_a_failure(self):
        code, out, err = self.polycrew("doctor", "--json")
        rows = {r["name"]: r for r in json.loads(out)["rows"]}
        self.assertIn("studio", rows)
        self.assertTrue(rows["studio"]["ok"])
        self.assertRegex(rows["studio"]["value"], r"Pillow")
        self.assertIn("image tools ready: codex, agy", rows["studio"]["value"])
        self.assertIn("polycrew check", rows["studio"]["value"])
        code, out, err = self.polycrew("doctor", "--json", env={"FAKE_AUTH": "no"})
        self.assertIn("image tools ready", {r["name"]: r for r in json.loads(out)["rows"]}["studio"]["value"])


if __name__ == "__main__":
    unittest.main()
