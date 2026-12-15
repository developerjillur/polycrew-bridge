"""What every CLI adapter gives the bridge: a probe (installed, version, signed in), its models and effort levels, its
usage limits, its capabilities, the argument list of one run, and a reader that turns the CLI's own output lines into
the bridge's plain events. An adapter never decides policy; runs.py does."""
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from .. import core

LIMIT_RE = re.compile(r"(?i)(usage limit|rate.?limit|quota|resource_exhausted|\b429\b|out of [a-z ]*messages|limit reached|"
                      r"too many requests|exhausted your)")
AUTH_RE = re.compile(r"(?i)(not logged in|please (log|sign) ?in|unauthori[sz]ed|\b401\b|auth method|no active credentials|"
                     r"invalid api key|login required|authentication (failed|required)|has been disabled)")
RESET_RE = re.compile(r"(?i)try again at ([A-Za-z]{3,9})\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4}),? (\d{1,2}):(\d{2})\s*([AP]M)")
MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}


def classify(message):
    """limited, auth or failed, from an error text."""
    m = message or ""
    if LIMIT_RE.search(m):
        return "limited"
    if AUTH_RE.search(m):
        return "auth"
    return "failed"


def reset_epoch(message):
    """The local time in 'try again at Dec 10th, 2026 6:40 PM' as epoch seconds, or None."""
    m = RESET_RE.search(message or "")
    if not m:
        return None
    mon = MONTHS.get(m.group(1)[:3].lower())
    if not mon:
        return None
    hour = int(m.group(4)) % 12 + (12 if m.group(6).upper() == "PM" else 0)
    try:
        return time.mktime(datetime(int(m.group(3)), mon, int(m.group(2)), hour, int(m.group(5))).timetuple())
    except (ValueError, OverflowError):
        return None


def iso_epoch(text):
    """'2026-12-16T13:06:38Z' as epoch seconds, or None."""
    try:
        t = (text or "").strip().replace("Z", "+00:00")
        return datetime.fromisoformat(t).timestamp()
    except ValueError:
        return None


def ev(kind, **fields):
    d = {"t": core.iso(), "kind": kind}
    d.update({k: v for k, v in fields.items() if v is not None})
    return d


class Adapter(object):
    name = ""
    title = ""
    bin_names = ()
    efforts = ()                 # effort words the CLI's flag takes; empty when it has no effort flag
    prompt_by = "stdin"          # stdin or argv
    access_levels = core.ACCESS  # the access levels the CLI can really hold a run to
    access_why = ""              # why a level is missing, for the refusal (access_note below is the line for the agent)
    reads_anywhere = False       # True: the CLI opens a file outside its working folder without asking
    quiet = False                # True: the CLI writes nothing until it ends, so silence is not a stall
    grant_help = ""              # what `--grant` takes for this CLI; empty: its permissions are not given through the bridge
    ARGV_PROMPT_MAX = 120000     # bytes one argument holds where the system caps a single argument (Linux: 128 KiB)

    def __init__(self, cfg=None):
        self.cfg_all = cfg or core.config()
        self.cfg = self.cfg_all["targets"].get(self.name) or {}

    # ---- facts about the CLI
    def binary(self):
        return core.which(self.bin_names, self.name, self.cfg_all)

    def version(self):
        b = self.binary()
        if not b:
            return None
        code, out, err = core.run_quiet([b, "--version"], timeout=20)
        text = (out or err or "").strip().splitlines()
        return text[0].strip() if text else None

    def auth(self):
        """(state, note): state is ok, no or unknown."""
        return "unknown", None

    def probe(self):
        b = self.binary()
        state, note = self.auth() if b else ("unknown", None)
        return {"installed": bool(b), "path": core.short(b), "version": self.version() if b else None, "auth": state, "auth_note": note}

    def models(self):
        """{"items": [{"id", "name", "efforts", "default_effort", "context", "hidden"}], "default", "source"}"""
        return {"items": [], "default": None, "source": "none"}

    def limits(self):
        """{"state": ok|limited|unknown, "windows": [{"name", "used", "left", "resets_at"}], "plan", "until", "source", "note"}"""
        return {"state": "unknown", "windows": [], "source": "none", "note": "this CLI gives no usage reading without a run"}

    def capabilities(self):
        return {}

    # ---- one run
    def build(self, run, run_dir):
        """{"argv": [...], "stdin": text or None} for a run record."""
        raise core.BridgeError("the %s adapter cannot build a run" % self.name)

    def new_state(self):
        return {"session": None, "text": "", "chunks": [], "usage": {}, "error": None, "status": None, "limit_reset": None,
                "model": None, "tools": 0, "cost_usd": None, "limits_seen": None, "final": False, "denied": None, "net_errors": 0}

    def feed(self, line, st):
        """Read one output line of the CLI into the state; returns the bridge events it produced."""
        return []

    def finish(self, st, code, run_dir):
        """Settle st["text"] and st["status"] after the CLI exited with `code`."""
        if not st["text"] and st["chunks"]:
            st["text"] = "".join(st["chunks"]).strip()
        if st["status"] is None:
            if st["error"]:
                st["status"] = classify(st["error"])
            else:
                st["status"] = "done" if code == 0 else "failed"
        if st["status"] in ("limited",) and not st["limit_reset"]:
            st["limit_reset"] = reset_epoch(st["error"])

    def access_note(self, access, grants):
        """A line for the agent about what this CLI cannot do at this access level; empty when there is nothing to say."""
        return ""

    def collect(self, run, session, started):
        """Files the CLI made for this conversation outside the run's folder, brought into it; their names. None by default."""
        return []

    def check_grant(self, grant):
        """Refuse a `--grant` value this CLI has no use for."""
        raise core.BridgeError("%s takes no --grant: %s" % (self.name, self.grant_note), code=1, kind="refused")

    grant_note = "what it may do is set by its access level (read, write, full)"

    # ---- helpers
    ARGV_SPARE = 16384           # left for the other arguments and for what the worker adds to the child's environment
    media_budget = None          # bytes of video, audio and pictures one request of the CLI carries in all, where one is known
    attach_max = None            # bytes: the largest file the CLI's own file tool opens, where one is known
    spill = False                # set by the worker when the system refused the command line: the prompt goes by file

    def argv_room(self):
        """Bytes of prompt one argument may carry. Linux caps a single argument at 128 KiB whatever the whole line may
        hold. macOS caps only the whole command line with its environment (ARG_MAX, 1 MiB), so half of what the
        environment leaves is taken; a very large environment leaves less, down to nothing. `argv_prompt_max` in the
        config sets it by hand. A command line the system still refuses is started again by the worker with the prompt
        in a file (`spill`)."""
        own = self.cfg_all.get("argv_prompt_max")
        if isinstance(own, int) and not isinstance(own, bool) and own > 0:
            return own
        if sys.platform != "darwin":
            return self.ARGV_PROMPT_MAX
        try:
            total = os.sysconf("SC_ARG_MAX")
            env = sum(len(os.fsencode(k)) + len(os.fsencode(v)) + 2 for k, v in os.environ.items())
        except (ValueError, OSError, AttributeError):
            return self.ARGV_PROMPT_MAX
        return max(0, (total - env - self.ARGV_SPARE) // 2)

    def by_file(self, run):
        """Whether this start's prompt is too long for one argument. Counted in bytes: a letter outside ASCII is two to four bytes."""
        return bool(self.spill) or len(run["prompt"].encode("utf-8")) > self.argv_room()

    @staticmethod
    def task_dir(run_dir):
        """The folder a run's task files sit in: inside the run's folder, apart from its record, as a full path (the
        CLI starts in the project's folder, not in the worker's)."""
        return Path(run_dir).resolve() / "task"

    def task_file(self, run, run_dir):
        """The file a prompt too long for an argument is read from. It holds the text of this start (a retry's or a
        follow-up's own words included, which the run's prompt.md does not hold), and each text has a file of its
        own, so the pointer of an earlier turn of the same conversation still opens what it named."""
        folder = self.task_dir(run_dir)
        folder.mkdir(parents=True, exist_ok=True)
        text = run["prompt"]
        f = folder / ("task-%s.md" % hashlib.sha256(text.encode("utf-8")).hexdigest()[:12])
        if not f.exists():
            f.write_text(text, encoding="utf-8")
        return f

    def pointed(self, run, run_dir):
        """(the prompt as one argument, the task file it points at or None)."""
        if not self.by_file(run):
            return run["prompt"], None
        f = self.task_file(run, run_dir)
        return "Your full task is in the file %s (UTF-8 text). Read all of it first, then do it." % f, f

    def argv_prompt(self, run, run_dir):
        """The prompt as one argument, or a pointer to a file when it is too long for an argument."""
        return self.pointed(run, run_dir)[0]

    @staticmethod
    def parse(line):
        line = line.strip()
        if not line or line[0] != "{":
            return None
        try:
            o = json.loads(line)
        except ValueError:
            return None
        return o if isinstance(o, dict) else None

    def fail(self, st, message):
        st["error"] = message
        st["status"] = classify(message)
        st["limit_reset"] = st["limit_reset"] or reset_epoch(message)
        return ev("error", text=core.clip(message, 600), status=st["status"])
