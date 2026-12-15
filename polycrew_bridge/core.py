"""Shared ground of PolyCrew Bridge: where state lives, JSON files written whole, file locks, time, the config with its
defaults, how a CLI binary is found and what environment a child CLI gets. Standard library only, Python 3.9 syntax."""
import copy
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from . import brand

VERSION = "0.13.0"
PRIORITY = {"high": 0, "normal": 1, "low": 2}      # who starts first when runs wait for a slot
PKG_DIR = Path(__file__).resolve().parent                  # the installed package folder
ROOT = PKG_DIR.parent                                      # a clone's top folder, or site-packages for an installed wheel
EXTRA_PATH = ("~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin", "/home/linuxbrew/.linuxbrew/bin", "~/.npm-global/bin", "~/.bun/bin",
              "~/.cargo/bin")
ACCESS = ("read", "write", "full")
TERMINAL = ("done", "failed", "limited", "auth", "timeout", "cancelled", "refused")
# A child CLI must not believe it is the parent Claude Code session: hooks find a transcript through these.
ENV_DROP = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_SSE_PORT")
# What a Claude Code session puts into its own environment (its token, its model choices, its messaging socket). A bridged
# agent gets none of it: each CLI signs in the way it does in the user's own terminal. CLAUDE_CONFIG_DIR is the user's own.
LEAD_ENV_PREFIXES = ("ANTHROPIC_", "CLAUDE_")
LEAD_ENV_KEEP = ("CLAUDE_CONFIG_DIR",)

DEFAULTS = {
    "max_parallel": 4,
    # The machine comes first. An agent CLI is a heavy process (one small Antigravity turn takes about 15 CPU-seconds),
    # so every run works at a lower priority, and while the machine is busy the bridge starts one run at a time.
    "nice": 5,                    # priority of a run's CLI and of the bridge's own readings (0: as started, 20: lowest)
    "busy_load": 3.0,             # 1-minute load average per CPU core from which the machine counts as busy (0: never)
    "busy_cpu": 0.8,              # a high load counts as busy only while this share of the cores is really in use (0: load alone decides)
    "busy_parallel": 1,           # runs at once while it is busy, or while macOS reports memory pressure
    "busy_memory": True,          # macOS memory pressure counts as busy, also when busy_load is 0 (false: the memory rule is off)
    "mem_hold_s": 300,            # at critical memory pressure no new run starts for this long; after it, one at a time
    "peer_timeout_s": 900,        # the time limit of a reader's or an answerer's turn inside another run (--peer, --consult)
    "peer_queue_s": 600,          # how long that turn may also wait in the line before the author goes on without it
    "max_depth": 1,
    "eye": "agy",                # who watches a video or hears an audio file for an agent that cannot (an `ASK-EYE:` line): TARGET or TARGET:MODEL
    "eye_default": 2,             # how often a run on a model that cannot watch or hear may ask, when its task names media (0: never)
    "eye_timeout_s": 1800,        # the time limit of one look
    "argv_prompt_max": 0,         # bytes of prompt one argument may carry; 0: what this system holds (Adapter.argv_room)
    "default_access": "write",
    "allow_full_access": False,
    "default_timeout_s": 3600,
    "steer_open_wait_s": 45,      # how long `steer` waits for a CLI that is just starting to open its conversation
    "report_footer": True,
    "retries": 2,                 # further tries after a network cut or a stall, each continuing the same conversation
    "retry_wait_s": [15, 45, 120, 300],   # the pause before try 2, 3, 4, 5
    "limit_margin_s": 20,         # how long after the reset time a waiting run starts again
    "idle_s": 1200,               # no step from the CLI for this long: it is stopped and tried again (0: never)
    "net_grace_s": 150,           # the CLI only reports a dead connection for this long: it is stopped and tried again
    "net_wait_max_s": 1800,       # how long a retry waits for the network to come back
    "linger_s": 45,               # a CLI that stays alive this long after its final result is ended; the result counts
    "on_limit": "stop",           # stop: end as limited and say when it resets. wait: wait for the reset, then continue
    "limit_wait_max_s": 21600,    # the longest reset a run waits for
    "fix_rounds": 1,              # turns the agent gets to repair work that fails the lead's --check, --expect or --schema
    "capacity_wait_s": [60, 180, 300],   # checked work is missing and the agent names a service with no capacity: wait, ask again
    "check_timeout_s": 600,
    "answer_max_chars": 60000,    # a longer answer is shown cut on a terminal and to a lead's tool call, never to a pipe or a file
    "prompt_context_share": 0.5,  # a task larger than this share of the model's context window is refused
    "pass_lead_env": False,       # True: a bridged CLI also gets the Claude Code session's own ANTHROPIC_* and CLAUDE_* variables
    "auto_order": ["codex", "agy", "claude", "gemini"],
    # The model (and effort) a run gets when the lead names none, where the CLI lists that model today; a model the CLI no
    # longer lists is passed over and the CLI's own default runs. targets.NAME.default_model, the user's own, comes first.
    # Empty by default (every CLI runs its own default); for example {"codex": {"model": "MODEL", "effort": "high"}}.
    "prefer": {},
    "book_adds_models": False,    # True: `auto` may also pick a model the routes do not name, on its record in the book alone
    # An API gateway that speaks the OpenAI chat-completions shape, for what no CLI passes on: a GPT model hearing an audio
    # track itself (`polycrew eye FILE Q --by codex`). Off until url is set; model is then required. The key is read when a
    # call is made (key_env, else key_cmd), never kept. audio_form: "openai" sends the official input_audio part (base64 mp3);
    # "audio_url" sends an audio_url part, for a gateway that takes that form.
    "gateway": {"url": None, "model": None, "key_env": "OPENAI_API_KEY", "key_cmd": None, "audio_form": "openai",
                "part_s": 240, "timeout_s": 900},
    "watch": {"pictures_max": 600, "sheets_max": 24},   # one frame-by-frame file; picture sheets one image call carries
    # How old a reading may be before the CLI is asked again. One full reading of every CLI costs about 12 CPU-seconds and
    # 700 MB, so the readings are kept long; a run that meets a limit or a sign-out records
    # it at once, whatever these say. refresh_s: how old the registry may be before a session's start reads it again.
    "ttl": {"probe": 3600, "models": 21600, "limits": 600, "limit_hold": 3600, "refresh_s": 600, "refusal_shown": 86400},
    "targets": {
        "codex": {"enabled": True, "bin": None, "default_model": None, "default_effort": None, "deny_models": [], "extra_args": []},
        # write_allows: rules every Antigravity run with write access gets on top of file edits. "command" (its shell) is
        # not in it: that shell has no sandbox (it can write outside its folder, and a deny rule does not hold).
        "agy": {"enabled": True, "bin": None, "default_model": None, "default_effort": None, "deny_models": [], "extra_args": [],
                "write_allows": ["write_file"]},
        # Google moved individual accounts to Antigravity, so a Gemini CLI signed in with one is refused and Google's models come
        # through agy. The target works with an API key or a Workspace account; set enabled to false to leave it out.
        "gemini": {"enabled": True, "bin": None, "default_model": None, "default_effort": None, "deny_models": [], "extra_args": []},
        "claude": {"enabled": True, "bin": None, "default_model": "sonnet", "default_effort": "high",
                   "deny_models": [], "extra_args": []},
    },
}


class BridgeError(Exception):
    """A refusal or failure with a plain reason. kind: refused, usage, missing, limited, auth, error."""

    def __init__(self, message, code=1, kind="refused", **extra):
        Exception.__init__(self, message)
        self.message = message
        self.code = code
        self.kind = kind
        self.extra = extra

    def as_dict(self):
        d = {"ok": False, "kind": self.kind, "error": self.message}
        d.update(self.extra)
        return d


# ------------------------------------------------------------------------------------------------------------ paths
_HOME_SHUT = set()


def entry_path():
    """The file that starts the CLI or a worker as `python -I FILE`: it sits in the package, so it is the same file from a
    clone and from an installed wheel."""
    return str(PKG_DIR / "_entry.py")


def launcher():
    """The command the Claude plugin and the hook call: bin/polycrew of a clone; else the console script this process was
    started with; else `polycrew` on the PATH (the usual user folders added). None when none is found."""
    clone = ROOT / "bin" / brand.COMMAND
    if clone.is_file() and os.access(str(clone), os.X_OK):
        return str(clone)
    first = os.path.abspath(sys.argv[0]) if sys.argv and sys.argv[0] else ""
    if first and os.path.basename(first) == brand.COMMAND and os.path.isfile(first) and os.access(first, os.X_OK):
        return first
    return shutil.which(brand.COMMAND, path=search_path())


def home():
    p = Path(brand.default_home())
    p.mkdir(parents=True, exist_ok=True)
    if str(p) not in _HOME_SHUT:                                   # tasks, answers and raw output: this user's account only
        _HOME_SHUT.add(str(p))
        try:
            if (p.stat().st_mode & 0o077) and p.stat().st_uid == os.getuid():
                os.chmod(str(p), 0o700)
        except OSError:
            pass
    return p


def sub(name):
    p = home() / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def short(path):
    """A path with the home folder written as ~ (what a person reads, never what a program opens)."""
    if not path:
        return path
    s, h = str(path), str(Path.home())
    return "~" + s[len(h):] if s == h or s.startswith(h + os.sep) else s


# ------------------------------------------------------------------------------------------------------------- time
def now():
    return time.time()


def iso(ts=None):
    return datetime.fromtimestamp(now() if ts is None else ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def local(ts):
    """Epoch seconds as this machine's local wall time, for a person."""
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else None


def span(seconds):
    s = int(max(0, seconds or 0))
    if s < 90:
        return "%ds" % s
    if s < 5400:
        return "%dm" % round(s / 60.0)
    if s < 172800:
        return "%.1fh" % (s / 3600.0)
    return "%.1fd" % (s / 86400.0)


def new_id(prefix, n=8):
    return "%s-%s" % (prefix, uuid.uuid4().hex[:n])


# ------------------------------------------------------------------------------------------------------- JSON files
def read_json(path, default=None):
    try:
        with open(str(path), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data):
    """Write the whole file to a sibling temp file, then rename: a reader never sees half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True)
            f.write("\n")
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def append_line(path, obj):
    with open(str(path), "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def read_lines(path, tail=None):
    out = []
    try:
        with open(str(path), encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return out[-tail:] if tail else out


@contextmanager
def locked(name, wait=True):
    """An exclusive lock on a named file under locks/. With wait False, yields None when another holder has it."""
    path = sub("locks") / (re.sub(r"[^A-Za-z0-9_.-]", "_", name) + ".lock")
    f = open(str(path), "a+")
    try:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except OSError:
            yield None
            return
        yield f
    finally:
        try:
            fcntl.flock(f, fcntl.LOCK_UN)
        except OSError:
            pass
        f.close()


# ----------------------------------------------------------------------------------------------------------- config
def _merge(base, over):
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def config_path():
    return home() / "config.json"


def config():
    cfg = copy.deepcopy(DEFAULTS)
    user = read_json(config_path(), {})
    if isinstance(user, dict):
        _merge(cfg, user)
    if isinstance(cfg.get("targets"), dict):
        for name in [n for n in cfg["targets"] if n not in DEFAULTS["targets"]]:
            del cfg["targets"][name]                              # a setting kept for a CLI the bridge no longer has
    return cfg


def config_set(key, value):
    """Set one dotted key in the user's config file (only what differs from the defaults is stored)."""
    user = read_json(config_path(), {}) or {}
    node = user
    parts = key.split(".")
    for p in parts[:-1]:
        node = node.setdefault(p, {})
        if not isinstance(node, dict):
            raise BridgeError("%s is not a section" % p, code=2, kind="usage")
    node[parts[-1]] = value
    write_json(config_path(), user)
    return user


# --------------------------------------------------------------------------------------------------------- binaries
def search_path():
    parts = [p for p in (os.environ.get("PATH") or "").split(os.pathsep) if p]
    for extra in EXTRA_PATH:
        e = os.path.expanduser(extra)
        if e not in parts:
            parts.append(e)
    return os.pathsep.join(parts)


def which(names, target=None, cfg=None):
    """The binary of a target: its config `bin`, then POLYCREW_<TARGET>_BIN, then the PATH with the usual
    user folders added (an app started from the Dock has a short PATH)."""
    if target:
        pinned = ((cfg or config())["targets"].get(target) or {}).get("bin") or os.environ.get(f"{brand.ENV_PREFIX}%s_BIN" % target.upper())
        if pinned:
            p = os.path.expanduser(pinned)
            return p if os.path.isfile(p) and os.access(p, os.X_OK) else None
    for n in names:
        p = shutil.which(n, path=search_path())
        if p:
            return p
    return None


# Variables that carry a credential by their name, and the ones each CLI may keep because they are its own vendor's.
SECRET_ENV = re.compile(r"(_API_KEY|_TOKEN|_SECRET|_PASSWORD|_CREDENTIALS|_ACCESS_KEY)$|^(AWS_|GH_|GITHUB_)")
OWN_ENV = {"codex": ("OPENAI_", "CODEX_"), "agy": ("GEMINI_", "GOOGLE_"), "gemini": ("GEMINI_", "GOOGLE_"),
           "claude": ("ANTHROPIC_", "CLAUDE_")}


def child_env(extra=None, target=None, access=None):
    """The environment of a process the bridge starts. With `target` (an agent's CLI): the lead session's own
    variables never go along, another vendor's credentials never go along, and below full access neither does the
    user's ssh agent. Without it (a status probe of a CLI): only the lead session's variables are held back."""
    env = {k: v for k, v in os.environ.items() if k not in ENV_DROP}
    cfg = config()
    if not cfg.get("pass_lead_env"):
        in_lead = "CLAUDECODE" in os.environ or "CLAUDE_CODE_ENTRYPOINT" in os.environ
        if in_lead or (target and target != "claude"):
            env = {k: v for k, v in env.items() if k in LEAD_ENV_KEEP or not k.startswith(LEAD_ENV_PREFIXES)}
        if target:
            own = OWN_ENV.get(target, ()) + tuple((cfg["targets"].get(target) or {}).get("pass_env") or ())
            env = {k: v for k, v in env.items() if k.startswith(brand.ENV_SWITCH) or (own and k.startswith(own)) or not SECRET_ENV.search(k)}
            if access != "full":
                env.pop("SSH_AUTH_SOCK", None)
            gw = cfg.get("gateway") or {}
            name = str(gw.get("key_env") or "")
            # The gateway's key is the bridge's alone: held back once a gateway is set, or a key variable of its own is
            # named. The default name (OPENAI_API_KEY) stays with Codex while no gateway is set: that is its own sign-in.
            if name and (gw.get("url") or name != DEFAULTS["gateway"]["key_env"]):
                env.pop(name, None)
    env["PATH"] = search_path()
    env[brand.ENV_SWITCH] = "1"
    env[brand.env("DEPTH")] = str(depth() + 1)
    env.update(extra or {})
    return env


_UNDER_WORKER = []


def under_worker():
    """True when a bridge worker is among this process's ancestors. Read from the process table, so an agent's shell
    cannot argue it away by changing its environment; when `ps` does not answer, the environment alone decides."""
    if _UNDER_WORKER:
        return _UNDER_WORKER[0]
    found = False
    try:                                                           # not run_quiet: that builds a child environment, which asks the depth
        done = subprocess.run([shutil.which("ps") or "/bin/ps", "-Ao", "pid=,ppid=,command="], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=15)
        code, out = done.returncode, done.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        code, out = None, ""
    if code == 0:
        table = {}
        for line in out.splitlines():
            parts = line.split(None, 2)
            if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
                table[int(parts[0])] = (int(parts[1]), parts[2])
        pid, hops = os.getppid(), 0
        while pid > 1 and pid in table and hops < 64:
            ppid, cmd = table[pid]
            if "_entry.py" in cmd and "--worker" in cmd.split():
                found = True
                break
            pid, hops = ppid, hops + 1
    _UNDER_WORKER.append(found)
    return found


def depth():
    """How deep inside bridge runs this process is: the count the bridge handed down, and at least 1 under a worker."""
    try:
        env = int(os.environ.get(brand.env("DEPTH")) or 0)
    except ValueError:
        env = 0
    return max(env, 1 if under_worker() else 0)


def run_quiet(argv, timeout=30, cwd=None, stdin_text=None):
    """(exit code or None, stdout, stderr) of a short helper command; never raises."""
    try:
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, cwd=cwd, env=child_env(),
                           input=(stdin_text or "").encode("utf-8") if stdin_text is not None else None,
                           stdin=None if stdin_text is not None else subprocess.DEVNULL)
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        return None, "", "timed out after %ss" % timeout
    except OSError as e:
        return None, "", str(e)


def pid_alive(pid):
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError):
        return False


RELAYS = {"codex": "codex", "agy": "antigravity", "gemini": "gemini-cli", "claude": "claude-cli"}   # subagent names


def read_own_json(path):
    """A file the bridge keeps for the lead (notes, named agents): {} when it is not there, a refusal when it is there
    and does not parse, so the next write never replaces what a hand edit broke."""
    if not os.path.exists(str(path)):
        return {}
    try:
        with open(str(path), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise BridgeError("%s does not parse (%s): fix it or move it away; nothing was changed" % (short(str(path)), e), code=1, kind="refused")
    if not isinstance(data, dict):
        raise BridgeError("%s is not a JSON object: fix it or move it away; nothing was changed" % short(str(path)), code=1, kind="refused")
    return data


MEDIA = {"image": (".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".bmp", ".tif", ".tiff"),
         "video": (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"),
         "audio": (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".aiff", ".aif")}


def media_kind(path):
    """image, video or audio by the file's ending, else None (a document or code file)."""
    ext = os.path.splitext(path)[1].lower()
    for kind, exts in MEDIA.items():
        if ext in exts:
            return kind
    return None


SKIP_DIRS = frozenset((".git", "node_modules", "__pycache__", ".venv", "venv", ".next", ".cache"))
TREE_CAP = 20000


def tree_snapshot(root, cap=TREE_CAP):
    """{relative path: (mtime, size)} of the files under `root`, or None when there are more than `cap` (a folder that
    large is not followed file by file). Version-control and package folders are passed over."""
    snap = {}
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            if f == ".DS_Store":
                continue
            p = os.path.join(base, f)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            snap[os.path.relpath(p, root)] = (st.st_mtime_ns, st.st_size)
            if len(snap) > cap:
                return None
    return snap


def tree_diff(before, after, most=200):
    """What changed between two snapshots: created, modified and deleted paths (each list cut at `most`)."""
    created = sorted(k for k in after if k not in before)
    deleted = sorted(k for k in before if k not in after)
    modified = sorted(k for k in after if k in before and after[k] != before[k])
    out = {"created": created[:most], "modified": modified[:most], "deleted": deleted[:most]}
    more = len(created) + len(modified) + len(deleted) - sum(len(v) for v in out.values())
    if more:
        out["more"] = more
    return out


EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


GONE = "is no longer served for this account"


_MACHINE = {}


def machine(cfg=None, fresh=False):
    """How busy this machine is right now: {load, cores, per_core, memory (1 normal, 2 warning, 4 critical, None unknown),
    busy, why}. Read at most every 5 s per process; it costs one sysctl call."""
    t = now()
    if not fresh and _MACHINE and t - _MACHINE["at"] < 5:
        return _MACHINE["v"]
    cfg = cfg or config()
    try:
        load = os.getloadavg()[0]
    except (OSError, AttributeError):
        load = 0.0
    cores = os.cpu_count() or 1
    mem = None
    try:
        out = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5).stdout.decode("ascii", "replace").strip()
        mem = int(out) if out.isdigit() else None
    except (OSError, subprocess.SubprocessError):
        mem = None
    limit = float(cfg.get("busy_load") or 0)
    why, cpu, note = [], None, None
    if limit and load / cores >= limit:
        # On macOS the load average can be very high with half the CPU idle and memory normal (thousands of waiting
        # threads count into the figure), which would hold every agent to one at a time. A high load is busy only while
        # the cores are really in use.
        floor = cfg.get("busy_cpu")
        floor = 0.8 if floor is None else float(floor)
        cpu = cpu_in_use(cores) if floor > 0 else None
        if cpu is None or cpu >= floor:
            why.append("load %d on %d cores%s" % (round(load), cores, ", %d%% of the CPU in use" % round(cpu * 100) if cpu is not None else ""))
        else:
            note = "load %d on %d cores, but only %d%% of the CPU is in use: not counted as busy" % (round(load), cores, round(cpu * 100))
    if not cfg.get("busy_memory", True):                           # the switch for the memory rule (tests turn it off)
        mem = None
    if mem in (2, 4):
        why.append("memory pressure %s" % ("critical" if mem == 4 else "warning"))
    v = {"load": round(load, 1), "cores": cores, "per_core": round(load / cores, 2), "memory": mem, "busy": bool(why),
         "critical": mem == 4, "why": ", ".join(why), "cpu": cpu, "note": note}
    _MACHINE.update(at=t, v=v)
    return v


def cpu_in_use(cores=None):
    """The share of this machine's cores in use right now (0 to 1), or None when it cannot be read: every process's own
    recent CPU share, as `ps` gives it, summed. One reading serves every bridge process for five seconds."""
    cores = cores or os.cpu_count() or 1
    shared = home() / "cpu.json"
    try:
        got = read_json(shared) or {}
        if now() - float(got.get("at") or 0) < 5 and isinstance(got.get("cpu"), (int, float)):
            return float(got["cpu"])
    except (TypeError, ValueError):
        pass
    try:
        done = subprocess.run([shutil.which("ps") or "/bin/ps", "-A", "-o", "%cpu="], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
        shares = [float(x.replace(",", ".")) for x in done.stdout.decode("ascii", "replace").split()]
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if done.returncode != 0 or not shares or any(x != x or x < 0 for x in shares):
        return None                                                # a reading that failed is no reading: the load alone decides
    total = sum(shares)
    cpu = round(min(1.0, total / (100.0 * cores)), 2)
    try:
        write_json(shared, {"at": now(), "cpu": cpu})
    except OSError:
        pass
    return cpu


def be_nice(cfg=None):
    """Lower this process's priority (and that of everything it starts) to the configured level; never raises it."""
    try:
        want = int((cfg or config()).get("nice") or 0)
        cur = os.nice(0)
        if want > cur:
            os.nice(want - cur)
    except (OSError, ValueError):
        pass


def flat(text):
    """One line: a name or a detail that came from an agent cannot start a line of its own in the bridge's output."""
    return " ".join(str(text).split())


def redact(text):
    """Text a CLI printed, safe to keep in the registry: an account's address is replaced."""
    return EMAIL_RE.sub("<e-mail>", text) if text else text


def fingerprint(text):
    """A short one-way mark of an account name: enough to see that the account changed, never the name itself."""
    return hashlib.sha256((brand.PACKAGE + ":" + str(text)).encode("utf-8")).hexdigest()[:10] if text else None


def clip(text, n):
    text = text or ""
    return text if len(text) <= n else text[: max(0, n - 20)] + " ... [+%d chars]" % (len(text) - n + 20)


def megabytes(n):
    """A file size as people say it: 116.3 MB (1 MB = 1,048,576 bytes, as the CLIs count their limits)."""
    return "%.1f MB" % (float(n or 0) / 1048576.0)


def cut_told(text, n, path=None, what="text"):
    """Text handed to a model, cut to `n` characters so that the reader cannot miss it: where it stops, how much is
    missing and where the whole is. An answer cut without such words is read as the author's own gap,
    and the author is asked again for what it had already said."""
    text = text or ""
    if len(text) <= n:
        return text
    shown = text[:n].rstrip()                                      # what is counted as missing is what is not shown, to the character
    return "%s\n[cut here by the bridge: %d more characters of this %s are not shown%s]" % (
        shown, len(text) - len(shown), what,
        ". The whole %s is in the file %s: read it when your task needs the rest" % (what, path) if path else "")


def critical_since():
    """When the present spell of critical memory pressure began, for every worker alike: the hold after it is one
    clock for the machine, so a run that waited long in the line does not start the moment pressure turns critical. A
    spell ends when nobody has seen critical pressure for two minutes."""
    path = sub("locks") / "critical.json"
    t = now()
    d = read_json(path)
    if not isinstance(d, dict) or t - (d.get("seen") or 0) > 120:
        d = {"since": t}
    d["seen"] = t
    try:
        write_json(path, d)
    except OSError:
        return t
    return d["since"]


def journal(what, **fields):
    """One line in the bridge's own journal (journal.jsonl in the bridge home): starts, tries and ends of runs. It
    outlives `polycrew prune`, and it never holds a prompt or an answer."""
    try:
        append_line(home() / "journal.jsonl", dict({"t": iso(), "what": what}, **{k: v for k, v in fields.items() if v is not None}))
    except OSError:
        pass
