"""An agent that cannot watch or hear has a file watched for it by the bridge (an `ASK-EYE:` line), on the stand-in CLIs."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_bridge import BridgeCase  # noqa: E402

from polycrew_bridge import recover  # noqa: E402

SEP = "\n=====\n"


class TestEye(BridgeCase):
    def setUp(self):
        super().setUp()
        (self.work / "clip.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42 not a real film")
        self.polycrew("status", "--refresh")
        self.say = {"FAKE_SAY_DIR": str(self.home)}

    def test_an_agent_that_cannot_watch_has_the_file_watched_and_goes_on_with_the_report(self):
        env = dict(self.say, FAKE_SAY_CODEX="I cannot hear it.\n\nASK-EYE: clip.mp4 | What is said in it?" + SEP + "It says hello." + SEP + "x",
                   FAKE_SAY_AGY="A man says hello at 0:01.")
        code, got = self.js("run", "codex", "What is said in the video clip.mp4? SECRET-TASK", "--wait", "120", env=env)
        self.assertEqual((code, got["state"]), (0, "done"), got)
        self.assertIn("It says hello.", got["text"])
        self.assertEqual([(Path(c["file"]).name, c["q"], c["who"].split()[0], c["state"]) for c in got["eyed"]],
                         [("clip.mp4", "What is said in it?", "agy", "done")])
        first, second = [str(c) for c in self.calls("codex")[-2:]]
        self.assertIn("ASK-EYE: /full/path/to/the/file | your question", first)        # the agent is told how to ask
        self.assertIn("at most 2 times in this run", first)
        self.assertIn("A man says hello at 0:01.", second)
        self.assertIn("<eye-report-", second)
        self.assertIn("about one frame a second", second)                              # what such a report can and cannot hold
        # the agent goes on in its own conversation, and the watcher is started in the file's folder and told the file itself
        turns = self.calls("codex")[-2:]
        self.assertNotIn("resume", turns[0]["argv"])
        self.assertIn("resume", turns[1]["argv"])
        watcher = self.calls("agy")[-1]
        self.assertEqual(Path(watcher["cwd"]).resolve(), self.work.resolve())
        self.assertIn(str((self.work / "clip.mp4").resolve()), str(watcher).replace("/private/var", "/var").replace(
            str(self.work), str(self.work.resolve())))
        asked = str(watcher)
        self.assertIn("What is said in it?", asked)
        self.assertIn("<asker-question-", asked)                                       # the question is fenced as another agent's text
        self.assertIn("clip.mp4", asked)                                               # the file itself is named to the watcher
        self.assertIn("answer it from the file itself", asked)
        self.assertNotIn("SECRET-TASK", asked)                                         # the watcher gets the question, not the task
        self.assertNotIn("ASK-EYE: /full/path", asked)                                 # the watcher cannot ask on
        code, out, err = self.polycrew("result", got["id"])
        self.assertIn("it had a file watched (agy", out)

    def test_nobody_watches_where_the_task_names_no_media_or_the_model_watches_itself(self):
        env = dict(self.say, FAKE_SAY_CODEX="All done.\n\nASK-EYE: clip.mp4 | what is in it?", FAKE_SAY_AGY="a film")
        code, got = self.js("run", "codex", "tidy the README", "--wait", "90", env=env)
        self.assertEqual((got["state"], got.get("eyed"), len(self.calls("agy"))), ("done", None, 0), got)
        self.assertNotIn("ASK-EYE", str(self.calls("codex")[-1]))
        code, got = self.js("run", "agy", "watch the video clip.mp4", "--wait", "90", env=dict(self.say, FAKE_SAY_AGY="a film"))
        self.assertEqual(got["state"], "done", got)
        self.assertNotIn("ASK-EYE", str(self.calls("agy")[-1]))                        # the one that watches is not told to ask
        self.polycrew("ask", "codex", "what is in the video clip.mp4?", env=dict(self.say, FAKE_SAY_CODEX="unknown"))
        self.assertNotIn("ASK-EYE", str(self.calls("codex")[-1]))                      # a lean question stays lean
        code, got = self.js("run", "codex", "what is in the video clip.mp4?", "--eye", "0", "--wait", "90", env=dict(self.say, FAKE_SAY_CODEX="unknown"))
        self.assertNotIn("ASK-EYE", str(self.calls("codex")[-1]))                      # the lead said no

    def test_a_file_outside_the_runs_folders_is_not_watched(self):
        (self.tmp / "private.mp4").write_bytes(b"x")
        env = dict(self.say, FAKE_SAY_CODEX="ASK-EYE: %s | what is in it?" % (self.tmp / "private.mp4") + SEP + "I could not check it." + SEP + "x",
                   FAKE_SAY_AGY="a film")
        code, got = self.js("run", "codex", "what is said in the audio of this recording?", "--wait", "120", env=env)
        self.assertEqual((got["state"], len(self.calls("agy"))), ("done", 0), got)
        self.assertIn("is not in this run's folders", str(self.calls("codex")[-1]))
        self.assertIn("I could not check it.", got["text"])

    def test_a_file_that_is_no_video_uses_the_look_and_the_looks_run_out(self):
        (self.work / "notes.txt").write_text("words")
        env = dict(self.say, FAKE_SAY_CODEX="ASK-EYE: notes.txt" + SEP + "ASK-EYE: clip.mp4" + SEP + "ASK-EYE: clip.mp4" + SEP + "Done." + SEP + "x",
                   FAKE_SAY_AGY="a film")
        code, got = self.js("run", "codex", "check the video", "--eye", "1", "--wait", "120", env=env)
        self.assertEqual((got["state"], len(self.calls("agy"))), ("done", 0), got)     # the one look went on a file that is no video
        self.assertIn("looks are used up", " ".join(str(c) for c in self.calls("codex")[-3:]))
        # 0.9's review found it: asked again after the reminder, the request line stood as the run's answer. It is a block now.
        self.assertEqual(len(self.calls("codex")), 3)
        self.assertIn("after this run's looks were used up", got["blocked"])
        self.assertIn("BLOCKED:", got["text"])
        code, out, err = self.polycrew("result", got["id"])
        self.assertIn("the agent says it was blocked", out)

    def test_a_given_file_counts_as_it_was_when_given_and_is_watched_in_a_folder_of_its_own(self):
        # 0.9's review found both: a link put at a given file's path during the turn was followed, and the watcher was
        # started in the given file's folder, with everything beside it
        out_dir = self.tmp / "elsewhere"
        out_dir.mkdir()
        (out_dir / "given.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42 given")
        (out_dir / "beside.txt").write_text("not given")
        (self.tmp / "private.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42 private")
        given = out_dir / "given.mp4"
        env = dict(self.say, FAKE_SAY_CODEX="ASK-EYE: %s | what is in it?" % given + SEP + "It is a film." + SEP + "x", FAKE_SAY_AGY="a film")
        code, got = self.js("run", "codex", "what happens in it?", "--attach", str(given), "--wait", "120", env=env)
        self.assertEqual((code, got["state"]), (0, "done"), got)                       # a blind CLI is let in with the file: it can ask
        self.assertIn("ASK-EYE: /full/path", str(self.calls("codex")[0]))
        watcher = self.calls("agy")[-1]
        self.assertEqual(Path(watcher["cwd"]).name, "eye")                             # not the given file's folder
        self.assertNotEqual(Path(watcher["cwd"]).resolve(), out_dir.resolve())
        self.assertEqual([Path(c["file"]).name for c in got["eyed"]], ["given.mp4"])
        code, out, err = self.polycrew("run", "codex", "what happens in it?", "--attach", str(given), "--eye", "0", env=env)
        self.assertNotEqual(code, 0)                                                   # the lead said no look: the old refusal
        self.assertIn("does not read video files", out + err)
        # the same task, and while the agent's turn runs the given path becomes a link to a file that was never given
        n = len(self.calls("agy"))
        (self.tmp / "say2").mkdir()                                                    # the stand-in's lines from the start again
        env = dict(env, FAKE_MODE="slow", FAKE_SLEEP="3", FAKE_SAY_DIR=str(self.tmp / "say2"))
        code, got = self.js("run", "codex", "what happens in it?", "--attach", str(given), env=env)
        import time
        time.sleep(1.5)
        given.unlink()
        given.symlink_to(self.tmp / "private.mp4")
        code, got = self.js("wait", got["id"], "--timeout", "120")
        self.assertEqual((got["state"], len(self.calls("agy"))), ("done", n), got)
        self.assertIn("was not given to it", str(self.calls("codex")[-1]))

    def test_a_quoted_or_fenced_line_asks_nobody(self):
        self.assertEqual(recover.eye_ask("I cannot.\n\nASK-EYE: a.mp4 | what?"), ("a.mp4", "what?"))
        self.assertIsNone(recover.eye_ask("The file says:\n\n> ASK-EYE: a.mp4 | what?"))        # a quote is somebody else's words
        self.assertIsNone(recover.eye_ask("Example:\n~~~\nASK-EYE: a.mp4 | what?"))             # an open ~~~ block
        self.assertIsNone(recover.eye_ask("Example:\n```\nASK-EYE: a.mp4 | what?"))
        self.assertEqual(recover.eye_ask("~~~\nshown\n~~~\n\nASK-EYE: a.mp4"), ("a.mp4", recover.eye_ask("ASK-EYE: a.mp4")[1]))
        self.assertIsNone(recover.peer_ask("Example:\n~~~\nASK-PEER: is it so?"))
        self.assertEqual(recover.peer_ask("done\n\n> ASK-PEER: is it so?"), "is it so?")       # 0.8's reading of a peer line stays

    def test_the_line_is_read_strictly_and_a_bridged_shell_is_told_the_way(self):
        self.assertIsNone(recover.eye_ask("The marker ASK-EYE: is described above.\nDone."))
        self.assertIsNone(recover.eye_ask("```\nASK-EYE: a.mp4 | in a block\n"))
        self.assertIsNone(recover.eye_ask("ASK-EYE:   | no file"))
        self.assertEqual(recover.eye_ask("thinking\n\n- ASK-EYE: `/a b/c.mp4` | what is said?\n\n"), ("/a b/c.mp4", "what is said?"))
        self.assertEqual(recover.eye_ask("ASK-EYE: clip.m4a")[0], "clip.m4a")
        self.assertIn("what happens", recover.eye_ask("ASK-EYE: clip.m4a")[1])
        code, out, err = self.polycrew("run", "agy", "x", "--attach", "clip.mp4", env={"POLYCREW_DEPTH": "1"})
        self.assertNotEqual(code, 0)
        self.assertIn("ASK-EYE: /full/path/to/the/file | your question", out + err)


if __name__ == "__main__":
    unittest.main()
