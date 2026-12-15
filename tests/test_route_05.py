"""The book, the picker and the review command (0.5), on the stand-in CLIs."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_bridge import BridgeCase  # noqa: E402

from polycrew_bridge import bench, book, review, router  # noqa: E402


class TestKinds(unittest.TestCase):
    def test_a_task_is_sorted_by_what_it_carries_and_says(self):
        self.assertEqual(book.guess_kind("what happens in it", ["/x/clip.mp4"]), "video")
        self.assertEqual(book.guess_kind("write down the words", ["/x/voice.m4a"]), "audio")
        self.assertEqual(book.guess_kind("what does the sign say", ["/x/photo.jpg"]), "vision")
        self.assertEqual(book.guess_kind("Make one picture with your image generation tool", ["/x/ref.jpg"]), "image")
        self.assertEqual(book.guess_kind("Review this module and find the bugs"), "review")
        self.assertEqual(book.guess_kind("Why does the test crash with this traceback"), "debug")
        self.assertEqual(book.guess_kind("Implement the parser and add a test"), "code")
        self.assertEqual(book.guess_kind("hello there"), "other")
        self.assertEqual(book.guess_kind("anything", [], ["make-image"]), "image")

    def test_a_model_family_is_read_from_its_name(self):
        self.assertEqual(router.family("agy", "claude-opus-5-5-high"), "claude")
        self.assertEqual(router.family("agy", "gemini-4-neon-high"), "gemini")
        self.assertEqual(router.family("codex", None), "gpt")
        self.assertEqual(router.family("claude", "sonnet"), "claude")
        self.assertEqual(router.parse("codex::high"), ("codex", None, "high"))

    def test_findings_of_two_reviewers_are_merged_and_what_both_found_comes_first(self):
        a = {"verdict": "fix-first", "findings": [
            {"severity": "minor", "file": "bridge/a.py", "line": 10, "claim": "the loop reads past the end of the list", "fix": "stop at len"},
            {"severity": "major", "file": "bridge/b.py", "line": 0, "claim": "the lock is never released on an error path"}]}
        b = {"verdict": "ship", "findings": [
            {"severity": "blocker", "file": "a.py", "line": 12, "claim": "off by one in the loop bound", "fix": "use range(len(xs))"},
            {"severity": "minor", "file": "bridge/c.py", "line": 3, "claim": "unused import"},
            {"severity": "weird", "file": "x.py", "claim": ""}]}
        got = review.merge([("codex", a), ("agy", b)])
        self.assertEqual(len(got), 3)
        self.assertEqual((got[0]["by"], got[0]["severity"], got[0]["file"]), (["codex", "agy"], "blocker", "bridge/a.py"))
        self.assertEqual([f["severity"] for f in got[1:]], ["major", "minor"])
        wrapped = "Some words first.\n```json\n%s\n```\n" % json.dumps(a)
        self.assertEqual(review.parse_answer(wrapped)["verdict"], "fix-first")
        self.assertIsNone(review.parse_answer("no object here"))
        self.assertIsNone(review.parse_answer('{"verdict": "ship"}'))          # no findings list: not the asked shape


class TestBook(BridgeCase):
    def test_runs_are_counted_by_kind_and_model_and_the_leads_grade_counts(self):
        self.polycrew("status", "--refresh")
        code, a = self.js("run", "codex", "look at it", "--kind", "review", "--raw", "--wait", "60")
        self.assertEqual((code, a["task_kind"], a["task_kind_src"]), (0, "review", "named"), a)
        code, b = self.js("run", "codex", "Why does the test crash", "--raw", "--wait", "60")
        self.assertEqual((b["task_kind"], b["task_kind_src"]), ("debug", "guessed"))
        code, c = self.js("send", a["session"], "and the other file", "--raw", "--wait", "60")
        self.assertEqual((c["task_kind"], c["task_kind_src"]), ("review", "session"))     # a follow-up is the same kind of work
        self.assertEqual(self.polycrew("run", "codex", "x", "--kind", "cooking")[0], 2)
        code, got = self.js("stats", "--by", "kind-model")
        rows = {(g["kind"], g["target"]): g for g in got["groups"]}
        self.assertEqual((rows[("review", "codex")]["runs"], rows[("review", "codex")]["good"]), (2, 2), got)
        self.assertEqual(rows[("review", "codex")]["model"], "gpt-test-big")      # the default the CLI ran, named
        self.assertEqual(rows[("debug", "codex")]["runs"], 1)
        code, out, err = self.polycrew("grade", b["id"], "2", "missed the cause", "--kind", "review")
        self.assertEqual(code, 0, err)
        self.assertIn("2 of 5", out)
        code, got = self.js("stats", "--kind", "review")
        g = got["groups"][0]
        self.assertEqual((g["runs"], g["grades"], g["grade"]), (3, 1, 2.0), got)   # the lead's word moved the run to its real kind
        self.assertEqual(self.polycrew("grade", b["id"], "9")[0], 2)
        code, out, err = self.polycrew("stats")
        self.assertIn("3 runs, 3 done", out)                         # the short view stands as it was
        code, prof = self.js("profile", a["id"])
        self.assertEqual((prof["run"], prof["state"], prof["kind"]), (a["id"], "done", "review"))
        self.assertIsNotNone(prof["queue_s"])
        code, out, err = self.polycrew("profile", a["id"])
        self.assertIn("queued", out)
        self.assertIn("task, answer", out)
        code, again = self.js("stats", "--by", "target")              # read twice: a run is in the book once
        self.assertEqual(again["groups"][0]["runs"], 3)

    def test_the_picker_follows_the_order_until_the_book_says_otherwise(self):
        self.polycrew("status", "--refresh")
        self.config(routes={"review": ["codex", "agy:gem-test-high", "claude:opus"]})
        code, got = self.js("pick", "--kind", "review")
        self.assertEqual((got["target"], got["model"]), ("codex", "gpt-test-big"), got)
        code, out, err = self.polycrew("pick", "--kind", "review")
        self.assertIn("use: codex -m gpt-test-big", out)
        self.assertIn("place 1 in the order", out)
        self.assertIn("then: agy -m gem-test-high", out)
        ids = {"codex": [], "agy": []}
        for i in range(3):
            for t in ("codex", "agy"):
                more = ["-m", "gem-test-high"] if t == "agy" else []
                code, r = self.js("run", t, "review part %d" % i, "--kind", "review", "--raw", "--access", "read", "--wait", "60", *more)
                self.assertEqual(r["state"], "done", r)
                ids[t].append(r["id"])
        for rid in ids["codex"]:
            self.polycrew("grade", rid, "1", "wrong findings")
        for rid in ids["agy"]:
            self.polycrew("grade", rid, "5")
        code, got = self.js("pick", "--kind", "review")
        self.assertEqual((got["target"], got["model"]), ("agy", "gem-test-high"), got["candidates"])
        code, out, err = self.polycrew("pick", "--kind", "review")
        self.assertIn("3 runs of this kind: 3 good, grade 5.0", out)
        code, got = self.js("pick", "--kind", "review", "--not-family", "gemini,gpt")
        self.assertEqual(got["target"], "claude")
        self.assertTrue(any("family is left out" in p for p in got["passed_over"]))
        code, got = self.js("pick", "--kind", "review", "--want", "2")
        self.assertEqual(len(set(c["family"] for c in got["choices"])), 2)      # two agents: two houses
        self.assertEqual(self.polycrew("pick", "--kind", "soup")[0], 2)

    def test_auto_takes_the_routes_first_choice_with_its_model(self):
        self.polycrew("status", "--refresh")
        self.config(routes={"code": ["agy:gem-test-low", "codex"], "plan": ["codex:gpt-gone", "agy"]})
        code, got = self.js("run", "auto", "do it", "--kind", "code", "--raw", "--wait", "60")
        self.assertEqual((code, got["target"], got["model"]), (0, "agy", "gem-test-low"), got)
        self.assertIn("place 1 in the order", got["picked"])
        code, out, err = self.polycrew("result", got["id"])
        self.assertIn("picked by the bridge: agy gem-test-low for a code task", out)
        code, got = self.js("run", "auto", "Implement the parser", "--raw", "--wait", "60")      # no kind named: guessed, then routed
        self.assertEqual((got["task_kind"], got["target"]), ("code", "agy"))
        code, got = self.js("run", "auto", "think it through", "--kind", "plan", "--raw", "--wait", "60")
        self.assertEqual((got["target"], got["model"]), ("codex", None), got)      # a model the CLI no longer lists: its default
        self.assertIn("no longer lists", got["picked"])
        code, got = self.js("run", "auto", "x", "--kind", "code", "-m", "gem-test-high", "--raw", "--wait", "60")
        self.assertEqual(got["model"], "gem-test-high")              # the lead's own model stands over the route's


class TestReview(BridgeCase):
    A = {"verdict": "fix-first", "summary": "One real fault.", "findings": [
        {"severity": "major", "file": "a.py", "line": 2, "claim": "divides by zero when the list is empty", "breaks": "mean([])", "fix": "return 0 for an empty list"},
        {"severity": "minor", "file": "a.py", "line": 9, "claim": "the name shadows a builtin", "breaks": "", "fix": "rename it"}]}
    B = {"verdict": "ship", "summary": "Small things.", "findings": [
        {"severity": "blocker", "file": "a.py", "line": 3, "claim": "an empty list makes the division fail", "breaks": "mean([])", "fix": "guard the empty case"}]}

    def setUp(self):
        super().setUp()
        (self.work / "a.py").write_text("def mean(xs):\n    return sum(xs) / len(xs)\n")
        self.polycrew("status", "--refresh")

    def test_reviewers_from_other_houses_get_one_blind_brief_and_their_findings_are_merged(self):
        env = {"FAKE_SAY_CODEX": "Here it is.\n```json\n%s\n```" % json.dumps(self.A), "FAKE_SAY_AGY": json.dumps(self.B)}
        code, got = self.js("review", "a.py", "--by", "codex", "--by", "agy", "--focus", "the empty case", "--wait", "90", env=env)
        self.assertEqual((code, got["done"], got["verdict"], got["agreed"]), (0, True, "fix-first", 1), got)
        first = got["findings"][0]
        self.assertEqual((first["severity"], len(first["by"]), first["file"]), ("blocker", 2, "a.py"))
        self.assertEqual(len(got["findings"]), 2)
        prompt = str(self.calls("codex")[-1])
        self.assertIn("You are an independent reviewer", prompt)
        self.assertIn("Look hardest at: the empty case", prompt)
        self.assertIn("- a.py", prompt)
        runs = [r for r in got["reviewers"]]
        self.assertEqual(sorted(r["reviewer"].split()[0] for r in runs), ["agy", "codex"])
        one = self.js("result", runs[0]["run"])[1]
        self.assertEqual((one["access"], one["task_kind"]), ("read", "review"))   # a reviewer never edits, and the book knows the kind
        code, out, err = self.polycrew("review", "--show", got["id"])
        self.assertIn("found by 2", out)
        self.assertIn("verdict: fix-first", out)
        code, out, err = self.polycrew("review", "--list")
        self.assertIn(got["id"], out)

    def test_the_bridge_picks_a_reviewer_outside_the_authors_house(self):
        code, got = self.js("review", "a.py", "--wait", "90", env={"FAKE_SAY_CODEX": json.dumps(self.A)})
        self.assertEqual(code, 0, got)
        self.assertEqual([r["reviewer"].split()[0] for r in got["reviewers"]], ["codex"])
        code, got = self.js("review", "a.py", "--author", "gpt", "--panel", "2", "--wait", "90")
        who = [r["reviewer"].split()[0] for r in got["reviewers"]]
        self.assertNotIn("codex", who)
        self.assertEqual(len(who), 2)
        self.assertTrue(all("not in the asked shape" in r.get("note", "") for r in got["reviewers"]), got)   # the stand-ins echo: said plainly
        self.assertEqual(got["findings"], [])
        self.assertEqual(self.polycrew("review")[0], 2)                   # nothing named to review
        self.assertEqual(self.polycrew("review", "missing.py")[0], 2)

    def test_a_runs_own_work_is_reviewed_with_its_report_as_claims(self):
        code, made = self.js("run", "codex", "make it", "--wait", "60", env={"FAKE_WRITE": "made.py"})
        self.assertEqual(made["state"], "done", made)
        code, got = self.js("review", "--from", made["id"], "--wait", "90", env={"FAKE_SAY_AGY": json.dumps(self.B)})
        self.assertEqual([r["reviewer"].split()[0] for r in got["reviewers"]], ["agy"])   # the author was a gpt model: not codex
        prompt = str(self.calls("agy")[-1])
        self.assertIn("made.py", prompt)
        self.assertIn("claims to check against the files, not facts", prompt)


class TestBench(BridgeCase):
    def test_bench_tasks_are_judged_by_program_and_their_verdicts_enter_the_book(self):
        self.polycrew("status", "--refresh")
        code, out, err = self.polycrew("bench", "--plan", "--task", "data-extract,clock-sum", "--who", "codex", "--who", "agy:gem-test-low")
        self.assertIn("4 runs", out)
        right = '[{"customer": "Rahim", "total": 135, "paid": true}, {"customer": "Sadia", "total": 690, "paid": true}, ' \
                '{"customer": "Karim", "total": 540, "paid": false}]\n00:08:45,795'
        code, got = self.js("bench", "--task", "data-extract,clock-sum", "--who", "codex", "--who", "agy:gem-test-low", "--wait", "120",
                            env={"FAKE_SAY_CODEX": right}, timeout=180)
        self.assertEqual((code, got["done"]), (0, True), got)
        verdict = {(r["task"], r["target"]): r["passed"] for r in got["rows"]}
        self.assertEqual(verdict, {("data-extract", "codex"): True, ("clock-sum", "codex"): True,
                                   ("data-extract", "agy"): False, ("clock-sum", "agy"): False}, got["rows"])
        self.assertIsNone(got["root"])                               # its temporary folders are gone
        code, st = self.js("stats", "--bench", "--by", "kind-model")
        rows = {(g["kind"], g["target"]): g for g in st["groups"]}
        self.assertEqual((rows[("data", "codex")]["check_passed"], rows[("data", "codex")]["good"]), (1, 1))
        self.assertEqual((rows[("data", "agy")]["checked"], rows[("data", "agy")]["good"]), (1, 0))      # done, and wrong: not good
        code, out, err = self.polycrew("bench", "--show", got["id"])
        self.assertIn("2 passed, 2 failed", out)
        self.assertIn("3 of 3 orders right", out)
        bad = [r["run"] for r in got["rows"] if r["target"] == "agy" and r["task"] == "data-extract"][0]
        code, out, err = self.polycrew("bench", "--void", bad, "--why", "the notes file was wrong")
        self.assertEqual(code, 0, err)
        code, st = self.js("stats", "--bench", "--by", "kind-model")
        self.assertNotIn(("data", "agy"), {(g["kind"], g["target"]) for g in st["groups"]})    # taken back: no evidence either way
        self.assertEqual(self.polycrew("bench", "--task", "juggling")[0], 2)
        code, out, err = self.polycrew("bench", "--tasks")
        self.assertIn("review-seeded", out)

    def test_a_bench_answer_never_sits_in_the_agents_folder(self):
        from polycrew_bridge import bench
        import tempfile
        folder = Path(tempfile.mkdtemp(prefix="polycrew-test-bench-"))
        try:
            spec = bench._t_vision(folder)
            self.assertEqual(sorted(p.name for p in folder.iterdir() if p.name != "__pycache__"), ["halves.png"])
            self.assertEqual(len(spec["want"]), 2)
            self.assertNotEqual(spec["want"][0], spec["want"][1])
            self.assertEqual(bench._c_vision(folder, "Left is %s and right is %s." % tuple(spec["want"]), spec["want"])[0], 1.0)
            self.assertEqual(bench._c_vision(folder, "%s %s" % (spec["want"][1], spec["want"][0]), spec["want"])[0], 0.0)
            self.assertEqual(bench._c_review(folder, '{"findings": [{"line": 2, "claim": "fails on an empty list"}, {"line": 10, '
                                             '"claim": "mutable default argument"}, {"line": 15, "claim": "never closed"}], "verdict": "fix-first"}', None)[0], 0.75)
            self.assertEqual(bench._c_write(folder, "\u0995\u0996\u0997\u0998\u0999\n\u099a\u099b\u099c\u099d\u099e\n\u099f\u09a0\u09a1\u09a2\u09a3", None)[0], 1.0)
            self.assertEqual(bench._c_write(folder, "The shop opens at nine.\nb\nc", None)[0], 0.0)
            self.assertEqual(bench._c_script(folder, "Why is coffee so costly?\nThe bean that left the farm.\nOne cup, one hour of pay.", None)[0], 1.0)
            self.assertEqual(bench._c_vision(folder, "\u09b9\u09b2\u09c1\u09a6 \u09b2\u09be\u09b2", ["yellow", "red"])[0], 1.0)   # a CLI told to answer in Bangla
            bench._t_code(folder)
            self.assertEqual(bench._c_code(folder, "", None)[0], 0.0)                     # untouched: the tests still fail
            (folder / "calc.py").write_text("def total(prices, discount):\n    return sum(prices) * (100 - discount) / 100\n\n\n"
                                            "def average(prices):\n    return total(prices, 0) / len(prices) if prices else 0\n")
            self.assertEqual(bench._c_code(folder, "", None), (1.0, "the tests pass"))     # a right fix is seen as one
            (folder / "test_calc.py").write_text("import unittest\n")
            self.assertEqual(bench._c_code(folder, "", None)[0], 0.0)                     # the tests were changed
            self.assertEqual(bench._c_debug(folder, "00:08:45,795", None)[0], 1.0)
            self.assertEqual(bench._c_debug(folder, "00:08:45,975", None)[0], 0.0)
        finally:
            import shutil
            shutil.rmtree(str(folder), ignore_errors=True)


class TestMemoryBothWays(BridgeCase):
    SAID = ("Done: the parser reads tabs now.\n\nLEARNED: The parser lives in src/parse.py, not in lib.\n"
            "- LEARNED: Run the tests with `make check`, plain unittest misses the fixtures.\nLEARNED: short\n")

    def test_what_an_agent_learned_waits_for_the_lead_and_reaches_nobody_before(self):
        code, got = self.js("run", "codex", "fix the parser", "--wait", "60", env={"FAKE_SAY_CODEX": self.SAID})
        self.assertEqual((got["state"], len(got["proposed_notes"])), ("done", 2), got)
        self.assertIn("LEARNED: the fact", self.calls("codex")[-1]["stdin"])                 # the report line asks for them
        code, out, err = self.polycrew("result", got["id"])
        self.assertIn("the agent proposed 2 notes", out)
        code, items = self.js("memory", "proposed")
        self.assertEqual([(p["run"], p["target"]) for p in items], [(got["id"], "codex")] * 2)
        self.assertIn("src/parse.py", items[0]["text"])
        code, again = self.js("run", "agy", "look at the parser", "--wait", "60", env={"FAKE_SAY_AGY": self.SAID})
        self.assertNotIn("src/parse.py", str(self.calls("agy")[-1]))                           # a proposal is given to no agent
        self.assertIsNone(again.get("proposed_notes"))                                         # and the same words are not kept twice
        self.assertEqual(self.polycrew("memory", "accept", items[0]["id"], env={"POLYCREW_DEPTH": "1"})[0], 1)   # never an agent's own doing
        code, out, err = self.polycrew("memory", "accept", items[0]["id"])
        self.assertEqual(code, 0, err)
        code, out, err = self.polycrew("memory", "drop", "all")
        self.assertIn("dropped " + items[1]["id"], out)
        self.assertEqual(self.js("memory", "proposed")[1], [])
        self.polycrew("run", "agy", "now the next step", "--wait", "60")
        self.assertIn("The parser lives in src/parse.py", str(self.calls("agy")[-1]))          # accepted: now it is a shared note
        code, later = self.js("run", "codex", "again", "--wait", "60", env={"FAKE_SAY_CODEX": self.SAID})
        self.assertEqual(len(later["proposed_notes"]), 1)                                      # what is a note already is not proposed again
        self.polycrew("status", "--refresh")
        code, out, err = self.polycrew("hook", "session-start")
        self.assertIn("notes proposed by agents, waiting for your word: 1", out)
        self.assertEqual(self.polycrew("memory", "accept", "p-000000")[0], 2)
        code, out, err = self.polycrew("memory", "accept", "all")                                   # nothing unseen becomes a note
        self.assertEqual(code, 2)
        self.assertIn("the ids you have read", err)
        self.assertEqual(len(self.js("memory", "proposed")[1]), 1)

    def test_a_note_can_be_for_one_cli_and_notes_can_be_searched(self):
        self.assertEqual(self.polycrew("memory", "add", "Codex: the sandbox has no network here.", "--for", "codex")[0], 0)
        self.assertEqual(self.polycrew("memory", "add", "The project folder is on the data disk.")[0], 0)
        self.assertEqual(self.polycrew("memory", "add", "x", "--for", "nobody")[0], 2)
        self.polycrew("run", "codex", "one", "--wait", "60")
        self.polycrew("run", "agy", "two", "--wait", "60")
        self.assertIn("the sandbox has no network", self.calls("codex")[-1]["stdin"])
        self.assertNotIn("the sandbox has no network", str(self.calls("agy")[-1]))
        self.assertIn("The project folder is on the data disk.", str(self.calls("agy")[-1]))
        code, out, err = self.polycrew("memory", "list", "project", "folder")
        self.assertIn("data disk", out)
        self.assertNotIn("sandbox", out)
        code, out, err = self.polycrew("memory", "list")
        self.assertIn("(only for codex)", out)
        self.assertIn("no note holds", self.polycrew("memory", "list", "zebra")[1])


class TestSecondReview(unittest.TestCase):
    """What the two outside reviewers found in the 0.5 code (2026-12-11), each as the case that went wrong."""

    def test_a_grade_weighs_as_its_one_run_and_only_where_the_run_counts(self):
        good = [{"state": "done", "seconds": 10} for _ in range(9)]
        plain = book.summary(good + [{"state": "done", "seconds": 10}])
        four = book.summary(good + [{"state": "done", "seconds": 10, "grade": 4}])
        self.assertEqual((plain["worth"], four["worth"]), (0.8, 0.81))    # since 0.7 a done nobody checked is 0.8, a checked 4 is 0.9
        self.assertGreater(four["score"], plain["score"])             # a 4 of 5 is good work, not a fall behind the ungraded
        cancelled = book.summary(good + [{"state": "cancelled", "grade": 1}])
        self.assertEqual(cancelled["score"], book.summary(good)["score"])
        self.assertEqual(book.summary([{"state": "done", "seconds": 1}, {"state": "done", "seconds": 101}])["seconds_mid"], 51.0)

    def test_two_findings_are_one_only_when_they_are_about_the_same_thing(self):
        a = {"file": "one/util.py", "line": 10, "claim": "the retry counter is never reset after a success"}
        self.assertFalse(review._same(a, {"file": "two/util.py", "line": 10, "claim": "the retry counter is never reset after a success"}))
        self.assertFalse(review._same(a, {"file": "one/util.py", "line": 13, "claim": "user input reaches the shell unquoted"}))
        self.assertTrue(review._same(a, {"file": "util.py", "line": 12, "claim": "after a success the retry counter keeps its value"}))
        merged = review.merge([("x", {"findings": [dict(a, severity="minor")]}),
                               ("y", {"findings": [{"file": "one/util.py", "line": 10, "severity": "blocker", "claim": "something else",
                                                    "breaks": "b", "fix": "f"}]})])
        self.assertEqual((len(merged), merged[0]["also"][0]["severity"], merged[0]["also"][0]["breaks"]), (1, "blocker", "b"))
        shown = review.text({"id": "v-1", "done": True, "verdict": "fix-first", "missing": 0, "reviewers": [], "summaries": [],
                             "findings": merged, "agreed": 1})
        self.assertIn("y says [blocker]: something else", shown)

    def test_a_reviews_answer_needs_the_whole_shape_and_survives_braces_in_prose(self):
        self.assertIsNone(review.parse_answer('{"findings": []}'))            # no verdict: not an answer anybody may count
        got = review.parse_answer('I looked at f(x) {like this} first.\n{"verdict": "ship", "summary": "s", "findings": []}\nThat is all {really}.')
        self.assertEqual(got["verdict"], "ship")
        self.assertIsNone(review.parse_answer("[" * 100000))

    def test_bench_checks_do_not_pay_for_a_loose_answer(self):
        one = json.dumps({"verdict": "fix-first", "summary": "s", "findings": [
            {"file": "util.py", "claim": "empty list, off-by-one, mutable default and a file left open: with open leak"}]})
        self.assertLess(bench._c_review(None, one, None)[0], 0.5)       # one finding answers for one seeded fault
        other = json.dumps({"verdict": "fix-first", "summary": "s", "findings": [{"file": "unrelated.py", "line": 1, "claim": "empty"}]})
        self.assertEqual(bench._c_review(None, other, None)[0], 0.0)
        loose = json.dumps([{"customer": "Rahim", "total": 135.0, "paid": 1}, {"customer": "Sadia", "total": 690, "paid": True, "x": 1},
                            {"customer": "Karim", "total": 540, "paid": False}])
        self.assertLess(bench._c_data(None, loose, None)[0], 0.5)
        self.assertEqual(bench._c_data(None, json.dumps(bench.ORDERS_WANT), None)[0], 1.0)
        self.assertEqual(bench._c_vision(None, "I rendered the picture: blue yellow", ("blue", "yellow"))[0], 1.0)


class TestEndStates(BridgeCase):
    def test_no_answer_and_no_work_is_not_a_result(self):
        code, got = self.js("run", "codex", "do it", "--raw", "--wait", "90", env={"FAKE_MODE": "empty"})
        self.assertEqual((code, got["state"], got["fail_kind"]), (1, "failed", "empty"), got)
        self.assertIn("without an answer", got["error"])
        code, got = self.js("run", "codex", "do it", "--raw", "--wait", "90", env={"FAKE_MODE": "empty", "FAKE_WRITE": "made.txt"})
        if got["files"].get("created"):                              # work without words stands, with the files line as its report
            self.assertEqual((code, got["state"]), (0, "done"), got)
            code, got = self.js("run", "codex", "do it", "--raw", "--expect", "OK", "--wait", "90",
                                env={"FAKE_MODE": "empty", "FAKE_WRITE": "made.txt"})
            self.assertEqual((code, got["state"]), (1, "failed"), got)   # but not past what the lead asked it to prove
            self.assertIn("cannot be judged", got["error"])

    def test_an_agy_model_is_judged_by_its_own_usage_group(self):
        from polycrew_bridge.adapters.agy import model_group
        groups = {"Gemini": {}, "Claude and GPT models": {}}
        self.assertEqual(model_group("gemini-4-neon-high", groups), "Gemini")
        self.assertEqual(model_group("claude-opus-5-5-high", groups), "Claude and GPT models")
        self.assertEqual(model_group("gpt-oss-200b", groups), "Claude and GPT models")
        self.assertIsNone(model_group("llama-9", groups))
        self.polycrew("status", "--refresh", env={"FAKE_MODE": "groups"})         # the Gemini group is spent, the Claude group is not
        self.config(routes={"write": ["agy", "codex"]}, targets={"agy": {"default_model": "gemini-4-neon-low"}})
        code, got = self.js("pick", "--kind", "write")
        self.assertEqual(got["target"], "codex", got)
        self.assertTrue(any(p.startswith("agy: limited") for p in got["passed_over"]), got["passed_over"])
        self.config(routes={"write": ["agy", "codex"]}, targets={"agy": {"default_model": "claude-sonnet-5"}})
        code, got = self.js("pick", "--kind", "write")
        self.assertEqual(got["target"], "agy", got)                  # the same CLI through the group that has quota left


class TestQueue(BridgeCase):
    def test_a_high_priority_run_starts_before_the_runs_that_waited_longer(self):
        self.config(max_parallel=1)
        slow = {"FAKE_MODE": "slow"}
        code, first = self.js("run", "codex", "first", "--raw", env=slow)
        code, low = self.js("run", "codex", "second", "--raw", "--priority", "low")
        code, normal = self.js("run", "codex", "third", "--raw")
        code, high = self.js("run", "codex", "fourth", "--raw", "--priority", "high")
        self.assertEqual((low["priority"], normal["priority"], high["priority"]), ("low", "normal", "high"))
        code, moved = self.js("priority", low["id"], "normal")       # the lead moves one while it waits: now it is before `normal`
        self.assertEqual((code, moved["priority"]), (0, "normal"), moved)
        for r in (first, low, normal, high):
            self.polycrew("wait", r["id"], "--timeout", "120", timeout=150)
        started = {name: self.js("result", r["id"])[1]["started"] for name, r in (("first", first), ("low", low), ("normal", normal), ("high", high))}
        self.assertLess(started["high"], started["low"])
        self.assertLess(started["low"], started["normal"])           # equal priority: the earlier one first
        self.assertEqual(self.polycrew("priority", high["id"], "low")[0], 1)          # it has ended: nothing to move
        self.assertEqual(self.polycrew("run", "codex", "x", "--priority", "urgent")[0], 2)
        self.assertEqual(list((self.home / "queue").glob("r-*.json")), [])        # nobody is left in the line

    def test_a_cli_can_be_capped_below_the_parallel_slots(self):
        self.config(max_parallel=3, targets={"gemini": {"enabled": True}, "agy": {"max_parallel": 1}})
        code, a = self.js("run", "agy", "one", "--raw", env={"FAKE_MODE": "slow"})
        code, b = self.js("run", "agy", "two", "--raw", env={"FAKE_MODE": "slow"})
        code, c = self.js("run", "codex", "three", "--raw", "--wait", "60")
        self.assertEqual(c["state"], "done")                         # another CLI is not held by agy's cap
        for r in (a, b):
            self.polycrew("wait", r["id"], "--timeout", "120", timeout=150)
        ra, rb = self.js("result", a["id"])[1], self.js("result", b["id"])[1]
        first, second = sorted((ra, rb), key=lambda r: r["started"])
        self.assertGreaterEqual(second["started"], first["ended"] - 0.05)           # one agy at a time


class TestMcpNewTools(BridgeCase):
    def test_pick_review_and_grade_are_tools_of_the_lead(self):
        import subprocess
        (self.work / "a.py").write_text("def mean(xs):\n    return sum(xs) / len(xs)\n")
        self.polycrew("status", "--refresh")
        env = dict(self.env, FAKE_SAY_CODEX=json.dumps(TestReview.A))
        p = subprocess.Popen([sys.executable, "-m", "polycrew_bridge", "mcp"], cwd=str(self.work), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)

        def call(i, name, args):
            p.stdin.write((json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": args}}) + "\n").encode())
            p.stdin.flush()
            while True:
                o = json.loads(p.stdout.readline())
                if o.get("id") == i:
                    return o["result"]["content"][0]["text"], o["result"].get("isError")

        try:
            text, bad = call(1, "bridge_pick", {"kind": "review", "table": True})
            self.assertFalse(bad, text)
            self.assertIn("use: codex", text)
            self.assertIn("why:", text)
            text, bad = call(2, "bridge_pick", {"kind": "video", "not_family": ["gemini"]})
            self.assertTrue(bad)                                     # nobody else watches a video: said, not guessed
            text, bad = call(3, "bridge_run", {"target": "auto", "kind": "review", "prompt": "look", "wait_s": 60})
            self.assertIn("picked by the bridge: codex", text)
            run_id = text.split()[1]
            text, bad = call(4, "bridge_grade", {"run": run_id, "grade": 4, "note": "found it"})
            self.assertIn("4 of 5", text)
            text, bad = call(5, "bridge_review", {"paths": ["a.py"], "cwd": str(self.work), "wait_s": 90})
            self.assertFalse(bad, text)
            self.assertIn("verdict: fix-first", text)
            self.assertIn("divides by zero", text)
            text, bad = call(6, "bridge_show", {"key": run_id})
            self.assertIn("where its time went", text)
            text, bad = call(7, "bridge_memory", {"action": "proposed"})
            self.assertIn("no agent has proposed", text)
        finally:
            p.stdin.close()
            self.assertEqual(p.wait(timeout=10), 0)
            p.stdout.close()


if __name__ == "__main__":
    unittest.main()
