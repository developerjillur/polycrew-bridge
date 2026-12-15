"""An API gateway that speaks the OpenAI chat-completions shape, for the one thing no CLI passes on: a GPT model hearing
an audio track itself. Through the Codex CLI neither the sound nor the picture of a video or an audio file reaches the
model; through such a gateway it hears audio and sees pictures, and it takes no video part at all (the API names its
accepted parts: text, image, audio, file). So a video goes to it as its sound in parts plus labelled frame sheets.

Two forms of the audio part are sent, chosen by `gateway.audio_form`: "openai" (the default, the official part
{"type": "input_audio", "input_audio": {"data": BASE64, "format": "mp3"}}) and "audio_url" (the part
{"type": "input_audio", "audio_url": "data:audio/mpeg;base64,..."}, which some gateways take instead).

Off until `gateway.url` is set (and `gateway.model` with it, in a terminal of the user's own). The key is read when a call is made, from the environment
variable or the command the config names, and is never written, logged or put into an error or an answer. Plain http is
taken only where the host's every address is on this machine itself; a redirect is never followed."""
import base64
import json
import ipaddress
import os
import re
import shutil
import socket
import subprocess
import urllib.error
import urllib.parse
import urllib.request

from . import brand, core

KEY_OK = re.compile(r"[\x21-\x7e]{8,4096}\Z")                      # one line, no spaces or control characters: safe as a header


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the key to another address: none is followed."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _own_addresses():
    """The addresses of this machine's own interfaces, as `ifconfig` (or, where there is none, `ip addr`) lists them (a
    hosts-file name may point at one)."""
    argv = ([shutil.which("ifconfig") or "/sbin/ifconfig"] if os.path.exists(shutil.which("ifconfig") or "/sbin/ifconfig")
            else [shutil.which("ip") or "ip", "-o", "addr"])
    try:
        out = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             timeout=10).stdout.decode("ascii", "replace")
    except (OSError, subprocess.SubprocessError):
        return set()
    found = set()
    for m in re.finditer(r"\binet6?\s+([0-9a-fA-F:.]+)", out):
        try:
            found.add(ipaddress.ip_address(m.group(1)))
        except ValueError:
            continue
    return found


def _loopback(host):
    """True when every address `host` resolves to is on this machine itself: loopback (127.0.0.0/8, ::1) or an address one of
    its own interfaces holds. A name that merely ends in .local proves nothing and is resolved like any other."""
    try:
        infos = socket.getaddrinfo(host, None)
    except (OSError, UnicodeError):
        return False
    try:
        addrs = set(ipaddress.ip_address(i[4][0].split("%")[0]) for i in infos)
    except ValueError:
        return False
    if not addrs:
        return False
    if all(a.is_loopback for a in addrs):
        return True
    own = _own_addresses()
    return all(a.is_loopback or a in own for a in addrs)


AUDIO_FORMS = ("openai", "audio_url")


def settings(cfg=None):
    g = dict((cfg or core.config()).get("gateway") or {})
    url = str(g.get("url") or "").strip()
    if not url:
        raise core.BridgeError("no API gateway is set, so GPT cannot be given sound here: it is turned on once, in a terminal of your own "
                               f"(`{brand.COMMAND} config set gateway.url URL`, then `gateway.model`). Without it: `--by agy` hears and watches, `--by codex` reads the "
                               "frames of a video as pictures", code=1, kind="missing")
    u = urllib.parse.urlparse(url)
    host = (u.hostname or "").lower()
    if u.scheme not in ("http", "https") or not host or u.username or u.password:
        raise core.BridgeError("gateway.url is not a plain http(s) address", code=2, kind="usage")
    if u.scheme == "http" and not _loopback(host):
        raise core.BridgeError("gateway.url is plain http to an address that is not on this machine itself: a key is not sent that way "
                               "(use https, or a name that resolves to this machine)", code=1, kind="refused")
    form = str(g.get("audio_form") or "openai")
    if form not in AUDIO_FORMS:
        raise core.BridgeError("gateway.audio_form is %r: use \"openai\" (the official input_audio part) or \"audio_url\"" % form,
                               code=2, kind="usage")
    g["url"], g["audio_form"] = url, form
    return g


def _key(g):
    name = str(g.get("key_env") or "")
    key = (os.environ.get(name) or "").strip() if name else ""
    cmd = g.get("key_cmd")
    if not key and isinstance(cmd, list) and cmd and all(isinstance(x, str) for x in cmd):
        try:
            done = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15)
            key = done.stdout.decode("utf-8", "replace").strip() if done.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            key = ""
    if not key:
        raise core.BridgeError("the gateway's key was not found (config gateway.key_env names an environment variable, gateway.key_cmd "
                               "a command that prints it, such as the keychain's own reader)", code=1, kind="auth")
    if not KEY_OK.match(key):                                      # never put into a header, and never into this message
        raise core.BridgeError("what was read as the gateway's key is not one line of plain characters: nothing was sent", code=1, kind="auth")
    return key


def _b64(path):
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode("ascii")


def ask(text, images=(), audios=(), cfg=None, model=None, timeout=None, max_tokens=16000):
    """One question with pictures and sound to the gateway's model. Returns {"text", "usage", "model", "seconds"}."""
    g = settings(cfg)
    used = model or g.get("model")
    if not used:
        raise core.BridgeError("gateway.url is set but gateway.model is not: name the model the gateway should use "
                               f"(`{brand.COMMAND} config set gateway.model MODEL`)", code=2, kind="usage")
    key = _key(g)
    parts = [{"type": "text", "text": text}]
    for p in images:
        parts.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + _b64(p)}})
    for p in audios:
        if g["audio_form"] == "audio_url":
            parts.append({"type": "input_audio", "audio_url": "data:audio/mpeg;base64," + _b64(p)})
        else:
            parts.append({"type": "input_audio", "input_audio": {"data": _b64(p), "format": "mp3"}})
    body = {"model": used, "max_tokens": int(max_tokens), "stream": True, "messages": [{"role": "user", "content": parts}]}
    began = core.now()
    out, usage, ended, cut = [], {}, False, False
    try:
        req = urllib.request.Request(g["url"], data=json.dumps(body).encode("utf-8"), headers={
            "Content-Type": "application/json", "Accept": "text/event-stream", "Authorization": "Bearer " + key})
        opener = urllib.request.build_opener(_NoRedirect)
        with opener.open(req, timeout=int(timeout or g.get("timeout_s") or 900)) as resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    ended = True
                    break
                try:
                    ev = json.loads(data)
                except ValueError:
                    continue
                if isinstance(ev.get("error"), (dict, str)):
                    raise core.BridgeError("the gateway reported an error mid-answer: %s" % _said(ev["error"], key), code=1, kind="error")
                for ch in ev.get("choices") or []:
                    piece = (ch.get("delta") or {}).get("content") or (ch.get("message") or {}).get("content")
                    if isinstance(piece, str):
                        out.append(piece)
                    if ch.get("finish_reason"):
                        ended = True
                        cut = cut or ch["finish_reason"] in ("length", "max_tokens", "content_filter")
                if isinstance(ev.get("usage"), dict):
                    usage = ev["usage"]
    except urllib.error.HTTPError as e:
        if 300 <= e.code < 400:
            raise core.BridgeError("the gateway answered with a redirect (HTTP %d): none is followed, so the key goes nowhere else; set "
                                   "gateway.url to the final address" % e.code, code=1, kind="refused")
        said = _said(e.read().decode("utf-8", "replace"), key)
        kind = {401: "auth", 403: "auth", 429: "limited"}.get(e.code, "usage" if 400 <= e.code < 500 else "network")
        raise core.BridgeError("the gateway answered HTTP %d: %s" % (e.code, said), code=3 if kind == "limited" else 1, kind=kind)
    except core.BridgeError:
        raise
    except (urllib.error.URLError, OSError, ValueError) as e:      # the words of such an error can hold a header: none of them is passed on
        raise core.BridgeError("the gateway could not be reached (%s)" % type(getattr(e, "reason", e)).__name__, code=1, kind="network")
    text_out = "".join(out).strip()
    if key in text_out:                                            # a gateway that echoes the key back: it is not kept in an answer
        text_out = text_out.replace(key, "<key>")
    if not text_out:
        raise core.BridgeError("the gateway's model ended without an answer", code=1, kind="empty")
    if not ended:
        raise core.BridgeError("the gateway's answer broke off before its end (%d characters came): nothing of it is kept" % len(text_out),
                               code=1, kind="network")
    if cut:
        raise core.BridgeError("the gateway's model stopped at its length limit: the answer is not whole, nothing of it is kept", code=1, kind="error")
    return {"text": text_out, "usage": usage, "model": used, "seconds": round(core.now() - began, 1)}


def _said(body, key):
    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
    try:
        got = json.loads(text)
        err = got.get("error") if isinstance(got, dict) else None
        text = (err.get("message") if isinstance(err, dict) else err) or text
    except (ValueError, AttributeError):
        pass
    return core.redact(core.clip(core.flat(str(text)).replace(key, "<key>"), 300))


def audio_parts(path, folder, part_s=240):
    """The sound of a media file as mp3 parts of at most `part_s` seconds: [(file, from second, to second)]. One upstream
    call carries a few minutes of sound (a whole 18-minute track in one call ends in a gateway timeout)."""
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise core.BridgeError("cutting a sound track needs ffmpeg on the PATH", code=1, kind="missing")
    part_s = max(30, int(part_s or 240))
    done = subprocess.run(["nice", "-n", "10", ffmpeg, "-y", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "24000", "-c:a", "libmp3lame",
                           "-b:a", "64k", "-f", "segment", "-segment_time", str(part_s), "-reset_timestamps", "1",
                           os.path.join(str(folder), "sound-%03d.mp3")], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.PIPE, timeout=3600)
    names = sorted(n for n in os.listdir(str(folder)) if n.startswith("sound-") and n.endswith(".mp3"))
    if done.returncode != 0 or not names:
        last = (done.stderr.decode("utf-8", "replace").strip().splitlines() or ["no sound track"])[-1]
        raise core.BridgeError("no sound could be taken from %s (%s)" % (core.short(str(path)), core.clip(last, 200)), code=1, kind="error")
    out, at = [], 0.0
    for n in names:
        p = os.path.join(str(folder), n)
        try:
            d = float(subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p], stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, timeout=60).stdout.decode().strip() or 0)
        except (OSError, ValueError, subprocess.SubprocessError):
            d = float(part_s)
        out.append((p, round(at, 1), round(at + d, 1)))
        at += d
    return out
