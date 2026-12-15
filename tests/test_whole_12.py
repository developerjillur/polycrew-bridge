"""Whole answers, large files and stated reasons, each as a test on the stand-in CLIs:

- `polycrew result RUN > file` kept a long answer with its middle cut out, and the author was blamed and asked again. A
  pipe or a file now gets every character, and `--text` the answer alone.
- An answer handed to another model (`--from`, a peer's or an eye's reply, a review's author report, a rubric) was cut with
  three dots: the reader could take the cut for the author's own end. A cut now says so, with the file of the whole text.
- Antigravity's file tool opens no file over 100 MB: a run that gets one can only answer that it cannot open the file. A larger video or audio file goes in as a smaller copy; anything else over
  the limit is refused before a run starts.
- `polycrew grade v-...` (the review just read) was refused as "no run"; the mark was lost.
- A run that ended `failed` with no reason at all, after a retry asked Codex to continue a conversation it had never written."""
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_bridge import BridgeCase  # noqa: E402
from polycrew_bridge import core, recover, shrink  # noqa: E402

LONG = "\n".join("## %d. PART %d\n%s" % (i, i, ("line %d of the part. " % i) * 380) for i in range(1, 12)).strip()
FFMPEG = shutil.which("ffmpeg")


class TestWholeAnswer(BridgeCase):
    def setUp(self):
        super().setUp()
        self.polycrew("status", "--refresh")
        code, self.run_ = self.js("run", "agy", "--raw", "--access", "read", "--wait", "90", "say it", env={"FAKE_SAY_AGY": LONG})
        self.assertEqual((code, self.run_["state"]), (0, "done"), self.run_)

    def test_a_pipe_gets_every_character(self):
        self.assertGreater(len(LONG), 75000)                               # over the 60,000 a terminal is shown
        for cmd in (("result",), ("wait",)):
            code, out, err = self.polycrew(cmd[0], self.run_["id"])
            self.assertEqual(code, 0, err)
            self.assertIn(LONG, out, cmd)
            self.assertNotIn("characters left out", out, cmd)
        for i in range(1, 12):                                             # the study's own check: every heading is there
            self.assertIn("## %d. PART %d" % (i, i), out)

    def test_text_is_the_answer_alone_and_whole(self):
        code, out, err = self.polycrew("result", self.run_["id"], "--text")
        self.assertEqual((code, out), (0, LONG + "\n"), err)
        code, out, err = self.polycrew("wait", self.run_["id"], "--text")
        self.assertEqual((code, out), (0, LONG + "\n"), err)

    def test_text_of_a_run_without_an_answer_prints_nothing_and_fails(self):
        code, got = self.js("run", "codex", "--raw", "--wait", "60", "--retries", "0", "do it", env={"FAKE_MODE": "crash"})
        self.assertEqual(got["state"], "failed", got)
        code, out, err = self.polycrew("result", got["id"], "--text")
        self.assertEqual((code, out), (1, ""), err)
        self.assertIn("without an answer", err)

    def test_the_cut_view_says_it_is_cut_on_its_first_line(self):
        code, out, err = self.polycrew("result", self.run_["id"], "--short")
        self.assertEqual(code, 0, err)
        body = out.split("\n\n", 1)[1]
        self.assertTrue(body.startswith("[ANSWER SHOWN CUT: "), body[:160])
        self.assertIn("of its %d characters" % len(LONG), body.splitlines()[0])
        self.assertIn("polycrew result %s --text" % self.run_["id"], body.splitlines()[0])
        self.assertIn("characters left out: the whole answer is in", body)
        whole = Path(body.splitlines()[0].split("The whole answer is in ", 1)[1].split(";", 1)[0])
        self.assertEqual(whole.read_text(encoding="utf-8").strip(), LONG)  # the path it names holds all of it
        code, out2, err = self.polycrew("result", self.run_["id"], "--short", "--full")
        self.assertNotIn(LONG, out2)                                       # --short wins: it was asked for by name

    def test_an_answer_handed_over_cut_says_so_with_the_file(self):
        code, got = self.js("run", "codex", "--raw", "--wait", "60", "--from", self.run_["id"], "go on with it")
        self.assertEqual((code, got["state"]), (0, "done"), got)
        sent = self.calls("codex")[-1]["stdin"]
        self.assertIn("[cut here by the bridge: %d more characters of this answer are not shown" % (len(LONG) - 20000), sent)
        self.assertIn(str(self.home / "runs" / self.run_["id"] / "result.md"), sent)
        self.assertNotIn("... [+", sent)                                   # never the three dots a reader takes for the author's end
        self.assertEqual(got["handed_cut"], ["%s: 20000 of %d characters" % (self.run_["id"], len(LONG))])
        code, out, err = self.polycrew("result", got["id"])
        self.assertIn("went in cut", out)


class TestCutTold(unittest.TestCase):
    def test_a_short_text_is_untouched_and_a_long_one_names_what_is_missing(self):
        self.assertEqual(core.cut_told("abc", 10, "/x/y.md"), "abc")
        got = core.cut_told("a" * 50, 10, "/x/y.md", "report")
        self.assertEqual(got, "a" * 10 + "\n[cut here by the bridge: 40 more characters of this report are not shown. The whole report is "
                                         "in the file /x/y.md: read it when your task needs the rest]")
        self.assertTrue(core.cut_told("a" * 50, 10).endswith("are not shown]"))
        self.assertIn("[cut here by the bridge: 44 more characters", core.cut_told("a" * 6 + " " * 4 + "b" * 40, 10))   # spaces at the cut count as not shown

    def test_a_council_question_is_never_cut(self):
        from polycrew_bridge import council
        with self.assertRaises(core.BridgeError) as e:
            council.start("q" * (council.QUESTION_MAX + 1))
        self.assertIn("over the %d a council's question may hold" % council.QUESTION_MAX, e.exception.message)


class TestTooLargeForTheFileTool(BridgeCase):
    def setUp(self):
        super().setUp()
        assert FFMPEG, "these tests make real clips: ffmpeg must be on the PATH"
        self.polycrew("status", "--refresh")
        self.clip = self.work / "long talk.mp4"
        subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x480:rate=30", "-f", "lavfi", "-i", "sine=frequency=440",
                        "-t", "6", "-vf", "noise=alls=40:allf=t", "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "2500k", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", str(self.clip)], check=True)
        self.assertGreater(self.clip.stat().st_size, 900 * 1024)

    def limit(self, mb):
        self.config(targets={"agy": {"attach_max_mb": mb}})

    def test_a_video_over_the_limit_goes_in_as_a_smaller_copy(self):
        self.limit(0.4)
        code, got = self.js("run", "agy", "--raw", "--access", "read", "--wait", "90", "--attach", self.clip, "what happens in it")
        self.assertEqual((code, got["state"]), (0, "done"), got)
        small = got["shrunk"][0]
        self.assertEqual((small["from"], small["limit"]), (str(self.clip), int(0.4 * 1048576)))
        self.assertLessEqual(os.path.getsize(small["path"]), small["limit"])
        self.assertEqual(got["attached"], [small["path"]])
        self.assertIn(os.path.dirname(small["path"]), got["add_dirs"])      # the agent may read the copy where it is
        prompt = self.calls("agy")[-1]["argv"]
        prompt = prompt[prompt.index("-p") + 1]
        self.assertIn("- %s (a smaller copy of %s, which is" % (small["path"], self.clip), prompt)
        self.assertIn("times in it are the original's times", prompt)
        probe = subprocess.run([shutil.which("ffprobe"), "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", small["path"]],
                               stdout=subprocess.PIPE, check=True)
        seen = json.loads(probe.stdout.decode())
        self.assertAlmostEqual(float(seen["format"]["duration"]), 6.0, delta=0.3)                 # the same length
        self.assertEqual(sorted(s["codec_type"] for s in seen["streams"]), ["audio", "video"])    # and its sound
        code, out, err = self.polycrew("result", got["id"])
        self.assertIn("the agent got a smaller copy", out)                  # the lead is told too
        made = os.stat(small["path"]).st_ino
        code, again = self.js("run", "agy", "--raw", "--access", "read", "--wait", "90", "--attach", self.clip, "and what is said")
        self.assertEqual(again["shrunk"][0]["path"], small["path"])
        self.assertEqual(os.stat(small["path"]).st_ino, made)               # made once, used again

    def test_a_file_that_cannot_be_made_smaller_starts_no_run(self):
        self.limit(0.4)
        big = self.work / "notes.txt"
        big.write_text("x" * 600000)
        code, out, err = self.polycrew("run", "agy", "--raw", "--access", "read", "--attach", big, "read it")
        self.assertEqual(code, 1, out + err)
        self.assertIn("only a video or an audio file can be made smaller", out + err)
        self.limit(0.02)                                                    # no readable copy of six seconds fits in 20 kB
        code, out, err = self.polycrew("run", "agy", "--raw", "--access", "read", "--attach", self.clip, "watch it")
        self.assertEqual(code, 1, out + err)
        self.assertIn("no copy under the limit keeps it readable", out + err)
        self.assertEqual(self.calls("agy"), [])                             # nothing was spent on either

    def test_the_real_limit_is_one_hundred_megabytes_and_smaller_files_are_left_alone(self):
        from polycrew_bridge.adapters.agy import Agy
        self.assertEqual(Agy.attach_max, 100 * 1024 * 1024)
        code, got = self.js("run", "agy", "--raw", "--access", "read", "--wait", "90", "--attach", self.clip, "what happens in it")
        self.assertEqual((got["state"], got.get("shrunk"), got["attached"]), ("done", None, [str(self.clip)]))

    def test_the_rates_follow_the_length(self):
        hundred = 100 * 1024 * 1024
        self.assertEqual(shrink.plan("video", 600, hundred)["height"], 720)      # ten minutes of a far larger file: 720 lines
        self.assertEqual(shrink.plan("video", 1800, hundred)["height"], 480)     # half an hour: 480 lines
        near = shrink.plan("video", 1800, hundred, size=116 * 1048576, height=1080)   # the 116 MB video of 2026-12-13
        self.assertEqual((near["height"], near["fps"]), (1080, None))            # a little over the limit: its picture size is kept
        self.assertEqual(shrink.plan("video", 1800, hundred, size=900 * 1048576, height=1080)["height"], 480)
        self.assertEqual(shrink.plan("video", 3600, hundred)["fps"], 12)         # an hour: 360 lines, 12 frames a second
        two = shrink.plan("video", 2 * 3600, hundred)                            # two hours: 5 frames a second, the sound as one channel
        self.assertEqual((two["height"], two["fps"], two["audio_k"]), (360, 5, 48))
        self.assertIsNone(shrink.plan("video", 4 * 3600, hundred))               # four hours: nothing readable fits, it is cut into parts
        self.assertEqual(shrink.plan("audio", 3600, hundred)["audio_k"], 128)


class TestGradeAReview(BridgeCase):
    def test_a_review_id_grades_every_reviewer(self):
        self.polycrew("status", "--refresh")
        (self.work / "calc.py").write_text("def mean(xs):\n    return sum(xs) / len(xs)\n")
        found = {"verdict": "fix-first", "summary": "An empty list divides by zero.", "findings": [
            {"severity": "major", "file": "calc.py", "line": 2, "claim": "mean([]) raises ZeroDivisionError", "breaks": "an empty list", "fix": "return 0.0"}]}
        env = {"FAKE_SAY_CODEX": json.dumps(found), "FAKE_SAY_AGY": json.dumps(found)}
        code, rev = self.js("review", "calc.py", "--by", "codex", "--by", "agy", "--author", "claude", "--wait", "120", env=env)
        self.assertEqual(code, 0, rev)
        runs_ = sorted(r["run"] for r in rev["reviewers"])
        self.assertEqual(len(runs_), 2, rev)
        code, got = self.js("grade", rev["id"], "4", "concrete", "inputs")
        self.assertEqual(code, 0, got)
        self.assertEqual(sorted(g["run"] for g in got), runs_)
        self.assertEqual({(g["grade"], g["kind"]) for g in got}, {(4, "review")})
        code, out, err = self.polycrew("grade", "v-00000000", "4")
        self.assertEqual(code, 2)
        self.assertIn("no review v-00000000", out + err)

    def test_a_review_with_a_reviewer_still_working_gets_no_half_mark(self):
        self.polycrew("status", "--refresh")
        code, fast = self.js("run", "codex", "--raw", "--wait", "60", "review it")
        self.assertEqual(fast["state"], "done", fast)
        code, slow = self.js("run", "agy", "--raw", "--access", "read", "review it", env={"FAKE_MODE": "slow", "FAKE_SLEEP": "20"})
        self.assertIn(slow["state"], ("queued", "running"), slow)
        (self.home / "reviews").mkdir(exist_ok=True)
        (self.home / "reviews" / "v-abcd1234.json").write_text(json.dumps({"id": "v-abcd1234", "reviewers": [
            {"target": "codex", "run": fast["id"]}, {"target": "agy", "run": slow["id"]}]}))
        code, out, err = self.polycrew("grade", "v-abcd1234", "5")
        self.assertEqual(code, 2, out + err)
        self.assertIn("still running (%s)" % slow["id"], out + err)
        self.assertIn("nothing was graded", out + err)
        book = (self.home / "book.jsonl").read_text() if (self.home / "book.jsonl").exists() else ""
        self.assertNotIn('"what": "grade"', book)                           # the finished reviewer got no mark either
        self.polycrew("cancel", slow["id"])


class TestAFailedRunSaysWhy(BridgeCase):
    def test_last_words(self):
        tail = "Reading prompt from stdin...\nError: thread/resume: thread/resume failed: no rollout found for thread id 01a2 (code -32600)"
        self.assertEqual(recover.last_words(tail, 1), "the CLI ended with exit code 1 and gave no answer; its last words: Error: thread/resume: "
                                                      "thread/resume failed: no rollout found for thread id 01a2 (code -32600)")
        self.assertEqual(recover.last_words("Reading prompt from stdin...\n", None), "the CLI ended and gave no answer or reason")
        self.assertEqual(recover.diagnose({"target": "codex", "model": "m"}, {"status": None, "error": None, "text": ""}, 1, {}, tail), "resume")

    def test_a_crash_is_never_a_failure_without_words(self):
        self.polycrew("status", "--refresh")
        code, got = self.js("run", "codex", "--raw", "--wait", "60", "--retries", "0", "do it", env={"FAKE_MODE": "crash"})
        self.assertEqual((got["state"], got["fail_kind"]), ("failed", "cli"), got)
        self.assertIn("boom", got["error"])
        self.assertIn("exit code 7", got["error"])

    def test_a_conversation_the_cli_never_wrote_is_started_again(self):
        self.config(retry_wait_s=[0], net_wait_max_s=0, limit_margin_s=0)
        self.polycrew("status", "--refresh")
        count = self.tmp / "count"
        code, got = self.js("run", "codex", "--raw", "--wait", "90", "the whole task", env={"FAKE_SEQ": "net,lost,ok", "FAKE_COUNT": str(count)})
        self.assertEqual((code, got["state"], got["tries"]), (0, "done", ["network", "resume"]), got)
        calls = self.calls("codex")
        self.assertEqual([c["argv"][1] == "resume" for c in calls[-3:]], [False, True, False])   # new, continue, new again
        self.assertIn("the whole task", calls[-1]["stdin"])                 # the task itself went again, not a "go on"
        self.assertIn("the CLI kept no conversation of the first try", calls[-1]["stdin"])
        self.assertIn("echo:", got["text"])

    def test_a_real_conversation_is_never_dropped_for_a_fresh_one(self):
        self.config(retry_wait_s=[0], net_wait_max_s=0, limit_margin_s=0)
        self.polycrew("status", "--refresh")
        code, first = self.js("run", "codex", "--raw", "--wait", "60", "step one")
        code, got = self.js("send", first["session"], "--raw", "--wait", "60", "--retries", "0", "step two", env={"FAKE_MODE": "lost"})
        self.assertEqual((got["state"], got["fail_kind"]), ("failed", "resume"), got)
        self.assertIn("no rollout found", got["error"])
        self.assertEqual(len(self.calls("codex")), 2)                       # no third start with the context gone


if __name__ == "__main__":
    unittest.main()
