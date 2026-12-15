"""`polycrew design`: logos, banners and social cards as layers of data, typeset from real font files and rendered with Pillow.

A spec (`polycrew.design/1`, JSON) holds a canvas (a platform preset from knowledge/platform-presets.json, or a width and a
height), a palette, font roles and layers from the bottom up: fills (solid or gradient), a plate picture, a scrim, shapes, text
blocks and a logo. Boxes are fractions of the canvas, `[x, y, w, h]`, so one spec re-flows to every export preset; text sizes are
pixels of the spec's own canvas and scale with the width of each export; a layer may carry `overrides` for one preset id.

Words are typeset here, never drawn by an image model: a plate is a text-free picture (`polycrew image` makes one). The lint is
computed from the layout and from the pixels behind each text block, with no model: text that overflows or leaves the canvas or
the preset's safe zone, contrast measured with the WCAG formula against the pixels actually behind the words, text too small to
read at the size people see it, a font that is not found, too many fonts, a tight line height or tracking, a logo without its
clear space, a plate stretched beyond its own size, placeholder text, and scripts that need a shaping engine this Pillow lacks.

Pillow is an optional extra (`pip install "polycrew-bridge[studio]"`): everything here imports without it, and every command
except `new` and `fonts list` says what to install. Standard library otherwise. No fonts or pictures are bundled."""
import hashlib
import json
import math
import os
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from . import brand, core, know

SCHEMA = "polycrew.design/1"
INSTALL = ("pipx inject %s pillow    or: pip install \"%s[studio]\"    (python3 -m pip install ... when pip is not on the PATH)"
           % (brand.PACKAGE, brand.PACKAGE))
FONT_EXT = (".ttf", ".otf", ".ttc", ".otc")
GENERIC = {
    "sans": ("Helvetica Neue", "Helvetica", "Arial", "Avenir", "Inter", "Segoe UI", "Noto Sans", "DejaVu Sans", "Liberation Sans", "Roboto"),
    "serif": ("Georgia", "Times New Roman", "Times", "Noto Serif", "DejaVu Serif", "Liberation Serif"),
    "mono": ("Menlo", "Courier New", "Monaco", "Noto Sans Mono", "DejaVu Sans Mono", "Liberation Mono"),
}
WEIGHTS = (("thin", 100), ("hairline", 100), ("extralight", 200), ("ultralight", 200), ("light", 300), ("regular", 400), ("book", 400),
           ("normal", 400), ("roman", 400), ("medium", 500), ("semibold", 600), ("demibold", 600), ("demi", 600), ("extrabold", 800),
           ("ultrabold", 800), ("bold", 700), ("heavy", 800), ("black", 900))
COMPLEX_SCRIPTS = ((0x0590, 0x05FF), (0x0600, 0x06FF), (0x0700, 0x074F), (0x0750, 0x077F), (0x0900, 0x0DFF), (0x0E00, 0x0EFF), (0x0F00, 0x0FFF),
                   (0x1000, 0x109F), (0x1780, 0x17FF), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF))
PLACEHOLDER = re.compile(r"(?i)(lorem ipsum|\bTODO\b|\bTBD\b|\bFIXME\b|\{\{[^}]*\}\}|\[insert[^\]]*\]|\bplaceholder\b|your text here|xxxx)")
OPEN_LICENCE = re.compile(r"(?i)(SIL Open Font License|\bOFL\b|Apache License|\bMIT License\b|Permission is hereby granted|CC0|"
                          r"Creative Commons Zero|Ubuntu Font Licen[cs]e|public domain|GNU (?:General|Lesser) Public License)")
PHONE_WIDTH = 390.0               # the smallest place a social card shows: a phone feed
MIN_DISPLAY_PX = 11.0             # type below this on that screen is too small to read (30 px on a 1080 px canvas shows at 11 px)
LAYER_TYPES = ("fill", "plate", "scrim", "shape", "text", "logo", "image")
_ASSET_CHUNK = 1 << 20
_catalog_cache = {}


# ------------------------------------------------------------------------------------------------------------ Pillow

def pillow():
    """The Pillow modules the renderer needs, or a clear error that says what to install."""
    try:
        import PIL
        from PIL import Image, ImageChops, ImageDraw, ImageFont
    except ImportError:
        raise core.BridgeError("%s design needs Pillow, which is not installed. Install it with: %s" % (brand.COMMAND, INSTALL),
                               code=1, kind="missing")
    return {"PIL": PIL, "Image": Image, "ImageChops": ImageChops, "ImageDraw": ImageDraw, "ImageFont": ImageFont}


def pillow_status():
    """{"present", "version", "webp", "raqm", "freetype"} for `doctor`; nothing is imported when Pillow is absent."""
    try:
        import PIL
        from PIL import features
    except ImportError:
        return {"present": False, "install": INSTALL}
    return {"present": True, "version": getattr(PIL, "__version__", "?"), "webp": bool(features.check("webp")),
            "raqm": bool(features.check("raqm")), "freetype": bool(features.check("freetype2"))}


# ----------------------------------------------------------------------------------------------------------- presets

def presets():
    return know.presets()


def find_presets(words=None):
    words = [w.lower() for w in (words or "").split() if w.strip()]
    rows = presets()
    return [p for p in rows if all(w in ("%s %s %s %s" % (p["id"], p.get("platform"), p.get("use"), p.get("note") or "")).lower() for w in words)]


def need_preset(preset_id):
    p = know.preset(preset_id)
    if not p:
        near = [x["id"] for x in presets() if preset_id.lower() in x["id"].lower() or x["id"].lower() in preset_id.lower()][:6]
        raise core.BridgeError("no preset %r (see `%s design presets`)%s" % (preset_id, brand.COMMAND, "; did you mean %s?" % ", ".join(near) if near else ""),
                               code=2, kind="usage")
    return p


def preset_line(p):
    return "%-18s %5d x %-5d %s: %s (read %s, %s)" % (p["id"], p["width"], p["height"], p.get("platform"), p.get("use"), p.get("read_on"),
                                                      (p.get("confidence") or "").split(";")[0].split("(")[0].strip())


# ----------------------------------------------------------------------------------------------------------- colours

def parse_color(value, palette=None, default=None):
    """(r, g, b, a) from a palette name, "#rgb", "#rrggbb", "#rrggbbaa" or a list of 3 or 4 numbers."""
    if value is None:
        if default is None:
            raise ValueError("a colour is missing")
        return default
    if isinstance(value, (list, tuple)) and len(value) in (3, 4) and all(isinstance(v, (int, float)) for v in value):
        v = [int(max(0, min(255, x))) for x in value]
        return tuple(v + [255]) if len(v) == 3 else tuple(v)
    text = str(value).strip()
    if palette and text in palette and text != palette[text]:
        return parse_color(palette[text], None)
    m = re.fullmatch(r"#([0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})", text)
    if not m:
        raise ValueError("%r is not a colour: use a palette name, #rgb, #rrggbb or #rrggbbaa" % (value,))
    h = m.group(1)
    if len(h) in (3, 4):
        h = "".join(c * 2 for c in h)
    parts = [int(h[i:i + 2], 16) for i in range(0, len(h), 2)]
    return tuple(parts + [255]) if len(parts) == 3 else tuple(parts)


def _lin(c):
    c = c / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


LIN = [_lin(i) for i in range(256)]


def luminance(rgb):
    """Relative luminance of an sRGB colour (WCAG 2.2)."""
    return 0.2126 * LIN[rgb[0]] + 0.7152 * LIN[rgb[1]] + 0.0722 * LIN[rgb[2]]


def contrast(a, b):
    """The WCAG contrast ratio of two colours, 1 to 21."""
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


# ------------------------------------------------------------------------------------------------------------- fonts

def user_fonts_dir():
    return os.path.join(str(core.home()), "fonts")


def system_font_dirs():
    if sys.platform == "darwin":
        dirs = ["/System/Library/Fonts", "/System/Library/Fonts/Supplemental", "/Library/Fonts", "~/Library/Fonts"]
    elif sys.platform.startswith("win"):
        dirs = [os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts")]
    else:
        dirs = ["/usr/share/fonts", "/usr/local/share/fonts", "~/.local/share/fonts", "~/.fonts"]
    return [os.path.expanduser(d) for d in dirs]


def font_dirs(base_dir=None):
    """(label, folder): the `fonts/` folder next to the spec, the folder polycrew fetches into, then the system's."""
    out = []
    if base_dir:
        out.append(("spec", os.path.join(base_dir, "fonts")))
    out.append(("fetched", user_fonts_dir()))
    out += [("system", d) for d in system_font_dirs()]
    return out


def font_files(base_dir=None):
    """[(label, path)] of every font file in those folders."""
    seen, out = set(), []
    for label, folder in font_dirs(base_dir):
        if not os.path.isdir(folder):
            continue
        for root, dirs, files in os.walk(folder):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for f in sorted(files):
                p = os.path.join(root, f)
                if f.lower().endswith(FONT_EXT) and not f.startswith(".") and os.path.realpath(p) not in seen:
                    seen.add(os.path.realpath(p))
                    out.append((label, p))
    return out


def style_weight(style):
    s = re.sub(r"[\s_-]+", "", (style or "").lower())
    for key, w in WEIGHTS:
        if key in s:
            return w
    return 400


def catalog(base_dir=None):
    """[{family, style, weight, italic, path, index, source}] for every readable face (needs Pillow to read the names)."""
    P = pillow()
    out = []
    for label, path in font_files(base_dir):
        try:
            key = (path, os.path.getmtime(path), os.path.getsize(path))
        except OSError:
            continue
        if key not in _catalog_cache:
            faces = []
            for i in range(0, 48):
                try:
                    f = P["ImageFont"].truetype(path, 12, index=i)
                    fam, style = f.getname()
                except (OSError, ValueError, TypeError):
                    break
                faces.append({"family": fam, "style": style or "Regular", "weight": style_weight(style),
                              "italic": bool(re.search(r"(?i)italic|oblique", style or "")), "path": path, "index": i})
                if not path.lower().endswith((".ttc", ".otc")):
                    break
            _catalog_cache[key] = faces
        out += [dict(face, source=label) for face in _catalog_cache[key]]
    return out


def _norm(name):
    return re.sub(r"[^a-z0-9]+", "", (name or "").lower())


def parse_font(value, weight=None):
    """(family, weight) from "Family:700", "Family", or {"family", "weight"}."""
    if isinstance(value, dict):
        return str(value.get("family") or ""), int(value.get("weight") or weight or 400)
    text = str(value or "")
    fam, _, w = text.partition(":")
    return fam.strip(), int(w) if w.strip().isdigit() else int(weight or 400)


def resolve_font(family, weight, base_dir=None, faces=None):
    """{"entry" or None, "note", "exact"}: the best face of a family for a weight (never an italic), or the generic fallbacks."""
    faces = faces if faces is not None else catalog(base_dir)
    wanted = [family] if family.lower() not in GENERIC else list(GENERIC[family.lower()])
    for name in wanted:
        mine = [f for f in faces if _norm(f["family"]) == _norm(name)]
        if not mine:
            continue
        upright = [f for f in mine if not f["italic"]] or mine
        best = min(upright, key=lambda f: (abs(f["weight"] - weight), 0 if f["source"] == "spec" else 1 if f["source"] == "fetched" else 2))
        return {"entry": best, "exact": best["weight"] == weight, "note": None if best["weight"] == weight else
                "%s has no weight %d here: %s (%d) is used" % (best["family"], weight, best["style"], best["weight"])}
    if family.lower() in GENERIC:
        return {"entry": None, "builtin": True, "exact": False, "note": "no %s font found on this system: Pillow's built-in font is used" % family.lower()}
    return {"entry": None, "exact": False, "note": None}


def load_font(P, found, size):
    size = max(1, int(round(size)))
    if found.get("entry"):
        e = found["entry"]
        return P["ImageFont"].truetype(e["path"], size, index=e["index"])
    try:
        return P["ImageFont"].load_default(size)
    except TypeError:
        raise core.BridgeError("this Pillow has no scalable built-in font and no system font was found: install a font or Pillow 10.1 or newer",
                               code=1, kind="missing")


# -------------------------------------------------------------------------------------------------------------- spec

def load_spec(source, base_dir=None):
    """(spec dict, base folder) from a path or a dict."""
    if isinstance(source, dict):
        return source, os.path.abspath(base_dir or os.getcwd())
    path = os.path.abspath(os.path.expanduser(str(source or "")))
    try:
        with open(path, encoding="utf-8") as f:
            spec = json.load(f)
    except OSError as e:
        raise core.BridgeError("cannot read the design spec %s: %s" % (path, e.strerror or e), code=2, kind="usage")
    except ValueError as e:
        raise core.BridgeError("the design spec %s is not valid JSON: %s" % (path, e), code=2, kind="usage")
    return spec, os.path.dirname(path)


def validate(spec):
    """[problem, ...]: what is wrong with the shape of a spec (empty when it can be rendered)."""
    bad = []
    if not isinstance(spec, dict):
        return ["the spec must be a JSON object"]
    if spec.get("schema") not in (None, SCHEMA):
        bad.append("schema is %r; this tool reads %s" % (spec.get("schema"), SCHEMA))
    canvas = spec.get("canvas")
    if not isinstance(canvas, dict):
        bad.append("canvas is missing: {\"preset\": ID} or {\"width\": W, \"height\": H}")
    elif canvas.get("preset"):
        if not know.preset(str(canvas["preset"])):
            bad.append("canvas.preset %r is no preset id (see `%s design presets`)" % (canvas["preset"], brand.COMMAND))
    elif not (isinstance(canvas.get("width"), int) and isinstance(canvas.get("height"), int) and 16 <= canvas["width"] <= 8192 and 16 <= canvas["height"] <= 8192):
        bad.append("canvas needs a preset id, or whole-number width and height between 16 and 8192")
    layers = spec.get("layers")
    if not isinstance(layers, list) or not layers:
        bad.append("layers must be a list with at least one layer")
        layers = []
    palette = spec.get("palette") or {}
    if not isinstance(palette, dict):
        bad.append("palette must be an object of colour names")
        palette = {}
    for name, value in palette.items():
        try:
            parse_color(value, None)
        except ValueError as e:
            bad.append("palette.%s: %s" % (name, e))
    ids = set()
    for i, layer in enumerate(layers):
        tag = "layer %d" % (i + 1)
        if not isinstance(layer, dict):
            bad.append("%s is not an object" % tag)
            continue
        kind = layer.get("type")
        tag = "layer %d (%s%s)" % (i + 1, kind, " %s" % layer["id"] if layer.get("id") else "")
        if kind not in LAYER_TYPES:
            bad.append("%s: type must be one of %s" % (tag, ", ".join(LAYER_TYPES[:-1])))
            continue
        if layer.get("id"):
            if layer["id"] in ids:
                bad.append("%s: the id is used twice" % tag)
            ids.add(layer["id"])
        box = layer.get("box")
        if box is not None and not (isinstance(box, list) and len(box) == 4 and all(isinstance(v, (int, float)) for v in box) and box[2] > 0 and box[3] > 0):
            bad.append("%s: box is [x, y, w, h] as fractions of the canvas, with w and h above 0" % tag)
        if kind in ("text",) and not isinstance(layer.get("text"), str):
            bad.append("%s: text is missing" % tag)
        if kind == "text" and not isinstance(layer.get("size"), (int, float)):
            bad.append("%s: size (pixels on the spec's canvas) is missing" % tag)
        if kind == "text" and box is None:
            bad.append("%s: a text block needs a box" % tag)
        if kind in ("plate", "logo", "image") and not layer.get("path"):
            bad.append("%s: path is missing" % tag)
        if kind in ("logo", "image") and box is None:
            bad.append("%s: a logo needs a box" % tag)
        for key in ("color", "fill", "stroke"):
            if layer.get(key) is not None:
                try:
                    parse_color(layer[key], palette)
                except ValueError as e:
                    bad.append("%s: %s" % (tag, e))
        g = layer.get("gradient")
        if g is not None:
            stops = g.get("stops") if isinstance(g, dict) else None
            if not (isinstance(g, dict) and (stops or (g.get("from") is not None and g.get("to") is not None))):
                bad.append("%s: gradient needs from and to colours, or stops" % tag)
    exports = spec.get("exports")
    for e in exports or []:
        if not isinstance(e, dict) or not (e.get("preset") or (e.get("width") and e.get("height"))):
            bad.append("exports hold {\"preset\": ID} or {\"width\": W, \"height\": H}")
        elif e.get("preset") and not know.preset(str(e["preset"])):
            bad.append("exports: %r is no preset id" % e["preset"])
    return bad


def targets(spec, only=None):
    """[{"id", "width", "height", "preset"}] to render: the named presets, else the spec's exports, else its own canvas."""
    out = []
    if only:
        for pid in only:
            p = need_preset(pid)
            out.append({"id": p["id"], "width": p["width"], "height": p["height"], "preset": p})
        return out
    for e in spec.get("exports") or [dict(spec["canvas"])]:
        if e.get("preset"):
            p = know.preset(str(e["preset"]))
            out.append({"id": p["id"], "width": p["width"], "height": p["height"], "preset": p})
        else:
            out.append({"id": str(e.get("name") or "canvas"), "width": int(e["width"]), "height": int(e["height"]), "preset": None,
                        "safe": e.get("safe")})
    return out


def base_size(spec):
    c = spec["canvas"]
    if c.get("preset"):
        p = know.preset(str(c["preset"]))
        return p["width"], p["height"]
    return int(c["width"]), int(c["height"])


def starter(preset_id, plate=None, logo=None):
    """A spec to begin from, for a preset: a fill, one accent rule, a headline and a support line inside the safe zone."""
    p = need_preset(preset_id)
    W, H = p["width"], p["height"]
    z = p.get("safe_zone") or {}
    left, right, top, bottom = [z[k] if isinstance(z.get(k), (int, float)) else d
                                for k, d in (("left", 0.06 * W), ("right", 0.06 * W), ("top", 0.06 * H), ("bottom", 0.06 * H))]
    sx, sy, sw, sh = left / W + 0.004, top / H, 1 - (left + right) / W - 0.008, 1 - (top + bottom) / H
    spec = {"schema": SCHEMA, "canvas": {"preset": p["id"]}, "palette": {"ink": "#111111", "paper": "#f6f1e7", "accent": "#d9480f"},
            "fonts": {"display": "sans:700", "text": "sans:400"}, "layers": [{"type": "fill", "color": "paper"}],
            "exports": [{"preset": p["id"]}],
            "notes": "Replace the words and the palette; `%s design lint` checks the result. Sizes are pixels of this canvas." % brand.COMMAND}
    layers = spec["layers"]
    if W <= 128 or H <= 128:                                          # an icon: one letter on a block of colour
        layers[0] = {"type": "fill", "color": "accent"}
        layers.append({"type": "text", "id": "monogram", "text": "A", "font": "display", "size": round(H * 0.6), "color": "paper", "align": "center",
                       "valign": "middle", "box": [0.1, 0.1, 0.8, 0.8], "line_height": 1.0})
        return spec
    wide = W / float(H) >= 1.4
    ink = "paper" if (plate and wide) else "ink"
    if plate and wide:                                                # a picture across the canvas, calmed on the text side
        layers += [{"type": "plate", "path": plate, "fit": "cover", "focus": [0.5, 0.5], "box": [0, 0, 1, 1]},
                   {"type": "scrim", "from": "left", "color": "ink", "opacity": 0.6, "box": [0, 0, 0.75, 1]}]
    elif plate:                                                       # a picture over the top of a tall canvas, the words on paper below
        layers.append({"type": "plate", "path": plate, "fit": "cover", "focus": [0.5, 0.5], "box": [0, 0, 1, 0.52]})
    if wide:
        head = round(min(W * 0.075, H * 0.14))
        y = sy + sh * 0.22
        rule = [sx, y, 0.09 * sw, max(0.012, 8.0 / H)]
        headline = [sx, y + 0.06, 0.78 * sw, 0.36 * sh]
        support = [sx, y + 0.06 + 0.4 * sh, 0.86 * sw, 0.2 * sh]
        lines = (2, 2)
    else:
        head = round(min(W * 0.085, H * 0.07))
        y = max(sy + sh * 0.56, 0.58 if plate else 0)
        rule = [sx, y, 0.14 * sw, max(0.004, 8.0 / H)]
        headline = [sx, y + 0.02, sw, 0.2 * sh]
        support = [sx, y + 0.02 + 0.22 * sh, 0.86 * sw, 0.14 * sh]
        lines = (3, 3)
    head = min(head, int(headline[3] * H / (lines[0] * 1.1)))            # a banner as flat as 3:1 has little height: fit the boxes
    sup = min(max(round(head * 0.45), round(W * 0.034)), int(support[3] * H / (lines[1] * 1.35)))
    layers += [{"type": "shape", "id": "rule", "kind": "rect", "box": rule, "fill": "accent"},
               {"type": "text", "id": "headline", "text": "Your headline in about eight words", "font": "display", "size": head, "min_size": round(head * 0.6),
                "fit": "shrink", "max_lines": lines[0], "color": ink, "align": "left", "valign": "top", "line_height": 1.1, "tracking": -0.01, "box": headline},
               {"type": "text", "id": "support", "text": "One supporting line that says what happens next", "font": "text", "size": sup,
                "min_size": round(sup * 0.85), "fit": "shrink", "max_lines": lines[1], "color": ink, "align": "left", "valign": "top",
                "line_height": 1.35, "box": support}]
    if logo:
        layers.append({"type": "logo", "path": logo, "fit": "contain", "box": [sx, 1 - bottom / H - 0.1, 0.2, 0.1]})
    return spec


# ------------------------------------------------------------------------------------------------------------- layout

def _merge(layer, preset_id):
    over = (layer.get("overrides") or {}).get(preset_id) if preset_id else None
    return dict(layer, **over) if isinstance(over, dict) else layer


def _px(box, W, H):
    x, y, w, h = box
    return (int(round(x * W)), int(round(y * H)), int(round(w * W)), int(round(h * H)))


def needs_shaping(text):
    for ch in text or "":
        o = ord(ch)
        if any(a <= o <= b for a, b in COMPLEX_SCRIPTS):
            return True
    return False


def _tracked_width(font, text, track):
    return font.getlength(text) + track * len(text) if track else font.getlength(text)


def wrap(font, text, max_w, track=0.0):
    """(lines, widest word that does not fit or None): greedy line breaking by measured width."""
    lines, too_wide = [], None
    for para in str(text).split("\n"):
        words = para.split(" ")
        cur = ""
        for w in words:
            try_ = w if not cur else cur + " " + w
            if _tracked_width(font, try_, track) <= max_w or not cur:
                cur = try_
            else:
                lines.append(cur)
                cur = w
            if _tracked_width(font, w, track) > max_w and (too_wide is None or len(w) > len(too_wide)):
                too_wide = w
        lines.append(cur)
    return lines, too_wide


def layout_text(P, layer, W, H, scale, found, preset_id=None):
    """The laid-out lines of a text layer: {"lines", "size", "font", "pitch", "ink" (x0, y0, x1, y1), "box", "problems": [...]}."""
    box = _px(layer["box"], W, H)
    size = float(layer["size"]) * scale
    low = float(layer.get("min_size", layer["size"])) * scale if layer.get("fit", "shrink" if layer.get("min_size") else "none") == "shrink" else size
    low = min(low, size)
    lh = float(layer.get("line_height", 1.2))
    track = float(layer.get("tracking", 0.0))
    max_w = box[2]
    if layer.get("max_width"):
        max_w = min(max_w, float(layer["max_width"]) * W)
    max_lines = int(layer["max_lines"]) if layer.get("max_lines") else None
    text = str(layer["text"])
    s = size
    while True:
        font = load_font(P, found, s)
        lines, too_wide = wrap(font, text, max_w, track * s)
        pitch = s * lh
        fits = (not too_wide) and (max_lines is None or len(lines) <= max_lines) and len(lines) * pitch <= box[3] + 0.5
        if fits or s <= low + 0.01:
            break
        s = max(low, s - max(1.0, s * 0.03))
    problems = []
    if too_wide:
        problems.append("the word %r is wider than the text's max width (%d px) and cannot be broken" % (too_wide, max_w))
    if max_lines is not None and len(lines) > max_lines:
        problems.append("%d lines at the smallest size, but max_lines is %d" % (len(lines), max_lines))
    if len(lines) * pitch > box[3] + 0.5:
        problems.append("the text is %d px tall and its box is %d px tall" % (round(len(lines) * pitch), box[3]))
    asc, desc = font.getmetrics()
    pitch = s * lh
    total = len(lines) * pitch
    valign = layer.get("valign", "top")
    top = box[1] + (0 if valign == "top" else (box[3] - total) / 2.0 if valign == "middle" else box[3] - total)
    align = layer.get("align", "left")
    placed, x0, y0, x1, y1 = [], None, None, None, None
    for i, line in enumerate(lines):
        w = _tracked_width(font, line, track * s)
        left = box[0] if align == "left" else box[0] + (max_w - w) / 2.0 if align == "center" else box[0] + max_w - w
        if align == "center" and max_w < box[2]:
            left = box[0] + (box[2] - w) / 2.0
        if align == "right" and max_w < box[2]:
            left = box[0] + box[2] - w
        y = top + i * pitch + (pitch - (asc + desc)) / 2.0
        placed.append((left, y, line))
        if line.strip():
            bb = font.getbbox(line, anchor="la")
            ex = track * s * max(0, len(line) - 1)
            ix0, iy0, ix1, iy1 = left + bb[0], y + bb[1], left + bb[2] + ex, y + bb[3]
            x0 = ix0 if x0 is None else min(x0, ix0)
            y0 = iy0 if y0 is None else min(y0, iy0)
            x1 = ix1 if x1 is None else max(x1, ix1)
            y1 = iy1 if y1 is None else max(y1, iy1)
    ink = (x0, y0, x1, y1) if x0 is not None else (box[0], box[1], box[0], box[1])
    return {"lines": placed, "size": s, "font": font, "pitch": pitch, "ink": ink, "box": box, "problems": problems, "tracking": track * s}


def _draw_line(P, draw, left, y, line, font, fill, track):
    if not track:
        draw.text((left, y), line, font=font, fill=fill, anchor="la")
        return
    x = left
    for ch in line:
        draw.text((x, y), ch, font=font, fill=fill, anchor="la")
        x += font.getlength(ch) + track


# ------------------------------------------------------------------------------------------------------------ compose

def _alpha(rgba, opacity):
    if opacity is None or opacity >= 1:
        return rgba
    return rgba[:3] + (int(round(rgba[3] * max(0.0, opacity))),)


def _gradient(P, size, g, palette):
    """An RGBA image of a linear gradient: CSS angles (0 = to the top, 90 = to the right, 180 = to the bottom)."""
    Image = P["Image"]
    W, H = size
    stops = g.get("stops")
    if not stops:
        stops = [[0, g["from"]], [1, g["to"]]]
    cols = [(float(p), parse_color(c, palette)) for p, c in stops]
    cols.sort(key=lambda s: s[0])
    n = 1024
    strip = Image.new("RGBA", (n, 2))
    px = strip.load()
    for i in range(n):
        t = i / (n - 1.0)
        if t <= cols[0][0]:
            c = cols[0][1]
        elif t >= cols[-1][0]:
            c = cols[-1][1]
        else:
            for (p0, c0), (p1, c1) in zip(cols, cols[1:]):
                if p0 <= t <= p1:
                    k = (t - p0) / (p1 - p0) if p1 > p0 else 0
                    c = tuple(int(round(c0[j] + (c1[j] - c0[j]) * k)) for j in range(4))
                    break
        px[i, 0] = c
        px[i, 1] = c
    ang = math.radians(float(g.get("angle", 180)))
    dx, dy = math.sin(ang), -math.cos(ang)
    ext = abs(W * dx) + abs(H * dy) or 1.0
    cx, cy = W / 2.0, H / 2.0
    a, b = n * dx / ext, n * dy / ext
    c0 = n * (0.5 - (cx * dx + cy * dy) / ext)
    return strip.transform((W, H), Image.AFFINE, (a, b, c0, 0, 0, 0.5), resample=Image.BILINEAR)


def _paste(P, canvas, layer_img, x, y, opacity=None):
    Image = P["Image"]
    if opacity is not None and opacity < 1:
        a = layer_img.getchannel("A").point(lambda v: int(v * max(0.0, opacity)))
        layer_img = layer_img.copy()
        layer_img.putalpha(a)
    over = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    over.paste(layer_img, (x, y))
    canvas.alpha_composite(over)


def _smooth(v):
    t = v / 255.0
    return int(round((t * t * (3 - 2 * t)) * 255))


def compose(spec, target, base_dir, check=True, faces=None):
    """Draw every layer for one target. Returns {"image", "findings": [...], "texts": {id: layout}}; findings are lint results."""
    P = pillow()
    Image, ImageDraw = P["Image"], P["ImageDraw"]
    W, H = target["width"], target["height"]
    bw, _bh = base_size(spec)
    scale = W / float(bw)
    pid = target["id"]                                                   # a layer's overrides are keyed by the export's preset id or name
    palette = spec.get("palette") or {}
    faces = faces if faces is not None else catalog(base_dir)
    findings, texts, drawn = [], {}, []
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    roles = spec.get("fonts") or {}
    disp = min(1.0, PHONE_WIDTH / W)

    def add(layer_id, kind, severity, message):
        findings.append({"layer": layer_id, "kind": kind, "severity": severity, "message": message, "target": target["id"]})

    for i, raw in enumerate(spec["layers"]):
        layer = _merge(raw, pid)
        lid = layer.get("id") or "%s-%d" % (layer["type"], i + 1)
        kind = layer["type"]
        opacity = layer.get("opacity")
        box = _px(layer["box"], W, H) if layer.get("box") else (0, 0, W, H)
        if kind == "fill":
            if layer.get("gradient"):
                _paste(P, canvas, _gradient(P, (W, H), layer["gradient"], palette), 0, 0, opacity)
            else:
                _paste(P, canvas, Image.new("RGBA", (W, H), _alpha(parse_color(layer.get("color"), palette, (255, 255, 255, 255)), opacity)), 0, 0)
        elif kind == "plate":
            _plate(P, canvas, layer, lid, box, base_dir, opacity, add)
        elif kind == "scrim":
            _scrim(P, canvas, layer, box, palette, opacity)
        elif kind == "shape":
            _shape(P, canvas, layer, box, palette, scale, opacity)
        elif kind in ("logo", "image"):
            r = _logo(P, canvas, layer, lid, box, base_dir, opacity, add)
            if r:
                drawn.append((lid, "logo", r))
        elif kind == "text":
            _text(P, canvas, layer, lid, target, scale, disp, roles, palette, base_dir, faces, check, texts, drawn, add)
    return {"image": canvas, "findings": findings, "texts": texts, "drawn": drawn, "scale": scale}


def _asset(base_dir, path):
    p = os.path.expanduser(str(path))
    return p if os.path.isabs(p) else os.path.join(base_dir, p)


def _plate(P, canvas, layer, lid, box, base_dir, opacity, add):
    Image = P["Image"]
    path = _asset(base_dir, layer["path"])
    try:
        src = Image.open(path)
        src.load()
    except (OSError, ValueError) as e:
        add(lid, "plate_missing", "error", "the plate %s cannot be opened: %s" % (layer["path"], e))
        return
    src = src.convert("RGBA")
    x, y, w, h = box
    fit = layer.get("fit", "cover")
    if fit == "contain":
        k = min(w / float(src.width), h / float(src.height))
        size = (max(1, int(src.width * k)), max(1, int(src.height * k)))
        piece = src.resize(size, Image.LANCZOS)
        ox, oy = x + (w - size[0]) // 2, y + (h - size[1]) // 2
    else:
        k = max(w / float(src.width), h / float(src.height))
        size = (max(w, int(math.ceil(src.width * k))), max(h, int(math.ceil(src.height * k))))
        big = src.resize(size, Image.LANCZOS)
        fx, fy = (layer.get("focus") or [0.5, 0.5])[:2]
        cx = int(max(0, min(size[0] - w, fx * size[0] - w / 2.0)))
        cy = int(max(0, min(size[1] - h, fy * size[1] - h / 2.0)))
        piece = big.crop((cx, cy, cx + w, cy + h))
        ox, oy = x, y
    if k > 1.05:
        add(lid, "plate_upscaled", "warning", "the plate is %dx%d and is stretched %.2fx to fill its box: a plate is never made larger than its own size"
            % (src.width, src.height, k))
    # a plate outside the canvas is cut at the edge
    _paste(P, canvas, piece, ox, oy, opacity)


def _scrim(P, canvas, layer, box, palette, opacity):
    Image = P["Image"]
    x, y, w, h = box
    color = parse_color(layer.get("color"), palette, (0, 0, 0, 255))
    strength = float(layer.get("opacity", 0.5)) if opacity is None else float(opacity)
    side = layer.get("from", "bottom")
    ramp = Image.linear_gradient("L")                                  # black at the top, white at the bottom
    ramps = {"bottom": ramp, "top": ramp.transpose(Image.FLIP_TOP_BOTTOM), "right": ramp.transpose(Image.ROTATE_90),
             "left": ramp.transpose(Image.ROTATE_90).transpose(Image.FLIP_LEFT_RIGHT)}
    if side not in ramps:
        raise core.BridgeError("a scrim comes from top, bottom, left or right, not %r" % side, code=2, kind="usage")
    lut = [255] * 256 if layer.get("kind") == "solid" else [_smooth(v) for v in range(256)]
    mask = ramps[side].point(lut).resize((w, h), Image.BILINEAR)
    mask = mask.point(lambda v: int(v * max(0.0, min(1.0, strength)) * (color[3] / 255.0)))
    solid = Image.new("RGBA", (w, h), color[:3] + (255,))
    solid.putalpha(mask)
    _paste(P, canvas, solid, x, y)


def _shape(P, canvas, layer, box, palette, scale, opacity):
    Image, ImageDraw = P["Image"], P["ImageDraw"]
    x, y, w, h = box
    layer_img = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer_img)
    fill = _alpha(parse_color(layer["fill"], palette), opacity) if layer.get("fill") is not None else None
    stroke = _alpha(parse_color(layer["stroke"], palette), opacity) if layer.get("stroke") is not None else None
    sw = max(1, int(round(float(layer.get("stroke_width", 2)) * scale))) if stroke else 0
    kind = layer.get("kind", "rect")
    rect = [x, y, x + w - 1, y + h - 1]
    if kind == "rounded":
        d.rounded_rectangle(rect, radius=float(layer.get("radius", 16)) * scale, fill=fill, outline=stroke, width=sw)
    elif kind == "ellipse":
        d.ellipse(rect, fill=fill, outline=stroke, width=sw)
    elif kind == "line":
        d.line([(x, y), (x + w, y + h)], fill=stroke or fill, width=max(1, sw or int(round(2 * scale))))
    else:
        d.rectangle(rect, fill=fill, outline=stroke, width=sw)
    canvas.alpha_composite(layer_img)


def _logo(P, canvas, layer, lid, box, base_dir, opacity, add):
    Image = P["Image"]
    path = _asset(base_dir, layer["path"])
    try:
        src = Image.open(path)
        src.load()
    except (OSError, ValueError) as e:
        add(lid, "logo_missing", "error", "the logo %s cannot be opened: %s" % (layer["path"], e))
        return None
    src = src.convert("RGBA")
    x, y, w, h = box
    k = min(w / float(src.width), h / float(src.height))
    size = (max(1, int(src.width * k)), max(1, int(src.height * k)))
    piece = src.resize(size, Image.LANCZOS)
    ox = x + ((w - size[0]) // 2 if layer.get("align", "left") == "center" else (w - size[0] if layer.get("align") == "right" else 0))
    oy = y + (h - size[1]) // 2
    _paste(P, canvas, piece, ox, oy, opacity)
    return (ox, oy, ox + size[0], oy + size[1])


def _text(P, canvas, layer, lid, target, scale, disp, roles, palette, base_dir, faces, check, texts, drawn, add):
    Image, ImageDraw = P["Image"], P["ImageDraw"]
    W, H = target["width"], target["height"]
    ref = layer.get("font") or "sans"
    spec_font = roles.get(ref, ref)
    family, weight = parse_font(spec_font, layer.get("weight"))
    if layer.get("weight"):
        weight = int(layer["weight"])
    found = resolve_font(family, weight, base_dir, faces)
    if not found.get("entry") and not found.get("builtin"):
        add(lid, "font_missing", "error", "the font %r is not found (looked in the spec's fonts folder, %s, and the system's): `%s design fonts list` shows what "
            "is usable; `%s design fonts fetch URL --licence URL` saves an open-licence font; sans, serif and mono always work" % (
                family, core.short(user_fonts_dir()), brand.COMMAND, brand.COMMAND))
        return
    if found.get("note"):
        add(lid, "font_weight" if found.get("entry") else "font_fallback", "warning", found["note"])
    text = str(layer["text"])
    if needs_shaping(text) and not _raqm():
        add(lid, "needs_shaping", "error", "this text needs a shaping engine (joined or stacked letters) that this Pillow does not have: use a Pillow built "
            "with libraqm (check PIL.features.check('raqm')), or set it as a picture another way")
        return
    if PLACEHOLDER.search(text):
        add(lid, "placeholder", "error", "the text still holds a placeholder: %s" % PLACEHOLDER.search(text).group(0))
    lay = layout_text(P, layer, W, H, scale, found)
    texts[lid] = lay
    for problem in lay["problems"]:
        add(lid, "overflow", "error", problem)
    color = parse_color(layer.get("color"), palette, (0, 0, 0, 255))
    ink = lay["ink"]
    if check:
        _text_checks(P, canvas, layer, lid, lay, color, target, disp, weight, add)
    if ink[0] < -0.5 or ink[1] < -0.5 or ink[2] > W + 0.5 or ink[3] > H + 0.5:
        add(lid, "off_canvas", "error", "the text runs outside the canvas")
    over = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    fill = _alpha(color, layer.get("opacity"))
    for left, y, line in lay["lines"]:
        if line:
            _draw_line(P, d, left, y, line, lay["font"], fill, lay["tracking"])
    canvas.alpha_composite(over)
    drawn.append((lid, "text", tuple(int(round(v)) for v in ink)))
    lay["family"] = found["entry"]["family"] if found.get("entry") else family


def _raqm():
    from PIL import features
    return bool(features.check("raqm"))


def _text_checks(P, canvas, layer, lid, lay, color, target, disp, weight, add):
    Image = P["Image"]
    size_disp = lay["size"] * disp
    bold = weight >= 700
    if size_disp < MIN_DISPLAY_PX:
        add(lid, "tiny_text", "warning", "the text is %.1f px tall on a %d px wide screen (%d px canvas): under %d px is too small to read there"
            % (size_disp, int(PHONE_WIDTH if target["width"] > PHONE_WIDTH else target["width"]), target["width"], int(MIN_DISPLAY_PX)))
    if layer.get("line_height", 1.2) < 1.0:
        add(lid, "line_height", "warning", "line height %.2f is under 1.0: lines touch" % layer.get("line_height", 1.2))
    if layer.get("tracking", 0) < -0.04:
        add(lid, "tracking", "warning", "tracking %.3f em is under -0.04: letters collide" % layer["tracking"])
    x0, y0, x1, y1 = [int(round(v)) for v in lay["ink"]]
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(target["width"], x1), min(target["height"], y1)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return
    region = canvas.crop((x0, y0, x1, y1))
    flat = Image.new("RGBA", region.size, (255, 255, 255, 255))
    flat.alpha_composite(region)
    flat = flat.convert("RGB")
    step = max(1, int(math.sqrt(flat.width * flat.height / 20000.0)))
    if step > 1:
        flat = flat.reduce(step)
    ratios = sorted(contrast(px, color[:3]) for px in flat.getdata())
    low = ratios[int(len(ratios) * 0.10)]
    large = size_disp >= 24 or (bold and size_disp >= 18.66)
    need = 3.0 if large else 4.5
    if low < need:
        add(lid, "contrast", "warning", "contrast %.2f:1 against the pixels behind the text (10th percentile), %.1f:1 is needed for %s text; use a "
            "scrim, a panel or a lighter or darker colour (lightness, not hue)" % (low, need, "large" if large else "normal"))


# --------------------------------------------------------------------------------------------------------------- lint

def lint_target(spec, target, base_dir, faces=None):
    """The findings for one target, with the render they were measured on."""
    got = compose(spec, target, base_dir, True, faces)
    findings = got["findings"]
    p = target.get("preset")
    safe = (p or {}).get("safe_zone") or target.get("safe") or None
    W, H = target["width"], target["height"]
    if isinstance(safe, dict):
        box = (safe.get("left") or 0, safe.get("top") or 0, W - (safe.get("right") or 0), H - (safe.get("bottom") or 0))
        for lid, kind, (x0, y0, x1, y1) in got["drawn"]:
            tol = 2.0                                                      # a glyph's side bearing and anti-aliasing are not a crossing
            sides = [name for name, bad in (("left", x0 < box[0] - tol), ("top", y0 < box[1] - tol), ("right", x1 > box[2] + tol), ("bottom", y1 > box[3] + tol)) if bad]
            if sides:
                findings.append({"layer": lid, "kind": "safe_zone", "severity": "warning", "target": target["id"],
                                 "message": "the %s crosses the safe zone of %s on the %s side (safe box %d,%d to %d,%d)" % (
                                     kind, target["id"], ", ".join(sides), box[0], box[1], box[2], box[3])})
    for rect in (p or {}).get("keep_out") or target.get("keep_out") or []:
        for lid, kind, (x0, y0, x1, y1) in got["drawn"]:
            if x0 < rect[2] and x1 > rect[0] and y0 < rect[3] and y1 > rect[1]:
                findings.append({"layer": lid, "kind": "keep_out", "severity": "warning", "target": target["id"],
                                 "message": "the %s overlaps an area the platform covers (%s)" % (kind, rect)})
    fams = set(t.get("family") for t in got["texts"].values() if t.get("family"))
    if len(fams) > 3:
        findings.append({"layer": None, "kind": "font_count", "severity": "warning", "target": target["id"],
                         "message": "%d font families are used (%s): one or two are enough" % (len(fams), ", ".join(sorted(fams)))})
    for lid, kind, (x0, y0, x1, y1) in got["drawn"]:
        if kind != "logo":
            continue
        h = y1 - y0
        if h < 16:
            findings.append({"layer": lid, "kind": "logo_small", "severity": "warning", "target": target["id"],
                             "message": "the logo is %d px tall: under 16 px it cannot be read" % h})
        clear = h / 2.0
        if x0 < clear or y0 < clear or x1 > W - clear or y1 > H - clear:
            findings.append({"layer": lid, "kind": "logo_clear_space", "severity": "warning", "target": target["id"],
                             "message": "the logo is closer than half its height (%d px) to the canvas edge" % round(clear)})
        for oid, okind, (a0, b0, a1, b1) in got["drawn"]:
            if okind == "text" and a0 < x1 + clear and a1 > x0 - clear and b0 < y1 + clear and b1 > y0 - clear:
                findings.append({"layer": lid, "kind": "logo_clear_space", "severity": "warning", "target": target["id"],
                                 "message": "text %s is closer than half the logo's height (%d px) to the logo" % (oid, round(clear))})
    return {"target": target, "findings": findings, "image": got["image"]}


def lint(source, only=None, base_dir=None):
    """{"ok", "errors", "warnings", "findings", "targets"}: the lint of a spec for each of its targets."""
    pillow()
    spec, base = load_spec(source, base_dir)
    bad = validate(spec)
    if bad:
        raise core.BridgeError("the design spec has %d problem%s: %s" % (len(bad), "" if len(bad) == 1 else "s", "; ".join(bad)), code=2, kind="usage")
    faces = catalog(base)
    findings = []
    names = []
    for t in targets(spec, only):
        names.append(t["id"])
        findings += lint_target(spec, t, base, faces)["findings"]
    errors = [f for f in findings if f["severity"] == "error"]
    return {"ok": not errors, "errors": len(errors), "warnings": len(findings) - len(errors), "findings": findings, "targets": names,
            "note": "contrast is measured on the pixels behind each text block as laid out here; the preset sizes are as read on their dates "
                    "(`%s design presets`)" % brand.COMMAND}


# ------------------------------------------------------------------------------------------------------------ render

def _sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _srgb_profile(P):
    try:
        from PIL import ImageCms
        return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    except Exception:                                                  # no littlecms in this Pillow: the picture is still sRGB by content
        return None


def render(source, out=None, only=None, formats=("png",), quality=90, force=False, base_dir=None):
    """Render each target to its files. Returns {"files": [...], "findings", "skipped": [...]}; a target with lint errors is skipped
    unless `force`."""
    P = pillow()
    spec, base = load_spec(source, base_dir)
    bad = validate(spec)
    if bad:
        raise core.BridgeError("the design spec has %d problem%s: %s" % (len(bad), "" if len(bad) == 1 else "s", "; ".join(bad)), code=2, kind="usage")
    formats = [("jpg" if f == "jpeg" else f) for f in formats]
    for f in formats:
        if f not in ("png", "jpg", "webp"):
            raise core.BridgeError("a format is png, jpg or webp, not %r" % f, code=2, kind="usage")
    ts = targets(spec, only)
    faces = catalog(base)
    stem0 = os.path.splitext(os.path.basename(source))[0] if isinstance(source, str) else str(spec.get("name") or "design")
    out_path = os.path.abspath(os.path.expanduser(out)) if out else None
    one_file = bool(out_path and os.path.splitext(out_path)[1].lower() in (".png", ".jpg", ".jpeg", ".webp"))
    if one_file and (len(ts) * len(formats) > 1):
        raise core.BridgeError("--out names one file but %d files would be made: name a folder, or one preset and one format" % (len(ts) * len(formats)),
                               code=2, kind="usage")
    folder = os.path.dirname(out_path) if one_file else (out_path or os.path.join(os.getcwd(), "polycrew-design", stem0))
    files, findings, skipped = [], [], []
    profile = _srgb_profile(P)
    for t in ts:
        res = lint_target(spec, t, base, faces)
        findings += res["findings"]
        errs = [f for f in res["findings"] if f["severity"] == "error"]
        if errs and not force:
            skipped.append({"target": t["id"], "why": "; ".join(f["message"] for f in errs)})
            continue
        img = res["image"]
        for fmt in formats:
            name = "%s-%s-%dx%d.%s" % (stem0, t["id"], t["width"], t["height"], fmt)
            path = out_path if one_file else os.path.join(folder, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            opaque = img.getchannel("A").getextrema()[0] == 255
            kw = {}
            if fmt == "png":
                shown = img if not opaque else img.convert("RGB")
                if profile:
                    kw["icc_profile"] = profile
                shown.save(path, "PNG", optimize=True, **kw)
            else:
                flat = P["Image"].new("RGB", img.size, (255, 255, 255))
                flat.paste(img, mask=img.getchannel("A"))
                if profile:
                    kw["icc_profile"] = profile
                flat.save(path, "JPEG" if fmt == "jpg" else "WEBP", quality=int(quality), **kw)
            files.append({"target": t["id"], "path": path, "width": t["width"], "height": t["height"], "format": fmt, "bytes": os.path.getsize(path),
                          "sha256": _sha(path)})
    return {"files": files, "findings": findings, "skipped": skipped, "ok": not skipped}


# -------------------------------------------------------------------------------------------------------- fonts: fetch

def fetch_font(url, licence_url, name=None, accept_unrecognised=False, timeout=30):
    """Save an open-licence font file and its licence text under the polycrew fonts folder. The font must be a .ttf or .otf file at a
    https address (http only for a local test server); nothing is installed or run."""
    P = pillow()
    for u in (url, licence_url):
        _check_url(u)
    ext = os.path.splitext(urllib.parse.urlparse(url).path)[1].lower()
    if ext not in (".ttf", ".otf"):
        raise core.BridgeError("the font address must end in .ttf or .otf (a woff2 or a zip is not read here): %s" % url, code=2, kind="usage")
    licence = _get(licence_url, 1 << 20, timeout)
    text = licence.decode("utf-8", "replace")
    if not OPEN_LICENCE.search(text) and not accept_unrecognised:
        raise core.BridgeError("the licence text at %s is not recognised as an open licence (OFL, Apache, MIT, CC0, Ubuntu Font Licence ...): read it, "
                               "and if it allows this use, give --accept-unrecognised-licence" % licence_url, code=1, kind="refused")
    data = _get(url, 25 << 20, timeout)
    if data[:4] not in (b"\x00\x01\x00\x00", b"OTTO", b"true", b"ttcf"):
        raise core.BridgeError("%s is not a TrueType or OpenType font file" % url, code=1, kind="refused")
    tmp = tempfile.NamedTemporaryFile(suffix=ext, delete=False)
    try:
        tmp.write(data)
        tmp.close()
        try:
            f = P["ImageFont"].truetype(tmp.name, 14)
            family, style = f.getname()
        except (OSError, ValueError) as e:
            raise core.BridgeError("Pillow cannot read the font file: %s" % e, code=1, kind="refused")
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass
    slug = re.sub(r"[^a-z0-9]+", "-", (name or family).lower()).strip("-") or "font"
    folder = os.path.join(user_fonts_dir(), slug)
    os.makedirs(folder, exist_ok=True)
    fname = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(urllib.parse.urlparse(url).path)) or ("%s%s" % (slug, ext))
    path = os.path.join(folder, fname)
    if os.path.exists(path):
        with open(path, "rb") as f:
            if f.read() != data:
                raise core.BridgeError("%s exists and differs: nothing was replaced" % path, code=1, kind="refused")
    with open(path, "wb") as f:
        f.write(data)
    with open(os.path.join(folder, "LICENSE.txt"), "wb") as f:
        f.write(licence)
    with open(os.path.join(folder, "SOURCE.txt"), "w", encoding="utf-8") as f:
        f.write("font: %s\nfamily: %s (%s)\nlicence: %s\nsha256: %s\nfetched: %s\nby: %s %s\n" % (
            url, family, style, licence_url, hashlib.sha256(data).hexdigest(), datetime.now(timezone.utc).strftime("%Y-%m-%d"), brand.PACKAGE, core.VERSION))
    _catalog_cache.clear()
    return {"family": family, "style": style, "path": path, "licence": os.path.join(folder, "LICENSE.txt"), "source": os.path.join(folder, "SOURCE.txt"),
            "recognised_licence": bool(OPEN_LICENCE.search(text)), "bytes": len(data)}


def _check_url(u):
    p = urllib.parse.urlparse(str(u or ""))
    local = p.hostname in ("127.0.0.1", "localhost", "::1")
    if p.scheme != "https" and not (p.scheme == "http" and local):
        raise core.BridgeError("%r is not an https address (http is accepted only for localhost)" % u, code=2, kind="usage")


def _get(url, limit, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": "%s/%s" % (brand.PACKAGE, core.VERSION)})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            _check_url(r.geturl())
            data = r.read(limit + 1)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise core.BridgeError("cannot fetch %s: %s" % (url, getattr(e, "reason", e)), code=1, kind="error")
    if len(data) > limit:
        raise core.BridgeError("%s is larger than %d MB" % (url, limit >> 20), code=1, kind="refused")
    return data


# ------------------------------------------------------------------------------------------------------------ output

def fonts_text(rows, plain=False):
    if plain:
        return "\n".join(["font files found (Pillow is not installed, so family names are guessed from the file names; install it for exact ones: %s)" % INSTALL]
                         + ["  %-8s %s" % (label, path) for label, path in rows])
    out = ["%d faces: family, style (weight), where" % len(rows)]
    for f in sorted(rows, key=lambda x: (x["family"].lower(), x["weight"], x["style"])):
        out.append("  %-28s %-18s %3d  %-7s %s" % (f["family"], f["style"], f["weight"], f["source"], f["path"]))
    out.append("generic names that always work: sans, serif, mono (the first match on this system, else Pillow's built-in font)")
    return "\n".join(out)


def lint_text(res):
    if not res["findings"]:
        return "design lint: clean for %s (%s)" % (", ".join(res["targets"]), res["note"])
    lines = ["design lint: %d error%s, %d warning%s for %s" % (res["errors"], "" if res["errors"] == 1 else "s", res["warnings"],
                                                              "" if res["warnings"] == 1 else "s", ", ".join(res["targets"]))]
    for f in res["findings"]:
        lines.append("  %s [%s] %s%s: %s" % (f["severity"].upper(), f["kind"], f["layer"] or "design", " @ " + f["target"] if len(res["targets"]) > 1 else "", f["message"]))
    return "\n".join(lines)


def render_text(res):
    lines = []
    for f in res["files"]:
        lines.append("wrote %s (%dx%d %s, %s bytes, sha256 %s...)" % (f["path"], f["width"], f["height"], f["format"], f["bytes"], f["sha256"][:12]))
    for s in res["skipped"]:
        lines.append("SKIPPED %s: %s (fix the errors, or --force)" % (s["target"], s["why"]))
    warn = [f for f in res["findings"] if f["severity"] == "warning"]
    for f in warn:
        lines.append("warning [%s] %s: %s" % (f["kind"], f["layer"] or "design", f["message"]))
    return "\n".join(lines) or "nothing was rendered"
