"""End-to-end tests of polycrew-bridge against stand-in CLIs (tests/fakes): every test runs the real command line in its
own empty bridge home, so nothing here touches a real CLI, its limits or any run records.
Run: python3 -m unittest discover -s tests -v"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FAKES = ROOT / "tests" / "fakes"
sys.path.insert(0, str(ROOT))


class BridgeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="polycrew-test-"))
        self.home = self.tmp / "home"
        self.work = self.tmp / "work"
        self.work.mkdir()
        (self.tmp / "userhome").mkdir()
        self.log = self.tmp / "fake.log"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("POLYCREW", "FAKE_", "GEMINI_", "GOOGLE_"))}
        self.env.update({"POLYCREW_HOME": str(self.home), "HOME": str(self.tmp / "userhome"), "FAKE_LOG": str(self.log),
                         "PYTHONPATH": str(ROOT), "CLAUDE_CODE_SESSION_ID": "parent-session", "CLAUDECODE": "1"})
        for t in ("codex", "agy", "claude", "gemini"):
            self.env["POLYCREW_%s_BIN" % t.upper()] = str(FAKES / t)
        self.config()

    def tearDown(self):
        deadline = time.time() + 10                                # let detached workers of this test finish writing
        while time.time() < deadline and self._busy():
            time.sleep(0.2)
        shutil.rmtree(str(self.tmp), ignore_errors=True)

    def _busy(self):
        for p in (self.home / "runs").glob("r-*/run.json") if (self.home / "runs").is_dir() else []:
            try:
                if json.loads(p.read_text()).get("state") in ("queued", "running"):
                    return True
            except (OSError, ValueError):
                pass
        return False

    def polycrew(self, *args, **kw):
        env = dict(self.env, **(kw.get("env") or {}))
        p = subprocess.run([sys.executable, "-m", "polycrew_bridge"] + [str(a) for a in args], cwd=str(kw.get("cwd") or self.work), env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, input=(kw.get("stdin") or "").encode() if "stdin" in kw else None,
                           stdin=None if "stdin" in kw else subprocess.DEVNULL, timeout=kw.get("timeout", 60))
        return p.returncode, p.stdout.decode(), p.stderr.decode()

    def until(self, run_id, state, seconds=90):
        """Wait for a run to reach a state: a busy machine changes how long that takes, never whether it happens."""
        end = time.time() + seconds
        cur = None
        while time.time() < end:
            cur = self.js("result", run_id)[1]
            if cur["state"] == state:
                return cur
            if cur["state"] in ("done", "failed", "cancelled", "timeout", "refused") and state not in (cur["state"],):
                break
            time.sleep(0.2)
        self.fail("run %s is %s, not %s" % (run_id, (cur or {}).get("state"), state))

    def js(self, *args, **kw):
        code, out, err = self.polycrew(*(list(args) + ["--json"]), **kw)
        try:
            return code, json.loads(out)
        except ValueError:
            self.fail("no JSON from %s: out=%r err=%r" % (args, out, err))

    def calls(self, cli=None):
        if not self.log.exists():
            return []
        rows = [json.loads(line) for line in self.log.read_text().splitlines() if line.strip()]
        return [r for r in rows if cli is None or r["cli"] == cli]

    # No machine load rule, and the deny list is filled in here (it is empty by default) so that the suite exercises the mechanism.
    BASE = {"busy_load": 0, "busy_memory": False, "nice": 0, "targets": {"claude": {"deny_models": ["fable", "mythos"]}}}

    def config(self, **values):
        def merge(base, over):
            out = dict(base)
            for k, v in over.items():
                out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
            return out
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "config.json").write_text(json.dumps(merge(self.BASE, values)))


class TestRegistry(BridgeCase):
    def test_status_reads_every_target(self):
        code, v = self.js("status", "--refresh")
        self.assertEqual(code, 0)
        t = v["targets"]
        self.assertEqual(t["codex"]["state"], "ready")
        self.assertEqual(t["codex"]["limits"]["plan"], "testplan")
        self.assertEqual([w["name"] for w in t["codex"]["limits"]["windows"]], ["week", "5h"])
        self.assertEqual(t["codex"]["limits"]["windows"][0]["left"], 63)
        ids = [m["id"] for m in t["codex"]["models"]["items"]]
        self.assertEqual(ids, ["gpt-test-big", "gpt-test-small", "gpt-hidden"])
        self.assertEqual(t["codex"]["models"]["items"][1]["efforts"], ["low", "medium"])
        self.assertEqual(t["agy"]["state"], "ready")
        self.assertEqual(t["agy"]["limits"]["windows"][1]["left"], 92.0)
        self.assertEqual([m["id"] for m in t["agy"]["models"]["items"]], ["gem-test-high", "gem-test-low"])
        self.assertEqual(t["gemini"]["state"], "signed-out")
        self.assertEqual(t["claude"]["state"], "ready")
        self.assertEqual(t["claude"]["defaults"]["model"], "sonnet")
        self.assertNotIn("never@read.test", json.dumps(v))        # the account's e-mail is never kept

    def test_spent_limit_blocks_a_run_and_names_the_reset(self):
        code, v = self.js("status", "--refresh", env={"FAKE_LIMIT": "1"})
        self.assertEqual(v["targets"]["codex"]["state"], "limited")
        self.assertEqual(v["targets"]["agy"]["state"], "limited")
        code, out, err = self.polycrew("run", "codex", "hi", "--wait", "20")
        self.assertEqual(code, 1)
        self.assertIn("usage limit until 2100-01-01", err)
        self.assertEqual(self.calls("codex"), [])                 # the CLI was not even started
        code, got = self.js("pick")
        self.assertEqual(got["target"], "claude")
        self.assertTrue(any(p.startswith("codex: limited") for p in got["passed_over"]))

    def test_compact_lines_and_missing_binary(self):
        code, out, err = self.polycrew("status", "--refresh", "--compact", env={"POLYCREW_CLAUDE_BIN": "/nonexistent/claude"})
        self.assertEqual(code, 0)
        self.assertIn("codex codex-cli 9.9.9: ready, week 63% left, 5h 88% left | models: gpt-test-big, gpt-test-small", out)
        self.assertIn("gemini 9.9.9: SIGNED OUT", out)
        self.assertIn("not available: claude", out)
        code, out, err = self.polycrew("run", "claude", "hi", env={"POLYCREW_CLAUDE_BIN": "/nonexistent/claude"})
        self.assertEqual(code, 1)
        self.assertIn("not installed", err)

    def test_models_text(self):
        code, out, err = self.polycrew("models", "codex")
        self.assertIn("gpt-test-big", out)
        self.assertIn("effort: low, medium, high (default medium)", out)
        self.assertNotIn("gpt-hidden", out)
        code, out, err = self.polycrew("models", "codex", "--all")
        self.assertIn("gpt-hidden", out)


class TestRuns(BridgeCase):
    def test_codex_run_and_follow_up_keep_the_native_session(self):
        code, out, err = self.polycrew("run", "codex", "first task", "-m", "gpt-test-big", "-e", "high", "--access", "read", "-C", self.work,
                                  "-n", "job", "--wait", "30")
        self.assertEqual(code, 0, err)
        head = out.splitlines()[0]
        self.assertIn("state done | codex | gpt-test-big | effort high", head)
        self.assertIn("1 tool calls", head)
        self.assertIn("echo: first task", out)
        self.assertNotIn("a note before the answer", out)          # only the last agent message is the answer
        call = self.calls("codex")[0]
        self.assertEqual(call["argv"][:3], ["exec", "--json", "--skip-git-repo-check"])
        self.assertEqual(call["argv"][call["argv"].index("-s") + 1], "read-only")
        self.assertEqual(os.path.realpath(call["argv"][call["argv"].index("-C") + 1]), os.path.realpath(str(self.work)))
        self.assertIn('model_reasoning_effort="high"', call["argv"])
        self.assertIn('approval_policy="never"', call["argv"])      # the sandbox guards a headless run, nobody answers a prompt
        self.assertIn("first task", call["stdin"])
        self.assertIn("final report", call["stdin"])                # the report line is added by default
        self.assertEqual(call["env"]["POLYCREW_DEPTH"], "1")
        self.assertIsNone(call["env"]["CLAUDE_CODE_SESSION_ID"])   # the child must not think it is the parent session
        self.assertIsNone(call["env"]["CLAUDECODE"])
        thread = "thread-"
        code, out, err = self.polycrew("send", "job", "second task", "--raw", "--wait", "30")
        self.assertEqual(code, 0, err)
        self.assertIn("resumed thread-", out)
        call2 = self.calls("codex")[1]
        self.assertEqual(call2["argv"][:2], ["exec", "resume"])
        self.assertTrue(call2["argv"][2].startswith(thread))
        self.assertIn('sandbox_mode="read-only"', call2["argv"])   # the session's access carries over
        self.assertEqual(call2["argv"][call2["argv"].index("-m") + 1], "gpt-test-big")
        self.assertEqual(call2["stdin"], "second task")             # --raw: no report line
        self.assertEqual(os.path.realpath(call2["cwd"]), os.path.realpath(str(self.work)))
        code, sessions = self.js("sessions")
        self.assertEqual(len(sessions), 1)
        self.assertEqual(len(sessions[0]["turns"]), 2)
        code, by_name = self.js("result", sessions[0]["name"])      # a session's name or id stands for its newest turn
        self.assertEqual(by_name["id"], sessions[0]["turns"][-1])
        code, out, err = self.polycrew("log", sessions[0]["id"])
        self.assertEqual(code, 0)
        code, out, err = self.polycrew("result", "../../etc/x")          # an id is never a path
        self.assertEqual(code, 2)
        self.assertEqual(sessions[0]["last_state"], "done")

    def test_run_that_hits_a_limit_is_limited_and_remembered(self):
        code, got = self.js("run", "codex", "x", "--wait", "30", env={"FAKE_MODE": "limit"})
        self.assertEqual(code, 1)
        self.assertEqual(got["state"], "limited")
        self.assertIn("usage limit", got["error"])
        self.assertEqual(time.strftime("%Y-%m-%d %H:%M", time.localtime(got["limit_until"])), "2099-12-10 18:40")
        self.assertEqual(got["text"], "")
        code, out, err = self.polycrew("run", "codex", "again", "--wait", "5")
        self.assertEqual(code, 1)
        self.assertIn("usage limit until 2099-12-10 18:40", err)
        self.assertEqual(len(self.calls("codex")), 1)              # the second run never reached the CLI
        code, v = self.js("status", "codex")
        self.assertEqual(v["targets"]["codex"]["state"], "limited")

    def test_a_run_limit_belongs_to_the_account_that_hit_it(self):
        self.js("status", "codex", "--refresh")                     # the account is known before the run
        code, got = self.js("run", "codex", "x", "--wait", "30", env={"FAKE_MODE": "limit"})
        self.assertEqual(got["state"], "limited")
        code, v = self.js("status", "codex", "--refresh")
        self.assertEqual(v["targets"]["codex"]["state"], "limited")  # same account: the run's word holds over the reading
        code, v = self.js("status", "codex", "--refresh", env={"FAKE_ACCOUNT": "second@read.test"})
        self.assertEqual(v["targets"]["codex"]["state"], "ready")    # the user signed in to another account
        self.assertNotIn("read.test", json.dumps(v))
        code, got = self.js("run", "codex", "x", "--wait", "30", env={"FAKE_ACCOUNT": "second@read.test"})
        self.assertEqual(got["state"], "done")

    def test_paid_credits_never_open_a_spent_plan(self):
        code, v = self.js("status", "codex", "--refresh", env={"FAKE_LIMIT": "1", "FAKE_CREDITS": "1"})
        self.assertEqual(v["targets"]["codex"]["state"], "limited")
        self.assertIn("paid credits", v["targets"]["codex"]["limits"]["note"])
        code, out, err = self.polycrew("run", "codex", "hi", "--wait", "20", env={"FAKE_LIMIT": "1", "FAKE_CREDITS": "1"})
        self.assertEqual(code, 1)
        self.assertEqual(self.calls("codex"), [])

    def test_crash_is_failed_with_the_reason(self):
        code, got = self.js("run", "codex", "x", "--wait", "30", env={"FAKE_MODE": "crash"})
        self.assertEqual(code, 1)
        self.assertEqual(got["state"], "failed")
        self.assertEqual(got["exit_code"], 7)

    def test_agy_takes_the_final_answer_and_resumes(self):
        code, got = self.js("run", "agy", "do it", "-m", "gem-test-low", "--raw", "--wait", "30")
        self.assertEqual(code, 0)
        self.assertEqual(got["text"].strip(), "echo: do it")       # not the note written before the tool call
        self.assertEqual(got["tools"], 1)
        self.assertEqual(got["usage"]["input"], 29585)
        argv = self.calls("agy")[0]["argv"]
        self.assertEqual(argv[argv.index("--mode") + 1], "accept-edits")           # write access: file edits, the shell shut
        self.assertNotIn("--settings", argv)
        self.assertNotIn("--dangerously-skip-permissions", argv)
        code, got2 = self.js("send", got["session"], "more", "--access", "read", "--wait", "30")
        argv2 = self.calls("agy")[1]["argv"]
        self.assertEqual(argv2[argv2.index("--conversation") + 1], got["native_session"])
        self.assertEqual(argv2[argv2.index("--mode") + 1], "plan")
        self.assertIn("continued conv-", got2["text"])

    def test_claude_gets_sonnet_by_default_and_refuses_fable(self):
        code, got = self.js("run", "claude", "review this", "--access", "read", "--wait", "30")
        self.assertEqual(code, 0)
        call = self.calls("claude")[0]
        argv = call["argv"]
        self.assertEqual(argv[argv.index("--model") + 1], "sonnet")
        self.assertEqual(argv[argv.index("--effort") + 1], "high")
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "manual")
        self.assertEqual(got["native_session"], argv[argv.index("--session-id") + 1])
        self.assertIn("review this", call["stdin"])
        self.assertEqual(got["cost_usd"], 0.0011)
        code, got2 = self.js("send", got["session"], "next", "--wait", "30")
        argv2 = self.calls("claude")[1]["argv"]
        self.assertEqual(argv2[argv2.index("--resume") + 1], got["native_session"])
        for model in ("fable", "claude-fable-5-2", "Claude-Mythos-5"):
            code, out, err = self.polycrew("run", "claude", "x", "-m", model)
            self.assertEqual(code, 1)
            self.assertIn("denied for claude", err)
        self.assertEqual(len(self.calls("claude")), 2)

    def test_gemini_signed_out_and_forced(self):
        self.polycrew("status", "--refresh")
        code, out, err = self.polycrew("run", "gemini", "x")
        self.assertEqual(code, 1)
        self.assertIn("signed out", err)
        code, got = self.js("run", "gemini", "x", "--force", "--wait", "30", env={"FAKE_MODE": "auth"})
        self.assertEqual(got["state"], "auth")
        self.assertIn("Auth method", got["error"])
        code, got = self.js("run", "gemini", "hello there", "--force", "--raw", "--wait", "30")
        self.assertEqual(got["state"], "done")
        self.assertEqual(got["text"].strip(), "echo: hello there")
        code, out, err = self.polycrew("run", "gemini", "x", "-e", "high", "--force")
        self.assertIn("no effort setting", err)

    def test_a_cli_the_bridge_no_longer_has_is_refused_and_its_old_settings_are_passed_over(self):
        gone = "her" + "mes"                                       # a target an earlier release had and this one does not
        self.config(allow_full_access=True, targets={gone: {"default_access": "full"}, "codex": {"default_access": "full"}})
        for words in (("status", gone), ("models", gone), ("run", gone, "ping", "--access", "full")):
            code, out, err = self.polycrew(*words)
            self.assertEqual(code, 2, words)
            self.assertIn("unknown target", err)
        self.assertEqual(self.calls(gone), [])
        code, got = self.js("status", "--refresh")
        self.assertEqual(sorted(got["targets"]), ["agy", "claude", "codex", "gemini"])
        self.assertEqual(self.js("trust")[1]["full_by_default"], ["codex"])          # the old setting names nobody
        self.assertNotIn(gone, self.polycrew("status", "--compact")[1].lower())
        reg = self.home / "registry.json"                          # an old reading of it is dropped at the next reading
        data = json.loads(reg.read_text())
        data["targets"][gone] = {"state": "ready", "probe": {"at": 1}}
        data["version"] = "0.9.1"
        reg.write_text(json.dumps(data))
        self.polycrew("status", "--refresh", "--quiet")
        self.assertNotIn(gone, json.loads(reg.read_text())["targets"])
        self.assertNotEqual(self.js("pick")[1]["target"], gone)

    def test_a_model_the_cli_reports_is_checked_too(self):
        env = {"FAKE_CLAUDE_MODEL": "claude-fable-9-9"}            # an alias whose model only the CLI knows
        code, got = self.js("run", "claude", "x", "-m", "best", "--wait", "30", env=env)
        self.assertEqual(code, 1)
        self.assertEqual(got["state"], "refused")
        self.assertIn("denies", got["error"])
        self.assertEqual(got["text"], "")
        self.config(targets={"claude": {"default_model": None}})   # no model named and no default: nothing to check
        code, out, err = self.polycrew("run", "claude", "x")
        self.assertEqual(code, 1)

    def test_gemini_task_that_starts_with_a_dash(self):
        code, got = self.js("run", "gemini", "- fix the list", "-m", "flash", "--force", "--raw", "--wait", "30")
        self.assertEqual(got["state"], "done")
        self.assertEqual(got["text"].strip(), "echo: - fix the list")
        self.assertIn("--model=flash", self.calls("gemini")[0]["argv"])

    def test_time_limit_ends_a_launcher_and_its_child(self):
        pidfile = self.tmp / "child.pid"
        env = {"FAKE_MODE": "slow", "FAKE_SLEEP": "60", "FAKE_LAUNCHER": "1", "FAKE_PIDFILE": str(pidfile)}
        # 10 s, not 2: on a loaded machine the launcher needs seconds to start its child, and the test is about that child
        code, got = self.js("run", "codex", "slow", "--timeout", "10", "--wait", "90", timeout=120, env=env)
        self.assertEqual(got["state"], "timeout")
        pid = int(pidfile.read_text())
        with self.assertRaises(OSError):                           # the child that did the work is gone as well
            os.kill(pid, 0)

    def test_policy_refusals(self):
        cases = [(["run", "codex", "x", "--access", "full"], 1, "full access"),
                 (["run", "codex", "x", "-e", "bogus"], 1, "effort 'bogus' is not one of"),
                 (["run", "nope", "x"], 2, "unknown target"),
                 (["run", "codex"], 2, "prompt is empty"),
                 (["run", "codex", "x", "-C", "/no/such/folder"], 2, "does not exist"),
                 (["run", "codex", "x", "--file", "/no/such/file"], 2, "does not exist"),
                 (["send", "s-missing", "x"], 2, "no session"),
                 (["wait", "r-missing"], 2, "no run")]
        for args, want, text in cases:
            code, out, err = self.polycrew(*args)
            self.assertEqual(code, want, (args, err))
            self.assertIn(text, err)
        self.polycrew("status", "--refresh")
        code, out, err = self.polycrew("run", "codex", "x", "-m", "gpt-test-small", "-e", "high")
        self.assertIn("effort 'high' is not one of low, medium for codex model gpt-test-small", err)
        code, out, err = self.polycrew("run", "codex", "x", env={"POLYCREW_DEPTH": "1"})
        self.assertEqual(code, 1)
        self.assertIn("already inside a bridge run", err)
        self.assertEqual(self.calls(), [])

    def test_full_access_only_when_the_user_turned_it_on(self):
        code, out, err = self.polycrew("config", "set", "allow_full_access", "true")
        self.assertEqual(code, 1)                                  # not from a shell without a terminal: an agent's shell
        self.assertIn("user", err)
        code, out, err = self.polycrew("run", "codex", "x", "--access", "full")
        self.assertEqual(code, 1)
        self.assertNotIn("config set", err)                        # the refusal does not hand over the command
        self.config(allow_full_access=True)                        # the user's own edit
        code, got = self.js("run", "codex", "x", "--access", "full", "--wait", "30")
        self.assertEqual(got["state"], "done")
        argv = self.calls("codex")[0]["argv"]
        self.assertEqual(argv[argv.index("-s") + 1], "danger-full-access")
        code, got = self.js("run", "agy", "x", "--access", "full", "--wait", "30")
        self.assertIn("--dangerously-skip-permissions", self.calls("agy")[0]["argv"])

    def test_session_stays_on_its_cli(self):
        code, got = self.js("run", "codex", "x", "-n", "one", "--wait", "30")
        code, out, err = self.polycrew("run", "agy", "y", "--session", "one")
        self.assertEqual(code, 1)
        self.assertIn("belongs to codex", err)

    def test_context_files_and_stdin_prompt(self):
        f = self.work / "notes.md"
        f.write_text("x")
        code, got = self.js("run", "codex", "--prompt-file", "-", "--file", f, "--wait", "30", stdin="task from stdin with $HOME and `ticks`")
        self.assertEqual(code, 0)
        sent = self.calls("codex")[0]["stdin"]
        self.assertIn("task from stdin with $HOME and `ticks`", sent)
        self.assertIn("Context files (read these first):\n- %s" % os.path.abspath(str(f)), sent)

    def test_a_relay_prompt_is_read_by_code_and_risky_lines_need_a_closed_header(self):
        (self.work / "seed.txt").write_text("seed\n")
        os.utime(str(self.work / "seed.txt"), (time.time() - 3600, time.time() - 3600))   # plainly older than the run, whatever the machine's pace
        task = "model: gpt-test-big\naccess: read\nname: rel\nexpect: seed.txt\ncheck: touch made-by-check\n---\nsay hello $(touch injected) `touch injected2`\n"
        code, out, err = self.polycrew("relay", "codex", "--prompt-file", "-", "--wait", "60", stdin=task)
        self.assertEqual(code, 1, out + err)                        # seed.txt was not written by this task: the expect counted
        sess = self.js("show", "rel")[1]
        got = self.js("result", sess["turns"][-1])[1]
        self.assertEqual((got["model"], got["access"], got["check"]["what"]), ("gpt-test-big", "read", "expect"), got)
        self.assertIn("say hello $(touch injected)", str(self.calls("codex")[0]))
        self.assertFalse((self.work / "injected").exists() or (self.work / "injected2").exists())
        open_task = "access: read\ncheck: touch pwned\nexpect: nothing.txt\ndo the thing\n"       # no closing line: a pasted text
        code, out, err = self.polycrew("relay", "codex", "--prompt-file", "-", "--wait", "60", stdin=open_task)
        self.assertEqual(code, 0, out + err)
        self.assertIn("were not read as options: check:, expect:", err)
        self.assertFalse((self.work / "pwned").exists())
        self.assertIn("check: touch pwned", str(self.calls("codex")[-1]))      # it reached the agent as words
        code, got = self.js("relay", "codex", "--session", "rel", "--prompt-file", "-", "--wait", "60", stdin="and now this\n")
        self.assertEqual(got["session"], sess["id"])
        self.assertEqual(len(self.js("show", "rel")[1]["turns"]), len(sess["turns"]) + 1)   # the follow-up went to the same session
        self.assertEqual(self.polycrew("relay", "codex", "--prompt-file", "-", stdin="model: gpt-test-big\n")[0], 2)    # options and no task

    def test_a_bound_wait_that_is_stopped_stops_the_run(self):
        env = dict(self.env, FAKE_MODE="slow", FAKE_SLEEP="300")
        p = subprocess.Popen([sys.executable, "-m", "polycrew_bridge", "run", "codex", "slow", "--wait", "200", "--bound"], cwd=str(self.work), env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        cur = {}
        for _ in range(300):
            rows = self.js("runs")[1]
            cur = rows[0] if rows else {}
            if cur.get("state") == "running" and cur.get("child_pid"):
                break
            time.sleep(0.1)
        self.assertEqual(cur.get("state"), "running", cur)
        p.terminate()                                               # what stopping a relay agent does to its command
        self.assertEqual(p.wait(timeout=30), 130)
        p.stdout.close()
        p.stderr.close()
        self.assertEqual(self.until(cur["id"], "cancelled")["state"], "cancelled")
        time.sleep(0.5)
        self.assertNotEqual(subprocess.run(["/bin/ps", "-p", str(cur["child_pid"])], stdout=subprocess.DEVNULL).returncode, 0)
        code, got = self.js("run", "codex", "slow", "--wait", "1", env={"FAKE_MODE": "slow", "FAKE_SLEEP": "8"})
        self.assertEqual(code, 3)                                   # a wait that only runs out leaves the run working
        self.assertIn(got["state"], ("queued", "running"))
        self.assertEqual(self.until(got["id"], "done")["state"], "done")

    def test_cancel_stops_the_cli(self):
        code, got = self.js("run", "codex", "slow", env={"FAKE_MODE": "slow", "FAKE_SLEEP": "300"})
        self.assertEqual(code, 3)
        rid = got["id"]
        for _ in range(100):
            code, cur = self.js("result", rid)
            if cur["state"] == "running" and cur.get("child_pid"):
                break
            time.sleep(0.1)
        self.assertEqual(cur["state"], "running")
        t0 = time.time()
        code, done = self.js("cancel", rid)
        self.assertEqual(done["state"], "cancelled")
        self.assertLess(time.time() - t0, 15)
        time.sleep(0.3)
        for pid in (cur["child_pid"], cur["worker_pid"]):
            alive = subprocess.run(["ps", "-p", str(pid)], stdout=subprocess.DEVNULL).returncode == 0
            self.assertFalse(alive, "process %s still runs" % pid)

    def test_time_limit(self):
        code, got = self.js("run", "codex", "slow", "--timeout", "2", "--wait", "30", env={"FAKE_MODE": "slow", "FAKE_SLEEP": "60"})
        self.assertEqual(code, 1)
        self.assertEqual(got["state"], "timeout")
        self.assertIn("time limit", got["error"])

    def test_wait_that_ends_early_reports_running(self):
        code, got = self.js("run", "codex", "slow", "--wait", "1", env={"FAKE_MODE": "slow", "FAKE_SLEEP": "6"})
        self.assertEqual(code, 3)
        self.assertIn(got["state"], ("queued", "running"))        # not ended: on a busy machine the worker may still be starting
        self.until(got["id"], "running")
        code, out, err = self.polycrew("wait", got["id"], "--timeout", "30")
        self.assertEqual(code, 0)
        self.assertIn("echo: slow", out)
        self.assertEqual(len(self.calls("codex")), 1)              # waiting never starts the task again

    def test_parallel_cap_queues_the_rest(self):
        self.config(max_parallel=1)
        env = {"FAKE_MODE": "slow", "FAKE_SLEEP": "300"}
        code, a = self.js("run", "codex", "a", env=env)
        self.until(a["id"], "running")                              # a holds the one slot until it is cancelled
        code, b = self.js("run", "agy", "b", env=env)
        time.sleep(2.0)
        self.assertEqual(self.js("result", b["id"])[1]["state"], "queued")
        self.assertEqual(self.js("result", a["id"])[1]["state"], "running")
        self.polycrew("cancel", a["id"])                                 # the slot is free: b gets it
        self.until(b["id"], "running")
        self.assertEqual(self.js("cancel", b["id"])[1]["state"], "cancelled")

    def test_turns_of_one_session_run_one_after_another(self):
        code, a = self.js("run", "codex", "a", "-n", "serial", "--wait", "30")
        env = {"FAKE_MODE": "slow", "FAKE_SLEEP": "12"}
        code, b = self.js("send", "serial", "b", env=env)
        code, c = self.js("send", "serial", "c", env=env)
        self.until(b["id"], "running")                              # b works for 12 s; c was sent after it
        self.assertEqual(self.js("result", c["id"])[1]["state"], "queued")
        for r in (b, c):
            self.assertEqual(self.polycrew("wait", r["id"], "--timeout", "120", timeout=150)[0], 0)
        self.assertEqual([c["stdin"].split()[0] for c in self.calls("codex")], ["a", "b", "c"])

    def test_dead_worker_is_settled_as_failed(self):
        rd = self.home / "runs" / "r-deadbeef"
        rd.mkdir(parents=True)
        (rd / "run.json").write_text(json.dumps({"id": "r-deadbeef", "state": "running", "target": "codex", "session": "s-x",
                                                 "worker_pid": 999999, "created": time.time()}))
        code, got = self.js("result", "r-deadbeef")
        self.assertEqual(got["state"], "failed")
        self.assertIn("worker ended without a result", got["error"])

    def test_long_argv_prompt_goes_to_a_file(self):
        self.config(argv_prompt_max=120000)                         # the room is the system's since 0.9.1 (macOS holds far more): fixed here
        big = "word " * 30000
        code, got = self.js("run", "agy", "--prompt-file", "-", "--raw", "--wait", "30", stdin=big)
        self.assertEqual(code, 0)
        sent = self.calls("agy")[0]["argv"]
        p = sent[sent.index("-p") + 1]
        self.assertIn("Your full task is in the file", p)
        self.assertLess(len(p), 500)


class TestClaudeSide(BridgeCase):
    def test_hook_prints_context_json_and_never_fails(self):
        code, out, err = self.polycrew("hook", "session-start")
        self.assertEqual(code, 0)
        self.assertIn("first reading in progress", json.loads(out)["hookSpecificOutput"]["additionalContext"])
        self.polycrew("status", "--refresh")
        code, out, err = self.polycrew("hook", "session-start")
        ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("codex codex-cli 9.9.9: ready", ctx)
        self.assertLess(len(ctx), 1500)

    def test_integrate_writes_a_plugin(self):
        out_dir = self.tmp / "plug"
        code, got = self.js("integrate", "--out", out_dir)
        self.assertEqual(code, 0)
        plug = Path(got["plugin"])
        self.assertEqual(json.loads((plug / ".claude-plugin" / "plugin.json").read_text())["name"], "polycrew-bridge")
        market = json.loads((out_dir / ".claude-plugin" / "marketplace.json").read_text())
        self.assertEqual(market["plugins"][0]["source"], "./polycrew-bridge")
        mcp = json.loads((plug / ".mcp.json").read_text())
        self.assertTrue(os.path.isabs(mcp["mcpServers"]["polycrew"]["command"]))
        hook = json.loads((plug / "hooks" / "hooks.json").read_text())["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        self.assertTrue(hook.startswith("[ ! -x '"))               # a missing launcher must not fail a session's start
        p = subprocess.run(["sh", "-c", hook], env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(self.tmp))
        self.assertEqual(p.returncode, 0, p.stderr.decode())       # the quoted path (it has spaces) runs as written
        self.assertIn("hookSpecificOutput", p.stdout.decode())
        names = sorted(p.name for p in (plug / "agents").glob("*.md"))
        self.assertEqual(names, ["antigravity.md", "claude-cli.md", "codex.md", "gemini-cli.md"])
        agent = (plug / "agents" / "codex.md").read_text()
        self.assertIn("model: haiku", agent)
        self.assertIn("relay codex --wait 540 --bound --prompt-file -", agent)   # one fixed command: the options are read by code
        self.assertIn("is a follow-up to that agent", agent)
        self.assertIn("`---`", agent)
        self.assertNotIn("--check", agent)                          # no option value is ever placed in the shell command
        self.assertIn("name: polycrew-bridge", (plug / "skills" / "polycrew-bridge" / "SKILL.md").read_text())
        code, got = self.js("integrate", "--out", out_dir, "--no-mcp", "--no-hook")   # a second run replaces its own folder
        self.assertFalse((plug / ".mcp.json").exists())
        self.assertFalse((plug / "hooks").exists())
        other = self.tmp / "other" / "polycrew-bridge"
        other.mkdir(parents=True)
        code, out, err = self.polycrew("integrate", "--out", self.tmp / "other")
        self.assertEqual(code, 1)                                    # never replaces a folder it did not write
        self.assertIn("not written by polycrew-bridge", err)

    def test_mcp_server(self):
        p = subprocess.Popen([sys.executable, "-m", "polycrew_bridge", "mcp"], cwd=str(self.work), env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        notes = []

        def rpc(i, method, params=None):
            msg = {"jsonrpc": "2.0", "id": i, "method": method}
            if params is not None:
                msg["params"] = params
            p.stdin.write((json.dumps(msg) + "\n").encode())
            p.stdin.flush()
            while True:
                o = json.loads(p.stdout.readline())
                if o.get("id") == i:
                    return o
                notes.append(o)

        try:
            r = rpc(1, "initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}})
            self.assertEqual(r["result"]["protocolVersion"], "2024-11-05")
            self.assertIn("bridge_status", r["result"]["instructions"])
            p.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            p.stdin.write(b'not json\n')
            p.stdin.flush()
            self.assertEqual(json.loads(p.stdout.readline())["error"]["code"], -32700)
            tools = rpc(2, "tools/list")["result"]["tools"]
            self.assertEqual(len(tools), 20)                                       # 0.12.0 added bridge_eye, 0.13.0 bridge_image, bridge_check and bridge_design
            self.assertTrue({"bridge_pick", "bridge_review", "bridge_grade", "bridge_council", "bridge_eye"} <= set(t["name"] for t in tools))
            for t in tools:
                self.assertEqual(t["inputSchema"]["type"], "object")
            r = rpc(3, "tools/call", {"name": "bridge_status", "arguments": {"refresh": True, "detail": "compact"}})
            self.assertIn("codex codex-cli 9.9.9: ready", r["result"]["content"][0]["text"])
            r = rpc(4, "tools/call", {"name": "bridge_run", "arguments": {"target": "codex", "prompt": "from mcp", "name": "m", "wait_s": 30},
                                      "_meta": {"progressToken": "tok"}})
            text = r["result"]["content"][0]["text"]
            self.assertFalse(r["result"]["isError"])
            self.assertIn("state done", text)
            self.assertIn("echo: from mcp", text)
            self.assertTrue(any(n.get("method") == "notifications/progress" and n["params"]["progressToken"] == "tok" for n in notes))
            r = rpc(5, "tools/call", {"name": "bridge_send", "arguments": {"session": "m", "prompt": "again", "wait_s": 30}})
            self.assertIn("resumed thread-", r["result"]["content"][0]["text"])
            r = rpc(6, "tools/call", {"name": "bridge_run", "arguments": {"target": "claude", "prompt": "x", "model": "fable"}})
            self.assertTrue(r["result"]["isError"])
            self.assertIn("denied for claude", r["result"]["content"][0]["text"])
            r = rpc(7, "tools/call", {"name": "bridge_list", "arguments": {}})
            self.assertIn("sessions:", r["result"]["content"][0]["text"])
            run_id = text.split()[1]
            r = rpc(8, "tools/call", {"name": "bridge_result", "arguments": {"run": run_id, "events": 5}})
            self.assertIn("last events:", r["result"]["content"][0]["text"])
            self.assertEqual(rpc(9, "ping")["result"], {})
            self.assertEqual(rpc(10, "nope")["error"]["code"], -32601)
            r = rpc(11, "tools/call", {"name": "nope", "arguments": {}})
            self.assertTrue(r["result"]["isError"])
        finally:
            p.stdin.close()
            self.assertEqual(p.wait(timeout=10), 0)
            p.stdout.close()


class TestLeadTools(BridgeCase):
    """What the lead uses around a run: named agents, shared notes, a result handed over, steering, the record."""

    def test_named_agent_and_shared_notes_reach_the_agent(self):
        code, out, err = self.polycrew("agent", "add", "reviewer", "-t", "codex", "-m", "gpt-test-big", "-e", "high", "--access", "read",
                                  "--role", "You review code and change nothing.")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.polycrew("agent", "add", "codex", "-t", "codex")[0], 2)     # a CLI's own name is not an agent name
        self.assertEqual(self.polycrew("memory", "add", "Keys live in the keychain.", "--all")[0], 0)
        self.assertEqual(self.polycrew("memory", "add", "This project ships on Friday.", "-C", self.work)[0], 0)
        self.assertEqual(self.polycrew("memory", "add", "Another project's fact.", "-C", self.tmp / "userhome")[0], 0)
        code, got = self.js("run", "@reviewer", "check the parser", "-C", self.work, "--raw", "--wait", "30")
        self.assertEqual(got["state"], "done")
        self.assertEqual(got["agent"], "reviewer")
        call = self.calls("codex")[0]
        self.assertEqual(call["argv"][call["argv"].index("-s") + 1], "read-only")
        self.assertEqual(call["argv"][call["argv"].index("-m") + 1], "gpt-test-big")
        for part in ("Your role in this job: You review code", "Keys live in the keychain.", "This project ships on Friday.", "check the parser"):
            self.assertIn(part, call["stdin"])
        self.assertNotIn("Another project", call["stdin"])
        self.assertLess(call["stdin"].index("Shared notes"), call["stdin"].index("check the parser"))
        self.polycrew("memory", "add", "The deadline moved to Monday.", "-C", self.work)
        code, got = self.js("send", "reviewer", "again", "--raw", "--wait", "30")     # the agent's name is its session's name
        again = self.calls("codex")[1]["stdin"]
        self.assertIn("The deadline moved to Monday.", again)       # only what is new since its last turn
        self.assertNotIn("Keys live in the keychain.", again)
        self.assertNotIn("Your role", again)
        code, got = self.js("run", "codex", "plain", "-C", self.work, "--raw", "--no-memory", "--wait", "30")
        self.assertEqual(self.calls("codex")[2]["stdin"], "plain")
        code, out, err = self.polycrew("memory", "add", "from an agent", env={"POLYCREW_DEPTH": "1"})
        self.assertEqual(code, 1)                                   # a bridged agent does not write the shared memory
        code, items = self.js("memory", "list", "-C", self.work)
        self.assertEqual(len(items), 3)
        self.assertEqual(self.polycrew("memory", "rm", items[0]["id"])[0], 0)
        self.assertEqual(len(self.js("memory", "list", "--all")[1]), 3)

    def test_one_agents_answer_goes_to_another(self):
        code, first = self.js("run", "codex", "write the plan", "--raw", "--wait", "30")
        code, got = self.js("run", "agy", "review it", "--from", first["id"], "--raw", "--wait", "30")
        self.assertEqual(got["state"], "done")
        argv = self.calls("agy")[0]["argv"]
        prompt = argv[argv.index("-p") + 1]
        self.assertIn("Result handed over from an earlier agent (%s on codex" % first["id"], prompt)
        self.assertIn("echo: write the plan", prompt)
        code, more = self.js("send", first["session"], "now the budget", "--raw", "--wait", "30")
        self.js("run", "agy", "review all", "--from", first["session"], "--raw", "--wait", "30")     # a session: its whole talk
        whole = self.calls("agy")[-1]["argv"]
        whole = whole[whole.index("-p") + 1]
        self.assertIn("[turn 1 of 2]\necho: write the plan", whole)
        self.assertRegex(whole, r"\[turn 2 of 2, the last\]\n.*echo: now the budget")
        self.js("run", "agy", "review one", "--from", more["id"], "--raw", "--wait", "30")           # a run: that answer only
        one = self.calls("agy")[-1]["argv"]
        self.assertNotIn("write the plan", one[one.index("-p") + 1])
        code, slow = self.js("run", "codex", "slow", env={"FAKE_MODE": "slow", "FAKE_SLEEP": "300"})
        code, out, err = self.polycrew("run", "agy", "x", "--from", slow["id"])
        self.assertEqual(code, 1)
        self.assertIn("still", err)
        self.polycrew("cancel", slow["id"])

    def test_the_record_names_times_and_changed_files(self):
        (self.work / "old.txt").write_text("x")
        code, got = self.js("run", "codex", "make a file", "-C", self.work, "-n", "maker", "--wait", "30",
                            env={"FAKE_WRITE": str(self.work / "made.txt")})
        code, rec = self.js("show", got["id"])
        self.assertEqual(rec["files"], {"created": ["made.txt"], "modified": [], "deleted": []})
        self.assertIn("files changed: created made.txt", self.polycrew("result", got["id"])[1])
        code, out, err = self.polycrew("run", "codex", "-C", self.work, "--raw", "--wait", "30", "say you wrote a file")   # flags before the task
        self.assertEqual(code, 0, err)
        self.assertIn("files changed: none in", out)               # the agent's claim meets what really happened
        self.assertEqual(self.polycrew("run", "codex", "--no-such-flag", "x")[0], 2)
        self.assertTrue(rec["created"] <= rec["started"] <= rec["ended"])
        self.assertTrue(rec["open_by_hand"].startswith("codex resume thread-"))
        code, out, err = self.polycrew("show", got["id"])
        for part in ("created ", "started ", "ended ", "files changed in the folder: created made.txt", "task: make a file", "answer: echo:"):
            self.assertIn(part, out)
        code, out, err = self.polycrew("show", "maker")
        self.assertIn("session s-", out)
        self.assertIn(" 1. %s  done" % got["id"], out)
        code, got = self.js("run", "codex", "look only", "-C", self.work, "--access", "read", "--wait", "30")
        self.assertIn("read access", self.js("show", got["id"])[1]["files"]["note"])
        code, out, err = self.polycrew("transcript", "maker")
        self.assertIn("## Turn 1", out)
        self.assertIn("make a file", out)
        self.assertIn("echo: make a file", out)
        code, out, err = self.polycrew("stats")
        self.assertIn("codex", out)
        self.assertIn("3 runs, 3 done", out)

    def test_steer_stops_the_turn_and_continues_the_same_talk(self):
        code, a = self.js("run", "codex", "first", "-n", "job", "--raw", "--wait", "30")
        code, slow = self.js("send", "job", "long task", "--raw", env={"FAKE_MODE": "slow", "FAKE_SLEEP": "300"})
        for _ in range(100):
            if self.js("result", slow["id"])[1].get("child_pid"):
                break
            time.sleep(0.1)
        code, out, err = self.polycrew("ps")
        self.assertIn(slow["id"], out)
        self.assertIn("running", out)
        code, got = self.js("steer", "job", "do the other thing instead", "--raw", "--wait", "40")
        self.assertEqual(got["state"], "done")
        self.assertEqual(self.js("result", slow["id"])[1]["state"], "cancelled")
        last = self.calls("codex")[-1]
        self.assertEqual(last["argv"][:2], ["exec", "resume"])
        self.assertIn("The lead stopped your previous turn", last["stdin"])
        self.assertIn("do the other thing instead", last["stdin"])
        self.assertIn("(no agent is working now)", self.polycrew("ps")[1])
        code, b = self.js("run", "codex", "one", env={"FAKE_MODE": "slow", "FAKE_SLEEP": "300"})
        code, c = self.js("run", "agy", "two", env={"FAKE_MODE": "slow", "FAKE_SLEEP": "300"})
        time.sleep(1.5)
        code, stopped = self.js("cancel", "--all")
        self.assertEqual(sorted(r["state"] for r in stopped), ["cancelled", "cancelled"])

    def test_watch_follows_a_run_to_its_end(self):
        code, got = self.js("run", "codex", "watch me", env={"FAKE_MODE": "slow", "FAKE_SLEEP": "2"})
        code, out, err = self.polycrew("watch", got["id"], "--timeout", "40")
        self.assertEqual(code, 0, err)
        self.assertIn("tool_result", out)
        self.assertIn("state done", out.splitlines()[-1])

    def test_mcp_has_the_lead_tools(self):
        self.polycrew("agent", "add", "helper", "-t", "agy", "--role", "You help.")
        code, first = self.js("run", "codex", "seed", "-n", "seed", "--raw", "--wait", "30")
        calls = [("bridge_memory", {"action": "add", "text": "A shared fact.", "scope": "global"}),
                 ("bridge_memory", {}),
                 ("bridge_agents", {}),
                 ("bridge_show", {"key": first["id"]}),
                 ("bridge_show", {"key": "seed", "transcript": True}),
                 ("bridge_list", {"running_only": True}),
                 ("bridge_status", {"detail": "caps"}),
                 ("bridge_run", {"target": "@helper", "prompt": "go", "handoff": [first["id"]], "wait_s": 30})]
        lines = [{"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": n, "arguments": a}} for i, (n, a) in enumerate(calls, 1)]
        got = {}
        for i, line in enumerate(lines, 1):                         # one at a time: each call sees the one before it
            code, out, err = self.polycrew("mcp", stdin=json.dumps(line) + "\n", timeout=120)
            self.assertTrue(out.strip(), "no answer to %s: %s" % (calls[i - 1][0], err))
            o = json.loads(out.splitlines()[-1])
            got[i] = o["result"]["content"][0]["text"]
            self.assertFalse(o["result"]["isError"], got[i])
        self.assertIn("saved", got[1])
        self.assertIn("A shared fact.", got[2])
        self.assertIn("@helper | agy", got[3])
        self.assertIn("files changed in the folder", got[4])
        self.assertIn("## Turn 1", got[5])
        self.assertIn("no agent is working", got[6])
        self.assertIn("reads image", got[7])
        self.assertIn("state done", got[8])
        argv = self.calls("agy")[0]["argv"]
        prompt = argv[argv.index("-p") + 1]
        for part in ("Your role in this job: You help.", "A shared fact.", "Result handed over", "go"):
            self.assertIn(part, prompt)

    def test_attachments_go_to_a_target_that_reads_them(self):
        pic, clip, doc = self.work / "shot.png", self.work / "clip.mp4", self.work / "notes.pdf"
        for f in (pic, clip, doc):
            f.write_bytes(b"x")
        code, got = self.js("run", "codex", "look", "--attach", pic, "--attach", doc, "--raw", "--no-memory", "--wait", "30")
        call = self.calls("codex")[0]
        self.assertEqual(call["argv"][call["argv"].index("-i") + 1], str(pic))     # an image is a real attachment in codex
        self.assertIn("Attached files", call["stdin"])
        self.assertIn(str(doc), call["stdin"])
        self.assertNotIn(str(pic), call["stdin"])
        # codex does not read video: the lead is told who does. Since 0.9 that holds where the run may not ask for a look
        # (a raw run, or --eye 0); otherwise the file is let in, because the agent can have it watched (tests/test_eye_09.py).
        for extra in (["--raw"], ["--eye", "0"]):
            code, out, err = self.polycrew("run", "codex", "watch it", "--attach", clip, *extra)
            self.assertEqual(code, 1, extra)
            self.assertIn("does not read video", err)
            self.assertIn("agy", err)
        self.assertEqual(len(self.calls("codex")), 1)
        self.config(eye_default=0)                                  # the looks are turned off: the old refusal everywhere
        code, out, err = self.polycrew("run", "codex", "watch it", "--attach", clip)
        self.assertEqual(code, 1)
        self.assertIn("does not read video", err)
        self.assertEqual(len(self.calls("codex")), 1)
        self.config(eye_default=2)
        code, got = self.js("run", "agy", "watch it", "-C", self.work, "--attach", clip, "--attach", pic, "--raw", "--wait", "30")
        argv = self.calls("agy")[0]["argv"]
        prompt = argv[argv.index("-p") + 1]
        self.assertIn(str(clip), prompt)                            # inside its folder: named where it is
        self.assertIn(str(pic), prompt)
        self.assertNotIn("--add-dir", argv)
        other = self.tmp / "elsewhere"
        other.mkdir()
        code, got = self.js("run", "agy", "watch it", "-C", other, "--attach", clip, "--raw", "--wait", "30")
        argv = self.calls("agy")[1]["argv"]
        copy = self.home / "runs" / got["id"] / "attach" / "0-clip.mp4"
        self.assertTrue(copy.is_file())                             # outside its folder: a copy in the run's own folder,
        self.assertIn(str(copy), argv[argv.index("-p") + 1])
        self.assertEqual(argv[argv.index("--add-dir") + 1], str(copy.parent))   # the one extra folder the CLI is given
        self.assertTrue(clip.is_file())
        self.assertEqual(self.polycrew("run", "agy", "x", "--attach", self.work / "missing.png")[0], 2)
        code, got = self.js("run", "gemini", "look", "--force", "-C", self.work, "--attach", pic, "--raw", "--wait", "30")
        self.assertEqual(got["state"], "done")                      # "not measured" is not a no: gemini is given the picture
        code, got = self.js("run", "agy", "read it", "--raw", "--wait", "30", env={"FAKE_MODE": "denied"})
        self.assertEqual(got["state"], "failed")                    # an action the CLI could not ask about is not a clean finish
        self.assertIn("read_file", got["error"])
        self.assertEqual(got["denied"], ["read_file"])

    def test_prune_lists_first_and_removes_only_from_a_terminal(self):
        import pty
        code, old = self.js("run", "codex", "old work", "--raw", "--wait", "30")
        code, new = self.js("run", "codex", "new work", "-n", "mix", "--raw", "--wait", "30")
        code, newer = self.js("send", "mix", "more work", "--raw", "--wait", "30")
        for rid in (old["id"], new["id"]):
            p = self.home / "runs" / rid / "run.json"
            rec = json.loads(p.read_text())
            rec["ended"] = rec["created"] = time.time() - 40 * 86400
            p.write_text(json.dumps(rec))
        p = self.home / "runs" / old["id"] / "run.json"
        code, got = self.js("prune", "--older-than", "30")
        self.assertEqual(sorted(got["runs"]), sorted([old["id"], new["id"]]))
        self.assertEqual(got["sessions"], [old["session"]])
        self.assertFalse(got["removed"])
        self.assertTrue(p.exists())
        code, out, err = self.polycrew("prune", "--older-than", "30", "--yes")
        self.assertEqual(code, 1)                                   # not from a script, and never by a bridged agent
        self.assertTrue(p.exists())
        master, slave = pty.openpty()
        try:
            done = subprocess.run([sys.executable, "-m", "polycrew_bridge", "prune", "--older-than", "30", "--yes"], cwd=str(self.work), env=self.env,
                                  stdin=slave, stdout=slave, stderr=subprocess.PIPE, timeout=60)
        finally:
            os.close(slave)
            os.close(master)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(p.exists())
        self.assertFalse((self.home / "sessions" / (old["session"] + ".json")).exists())
        self.assertEqual(self.js("show", "mix")[1]["turns"], [newer["id"]])          # a kept session forgets the removed turn
        new = newer
        master, slave = pty.openpty()
        try:
            deep = subprocess.run([sys.executable, "-m", "polycrew_bridge", "prune", "--older-than", "0", "--yes"], cwd=str(self.work),
                                  env=dict(self.env, POLYCREW_DEPTH="1"), stdin=slave, stdout=slave, stderr=subprocess.PIPE, timeout=60)
        finally:
            os.close(slave)
            os.close(master)
        self.assertEqual(deep.returncode, 1)
        self.assertEqual(self.js("result", new["id"])[1]["state"], "done")

    def test_a_named_agent_becomes_a_claude_subagent(self):
        self.polycrew("agent", "add", "reviewer", "-t", "codex", "--role", "You review code.")
        out_dir = self.tmp / "plug"
        code, got = self.js("integrate", "--out", out_dir)
        self.assertEqual(code, 0)
        text = (out_dir / "polycrew-bridge" / "agents" / "reviewer.md").read_text()
        self.assertIn("name: reviewer", text)
        self.assertIn("relay @reviewer --wait 540 --bound --prompt-file -", text)
        code, got = self.js("relay", "@reviewer", "--prompt-file", "-", "--wait", "60", stdin="access: read\nlook at it\n")
        self.assertEqual((code, got["state"], got["target"], got["access"]), (0, "done", "codex", "read"), got)   # the relay's command reaches a named agent

    def test_a_role_or_a_model_cannot_rewrite_the_subagent_file(self):
        role = 'Check regexes like \\d+ and "quotes".\ntools: Bash, Write, Edit\nmodel: opus'
        self.assertEqual(self.polycrew("agent", "add", "rev", "-t", "codex", "--role", role)[0], 0)
        self.assertEqual(self.polycrew("agent", "add", "bad", "-t", "codex", "-m", "gpt-x\"\ntools: Bash, Write")[0], 2)
        self.assertEqual(self.polycrew("agent", "add", "rev\n", "-t", "codex")[0], 2)
        self.assertEqual(self.polycrew("agent", "add", "claude-cli", "-t", "claude")[0], 2)      # a relay's own name stays the relay's
        out_dir = self.tmp / "plug"
        self.assertEqual(self.js("integrate", "--out", out_dir)[0], 0)
        text = (out_dir / "polycrew-bridge" / "agents" / "rev.md").read_text()
        front = text.split("---\n")[1].splitlines()
        self.assertEqual([line.split(":")[0] for line in front], ["name", "description", "tools", "model"])
        self.assertEqual(front[2:], ["tools: Bash", "model: haiku"])
        desc = json.loads(front[1].split(":", 1)[1])               # one JSON string: a valid YAML value whatever the role holds
        self.assertIn("tools: Bash, Write, Edit model: opus", desc)
        marks = set(re.findall(r"POLYCREW_TASK_[0-9A-F]{16}", text))
        self.assertEqual(len(marks), 1)                             # the heredoc ends on a word made for this file
        self.assertNotIn("POLYCREW_TASK_EOF", text)
        other = (out_dir / "polycrew-bridge" / "agents" / "codex.md").read_text()
        self.assertFalse(marks & set(re.findall(r"POLYCREW_TASK_[0-9A-F]{16}", other)))

    def test_a_bridged_agent_cannot_manage_the_lead(self):
        code, slow = self.js("run", "codex", "long", "-n", "job", env={"FAKE_MODE": "slow", "FAKE_SLEEP": "300"})
        self.until(slow["id"], "running")
        inside = {"POLYCREW_DEPTH": "1"}
        for args in (("cancel", "--all"), ("cancel", slow["id"]), ("steer", "job", "do something else")):
            code, out, err = self.polycrew(*args, env=inside)
            self.assertEqual(code, 1, args)
            self.assertIn("the lead's", err)
        call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "bridge_memory", "arguments": {"action": "add", "text": "x"}}}
        code, out, err = self.polycrew("mcp", stdin=json.dumps(call) + "\n", env=inside)
        self.assertTrue(json.loads(out.splitlines()[-1])["result"]["isError"])
        self.assertEqual(self.js("result", slow["id"])[1]["state"], "running")     # nothing of the lead's was stopped
        self.assertEqual(self.js("cancel", slow["id"])[1]["state"], "cancelled")
        told = self.tmp / "callback.txt"                            # an agent's shell that claims depth 0 is still under a worker
        code, got = self.js("run", "codex", "call back", "--wait", "60",
                            env={"FAKE_CALLBACK": str(ROOT / "polycrew_bridge" / "_entry.py"), "FAKE_CALLBACK_OUT": str(told)})
        self.assertEqual(got["state"], "done")
        self.assertTrue(told.read_text().startswith("1 "), told.read_text())
        self.assertIn("the lead's", told.read_text())
        self.assertEqual(self.js("memory", "list", "--all")[1], [])

    def test_notes_reach_the_next_turn_that_really_runs(self):
        self.config(max_parallel=1)
        code, one = self.js("run", "codex", "turn one", "-n", "job", "--raw", "--wait", "60")
        code, hold = self.js("run", "agy", "hold the slot", env={"FAKE_MODE": "slow", "FAKE_SLEEP": "300"})
        self.until(hold["id"], "running")
        self.assertEqual(self.polycrew("memory", "add", "The deadline moved to Monday.", "--all")[0], 0)
        code, two = self.js("send", "job", "turn two", "--raw")
        self.assertEqual(self.js("cancel", two["id"])[1]["state"], "cancelled")      # it never reached its CLI
        self.assertEqual(self.js("cancel", hold["id"])[1]["state"], "cancelled")
        code, three = self.js("send", "job", "turn three", "--raw", "--wait", "60")
        self.assertEqual(three["state"], "done")
        sent = [c["stdin"] for c in self.calls("codex")]
        self.assertEqual(len(sent), 2)
        self.assertIn("The deadline moved to Monday.", sent[1])
        self.assertIn("turn three", sent[1])

    def test_broken_records_are_refused_not_replaced(self):
        self.assertEqual(self.polycrew("memory", "add", "kept", "--all")[0], 0)
        path = self.home / "memory.json"
        broken = path.read_text().rstrip()[:-1] + ",}"
        path.write_text(broken)
        for args in (("memory", "list", "--all"), ("memory", "add", "new", "--all")):
            code, out, err = self.polycrew(*args)
            self.assertEqual(code, 1, args)
            self.assertIn("does not parse", err)
        self.assertEqual(path.read_text(), broken)                  # the next write did not replace what a hand edit broke
        code, out, err = self.polycrew("run", "codex", "x")
        self.assertEqual(code, 1)                                   # and no agent is started without the notes it should get
        self.assertIn("does not parse", err)
        path.unlink()
        (self.home / "sessions").mkdir(parents=True, exist_ok=True)
        victim = self.tmp / "victim.json"
        victim.write_text("{}")
        (self.home / "sessions" / "s-abcd12.json").write_text(json.dumps({"id": "../../victim", "turns": [], "target": "codex"}))
        code, got = self.js("prune", "--older-than", "0")
        self.assertEqual(got["sessions"], [])                       # an id written inside a file is never a path
        self.assertEqual(self.polycrew("sessions")[0], 0)
        self.assertTrue(victim.exists())
        planted = self.home / "runs" / "r-deadbeef"
        planted.mkdir(parents=True)
        (planted / "run.json").write_text(json.dumps({"id": "r-deadbeef", "state": "queued", "target": "codex", "created": time.time(),
                                                       "session": "s-abcd12", "cwd": str(self.work), "access": "read"}))
        code, real = self.js("run", "codex", "real", env={"FAKE_MODE": "slow", "FAKE_SLEEP": "300"})
        self.assertIn("id", real, real)
        self.until(real["id"], "running")
        code, out, err = self.polycrew("cancel", "--all")
        self.assertEqual(code, 1)                                   # one could not be stopped, and says so; the other was
        self.assertIn("r-deadbeef", out)
        self.assertIn("not stopped", out)
        self.assertEqual(self.js("result", real["id"])[1]["state"], "cancelled")
        rec = json.loads((planted / "run.json").read_text())
        rec["created"] = time.time() - 300
        (planted / "run.json").write_text(json.dumps(rec))
        self.assertEqual(self.js("result", "r-deadbeef")[1]["state"], "failed")      # a run nobody works on is settled, not listed for ever


class TestRecovery(BridgeCase):
    """What the bridge does when a run does not simply end with an answer: the failure shapes are the ones the real
    CLIs gave on 2026-12-09 (a cut connection, a limit, a denied permission, a question, a stall)."""

    def setUp(self):
        BridgeCase.setUp(self)
        self.count = self.tmp / "count"
        self.env["FAKE_COUNT"] = str(self.count)
        self.config(retry_wait_s=[0], net_wait_max_s=0, limit_margin_s=0, linger_s=1, net_grace_s=1)

    def disk(self, run_id):
        return json.loads((self.home / "runs" / run_id / "run.json").read_text())

    def test_a_lost_connection_is_tried_again_in_the_same_conversation(self):
        code, got = self.js("run", "codex", "do it", "--raw", "--wait", "90", env={"FAKE_MODE": "net", "FAKE_FLAKY": "1"})
        self.assertEqual(code, 0, got)
        self.assertEqual((got["state"], got["attempts"], got["tries"]), ("done", 2, ["network"]))
        self.assertIn("resumed thread-", got["text"])
        self.assertIn("cut off", got["text"])                      # the agent was told what happened, not given the task twice
        calls = self.calls("codex")
        self.assertEqual(calls[1]["argv"][1], "resume")
        self.assertEqual(got["usage"]["input"], 1200)              # the failed try gave no usage; the sum is the good one
        code, out, err = self.polycrew("journal")
        for word in ("start", "retry", "end"):
            self.assertIn(word, out)

    def test_a_connection_that_stays_down_names_its_cause_and_can_be_resumed(self):
        code, got = self.js("run", "codex", "do it", "--raw", "--retries", "1", "--wait", "90", env={"FAKE_MODE": "net"})
        self.assertEqual(code, 1)
        self.assertEqual((got["state"], got["fail_kind"], got["attempts"]), ("failed", "network", 2))
        self.assertIn("polycrew resume %s" % got["id"], got["hint"])
        code, out, err = self.polycrew("why", got["id"])
        self.assertIn("cause: network", out)
        self.assertIn("Reconnecting", out)
        code, again = self.js("resume", got["id"], "and add the tests", "--wait", "90")     # the line is back
        self.assertEqual(code, 0, again)
        self.assertEqual(again["session"], got["session"])
        self.assertIn("resumed thread-", again["text"])
        self.assertIn("and add the tests", self.calls("codex")[-1]["stdin"])
        code, out, err = self.polycrew("resume", got["id"], env={"POLYCREW_DEPTH": "1"})
        self.assertEqual(code, 1)                                  # a bridged agent does not resume the lead's runs
        self.assertIn("lead", err)

    def test_a_cli_that_only_reports_a_dead_line_is_stopped_and_tried_again(self):
        t = time.time()
        code, got = self.js("run", "codex", "do it", "--raw", "--wait", "90", timeout=120,
                            env={"FAKE_MODE": "netdead", "FAKE_FLAKY": "1", "FAKE_SLEEP": "300"})
        self.assertEqual((code, got["state"], got["tries"]), (0, "done", ["network"]), got)
        self.assertLess(time.time() - t, 90)

    def test_a_stall_is_stopped_and_tried_again(self):
        # 8 s, not 2: on a loaded machine the second try's own start took over 2 s and was counted as a second stall
        code, got = self.js("run", "codex", "do it", "--raw", "--idle", "8", "--wait", "90", timeout=120,
                            env={"FAKE_MODE": "stall", "FAKE_FLAKY": "1", "FAKE_SLEEP": "300"})
        self.assertEqual((code, got["state"], got["tries"]), (0, "done", ["stalled"]), got)
        code, got = self.js("run", "codex", "do it", "--raw", "--idle", "1", "--retries", "0", "--wait", "90", timeout=120,
                            env={"FAKE_MODE": "stall", "FAKE_SLEEP": "300", "FAKE_COUNT": str(self.tmp / "c2")})
        self.assertEqual((code, got["state"], got["fail_kind"]), (1, "failed", "stalled"), got)
        self.assertIn("no step", got["error"])
        self.assertIn("polycrew resume", got["hint"])

    def test_a_cli_that_answers_and_does_not_exit_is_ended_and_its_answer_counts(self):
        t = time.time()
        code, got = self.js("run", "codex", "do it", "--raw", "--wait", "90", timeout=120, env={"FAKE_MODE": "linger", "FAKE_SLEEP": "300"})
        self.assertEqual((code, got["state"], got["text"].strip()), (0, "done", "echo: do it"), got)
        self.assertLess(time.time() - t, 90)

    def test_an_empty_answer_is_asked_for_once(self):
        code, got = self.js("run", "codex", "do it", "--raw", "--wait", "90", env={"FAKE_MODE": "empty", "FAKE_FLAKY": "1"})
        self.assertEqual((code, got["state"], got["attempts"], got["tries"]), (0, "done", 2, ["empty"]), got)
        self.assertIn("ended without a final answer", self.calls("codex")[1]["stdin"])
        self.assertIn("resumed thread-", got["text"])

    def test_a_denied_action_gets_one_turn_to_finish_without_it(self):
        code, got = self.js("run", "agy", "read it", "--access", "read", "--raw", "--wait", "90", env={"FAKE_MODE": "denied", "FAKE_FLAKY": "1"})
        self.assertEqual((code, got["state"], got["attempts"], got["tries"]), (0, "done", 2, ["permission"]), got)
        second = self.calls("agy")[1]["argv"]
        self.assertIn("--conversation", second)                     # the same conversation: what it already read is kept
        self.assertIn("it tried read_file, which this run is not allowed to do", second[second.index("-p") + 1])
        self.assertIn("continued conv-", got["text"])
        code, got = self.js("run", "agy", "read it", "--access", "read", "--raw", "--wait", "90", env={"FAKE_MODE": "denied"})
        self.assertEqual((got["state"], got["attempts"], got["denied"]), ("failed", 2, ["read_file"]), got)   # once only
        self.polycrew("run", "agy", "look", "--access", "read", "--wait", "60")
        told = self.calls("agy")[-1]["argv"]
        self.assertIn("do not open any other path", told[told.index("-p") + 1])        # told before it starts
        self.assertIn("The one exception is a skill of your own", told[told.index("-p") + 1])   # its own skills stay usable
        code, got = self.js("run", "codex", "x", "--attach", self.work / "nope.txt", "--raw")
        self.assertEqual(code, 2)
        blob = self.work / "blob.bin"
        blob.write_bytes(b"\x00\xb2\xff\xfe not text")
        code, out, err = self.polycrew("run", "codex", "-f", blob)        # a binary file given as the task's words
        self.assertEqual(code, 2)
        self.assertIn("use --attach", err)
        self.assertNotIn("Traceback", err)

    def test_an_agent_that_asks_is_marked_so_the_lead_answers(self):
        code, out, err = self.polycrew("run", "codex", "name the file", "--wait", "60", env={"FAKE_MODE": "ask"})
        self.assertEqual(code, 0)
        self.assertIn("NEEDS AN ANSWER", out.splitlines()[0])
        self.assertIn("needs an answer from the lead: alpha.txt or beta.txt?", out)
        self.assertIn("polycrew send s-", out)
        self.assertIn("NEEDS-INPUT", self.calls("codex")[0]["stdin"])          # the agent was told how to ask
        got = self.js("runs")[1][0]
        self.assertEqual((got["asks"], got["asks_sure"]), ("alpha.txt or beta.txt?", True))
        code, got2 = self.js("send", got["session"], "alpha.txt", "--wait", "60")
        self.assertEqual(code, 0)
        self.assertNotIn("NEEDS-INPUT", self.calls("codex")[1]["stdin"])       # said once per conversation

    def test_a_denied_action_is_named_with_the_way_on(self):
        code, out, err = self.polycrew("run", "claude", "write n.txt", "--access", "read", "--wait", "60", env={"FAKE_MODE": "denied"})
        self.assertEqual(code, 0)
        self.assertIn("denied by the CLI (a run cannot ask anyone): Write", out)
        self.assertIn("--access write", out)

    def test_a_service_with_no_capacity_is_waited_for_and_asked_again(self):
        self.config(capacity_wait_s=[1, 1])
        target = self.work / "pic.txt"
        task = "No capacity available for model img-1 (HTTP 503) is what the tool said last time; make pic.txt"
        code, got = self.js("run", "codex", task, "--raw", "-C", self.work, "--expect", "pic.txt", "--fix-rounds", "0", "--wait", "90",
                            env={"FAKE_WRITE": str(target), "FAKE_WRITE_ON": "2"})
        self.assertEqual((code, got["state"], got["attempts"], got["tries"]), (0, "done", 2, ["capacity"]), got)
        self.assertEqual(got["check"], {"passed": True, "rounds": 0})          # a wait is not a fix round
        again = self.calls("codex")[1]
        self.assertEqual(again["argv"][1], "resume")
        self.assertIn("had no capacity", again["stdin"])
        self.config(capacity_wait_s=[])                             # the waits are used up: it ends as the service's fault, not the work's
        code, out, err = self.polycrew("run", "codex", task, "--raw", "-C", self.work, "--expect", "never.txt", "--wait", "90")
        got = self.js("runs")[1][0]
        self.assertEqual((got["state"], got["attempts"], got["fail_kind"]), ("failed", 1, "capacity"), got)
        self.assertIn("why: capacity", out)
        self.assertIn("the service's state, not the task's", out)

    def test_the_leads_check_sends_failing_work_back_to_the_agent(self):
        target = self.work / "ok.txt"
        code, got = self.js("run", "codex", "make ok.txt", "--raw", "-C", self.work, "--check", "test -f ok.txt", "--wait", "90",
                            env={"FAKE_WRITE": str(target), "FAKE_WRITE_ON": "2"})
        self.assertEqual((code, got["state"], got["attempts"]), (0, "done", 2), got)
        self.assertEqual(got["check"], {"passed": True, "rounds": 1})
        again = self.calls("codex")[1]
        self.assertEqual(again["argv"][1], "resume")
        self.assertIn("does not pass yet", again["stdin"])
        self.assertIn("exit code 1", again["stdin"])

    def test_work_that_keeps_failing_the_check_is_not_reported_as_done(self):
        code, out, err = self.polycrew("run", "codex", "do it", "--raw", "-C", self.work, "--check", "echo broken; false", "--wait", "90")
        self.assertEqual(code, 1)
        self.assertIn("state failed", out.splitlines()[0])
        self.assertIn("the lead's check FAILED (check) after 1 fix round(s)", out)
        self.assertIn("broken", out)
        got = self.js("runs")[1][0]
        self.assertEqual((got["fail_kind"], got["attempts"]), ("check", 2))
        code, got = self.js("run", "codex", "write out.txt", "--raw", "-C", self.work, "--expect", "out.txt", "--fix-rounds", "0", "--wait", "90")
        self.assertEqual((code, got["state"], got["fail_kind"], got["attempts"]), (1, "failed", "check", 1), got)
        self.assertIn("out.txt (missing)", got["error"])

    def test_a_limit_names_the_reset_and_the_ways_on(self):
        code, got = self.js("run", "codex", "do it", "--raw", "--wait", "60", env={"FAKE_MODE": "limit"})
        self.assertEqual((code, got["state"], got["fail_kind"], got["attempts"]), (1, "limited", "limit", 1), got)
        self.assertIn("polycrew resume %s" % got["id"], got["hint"])
        self.assertIn("--from %s" % got["id"], got["hint"])
        code, out, err = self.polycrew("run", "codex", "again")          # the registry now knows: refused before any start
        self.assertEqual(code, 1)
        self.assertIn("--on-limit wait", err)
        self.assertIn("--fallback", err)

    def test_a_limit_can_be_waited_out_in_the_same_conversation(self):
        code, got = self.js("run", "claude", "do it", "--raw", "--on-limit", "wait", "--wait", "90", timeout=120,
                            env={"FAKE_MODE": "limit_soon", "FAKE_FLAKY": "1", "FAKE_RESET_IN": "2"})
        self.assertEqual((code, got["state"], got["attempts"], got["tries"]), (0, "done", 2, ["limit"]), got)
        self.assertIn("--resume", self.calls("claude")[1]["argv"])
        self.assertIn("usage limit was reached", self.calls("claude")[1]["stdin"])

    def test_a_fallback_takes_the_task_over_with_what_was_done(self):
        code, got = self.js("run", "codex", "do the thing", "--raw", "--fallback", "agy:gem-test-low", "--wait", "90",
                            env={"FAKE_MODE": "limit"})
        self.assertEqual((code, got["state"], got["target"], got["model"]), (0, "done", "agy", "gem-test-low"), got)
        first = self.disk(got["continues"])
        self.assertEqual((first["state"], first["target"], first["fallback_run"]), ("limited", "codex", got["id"]))
        prompt = self.calls("agy")[0]["argv"][self.calls("agy")[0]["argv"].index("-p") + 1]
        self.assertIn("codex could not go on: limit", prompt)
        self.assertIn("do the thing", prompt)
        self.assertIn("Result handed over from an earlier agent (%s on codex" % first["id"], prompt)
        code, out, err = self.polycrew("run", "codex", "x", "--fallback", "codex")
        self.assertEqual(code, 2)                                  # a fallback is another CLI
        code, out, err = self.polycrew("run", "codex", "x", "--fallback", "claude:claude-fable-9")
        self.assertEqual(code, 1)                                  # and never a model the policy denies
        self.assertIn("denied", err)

    def test_a_target_already_at_its_limit_starts_on_the_fallback(self):
        self.polycrew("status", "--refresh", env={"FAKE_LIMIT": "1"})
        code, got = self.js("run", "codex", "x", "--raw", "--fallback", "claude", "--wait", "60", env={"FAKE_LIMIT": "1"})
        self.assertEqual((code, got["target"], got["switched_from"]), (0, "claude", "codex"), got)
        code, out, err = self.polycrew("run", "gemini", "x", "--raw", "--fallback", "claude", "--wait", "60")   # no sign-in in the test home
        self.assertIn("started on claude because gemini is signed out", out + err)

    def test_results_wait_in_the_inbox_until_the_lead_reads_them(self):
        code, got = self.js("run", "codex", "do it", "--raw")
        end = time.time() + 60
        while time.time() < end and self.disk(got["id"])["state"] != "done":
            time.sleep(0.2)
        code, rows = self.js("inbox")
        self.assertEqual([r["id"] for r in rows], [got["id"]])
        code, out, err = self.polycrew("hook", "session-start")
        self.assertIn("results nobody has read yet (1)", out)       # also on the very first status reading
        self.polycrew("result", got["id"])
        self.assertEqual(self.js("inbox")[1], [])
        code, got = self.js("run", "codex", "do it", "--raw", "--wait", "60")    # a result the lead waited for was read
        self.assertEqual(self.js("inbox")[1], [])

    def test_a_bridged_cli_gets_none_of_the_lead_sessions_own_variables(self):
        code, got = self.js("run", "codex", "x", "--raw", "--wait", "60",
                            env={"ANTHROPIC_AUTH_TOKEN": "lead-secret", "ANTHROPIC_MODEL": "lead-model", "CLAUDE_CONFIG_DIR": "/keep/me"})
        env = self.calls("codex")[0]["env"]
        self.assertIsNone(env["ANTHROPIC_AUTH_TOKEN"])
        self.assertIsNone(env["ANTHROPIC_MODEL"])
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], "/keep/me")
        self.config(pass_lead_env=True)                            # the user's switch
        self.js("run", "codex", "x", "--raw", "--wait", "60", env={"ANTHROPIC_MODEL": "lead-model"})
        self.assertEqual(self.calls("codex")[1]["env"]["ANTHROPIC_MODEL"], "lead-model")

    def test_auto_picks_the_target_that_can_read_what_is_attached(self):
        self.polycrew("status", "--refresh")
        clip = self.work / "clip.mp4"
        clip.write_bytes(b"0")
        code, got = self.js("run", "auto", "what is in it", "--raw", "-C", self.work, "--attach", clip, "--wait", "60")
        self.assertEqual((code, got["target"]), (0, "agy"), got)
        code, out, err = self.polycrew("pick", "--needs", "video")
        self.assertIn("use: agy", out)
        self.assertIn("codex: no video", out)
        code, out, err = self.polycrew("pick", "--needs", "make-image")
        self.assertIn("use: codex", out)
        code, out, err = self.polycrew("pick", "--needs", "smell")
        self.assertEqual(code, 2)

    def test_a_task_too_large_for_the_models_window_is_refused(self):
        self.polycrew("status", "--refresh")
        big = self.tmp / "big.txt"
        big.write_text("word " * 50000)                            # about 83k tokens
        code, out, err = self.polycrew("run", "codex", "-m", "gpt-test-small", "-f", big)
        self.assertEqual(code, 1)
        self.assertIn("context window of gpt-test-small (128k)", err)
        code, got = self.js("run", "codex", "-m", "gpt-test-big", "-f", big, "--raw", "--wait", "60")
        self.assertEqual(code, 0, got)

    def term(self, *args, **kw):
        """Run polycrew with a terminal on stdin and stdout, the way a user types it."""
        import pty
        import select
        import threading
        master, slave = pty.openpty()
        done = threading.Event()

        def screen():
            # A terminal reads what is printed to it. Unread, a text longer than the pty's small buffer (about 1 KiB on
            # macOS) blocks the command for ever (seen 2026-12-10 when the full-control text grew by one clause).
            while not done.is_set():
                if select.select([master], [], [], 0.1)[0]:
                    try:
                        os.read(master, 4096)
                    except OSError:
                        return
        reader = threading.Thread(target=screen, daemon=True)
        reader.start()
        try:
            if kw.get("typed"):
                os.write(master, kw["typed"].encode())
            return subprocess.run([sys.executable, "-m", "polycrew_bridge"] + [str(a) for a in args], cwd=str(self.work),
                                  env=dict(self.env, **(kw.get("env") or {})), stdin=slave, stdout=slave, stderr=subprocess.PIPE, timeout=60)
        finally:
            done.set()
            reader.join(2)
            os.close(slave)
            os.close(master)

    def test_full_control_is_the_users_switch_and_changes_the_default(self):
        code, out, err = self.polycrew("trust", "on", "--yes")
        self.assertEqual(code, 1)                                  # not from an agent's shell: no terminal
        self.assertIn("user", err)
        self.assertEqual(self.term("trust", "on", "--yes", env={"POLYCREW_DEPTH": "1"}).returncode, 1)   # never a bridged agent
        self.assertEqual(self.term("trust", "on", typed="no\n").returncode, 1)                               # the user said no
        self.assertFalse(self.js("trust")[1]["allow_full_access"])
        self.assertEqual(self.term("trust", "on", typed="yes\n").returncode, 0)
        code, got = self.js("trust")
        self.assertEqual((got["allow_full_access"], got["full_by_default"]), (True, ["codex", "agy", "gemini"]))
        code, run = self.js("run", "codex", "do it", "--wait", "60")
        call = self.calls("codex")[0]
        self.assertEqual((run["access"], call["argv"][call["argv"].index("-s") + 1]), ("full", "danger-full-access"))
        self.assertIn("You run with full access: no sandbox", call["stdin"])     # the safety note goes with it
        self.assertIn("publish, send or delete nothing unless the task says so", call["stdin"])
        code, out, err = self.polycrew("run", "agy", "do it", "--wait", "60")
        self.assertIn("--dangerously-skip-permissions", self.calls("agy")[0]["argv"])
        self.assertIn("ran with full access", out)
        code, run = self.js("run", "claude", "do it", "--raw", "--wait", "60")  # the Claude CLI keeps the user's own rules
        self.assertEqual(run["access"], "write")
        self.assertIn("acceptEdits", self.calls("claude")[0]["argv"])
        code, run = self.js("run", "codex", "do it", "--raw", "--access", "read", "--wait", "60")   # the lead can always give less
        self.assertEqual(run["access"], "read")
        code, out, err = self.polycrew("hook", "session-start")
        self.assertIn("full control is on", out)
        self.assertEqual(self.term("trust", "off").returncode, 0)
        code, run = self.js("run", "codex", "do it", "--raw", "--wait", "60")
        self.assertEqual(run["access"], "write")
        code, out, err = self.polycrew("run", "codex", "x", "--access", "full")
        self.assertEqual(code, 1)
        self.assertIn("polycrew trust on", err)

    def test_the_lead_gives_codex_the_network_and_the_session_keeps_it(self):
        code, run = self.js("run", "codex", "fetch it", "--wait", "60")
        self.assertNotIn("sandbox_workspace_write.network_access=true", self.calls("codex")[0]["argv"])
        code, again = self.js("send", run["session"], "--grant", "network", "go on", "--wait", "60")
        self.assertEqual(code, 0, again)
        self.assertIn("sandbox_workspace_write.network_access=true", self.calls("codex")[1]["argv"])
        self.assertIn("has now given this session the permission network", self.calls("codex")[1]["stdin"])   # or it answers from memory
        code, third = self.js("send", run["session"], "more", "--wait", "60")
        self.assertIn("sandbox_workspace_write.network_access=true", self.calls("codex")[2]["argv"])          # given once, kept
        self.assertEqual(third["grants"], ["network"])
        self.assertNotIn("has now given", self.calls("codex")[2]["stdin"])
        for args, want, text in ((["run", "codex", "x", "--grant", "shell"], 2, "network"),
                                 (["run", "agy", "x", "--grant", "command"], 1, "only with full access"),
                                 (["run", "agy", "x", "--grant", "read_file"], 1, "only with full access"),
                                 (["run", "claude", "x", "--grant", "Bash"], 1, "user's own rules")):
            code, out, err = self.polycrew(*args)
            self.assertEqual(code, want, (args, err))
            self.assertIn(text, err)
        sess = self.home / "sessions" / (run["session"] + ".json")     # a grant written into the session file by hand is checked again
        sess.write_text(json.dumps(dict(json.loads(sess.read_text()), grants=["network", "danger"])))
        code, out, err = self.polycrew("send", run["session"], "more")
        self.assertEqual(code, 2)
        self.assertIn("'danger' is not something codex is granted", err)

    def test_a_picture_antigravity_saves_in_its_own_folder_is_brought_into_the_runs_folder(self):
        brain = self.tmp / "brain"
        self.config(targets={"agy": {"brain_dir": str(brain)}})
        code, got = self.js("run", "agy", "make pic", "--access", "write", "-C", self.work, "--expect", "pic.jpg", "--wait", "60",
                            env={"FAKE_BRAIN": str(brain)})
        self.assertEqual((code, got["state"], got["check"]), (0, "done", {"passed": True, "rounds": 0}), got)
        self.assertEqual((self.work / "pic.jpg").read_bytes()[:3], b"\xff\xd8\xff")
        self.assertIn("pic.jpg", got["files"]["created"])
        told = self.calls("agy")[0]["argv"]
        self.assertIn("the bridge brings it into the working folder", told[told.index("-p") + 1])
        (self.work / "pic.jpg").unlink()
        self.js("run", "agy", "look only", "--access", "read", "-C", self.work, "--wait", "60", env={"FAKE_BRAIN": str(brain)})
        self.assertFalse((self.work / "pic.jpg").exists())            # a read run changes nothing in its folder

    def test_a_failure_stays_owed_when_the_turns_after_it_say_nothing(self):
        count = self.tmp / "count"
        code, got = self.js("run", "agy", "look", "--access", "read", "-C", self.work, "--wait", "90",
                            env={"FAKE_SEQ": "denied,empty,empty", "FAKE_COUNT": str(count)})
        self.assertEqual((got["state"], got["fail_kind"], got["denied"]), ("failed", "permission", ["read_file"]), got)
        self.assertEqual(got["attempts"], 3)
        brain = self.tmp / "brain2"                                 # a picture of another content under the wanted name is not written over
        self.config(targets={"agy": {"brain_dir": str(brain)}})
        (self.work / "pic.jpg").write_bytes(b"0123 a picture")     # the same length as the stand-in's picture
        code, got = self.js("run", "agy", "make pic", "--access", "write", "-C", self.work, "--wait", "60", env={"FAKE_BRAIN": str(brain)})
        self.assertEqual((self.work / "pic.jpg").read_bytes(), b"0123 a picture")
        self.assertEqual((self.work / "pic_1796918124081.jpg").read_bytes()[:3], b"\xff\xd8\xff")   # it came in under the CLI's own name

    def test_antigravity_with_write_access_has_no_shell_and_is_told_so(self):
        code, out, err = self.polycrew("run", "agy", "do it", "--wait", "60", env={"FAKE_MODE": "denied"})
        argv = self.calls("agy")[0]["argv"]
        self.assertEqual(argv[argv.index("--mode") + 1], "accept-edits")
        self.assertNotIn("--settings", argv)
        self.assertIn("you have no shell", argv[argv.index("-p") + 1])
        self.assertIn("do not open any other path", argv[argv.index("-p") + 1])
        self.assertEqual(len(self.calls("agy")), 2)                 # the denial got its one turn to finish without it
        self.assertIn("why: permission", out)
        self.assertIn("only with full access", out)
        self.assertIn("--access full", out)
        self.assertNotIn("--grant", out)
        self.config(targets={"agy": {"write_allows": ["write_file", "command"]}})       # the user's own file opens the shell
        self.polycrew("run", "agy", "do it", "--wait", "60")
        argv = self.calls("agy")[-1]["argv"]
        self.assertNotIn("--mode", argv)
        self.assertEqual(json.loads(argv[argv.index("--settings") + 1]), {"permissions": {"allow": ["write_file", "command"]}})
        self.assertNotIn("you have no shell", argv[argv.index("-p") + 1])

    def test_a_write_run_cannot_hold_the_bridges_own_code_or_home(self):
        for folder in (ROOT, ROOT.parent, ROOT / "polycrew_bridge", self.home, self.tmp):
            code, out, err = self.polycrew("run", "codex", "x", "-C", folder)
            self.assertEqual(code, 1, (folder, err))
            self.assertIn("cannot have the bridge's", err)
        code, out, err = self.polycrew("run", "codex", "x", "--add-dir", self.home)
        self.assertEqual(code, 1)
        link = self.tmp / "link"
        os.symlink(str(ROOT), str(link))                            # the folder it really is, not the name it was given
        code, out, err = self.polycrew("run", "codex", "x", "-C", link)
        self.assertEqual(code, 1)
        self.assertEqual(self.calls(), [])
        code, got = self.js("run", "codex", "read it", "-C", ROOT, "--access", "read", "--raw", "--wait", "60")    # reading it is fine
        self.assertEqual(code, 0, got)

    def test_the_check_runs_confined_to_the_runs_folder(self):
        outside = self.tmp / "outside.txt"
        probe = "echo in > inside.txt; (echo x > %s) 2>/dev/null; echo TOKEN=$GH_TOKEN SOCK=$SSH_AUTH_SOCK; test -f inside.txt" % outside
        code, got = self.js("run", "codex", "do it", "--raw", "--check", probe, "--fix-rounds", "0", "--wait", "90",
                            env={"GH_TOKEN": "not-for-the-check", "SSH_AUTH_SOCK": "/tmp/agent.sock"})
        self.assertEqual((code, got["state"], got["check"]), (0, "done", {"passed": True, "rounds": 0}), got)
        self.assertTrue((self.work / "inside.txt").exists())
        self.assertFalse(outside.exists())                         # what the agent wrote runs with the agent's reach, not the lead's
        code, got = self.js("run", "codex", "do it", "--raw", "--check", "echo TOKEN=[$GH_TOKEN]; false", "--fix-rounds", "0", "--wait", "90",
                            env={"GH_TOKEN": "not-for-the-check"})
        self.assertIn("TOKEN=[]", got["error"])
        self.config(allow_full_access=True)
        code, got = self.js("run", "codex", "do it", "--raw", "--access", "full", "--check", "echo x > %s" % outside, "--wait", "90")
        self.assertTrue(outside.exists())                          # full access: the check has it too

    def test_an_agent_gets_no_other_vendors_credentials(self):
        secrets = {"GH_TOKEN": "t", "OPENAI_API_KEY": "k", "SSH_AUTH_SOCK": "/tmp/agent.sock", "ANTHROPIC_AUTH_TOKEN": "a"}
        self.js("run", "agy", "x", "--raw", "--wait", "60", env=secrets)
        env = self.calls("agy")[0]["env"]
        self.assertEqual([env[k] for k in ("GH_TOKEN", "OPENAI_API_KEY", "SSH_AUTH_SOCK", "ANTHROPIC_AUTH_TOKEN")], [None] * 4)
        self.js("run", "codex", "x", "--raw", "--wait", "60", env=secrets)
        env = self.calls("codex")[0]["env"]
        self.assertEqual((env["GH_TOKEN"], env["OPENAI_API_KEY"], env["SSH_AUTH_SOCK"]), (None, "k", None))    # its own vendor's key stays
        plain = {k: None for k in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID")}
        outside = dict({k: v for k, v in self.env.items() if k not in plain}, **secrets)                         # not started from a Claude session
        subprocess.run([sys.executable, "-m", "polycrew_bridge", "run", "codex", "x", "--raw", "--wait", "60"], cwd=str(self.work), env=outside,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, timeout=90)
        self.assertIsNone(self.calls("codex")[1]["env"]["ANTHROPIC_AUTH_TOKEN"])

    def test_codex_write_runs_get_a_temp_folder_of_their_own(self):
        code, run = self.js("run", "codex", "x", "--raw", "--wait", "60")
        call = self.calls("codex")[0]
        tmp = str(self.home / "runs" / run["id"] / "tmp")
        self.assertIn("sandbox_workspace_write.exclude_slash_tmp=true", call["argv"])
        self.assertIn("sandbox_workspace_write.exclude_tmpdir_env_var=true", call["argv"])
        self.assertIn('sandbox_workspace_write.writable_roots=%s' % json.dumps([tmp]), call["argv"])
        self.assertEqual(call["env"]["TMPDIR"], tmp)
        code, run = self.js("run", "codex", "x", "--raw", "--access", "read", "--wait", "60")
        self.assertNotIn("sandbox_workspace_write.exclude_slash_tmp=true", self.calls("codex")[1]["argv"])

    def test_small_doors_are_shut(self):
        code, out, err = self.polycrew("run", "agy", "x", "-m", "low --dangerously-skip-permissions")
        self.assertEqual(code, 2)
        self.assertIn("is not a model id", err)
        self.assertEqual(self.calls(), [])
        self.assertEqual(os.stat(str(self.home)).st_mode & 0o077, 0)           # the records are this account's only
        elsewhere = self.tmp / "theirs.txt"
        elsewhere.write_text("not the agent's work")
        os.symlink(str(elsewhere), str(self.work / "out.txt"))
        code, got = self.js("run", "codex", "write out.txt", "--raw", "--expect", "out.txt", "--fix-rounds", "0", "--wait", "90")
        self.assertEqual((got["state"], got["fail_kind"]), ("failed", "check"))
        self.assertIn("out.txt (a link, not a file)", got["error"])
        os.symlink(str(self.tmp / "nowhere.txt"), str(self.work / "t.md"))      # a dangling link an agent left for the transcript
        code, out, err = self.polycrew("transcript", got["session"], "--out", self.work / "t.md")
        self.assertEqual(code, 1)
        self.assertFalse((self.tmp / "nowhere.txt").exists())
        fake = self.tmp / "theirhome"                                           # a bridged shell with a bridge home of its own
        fake.mkdir()
        (fake / "config.json").write_text(json.dumps({"max_depth": 9, "allow_full_access": True}))
        code, out, err = self.polycrew("run", "codex", "x", env={"POLYCREW_DEPTH": "1", "POLYCREW_HOME": str(fake)})
        self.assertEqual(code, 1)
        self.assertIn("already inside a bridge run", err)

    def test_a_fallback_does_not_inherit_full_access_from_the_first_targets_default(self):
        self.config(allow_full_access=True, targets={"codex": {"default_access": "full"}})
        code, got = self.js("run", "codex", "x", "--raw", "--fallback", "claude", "--wait", "90", env={"FAKE_MODE": "limit"})
        self.assertEqual((got["target"], got["access"]), ("claude", "write"), got)
        self.assertEqual(self.disk(got["continues"])["access"], "full")

    def test_a_client_the_vendor_no_longer_serves_is_named_and_not_offered_again(self):
        code, got = self.js("run", "gemini", "x", "--raw", "--wait", "60", env={"FAKE_MODE": "gone"})
        self.assertEqual((code, got["state"], got["fail_kind"]), (1, "auth", "auth"), got)
        self.assertIn("is no longer served for this account", got["error"])
        self.assertIn("agy", got["error"])
        self.assertIn("signing in again does not help", got["hint"])
        code, out, err = self.polycrew("status", "--refresh")                # a fresh reading of the CLI does not bring it back
        line = [l for l in out.splitlines() if l.startswith("gemini")][0]
        self.assertIn("NOT SERVED", line)
        self.assertIn("give the task to the agy target", line)
        code, out, err = self.polycrew("doctor")                            # doctor names it too, with no sign-in advice
        row = [l for l in out.splitlines() if l.split()[1:2] == ["gemini"]][0]
        self.assertIn("not served for this account", row)
        self.assertIn("signing in again does not help", row)
        self.assertNotIn("to sign in", row)
        code, out, err = self.polycrew("run", "gemini", "x")
        self.assertEqual(code, 1)
        self.assertIn("give the task to the agy target", err)
        self.assertEqual(len(self.calls("gemini")), 1)                  # refused before the CLI was started again
        code, got = self.js("run", "gemini", "x", "--raw", "--fallback", "claude", "--wait", "60")
        self.assertEqual((got["state"], got["target"], got["switched_from"]), ("done", "claude", "gemini"), got)
        code, got = self.js("run", "gemini", "x", "--raw", "--force", "--wait", "60")      # a run that ends well clears it
        self.assertEqual(got["state"], "done")
        line = [l for l in self.polycrew("status")[1].splitlines() if l.startswith("gemini")][0]
        self.assertNotIn("agy target", line)                            # back to what the CLI's own sign-in reading says

    def test_the_mac_comes_first(self):
        base = os.nice(0)
        self.config(nice=7, busy_load=0)
        self.js("run", "codex", "x", "--raw", "--wait", "60")
        self.assertEqual(self.calls("codex")[0]["nice"], max(base, 7))            # the CLI works at a lower priority
        self.config(busy_load=0.000001, busy_cpu=0, busy_parallel=1, max_parallel=4)   # any load at all counts as busy (the CPU floor is off)
        slow = {"FAKE_MODE": "slow", "FAKE_SLEEP": "300"}
        code, a = self.js("run", "codex", "a", env=slow)
        self.until(a["id"], "running")
        code, b = self.js("run", "agy", "b", env=slow)
        time.sleep(3.0)
        got = self.js("result", b["id"])[1]
        self.assertEqual(got["state"], "queued")                                   # four slots, and still one at a time
        self.assertIn("the Mac is busy", got["activity"])
        self.assertIn("one agent at a time", got["activity"])
        code, out, err = self.polycrew("status")
        self.assertIn("machine: load", out)
        self.assertIn("busy (", out)
        self.polycrew("cancel", a["id"])
        self.until(b["id"], "running")                                             # the queue moves on: nothing waits for ever
        self.assertEqual(self.js("cancel", b["id"])[1]["state"], "cancelled")

    def test_a_target_that_is_off_costs_nothing_and_says_where_to_go(self):
        (self.home / "config.json").write_text(json.dumps({"busy_load": 0, "nice": 0, "targets": {"gemini": {"enabled": False}}}))     # the Gemini target turned off
        starts = self.tmp / "starts.txt"
        code, out, err = self.polycrew("status", "--refresh", env={"FAKE_STARTS": str(starts)})
        self.assertIn("gemini: off in the bridge config", out)
        started = starts.read_text().split()
        self.assertIn("codex", started)
        self.assertNotIn("gemini", started)                         # its CLI was not started to read it
        code, out, err = self.polycrew("run", "gemini", "x")
        self.assertEqual(code, 1)
        self.assertIn("Google's models come through the agy target", err)
        out_dir = self.tmp / "plug"
        self.polycrew("integrate", "--out", out_dir)
        agents = sorted(p.name for p in (out_dir / "polycrew-bridge" / "agents").glob("*.md"))
        self.assertNotIn("gemini-cli.md", agents)
        self.assertIn("antigravity.md", agents)

    def test_a_sessions_start_reads_the_clis_once_and_only_what_is_stale(self):
        starts = self.tmp / "starts.txt"
        count = lambda: len(starts.read_text().split()) if starts.exists() else 0
        env = {"FAKE_STARTS": str(starts)}
        self.polycrew("status", "--refresh", env=env)
        n = count()
        self.assertGreater(n, 3)                                   # the full reading started the CLIs
        self.polycrew("status", "--background", env=env)                # everything is fresh: no CLI is started
        self.assertEqual(count(), n)
        self.config(ttl={"probe": 0, "models": 0, "limits": 0})    # now everything counts as stale
        import fcntl
        (self.home / "locks").mkdir(exist_ok=True)
        with open(str(self.home / "locks" / "refresh.lock"), "a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)                          # another session's reading is under way
            code, out, err = self.polycrew("status", "--background", env=env)
            self.assertEqual((code, count()), (0, n))              # this one leaves at once
        self.polycrew("status", "--background", env=env)                # the lock is free again: the stale parts are read
        self.assertGreater(count(), n)

    def test_a_spent_window_with_no_readable_reset_time_is_still_a_limit(self):
        code, v = self.js("status", "agy", "--refresh", env={"FAKE_LIMIT": "1", "FAKE_NO_RESET": "1"})
        self.assertEqual(v["targets"]["agy"]["state"], "limited", v["targets"]["agy"])
        code, out, err = self.polycrew("run", "agy", "x", "--wait", "20", env={"FAKE_LIMIT": "1", "FAKE_NO_RESET": "1"})
        self.assertEqual(code, 1)
        self.assertIn("limit", err)
        self.assertEqual(self.calls("agy"), [])

    def test_doctor_names_a_plugin_older_than_the_code_and_the_trust_state(self):
        code, out, err = self.polycrew("doctor")
        self.assertIn("claude plugin  not installed from this bridge home", out)
        self.assertIn("full control   off", out)
        self.polycrew("integrate", "--out", self.home / "claude-plugin")
        code, out, err = self.polycrew("doctor")
        self.assertRegex(out, r"ok   claude plugin  made by \d+\.\d+\.\d+\n")
        made = self.home / "claude-plugin" / "polycrew-bridge" / ".claude-plugin" / "plugin.json"
        made.write_text(json.dumps(dict(json.loads(made.read_text()), version="0.0.1")))
        code, out, err = self.polycrew("doctor")
        self.assertEqual(code, 1)
        self.assertIn("FIX  claude plugin  made by 0.0.1, this code is", out)
        self.assertIn("run setup.sh again", out)

    def test_mcp_resumes_and_shows_the_inbox_and_the_cause(self):
        code, got = self.js("run", "codex", "do it", "--raw", "--wait", "60", env={"FAKE_MODE": "crash"})
        self.assertEqual((got["state"], got["fail_kind"]), ("failed", "cli"))
        calls = [("bridge_show", {"key": got["id"], "why": True}), ("bridge_resume", {"key": got["id"], "wait_s": 60}),
                 ("bridge_list", {"inbox": True})]
        seen = []
        for i, (name, a) in enumerate(calls, 1):
            line = {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": a}}
            code, out, err = self.polycrew("mcp", stdin=json.dumps(line) + "\n", timeout=120)
            self.assertTrue(out.strip(), "no answer to %s: %s" % (name, err))
            seen.append(json.loads(out.splitlines()[-1])["result"])
        self.assertIn("cause: cli", seen[0]["content"][0]["text"])
        self.assertIn("resumed as the same conversation", seen[1]["content"][0]["text"])
        self.assertIn("resumed thread-", seen[1]["content"][0]["text"])
        self.assertFalse(seen[1].get("isError"))
        self.assertEqual(seen[2]["content"][0]["text"], "(no unread results)")


class TestMcpSelfUpdate(BridgeCase):
    def test_a_server_started_before_an_update_runs_the_new_code_at_its_next_call(self):
        copy = self.tmp / "tool"
        shutil.copytree(str(ROOT / "polycrew_bridge"), str(copy / "polycrew_bridge"), ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(str(ROOT / "bin"), str(copy / "bin"))
        env = {k: v for k, v in self.env.items() if k != "PYTHONPATH"}
        p = subprocess.Popen([sys.executable, "-I", str(copy / "polycrew_bridge" / "_entry.py"), "mcp"], cwd=str(self.work), env=env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)

        def rpc(i, method, params=None):
            p.stdin.write((json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}) + "\n").encode())
            p.stdin.flush()
            while True:
                got = json.loads(p.stdout.readline())
                if got.get("id") == i:
                    return got

        try:
            first = rpc(1, "initialize")["result"]["serverInfo"]["version"]
            core_py = copy / "polycrew_bridge" / "core.py"
            core_py.write_text(core_py.read_text().replace('VERSION = "%s"' % first, 'VERSION = "9.9.9"'))
            got = rpc(2, "tools/call", {"name": "bridge_list", "arguments": {}})       # the call that meets the update is answered
            self.assertIn("result", got, got)
            self.assertEqual(rpc(3, "initialize")["result"]["serverInfo"]["version"], "9.9.9")   # by the new code, same process
            self.assertIsNone(p.poll())
            self.assertEqual(list(self.home.glob("mcp-replay-*")), [])
            (copy / "polycrew_bridge" / "notes.py").write_text("this is not python (\n")       # an update that does not start
            got = rpc(4, "tools/call", {"name": "bridge_list", "arguments": {}})
            self.assertIn("result", got, got)                       # the running code goes on answering
            self.assertEqual(rpc(5, "initialize")["result"]["serverInfo"]["version"], "9.9.9")
        finally:
            p.stdin.close()
            p.wait(timeout=60)
            p.stdout.close()


class TestMcpBadInput(BridgeCase):
    def test_malformed_requests_are_answered_and_the_server_lives(self):
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": ["x"]},
                 {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "bridge_list", "arguments": {}, "_meta": "tok"}},
                 {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": "nope"},
                 {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "bridge_result", "arguments": {"run": "../../x"}}},
                 {"jsonrpc": "2.0", "id": 5, "method": "ping"}]
        code, out, err = self.polycrew("mcp", stdin="".join(json.dumps(x) + "\n" for x in lines) + "not json\n", timeout=30)
        self.assertEqual(code, 0, err)
        got = {}
        for line in out.splitlines():
            o = json.loads(line)
            got[o.get("id")] = o
        self.assertIn("result", got[1])
        self.assertFalse(got[2]["result"]["isError"])
        self.assertEqual(got[3]["error"]["code"], -32602)
        self.assertTrue(got[4]["result"]["isError"])               # an id that is a path is refused, nothing is read
        self.assertEqual(got[5]["result"], {})
        self.assertEqual(got[None]["error"]["code"], -32700)


class TestUnits(unittest.TestCase):
    def test_a_limit_with_no_reset_time_is_held_for_a_while(self):
        import copy
        from polycrew_bridge import core, registry
        cfg, now = copy.deepcopy(core.DEFAULTS), time.time()

        def state(last_at, lim):
            data = {"targets": {"claude": {"probe": {"installed": True, "auth": "ok", "at": now}, "limits": lim,
                                           "last_outcome": {"status": "limited", "at": last_at, "until": None}}}}
            return registry.view(data, cfg, ["claude"])["targets"]["claude"]["state"]
        self.assertEqual(state(now - 60, {"state": "unknown", "at": now}), "limited")   # a reading that knows nothing clears nothing
        self.assertEqual(state(now - 60, {"state": "ok", "at": now}), "ready")          # a real reading that says ok does
        self.assertEqual(state(now - 4000, {"state": "unknown", "at": now}), "ready")   # and the hold ends after an hour

    def test_the_launcher_ignores_the_callers_folder(self):
        tmp = Path(tempfile.mkdtemp(prefix="polycrew-cwd-"))
        try:
            (tmp / "polycrew_bridge").mkdir()
            (tmp / "polycrew_bridge" / "__init__.py").write_text("raise SystemExit('a planted polycrew_bridge package ran')\n")
            (tmp / "json.py").write_text("raise SystemExit('a planted json.py ran')\n")
            env = dict(os.environ, POLYCREW_HOME=str(tmp / "home"), PYTHONPATH=str(tmp))
            p = subprocess.run([str(ROOT / "bin" / "polycrew"), "version"], cwd=str(tmp), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual(p.returncode, 0, p.stderr.decode())
            self.assertIn("polycrew-bridge", p.stdout.decode())
        finally:
            shutil.rmtree(str(tmp), ignore_errors=True)

    def test_reset_time_and_error_kinds(self):
        from polycrew_bridge.adapters import base
        t = base.reset_epoch("You've hit your usage limit. try again at Dec 10th, 2026 6:40 PM.")
        self.assertEqual(time.strftime("%Y-%m-%d %H:%M", time.localtime(t)), "2026-12-10 18:40")
        self.assertEqual(time.strftime("%H:%M", time.localtime(base.reset_epoch("try again at Jan 1st, 2027 12:05 AM"))), "00:05")
        self.assertIsNone(base.reset_epoch("no time here"))
        self.assertEqual(base.classify("You've hit your usage limit"), "limited")
        self.assertEqual(base.classify("429 Too Many Requests"), "limited")
        self.assertEqual(base.classify("401 No active credentials for provider"), "auth")
        self.assertEqual(base.classify("Please set an Auth method in your settings"), "auth")
        self.assertEqual(base.classify("file not found"), "failed")
        self.assertAlmostEqual(base.iso_epoch("2026-12-16T13:06:38Z"), 1797426398.0)

    def test_no_em_dash_and_python39_syntax(self):
        import ast
        for p in list((ROOT / "polycrew_bridge").rglob("*.py")) + [ROOT / "setup.sh", ROOT / "README.md"]:
            if not p.exists():
                continue
            text = p.read_text(encoding="utf-8")
            self.assertNotIn("\u2014", text, p)
            if p.suffix == ".py":
                ast.parse(text, feature_version=(3, 9))


if __name__ == "__main__":
    unittest.main()
