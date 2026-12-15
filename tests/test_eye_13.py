"""Machine load, default models, media doors and the gateway, each as a test on the stand-in CLIs.

- A very high load average with half the CPU idle must not hold every agent to one at a time.
- A run with no model named takes whatever the CLI starts; a configured model is the default.
- A video and an audio file have one door, and frame by frame is built by the bridge itself."""
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_bridge import BridgeCase  # noqa: E402
from polycrew_bridge import core, eye, frames, gateway, registry  # noqa: E402

FFMPEG = shutil.which("ffmpeg")
assert FFMPEG, "these tests make real clips: ffmpeg must be on the PATH"


class TestPreferredReading(unittest.TestCase):
    def test_the_house_effort_goes_only_where_the_model_has_it_and_a_failed_cpu_reading_is_none(self):
        data = {"targets": {"codex": {"models": {"at": 9e12, "default": "x", "items": [{"id": "gpt-a", "efforts": ["low"]}]}}}}
        cfg = {"targets": {"codex": {}}, "prefer": {"codex": {"model": "gpt-a", "effort": "high"}}}
        self.assertEqual(registry.preferred("codex", cfg, data), ("gpt-a", None, "prefer"))
        data["targets"]["codex"]["models"]["items"][0]["efforts"] = ["low", "high"]
        self.assertEqual(registry.preferred("codex", cfg, data), ("gpt-a", "high", "prefer"))
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"POLYCREW_HOME": tmp}):
            with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 1, b"", b"")):
                self.assertIsNone(core.cpu_in_use(14))                         # ps failed: no reading, never "idle"
            with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, b" 50.0\n 90.0\n", b"")):
                self.assertEqual(core.cpu_in_use(14), 0.1)


class TestBusyNeedsRealWork(unittest.TestCase):
    def machine(self, load, cpu, **cfg):
        with patch.object(os, "getloadavg", return_value=(load, load, load)), patch.object(os, "cpu_count", return_value=10), \
                patch.object(core, "cpu_in_use", return_value=cpu):
            return core.machine(dict({"busy_load": 3.0, "busy_memory": False}, **cfg), fresh=True)

    def test_a_high_load_with_idle_cores_is_not_busy(self):
        m = self.machine(323.0, 0.4)
        self.assertFalse(m["busy"])
        self.assertIn("only 40% of the CPU is in use", m["note"])

    def test_a_high_load_with_the_cores_in_use_is_busy(self):
        m = self.machine(60.0, 0.93)
        self.assertTrue(m["busy"])
        self.assertIn("93% of the CPU in use", m["why"])

    def test_an_unreadable_cpu_share_or_a_switched_off_floor_leaves_the_load_to_decide(self):
        self.assertTrue(self.machine(60.0, None)["busy"])
        self.assertTrue(self.machine(60.0, 0.1, busy_cpu=0)["busy"])
        self.assertFalse(self.machine(2.0, 0.99)["busy"])                    # a low load is never busy, whatever one reading says


class TestPreferredModels(BridgeCase):
    def setUp(self):
        super().setUp()
        self.polycrew("status", "--refresh")

    def test_the_house_choice_runs_where_the_cli_lists_it_with_its_effort(self):
        self.config(prefer={"codex": {"model": "gpt-test-big", "effort": "high"}, "agy": {"model": "gem-test-low"}})
        code, got = self.js("run", "codex", "do it", "--raw", "--wait", "60", timeout=150)
        self.assertEqual((got["model"], got["effort"]), ("gpt-test-big", "high"), got)
        code, got = self.js("run", "agy", "do it", "--raw", "--access", "read", "--wait", "60", timeout=150)
        self.assertEqual(got["model"], "gem-test-low")
        code, v = self.js("status")
        self.assertEqual(v["targets"]["codex"]["defaults"], {"model": "gpt-test-big", "effort": "high", "from": "prefer"})

    def test_a_named_model_keeps_its_own_effort_and_a_model_the_cli_dropped_is_passed_over(self):
        self.config(prefer={"codex": {"model": "gpt-test-big", "effort": "high"}})
        code, got = self.js("run", "codex", "-m", "gpt-test-small", "do it", "--raw", "--wait", "60", timeout=150)
        self.assertEqual((got["model"], got["effort"]), ("gpt-test-small", None), got)   # the house effort belongs to the house model
        self.config(prefer={"codex": {"model": "gpt-gone", "effort": "high"}})
        code, got = self.js("run", "codex", "do it", "--raw", "--wait", "60", timeout=150)
        self.assertEqual((code, got["model"], got["effort"]), (0, None, None), got)      # the CLI's own default starts
        self.assertNotIn("-m", self.calls("codex")[-1]["argv"])

    def test_the_users_own_default_comes_first_and_the_picker_follows(self):
        self.config(prefer={"codex": {"model": "gpt-test-big", "effort": "high"}}, targets={"codex": {"default_model": "gpt-test-small"}})
        code, got = self.js("run", "codex", "do it", "--raw", "--wait", "60", timeout=150)
        self.assertEqual(got["model"], "gpt-test-small")
        self.config(prefer={"codex": {"model": "gpt-test-big", "effort": "high"}})
        code, plan = self.js("pick", "--kind", "code")
        self.assertEqual((plan["target"], plan["model"], plan["effort"]), ("codex", "gpt-test-big", "high"), plan)

    def test_another_model_of_the_same_cli_does_not_enter_on_its_numbers_while_one_is_set(self):
        self.config(prefer={"codex": {"model": "gpt-test-big", "effort": "high"}})
        for _ in range(4):
            self.js("run", "codex", "-m", "gpt-test-small", "write a function", "--kind", "code", "--raw", "--wait", "60", timeout=150)
        code, plan = self.js("pick", "--kind", "code")
        self.assertNotIn("gpt-test-small", [c.get("model") for c in plan["candidates"]])
        self.config(prefer={"codex": {"model": "gpt-test-big", "effort": "high"}}, book_adds_models=True)
        code, plan = self.js("pick", "--kind", "code")
        self.assertIn("gpt-test-small", [c.get("model") for c in plan["candidates"]])


class TestFrames(unittest.TestCase):
    def test_times_ranges_labels_and_the_closing_line(self):
        self.assertEqual(eye.seconds_of("1:02.5"), 62.5)
        self.assertEqual(eye.window("3.2-3.5"), (3.2, 3.5))
        self.assertEqual(eye.window(None, "1:00", 0.5), (59.5, 60.5))
        with self.assertRaises(core.BridgeError):
            eye.window("soon")
        self.assertEqual(frames.label(3.3667), "0003.367")
        self.assertEqual(frames.pick([0.0, 0.033, 0.5, 1.0, 1.2, 2.0], 1.0), [0.0, 1.0, 2.0])
        meta = {"pictures": 2, "first": "0003.200", "last": "0003.500", "frames": 10, "tile": 9}
        self.assertTrue(frames.coverage(meta, "It flashes.\nFRAMES READ: first 0003.200; last 0003.500; pictures 2")[0])
        ok, line = frames.coverage(meta, "It flashes.\nFRAMES READ: first 0003.200; last 0003.433; pictures 1")
        self.assertFalse(ok)
        self.assertIn("NOT CONFIRMED", line)
        self.assertFalse(frames.coverage(meta, "It flashes at about three seconds.")[0])
        late = "FRAMES READ: first 0003.200; last 0003.500; pictures 2\nCorrection: I skipped the second picture."
        self.assertFalse(frames.coverage(meta, late)[0])                        # the closing line is the last line, and there is one of them

    def test_every_frame_of_a_stretch_is_in_the_file_with_its_own_time(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            clip = os.path.join(tmp, "clip.mp4")
            subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=3", "-c:v", "libx264",
                            "-pix_fmt", "yuv420p", clip], check=True)
            with patch.dict(os.environ, {"POLYCREW_HOME": os.path.join(tmp, "home")}):
                meta = frames.build(clip, 1.0, 1.3, tile=9, want=("video", "sheets"))
                self.assertEqual((meta["frames"], meta["pictures"], meta["first"], meta["last"]), (10, 2, "0001.000", "0001.300"))
                self.assertEqual(len(meta["sheets"]), 2)
                self.assertEqual(frames.probe(meta["video"])["seconds"], 2.0)       # one picture a second
                again = frames.build(clip, 1.0, 1.3, tile=9, want=("video", "sheets"))
                self.assertEqual(again["video"], meta["video"])                      # made once
                with self.assertRaises(core.BridgeError) as e:
                    frames.build(clip, 0, 3, tile=1, want=("sheets",), pictures_max=24)
                self.assertIn("Nothing was cut for you", e.exception.message)


class TestEye(BridgeCase):
    def setUp(self):
        super().setUp()
        self.polycrew("status", "--refresh")
        self.clip = self.work / "clip.mp4"
        if FFMPEG:
            subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=2", "-f", "lavfi", "-i",
                            "sine=frequency=440:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(self.clip)], check=True)

    def test_gemini_gets_the_file_itself_and_frame_by_frame_gets_a_built_file_and_a_checked_answer(self):
        code, got = self.js("eye", self.clip, "what happens?", "--wait", "90", timeout=200, env={"FAKE_SAY_AGY": "A test card."})
        self.assertEqual((code, got["state"], got["task_kind"], got["attached"]), (0, "done", "video", [str(self.clip.resolve())]), got)
        said = "It changes.\nFRAMES READ: first 0000.500; last 0000.800; pictures 2"
        code, got = self.js("eye", self.clip, "when does it change?", "--range", "0.5-0.8", "--wait", "90", timeout=200, env={"FAKE_SAY_AGY": said})
        self.assertEqual((code, got["state"], got["watch"]["frames"], got["watch"]["pictures"]), (0, "done", 10, 2), got)
        self.assertTrue(got["attached"][0].endswith("exact.mp4"))
        prompt = self.calls("agy")[-1]["argv"]
        prompt = prompt[prompt.index("-p") + 1]
        self.assertIn("Under every frame a white counter", prompt)
        self.assertNotIn("0000.800", prompt)                                  # the last counter is the reader's to find, not ours to tell
        code, out, err = self.polycrew("result", got["id"])
        self.assertIn("frames read: confirmed at both ends (2 pictures", out)
        self.assertEqual(sorted(os.listdir(os.path.dirname(got["attached"][0]))), ["exact.mp4"])   # what was sent is not written beside it
        code, got = self.js("eye", self.clip, "when?", "--at", "1.0", "--wait", "90", timeout=200, env={"FAKE_SAY_AGY": "At one second."})
        self.assertEqual(code, 1)                                             # an answer that does not show it read every frame is not a pass

    def test_gpt_reads_frames_as_pictures_and_is_refused_sound_without_a_gateway(self):
        said = "Bars.\nFRAMES READ: first 0000.500; last 0000.800; pictures 2"
        code, got = self.js("eye", self.clip, "what is shown?", "--range", "0.5-0.8", "--by", "codex", "--wait", "90", timeout=200, env={"FAKE_SAY_CODEX": said})
        self.assertEqual((code, got["state"], got["task_kind"]), (0, "done", "vision"), got)
        argv = self.calls("codex")[-1]["argv"]
        self.assertEqual(sum(1 for a in argv if a.endswith(".jpg")), 2)       # the two sheets went in as pictures
        self.assertIn("There is no sound here", self.calls("codex")[-1]["stdin"])
        sound = self.work / "talk.mp3"
        subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(self.clip), "-vn", str(sound)], check=True)
        code, out, err = self.polycrew("eye", sound, "what is said?", "--by", "codex")
        self.assertEqual(code, 1)
        self.assertIn("`--by agy` hears and watches", err)
        self.assertIn("no API gateway is set", err)                           # GPT hears only through a gateway, and says how to get one
        code, out, err = self.polycrew("eye", self.work / "notes.txt", "x")
        self.assertEqual(code, 2)

    def test_a_measured_no_is_a_no_however_it_is_worded(self):
        from polycrew_bridge import runs
        self.assertTrue(all(runs._says_no(x) for x in ("no", "no (seen live)", "no: neither picture nor sound", "no through this CLI")))
        self.assertFalse(any(runs._says_no(x) for x in ("not measured", "yes, it opens the file", "", None)))
        code, out, err = self.polycrew("run", "codex", "what is in it", "--attach", self.clip, "--eye", "0", "--access", "read")
        self.assertEqual(code, 1)
        self.assertIn("codex does not read video files", err)

    def test_a_raw_antigravity_run_is_told_what_its_tools_may_not_do_before_its_task(self):
        code, out, err = self.polycrew("ask", "agy", "Judge it. Reply PASS or FAIL.", timeout=150)
        argv = self.calls("agy")[-1]["argv"]
        said = argv[argv.index("-p") + 1]
        self.assertIn("About this run's tools, before the task: In this run you have no shell", said)
        self.assertIn("`~/.claude/CLAUDE.md`", said)
        self.assertTrue(said.endswith("Judge it. Reply PASS or FAIL."), said[-80:])              # the task's own last words stay last
        code, got = self.js("run", "agy", "--raw", "--access", "read", "Judge it.", "--wait", "60", timeout=150)
        argv = self.calls("agy")[-1]["argv"]
        self.assertEqual(argv[argv.index("-p") + 1], "Judge it.")             # a lead's own raw run goes as it was written
        code, got = self.js("run", "codex", "--raw", "Judge it.", "--wait", "60", timeout=150)
        self.assertEqual(self.calls("codex")[-1]["stdin"], "Judge it.")

    def test_a_plain_look_says_how_the_picture_was_read(self):
        code, out, err = self.polycrew("eye", self.clip, "what happens?", "--wait", "90", timeout=200, env={"FAKE_SAY_AGY": "A test card."})
        self.assertEqual(code, 0, err)
        self.assertIn("about one frame a second", out)
        self.assertIn("--range FROM-TO", out)

    def noisy(self, name, seconds, rate="300k"):
        p = self.work / name
        subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=%d" % seconds, "-f", "lavfi", "-i",
                        "sine=frequency=440:duration=%d" % seconds, "-vf", "noise=alls=40:allf=t", "-c:v", "libx264", "-preset", "ultrafast",
                        "-b:v", rate, "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "64k", str(p)], check=True)
        return p

    def test_media_over_one_requests_budget_goes_in_smaller_and_the_error_has_a_name(self):
        from polycrew_bridge import recover
        clip = self.noisy("big.mp4", 6, "2500k")
        self.assertGreater(clip.stat().st_size, 900 * 1024)
        self.config(targets={"agy": {"media_budget_mb": 0.5}})
        code, got = self.js("run", "agy", "--raw", "--access", "read", "--wait", "90", "--attach", clip, "what is in it", timeout=200)
        self.assertEqual((code, got["state"], got["shrunk"][0]["limit"]), (0, "done", int(0.5 * 1048576)), got)
        self.assertLessEqual(os.path.getsize(got["shrunk"][0]["path"]), int(0.5 * 1048576))
        st = {"status": "failed", "error": "agent executor error: mediaresolve: request inline media budget exceeded: request media exceeds limit 25165824"}
        self.assertEqual(recover.diagnose({"target": "agy"}, st, 1, {}, "", core.config()), "media")
        self.assertIn("polycrew eye", recover.HINTS["media"])

    def test_a_short_tail_stays_in_the_last_part(self):
        from polycrew_bridge import shrink
        clip = self.noisy("tail.mp4", 31)
        with patch.dict(os.environ, self.env, clear=True):
            got = shrink.parts(str(clip), "video", int(0.5 * 1048576), "agy")
        self.assertEqual(len(got), 1)                                         # no part of one second, and nothing dropped
        self.assertAlmostEqual(got[0]["to"], 31.0, delta=0.3)
        self.assertAlmostEqual(got[0]["seconds"], 31.0, delta=1.0)

    def test_a_file_too_long_for_one_request_is_watched_in_parts_and_joined_once(self):
        clip = self.noisy("long.mp4", 70)
        self.config(targets={"agy": {"media_budget_mb": 0.5}})
        env = {"FAKE_SAY_AGY": "Notes: bars and a tone."}
        code, got = self.js("eye", clip, "what happens, in order?", "--wait", "240", timeout=400, env=env)
        self.assertEqual((code, got["state"], len(got["parts"])), (0, "done", 3), got)
        calls = self.calls("agy")
        self.assertEqual(len(calls), 4)                                       # three parts, one answer from the notes
        said = [c["argv"][c["argv"].index("-p") + 1] for c in calls]
        self.assertEqual(sum(1 for x in said if "part 1 of 3 of one longer video, from 0:00.0 to 0:30.0" in x), 1)
        whole = next(x for x in said if "Below are the notes of every part" in x)
        self.assertIn("[part 3 of 3, 1:00.0 to 1:10.0]\nNotes: bars and a tone.", whole)
        self.assertTrue(whole.rstrip().endswith("what happens, in order?"))
        code, again = self.js("eye", clip, "what happens, in order?", "--wait", "60", timeout=200, env=env)
        self.assertEqual((again["state"], again["join"], len(self.calls("agy"))), ("done", got["join"], 4), again)   # asked again: nothing starts twice
        rec_file = next((self.home / "eye").glob("w-*.json"))
        rec = json.loads(rec_file.read_text())
        self.assertEqual([p["n"] for p in rec["parts"]], [1, 2, 3])
        self.polycrew("status", "--refresh")
        other = self.work / "second.mp4"
        shutil.copy(str(clip), str(other))
        # a starter that died after the first part: the list holds all three, two have no run, and nothing is joined on one
        code, started = self.js("eye", other, "what happens, in order?", timeout=200, env=env)
        rec_file = [p for p in (self.home / "eye").glob("w-*.json") if json.loads(p.read_text())["file"].endswith("second.mp4")][0]
        self.until(json.loads(rec_file.read_text())["parts"][0]["run"], "done", 120)
        rec = json.loads(rec_file.read_text())
        rec["parts"][1]["run"], rec["parts"][2]["run"], rec["join"] = None, None, None
        rec_file.write_text(json.dumps(rec))
        before = len(self.calls("agy"))
        code, got2 = self.js("eye", other, "what happens, in order?", "--wait", "240", timeout=400, env=env)
        self.assertEqual((got2["state"], len(got2["parts"])), ("done", 3), got2)
        whole2 = [c["argv"][c["argv"].index("-p") + 1] for c in self.calls("agy")[before:] if "Below are the notes of every part" in c["argv"][c["argv"].index("-p") + 1]]
        self.assertEqual(len(whole2), 1)
        self.assertIn("[part 3 of 3", whole2[0])

    def test_the_gateway_keeps_its_key_to_itself_and_off_plain_http(self):
        for url in ("http://example.com/v1/chat/completions", "http://no-such-host.local/v1", "http://%s@127.0.0.1/v1" % ":".join(("name", "word"))):
            with self.assertRaises(core.BridgeError):
                gateway.settings({"gateway": {"url": url}})                   # a name ending in .local proves nothing
        self.assertEqual(gateway.settings({"gateway": {"url": "http://127.0.0.1:8080/v1/chat/completions"}})["url"][:16], "http://127.0.0.1")
        with patch.dict(os.environ, {"GW_KEY": "line-one-of-a-key\nsecond line"}):
            with self.assertRaises(core.BridgeError) as e:
                gateway._key({"key_env": "GW_KEY"})
        self.assertNotIn("line-one", e.exception.message)
        self.config(gateway={"url": None, "key_env": "GW_KEY"})
        with patch.dict(os.environ, dict(self.env, GW_KEY="test-key-0123456789")):
            self.assertNotIn("GW_KEY", core.child_env(target="codex", access="read"))   # an agent's CLI never inherits it
        self.assertEqual(gateway._said('{"error": {"message": "bad key test-key-secret-123"}}', "test-key-secret-123"), "bad key <key>")
        with patch.dict(os.environ, {"GW_KEY": ""}):
            with self.assertRaises(core.BridgeError) as e:
                gateway._key({"key_env": "GW_KEY", "key_cmd": None})
        self.assertEqual(e.exception.kind, "auth")

    def test_the_gateway_keeps_only_a_whole_answer_follows_no_redirect_and_never_returns_its_key(self):
        import http.server
        import threading
        key = "test-key-0123456789abcdef"
        seen = {}

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                seen[self.path] = self.headers.get("Authorization")
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "http://127.0.0.1:%d/whole" % self.server.server_port)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                body = {"/whole": 'data: {"choices":[{"delta":{"content":"heard "}}]}\n\ndata: {"choices":[{"delta":{"content":"it"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n',
                        "/broken": 'data: {"choices":[{"delta":{"content":"heard half"}}]}\n\n',
                        "/length": 'data: {"choices":[{"delta":{"content":"cut"},"finish_reason":"length"}]}\n\ndata: [DONE]\n\n',
                        "/echo": 'data: {"choices":[{"delta":{"content":"your key is test-key-0123"}}]}\n\ndata: {"choices":[{"delta":{"content":"456789abcdef"},"finish_reason":"stop"}]}\n\n'}[self.path]
                self.wfile.write(body.encode())

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            def ask(path):
                cfg = {"gateway": {"url": "http://127.0.0.1:%d%s" % (srv.server_port, path), "key_env": "GW_KEY", "model": "m", "timeout_s": 10}}
                with patch.dict(os.environ, {"GW_KEY": key}):
                    return gateway.ask("q", cfg=cfg)
            self.assertEqual(ask("/whole")["text"], "heard it")
            for path, word in (("/broken", "broke off"), ("/length", "length limit"), ("/redirect", "redirect")):
                with self.assertRaises(core.BridgeError) as e:
                    ask(path)
                self.assertIn(word, e.exception.message)
                self.assertNotIn(key, e.exception.message)
            self.assertNotIn(key, ask("/echo")["text"])
            self.assertIn("<key>", ask("/echo")["text"])
            self.assertEqual(seen.get("/whole"), "Bearer " + key)             # sent once to the address that was set, never on from a redirect
        finally:
            srv.shutdown()

    def test_the_gateway_sends_the_audio_part_in_the_form_the_config_names(self):
        import base64
        import http.server
        import threading
        bodies = []

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                bodies.append(json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0))))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b'data: {"choices":[{"delta":{"content":"heard"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        sound = self.work / "talk.mp3"
        sound.write_bytes(b"ID3-not-really-mp3-but-bytes")
        want = base64.b64encode(sound.read_bytes()).decode("ascii")
        try:
            def ask(**gw):
                cfg = {"gateway": dict({"url": "http://127.0.0.1:%d/v1/chat/completions" % srv.server_port, "key_env": "GW_KEY", "model": "m",
                                        "timeout_s": 10}, **gw)}
                with patch.dict(os.environ, {"GW_KEY": "test-key-0123456789abcdef"}):
                    return gateway.ask("q", audios=[str(sound)], cfg=cfg)
            self.assertEqual(ask()["text"], "heard")                                    # the default is the official form
            part = [p for p in bodies[-1]["messages"][0]["content"] if p["type"] == "input_audio"][0]
            self.assertEqual(part, {"type": "input_audio", "input_audio": {"data": want, "format": "mp3"}})
            self.assertEqual(ask(audio_form="openai")["text"], "heard")
            self.assertEqual([p for p in bodies[-1]["messages"][0]["content"] if p["type"] == "input_audio"][0]["input_audio"]["format"], "mp3")
            self.assertEqual(ask(audio_form="audio_url")["text"], "heard")              # the form some gateways take instead
            part = [p for p in bodies[-1]["messages"][0]["content"] if p["type"] == "input_audio"][0]
            self.assertEqual(part, {"type": "input_audio", "audio_url": "data:audio/mpeg;base64," + want})
            before = len(bodies)
            with self.assertRaises(core.BridgeError) as e:
                ask(audio_form="wav")                                                   # an unknown form is refused before anything is sent
            self.assertEqual(e.exception.kind, "usage")
            with self.assertRaises(core.BridgeError) as e:
                ask(model=None)                                                         # a gateway with no model named is refused with the way out
            self.assertIn("gateway.model", e.exception.message)
            self.assertEqual(len(bodies), before)
        finally:
            srv.shutdown()

    def test_a_picture_keeps_its_bytes_and_the_clips_share_what_is_left(self):
        from polycrew_bridge import runs
        clip_a, clip_b = self.noisy("a.mp4", 6, "2500k"), self.noisy("b.mp4", 6, "2500k")
        small = self.noisy("s.mp4", 1, "200k")
        pic = self.work / "p.png"
        pic.write_bytes(b"\x89PNG\r\n\x1a\n" + os.urandom(200 * 1024))
        self.config(targets={"agy": {"media_budget_mb": 1.5}})
        with patch.dict(os.environ, self.env, clear=True):
            run = runs.prepare({"target": "agy", "prompt": "look", "access": "read", "raw": True, "cwd": str(self.work),
                                "attach": [str(pic), str(small), str(clip_a), str(clip_b)]})
        sizes = [os.path.getsize(p) for p in run["attached"]]
        self.assertLessEqual(sum(sizes), int(1.5 * 1048576))                  # all four fit one request
        self.assertEqual(sizes[0], pic.stat().st_size)                        # the picture went in as it is
        self.assertEqual(sizes[1], small.stat().st_size)                      # and so did the clip that was small already
        self.assertEqual(len(run["shrunk"]), 2)
        self.config(targets={"agy": {"media_budget_mb": 0.1}})
        with patch.dict(os.environ, self.env, clear=True):
            with self.assertRaises(core.BridgeError) as e:
                runs.prepare({"target": "agy", "prompt": "look", "access": "read", "raw": True, "cwd": str(self.work), "attach": [str(pic)]})
        self.assertIn("give fewer or smaller pictures", e.exception.message)
        self.config(targets={"agy": {"media_budget_mb": 0.25}})                 # the picture leaves next to nothing for two clips
        with patch.dict(os.environ, self.env, clear=True):
            with self.assertRaises(core.BridgeError) as e:
                runs.prepare({"target": "agy", "prompt": "look", "access": "read", "raw": True, "cwd": str(self.work),
                              "attach": [str(pic), str(clip_a), str(clip_b)]})
        self.assertIn("give fewer files to one run", e.exception.message)

    def test_the_mcp_server_offers_the_eye(self):
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}]
        code, out, err = self.polycrew("mcp", stdin="\n".join(json.dumps(l) for l in lines) + "\n", timeout=60)
        tools = json.loads(out.strip().splitlines()[-1])["result"]["tools"]
        tool = next(t for t in tools if t["name"] == "bridge_eye")
        self.assertEqual(tool["inputSchema"]["required"], ["file", "question"])


if __name__ == "__main__":
    unittest.main()
