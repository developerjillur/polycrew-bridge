"""`polycrew design`: the parts that need no Pillow (presets, colours, the contrast formula, the spec's shape, the starter, the
no-Pillow message) and the Pillow renderer (layers, text layout, the lint, exports, fonts). The renderer tests run only where
Pillow is installed (`unittest.skipUnless(PIL)`): run this file with a Python that has Pillow to run them for real."""
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_bridge import BridgeCase  # noqa: E402
from polycrew_bridge import core, design, know  # noqa: E402

try:
    import PIL
    from PIL import Image, features
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False
RAQM = HAVE_PIL and bool(features.check("raqm"))
ROOT = Path(__file__).resolve().parent.parent


def spec_with(layers, canvas=None, **extra):
    return dict({"schema": design.SCHEMA, "canvas": canvas or {"width": 600, "height": 400}, "palette": {"ink": "#111111", "paper": "#f6f1e7", "accent": "#d9480f"},
                 "fonts": {"display": "sans:700", "text": "sans:400"}, "layers": layers}, **extra)


def text_layer(**kw):
    return dict({"type": "text", "id": "t", "text": "Hello there", "font": "display", "size": 48, "color": "ink", "box": [0.1, 0.1, 0.8, 0.3]}, **kw)


class TestWithoutPillow(unittest.TestCase):
    def test_the_presets_are_facts_with_a_source_and_a_read_date(self):
        rows = design.presets()
        self.assertGreaterEqual(len(rows), 50)
        for p in rows:
            self.assertTrue(p["id"] and p["width"] > 0 and p["height"] > 0, p)
            self.assertTrue(p.get("source_url", "").startswith("https://"), p["id"])
            self.assertRegex(p.get("read_on", ""), r"^\d{4}-\d{2}-\d{2}$", p["id"])
        self.assertEqual(len({p["id"] for p in rows}), len(rows))
        self.assertEqual((know.preset("og-image")["width"], know.preset("og-image")["height"]), (1200, 630))
        self.assertEqual([p["id"] for p in design.find_presets("youtube thumbnail")][:1], ["yt-thumbnail"])
        with self.assertRaises(core.BridgeError) as e:
            design.need_preset("og-imag")
        self.assertIn("did you mean og-image", e.exception.message)

    def test_colours_and_the_wcag_contrast_formula(self):
        pal = {"ink": "#111111", "bg": "ink"}
        self.assertEqual(design.parse_color("#fff"), (255, 255, 255, 255))
        self.assertEqual(design.parse_color("#11223344"), (17, 34, 51, 68))
        self.assertEqual(design.parse_color("ink", pal), (17, 17, 17, 255))
        self.assertEqual(design.parse_color([1, 2, 3]), (1, 2, 3, 255))
        with self.assertRaises(ValueError):
            design.parse_color("ink")                                                           # no palette: not a colour
        self.assertAlmostEqual(design.contrast((0, 0, 0), (255, 255, 255)), 21.0, places=2)
        self.assertAlmostEqual(design.contrast((255, 255, 255), (255, 255, 255)), 1.0, places=2)
        self.assertAlmostEqual(design.contrast((119, 119, 119), (255, 255, 255)), 4.48, places=2)   # the well-known #777 on white: just under 4.5
        self.assertAlmostEqual(design.luminance((255, 0, 0)), 0.2126, places=4)

    def test_font_weights_are_read_from_style_names(self):
        for style, w in (("Regular", 400), ("Bold", 700), ("Bold Italic", 700), ("SemiBold", 600), ("Light", 300), ("Extra Bold", 800), ("Black", 900), ("Thin", 100), ("Medium", 500)):
            self.assertEqual(design.style_weight(style), w, style)

    def test_complex_scripts_are_known(self):
        self.assertTrue(design.needs_shaping("স্বাগতম"))      # Bengali
        self.assertTrue(design.needs_shaping("مرحبا"))                  # Arabic
        self.assertTrue(design.needs_shaping("नमस्ते"))            # Devanagari
        self.assertFalse(design.needs_shaping("Hello, café Привет αβγ"))

    def test_the_shape_of_a_spec_is_checked_with_plain_reasons(self):
        self.assertEqual(design.validate(spec_with([{"type": "fill", "color": "paper"}])), [])
        bad = design.validate({"canvas": {"preset": "nope"}, "layers": [{"type": "blob"}, {"type": "text", "id": "a", "box": [0, 0, 0, 1]},
                                                                       {"type": "plate"}, {"type": "fill", "color": "#12"}], "palette": {"x": "red"}})
        text = " | ".join(bad)
        for want in ("no preset id", "type must be one of", "box is [x, y, w, h]", "text is missing", "size", "path is missing", "is not a colour", "palette.x"):
            self.assertIn(want, text)
        self.assertTrue(design.validate({"layers": []}))
        self.assertTrue(design.validate([]))

    def test_the_starter_is_a_valid_spec_inside_the_safe_zone_for_every_kind_of_preset(self):
        for pid in ("og-image", "ig-portrait", "yt-thumbnail", "ig-story", "li-company-cover", "favicon-32", "app-icon-1024", "x-header"):
            spec = design.starter(pid)
            self.assertEqual(design.validate(spec), [], pid)
            self.assertEqual(spec["canvas"], {"preset": pid})
            p = know.preset(pid)
            z = p.get("safe_zone") or {}
            for layer in spec["layers"]:
                if layer["type"] == "text" and isinstance(z.get("left"), (int, float)) and p["width"] > 128:
                    self.assertGreaterEqual(layer["box"][0] * p["width"], z["left"] - 1, (pid, layer["id"]))
                    self.assertLessEqual((layer["box"][0] + layer["box"][2]) * p["width"], p["width"] - z["right"] + 1, (pid, layer["id"]))
        with_plate = design.starter("og-image", plate="hero.jpg", logo="logo.png")
        self.assertEqual([l["type"] for l in with_plate["layers"]][:3], ["fill", "plate", "scrim"])
        self.assertEqual(with_plate["layers"][-1]["type"], "logo")
        self.assertEqual(design.validate(with_plate), [])
        text = json.dumps(design.starter("og-image")).lower()
        for bad in ("ne" "xa", "nx" "b", "omni" "route", "story" " os", "the" " owner"):
            self.assertNotIn(bad, text)

    def test_the_targets_come_from_the_exports_the_canvas_or_the_named_presets(self):
        spec = spec_with([{"type": "fill"}], canvas={"preset": "og-image"}, exports=[{"preset": "og-image"}, {"preset": "ig-story"}, {"width": 200, "height": 100, "name": "tiny"}])
        self.assertEqual([(t["id"], t["width"], t["height"]) for t in design.targets(spec)], [("og-image", 1200, 630), ("ig-story", 1080, 1920), ("tiny", 200, 100)])
        self.assertEqual([t["id"] for t in design.targets(spec, ["yt-thumbnail"])], ["yt-thumbnail"])
        self.assertEqual([(t["id"], t["width"]) for t in design.targets(spec_with([{"type": "fill"}]))], [("canvas", 600)])


class TestWithoutPillowCommands(BridgeCase):
    """The commands in an interpreter where `import PIL` fails, whether or not Pillow is installed for this one."""

    def cli(self, *args):
        code = ("import sys; sys.modules['PIL'] = None; from polycrew_bridge import cli; sys.exit(cli.main(sys.argv[1:]))")
        p = subprocess.run([sys.executable, "-c", code] + [str(a) for a in args], cwd=str(self.work), env=self.env, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=60)
        return p.returncode, p.stdout.decode(), p.stderr.decode()

    def test_every_command_that_needs_pillow_says_exactly_what_to_install(self):
        (self.work / "s.json").write_text(json.dumps(design.starter("og-image")))
        for args in (("design", "render", "s.json"), ("design", "lint", "s.json"),
                     ("design", "fonts", "fetch", "https://example.test/a.ttf", "--licence", "https://example.test/OFL.txt")):
            code, out, err = self.cli(*args)
            self.assertEqual(code, 1, args)
            self.assertIn("needs Pillow", err)
            self.assertIn('pipx inject polycrew-bridge pillow', err)
            self.assertIn('pip install "polycrew-bridge[studio]"', err)
        code, out, err = self.cli("design", "render", "s.json", "--json")
        self.assertEqual(json.loads(out)["kind"], "missing")
        self.assertIn("pip install", json.loads(out)["error"])
        self.assertFalse((self.work / "polycrew-design").exists())

    def test_new_presets_and_the_font_list_work_without_it(self):
        code, out, err = self.cli("design", "new", "--preset", "og-image", "--out", "card.json")
        self.assertEqual(code, 0, err)
        spec = json.loads((self.work / "card.json").read_text())
        self.assertEqual(design.validate(spec), [])
        code, out, err = self.cli("design", "new", "--preset", "og-image", "--out", "card.json")
        self.assertEqual(code, 1)
        self.assertIn("exists", err)
        code, out, err = self.cli("design", "presets", "--find", "youtube")
        self.assertEqual(code, 0)
        self.assertIn("yt-thumbnail", out)
        self.assertIn("read 2026-", out)
        code, out, err = self.cli("design", "presets", "--id", "nope")
        self.assertEqual(code, 2)
        code, out, err = self.cli("design", "fonts", "list")
        self.assertEqual(code, 0)
        self.assertIn("Pillow is not installed", out)

    def test_the_mcp_tool_gives_the_same_message(self):
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                 {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "bridge_design", "arguments": {"action": "presets", "find": "og"}}},
                 {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "bridge_design", "arguments": {"action": "new", "preset": "og-image"}}}]
        code = ("import sys; sys.modules['PIL'] = None; from polycrew_bridge import cli; sys.exit(cli.main(['mcp']))")
        p = subprocess.run([sys.executable, "-c", code], cwd=str(self.work), env=self.env, input=("\n".join(json.dumps(l) for l in lines) + "\n").encode(),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        rows = {r["id"]: r["result"] for r in map(json.loads, p.stdout.decode().strip().splitlines()) if "id" in r and "result" in r}
        self.assertIn("og-image", rows[2]["content"][0]["text"])
        self.assertEqual(json.loads(rows[3]["content"][0]["text"])["canvas"], {"preset": "og-image"})
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                 {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "bridge_design", "arguments": {"action": "render", "spec": design.starter("og-image")}}}]
        p = subprocess.run([sys.executable, "-c", code], cwd=str(self.work), env=self.env, input=("\n".join(json.dumps(l) for l in lines) + "\n").encode(),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        row = [json.loads(l) for l in p.stdout.decode().strip().splitlines() if '"id": 2' in l or '"id":2' in l][0]["result"]
        self.assertTrue(row["isError"])
        self.assertIn("needs Pillow", row["content"][0]["text"])


@unittest.skipUnless(HAVE_PIL, "the renderer tests need Pillow (pip install pillow); run this file with a Python that has it")
class RenderCase(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.dir = Path(self._d.name)
        self.home = self.dir / "home"
        self._old = os.environ.get("POLYCREW_HOME")
        os.environ["POLYCREW_HOME"] = str(self.home)

    def tearDown(self):
        if self._old is None:
            os.environ.pop("POLYCREW_HOME", None)
        else:
            os.environ["POLYCREW_HOME"] = self._old
        design._catalog_cache.clear()
        self._d.cleanup()

    def write(self, spec, name="spec.json"):
        p = self.dir / name
        p.write_text(json.dumps(spec))
        return str(p)

    def render(self, spec, **kw):
        kw.setdefault("out", str(self.dir / "out"))
        return design.render(self.write(spec), **kw)

    def lint(self, spec, **kw):
        return design.lint(self.write(spec), **kw)

    def kinds(self, spec, **kw):
        return sorted(f["kind"] for f in self.lint(spec, **kw)["findings"])

    def pic(self, name, size, color=(200, 30, 30)):
        p = self.dir / name
        Image.new("RGB", size, color).save(p)
        return name

    def compose(self, spec, target=None):
        target = target or design.targets(spec)[0]
        return design.compose(spec, target, str(self.dir))


class TestRenderer(RenderCase):
    def test_the_starter_for_each_kind_of_preset_renders_at_its_exact_size_and_lints_clean(self):
        for pid in ("og-image", "ig-portrait", "yt-thumbnail", "ig-story", "x-header", "yt-banner", "li-company-cover", "favicon-32", "app-icon-1024"):
            spec = design.starter(pid)
            res = self.render(spec, out=str(self.dir / "out" / pid))
            self.assertTrue(res["ok"], (pid, res))
            if pid not in ("x-header", "yt-banner", "li-company-cover"):                       # a banner 3:1 or flatter cannot also be big on a phone
                self.assertEqual(res["findings"], [], (pid, res["findings"]))
            self.assertEqual([f for f in res["findings"] if f["severity"] == "error"], [], pid)
            f = res["files"][0]
            p = know.preset(pid)
            with Image.open(f["path"]) as im:
                self.assertEqual(im.size, (p["width"], p["height"]), pid)
                self.assertEqual(im.format, "PNG")
            self.assertTrue(f["path"].endswith("spec-%s-%dx%d.png" % (pid, p["width"], p["height"])), f["path"])

    def test_text_lands_in_its_box_in_its_colour_and_nowhere_else(self):
        spec = spec_with([{"type": "fill", "color": "#ffffff"}, text_layer(box=[0.1, 0.1, 0.5, 0.3], color="#000000")])
        res = self.render(spec)
        with Image.open(res["files"][0]["path"]) as raw:
            im = raw.convert("RGB")
        dark = [(x, y) for x in range(0, 600, 3) for y in range(0, 400, 3) if sum(im.getpixel((x, y))) < 200]
        self.assertTrue(dark)
        xs, ys = [p[0] for p in dark], [p[1] for p in dark]
        self.assertGreaterEqual(min(xs), 55)
        self.assertLessEqual(max(xs), 370)
        self.assertGreaterEqual(min(ys), 36)
        self.assertLessEqual(max(ys), 170)

    def test_gradients_follow_their_angle(self):
        spec = spec_with([{"type": "fill", "gradient": {"from": "#000000", "to": "#ffffff", "angle": 180}}])
        im = self.compose(spec)["image"].convert("RGB")
        self.assertLess(sum(im.getpixel((300, 2))), 40)
        self.assertGreater(sum(im.getpixel((300, 397))), 720)
        spec = spec_with([{"type": "fill", "gradient": {"from": "#000000", "to": "#ffffff", "angle": 90}}])
        im = self.compose(spec)["image"].convert("RGB")
        self.assertLess(sum(im.getpixel((2, 200))), 40)
        self.assertGreater(sum(im.getpixel((597, 200))), 720)
        stops = spec_with([{"type": "fill", "gradient": {"stops": [[0, "#ff0000"], [0.5, "#00ff00"], [1, "#0000ff"]], "angle": 90}}])
        im = self.compose(stops)["image"].convert("RGB")
        r, g, b = im.getpixel((300, 200))
        self.assertGreater(g, 200)

    def test_a_scrim_is_strongest_on_the_side_it_comes_from(self):
        for side, strong, weak in (("left", (3, 200), (596, 200)), ("right", (596, 200), (3, 200)), ("top", (300, 3), (300, 396)), ("bottom", (300, 396), (300, 3))):
            spec = spec_with([{"type": "fill", "color": "#ffffff"}, {"type": "scrim", "from": side, "color": "#000000", "opacity": 1.0, "box": [0, 0, 1, 1]}])
            im = self.compose(spec)["image"].convert("RGB")
            self.assertLess(sum(im.getpixel(strong)), 120, side)
            self.assertGreater(sum(im.getpixel(weak)), 650, side)

    def test_shapes_and_a_plate_with_a_focus_point(self):
        self.pic("hero.png", (800, 800), (10, 120, 200))
        spec = spec_with([{"type": "fill", "color": "#ffffff"}, {"type": "plate", "path": "hero.png", "fit": "cover", "box": [0, 0, 0.5, 1]},
                          {"type": "shape", "kind": "rounded", "box": [0.6, 0.1, 0.3, 0.3], "fill": "#00ff00", "radius": 20},
                          {"type": "shape", "kind": "ellipse", "box": [0.6, 0.6, 0.3, 0.3], "fill": "#ff00ff"}])
        im = self.compose(spec)["image"].convert("RGB")
        self.assertEqual(im.getpixel((100, 200)), (10, 120, 200))
        self.assertEqual(im.getpixel((450, 80)), (0, 255, 0))
        self.assertEqual(im.getpixel((450, 300)), (255, 0, 255))
        self.assertEqual(im.getpixel((350, 200)), (255, 255, 255))
        self.assertEqual(im.getpixel((562, 62)), (255, 255, 255))                               # the rounded corner is cut

    def test_one_spec_reflows_to_every_export_and_a_layer_may_override_one_preset(self):
        spec = spec_with([{"type": "fill", "color": "paper"},
                          text_layer(id="h", box=[0.1, 0.1, 0.8, 0.3], overrides={"ig-story": {"box": [0.1, 0.6, 0.8, 0.2]}})],
                         canvas={"preset": "og-image"}, exports=[{"preset": "og-image"}, {"preset": "ig-story"}])
        spec["layers"][1]["size"] = 80
        a = self.compose(spec, design.targets(spec)[0])["texts"]["h"]
        b = self.compose(spec, design.targets(spec)[1])["texts"]["h"]
        self.assertLess(a["ink"][1], 0.25 * 630)
        self.assertGreater(b["ink"][1], 0.58 * 1920)                                            # the override moved it
        self.assertAlmostEqual(b["size"] / a["size"], 1080 / 1200.0, places=2)                  # sizes follow the export's width
        res = self.render(spec)
        self.assertEqual({(f["width"], f["height"]) for f in res["files"]}, {(1200, 630), (1080, 1920)})

    def test_an_override_can_be_keyed_by_the_name_of_a_size_that_is_no_preset(self):
        spec = spec_with([{"type": "fill", "color": "paper"}, text_layer(id="h", box=[0.1, 0.1, 0.8, 0.3], overrides={"wide": {"box": [0.1, 0.6, 0.8, 0.3]}})],
                         exports=[{"width": 600, "height": 400, "name": "base"}, {"width": 600, "height": 400, "name": "wide"}])
        a, b = (self.compose(spec, t)["texts"]["h"]["ink"][1] for t in design.targets(spec))
        self.assertLess(a, 0.3 * 400)
        self.assertGreater(b, 0.55 * 400)

    def test_formats_names_the_single_file_option_and_the_srgb_profile(self):
        spec = design.starter("og-image")
        formats = ["png", "jpg"] + (["webp"] if features.check("webp") else [])
        res = self.render(spec, formats=formats)
        self.assertEqual([f["format"] for f in res["files"]], formats)
        for f in res["files"]:
            with Image.open(f["path"]) as im:
                self.assertEqual(im.size, (1200, 630))
        with Image.open(res["files"][1]["path"]) as jpeg:
            self.assertEqual(jpeg.format, "JPEG")
        try:
            from PIL import ImageCms  # noqa: F401
            with Image.open(res["files"][0]["path"]) as png:
                self.assertTrue(png.info.get("icc_profile"))
        except ImportError:
            pass
        one = design.render(self.write(spec, "b.json"), out=str(self.dir / "single.png"))
        self.assertEqual(one["files"][0]["path"], str(self.dir / "single.png"))
        with self.assertRaises(core.BridgeError):
            design.render(self.write(spec, "c.json"), out=str(self.dir / "x.png"), formats=["png", "jpg"])
        with self.assertRaises(core.BridgeError):
            design.render(self.write(spec, "d.json"), formats=["gif"])

    def test_fonts_are_found_by_family_and_weight_and_the_generic_names_always_work(self):
        faces = design.catalog(str(self.dir))
        self.assertTrue(faces)
        self.assertTrue({"family", "style", "weight", "path", "index", "source"} <= set(faces[0]))
        sans = design.resolve_font("sans", 700, str(self.dir), faces)
        self.assertTrue(sans.get("entry") or sans.get("builtin"))
        none = design.resolve_font("No Such Family", 400, str(self.dir), faces)
        self.assertIsNone(none["entry"])
        fam = next(f for f in faces if not f["italic"])["family"]
        self.assertEqual(design.resolve_font(fam, 400, str(self.dir), faces)["entry"]["family"], fam)


class TestLint(RenderCase):
    def test_a_font_that_is_not_found_is_an_error_that_says_what_to_do(self):
        spec = spec_with([{"type": "fill", "color": "paper"}, text_layer(font="Zzyzx Display:700")])
        res = self.lint(spec)
        self.assertFalse(res["ok"])
        f = next(f for f in res["findings"] if f["kind"] == "font_missing")
        self.assertEqual(f["severity"], "error")
        self.assertIn("fonts fetch", f["message"])
        self.assertIn("sans, serif and mono always work", f["message"])

    def test_text_that_does_not_fit_is_an_overflow_and_that_target_is_not_rendered_unless_forced(self):
        spec = spec_with([{"type": "fill", "color": "paper"}, text_layer(text="This headline is far too long for its small box", size=60, max_lines=1,
                                                                        box=[0.1, 0.1, 0.4, 0.15])])
        self.assertIn("overflow", self.kinds(spec))
        res = self.render(spec)
        self.assertFalse(res["ok"])
        self.assertEqual(res["files"], [])
        self.assertIn("SKIPPED", design.render_text(res))
        forced = self.render(spec, force=True, out=str(self.dir / "forced"))
        self.assertEqual(len(forced["files"]), 1)

    def test_shrink_to_fit_makes_a_headline_fit_and_a_word_wider_than_the_box_is_found(self):
        spec = spec_with([{"type": "fill", "color": "paper"}, text_layer(text="A headline that needs two lines here", size=64, min_size=24, fit="shrink",
                                                                        max_lines=2, box=[0.1, 0.1, 0.6, 0.35])])
        res = self.lint(spec)
        self.assertEqual([f for f in res["findings"] if f["kind"] == "overflow"], [])
        lay = self.compose(spec)["texts"]["t"]
        self.assertLessEqual(len(lay["lines"]), 2)
        self.assertLess(lay["size"], 64)
        wide = spec_with([{"type": "fill", "color": "paper"}, text_layer(text="Supercalifragilisticexpialidocious", size=80, box=[0.1, 0.1, 0.3, 0.3])])
        self.assertIn("overflow", self.kinds(wide))
        self.assertIn("cannot be broken", " ".join(f["message"] for f in self.lint(wide)["findings"]))

    def test_contrast_is_measured_against_the_pixels_behind_the_text(self):
        low = spec_with([{"type": "fill", "color": "#ffffff"}, text_layer(color="#aaaaaa", size=20)])
        f = next(f for f in self.lint(low)["findings"] if f["kind"] == "contrast")
        self.assertEqual(f["severity"], "warning")
        self.assertIn("4.5:1", f["message"])
        self.assertNotIn("contrast", self.kinds(spec_with([{"type": "fill", "color": "#ffffff"}, text_layer(color="#111111")])))
        self.pic("dark.png", (600, 200), (20, 20, 20))
        half = spec_with([{"type": "fill", "color": "#ffffff"},
                          {"type": "plate", "path": "dark.png", "fit": "cover", "box": [0, 0, 0.5, 1]},
                          text_layer(color="#ffffff", size=70, box=[0.05, 0.1, 0.9, 0.3], text="White over half dark")])
        self.assertIn("contrast", self.kinds(half))                                             # the right half of the words sits on white
        scrimmed = spec_with([{"type": "fill", "color": "#ffffff"}, {"type": "scrim", "from": "left", "color": "#000000", "opacity": 1, "kind": "solid", "box": [0, 0, 1, 1]},
                              text_layer(color="#ffffff", size=70, box=[0.05, 0.1, 0.9, 0.3])])
        self.assertNotIn("contrast", self.kinds(scrimmed))
        big = spec_with([{"type": "fill", "color": "#ffffff"}, text_layer(color="#888888", size=120, weight=700, text="Big")])
        self.assertNotIn("contrast", self.kinds(big))                                           # 3.5:1 is enough for large text

    def test_text_outside_the_safe_zone_or_the_canvas_is_found(self):
        spec = spec_with([{"type": "fill", "color": "paper"}, text_layer(size=60, box=[0.0, 0.0, 0.5, 0.2])], canvas={"preset": "og-image"})
        res = self.lint(spec)
        f = next(f for f in res["findings"] if f["kind"] == "safe_zone")
        self.assertIn("safe zone of og-image", f["message"])
        self.assertIn("left", f["message"])
        off = spec_with([{"type": "fill", "color": "paper"}, text_layer(size=60, box=[-0.1, 0.1, 0.5, 0.2])])
        self.assertIn("off_canvas", self.kinds(off))

    def test_tiny_text_is_found_at_the_size_people_see_it(self):
        spec = spec_with([{"type": "fill", "color": "paper"}, text_layer(size=14, box=[0.1, 0.1, 0.8, 0.2])], canvas={"width": 1080, "height": 1350})
        self.assertIn("tiny_text", self.kinds(spec))
        ok = spec_with([{"type": "fill", "color": "paper"}, text_layer(size=44, box=[0.1, 0.1, 0.8, 0.2])], canvas={"width": 1080, "height": 1350})
        self.assertNotIn("tiny_text", self.kinds(ok))

    def test_tight_line_height_and_tracking_too_many_fonts_and_placeholders(self):
        spec = spec_with([{"type": "fill", "color": "paper"}, text_layer(line_height=0.8, tracking=-0.08, text="Two lines of text that wrap here ok")])
        self.assertTrue({"line_height", "tracking"} <= set(self.kinds(spec)))
        many = spec_with([{"type": "fill", "color": "paper"}, text_layer(id="a", font="sans:400", box=[0.1, 0.05, 0.8, 0.15]),
                          text_layer(id="b", font="serif:400", box=[0.1, 0.25, 0.8, 0.15]), text_layer(id="c", font="mono:400", box=[0.1, 0.45, 0.8, 0.15]),
                          text_layer(id="d", font="Zzyzx:400", box=[0.1, 0.65, 0.8, 0.15])])
        self.assertIn("font_missing", self.kinds(many))
        ph = spec_with([{"type": "fill", "color": "paper"}, text_layer(text="Lorem ipsum dolor")])
        self.assertIn("placeholder", self.kinds(ph))
        self.assertIn("placeholder", self.kinds(spec_with([{"type": "fill", "color": "paper"}, text_layer(text="[insert headline]")])))

    def test_a_logo_needs_its_size_and_its_clear_space_and_a_plate_is_not_stretched_beyond_its_size(self):
        self.pic("logo.png", (60, 60))
        small = spec_with([{"type": "fill", "color": "paper"}, {"type": "logo", "path": "logo.png", "box": [0.3, 0.3, 0.025, 0.04]}])
        self.assertIn("logo_small", self.kinds(small))
        edge = spec_with([{"type": "fill", "color": "paper"}, {"type": "logo", "path": "logo.png", "box": [0.0, 0.0, 0.1, 0.15]}])
        self.assertIn("logo_clear_space", self.kinds(edge))
        near = spec_with([{"type": "fill", "color": "paper"}, {"type": "logo", "path": "logo.png", "box": [0.1, 0.5, 0.1, 0.15]},
                          text_layer(box=[0.21, 0.5, 0.5, 0.15], size=40, text="Next to it")])
        self.assertIn("logo_clear_space", self.kinds(near))
        fine = spec_with([{"type": "fill", "color": "paper"}, {"type": "logo", "path": "logo.png", "box": [0.4, 0.4, 0.1, 0.15]}])
        self.assertEqual(self.kinds(fine), [])
        self.pic("tiny.png", (100, 100))
        up = spec_with([{"type": "fill", "color": "paper"}, {"type": "plate", "path": "tiny.png", "box": [0, 0, 1, 1]}])
        self.assertIn("plate_upscaled", self.kinds(up))
        missing = spec_with([{"type": "fill", "color": "paper"}, {"type": "plate", "path": "gone.png", "box": [0, 0, 1, 1]}])
        self.assertIn("plate_missing", self.kinds(missing))

    @unittest.skipIf(RAQM, "this Pillow has libraqm: Bengali is shaped, not refused")
    def test_a_script_that_needs_shaping_is_refused_when_this_pillow_cannot_shape_it(self):
        spec = spec_with([{"type": "fill", "color": "paper"}, text_layer(text="স্বাগতম")])
        f = next(f for f in self.lint(spec)["findings"] if f["kind"] == "needs_shaping")
        self.assertEqual(f["severity"], "error")
        self.assertIn("libraqm", f["message"])
        self.assertEqual(self.render(spec)["files"], [])

    def test_latin_cyrillic_and_greek_need_no_shaping(self):
        spec = spec_with([{"type": "fill", "color": "paper"}, text_layer(text="Café Привет αβγ", size=40)])
        self.assertNotIn("needs_shaping", self.kinds(spec))

    def test_a_bad_spec_is_refused_with_its_problems_and_a_lint_checks_each_target(self):
        with self.assertRaises(core.BridgeError) as e:
            self.lint({"canvas": {"preset": "nope"}, "layers": []})
        self.assertIn("problem", e.exception.message)
        spec = design.starter("og-image")
        spec["exports"] = [{"preset": "og-image"}, {"preset": "ig-story"}]
        res = self.lint(spec)
        self.assertEqual(res["targets"], ["og-image", "ig-story"])
        self.assertEqual(self.lint(spec, only=["yt-thumbnail"])["targets"], ["yt-thumbnail"])


class TestFontsFetch(RenderCase):
    def serve(self, files):
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path in files:
                    body = files[self.path]
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, *a):
                pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        return "http://127.0.0.1:%d" % srv.server_port

    def a_font_file(self):
        for label, path in design.font_files(str(self.dir)):
            if path.lower().endswith(".ttf") and os.path.getsize(path) < 4 << 20:
                return path
        self.fail("no .ttf file in the system font folders to serve as a test download")

    def test_an_open_licence_font_is_saved_with_its_licence_and_then_used_by_family_name(self):
        data = Path(self.a_font_file()).read_bytes()
        licence = b"This Font Software is licensed under the SIL Open Font License, Version 1.1.\nCopyright 2026 Example Authors\n"
        base = self.serve({"/f/Example.ttf": data, "/f/OFL.txt": licence, "/f/note.txt": b"All rights reserved. Do not copy.", "/f/page.woff2": b"wOF2....", "/f/junk.ttf": b"not a font" * 50})
        got = design.fetch_font(base + "/f/Example.ttf", base + "/f/OFL.txt")
        self.assertTrue(got["recognised_licence"])
        self.assertTrue(os.path.isfile(got["path"]) and got["path"].startswith(str(self.home / "fonts")))
        self.assertEqual(Path(got["licence"]).read_bytes(), licence)
        source = Path(got["source"]).read_text()
        self.assertIn("/f/Example.ttf", source)
        self.assertIn("sha256", source)
        faces = design.catalog(str(self.dir))
        self.assertTrue(any(f["source"] == "fetched" and f["family"] == got["family"] for f in faces))
        spec = spec_with([{"type": "fill", "color": "paper"}, text_layer(font="%s:400" % got["family"])])
        self.assertNotIn("font_missing", self.kinds(spec))
        with self.assertRaises(core.BridgeError) as e:                                          # an unknown licence is refused unless the user says so
            design.fetch_font(base + "/f/Example.ttf", base + "/f/note.txt", name="other")
        self.assertIn("not recognised as an open licence", e.exception.message)
        self.assertTrue(design.fetch_font(base + "/f/Example.ttf", base + "/f/note.txt", name="other", accept_unrecognised=True)["path"])
        with self.assertRaises(core.BridgeError) as e:
            design.fetch_font(base + "/f/page.woff2", base + "/f/OFL.txt")
        self.assertIn(".ttf or .otf", e.exception.message)
        with self.assertRaises(core.BridgeError) as e:
            design.fetch_font(base + "/f/junk.ttf", base + "/f/OFL.txt")
        self.assertIn("not a TrueType or OpenType", e.exception.message)
        with self.assertRaises(core.BridgeError):
            design.fetch_font(base + "/f/missing.ttf", base + "/f/OFL.txt")

    def test_only_https_addresses_are_fetched_except_for_a_local_test_server(self):
        for url in ("http://example.test/a.ttf", "ftp://example.test/a.ttf", "file:///etc/passwd"):
            with self.assertRaises(core.BridgeError) as e:
                design.fetch_font(url, "https://example.test/OFL.txt")
            self.assertIn("not an https address", e.exception.message)


@unittest.skipUnless(HAVE_PIL, "the command tests of the renderer need Pillow (pip install pillow)")
class TestCommands(BridgeCase):

    def test_new_lint_render_end_to_end(self):
        code, out, err = self.polycrew("design", "new", "--preset", "og-image", "--out", "card.json")
        self.assertEqual(code, 0, err)
        code, out, err = self.polycrew("design", "lint", "card.json")
        self.assertEqual(code, 0, out + err)
        self.assertIn("clean", out)
        code, got = self.js("design", "render", "card.json")
        self.assertEqual(code, 0, got)
        f = got["files"][0]
        self.assertTrue(f["path"].endswith("card-og-image-1200x630.png"))
        self.assertTrue(os.path.isfile(f["path"]))
        code, got = self.js("design", "render", "card.json", "--preset", "ig-portrait", "--preset", "yt-thumbnail", "--format", "png", "--format", "jpg", "--out", "all")
        self.assertEqual(sorted((x["target"], x["format"]) for x in got["files"]),
                         [("ig-portrait", "jpg"), ("ig-portrait", "png"), ("yt-thumbnail", "jpg"), ("yt-thumbnail", "png")])
        spec = json.loads((self.work / "card.json").read_text())
        spec["layers"][-1]["font"] = "Zzyzx:400"
        (self.work / "bad.json").write_text(json.dumps(spec))
        code, out, err = self.polycrew("design", "lint", "bad.json")
        self.assertEqual(code, 1)
        self.assertIn("ERROR [font_missing]", out)
        code, out, err = self.polycrew("design", "render", "bad.json")
        self.assertEqual(code, 1)
        self.assertIn("SKIPPED og-image", out)
        code, out, err = self.polycrew("design", "lint", "nope.json")
        self.assertEqual(code, 2)

    def test_the_mcp_tool_renders_a_spec_it_is_given(self):
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                 {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "bridge_design", "arguments": {
                     "action": "render", "spec": design.starter("og-image"), "out": str(self.work / "m")}}},
                 {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "bridge_design", "arguments": {"action": "lint", "spec": design.starter("og-image")}}}]
        code, out, err = self.polycrew("mcp", stdin="\n".join(json.dumps(l) for l in lines) + "\n", timeout=120)
        rows = {r["id"]: r["result"] for r in map(json.loads, out.strip().splitlines()) if "id" in r and "result" in r}
        self.assertFalse(rows[2]["isError"], rows[2])
        self.assertIn("wrote", rows[2]["content"][0]["text"])
        self.assertTrue(list((self.work / "m").glob("*.png")))
        self.assertIn("clean", rows[3]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
