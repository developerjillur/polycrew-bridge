"""Stand-ins for the five CLIs, for the tests only. Each prints the output shapes recorded from the real CLI (codex-cli
0.171, agy 1.5.27, claude 2.1.340, gemini 0.46) and writes what it was called with to $FAKE_LOG. FAKE_MODE: ok, limit,
auth, slow (sleeps FAKE_SLEEP seconds mid-run), crash, net (the connection drops and the CLI gives up), netdead (it only
reports a dead connection), stall (no output at all), linger (it answers and does not exit), ask (the answer asks the lead),
empty (no answer), denied (a permission was refused), denied_task (the read of the task file itself was refused; denied_task_said: and it says so as its answer), limit_soon (a limit that resets in FAKE_RESET_IN seconds). With
FAKE_COUNT (a counter file) and FAKE_FLAKY=N the mode holds for the first N starts only, then the CLI works; FAKE_WRITE_ON=N
writes FAKE_WRITE from the Nth start on. FAKE_LIMIT=1 makes the usage readers report a spent limit, FAKE_CREDITS=1
adds paid credits to the Codex account, FAKE_ACCOUNT names another Codex account, FAKE_CLAUDE_MODEL is the model claude
reports at its start, FAKE_LAUNCHER=1 makes the CLI a launcher that ignores SIGTERM and works in a child."""
import json
import os
import sys
import time

MODE = os.environ.get("FAKE_MODE", "ok")
LIMIT_MSG = "You've hit your usage limit. Visit https://example.test/usage to purchase more credits or try again at Dec 10th, 2099 6:40 PM."


def out(obj):
    sys.stdout.write((json.dumps(obj) if not isinstance(obj, str) else obj) + "\n")
    sys.stdout.flush()


def log(name, argv, stdin_text=None):
    path = os.environ.get("FAKE_LOG")
    if path:
        with open(path, "a") as f:
            f.write(json.dumps({"cli": name, "argv": argv, "stdin": stdin_text, "cwd": os.getcwd(), "nice": os.getpriority(os.PRIO_PROCESS, 0),
                                "env": {k: os.environ.get(k) for k in ("POLYCREW", "POLYCREW_DEPTH", "POLYCREW_RUN_ID",
                                                                       "CLAUDE_CODE_SESSION_ID", "CLAUDECODE", "ANTHROPIC_AUTH_TOKEN",
                                                                       "ANTHROPIC_MODEL", "CLAUDE_CONFIG_DIR", "GH_TOKEN", "OPENAI_API_KEY",
                                                                       "SSH_AUTH_SOCK", "TMPDIR")}}) + "\n")


def starts():
    """How many times a stand-in was started in this test so far, this start included (1 without FAKE_COUNT)."""
    path = os.environ.get("FAKE_COUNT")
    if not path:
        return 1
    try:
        with open(path) as f:
            n = int(f.read() or 0) + 1
    except (OSError, ValueError):
        n = 1
    with open(path, "w") as f:
        f.write(str(n))
    return n


def said(name):
    """A test's own answer for a stand-in: FAKE_SAY_NAME. Several answers, parted by a line of five equals signs, are
    given one per start of that stand-in (the last one for every later start); FAKE_SAY_DIR holds the count."""
    raw = os.environ.get("FAKE_SAY_" + name)
    if not raw:
        return None
    parts = raw.split("\n=====\n")
    if len(parts) == 1 or not os.environ.get("FAKE_SAY_DIR"):
        return parts[0]
    path = os.path.join(os.environ["FAKE_SAY_DIR"], "fake-say-%s.count" % name.lower())
    try:
        with open(path) as f:
            n = int(f.read() or 0) + 1
    except (OSError, ValueError):
        n = 1
    with open(path, "w") as f:
        f.write(str(n))
    return parts[min(n, len(parts)) - 1]


def mode_now(n):
    """The mode of this start: FAKE_MODE, or ok once the first FAKE_FLAKY starts are over."""
    seq = [m for m in (os.environ.get("FAKE_SEQ") or "").split(",") if m]
    if seq:                                                        # one mode per start, the last one for every later start
        return seq[min(max(n, 1), len(seq)) - 1]
    flaky = int(os.environ.get("FAKE_FLAKY") or 0)
    return MODE if (not flaky or n <= flaky) else "ok"


def nap(mode=None):
    if (mode or MODE) == "slow":
        time.sleep(float(os.environ.get("FAKE_SLEEP", "30")))


def flag(argv, name, default=None):
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else default


def opt(argv, name, default=None):
    """The value of `--name=VALUE`."""
    for a in argv:
        if a.startswith(name + "="):
            return a[len(name) + 1:]
    return default


def png_bytes(w, h, seed):
    """A valid PNG of random noise, large enough to pass a size floor (about 3 bytes a pixel: noise does not compress)."""
    import random
    import struct
    import zlib
    rnd = random.Random(seed)
    rows = b"".join(b"\x00" + bytes(rnd.getrandbits(8) for _ in range(w * 3)) for _ in range(h))

    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 1)) + chunk(b"IEND", b""))


def jpeg_bytes(w, h, seed):
    """A JPEG with a valid header (SOI, APP0, a comment of random bytes, SOF0 with the size, EOI): the bridge reads sizes
    from headers, so no encoder is needed."""
    import random
    import struct
    rnd = random.Random(seed)
    pad = bytes(rnd.getrandbits(8) for _ in range(12000))
    return (b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
            + b"\xff\xfe" + struct.pack(">H", len(pad) + 2) + pad
            + b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, h, w, 1) + b"\x01\x11\x00" + b"\xff\xd9")


def picture_size():
    w, _, h = (os.environ.get("FAKE_IMAGE_SIZE") or "96x120").partition("x")
    return int(w), int(h)


def make_codex_picture(argv, prompt, thread):
    """What Codex's image tool does on a task that asks for a picture (see the top of this file)."""
    import re
    import zlib
    if not os.environ.get("FAKE_IMAGE") or flag(argv, "-s") == "read-only" or "$imagegen" not in prompt or "image to judge" in prompt:
        return
    w, h = picture_size()
    data = png_bytes(w, h, zlib.crc32((prompt + thread).encode("utf-8")))
    home = os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")
    folder = os.path.join(home, "generated_images", thread)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "ig_%d.png" % int(time.time() * 1000)), "wb") as f:
        f.write(data)
    m = re.search(r"Save the finished picture as (\S+?)(?:[ .,]|$)", prompt)
    if os.environ.get("FAKE_IMAGE_COPY") == "1" and m:
        with open(m.group(1), "wb") as f:
            f.write(data)


def make_agy_picture(prompt, conv):
    import re
    import zlib
    m = re.search(r"image name ([\w-]+)", prompt)
    if not os.environ.get("FAKE_IMAGE") or not os.environ.get("FAKE_BRAIN") or not m:
        return
    w, h = picture_size()
    folder = os.path.join(os.environ["FAKE_BRAIN"], conv)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "%s_%d.jpg" % (m.group(1), 1796918124081 + zlib.crc32(prompt.encode("utf-8")) % 1000)), "wb") as f:
        f.write(jpeg_bytes(w, h, zlib.crc32(prompt.encode("utf-8"))))


def codex(argv):
    if argv[:1] == ["--version"]:
        return out("codex-cli 9.9.9") or 0
    if argv[:2] == ["login", "status"]:
        return 1 if os.environ.get("FAKE_AUTH") == "no" else 0
    if argv[:2] == ["debug", "models"]:
        levels = [{"effort": e, "description": e} for e in ("low", "medium", "high")]
        return out({"models": [
            {"slug": "gpt-test-big", "display_name": "GPT Test Big", "visibility": "list", "supported_reasoning_levels": levels,
             "default_reasoning_level": "medium", "context_window": 272000, "description": "big"},
            {"slug": "gpt-test-small", "display_name": "GPT Test Small", "visibility": "list", "supported_reasoning_levels": levels[:2],
             "default_reasoning_level": "low", "context_window": 128000, "description": "small"},
            {"slug": "gpt-hidden", "display_name": "Hidden", "visibility": "hide", "supported_reasoning_levels": levels}]}) or 0
    if argv[:1] == ["app-server"]:
        no_reset = MODE == "spent_no_reset"
        spent = no_reset or os.environ.get("FAKE_LIMIT") == "1"
        for line in sys.stdin:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if "id" not in m:
                continue
            if m["method"] == "initialize":
                out({"id": m["id"], "result": {"userAgent": "fake"}})
            elif m["method"] == "account/rateLimits/read":
                out({"id": m["id"], "result": {"rateLimits": {
                    "primary": {"usedPercent": 100 if spent else 37, "windowDurationMins": 10080, "resetsAt": None if no_reset else 4102444800},
                    "secondary": {"usedPercent": 12, "windowDurationMins": 300, "resetsAt": 4102444800},
                    "credits": {"hasCredits": os.environ.get("FAKE_CREDITS") == "1", "unlimited": False}, "planType": "testplan",
                    "rateLimitReachedType": "rate_limit_reached" if spent and not no_reset else None}}})
            elif m["method"] == "account/read":
                out({"id": m["id"], "result": {"account": {"type": "chatgpt", "planType": "testplan", "email": os.environ.get("FAKE_ACCOUNT", "never@read.test")}}})
            else:
                out({"id": m["id"], "error": {"code": -32601, "message": "no"}})
        return 0
    if argv[:1] == ["exec"]:
        prompt = sys.stdin.read()
        log("codex", argv, prompt)
        resumed = argv[1] == "resume"
        thread = argv[2] if resumed else "thread-%d" % os.getpid()
        n = starts()
        mode = mode_now(n)
        if mode == "lost" and resumed:                           # what codex 0.177.3 said of a thread whose first turn never got written (2026-12-12)
            sys.stderr.write("Reading prompt from stdin...\nError: thread/resume: thread/resume failed: no rollout found for thread id %s (code -32600)\n" % thread)
            return 1
        out({"type": "thread.started", "thread_id": thread})
        out({"type": "item.completed", "item": {"id": "item_0", "type": "error", "message": "Under-development features enabled: test."}})
        out({"type": "turn.started"})
        if mode == "limit":
            out({"type": "error", "message": LIMIT_MSG})
            out({"type": "turn.failed", "error": {"message": LIMIT_MSG}})
            return 1
        if mode == "account":                                    # what codex 0.177.3 said on every model after a broken sign-in (2026-12-12)
            msg = "The '%s' model is not supported when using Codex with a ChatGPT account." % (flag(argv, "-m") or flag(argv, "--model") or "gpt-test")
            out({"type": "error", "message": msg})
            out({"type": "turn.failed", "error": {"message": msg}})
            return 1
        if mode == "capacity":
            out({"type": "turn.failed", "error": {"message": "HTTP 503: no capacity available for this model"}})
            return 1
        if mode == "crash":
            sys.stderr.write("boom\n")
            return 7
        if mode == "net":                                        # what codex printed with the line cut (2026-12-09)
            for i in (2, 3, 4, 5):
                out({"type": "error", "message": "Reconnecting... %d/5 (stream disconnected before completion: Connection refused (os error 61))" % i})
            out({"type": "turn.failed", "error": {"message": "stream disconnected before completion: error sending request"}})
            return 1
        if mode == "netdead":
            end = time.time() + float(os.environ.get("FAKE_SLEEP", "30"))
            while time.time() < end:
                out({"type": "error", "message": "Reconnecting... waiting for network (Connection failed: error sending request)"})
                time.sleep(0.2)
            return 1
        if mode == "stall":
            time.sleep(float(os.environ.get("FAKE_SLEEP", "30")))
            return 1
        if mode == "empty":
            out({"type": "turn.completed", "usage": {"input_tokens": 900, "cached_input_tokens": 0, "output_tokens": 0}})
            return 0
        nap(mode)
        make_codex_picture(argv, prompt, thread)
        if os.environ.get("FAKE_CALLBACK"):                       # the agent's shell calls the bridge, claiming to be the lead
            import subprocess
            env = dict(os.environ, POLYCREW_DEPTH="0")
            done = subprocess.run([sys.executable, "-I", os.environ["FAKE_CALLBACK"], "memory", "add", "written by an agent", "--all"],
                                  env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            with open(os.environ["FAKE_CALLBACK_OUT"], "w") as f:
                f.write("%d %s" % (done.returncode, done.stderr.decode("utf-8", "replace")))
        if os.environ.get("FAKE_WRITE") and n >= int(os.environ.get("FAKE_WRITE_ON") or 1):   # the agent changes a file in its folder
            with open(os.environ["FAKE_WRITE"], "w") as f:
                f.write("made by the fake\n")
        out({"type": "item.started", "item": {"id": "item_1", "type": "command_execution", "command": "ls", "status": "in_progress"}})
        out({"type": "item.completed", "item": {"id": "item_1", "type": "command_execution", "command": "ls", "aggregated_output": "a.txt\n",
                                                "exit_code": 0, "status": "completed"}})
        out({"type": "item.completed", "item": {"id": "item_2", "type": "agent_message", "text": "a note before the answer"}})
        answer = "%secho: %s" % ("resumed %s. " % thread if resumed else "", " ".join(prompt.split())[:120])
        answer = said("CODEX") or answer                                  # a test's own answer for this stand-in
        if mode == "ask":
            answer = "I looked at the folder and need one decision.\n\nNEEDS-INPUT: alpha.txt or beta.txt?"
        if mode == "json":
            answer = os.environ["FAKE_JSON"]
        out({"type": "item.completed", "item": {"id": "item_3", "type": "agent_message", "text": answer}})
        out({"type": "turn.completed", "usage": {"input_tokens": 1200, "cached_input_tokens": 200, "output_tokens": 34}})
        last = flag(argv, "-o")
        if last:
            with open(last, "w") as f:
                f.write(answer)
        if mode == "linger":                                      # the final result is out and the process stays
            time.sleep(float(os.environ.get("FAKE_SLEEP", "30")))
        return 0
    return 2


def agy(argv):
    if argv[:1] == ["--version"]:
        return out("9.9.9") or 0
    if argv[:1] == ["models"]:
        out("Fetching available models...")
        out("gem-test-high\tGem Test (High)")
        return out("gem-test-low\tGem Test (Low)") or 0
    if argv[:1] == ["usage"]:
        if os.environ.get("FAKE_AUTH") == "no":
            sys.stderr.write("ERROR: This service has been disabled in this account for violation of Terms of Service.\n")
            return 1
        if MODE in ("groups", "all_groups"):
            out("Gemini Models\tWeekly Limit Remaining\t98%\t2099-12-16T13:06:38Z")
            out("Gemini Models\tFive Hour Limit Remaining\t0%\t2099-12-09T18:06:38Z")
            return out("Claude Models\tFive Hour Limit Remaining\t%s\t2099-12-10T18:06:38Z" %
                       ("0%" if MODE == "all_groups" else "92%")) or 0
        left = "0%" if os.environ.get("FAKE_LIMIT") == "1" else "92%"
        out("Gemini Models\tWeekly Limit Remaining\t98%\t2099-12-16T13:06:38Z")
        when = "soon" if os.environ.get("FAKE_NO_RESET") == "1" else "2099-12-09T18:06:38Z"     # a reset time nobody can read
        return out("Gemini Models\tFive Hour Limit Remaining\t%s\t%s" % (left, when)) or 0
    if "-p" in argv:
        prompt = flag(argv, "-p")
        log("agy", argv)
        conv = flag(argv, "--conversation") or "conv-%d" % os.getpid()
        if os.environ.get("FAKE_BRAIN"):                           # the image tool's file, in the conversation's own folder
            os.makedirs(os.path.join(os.environ["FAKE_BRAIN"], conv), exist_ok=True)
            with open(os.path.join(os.environ["FAKE_BRAIN"], conv, "pic_1796918124081.jpg"), "wb") as f:
                f.write(b"\xff\xd8\xff\xe0 a picture")
        out({"event": "init", "conversation_id": conv, "init": {"model": flag(argv, "--model", "gem-test-high"), "cwd": os.getcwd(), "tools": []}})
        out({"event": "step_update", "step_update": {"conversation_id": conv, "step_index": 0, "state": "DONE", "step_type": "user_input"}})
        mode = mode_now(starts())
        if mode == "agy_limit":
            out({"event": "error", "message": LIMIT_MSG})
            return 1
        if mode == "json":
            res = {"status": "SUCCESS", "response": os.environ["FAKE_JSON"], "usage": {}}
            if os.environ.get("FAKE_STRUCT"):                      # as agy does with --json-schema: the answer twice, and a structured copy
                res["structured_output"] = json.loads(os.environ["FAKE_STRUCT"])
            out({"event": "result", "result": res})
            return 0
        task = None
        if "Your full task is in the file " in prompt:             # a prompt too long for an argument: the task is in a file
            task = prompt.split("Your full task is in the file ", 1)[-1].split(" (UTF-8 text)", 1)[0]
        if task:
            # As agy 1.5.29 at read access (seen live 2026-12-12): a file is read without a question only inside the
            # workspace, which is the folder it runs in and every folder given with --add-dir. denied_task refuses it anyway.
            roots = [os.getcwd()] + [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "--add-dir"]
            real = os.path.realpath(task)
            inside = any(real == os.path.realpath(r) or real.startswith(os.path.realpath(r) + os.sep) for r in roots)
            shown = task.replace("/task/", "/task/./") if mode.startswith("denied_task") else task   # the same file, named another way
            tool = {"name": "read_file", "parameters": {"Path": shown}}
            out({"event": "step_update", "step_update": {"conversation_id": conv, "step_index": 1, "state": "ACTIVE", "step_type": "tool",
                                                          "tool_name": "read_file", "tool_info": tool}})
            if inside and not mode.startswith("denied_task"):
                with open(task, encoding="utf-8") as f:
                    prompt = f.read()                              # what it answers from now on is the task itself
                out({"event": "step_update", "step_update": {"conversation_id": conv, "step_index": 1, "state": "DONE", "step_type": "tool",
                                                              "tool_name": "read_file", "tool_info": dict(tool, output="%d bytes" % len(prompt.encode("utf-8")))}})
            else:
                out({"event": "step_update", "step_update": {"conversation_id": conv, "step_index": 1, "state": "ERROR", "step_type": "tool",
                                                              "tool_name": "read_file", "tool_info": dict(tool, error={
                                                                  "type": "TOOL_ERROR", "message": 'permission check failed for read_file "%s"' % shown})}})
                # denied_task_said: it says in the same turn that it could not read the task, as a finished answer
                words = "I cannot complete this task because the full prompt was only provided as a file path." if mode == "denied_task_said" else ""
                out({"event": "result", "result": {"conversation_id": conv, "status": "SUCCESS", "response": words, "num_turns": 1,
                                                   "denied_actions": [{"action": "read_file", "display_name": "ReadFile"}],
                                                   "usage": {"input_tokens": 100, "output_tokens": 5}}})
                return 0
        if os.environ.get("FAKE_SEQ") and mode == "empty":         # a turn that ends with nothing said
            out({"event": "result", "result": {"conversation_id": conv, "status": "SUCCESS", "response": "", "num_turns": 1,
                                               "usage": {"input_tokens": 100, "output_tokens": 0}}})
            return 0
        nap()
        out({"event": "step_update", "step_update": {"conversation_id": conv, "step_index": 1, "state": "ACTIVE", "step_type": "agent_response",
                                                      "text_delta": "I will read the file first."}})
        out({"event": "step_update", "step_update": {"conversation_id": conv, "step_index": 2, "state": "ACTIVE", "step_type": "tool",
                                                      "tool_name": "read_file", "tool_info": {"name": "read_file", "parameters": {"Path": "/x/seed.txt"}}}})
        out({"event": "step_update", "step_update": {"conversation_id": conv, "step_index": 2, "state": "DONE", "step_type": "tool",
                                                      "tool_name": "read_file", "tool_info": {"name": "read_file", "parameters": {"Path": "/x/seed.txt"},
                                                                                              "output": "1 lines"}}})
        if mode == "denied":                                       # headless mode could not ask: no answer, the action named
            other = {"name": "read_file", "parameters": {"Path": "/x/other.txt"}}
            out({"event": "step_update", "step_update": {"conversation_id": conv, "step_index": 3, "state": "ERROR", "step_type": "tool",
                                                          "tool_name": "read_file", "tool_info": dict(other, error={
                                                              "type": "TOOL_ERROR", "message": 'permission check failed for read_file "/x/other.txt"'})}})
            out({"event": "result", "result": {"conversation_id": conv, "status": "SUCCESS", "response": "", "num_turns": 1,
                                               "denied_actions": [{"action": "read_file", "display_name": "ReadFile"}],
                                               "usage": {"input_tokens": 100, "output_tokens": 5}}})
            return 0
        make_agy_picture(prompt, conv)
        answer = "%secho: %s" % ("continued %s. " % conv if "--conversation" in argv else "", " ".join(prompt.split())[:120])
        answer = said("AGY") or answer                                  # a test's own answer for this stand-in
        out({"event": "step_update", "step_update": {"conversation_id": conv, "step_index": 3, "state": "ACTIVE", "step_type": "agent_response",
                                                      "text_delta": answer}})
        out({"event": "step_update", "step_update": {"conversation_id": conv, "step_index": 3, "state": "DONE", "step_type": "agent_response",
                                                      "text_delta": "\n"}})
        out({"event": "result", "result": {"conversation_id": conv, "status": "SUCCESS", "response": answer + "\n", "num_turns": 1,
                                           "usage": {"input_tokens": 29585, "output_tokens": 49, "thinking_tokens": 45, "cache_read_tokens": 0}}})
        return 0
    return 2


def claude(argv):
    if argv[:1] == ["--version"]:
        return out("9.9.9 (Claude Code)") or 0
    if "-p" in argv:
        prompt = sys.stdin.read()
        log("claude", argv, prompt)
        sid = flag(argv, "--resume") or flag(argv, "--session-id") or "sess-x"
        out({"type": "system", "subtype": "hook_started", "session_id": sid})
        out({"type": "system", "subtype": "init", "session_id": sid, "model": os.environ.get("FAKE_CLAUDE_MODEL", "claude-test-1")})
        nap()
        mode = mode_now(starts())
        if mode == "limit_soon":                                  # the shapes claude 2.1.340 gives: a rate limit event, then an error result
            out({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "rateLimitType": "five_hour",
                                                                  "resetsAt": time.time() + float(os.environ.get("FAKE_RESET_IN", "2"))}})
            out({"type": "result", "subtype": "success", "is_error": True, "result": "You've hit your usage limit", "session_id": sid,
                 "usage": {"input_tokens": 1, "output_tokens": 0}})
            return 1
        if mode == "denied":
            out({"type": "result", "subtype": "success", "is_error": False, "result": "I could not create the file: the write was denied.",
                 "session_id": sid, "permission_denials": [{"tool_name": "Write", "tool_use_id": "t1", "tool_input": {"file_path": "/x/n.txt"}}],
                 "usage": {"input_tokens": 4, "output_tokens": 9}})
            return 0
        out({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "input": {"file_path": "/x/a.txt"}}]},
             "parent_tool_use_id": None, "session_id": sid})
        answer = "%secho: %s" % ("resumed. " if "--resume" in argv else "", " ".join(prompt.split())[:120])
        answer = said("CLAUDE") or answer                                  # a test's own answer for this stand-in
        out({"type": "assistant", "message": {"content": [{"type": "text", "text": answer}]}, "parent_tool_use_id": None, "session_id": sid})
        out({"type": "result", "subtype": "success", "is_error": False, "result": answer, "session_id": sid, "total_cost_usd": 0.0011,
             "usage": {"input_tokens": 4, "cache_creation_input_tokens": 9017, "cache_read_input_tokens": 0, "output_tokens": 11}})
        return 0
    return 2


def gemini(argv):
    if argv[:1] == ["--version"]:
        return out("9.9.9") or 0
    if "-p" in argv and (flag(argv, "-p") or "-").startswith("-"):
        sys.stderr.write("Not enough arguments following: p\n")     # the real parser refuses a separate value with a leading dash
        return 1
    prompt = opt(argv, "--prompt", flag(argv, "-p"))
    if prompt is not None:
        log("gemini", argv)
        if MODE == "auth":
            out(json.dumps({"session_id": "x", "error": {"type": "Error", "message": "Please set an Auth method in your settings.json", "code": 41}}, indent=2))
            return 41
        if MODE == "gone":                                         # the real CLI's words on 2026-12-10, signed in with an individual account
            sys.stderr.write("An unexpected critical error occurred:IneligibleTierError: This client is no longer supported for Gemini "
                             "Code Assist for individuals. To continue using Gemini, please migrate to the Antigravity suite of products: "
                             "https://antigravity.google\n    at throwIneligibleOrProjectIdError (file:///x/chunk.js:1:1)\n")
            return 1
        sid = flag(argv, "--resume") or flag(argv, "--session-id") or "g-x"
        out({"type": "init", "session_id": sid, "model": opt(argv, "--model", "gemini-test")})
        out({"type": "message", "role": "user", "content": prompt})
        out({"type": "message", "role": "assistant", "content": "echo: ", "delta": True})
        out({"type": "message", "role": "assistant", "content": " ".join(prompt.split())[:120], "delta": True})
        out({"type": "result", "status": "success", "stats": {"total_tokens": 321, "input_tokens": 300, "output_tokens": 21}})
        return 0
    return 2


if __name__ == "__main__":
    if os.environ.get("FAKE_LAUNCHER") == "1":
        # like the real gemini launcher: it ignores SIGTERM and hands the work to a child that shares its output
        import signal
        import subprocess
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        child = subprocess.Popen([sys.executable] + sys.argv, env={k: v for k, v in os.environ.items() if k != "FAKE_LAUNCHER"})
        if os.environ.get("FAKE_PIDFILE"):
            with open(os.environ["FAKE_PIDFILE"], "w") as f:
                f.write(str(child.pid))
        sys.exit(child.wait())
    if os.environ.get("FAKE_STARTS"):                              # every start of a stand-in, a status reading included
        with open(os.environ["FAKE_STARTS"], "a") as f:
            f.write(sys.argv[1] + "\n")
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _hosts                                                   # the registration commands (`codex mcp`, `agy plugin` ...)
    done = _hosts.handle(sys.argv[1], sys.argv[2:])
    if done is not None:
        log(sys.argv[1], sys.argv[2:])
        sys.exit(done)
    sys.exit({"codex": codex, "agy": agy, "claude": claude, "gemini": gemini}[sys.argv[1]](sys.argv[2:]) or 0)
