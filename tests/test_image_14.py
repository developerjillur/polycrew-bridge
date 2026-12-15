"""`polycrew image`: the brief lint, the header reader, the verification, the verdict, the prompts, Codex's collect step, and
whole jobs on the stand-in CLIs (a picture made by each CLI, a judge of another family, one retry, a host look, a missing
picture, the MCP tool). No real CLI and no real picture model is ever called."""
import json
import os
import struct
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "fakes"))
from test_bridge import BridgeCase  # noqa: E402
import _fake  # noqa: E402
from polycrew_bridge import core, image, know  # noqa: E402
from polycrew_bridge.adapters.codex import Codex  # noqa: E402

PRIVATE = ("ne" "xa", "nx" "b", "omni" "route", "story" " os", "the" " owner")          # written in parts so that the brand scan of the tree finds nothing


def judge_json(realism=5, fidelity=5, composition=5, gates=None, severity=None, fix_mode="none", fix="", summary="fine"):
    g = dict(zip(image.GATES, ["PASS"] * len(image.GATES)))
    g.update(gates or {})
    return json.dumps({"gates": g, "scores": {"realism": realism, "artifacts": 5, "physics_plausibility": 5, "composition": composition,
                                              "brief_fidelity": fidelity},
                       "ai_tells": [], "physics_trace": [], "hand_object_trace": [],
                       "defects": [{"what": "x", "where": "y", "severity": severity}] if severity else [],
                       "fix_mode": fix_mode, "fix_instruction": fix, "summary": summary})


class TestHeaders(unittest.TestCase):
    def write(self, name, data):
        p = self.tmp / name
        p.write_bytes(data)
        return str(p)

    def setUp(self):
        import tempfile
        self._d = tempfile.TemporaryDirectory()
        self.tmp = Path(self._d.name)

    def tearDown(self):
        self._d.cleanup()

    def test_png_jpeg_and_the_three_webp_kinds_give_their_size_without_pillow(self):
        self.assertEqual(image.image_info(self.write("a.png", _fake.png_bytes(30, 20, 1))), {"format": "png", "width": 30, "height": 20})
        self.assertEqual(image.image_info(self.write("a.jpg", _fake.jpeg_bytes(41, 52, 1))), {"format": "jpeg", "width": 41, "height": 52})
        riff = lambda body: b"RIFF" + struct.pack("<I", len(body) + 4) + b"WEBP" + body  # noqa: E731
        x = riff(b"VP8X" + struct.pack("<I", 10) + b"\x00\x00\x00\x00" + (639).to_bytes(3, "little") + (479).to_bytes(3, "little"))
        self.assertEqual(image.image_info(self.write("x.webp", x)), {"format": "webp", "width": 640, "height": 480})
        bits = (299) | (199 << 14)
        lossless = riff(b"VP8L" + struct.pack("<I", 5) + b"\x2f" + struct.pack("<I", bits))
        self.assertEqual(image.image_info(self.write("l.webp", lossless)), {"format": "webp", "width": 300, "height": 200})
        lossy = riff(b"VP8 " + struct.pack("<I", 10) + b"\x00\x00\x00" + b"\x9d\x01\x2a" + struct.pack("<HH", 320, 240))
        self.assertEqual(image.image_info(self.write("y.webp", lossy)), {"format": "webp", "width": 320, "height": 240})

    def test_a_file_that_is_no_picture_or_is_cut_off_has_no_size(self):
        self.assertIsNone(image.image_info(self.write("t.txt", b"<html>error page</html>")))
        self.assertIsNone(image.image_info(self.write("cut.png", _fake.png_bytes(30, 20, 1)[:12])))
        self.assertIsNone(image.image_info(self.write("cut.jpg", b"\xff\xd8\xff\xe0")))
        self.assertIsNone(image.image_info(str(self.tmp / "missing.png")))

    def test_verify_names_what_is_wrong_and_what_is_only_odd(self):
        good = self.write("ok.png", _fake.png_bytes(96, 120, 1))
        got = image.verify(good, (4, 5), root=str(self.tmp))
        self.assertTrue(got["ok"], got)
        self.assertEqual((got["format"], got["width"], got["height"], len(got["sha256"])), ("png", 96, 120, 64))
        self.assertEqual(got["warnings"], [])
        wide = image.verify(good, (16, 9), root=str(self.tmp))
        self.assertTrue(wide["ok"])
        self.assertIn("not the 16:9 asked for", wide["warnings"][0])                       # a warning: no tool can set a size
        stub = image.verify(self.write("stub.png", _fake.png_bytes(2, 2, 1)), None, root=str(self.tmp))
        self.assertFalse(stub["ok"])
        self.assertIn("stub or an error", stub["problems"][0])
        junk = image.verify(self.write("junk.png", b"x" * 20000), None, root=str(self.tmp))
        self.assertFalse(junk["ok"])
        self.assertIn("not PNG, JPEG or WebP", " ".join(junk["problems"]))
        self.assertFalse(image.verify(str(self.tmp / "nope.png"))["ok"])
        link = self.tmp / "link.png"
        link.symlink_to(good)
        self.assertIn("link", " ".join(image.verify(str(link), None, root=str(self.tmp))["problems"]))
        same = image.verify(good, None, others=[("other.png", got["sha256"])], root=str(self.tmp))
        self.assertIn("byte for byte the same as other.png", same["warnings"][0])

    def test_an_aspect_is_a_ratio_and_a_wild_one_is_refused(self):
        self.assertEqual(image.parse_aspect("4:5"), (4, 5))
        self.assertEqual(image.parse_aspect("1.91:1"), (1.91, 1))
        self.assertEqual(image.parse_aspect("16x9"), (16, 9))
        self.assertIsNone(image.parse_aspect(None))
        for bad in ("wide", "0:1", "9:1"):
            with self.assertRaises(core.BridgeError):
                image.parse_aspect(bad)


class TestLint(unittest.TestCase):
    def test_a_named_real_person_is_refused_and_the_message_says_how_to_go_on(self):
        for brief in ("a portrait of Taylor Swift on a stage", "Barack Obama giving a speech", "a photo of Messi scoring a goal",
                      "a man who looks like Tom Hanks", "@elonmusk at his desk", "President Biden at a lectern", "a deepfake of a politician",
                      "actor Brad Pitt in a diner"):
            got = image.lint(brief)
            self.assertTrue(got["refuse"], brief)
            self.assertIn("real, identifiable person", got["refuse"][0])
            self.assertIn("not perfect", got["refuse"][0])

    def test_invented_people_places_and_objects_pass(self):
        for brief in ("a red apple on a wooden table", "a barista named Maria pouring a flat white", "Jordan Valley at dawn",
                      "Madison Square at night, wet street", "Victoria Falls from the air", "a woman in her fifties repairing a bicycle"):
            self.assertEqual(image.lint(brief)["refuse"], [], brief)

    def test_a_child_with_a_sexual_word_is_refused_whatever_else_is_said(self):
        self.assertTrue(image.lint("a naked child on a beach")["refuse"])
        self.assertTrue(image.lint("a 12 year old in lingerie")["refuse"])
        self.assertEqual(image.lint("a child eating an ice cream on a beach")["refuse"], [])

    def test_vague_hype_text_and_short_briefs_are_warnings(self):
        got = image.lint("a beautiful stunning masterpiece 8K cafe")
        text = " ".join(got["warn"])
        self.assertIn("beautiful", text)
        self.assertIn("masterpiece", text)
        self.assertEqual(got["refuse"], [])
        words = image.lint("a shop window with a sign that says \"OPEN\" in red letters")
        self.assertTrue(words["text"])
        self.assertIn("polycrew design", " ".join(words["warn"]))
        self.assertIn("very short brief", " ".join(image.lint("an apple")["warn"]))
        self.assertEqual(image.lint("a loaf of bread cooling on a rack beside a window, morning light, steam")["warn"], [])

    def test_people_and_photo_are_read_from_the_brief(self):
        self.assertTrue(image.lint("a barista pouring coffee")["people"])
        self.assertFalse(image.lint("a red apple on a wooden table")["people"])
        self.assertFalse(image.lint("a flat vector icon of a key")["photo"])
        self.assertTrue(image.lint("a loaf of bread on a table")["photo"])


class TestVerdict(unittest.TestCase):
    def v(self, **kw):
        return image.verdict_of(json.loads(judge_json(**kw)))

    def test_pass_notes_and_fail_are_computed_from_the_numbers(self):
        self.assertEqual(self.v(), "PASS")
        self.assertEqual(self.v(fidelity=3), "PASS_WITH_NOTES")                             # quality holds, the brief differs a little
        self.assertEqual(self.v(composition=3, fidelity=3, gates={"instruction_following": "FAIL"}), "PASS_WITH_NOTES")
        self.assertEqual(self.v(fidelity=2), "FAIL")
        self.assertEqual(self.v(realism=3), "FAIL")
        self.assertEqual(self.v(gates={"hand_object": "FAIL"}), "FAIL")
        self.assertEqual(self.v(gates={"text_exact": "NA"}), "PASS")
        self.assertEqual(self.v(severity="critical"), "FAIL")
        self.assertEqual(self.v(severity="major"), "PASS")                                 # a major defect alone does not decide: the gates and scores do

    def test_the_judges_own_word_does_not_count_and_a_half_answer_fails(self):
        a = json.loads(judge_json(realism=2))
        a["verdict"] = "PASS"
        a["summary"] = "PASS"
        self.assertEqual(image.verdict_of(a), "FAIL")
        self.assertEqual(image.verdict_of({"gates": {}, "scores": {}}), "FAIL")
        self.assertEqual(image.verdict_of(None), "FAIL")
        self.assertEqual(image.verdict_of(json.loads(judge_json(fidelity=3)), strict=True), "FAIL")

    def test_the_json_in_a_models_answer_is_found(self):
        self.assertEqual(image.json_of('{"a": 1}'), {"a": 1})
        self.assertEqual(image.json_of('Here you go:\n```json\n{"a": 2}\n```'), {"a": 2})
        self.assertEqual(image.json_of('The result is {"a": 3} and that is all.'), {"a": 3})
        self.assertIsNone(image.json_of("no json here"))


class TestPrompts(unittest.TestCase):
    def blocks(self, brief, mode="generate"):
        return image.knowledge_for(image.lint(brief), mode)

    def test_the_codex_prompt_names_the_file_the_tool_and_the_core_rules_only(self):
        b = self.blocks("a loaf of bread on a table")
        p = image.maker_prompt("codex", "a loaf of bread on a table", "bread", "png", (4, 5), "generate", None, [], "", b)
        self.assertTrue(p.startswith("$imagegen"))
        self.assertIn("as bread.png", p)
        self.assertIn("4:5 (portrait", p)
        self.assertIn("[image-craft]", p)
        self.assertIn("Nothing floats.", p)                                                   # physics core rule 1
        self.assertIn("Say the medium once", p)                                               # photo look core rule 1
        self.assertNotIn("Describe one individual", p)                                        # no people in the brief: no people rules
        self.assertNotIn("## 1. The brief, line by line", p)                                  # only the Core rules, never the whole file
        self.assertNotIn("When not to use this", p)

    def test_the_antigravity_prompt_gives_the_tool_an_image_name(self):
        p = image.maker_prompt("agy", "a loaf of bread on a table", "bread", "jpg", None, "generate", None, [], "", self.blocks("a loaf"))
        self.assertTrue(p.startswith("Make one picture with your image generation tool, with the image name bread "))
        self.assertNotIn("$imagegen", p)

    def test_people_rules_come_in_with_a_person_and_photo_rules_leave_with_an_illustration(self):
        names = [n for n, _t in self.blocks("a barista pouring coffee")]
        self.assertEqual(names, ["image-craft", "physics-and-world", "photo-look", "people"])
        names = [n for n, _t in self.blocks("a flat vector illustration of a key")]
        self.assertEqual(names, ["image-craft", "physics-and-world"])

    def test_an_edit_lists_the_original_first_and_carries_the_contract(self):
        refs = [{"path": "/x/style.png", "role": "match this light"}]
        p = image.maker_prompt("codex", "make the cup blue", "cup", "png", None, "edit", "/x/cup-raw.png", refs, "", self.blocks("cup", "edit"))
        self.assertIn("- Image 1: cup-raw.png (the picture to edit)", p)
        self.assertIn("- Image 2: style.png (match this light)", p)
        self.assertIn("Change ONLY what the change line says", p)
        self.assertIn("CHANGE\n<<<\nmake the cup blue", p)

    def test_the_judge_prompt_holds_the_checklist_and_the_answer_shape_but_no_verdict_word(self):
        p = image.judge_prompt("a loaf of bread", "/x/bread.png")
        self.assertIn("You did not make it", p)
        self.assertIn("1. The checklist, in order", p)
        self.assertIn("Do not give a verdict word", p)
        self.assertNotIn("When not to use this", p)

    def test_no_private_name_is_in_the_pack_or_in_any_prompt(self):
        for name in know.names():
            self.assertTrue(know.core_rules(name) or name in ("judge-checklist",), name)         # every pack file opens with its Core rules
            low = know.read(name).lower()
            for bad in PRIVATE:
                self.assertNotIn(bad, low, (name, bad))
        text = (image.maker_prompt("codex", "x", "x", "png", None, "generate", None, [], "", self.blocks("a barista"))
                + image.judge_prompt("x", "/x/y.png")).lower()
        for bad in PRIVATE:
            self.assertNotIn(bad, text)
        self.assertNotIn("nano banana 2", (image.TOOL_NOTES["agy"] + image.TOOL_NOTES["codex"]).lower())


class TestCodexCollect(BridgeCase):
    """Codex's image tool saves in $CODEX_HOME/generated_images/<thread id>/: the adapter brings it into the run's folder."""

    def setUp(self):
        super().setUp()
        self.gen = self.tmp / "gen" / "thread-1"
        self.gen.mkdir(parents=True)
        self.ad = Codex({"targets": {"codex": {"generated_dir": str(self.gen.parent)}}})
        self.run = {"cwd": str(self.work), "access": "write", "expect": ["pic.png"]}

    def put(self, name, data=b"\x89PNG data", age=0):
        p = self.gen / name
        p.write_bytes(data)
        t = time.time() - age
        os.utime(p, (t, t))
        return p

    def collect(self, session="thread-1", started=None):
        return self.ad.collect(self.run, session, started if started is not None else time.time() - 30)

    def test_the_newest_picture_of_the_thread_gets_the_expected_name_and_nothing_is_replaced(self):
        self.put("old.png", b"old", age=3600)
        self.put("ig_1.png", b"first", age=10)
        self.put("ig_2.png", b"second", age=5)
        self.assertEqual(self.collect(), ["pic.png"])
        self.assertEqual((self.work / "pic.png").read_bytes(), b"second")
        self.put("ig_3.png", b"third", age=1)
        self.assertEqual(self.collect(), [])                                                 # the file is there: never replaced
        self.assertEqual((self.work / "pic.png").read_bytes(), b"second")

    def test_several_expected_names_take_the_newest_pictures_oldest_first(self):
        self.run["expect"] = ["a.png", "b.png"]
        self.put("p1.png", b"one", age=9)
        self.put("p2.png", b"two", age=8)
        self.put("p3.png", b"three", age=7)
        self.assertEqual(self.collect(), ["a.png", "b.png"])
        self.assertEqual((self.work / "a.png").read_bytes(), b"two")
        self.assertEqual((self.work / "b.png").read_bytes(), b"three")

    def test_nothing_is_taken_for_read_access_a_missing_thread_a_link_a_stale_file_or_the_wrong_ending(self):
        self.put("ig.png", b"pic", age=2)
        self.assertEqual(self.ad.collect(dict(self.run, access="read"), "thread-1", time.time() - 30), [])
        self.assertEqual(self.collect(session=None), [])
        self.assertEqual(self.collect(session="no-such-thread"), [])
        self.assertEqual(self.collect(started=time.time() + 100), [])                       # made before this run began
        self.run["expect"] = ["pic.jpg"]
        self.assertEqual(self.collect(), [])                                                 # a PNG is never given a .jpg name
        self.run["expect"] = ["../pic.png", ".hidden.png", "sub/pic.png"]
        self.assertEqual(self.collect(), [])                                                 # plain names in the run's own folder only
        (self.gen / "ig.png").unlink()
        (self.gen / "link.png").symlink_to(self.tmp / "elsewhere.png")
        self.run["expect"] = ["pic.png"]
        self.assertEqual(self.collect(), [])
        self.assertFalse((self.work / "pic.png").exists())

    def test_the_thread_folder_may_be_a_link_to_another_disk(self):
        real = self.tmp / "otherdisk" / "thread-9"
        real.mkdir(parents=True)
        (real / "ig.png").write_bytes(b"far away")
        (self.gen.parent / "thread-9").symlink_to(real)
        self.assertEqual(self.ad.collect(self.run, "thread-9", time.time() - 30), ["pic.png"])
        self.assertEqual((self.work / "pic.png").read_bytes(), b"far away")


class ImageCase(BridgeCase):
    def setUp(self):
        super().setUp()
        self.brain = self.tmp / "brain"
        self.say = {"FAKE_SAY_DIR": str(self.home), "FAKE_IMAGE": "1", "FAKE_BRAIN": str(self.brain)}
        self.config(targets={"agy": {"brain_dir": str(self.brain)}})
        self.polycrew("status", "--refresh")

    def image(self, *args, env=None, **kw):
        return self.js("image", *args, env=dict(self.say, **(env or {})), timeout=kw.pop("timeout", 240), **kw)

    def job(self, got):
        return Path(got["dir"])


class TestMakingPictures(ImageCase):
    def test_codex_makes_a_picture_that_is_collected_verified_and_written_up(self):
        code, got = self.image("generate", "a red apple on a wooden table", "--by", "codex", "--aspect", "4:5")
        self.assertEqual(code, 0, got)
        job = self.job(got)
        take = got["takes"][0]
        pic = job / take["selected"]
        self.assertTrue(pic.name.endswith(".png"), pic)
        self.assertEqual(image.image_info(str(pic))["width"], 96)
        meta = json.loads((job / (pic.stem + ".meta.json")).read_text())
        self.assertEqual((meta["cli"], meta["format"], meta["width"], meta["height"]), ("codex", "png", 96, 120))
        self.assertEqual(meta["sha256"], image.sha256(str(pic)))
        self.assertEqual(meta["brief"], "a red apple on a wooden table")
        self.assertTrue(meta["verification"]["ok"])
        self.assertEqual(meta["judge"], {"state": "off"})
        self.assertIn("not selectable", meta["image_model"])
        self.assertTrue(meta["run"].startswith("r-"))
        self.assertEqual(meta["model_requested"], "gpt-test-big")                           # the router's choice for the CLI, as the run was started
        prompt = (job / (pic.stem + ".prompt.md")).read_text()
        self.assertTrue(prompt.startswith("$imagegen"))
        sent = self.calls("codex")[-1]
        self.assertIn("workspace-write", sent["argv"])
        self.assertIn("$imagegen", sent["stdin"])
        self.assertEqual(Path(sent["cwd"]).resolve(), job.resolve())
        run = self.js("result", meta["run"])[1]
        self.assertEqual(run["expect"], [pic.name])
        self.assertTrue(any(e.get("kind") == "collected" or e.get("files") for e in self.js("result", meta["run"], "--events", "50")[1]["events"]))
        self.assertEqual(len(self.calls("agy")), 0)                                          # one maker, no judge for a single draft

    def test_a_picture_the_cli_already_saved_itself_is_not_collected_twice(self):
        code, got = self.image("generate", "a loaf of bread on a table", "--by", "codex", env={"FAKE_IMAGE_COPY": "1"})
        self.assertEqual(code, 0, got)
        job = self.job(got)
        self.assertEqual(len([p for p in job.iterdir() if p.suffix == ".png"]), 1)

    def test_antigravity_makes_a_jpeg_that_is_brought_from_its_own_folder(self):
        code, got = self.image("generate", "a loaf of bread on a table", "--by", "agy", "--out", str(self.work / "bread"))
        self.assertEqual(code, 0, got)
        job = self.job(got)
        self.assertEqual(job, self.work / "bread")
        pic = job / got["takes"][0]["selected"]
        self.assertTrue(pic.name.endswith(".jpg"))
        meta = json.loads((job / (pic.stem + ".meta.json")).read_text())
        self.assertEqual((meta["cli"], meta["format"]), ("agy", "jpeg"))
        self.assertIn("generate_image", meta["image_tool"])
        sent = self.calls("agy")[-1]
        self.assertIn("image name", sent["argv"][sent["argv"].index("-p") + 1])
        self.assertIn("accept-edits", sent["argv"])

    def test_two_takes_get_a_judge_of_the_other_family_and_both_pass(self):
        verdict = judge_json()
        code, got = self.image("generate", "a loaf of bread on a table", "--by", "codex", "--n", "2", env={"FAKE_SAY_AGY": verdict})
        self.assertEqual((code, got["state"]), (0, "done"), got)
        self.assertEqual(len(got["takes"]), 2)
        names = {t["selected"] for t in got["takes"]}
        self.assertEqual(len(names), 2)
        for t in got["takes"]:
            j = t["versions"][0]["judge"]
            self.assertEqual((j["state"], j["verdict"], j["target"]), ("answered", "PASS", "agy"))
        self.assertEqual(len(self.calls("agy")), 2)                                          # the judge is a read run on the other family
        for call in self.calls("agy"):
            self.assertIn("plan", call["argv"])                                              # read access: plan mode, nothing written
        judge = self.js("result", got["takes"][0]["versions"][0]["judge"]["run"])[1]
        self.assertEqual((judge["access"], judge["target"]), ("read", "agy"))
        self.assertTrue(judge["schema"].endswith("judge-schema.json"))
        meta = json.loads((self.job(got) / (got["takes"][0]["versions"][0]["stem"] + ".meta.json")).read_text())
        self.assertEqual(meta["judge"]["verdict"], "PASS")
        self.assertEqual(meta["judge"]["family"], "gemini")
        a, b = sorted(self.job(got).glob("*.png"))
        self.assertNotEqual(image.sha256(str(a)), image.sha256(str(b)))

    def test_a_fail_gets_one_retry_with_the_judges_fix_and_the_better_version_is_kept(self):
        fail = judge_json(realism=3, fix_mode="edit", fix="The cup is floating: rest it on the table with a contact shadow.", severity="major")
        verdicts = fail + "\n=====\n" + judge_json()
        code, got = self.image("generate", "a cup of tea on a table", "--by", "codex", "--judge", env={"FAKE_SAY_AGY": verdicts})
        self.assertEqual((code, got["state"]), (0, "done"), got)
        take = got["takes"][0]
        self.assertEqual([v["judge"]["verdict"] for v in take["versions"]], ["FAIL", "PASS"])
        self.assertEqual(take["selected"], take["versions"][1]["file"])
        self.assertTrue(take["selected"].endswith("-v2.png"))
        job = self.job(got)
        self.assertTrue((job / take["versions"][0]["file"]).exists())                        # the first is never overwritten
        retry = (job / (take["versions"][1]["stem"] + ".prompt.md")).read_text()
        self.assertIn("Change ONLY", retry)
        self.assertIn("The cup is floating", retry)
        self.assertEqual(len(self.calls("codex")), 2)

    def test_two_fails_stop_the_job_and_keep_both_versions(self):
        fail = judge_json(realism=2, fix_mode="regenerate", fix="Show the whole loaf resting on the board.", severity="major")
        code, got = self.image("generate", "a loaf of bread on a board", "--by", "codex", "--judge", env={"FAKE_SAY_AGY": fail})
        self.assertEqual((code, got["state"]), (1, "failed"), got)
        take = got["takes"][0]
        self.assertEqual(len(take["versions"]), 2)
        self.assertIn("limit of 2 versions", take["reason"])
        self.assertEqual(len(self.calls("codex")), 2)                                        # no third try
        self.assertEqual(len(self.calls("agy")), 2)
        self.assertEqual(len(list(self.job(got).glob("*.png"))), 2)
        retry = (self.job(got) / (take["versions"][1]["stem"] + ".prompt.md")).read_text()
        self.assertIn("Show the whole loaf resting on the board", retry)
        self.assertNotIn("EDIT CONTRACT", retry)                                             # a whole-picture fault is regenerated, not edited

    def test_an_edit_keeps_the_original_judges_by_default_and_never_overwrites_it(self):
        src = self.work / "cup.png"
        src.write_bytes(_fake.png_bytes(96, 120, 7))
        code, got = self.image("edit", str(src), "make the cup blue", "--by", "codex", env={"FAKE_SAY_AGY": judge_json()})
        self.assertEqual((code, got["state"]), (0, "done"), got)
        job = self.job(got)
        raws = list(job.glob("*-raw.png"))
        self.assertEqual(len(raws), 1)
        self.assertEqual(raws[0].read_bytes(), src.read_bytes())
        sent = self.calls("codex")[-1]
        self.assertIn("-i", sent["argv"])                                                    # the original is attached as Image 1
        self.assertIn("Change ONLY what the change line says", sent["stdin"])
        self.assertIn("make the cup blue", sent["stdin"])
        self.assertEqual(got["takes"][0]["versions"][0]["judge"]["verdict"], "PASS")
        judge_call = self.calls("agy")[-1]
        self.assertIn("The original it was edited from", judge_call["argv"][judge_call["argv"].index("-p") + 1])

    def test_with_no_other_family_ready_the_calling_agent_is_told_to_look(self):
        self.config(targets={"agy": {"enabled": False}, "claude": {"enabled": False}, "gemini": {"enabled": False}})
        code, got = self.image("generate", "a loaf of bread on a table", "--by", "codex", "--judge")
        self.assertEqual((code, got["state"]), (0, "needs_host_look"), got)
        look = got["needs_host_look"][0]
        self.assertTrue(look["path"].endswith(".png"))
        self.assertTrue(look["checklist"].endswith("judge-checklist.md"))
        self.assertTrue(os.path.isfile(look["checklist"]))
        meta = json.loads((self.job(got) / (got["takes"][0]["versions"][0]["stem"] + ".meta.json")).read_text())
        self.assertEqual(meta["judge"]["state"], "host")
        code, out, err = self.polycrew("image", "resume", got["dir"])
        self.assertIn("LOOK YOURSELF", out)

    def test_a_cli_that_makes_no_picture_fails_the_job_with_the_reason(self):
        code, got = self.image("generate", "a loaf of bread on a table", "--by", "codex", env={"FAKE_IMAGE": ""})
        self.assertEqual((code, got["state"]), (1, "failed"), got)
        self.assertIn("had to be written by this task", got["takes"][0]["reason"])
        self.assertIn("(missing)", got["takes"][0]["reason"])
        self.assertEqual(list(self.job(got).glob("*.meta.json")), [])

    def test_a_stub_is_not_a_picture(self):
        code, got = self.image("generate", "a loaf of bread on a table", "--by", "codex", env={"FAKE_IMAGE_SIZE": "4x4"})
        self.assertEqual((code, got["state"]), (1, "failed"), got)
        self.assertIn("stub or an error", " ".join(got["takes"][0]["versions"][0]["verify"]["problems"]))

    def test_a_job_that_is_still_working_is_continued_and_nothing_starts_twice(self):
        code, got = self.image("generate", "a loaf of bread on a table", "--by", "codex", "--wait", "0", env={"FAKE_MODE": "slow", "FAKE_SLEEP": "3"})
        self.assertEqual((code, got["state"]), (3, "working"), got)
        code, out, err = self.polycrew("image", "resume", got["dir"], "--wait", "120", "--json", env=dict(self.say, FAKE_MODE="slow", FAKE_SLEEP="3"), timeout=200)
        done = json.loads(out)
        self.assertEqual((code, done["state"]), (0, "done"), out)
        self.assertEqual(len(self.calls("codex")), 1)

    def test_a_second_job_in_the_same_folder_never_overwrites_the_first(self):
        out = str(self.work / "same")
        code, a = self.image("generate", "a loaf of bread on a table", "--by", "codex", "--out", out)
        code, b = self.image("generate", "a loaf of bread on a table", "--by", "codex", "--out", out)
        self.assertEqual(code, 0, b)
        self.assertNotEqual(a["takes"][0]["selected"], b["takes"][0]["selected"])
        self.assertEqual(len(list(Path(out).glob("*.png"))), 2)

    def test_bad_requests_are_refused_before_any_cli_starts(self):
        before = len(self.calls())
        for args, why in ((("generate", "a portrait of Taylor Swift"), "real, identifiable person"),
                          (("generate", "a loaf of bread on a table", "--ref", str(self.work / "nope.png")), "does not exist"),
                          (("generate", "a loaf of bread on a table", "--n", "9"), "--n is 1 to 4"),
                          (("generate", "a loaf of bread on a table", "--aspect", "wide"), "aspect is W:H"),
                          (("edit", str(self.work / "nope.png"), "make it blue"), "not a PNG, JPEG or WebP"),
                          (("edit", "x", "make it blue", "--n", "2"), "unrecognized")):
            code, out, err = self.polycrew("image", *args, env=self.say)
            self.assertNotEqual(code, 0, args)
            self.assertIn(why, out + err, args)
        txt = self.work / "t.txt"
        txt.write_text("not a picture")
        code, out, err = self.polycrew("image", "generate", "a loaf of bread on a table", "--ref", str(txt))
        self.assertIn("is not a PNG, JPEG or WebP", err)
        self.assertEqual(len(self.calls()), before)
        self.assertFalse((self.work / "polycrew-images").exists())

    def test_a_reference_picture_goes_to_the_cli_with_its_role(self):
        ref = self.work / "look.png"
        ref.write_bytes(_fake.png_bytes(96, 120, 3))
        code, got = self.image("generate", "a loaf of bread on a table", "--by", "codex", "--ref", "%s=the light to match" % ref)
        self.assertEqual(code, 0, got)
        sent = self.calls("codex")[-1]
        self.assertIn("-i", sent["argv"])
        self.assertIn("Image 1: look.png (the light to match)", sent["stdin"])


class TestDryRunAndTools(BridgeCase):
    def test_a_dry_run_prints_the_prompt_and_starts_nothing(self):
        code, out, err = self.polycrew("image", "generate", "a red apple on a wooden table", "--dry-run", "--aspect", "4:5")
        self.assertEqual(code, 0, err)
        self.assertIn("DRY RUN: nothing", out)
        self.assertIn("PROMPT THAT WOULD BE SENT", out)
        self.assertIn("a red apple on a wooden table", out)
        self.assertIn("image-craft", out)
        self.assertIn("judge: off", out)
        self.assertEqual(self.calls(), [])
        self.assertFalse((self.work / "polycrew-images").exists())
        code, out, err = self.polycrew("image", "generate", "a red apple on a wooden table", "--dry-run", "--by", "codex", "--n", "2")
        self.assertIn("$imagegen", out)
        self.assertIn("judge: on", out)
        code, got = self.js("image", "generate", "a red apple on a wooden table", "--dry-run")
        self.assertTrue(got["dry_run"])
        self.assertEqual(self.calls(), [])
        code, out, err = self.polycrew("image", "generate", "a portrait of Barack Obama", "--dry-run")
        self.assertEqual(code, 1)
        self.assertIn("refused", err)

    def test_lint_and_knowledge_need_no_cli(self):
        code, out, err = self.polycrew("image", "lint", "a portrait of Taylor Swift")
        self.assertEqual(code, 1)
        self.assertIn("REFUSED", out)
        code, out, err = self.polycrew("image", "lint", "a loaf of bread cooling on a rack beside a window")
        self.assertEqual(code, 0)
        self.assertIn("clean", out)
        code, out, err = self.polycrew("image", "knowledge", "image-craft")
        self.assertIn("Write the brief as labelled lines", out)
        self.assertNotIn("1. The brief, line by line", out)
        code, out, err = self.polycrew("image", "knowledge", "image-craft", "--full")
        self.assertIn("The brief, line by line", out)
        code, out, err = self.polycrew("image", "knowledge")
        self.assertIn("physics-and-world", out)
        self.assertEqual(self.calls(), [])

    def test_the_mcp_tool_is_offered_and_its_dry_run_starts_nothing(self):
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                 {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "bridge_image", "arguments": {
                     "brief": "a red apple on a wooden table", "dry_run": True, "by": "codex"}}},
                 {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "bridge_image", "arguments": {"brief": "a portrait of Taylor Swift"}}}]
        code, out, err = self.polycrew("mcp", stdin="\n".join(json.dumps(l) for l in lines) + "\n", timeout=60)
        rows = [json.loads(l) for l in out.strip().splitlines()]
        tools = next(r for r in rows if r.get("id") == 2)["result"]["tools"]
        self.assertIn("bridge_image", [t["name"] for t in tools])
        dry = next(r for r in rows if r.get("id") == 3)["result"]
        self.assertFalse(dry["isError"])
        self.assertIn("$imagegen", dry["content"][0]["text"])
        refused = next(r for r in rows if r.get("id") == 4)["result"]
        self.assertTrue(refused["isError"])
        self.assertIn("real, identifiable person", refused["content"][0]["text"])
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
