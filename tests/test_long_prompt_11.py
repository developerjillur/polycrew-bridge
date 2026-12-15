"""A prompt too long for one argument must still reach the CLI (a 150,000-character prompt: the bridge points Antigravity at
the run's own prompt.md, but Antigravity at read access opens no file outside its workspace, so the read was denied and
its refusal came back as the answer, state done).
The stand-in for Antigravity keeps that rule: it reads a task file only inside the folder it runs in or a folder given
with --add-dir, and answers from what the file holds."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_bridge import BridgeCase  # noqa: E402

POINTER = "Your full task is in the file "


class TestLongPrompt(BridgeCase):
    def setUp(self):
        super().setUp()
        self.polycrew("status", "--refresh")

    def sent(self, cli="agy", i=0):
        argv = self.calls(cli)[i]["argv"]
        return argv, argv[argv.index("-p") + 1]

    def task_of(self, p):
        return Path(p.split(POINTER, 1)[1].split(" (UTF-8 text)", 1)[0])

    def run_agy(self, text, *more, **env):
        return self.js("run", "agy", "--prompt-file", "-", "--raw", "--access", "read", "--wait", "90", *more, stdin=text, env=env or None)

    def test_the_task_file_is_in_a_folder_antigravity_may_read(self):
        self.config(argv_prompt_max=2000)
        big = "FIRST-WORDS-OF-THE-TASK " + "line of the task. " * 400      # over the room this test gives
        code, got = self.run_agy(big)
        self.assertEqual((code, got["state"], got["attempts"]), (0, "done", 1), got)
        self.assertIn("FIRST-WORDS-OF-THE-TASK", got["text"])              # it answered from the task, so the task reached it
        argv, p = self.sent()
        self.assertIn(POINTER, p)
        task = self.task_of(p)
        self.assertTrue(task.is_absolute(), task)
        self.assertEqual((task.parent.name, task.parent.parent.name), ("task", got["id"]))
        self.assertEqual(task.read_text(encoding="utf-8"), big.strip())    # the whole task, as it was given
        self.assertEqual(argv[argv.index("--add-dir") + 1], str(task.parent))   # the folder is part of the workspace: the read needs no approval
        self.assertNotIn("run.json", [f.name for f in task.parent.iterdir()])   # the agent is shown its task, not the run's record

    def test_the_room_is_counted_in_bytes_and_a_prompt_that_fits_goes_whole(self):
        self.config(argv_prompt_max=4000)
        fits = "\u0995\u0996\u0997\u0998\u0999 " * 200                                          # 1,200 characters, 3,200 bytes
        code, got = self.run_agy(fits)
        argv, p = self.sent()
        self.assertEqual((code, p.count("\u0995\u0996\u0997\u0998\u0999")), (0, 200), p[:80])
        self.assertNotIn("--add-dir", argv)
        over = "\u0995\u0996\u0997\u0998\u0999 " * 300                                          # 1,800 characters (under 4,000), 4,800 bytes (over)
        code, got = self.run_agy(over)
        argv, p = self.sent(i=1)
        self.assertIn(POINTER, p)
        self.assertIn("--add-dir", argv)

    @unittest.skipUnless(sys.platform == "darwin", "macOS caps the whole command line, not one argument")
    def test_on_this_system_the_draft_prompt_of_a_room_goes_as_one_argument(self):
        big = "\u0995" * 152602                                             # the size that failed: 457,806 bytes
        code, got = self.run_agy(big)
        argv, p = self.sent()
        self.assertEqual((code, got["state"]), (0, "done"), got)
        self.assertEqual(len(p), 152602)
        self.assertNotIn(POINTER, p)

    def test_a_command_line_the_system_refuses_is_started_again_with_the_prompt_in_a_file(self):
        self.config(argv_prompt_max=4000000)                              # a room larger than any system gives one command line
        big = "LAST-RESORT " + "x" * 1500000
        code, got = self.run_agy(big)
        self.assertEqual((code, got["state"], got["attempts"]), (0, "done", 1), got)
        self.assertIn("LAST-RESORT", got["text"])
        argv, p = self.sent()                                             # the only start that reached the CLI
        self.assertIn(POINTER, p)
        self.assertEqual(len(self.calls("agy")), 1)

    def test_a_cli_denied_its_own_task_file_fails_and_its_refusal_is_no_answer(self):
        self.config(argv_prompt_max=2000)
        big = "line of the task. " * 400
        for mode in ("denied_task", "denied_task_said"):                  # with nothing said, and with the refusal said as the answer
            before = len(self.calls("agy"))
            code, got = self.run_agy(big, FAKE_MODE=mode)
            self.assertEqual((code, got["state"], got["fail_kind"], got["attempts"]), (1, "failed", "permission", 1), (mode, got))
            self.assertIn("its own task file", got["error"])
            self.assertIn("never reached", got["error"])
            self.assertEqual(len(self.calls("agy")) - before, 1, mode)      # no second turn: there is nothing to finish
            self.assertEqual((got.get("text") or "").strip(), "", mode)     # what it said about not seeing the task is not handed on
            code, out, err = self.polycrew("result", got["id"])
            self.assertNotIn("cannot complete", out + err, mode)

    def test_another_file_denied_after_the_task_was_read_still_gets_its_one_turn(self):
        self.config(argv_prompt_max=2000)
        big = "line of the task. " * 400
        code, got = self.run_agy(big, FAKE_MODE="denied", FAKE_FLAKY="1", FAKE_COUNT=str(self.tmp / "starts"))
        self.assertEqual((code, got["state"], got["attempts"], got["tries"]), (0, "done", 2, ["permission"]), got)
        argv, p = self.sent(i=1)                                          # the turn that finishes without the other file
        self.assertNotIn(POINTER, p)
        self.assertIn("--add-dir", argv)                                  # and may still open the task its first turn pointed at

    def test_a_later_long_turn_does_not_overwrite_the_task_an_earlier_turn_pointed_at(self):
        self.config(argv_prompt_max=2000)
        first = "first task. " * 400
        code, got = self.run_agy(first)
        one = self.task_of(self.sent()[1])
        second = "second message. " * 400
        code, got2 = self.js("send", got["session"], "--prompt-file", "-", "--raw", "--wait", "90", stdin=second)
        self.assertEqual((code, got2["state"]), (0, "done"), got2)
        two = self.task_of(self.sent(i=1)[1])
        self.assertEqual(one.read_text(encoding="utf-8"), first.strip())
        self.assertEqual(two.read_text(encoding="utf-8"), second.strip())


if __name__ == "__main__":
    unittest.main()
