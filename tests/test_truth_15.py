"""`polycrew check`: claims with no evidence beside them, paths and lines that do not exist, numbers and quotes a cited file does
not hold, the sentences that are not claims, the delivery block, the command line and the MCP tool."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_bridge import BridgeCase  # noqa: E402
from polycrew_bridge import truth  # noqa: E402


class TruthCase(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.root = Path(self._d.name)
        (self.root / "src").mkdir()
        (self.root / "src" / "app.py").write_text("line one\nline two\nline three\n")
        (self.root / "report.txt").write_text("coverage 87%\nversion 2.4.1\nthe build took 31 tests\nThe cache is cleared on every start.\n")

    def tearDown(self):
        self._d.cleanup()

    def kinds(self, text, kind="answer"):
        return [f["kind"] for f in truth.check(text, root=str(self.root), kind=kind)["findings"]]

    def one(self, text, kind="answer"):
        got = truth.check(text, root=str(self.root), kind=kind)["findings"]
        self.assertEqual(len(got), 1, got)
        return got[0]


class TestPaths(TruthCase):
    def test_a_path_that_is_not_there_is_found_with_its_line_and_a_fix(self):
        f = self.one("Intro line.\n\nThe code is in `src/missing.py` now.")
        self.assertEqual((f["kind"], f["line"]), ("path", 3))
        self.assertIn("does not exist under", f["message"])
        self.assertIn("correct the path", f["fix"])

    def test_paths_that_exist_and_lines_inside_the_file_pass(self):
        self.assertEqual(self.kinds("See `src/app.py:2` and `src/app.py:1-3`, and `report.txt`."), [])
        self.assertEqual(self.kinds("The file src/app.py holds the loop."), [])

    def test_a_line_beyond_the_end_of_the_file_is_found(self):
        f = self.one("The bug is at `src/app.py:99`.")
        self.assertEqual(f["kind"], "line")
        self.assertIn("has 3 lines, not 99", f["message"])

    def test_a_planned_a_removed_or_an_example_path_is_not_a_claim(self):
        for text in ("I will create `src/new.py` next.", "`src/old.py` was removed and no longer exists.",
                     "For example, `src/example.py` could hold it.", "The path is not `src/ghost.py`, it does not exist."):
            self.assertEqual(self.kinds(text), [], text)

    def test_paths_in_a_code_fence_and_words_that_only_look_like_paths_are_left_alone(self):
        self.assertEqual(self.kinds("Run this:\n\n```\ncat src/nothing.py\n```\n"), [])
        self.assertEqual(self.kinds("It is a TCP/IP and and/or matter, 30 ms/frame, n/a, Node.js and `python3`."), [])
        self.assertEqual(self.kinds("Documented at https://example.test/docs/page.html for the details."), [])
        self.assertEqual(self.kinds("Set `gateway.url` and clone `someone/some-repo`, then read `1.2.3`."), [])        # a setting, a repository slug, a version

    def test_a_home_folder_path_is_checked_there(self):
        f = self.one("The notes are in `~/no-such-folder-here/notes.md`.")
        self.assertEqual(f["kind"], "path")
        self.assertIn("home folder", f["message"])


class TestNumbersAndQuotes(TruthCase):
    def test_a_figure_the_cited_file_does_not_hold_is_found(self):
        f = self.one("Coverage is 91% (see `report.txt`).")
        self.assertEqual(f["kind"], "number")
        self.assertIn("91% is not found in report.txt", f["message"])
        self.assertEqual(self.kinds("Coverage is 87% (see `report.txt`)."), [])

    def test_versions_and_counts_are_read_too(self):
        self.assertEqual(self.kinds("The build is version 2.4.1, from `report.txt`."), [])
        self.assertEqual(self.kinds("The build is version 2.5.0, from `report.txt`."), ["number"])
        self.assertEqual(self.kinds("`report.txt` says 31 tests ran."), [])
        self.assertEqual(self.kinds("`report.txt` says 33 tests ran."), ["number"])

    def test_a_file_named_in_another_sentence_is_not_the_source_of_a_figure(self):
        text = "I ran `python3 -m unittest`: Ran 33 tests, OK, after the last change. The notes are in `report.txt`."
        self.assertEqual(self.kinds(text), [])                                                   # the notes are not where the 33 came from
        self.assertEqual(self.kinds("Coverage is 91%. See `report.txt`."), ["number"])          # a sentence that begins with "See" is the source
        self.assertEqual(self.kinds("Coverage is 87%. See `report.txt`."), [])
        self.assertEqual(self.kinds("- Coverage is 91%\n  - source: `report.txt`\n"), ["number"])  # a sub-bullet names it
        self.assertEqual(self.kinds("- Coverage is 87%\n  - source: `report.txt`\n"), [])

    def test_a_number_with_no_cited_file_is_not_checked(self):
        self.assertEqual(self.kinds("Coverage is 91% and the version is 9.9.9."), [])

    def test_a_quoted_line_must_be_in_the_cited_file(self):
        self.assertEqual(self.kinds('`report.txt` says "The cache is cleared on every start".'), [])
        f = self.one('`report.txt` says "The cache is never cleared at all".')
        self.assertEqual(f["kind"], "quote")
        self.assertIn("not found in report.txt", f["message"])

    def test_a_blockquote_is_checked_against_the_file_named_beside_it(self):
        ok = "From `report.txt`:\n\n> The cache is cleared on every start.\n"
        self.assertEqual(self.kinds(ok), [])
        bad = "From `report.txt`:\n\n> The cache is kept for a week.\n"
        f = self.one(bad)
        self.assertEqual((f["kind"], f["line"]), ("quote", 3))


class TestClaims(TruthCase):
    def test_tests_pass_needs_a_result_beside_it(self):
        f = self.one("All the work is in. Tests pass.")
        self.assertEqual(f["kind"], "tests")
        self.assertIn("Ran 31 tests", f["fix"])
        for good in ("Tests pass: `python3 -m unittest` Ran 31 tests, OK.", "All tests pass, 31 passed.", "The tests are green (exit 0).",
                     "Tests pass.\n\n```\nRan 31 tests in 4.2s\n\nOK\n```\n", "- Tests pass\n  - `make test`: 31 passed\n"):
            self.assertEqual(self.kinds(good), [], good)
        self.assertEqual(self.kinds("- Tests pass\n- Docs updated: `make test` 31 passed"), ["tests"])   # the next bullet is no evidence

    def test_done_and_fixed_need_evidence_and_not_verified_is_an_honest_answer(self):
        self.assertEqual(self.kinds("I fixed the parser."), ["done"])
        self.assertEqual(self.kinds("The bug is fixed."), ["done"])
        self.assertEqual(self.kinds("Done."), ["done"])
        self.assertEqual(self.kinds("It works now."), ["done"])
        for good in ("I fixed the parser, shown at `src/app.py:2`.", "I fixed the parser: see https://example.test/pull/4.",
                     "I fixed the parser. `python3 -m unittest` gave Ran 4 tests, OK.", "I fixed the parser. Not verified: Windows.",
                     "I fixed the parser (exit 0)."):
            self.assertEqual(self.kinds(good), [], good)

    def test_pushed_committed_merged_and_released_each_need_their_own_evidence(self):
        self.assertEqual(self.kinds("I pushed it to origin."), ["vcs"])
        self.assertEqual(self.kinds("I committed the change."), ["vcs"])
        self.assertEqual(self.kinds("The release is live."), ["vcs"])
        self.assertEqual(self.kinds("I committed the change as 1a2b3c4d."), [])
        self.assertEqual(self.kinds("I pushed it.\n\n```\nTo github.com:a/b.git\n   1a2b3c4..5d6e7f8  main -> main\n```\n"), [])
        self.assertEqual(self.kinds("I committed it as 1a2b3c4d."), [])
        self.assertEqual(self.kinds("I pushed it as 1a2b3c4d."), ["vcs"])                 # a commit is not a push
        self.assertEqual(self.kinds("Version 1.2.0 was released: https://example.test/releases/1.2.0"), [])

    def test_sentences_that_are_not_claims_are_not_read_as_claims(self):
        for text in ("If the tests pass, I will push.", "Will the tests pass?", "Tests should pass after the next change.",
                     "I have not fixed the parser.", "Nothing was pushed.", "The tests did not pass.", "I think it is fixed.",
                     "It may be done by Friday.", "I will fix the parser tomorrow.", "- [ ] fixed the parser", "> I fixed everything.",
                     "A well done steak and a fixed price menu."):
            self.assertEqual(self.kinds(text), [], text)

    def test_certainty_words_and_unnamed_authorities_need_a_source(self):
        self.assertEqual(self.kinds("This is definitely correct."), ["certainty"])
        self.assertEqual(self.kinds("The change is guaranteed to be safe."), ["certainty"])
        self.assertEqual(self.kinds("Studies show that it is faster."), ["authority"])
        self.assertEqual(self.kinds("Studies show that it is faster [1]."), [])
        self.assertEqual(self.kinds("Studies show that it is faster (Smith, 2024)."), [])
        self.assertEqual(self.kinds("This is definitely correct: measured, exit 0."), [])

    def test_placeholders_are_always_a_finding_unless_they_are_code(self):
        self.assertEqual(self.kinds("TODO fill this in."), ["placeholder"])
        self.assertEqual(self.kinds("Dear {{name}}, welcome."), ["placeholder"])
        self.assertEqual(self.kinds("Lorem ipsum dolor sit amet."), ["placeholder"])
        self.assertEqual(self.kinds("Search the code for `TODO` markers."), [])
        self.assertEqual(self.kinds("Use a placeholder such as {{name}} in templates."), [])

    def test_a_delivery_report_needs_its_closing_block(self):
        text = "I fixed the parser (exit 0).\n"
        f = self.one(text, kind="delivery")
        self.assertEqual(f["kind"], "report")
        self.assertIn("Status, Evidence, Not verified, Next (missing: status, evidence, not verified, next)", f["fix"])
        full = ("Status: done\nEvidence:\n- `python3 -m unittest`: Ran 31 tests, OK\nNot verified: Windows\nNext: none\n")
        self.assertEqual(self.kinds(full, kind="delivery"), [])
        partial = "Status: partly done\nEvidence:\n- `make test`: 3 passed\nNext: none\n"
        self.assertIn("not verified", self.one(partial, kind="delivery")["fix"])

    def test_a_status_line_takes_the_whole_block_as_its_evidence(self):
        self.assertEqual(self.kinds("Status: done\nEvidence:\n- `python3 -m unittest`: Ran 31 tests, OK\nNot verified: Windows\nNext: none\n"), [])
        self.assertEqual(self.kinds("Status: done\nEvidence: none\nNot verified: everything\nNext: none\n"), [])   # it says what it did not check

    def test_a_clean_ordinary_report_has_no_findings(self):
        text = ("# Notes\n\nThe loader reads `report.txt` and `src/app.py:3`. Coverage was 87% in `report.txt`.\n\n"
                "- I ran `python3 -m unittest`: Ran 31 tests, OK, after the last change.\n- Open: the Windows path, not checked.\n\n"
                "```\nTODO is fine inside a code block\n```\n")
        self.assertEqual(truth.check(text, root=str(self.root))["findings"], [])

    def test_findings_are_ordered_by_line_and_carry_what_a_reader_needs(self):
        res = truth.check("I fixed it.\n\nTests pass.\n\nTODO later.\n", root=str(self.root))
        self.assertFalse(res["ok"])
        self.assertEqual([f["line"] for f in res["findings"]], [1, 3, 5])
        for f in res["findings"]:
            self.assertTrue({"line", "kind", "text", "message", "fix"} <= set(f))
        self.assertEqual(res["counts"], {"done": 1, "tests": 1, "placeholder": 1})
        self.assertTrue(res["limits"])
        self.assertIn("L3 [tests]", truth.text_of(res))


class TestCommand(BridgeCase):
    def test_a_clean_file_exits_0_and_a_file_with_findings_exits_1(self):
        (self.work / "ok.md").write_text("I ran `python3 -m unittest`: Ran 3 tests, OK.\n")
        (self.work / "bad.md").write_text("I fixed it. Tests pass.\nThe code is in `src/missing.py`.\n")
        code, out, err = self.polycrew("check", "ok.md")
        self.assertEqual(code, 0, out + err)
        self.assertIn("clean", out)
        code, out, err = self.polycrew("check", "bad.md")
        self.assertEqual(code, 1)
        self.assertIn("L1 [tests]", out)
        self.assertIn("L2 [path]", out)
        self.assertIn("reword:", out)

    def test_standard_input_json_and_root(self):
        (self.work / "sub").mkdir()
        (self.work / "sub" / "a.py").write_text("x\n")
        code, got = self.js("check", "-", "--root", str(self.work / "sub"), stdin="The code is in `a.py` and `b.py`.\n")
        self.assertEqual(code, 1)
        self.assertEqual([f["kind"] for f in got["findings"]], ["path"])
        self.assertIn("b.py", got["findings"][0]["message"])
        code, out, err = self.polycrew("check", "-", "--root", str(self.work / "sub"), stdin="The code is in `a.py`.\n")
        self.assertEqual(code, 0)

    def test_a_missing_file_or_root_is_a_usage_error(self):
        code, out, err = self.polycrew("check", "nope.md")
        self.assertEqual(code, 2)
        self.assertIn("cannot read nope.md", err)
        code, out, err = self.polycrew("check", "-", "--root", "/no/such/folder", stdin="x")
        self.assertEqual(code, 2)

    def test_delivery_kind_asks_for_the_closing_block(self):
        (self.work / "r.md").write_text("I ran `make test`: 3 passed.\n")
        self.assertEqual(self.polycrew("check", "r.md")[0], 0)
        code, out, err = self.polycrew("check", "r.md", "--kind", "delivery")
        self.assertEqual(code, 1)
        self.assertIn("[report]", out)

    def test_the_mcp_tool_checks_text_and_a_file(self):
        (self.work / "r.md").write_text("Tests pass.\n")
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                 {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "bridge_check", "arguments": {
                     "text": "I fixed the parser. Tests pass.", "root": str(self.work)}}},
                 {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "bridge_check", "arguments": {
                     "file": str(self.work / "r.md"), "root": str(self.work)}}},
                 {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "bridge_check", "arguments": {
                     "text": "Ran 3 tests, OK. I ran `make test`."}}},
                 {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "bridge_check", "arguments": {}}}]
        code, out, err = self.polycrew("mcp", stdin="\n".join(json.dumps(l) for l in lines) + "\n", timeout=60)
        rows = {r["id"]: r["result"] for r in map(json.loads, out.strip().splitlines()) if "id" in r and "result" in r}
        self.assertIn("2 findings in the text", rows[2]["content"][0]["text"])
        self.assertIn("[tests]", rows[3]["content"][0]["text"])
        self.assertIn("r.md", rows[3]["content"][0]["text"])
        self.assertIn("clean", rows[4]["content"][0]["text"])
        self.assertTrue(rows[5]["isError"])


if __name__ == "__main__":
    unittest.main()
