"""Regression tests with the bridge's isolated home and stand-in CLIs."""
import json
import os
import select
import subprocess
import sys
import time
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from polycrew_bridge import core, mcp_server, runs, view, worker
from polycrew_bridge.adapters.agy import Agy
from tests.test_bridge import BridgeCase


class TestFixes05(BridgeCase):
    def setUp(self):
        super().setUp()
        self.env["FAKE_COUNT"] = str(self.tmp / "count")
        self.config(retry_wait_s=[0], net_wait_max_s=0, limit_margin_s=0)

    def schema(self):
        path = self.work / "schema.json"
        path.write_text(json.dumps({"type": "object", "required": ["count"], "properties": {"count": {"type": "integer"}}}))
        return path

    def disk(self, rid):
        return json.loads((self.home / "runs" / rid / "run.json").read_text())

    def staged_run(self, **req):
        launch = SimpleNamespace(Popen=lambda *unused, **kwargs: SimpleNamespace(pid=os.getpid()), DEVNULL=subprocess.DEVNULL)
        with patch.object(runs, "subprocess", launch):
            return runs.start(dict({"target": "codex", "cwd": str(self.work), "prompt": "do it", "raw": True}, **req))

    def test_agy_collects_two_pictures(self):
        brain = self.tmp / "brain"
        conversation = brain / "conv-pictures"
        conversation.mkdir(parents=True)
        for name in ("first", "second"):
            (conversation / (name + "_1796918124081.jpg")).write_bytes(name.encode())
        ad = Agy({"targets": {"agy": {"brain_dir": str(brain)}}})
        got = ad.collect({"access": "write", "cwd": str(self.work)}, conversation.name, time.time())
        self.assertEqual(got, ["first.jpg", "second.jpg"])
        for name in got:
            self.assertEqual((self.work / name).read_bytes(), name.split(".")[0].encode())

    def test_codex_empty_fix_attempt_does_not_reuse_the_old_answer(self):
        code, result = self.js("run", "codex", "old answer", "--schema", self.schema(), "--raw", "--wait", "30",
                               env={"FAKE_SEQ": "ok,empty,empty"})
        self.assertEqual((code, result["state"], result["tries"]), (1, "failed", ["schema", "empty", "empty"]), result)
        paths = [r["argv"][r["argv"].index("-o") + 1] for r in self.calls("codex")]
        self.assertEqual(len(set(paths)), 3)

    def test_capacity_503_does_not_set_a_registry_limit(self):
        self.js("status", "codex", "--refresh")
        code, result = self.js("run", "codex", "test", "--raw", "--retries", "0", "--wait", "30", env={"FAKE_MODE": "capacity"})
        self.assertEqual((code, result["state"]), (1, "failed"), result)
        self.assertEqual(self.js("status", "codex")[1]["targets"]["codex"]["state"], "ready")
        self.assertEqual(self.js("run", "codex", "try again", "--raw", "--wait", "30")[0], 0)

    def test_agy_limit_applies_to_the_models_group(self):
        self.config(auto_order=["agy", "codex"], targets={"agy": {"default_model": "gemini-4-neon-low"}})
        env = {"FAKE_MODE": "groups"}
        target = self.js("status", "agy", "--refresh", env=env)[1]["targets"]["agy"]
        self.assertEqual(target["state"], "ready")
        self.assertEqual({g: v["state"] for g, v in target["limits"]["groups"].items()}, {"Gemini": "limited", "Claude": "ok"})
        code, _, err = self.polycrew("run", "agy", "test", "--raw", "-m", "gemini-4-neon-low", env=env)
        self.assertEqual(code, 1)
        self.assertIn("usage limit until", err)
        self.assertEqual(self.calls("agy"), [])
        self.assertEqual(self.js("pick", env=env)[1]["target"], "codex")
        for model in ("claude-sonnet-5", "unmapped-model"):
            code, result = self.js("run", "auto", "test", "--raw", "-m", model, "--kind", "other", "--wait", "30", env=env)   # auto goes by kind since 0.5; `other` follows auto_order
            self.assertEqual((code, result["target"]), (0, "agy"), result)
        self.assertEqual(self.js("status", "agy", "--refresh", env={"FAKE_MODE": "all_groups"})[1]["targets"]["agy"]["state"], "limited")

    def test_agy_runtime_limit_keeps_other_groups_available(self):
        self.js("status", "agy", "--refresh", env={"FAKE_MODE": "groups"})
        code, got = self.js("run", "agy", "test", "--raw", "-m", "gemini-4-neon-low", "--force", "--wait", "30",
                            env={"FAKE_SEQ": "agy_limit"})
        self.assertEqual((code, got["state"]), (1, "limited"), got)
        ready = self.js("run", "agy", "test", "--raw", "-m", "claude-sonnet-5", "--wait", "30")
        self.assertEqual(ready[0], 0, ready[1])

    def test_fallback_preserves_files_images_and_schema(self):
        image, attachment, context = [self.tmp / name for name in ("picture.png", "attachment.txt", "context.txt")]
        for p in (image, attachment, context):
            p.write_bytes(p.name.encode())
        schema = self.schema()
        for before in (False, True):
            with self.subTest(before=before):
                if before:
                    self.js("status", "codex", "--refresh", env={"FAKE_LIMIT": "1"})
                env = {"FAKE_SEQ": "json" if before else "limit,json", "FAKE_JSON": '{"count": 3}',
                       "FAKE_COUNT": str(self.tmp / ("before" if before else "during"))}
                code, run = self.js("run", "codex", "do the task", "--raw", "-e", "ultra", "--fallback", "agy:gem-test-low",
                                    "--attach", attachment, "--image", image, "--file", context, "--schema", schema, "--wait", "30", env=env)
                self.assertEqual((code, run["target"], run["check"]["passed"]), (0, "agy", True), run)
                argv = self.calls("agy")[-1]["argv"]
                self.assertNotIn("--effort", argv)
                self.assertEqual(argv[argv.index("--json-schema") + 1], str(schema))
                prompt = argv[argv.index("-p") + 1]
                self.assertEqual(prompt.count("Context files (read these first):"), 1)
                self.assertIn(str(context), prompt)
                self.assertEqual(prompt.count("Attached files ("), 1)
                saved = self.disk(run["id"])
                self.assertEqual({os.path.basename(p).split("-", 1)[1] for p in saved["attached"]}, {image.name, attachment.name})
                for p in saved["attached"]:
                    with open(p, "rb") as f:
                        self.assertEqual(f.read(), os.path.basename(p).split("-", 1)[1].encode())

    def test_fallback_can_use_a_native_image_and_keeps_supported_effort(self):
        picture = self.work / "p.png"
        outside = self.tmp / "outside.txt"
        picture.write_bytes(b"picture")
        outside.write_bytes(b"attachment")
        code, run = self.js("run", "agy", "test", "--raw", "-e", "medium", "--image", picture, "--attach", outside,
                            "--fallback", "codex", "--wait", "30", env={"FAKE_SEQ": "agy_limit,ok"})
        self.assertEqual((code, run["target"]), (0, "codex"), run)
        argv = self.calls("codex")[-1]["argv"]
        self.assertEqual(argv[argv.index("-i") + 1], str(picture))
        self.assertIn('model_reasoning_effort="medium"', argv)
        saved = self.disk(run["id"])
        self.assertEqual(len(saved["attached"]), 1)
        self.assertFalse(saved["add_dirs"])
        with open(saved["attached"][0], "rb") as f:
            self.assertEqual(f.read(), b"attachment")

    def test_resume_keeps_the_schema(self):
        schema = self.schema()
        code, failed = self.js("run", "codex", "test", "--raw", "--schema", schema, "--wait", "30", env={"FAKE_MODE": "crash"})
        self.assertEqual(code, 1)
        code, resumed = self.js("resume", failed["id"], "--wait", "30", env={"FAKE_MODE": "json", "FAKE_JSON": '{"count": 7}'})
        self.assertEqual((code, resumed["check"]), (0, {"passed": True, "rounds": 0}), resumed)
        argv = self.calls("codex")[-1]["argv"]
        self.assertEqual(argv[argv.index("--output-schema") + 1], str(schema))

    def test_slot_reacquisition_checks_memory_and_busy_parallel(self):
        env = dict(self.env, FAKE_SEQ="limit_soon,ok", FAKE_RESET_IN="1")
        self.config(max_parallel=2, busy_parallel=1, mem_hold_s=30, limit_margin_s=0)
        normal = {"busy": False}
        critical = {"busy": True, "critical": True, "why": "memory pressure critical"}
        busy = {"busy": True, "critical": False, "why": "load"}
        seen = []
        locked = core.locked

        @contextmanager
        def lock(name, wait=True):
            if name.startswith("slot-"):
                seen.append(name)
                if name == "slot-0" and len(seen) > 1:
                    yield None
                    return
            with locked(name, wait=wait) as f:
                yield f

        with patch.dict(os.environ, env, clear=True):
            run = self.staged_run(target="claude", on_limit="wait")
            with patch.object(core, "machine", side_effect=[normal, critical, busy, normal]) as machine, \
                    patch.object(core, "locked", side_effect=lock), patch.object(worker.signal, "signal"):
                worker.main(run["id"])
        ended = self.disk(run["id"])
        self.assertEqual((ended["state"], ended["tries"]), ("done", ["limit"]), ended)
        # the first take; under critical pressure nothing is tried; busy with one slot allowed: both are looked at, slot-0
        # is held by another run, so none is taken; then the Mac is calm and the free slot-1 is taken
        self.assertEqual(seen, ["slot-0", "slot-0", "slot-1", "slot-0", "slot-1"])
        self.assertEqual(machine.call_count, 4)

    def test_memory_pressure_with_cpu_throttling_disabled(self):
        for level in (2, 4):
            with self.subTest(level=level), patch.object(core.subprocess, "run", return_value=SimpleNamespace(stdout=str(level).encode())), \
                    patch.object(core, "_MACHINE", {}):
                reading = core.machine({"busy_load": 0})
                self.assertTrue(reading["busy"])
                self.assertEqual(reading["critical"], level == 4)
                self.assertIn("memory pressure", reading["why"])

    def test_schema_rejects_wrong_document_and_field_types(self):
        schema = self.schema()
        for answer, error in (("[]", "must be object"), ('{"count":"3"}', ".count must be integer"), ('{"count":true}', "got boolean")):
            with self.subTest(answer=answer):
                code, result = self.js("run", "codex", "test", "--raw", "--schema", schema, "--fix-rounds", "0", "--wait", "30",
                                       env={"FAKE_MODE": "json", "FAKE_JSON": answer})
                self.assertEqual((code, result["state"], result["check"]["what"]), (1, "failed", "schema"), result)
                self.assertIn(error, result["error"])

    def test_prepare_refuses_invalid_schema_before_launch(self):
        schema = self.schema()
        schema.write_text("{bad json")
        code, _, err = self.polycrew("run", "codex", "test", "--schema", schema)
        self.assertEqual(code, 2)
        self.assertIn("is not a readable JSON Schema", err)
        self.assertEqual(self.calls("codex"), [])
        self.assertEqual(list((self.home / "runs").glob("r-*")), [])

    def test_watch_reads_each_complete_event_once(self):
        log = self.work / "events.jsonl"
        first = '{"text":"first"}\n'
        second = '{"text":"caf\u00e9"}\n'
        log.write_bytes(first.encode())
        chunks = iter([second.encode()[:-3], second.encode()[-3:]])

        def append(_poll):
            with log.open("ab") as f:
                f.write(next(chunks))

        rows = [{"state": s} for s in ("running", "running", "done")]
        got = []
        with patch.object(view.runs, "run_dir", return_value=self.work), patch.object(view.runs, "load", side_effect=rows), \
                patch.object(view.runs, "_reap", side_effect=lambda r: r), patch.object(view.time, "sleep", side_effect=append), \
                patch.object(view.json, "loads", wraps=json.loads) as parse:
            view.watch("r-0001", got.append, lambda e: e["text"])
        self.assertEqual(got, ["first", "caf\u00e9"])
        self.assertEqual([call.args[0] for call in parse.call_args_list], [first, second])

    def test_warm_registry_snapshot_leaves_file_and_timestamp_alone(self):
        first = self.js("status", "codex", "--refresh")[1]
        path = self.home / "registry.json"
        original = path.stat()
        again = self.js("status", "codex")[1]
        self.assertEqual(again["at"], first["at"])
        self.assertEqual((path.stat().st_ino, path.stat().st_mtime_ns), (original.st_ino, original.st_mtime_ns))
        self.assertEqual(self.js("status", "codex", "--refresh")[0], 0)
        self.assertNotEqual(path.stat().st_mtime_ns, original.st_mtime_ns)

    def test_session_and_project_paths_match_symlinks(self):
        self.work = self.work.resolve(strict=True)                # TMPDIR itself can be a symlink, such as /var on macOS
        alias = self.tmp / "linked"
        alias.symlink_to(self.work, target_is_directory=True)
        p = self.work / "attach.txt"
        p.write_text("contents")
        memo = {"notes": [{"project": str(alias), "scope": "project", "text": "hello from the old path"}]}
        (self.home / "memory.json").write_text(json.dumps(memo))
        code, result = self.js("run", "agy", "test", "--attach", alias / p.name, "-C", self.work, "--wait", "30")
        self.assertEqual(code, 0, result)
        self.assertEqual(result["attached"], [str(alias / p.name)])
        self.assertEqual(result["attach_copy"], [])
        argv = self.calls("agy")[-1]["argv"]
        self.assertIn("hello from the old path", argv[argv.index("-p") + 1])
        self.assertEqual(self.js("run", "codex", "test", "--raw", "-C", alias, "--wait", "30")[1]["cwd"], str(self.work))

    def test_prepare_refuses_schema_for_an_unsupported_cli(self):
        code, _, err = self.polycrew("run", "gemini", "test", "--schema", self.schema(), "--force")
        self.assertEqual(code, 1)
        self.assertIn("gemini does not support --schema", err)
        self.assertEqual(self.calls("gemini"), [])

    @contextmanager
    def server(self, **env):
        # The sandbox denies ps. Supply worker identities from the test home and send real signals to the test workers.
        script = """
from unittest.mock import patch
from polycrew_bridge import mcp_server, runs

def worker_command(pid):
    for run in runs.list_runs():
        if run.get("worker_pid") == pid:
            return 0, "%s %s" % (runs.WORKER_FLAG, run["id"])
    return 1, ""

with patch.object(runs, "_ps", side_effect=worker_command):
    raise SystemExit(mcp_server.serve())
"""
        p = subprocess.Popen([sys.executable, "-c", script], cwd=str(self.work), env=dict(self.env, **env),
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
        try:
            yield p
        finally:
            p.stdin.close()
            if p.poll() is None and self._busy():
                self.polycrew("cancel", "--all")
            p.wait(timeout=30)
            p.stdout.close()

    def send(self, p, method, params, **fields):
        p.stdin.write((json.dumps(dict({"jsonrpc": "2.0", "method": method, "params": params}, **fields)) + "\n").encode())

    def receive(self, p):
        self.assertTrue(select.select([p.stdout], [], [], 15)[0], "the server did not answer")
        return json.loads(p.stdout.readline())

    def test_mcp_cancel_stops_the_run_started_by_the_call(self):
        with self.server(FAKE_MODE="slow", FAKE_SLEEP="30") as p:
            self.send(p, "tools/call", {"name": "bridge_run", "arguments": {"target": "codex", "prompt": "test", "wait_s": 20},
                                       "_meta": {"progressToken": "start"}}, id=1)
            row = self.receive(p)
            self.assertEqual(row.get("method"), "notifications/progress", row)
            rid = self.js("runs")[1][0]["id"]
            self.until(rid, "running", seconds=15)
            self.send(p, "notifications/cancelled", {"requestId": 1})
            self.until(rid, "cancelled", seconds=15)
            self.send(p, "ping", {}, id=2)
            row = self.receive(p)
            while row.get("method") == "notifications/progress":
                row = self.receive(p)
            self.assertEqual(row.get("id"), 2, row)

    def test_mcp_keeps_a_cancel_received_during_start(self):
        with self.server(FAKE_MODE="slow", FAKE_SLEEP="30") as p:
            self.send(p, "tools/call", {"name": "bridge_run", "arguments": {"target": "codex", "prompt": "test", "wait_s": 20}}, id=1)
            self.send(p, "notifications/cancelled", {"requestId": 1})
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                rows = self.js("runs")[1]
                if rows:
                    self.until(rows[0]["id"], "cancelled", seconds=15)
                    break
                time.sleep(0.1)
            else:
                self.fail("the server never started the run")

    def test_mcp_cancel_of_the_call_that_started_a_run_follows_its_fallback(self):
        env = {"FAKE_MODE": "slow", "FAKE_SEQ": "limit,ok", "FAKE_SLEEP": "30"}
        with self.server(**env) as p:
            self.send(p, "tools/call", {"name": "bridge_run", "arguments": {"target": "codex", "prompt": "test", "fallback": "agy", "wait_s": 20},
                                       "_meta": {"progressToken": "fallback"}}, id="start")
            deadline = time.monotonic() + 20
            root = fallback = None
            while not fallback and time.monotonic() < deadline:
                rows = [r for r in self.js("runs")[1] if r["target"] == "codex"]
                root = rows[0]["id"] if rows else None
                fallback = self.disk(root).get("fallback_run") if root else None
                if not fallback:
                    time.sleep(0.1)
            self.assertTrue(fallback)
            self.until(fallback, "running", seconds=15)
            self.send(p, "notifications/cancelled", {"requestId": "start"})
            self.until(fallback, "cancelled", seconds=15)
            self.assertEqual(self.disk(root)["state"], "limited")

    def test_mcp_cancel_of_a_plain_wait_leaves_the_run_working(self):
        env = {"FAKE_MODE": "slow", "FAKE_SLEEP": "30"}
        code, root = self.js("run", "codex", "test", "--raw", env=env)
        self.assertEqual(code, 3, root)
        with self.server(**env) as p:
            self.until(root["id"], "running", seconds=15)
            self.send(p, "tools/call", {"name": "bridge_wait", "arguments": {"run": root["id"], "wait_s": 20}}, id="wait")
            time.sleep(1.5)
            self.send(p, "notifications/cancelled", {"requestId": "wait"})
            self.send(p, "ping", {}, id=2)
            row = self.receive(p)
            while row.get("method") == "notifications/progress":
                row = self.receive(p)
            self.assertEqual(row.get("id"), 2, row)                  # the wait ended and gave no result for the cancelled call
            time.sleep(1.5)
            self.assertEqual(self.disk(root["id"])["state"], "running")   # a run somebody else started goes on

    def test_mcp_failed_exec_removes_its_replay(self):
        with patch.dict(os.environ, self.env, clear=True), patch.object(mcp_server.subprocess, "run", return_value=SimpleNamespace(returncode=0)), \
                patch.object(mcp_server.os, "execv", side_effect=OSError("exec failed")) as execv:
            mcp_server._restart(b'{"id":2}\n')
            execv.assert_called_once()
            self.assertNotIn("POLYCREW_MCP_REPLAY", os.environ)
        self.assertEqual(list(self.home.glob("mcp-replay-*")), [])

    def test_codex_spent_window_without_a_reset_is_limited(self):
        target = self.js("status", "codex", "--refresh", env={"FAKE_MODE": "spent_no_reset"})[1]["targets"]["codex"]
        self.assertEqual(target["state"], "limited")
        self.assertIsNone(target["limits"]["until"])
        code, _, err = self.polycrew("run", "codex", "test")
        self.assertEqual(code, 1)
        self.assertIn("usage limit", err)

    def test_session_publishes_turn_only_after_saving_the_run(self):
        save_session = runs.save_session

        def check(sess):
            self.assertEqual(self.disk(sess["turns"][-1])["state"], "queued")
            save_session(sess)

        with patch.dict(os.environ, self.env, clear=True), patch.object(runs, "save_session", side_effect=check):
            run = self.staged_run()
            runs.save(dict(run, state="done"))

    def test_session_waits_for_a_missing_predecessor(self):
        with patch.dict(os.environ, self.env, clear=True):
            run = self.staged_run()
            sess = runs.load_session(run["session"])
            earlier = "r-0001"
            sess.update(turns=[earlier, run["id"]], native_session="thread-earlier")
            runs.save_session(sess)

            def publish(_poll):
                self.assertEqual(self.calls("codex"), [])
                runs.save({"id": earlier, "state": "done"})

            with patch.object(worker.signal, "signal"), patch.object(worker.time, "sleep", side_effect=publish) as sleep:
                worker.main(run["id"])
                sleep.assert_called_once()
        self.assertEqual(self.disk(run["id"])["state"], "done")
