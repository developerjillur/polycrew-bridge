"""A video or an audio file too large for a CLI's file tool, made small enough to open.

Antigravity's file tool opens no file over 100 MB: a run that gets one can only answer "I cannot open it".
The bridge knows the limit, so it never starts such a run: a video or an audio file over the limit goes in as a smaller
copy with checked duration and re-encoded audio (the picture at a lower rate), made once with ffmpeg and kept for later
runs; a file the bridge cannot make smaller is refused before anything is spent, with the reason. The agent and the
lead are both told that the copy is a copy."""
import hashlib
import json
import os
import shutil
import re
import tempfile
from pathlib import Path
import subprocess
import sys
import time

from . import brand, core, hosts

KEEP_S = 7 * 86400                  # a copy nobody used for a week is removed at the next shrink
KEEP_BYTES = 4 * 1024 ** 3          # soft limit: never evict a copy used in the last day
FILL = 0.88                         # the share of the limit a copy aims at: an encoder never lands on its rate exactly
# (at least this many kbit/s for the picture, the tallest picture, frames a second or None for the source's own)
STEPS = ((1800, 1080, None), (700, 720, None), (300, 480, None), (120, 360, 12), (50, 360, 5))


def folder(cfg=None):
    cfg = cfg or core.config()
    p = os.path.expanduser(str(cfg.get("small_dir") or "")) or str(core.home() / "cache" / "small")
    os.makedirs(p, exist_ok=True)
    return p


def _refuse(path, size, limit, why, target):
    raise core.BridgeError(
        "%s is %s, over the %s %s's file tool opens, and %s. Attach a copy under the limit, or cut the file into parts "
        "(`ffmpeg -ss START -t SECONDS -i FILE -c copy PART.mp4`) and give each part its own run" % (
            core.short(path), core.megabytes(size), core.megabytes(limit), target, why), code=1, kind="refused")


def _probe(ffprobe, path):
    """(seconds, picture height or None) of a media file; (0.0, None) when ffprobe cannot read it."""
    try:
        out = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,height", "-of", "json", path],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60).stdout.decode()
        got = json.loads(out)
        heights = [int(s["height"]) for s in got.get("streams") or [] if s.get("codec_type") == "video" and s.get("height")]
        return float(got["format"]["duration"]), (heights[0] if heights else None)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return 0.0, None


def _how(p):
    return "picture at most %d lines high at %d kbit/s%s, sound at %d kbit/s" % (
        p["height"], p["video_k"], ", %d frames a second" % p["fps"] if p["fps"] else "", p["audio_k"])


def plan(kind, seconds, limit, size=None, height=None):
    """The rates a copy of `seconds` length gets to land under `limit` bytes, or None when no readable copy fits. A file
    only a little over the limit (the copy keeps six tenths of its bytes or more) keeps its picture size: what was
    readable in it stays readable. A much larger one steps down by what its rate can carry."""
    total = limit * 8.0 * FILL / seconds / 1000.0                  # kbit/s for picture and sound together
    if kind == "audio":
        rate = min(128, int(total * 0.97))
        return {"audio_k": rate, "how": "sound at %d kbit/s" % rate} if rate >= 24 else None
    audio = 96 if total >= 300 else (64 if total >= 190 else 48)     # under 64 the sound goes in as one channel
    video = int(total * 0.97) - audio
    if size and height and limit * FILL / float(size) >= 0.6 and video >= 120:
        p = {"audio_k": audio, "video_k": min(video, 8000), "height": min(int(height), 1080), "fps": None}
        return dict(p, how=_how(p))
    for least, tall, fps in STEPS:
        if video >= least:
            p = {"audio_k": audio, "video_k": min(video, 4000), "height": tall, "fps": fps}
            return dict(p, how=_how(p))
    return None


def _command(ffmpeg, src, dst, kind, p):
    cmd = ["nice", "-n", "10", ffmpeg, "-y", "-v", "error", "-i", src]
    if kind == "audio":
        return cmd + ["-vn", "-c:a", "aac", "-b:a", "%dk" % p["audio_k"], "-f", "ipod", dst]
    vf = "scale=-2:'trunc(min(%d,ih)/2)*2'" % p["height"] + (",fps=%d" % p["fps"] if p["fps"] else "")
    return cmd + ["-map", "0:V:0", "-map", "0:a:0?", "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                  "-b:v", "%dk" % p["video_k"], "-maxrate", "%dk" % int(p["video_k"] * 1.15), "-bufsize", "%dk" % (p["video_k"] * 2),
                  "-c:a", "aac", "-b:a", "%dk" % p["audio_k"]] + (["-ac", "1"] if p["audio_k"] < 64 else []) + ["-movflags", "+faststart", "-f", "mp4", dst]


def _owned(d):
    # A cache root may be shared with someone else's files. Never recursively remove a folder.
    meta = d / "copy.json"
    if d.is_symlink() or meta.is_symlink() or not re.fullmatch("[0-9a-f]{16}", d.name):
        return None
    data = core.read_json(meta)
    if not isinstance(data, dict) or data.get("format") != f"{brand.COMMAND}-small-v1" or not isinstance(data.get("path"), str):
        return None
    media = Path(data["path"])
    if (media.parent != d or media.suffix not in (".m4a", ".mp4") or media.is_symlink()
            or not media.is_file() or media.stat().st_size != data.get("bytes") or set(d.iterdir()) != {media, meta}):
        return None
    return media


def _prune(where, keep):
    rows = []
    for d in Path(where).iterdir():
        try:
            media = _owned(d)
            if media:
                st = media.stat()
                rows.append((st.st_mtime, st.st_size, d))
        except OSError:
            continue
    held = sum(size for _, size, _ in rows)
    for mtime, size, d in sorted(rows):
        age = time.time() - mtime
        if str(d) == keep or age < 86400 or (age <= KEEP_S and held <= KEEP_BYTES):
            continue
        with core.locked("small-" + d.name, wait=False) as lock:
            if lock is None:
                continue
            try:
                media = _owned(d)
                if media and media.stat().st_mtime == mtime:
                    media.unlink()
                    (d / "copy.json").unlink()
                    d.rmdir()
                    held -= size
            except OSError:
                continue


def fit(path, kind, limit, target, cfg=None):
    """A copy of the video or audio file at `path` that is at most `limit` bytes: {"path", "from", "bytes_from", "bytes",
    "limit", "how"}. Raises BridgeError (refused) when the file cannot be made to fit."""
    size = os.path.getsize(path)
    if kind not in ("video", "audio"):
        _refuse(path, size, limit, "only a video or an audio file can be made smaller by the bridge", target)
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        _refuse(path, size, limit, f"ffmpeg is not on the PATH, so the bridge cannot make a smaller copy ({hosts.FFMPEG})", target)
    seconds, height = _probe(ffprobe, path)
    if seconds <= 0:
        _refuse(path, size, limit, "ffprobe cannot read how long it is", target)
    p = plan(kind, seconds, limit, size, height)
    if not p:
        _refuse(path, size, limit, f"it is %s long: no copy under the limit keeps it readable (`{brand.COMMAND} eye FILE \"QUESTION\"` watches "
                                   "a long file in parts and joins the notes)" % core.span(seconds), target)
    st = os.stat(path)
    key = hashlib.sha1(("%s|%d|%d|%d|4" % (os.path.realpath(path), st.st_size, st.st_mtime_ns, limit)).encode("utf-8")).hexdigest()[:16]
    where = folder(cfg)
    own = os.path.join(where, key)                                 # a folder of its own: the one folder its runs are let into
    with core.locked("small-" + key) as lock:
        if lock is None or os.path.islink(own):
            _refuse(path, size, limit, "the cache folder is unavailable", target)
        os.makedirs(own, mode=0o700, exist_ok=True)
        got = _make(own, path, kind, p, size, limit, target, ffmpeg, seconds)
    try:
        _prune(where, own)
    except OSError:
        pass
    return got


def _make(own, path, kind, p, size, limit, target, ffmpeg, seconds):
    dst = os.path.join(own, os.path.splitext(os.path.basename(path))[0][:80] + (".m4a" if kind == "audio" else ".mp4"))
    try:
        with open(os.path.join(own, "copy.json"), encoding="utf-8") as f:
            got = json.load(f)
        if isinstance(got, dict) and _owned(Path(own)) and got.get("from") == path and got.get("path") == dst and os.path.getsize(dst) == got.get("bytes") and 0 < got["bytes"] <= limit:
            os.utime(dst, None)                                    # used again: it stays another week
            return got
    except (OSError, ValueError, KeyError):
        pass
    if os.listdir(own):
        _refuse(path, size, limit, "the cache entry is incomplete or unrecognized; use a clean small_dir", target)
    sys.stderr.write(f"{brand.COMMAND}: %s is %s, over the %s %s opens: making a smaller copy with ffmpeg (%s)\n" % (
        core.short(path), core.megabytes(size), core.megabytes(limit), target, p["how"]))
    sys.stderr.flush()
    with tempfile.TemporaryDirectory(dir=own) as tmpdir:
        tmp = os.path.join(tmpdir, "part.tmp")
        p = _encode(tmp, path, size, limit, target, kind, p, ffmpeg, seconds)
        os.link(tmp, dst)
    got = {"format": f"{brand.COMMAND}-small-v1", "path": dst, "from": path, "bytes_from": size, "bytes": os.path.getsize(dst),
           "limit": limit, "how": p["how"], "seconds": round(seconds, 1)}
    core.write_json(Path(own) / "copy.json", got)
    return got


def _encode(tmp, path, size, limit, target, kind, p, ffmpeg, seconds):
    for attempt in (1, 2):
        try:
            done = subprocess.run(_command(ffmpeg, path, tmp, kind, p), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                  timeout=max(900, int(seconds * 3)))
        except (OSError, subprocess.SubprocessError) as e:
            _refuse(path, size, limit, "ffmpeg did not finish the smaller copy (%s)" % type(e).__name__, target)
        if done.returncode != 0 or not os.path.exists(tmp):
            last = (done.stderr.decode("utf-8", "replace").strip().splitlines() or ["no message"])[-1]
            _refuse(path, size, limit, "ffmpeg could not make a smaller copy (%s)" % core.clip(last, 200), target)
        made = os.path.getsize(tmp)
        if not made:
            _refuse(path, size, limit, "the encoder returned an empty file", target)
        if made <= limit:
            duration, height = _probe(shutil.which("ffprobe"), tmp)
            if abs(duration - seconds) > 1 or duration <= 0 or (kind == "video" and not height):
                _refuse(path, size, limit, "the smaller copy failed duration or picture verification", target)
            return p
        if attempt == 2 or kind == "audio":
            os.remove(tmp)
            _refuse(path, size, limit, "the smaller copy still came out at %s" % core.megabytes(made), target)
        p = dict(p, video_k=max(40, int(p["video_k"] * limit * FILL / made)))    # once more, at the rate the first try shows it needs
        p["how"] = _how(p)


def part_length(kind, limit):
    """The longest part, in seconds, that still fits `limit` bytes at a readable rate: a picture 480 lines high, or sound
    at 64 kbit/s or more. Whole half minutes, ten minutes at most."""
    best = 30
    for s in range(30, 601, 30):
        p = plan(kind, s, limit)
        if p and (kind == "audio" and p["audio_k"] >= 64 or kind == "video" and p.get("height", 0) >= 480):
            best = s
    return best


def parts(path, kind, limit, target, cfg=None):
    """A long video or audio file as parts that each fit `limit` bytes: [{"path", "from", "to"}], made once with ffmpeg
    and kept like the smaller copies. Raises BridgeError (refused) when a part cannot be made."""
    size = os.path.getsize(path)
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        _refuse(path, size, limit, f"ffmpeg is not on the PATH, so the bridge cannot cut it into parts ({hosts.FFMPEG})", target)
    seconds, height = _probe(ffprobe, path)
    if seconds <= 0:
        _refuse(path, size, limit, "ffprobe cannot read how long it is", target)
    each = part_length(kind, limit)
    p = plan(kind, each, limit)
    if not p:
        _refuse(path, size, limit, "no readable part of it fits", target)
    st = os.stat(path)
    key = hashlib.sha1(("%s|%d|%d|%d|parts|1" % (os.path.realpath(path), st.st_size, st.st_mtime_ns, limit)).encode("utf-8")).hexdigest()[:16]
    own = os.path.join(str(core.home() / "cache" / "parts"), key)
    meta = os.path.join(own, "parts.json")
    with core.locked("parts-" + key) as lock:
        if lock is None:
            _refuse(path, size, limit, "the parts folder could not be locked", target)
        got = core.read_json(meta)
        if isinstance(got, dict) and got.get("format") == f"{brand.COMMAND}-parts-v2" and got.get("parts") and all(
                os.path.isfile(x["path"]) and os.path.getsize(x["path"]) == x.get("bytes") and 0 < x["bytes"] <= limit for x in got["parts"]):
            return got["parts"]
        os.makedirs(own, mode=0o700, exist_ok=True)
        n = int(-(-seconds // each))
        extra = 0.0
        if n > 1 and seconds - (n - 1) * each < 2.0:               # a tail under two seconds is no part of its own: the last part runs on to the end
            extra = seconds - (n - 1) * each
            n -= 1
        sys.stderr.write(f"{brand.COMMAND}: %s is %s and %s long, more than one request of %s carries: cutting it into %d parts of %s with ffmpeg (%s)\n" % (
            core.short(path), core.megabytes(size), core.span(seconds), target, n, core.span(each), p["how"]))
        sys.stderr.flush()
        out = []
        for i in range(n):
            a = i * each
            dst = os.path.join(own, "part-%03d%s" % (i + 1, ".m4a" if kind == "audio" else ".mp4"))
            cmd = _command(ffmpeg, path, dst, kind, p)
            j = cmd.index("-i")
            length = each + (extra if i == n - 1 else 0.0)
            cmd = cmd[:j] + ["-ss", "%d" % a, "-t", "%.3f" % length] + cmd[j:]
            try:
                done = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=max(900, each * 6))
            except (OSError, subprocess.SubprocessError) as e:
                _refuse(path, size, limit, "ffmpeg did not finish part %d (%s)" % (i + 1, type(e).__name__), target)
            if done.returncode != 0 or not os.path.isfile(dst) or not os.path.getsize(dst):
                last = (done.stderr.decode("utf-8", "replace").strip().splitlines() or ["no message"])[-1]
                _refuse(path, size, limit, "ffmpeg could not make part %d (%s)" % (i + 1, core.clip(last, 200)), target)
            if os.path.getsize(dst) > limit:
                _refuse(path, size, limit, "part %d still came out at %s" % (i + 1, core.megabytes(os.path.getsize(dst))), target)
            want = min(seconds, a + length) - a
            made, _h = _probe(ffprobe, dst)
            if abs(made - want) > 1.5:                             # a part that came out short would pass for the whole stretch
                _refuse(path, size, limit, "part %d came out %.1f s long where %.1f s were cut" % (i + 1, made, want), target)
            out.append({"path": dst, "from": float(a), "to": float(a + want), "bytes": os.path.getsize(dst), "seconds": round(made, 1)})
        core.write_json(meta, {"format": f"{brand.COMMAND}-parts-v2", "from": path, "parts": out, "how": p["how"], "limit": limit})
    return out
