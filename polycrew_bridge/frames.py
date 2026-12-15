"""Frame by frame: a video's own frames, each with its time burnt in, as a file a model can read whole.

Gemini on Antigravity takes a video's sound whole and its picture at about one
frame a second, so an event one to three frames long is not seen; GPT through Codex takes no video at all, only
pictures. Neither sampler can be changed from outside, so the file is changed before it is sent:

- for a model that watches video, a re-timed copy in which every second is one picture (`exact.mp4`);
- for a model that reads pictures, the same pictures as image sheets (`sheet-001.jpg` ...).

A picture holds 1, 4 or 9 frames of the original in reading order. Under every frame a counter shows that frame's own
time in the original, in seconds with three decimals (0003.367), drawn as seven-segment digits with boxes: no font and
no text filter is needed, only ffmpeg's scale, pad, drawbox and tile. Everything is made with ffmpeg and ffprobe on
this machine; nothing is sent anywhere by this module."""
import hashlib
import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import core, hosts

TILES = {1: (1, 1), 4: (2, 2), 9: (3, 3)}
SIDE = {1: 1280, 4: 960, 9: 640}        # the width one frame gets in a picture, by frames a picture
SEGMENTS = {"a": "02356789", "b": "01234789", "c": "013456789", "d": "0235689", "e": "0268", "f": "045689", "g": "2345689"}
DIGITS = 7                               # SSSS.mmm: up to 9999.999 s
VERSION = 1


def tools():
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise core.BridgeError(f"frame by frame needs ffmpeg and ffprobe on the PATH: {hosts.FFMPEG}", code=1, kind="missing")
    return ffmpeg, ffprobe


def probe(path):
    """{"seconds", "fps", "width", "height", "video", "audio"} of a media file."""
    _ffmpeg, ffprobe = tools()
    try:
        out = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height,avg_frame_rate",
                              "-of", "json", str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120)
        got = json.loads(out.stdout.decode("utf-8", "replace") or "{}")
    except (OSError, ValueError, subprocess.SubprocessError):
        got = {}
    streams = got.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video" and s.get("width")), None)
    fps = 0.0
    if video:
        try:
            a, b = (video.get("avg_frame_rate") or "0/1").split("/")
            fps = float(a) / float(b) if float(b) else 0.0
        except (ValueError, ZeroDivisionError):
            fps = 0.0
    try:
        seconds = float((got.get("format") or {}).get("duration") or 0)
    except (TypeError, ValueError):
        seconds = 0.0
    return {"seconds": seconds, "fps": round(fps, 3), "width": (video or {}).get("width"), "height": (video or {}).get("height"),
            "video": bool(video), "audio": any(s.get("codec_type") == "audio" for s in streams)}


def times(path, start, end):
    """The time of every frame of the first video stream between `start` and `end` seconds, as ffprobe reads them."""
    _ffmpeg, ffprobe = tools()
    out = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-read_intervals", "%.3f%%%.3f" % (max(0.0, start - 1.0), end + 0.5),
                          "-show_entries", "frame=best_effort_timestamp_time", "-of", "csv=p=0", str(path)],
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=600)
    got = []
    for line in out.stdout.decode("ascii", "replace").split():
        try:
            t = float(line.strip(","))
        except ValueError:
            continue
        if start - 0.0005 <= t <= end + 0.0005:
            got.append(t)
    return sorted(set(got))


def pick(all_times, step=0.0):
    """Every frame, or with `step` the first frame at or after each step of that many seconds."""
    if not step or step <= 0:
        return list(all_times)
    out, due = [], None
    for t in all_times:
        if due is None or t >= due - 0.0005:
            out.append(t)
            due = t + step
    return out


def label(t):
    """A frame's label as the counter shows it: SSSS.mmm."""
    ms = int(round(t * 1000))
    return "%04d.%03d" % (ms // 1000, ms % 1000)


def _digits(width):
    """The drawbox filters of the counter under a frame `width` wide: (bar height, filters)."""
    bar = max(28, int(width / 11) // 2 * 2)
    h = bar - 10
    w = int(h * 0.56)
    th = max(3, h // 7)
    gap = max(4, w // 3)
    y0 = "ih-%d" % (bar - 5)
    out = ["drawbox=x=0:y=ih-%d:w=iw:h=%d:color=black:t=fill" % (bar, bar)]
    x = 8
    for i in range(DIGITS):
        p = DIGITS - 1 - i                                         # the power of ten this digit shows, of the time in ms
        digit = "st(0,mod(floor(round(t*1000)/%d),10))" % (10 ** p)
        boxes = {"a": (x, 0, w, th), "b": (x + w - th, 0, th, h // 2), "c": (x + w - th, h // 2, th, h - h // 2),
                 "d": (x, h - th, w, th), "e": (x, h // 2, th, h - h // 2), "f": (x, 0, th, h // 2), "g": (x, h // 2 - th // 2, w, th)}
        for seg, on in SEGMENTS.items():
            bx, by, bw, bh = boxes[seg]
            out.append("drawbox=x=%d:y=%s+%d:w=%d:h=%d:color=white:t=fill:enable='%s;%s'" % (
                bx, y0, by, bw, bh, digit, "+".join("eq(ld(0),%s)" % d for d in on)))
        x += w + gap
        if p == 3:                                                 # the decimal point, after the seconds
            out.append("drawbox=x=%d:y=%s+%d:w=%d:h=%d:color=white:t=fill" % (x - gap // 2 - th // 2, y0, h - th, th, th))
            x += gap
    return bar, out


def _select(chosen, every):
    if every:
        return "between(t,%.4f,%.4f)" % (chosen[0] - 0.0004, chosen[-1] + 0.0004)
    # a sampled set: each wanted frame by its own time (the list is short: a refused set never gets here)
    return "+".join("between(t,%.4f,%.4f)" % (t - 0.0004, t + 0.0004) for t in chosen)


def build(path, start=None, end=None, step=0.0, tile=9, want=("video",), cfg=None, pictures_max=None):
    """Make the frame-by-frame file(s) of `path` between `start` and `end` seconds. Returns {"video": path or None,
    "sheets": [paths], "frames", "pictures", "tile", "first", "last", "fps", "seconds", "dir"}; `first` and `last`
    are the labels of the first and the last frame. Refuses with the count when more pictures would be needed than one
    call carries: a set is never trimmed in silence."""
    cfg = cfg or core.config()
    if tile not in TILES:
        raise core.BridgeError("a picture holds 1, 4 or 9 frames (--tile), not %r" % (tile,), code=2, kind="usage")
    ffmpeg, _ffprobe = tools()
    path = os.path.realpath(os.path.expanduser(str(path)))
    info = probe(path)
    if not info["video"]:
        raise core.BridgeError("%s has no picture to show frame by frame" % core.short(path), code=2, kind="usage")
    start = 0.0 if start is None else max(0.0, float(start))
    end = info["seconds"] if end is None else float(end)
    if end < start:
        raise core.BridgeError("the range ends (%.3f s) before it begins (%.3f s)" % (end, start), code=2, kind="usage")
    found = times(path, start, end)
    chosen = pick(found, step)
    if chosen and chosen[-1] >= 10000:
        raise core.BridgeError("frame by frame reaches to 9999.999 s of a file (the counter has four digits before the point): "
                               "cut the file first", code=2, kind="usage")
    if not chosen:
        raise core.BridgeError("no frame of %s lies between %.3f and %.3f s (the file is %.3f s long)" % (
            core.short(path), start, end, info["seconds"]), code=2, kind="usage")
    cols, rows = TILES[tile]
    pictures = int(math.ceil(len(chosen) / float(tile)))
    limit = int(pictures_max or (cfg.get("watch") or {}).get("pictures_max") or 600)
    if pictures > limit:
        raise core.BridgeError(
            "%d frames make %d pictures of %d, more than the %d one call carries: narrow the range, name a step (--step SECONDS "
            "between frames) or put more frames on a picture (--tile 9). Nothing was cut for you" % (len(chosen), pictures, tile, limit),
            code=2, kind="usage")
    st = os.stat(path)
    key = hashlib.sha1(("%s|%d|%d|%.4f|%.4f|%.4f|%d|%s|%d" % (path, st.st_size, st.st_mtime_ns, start, end, step or 0, tile, ",".join(sorted(want)),
                                                              VERSION)).encode("utf-8")).hexdigest()[:16]
    out_dir = core.home() / "cache" / "frames" / key
    side_dir = core.sub("cache") / "frames-meta"                   # what was sent is kept outside the folder the reader is let into
    side_dir.mkdir(parents=True, exist_ok=True)
    meta_file = side_dir / (key + ".json")
    meta = core.read_json(meta_file)
    if isinstance(meta, dict) and all(os.path.isfile(p) for p in ([meta.get("video")] if meta.get("video") else []) + (meta.get("sheets") or [])) \
            and (meta.get("video") or meta.get("sheets")):
        return meta
    out_dir.mkdir(parents=True, exist_ok=True)
    side = SIDE[tile]
    bar, digits = _digits(side)
    chain = ["select='%s'" % _select(chosen, every=not step), "scale=%d:-2" % side, "pad=iw:ih+%d:0:0:black" % bar] + digits
    if tile > 1:
        chain.append("tile=%dx%d:padding=6:margin=6:color=0x303030" % (cols, rows))
    chain.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
    base = ["nice", "-n", "10", ffmpeg, "-y", "-v", "error", "-ss", "%.3f" % max(0.0, chosen[0] - 2.0), "-copyts", "-i", path, "-map", "0:v:0", "-an"]
    made = {"video": None, "sheets": []}
    with core.locked("frames-" + key) as lock:
        if lock is None:
            raise core.BridgeError("the frames folder could not be locked: nothing was built", code=1, kind="error")
        with tempfile.TemporaryDirectory(dir=str(side_dir)) as tmp:
            if "video" in want:
                dst = os.path.join(tmp, "exact.mp4")
                _run(base + ["-vf", ",".join(chain + ["setpts=N/TB"]), "-r", "1", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                             "-pix_fmt", "yuv420p", "-movflags", "+faststart", dst], "the frame-by-frame video")
                os.replace(dst, str(out_dir / "exact.mp4"))
                made["video"] = str(out_dir / "exact.mp4")
            if "sheets" in want:
                _run(base + ["-vf", ",".join(chain), "-fps_mode", "passthrough", "-q:v", "3", os.path.join(tmp, "sheet-%03d.jpg")],
                     "the picture sheets")
                for name in sorted(n for n in os.listdir(tmp) if n.startswith("sheet-")):
                    os.replace(os.path.join(tmp, name), str(out_dir / name))
                    made["sheets"].append(str(out_dir / name))
    # what was made is counted before it is handed on: a sheet per picture, a second of video per picture
    if "sheets" in want and len(made["sheets"]) != pictures:
        raise core.BridgeError("ffmpeg made %d picture sheets where %d were planned: nothing is handed on" % (len(made["sheets"]), pictures), code=1, kind="error")
    if made["video"] and abs(probe(made["video"])["seconds"] - pictures) > 0.5:
        raise core.BridgeError("the frame-by-frame video is %.1f s long where %d pictures were planned: nothing is handed on" % (
            probe(made["video"])["seconds"], pictures), code=1, kind="error")
    meta = dict(made, frames=len(chosen), pictures=pictures, tile=tile, first=label(chosen[0]), last=label(chosen[-1]),
                first_s=round(chosen[0], 3), last_s=round(chosen[-1], 3), fps=info["fps"], seconds=round(info["seconds"], 3),
                step=step or 0, source=path, dir=str(out_dir), every=not step)
    core.write_json(meta_file, meta)
    return meta


def _run(argv, what):
    try:
        done = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=3600)
    except (OSError, subprocess.SubprocessError) as e:
        raise core.BridgeError("ffmpeg did not finish %s (%s)" % (what, type(e).__name__), code=1, kind="error")
    if done.returncode != 0:
        last = (done.stderr.decode("utf-8", "replace").strip().splitlines() or ["no message"])[-1]
        raise core.BridgeError("ffmpeg could not make %s: %s" % (what, core.clip(last, 300)), code=1, kind="error")


def preface(meta, sound=None):
    """What the reader of a frame-by-frame file is told before the lead's question."""
    per = {1: "one frame", 4: "four frames (two rows of two, read left to right, top row first)",
           9: "nine frames (three rows of three, read left to right, top row first)"}[meta["tile"]]
    which = ("every frame" if meta.get("every") else "one frame about every %.3g s" % meta["step"])
    kind = "This video is a re-timed copy made for you: each second of it is one still picture" if sound != "sheets" else \
        "The attached pictures were cut from a video for you, in order"
    near = "around second %d" % int(float(meta["first"])) if float(meta["last"]) - float(meta["first"]) < 30 else \
        "between about second %d and second %d" % (int(float(meta["first"])), int(float(meta["last"])) + 1)
    lines = [
        "%s. Each picture holds %s of the original video, %s of a stretch %s (the original runs at %s frames a second)." % (
            kind, per, which, near, ("%g" % meta["fps"]) if meta.get("fps") else "an unknown number of"),
        "Under every frame a white counter on a black bar shows that frame's own time in the original video, in seconds with three "
        "decimals (for example 0003.367). Read the counters: they are the only times that count, and every time in your answer is "
        "one of them. Look at every frame of every picture; a change that lasts one frame matters.",
        "There is no sound here: say nothing about sound." if sound in (None, "sheets") else "",
        # the first and last counter and the number of pictures are not told here: only a reader of the whole file knows them
        "End your answer with one line in exactly this form, from the counters you read yourself and the pictures you counted yourself: "
        "FRAMES READ: first SSSS.mmm; last SSSS.mmm; pictures N",
        "",
        "The question:",
    ]
    return "\n".join(l for l in lines if l is not None)


def coverage(meta, text):
    """(ok, one line) on whether an answer's closing line agrees with what was sent: the first counter, the last counter
    and the number of pictures, which the task does not tell the reader. It shows that both ends and the count were read;
    it cannot show that every frame between them was looked at."""
    import re
    rx = r"FRAMES READ:\s*first\s*([0-9]{1,4}[.,][0-9]{3})\s*;\s*last\s*([0-9]{1,4}[.,][0-9]{3})\s*;\s*pictures\s*([0-9]+)"
    sent = "%d pictures, frames %s to %s" % (meta["pictures"], meta["first"], meta["last"])
    lines = [l.strip(" `*_>") for l in (text or "").splitlines() if l.strip(" `*_>")]
    m = re.fullmatch(rx + r"\.?", lines[-1], re.I) if lines else None
    if not m or len(re.findall(rx, text or "", re.I)) != 1:
        return False, "frames read: NOT CONFIRMED (the answer does not end with one FRAMES READ line; sent: %s)" % sent
    first, last, n = float(m.group(1).replace(",", ".")), float(m.group(2).replace(",", ".")), int(m.group(3))
    ok = abs(first - float(meta["first"])) < 0.0015 and abs(last - float(meta["last"])) < 0.0015 and n == meta["pictures"]
    if ok:
        return True, "frames read: confirmed at both ends (%s: the first counter, the last counter and the count it gives match what was sent)" % sent
    return False, "frames read: NOT CONFIRMED (sent: %s; the answer says first %s, last %s, %d pictures): ask again or narrow the range" % (
        sent, m.group(1), m.group(2), n)
