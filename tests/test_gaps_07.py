"""What the three-family council found in the bridge on 2026-12-11, each as a test on the stand-in
CLIs: the faults it named must stay mended."""
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_bridge import ROOT, BridgeCase  # noqa: E402

from polycrew_bridge import adapters, book, cli, registry  # noqa: E402

SEP = "\n=====\n"


def block(obj):
    return "My view.\n```json\n%s\n```" % json.dumps(obj)


class TestWords(unittest.TestCase):
    def test_a_script_to_be_spoken_is_not_code_and_a_script_in_a_language_is(self):
        self.assertEqual(book.guess_kind("Write a script for a reel about winter tea"), "script")
        self.assertEqual(book.guess_kind("Write a video script for YouTube on the coffee trade"), "script")
        self.assertEqual(book.guess_kind("Write a script in Python to rename files"), "code")
        self.assertEqual(book.guess_kind("Write a Python script for a video converter"), "code")
        self.assertEqual(book.guess_kind("Write a hook for a TikTok ad"), "script")

    def test_a_done_nobody_checked_counts_for_less_than_a_checked_grade_of_four(self):
        unchecked = {"state": "done", "run": "r-1"}
        self.assertLess(book.value(unchecked), book.value(dict(unchecked, grade=4)))
        self.assertEqual(book.value(dict(unchecked, check=True)), 1.0)
        self.assertEqual(book.value(dict(unchecked, check=False)), 0.0)
        graded = book.summary([dict(unchecked, grade=4, check=True) for _ in range(3)])
        blind = book.summary([dict(unchecked) for _ in range(3)])
        self.assertGreater(graded["worth"], blind["worth"])          # the model the lead looked at is not overtaken by one it did not
        self.assertEqual(blind["unchecked"], 3)

    def test_a_provider_with_no_room_is_not_the_models_bad_work(self):
        self.assertIsNone(book.judged({"state": "failed", "why": "capacity"}))
        self.assertIsNone(book.judged({"state": "failed", "why": "network"}))
        self.assertIsNone(book.judged({"state": "failed", "why": "crashed"}))
        self.assertIs(book.judged({"state": "failed", "why": "check"}), False)
        self.assertIs(book.judged({"state": "failed", "why": "stalled"}), False)

    def test_a_bench_task_and_a_helpers_answer_weigh_half_until_graded(self):
        self.assertEqual(book.weight({"state": "done", "src": "bench"}), 0.5)
        self.assertEqual(book.weight({"state": "done", "src": "council"}), 0.5)
        self.assertEqual(book.weight({"state": "done", "src": "council", "grade": 5}), 1.0)
        self.assertEqual(book.weight({"state": "done"}), 1.0)
        self.assertLess(book.value({"state": "done", "src": "bench", "check": True}), 1.0)    # a floor about time and cost, not a proof of quality

    def test_a_flag_whose_value_may_be_left_out_does_not_eat_the_task(self):
        self.assertEqual(cli.spell_out(["run", "codex", "--wait", "fix the bug"]), ["run", "codex", "--wait=0", "fix the bug"])
        self.assertEqual(cli.spell_out(["run", "codex", "x", "--wait", "90"]), ["run", "codex", "x", "--wait", "90"])
        self.assertEqual(cli.spell_out(["run", "codex", "--peer", "fix the bug in x"]), ["run", "codex", "--peer=auto", "fix the bug in x"])
        self.assertEqual(cli.spell_out(["run", "codex", "x", "--peer", "agy:m:high"]), ["run", "codex", "x", "--peer", "agy:m:high"])
        self.assertEqual(cli.spell_out(["run", "codex", "x", "--consult"]), ["run", "codex", "x", "--consult=1"])
        self.assertEqual(cli.spell_out(["run", "codex", "-w", "do it now"]), ["run", "codex", "--wait=0", "do it now"])

    def test_a_model_outside_every_usage_group_holds_its_own_limit(self):
        entry = {"state": "ready", "limits": {"groups": {"Gemini": {"state": "ok"}}}, "ungrouped": {"state": "limited", "until": time.time() + 600}}
        self.assertEqual(registry.model_state(entry, "orchestrator-9")[0], "limited")
        self.assertEqual(registry.model_state(entry, "gemini-4-neon-high")[0], "ready")
        self.assertEqual(registry.model_state(dict(entry, ungrouped={"state": "ok"}), "orchestrator-9")[0], "ready")

    def test_no_cli_the_bridge_has_is_taken_for_one_that_says_nothing_until_it_ends(self):
        for name in adapters.names():                              # `quiet` stays in the adapter contract for a CLI that does
            self.assertFalse(adapters.get(name, {"targets": {}}).quiet, name)


class TestRuns(BridgeCase):
    def disk(self, run_id):
        return json.loads((self.home / "runs" / run_id / "run.json").read_text())

    def py(self, code):
        p = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr.decode())
        return p.stdout.decode().strip()

    def test_a_fallback_never_gets_more_access_than_the_conversation_had(self):
        self.config(allow_full_access=True, targets={"claude": {"default_access": "full"}})
        code, first = self.js("run", "codex", "x", "--raw", "--access", "read", "--wait", "90")
        self.assertEqual((first["state"], first["access"]), ("done", "read"))
        code, got = self.js("send", first["session"], "y", "--raw", "--fallback", "claude", "--wait", "90", env={"FAKE_MODE": "limit"})
        self.assertEqual((got["target"], got["access"]), ("claude", "read"), got.get("error"))

    def test_a_note_for_one_cli_does_not_travel_to_the_fallback_and_its_own_notes_do(self):
        self.assertEqual(self.polycrew("memory", "add", "CODEX-ONLY: use the sandbox flag", "--for", "codex")[0], 0)
        self.assertEqual(self.polycrew("memory", "add", "CLAUDE-ONLY: keep answers short", "--for", "claude")[0], 0)
        code, got = self.js("run", "codex", "the task", "--fallback", "claude", "--wait", "90", env={"FAKE_MODE": "limit"})
        self.assertEqual(got["target"], "claude", got.get("error"))
        sent = (self.home / "runs" / got["id"] / "prompt.md").read_text()
        self.assertNotIn("CODEX-ONLY", sent)
        self.assertIn("CLAUDE-ONLY", sent)
        self.assertIn("the task", sent)
        self.assertIn("CODEX-ONLY", (self.home / "runs" / got["continues"] / "prompt.md").read_text())
        self.assertTrue(self.disk(got["id"])["footer"])               # what it marks as learned is still read

    def test_stopping_a_session_by_its_name_stops_the_turn_that_works_and_the_one_that_waits(self):
        env = {"FAKE_MODE": "slow", "FAKE_SLEEP": "40"}
        code, first = self.js("run", "claude", "long", "--raw", "--name", "pair", env=env)
        self.until(first["id"], "running")
        code, second = self.js("send", "pair", "next", "--raw", env=env)
        code, got = self.js("cancel", "pair", timeout=90)
        self.assertEqual(sorted(got.get("stopped") or []), sorted([first["id"], second["id"]]), got)
        self.assertEqual((self.until(first["id"], "cancelled")["state"], self.until(second["id"], "cancelled")["state"]), ("cancelled", "cancelled"))
        self.assertEqual(len(self.calls("claude")), 1)                # the waiting turn never reached the CLI

    def test_a_run_whose_worker_died_before_the_fallback_started_does_not_promise_one_for_ever(self):
        code, got = self.js("run", "codex", "x", "--raw", "--wait", "90")
        path = self.home / "runs" / got["id"] / "run.json"
        rec = json.loads(path.read_text())
        rec.update(fallback_pending=True, worker_pid=999999)
        path.write_text(json.dumps(rec))
        code, now = self.js("result", got["id"])
        self.assertIsNone(now.get("fallback_pending"))
        self.assertIn("before the fallback run started", now.get("fallback_error") or "")

    def test_a_run_that_waited_in_the_line_is_not_started_into_a_limit_met_meanwhile(self):
        self.config(max_parallel=1)
        self.polycrew("status", "--refresh")
        code, first = self.js("run", "claude", "long", "--raw", env={"FAKE_MODE": "slow", "FAKE_SLEEP": "12"})
        self.until(first["id"], "running")
        code, second = self.js("run", "codex", "after it", "--raw")
        self.py("import time; from polycrew_bridge import registry; registry.note_outcome('codex', 'limited', until=time.time() + 3600, message='limit')")
        got = self.until(second["id"], "limited", seconds=120)
        self.assertEqual(got["state"], "limited", got)
        self.assertIn("while this run waited in the line", got["error"])
        self.assertEqual(len([c for c in self.calls("codex") if "after it" in str(c)]), 0)    # it never reached the CLI

    def test_a_resumed_run_keeps_its_helpers_and_its_place(self):
        code, got = self.js("run", "codex", "x", "--consult", "2", "--priority", "high", "--fallback", "claude:sonnet", "--wait", "90",
                            env={"FAKE_MODE": "crash"})
        self.assertNotEqual(got["state"], "done")
        code, back = self.js("resume", got["id"], "--wait", "90")
        rec = self.disk(back["id"])
        self.assertEqual((rec["consult"], rec["priority"], rec["fallback"]), (2, "high", {"target": "claude", "model": "sonnet"}), back.get("error"))

    def test_a_bare_peer_line_in_a_relay_header_means_auto(self):
        code, out, err = self.polycrew("relay", "codex", "--json", "--wait", "90", stdin="peer:\nconsult: yes\n---\nwrite it\n")
        got = json.loads(out)
        rec = self.disk(got["id"])
        self.assertEqual((rec["peer"], rec["consult"]), ("auto", 1), err)

    def test_the_memory_hold_is_one_clock_for_the_whole_mac(self):
        out = self.py("import time; from polycrew_bridge import core; a = core.critical_since(); time.sleep(1.2); b = core.critical_since(); print(a == b)")
        self.assertEqual(out, "True")


A1 = {"position": "Keep one SQLite file.", "confidence": 0.8, "questions": [], "points": [
    {"claim": "One file is enough for this load", "why": "a few writes a second", "kind": "fact", "weight": "high"}]}
B1 = {"position": "Use plain JSON files.", "confidence": 0.6, "questions": [], "points": [
    {"claim": "JSON files need no schema migrations", "why": "nothing to migrate", "kind": "fact", "weight": "medium"}]}
A2 = {"position": "Keep one SQLite file.", "changed": False, "confidence": 0.85, "new_points": [], "votes": [{"id": "B1", "stance": "disagree", "why": "shapes change"}]}
B2 = {"position": "SQLite, then.", "changed": True, "confidence": 0.7, "new_points": [], "votes": [{"id": "A1", "stance": "agree", "why": "small load"}]}


class TestCouncilGaps(BridgeCase):
    def setUp(self):
        super().setUp()
        self.polycrew("status", "--refresh")
        self.say = {"FAKE_SAY_DIR": str(self.home)}

    def test_no_member_named_for_a_runs_work_comes_from_its_authors_family_under_any_name(self):
        code, made = self.js("run", "codex", "write it", "--raw", "--wait", "90")
        for name in ("codex", "openai", "gpt"):
            code, out, err = self.polycrew("council", "Is it right?", "--from", made["id"], "--by", name, "--by", "agy")
            self.assertEqual(code, 2, (name, out, err))
            self.assertIn("family", err)
        code, out, err = self.polycrew("review", "--from", made["id"], "--by", "openai")
        self.assertEqual(code, 2, (out, err))

    def test_a_turn_a_cut_off_collector_had_started_is_not_sent_a_second_time(self):
        env = dict(self.say, FAKE_SAY_CODEX=block(A1) + SEP + block(A2), FAKE_SAY_AGY=block(B1) + SEP + block(B2))
        code, got = self.js("council", "Where should the state live?", "--by", "codex", "--by", "agy", env=env)
        cid = got["id"]
        a = [m for m in got["members"] if m["letter"] == "A"][0]
        for rid in [m["runs"][0] for m in got["members"]]:
            self.until(rid, "done")
        # the collector that was cut off: it started A's second turn and did not live to write that down
        code, lost = self.js("send", a["session"], "Vote now.", "--raw", "--access", "read", "--wait", "90", env=env)
        self.assertEqual(lost["state"], "done")
        code, got = self.js("council", "--show", cid, "--wait", "150", env=env, timeout=200)
        self.assertEqual((got["done"], got["round"], got["answered"]), (True, 2, 2), got)
        self.assertEqual(len(self.calls("codex")), 2)                 # round 1 and the one second turn
        a = [m for m in got["members"] if m["letter"] == "A"][0]
        self.assertIn(lost["id"], a["runs"])
        self.assertEqual([p["id"] for p in got["contested"]], ["B1"])

    def test_an_answer_that_cannot_be_read_is_not_a_good_run_in_the_book_and_a_council_that_waits_is_shown(self):
        env = dict(self.say, FAKE_SAY_CODEX=block(A1), FAKE_SAY_AGY="I have thoughts, and no JSON.")
        code, got = self.js("council", "Where should the state live?", "--by", "codex", "--by", "agy", "--rounds", "1", env=env)
        runs_ = dict((m["letter"], m["runs"][0]) for m in got["members"])
        for rid in runs_.values():
            self.until(rid, "done")
        code, out, err = self.polycrew("inbox")
        self.assertIn("council %s: round 1 of 1 has its answers and waits for you" % got["id"], out)
        code, got = self.js("council", "--show", got["id"], "--wait", "60", env=env)
        self.assertTrue(got["done"])
        lines = [json.loads(x) for x in (self.home / "book.jsonl").read_text().splitlines() if x.strip()]
        self.assertEqual([x["run"] for x in lines if x.get("what") == "unusable"], [runs_["B"]])
        os.environ["POLYCREW_HOME"] = str(self.home)
        try:
            rows = dict((r["run"], r) for r in book.rows(1))
        finally:
            del os.environ["POLYCREW_HOME"]
        self.assertIs(book.judged(rows[runs_["B"]]), False)
        self.assertIs(book.judged(rows[runs_["A"]]), True)
        self.assertNotIn("waits for you", self.polycrew("inbox")[1])


if __name__ == "__main__":
    unittest.main()
