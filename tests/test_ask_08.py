"""`polycrew ask`, the one call a script makes, and the client a script or an app imports (polycrew_bridge.client):
on the stand-in CLIs, so no account is needed and nothing is spent."""
import json
import os
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_bridge import ROOT, BridgeCase  # noqa: E402

SCHEMA = {"type": "object", "properties": {"verdict": {"type": "string"}}, "required": ["verdict"]}


def client():
    from polycrew_bridge import client as mod
    return mod


class TestAsk(BridgeCase):
    def schema(self):
        p = self.tmp / "schema.json"
        p.write_text(json.dumps(SCHEMA))
        return p

    def ask(self, *args, **kw):
        code, out, err = self.polycrew("ask", *args, **kw)
        lines = [x for x in out.splitlines() if x.strip()]
        self.assertEqual(len(lines), 1, (out, err))                  # one JSON object, whatever happened
        return code, json.loads(lines[0])

    def test_a_script_gets_one_json_answer_from_a_read_only_lean_run_with_no_notes(self):
        self.assertEqual(self.polycrew("memory", "add", "REMEMBER-THE-LANE-IS-TEAL", "--all")[0], 0)
        code, got = self.ask("codex", "--schema", self.schema(), "-k", "review", "Judge it.",
                             env={"FAKE_MODE": "json", "FAKE_JSON": '{"verdict": "pass"}'})
        self.assertEqual((code, got["ok"], got["data"], got["state"], got["via"]), (0, True, {"verdict": "pass"}, "done", "polycrew-bridge"))
        call = self.calls("codex")[-1]
        self.assertIn("--ephemeral", call["argv"])
        self.assertIn("features.memories=false", call["argv"])
        self.assertIn("read-only", call["argv"])
        self.assertNotIn("REMEMBER-THE-LANE-IS-TEAL", call["stdin"])          # a judge reads the question, not the lead's notes
        self.assertEqual(call["stdin"].strip(), "Judge it.")                  # and no report line is added
        run = self.js("result", got["run"])[1]
        self.assertEqual((run["src"], run["access"], run["memory"], run["lean"]), ("script", "read", False, True))
        self.assertTrue(os.path.realpath(call["cwd"]).startswith(os.path.realpath(str(self.home / "ask"))))
        self.assertFalse(os.path.exists(call["cwd"]))                         # the empty folder it made is gone again
        self.assertEqual(self.polycrew("stats", "--by", "kind-model")[0], 0)       # reading the book brings it up to date
        rows = [json.loads(x) for x in (self.home / "book.jsonl").read_text().splitlines() if x.strip()]
        self.assertEqual([r.get("src") for r in rows if r.get("run") == got["run"]], ["script"])

    def test_agy_answers_a_schema_with_its_structured_copy_and_stays_in_plan_mode_told_to_answer(self):
        twice = '{"verdict": "fail"}\n{"verdict":"fail"}\n'
        code, got = self.ask("agy", "--schema", self.schema(), "Judge it.",
                             env={"FAKE_MODE": "json", "FAKE_JSON": twice, "FAKE_STRUCT": '{"verdict": "fail"}'})
        self.assertEqual((code, got["ok"], got["data"], got.get("attempts")), (0, True, {"verdict": "fail"}, 1))
        argv = self.calls("agy")[-1]["argv"]
        self.assertEqual(argv[argv.index("--mode") + 1], "plan")              # read access is plan mode, for a script too
        self.assertNotIn("--dangerously-skip-permissions", argv)
        self.assertIn("--disable-slash-commands", argv)
        said = argv[argv.index("-p") + 1]
        self.assertTrue(said.startswith("This is one question to answer") and said.endswith("Judge it."), said)
        code, run = self.js("run", "agy", "look at it", "--access", "read", "--wait", "60")
        self.assertEqual(self.calls("agy")[-1]["argv"][self.calls("agy")[-1]["argv"].index("-p") + 1].split("\n")[0][:4], "look")   # a lead's run is as before

    def test_a_limit_a_refusal_inside_a_run_and_an_answer_with_no_json_each_say_what_they_are(self):
        code, got = self.ask("codex", "x", env={"FAKE_MODE": "limit"})
        self.assertEqual((code, got["ok"], got["kind"]), (3, False, "limited"))
        code, got = self.ask("codex", "x", env={"POLYCREW_DEPTH": "1"})
        self.assertEqual((code, got["ok"], got["kind"]), (1, False, "refused"))
        self.assertEqual(len(self.calls("codex")), 1)                         # the refused call started nothing
        code, got = self.ask("agy", "--want-json", "say hello")
        self.assertEqual((code, got["ok"], got["kind"]), (1, False, "bad_answer"))
        code, got = self.ask("nobody", "x")
        self.assertEqual((got["ok"], code != 0), (False, True))


class TestClient(BridgeCase):
    def launcher(self):
        p = self.tmp / "polycrew"
        p.write_text('#!/bin/sh\nexec "%s" -m polycrew_bridge "$@"\n' % sys.executable)
        p.chmod(p.stat().st_mode | stat.S_IXUSR)
        return str(p)

    def test_model_names_of_the_family_become_a_target_a_model_and_an_effort(self):
        nb = client()
        self.assertEqual(nb.split_model("codex/gpt-6.2-astra-xhigh"), ("codex", "gpt-6.2-astra", "xhigh"))
        self.assertEqual(nb.split_model("agy:gemini-4-neon-xhigh"), ("agy", "gemini-4-neon-xhigh", None))
        self.assertEqual(nb.split_model("gemini-3.1-pro-high"), ("agy", nb.AGY_MODEL, None))      # agy no longer takes it
        self.assertEqual(nb.split_model("codex"), ("codex", None, None))
        self.assertEqual(nb.split_model("claude/claude-opus-5-5-max")[0], "claude")
        self.assertEqual(nb.ask_model("claude/claude-opus-5-5-max", "x")["kind"], "unsupported")  # Claude is not the bridge's
        self.assertEqual((nb.media_kind("a/b.MP4"), nb.media_kind("x.wav"), nb.media_kind("x.png")), ("video", "audio", "vision"))

    def test_the_client_asks_through_the_launcher_and_names_failures_in_the_familys_words(self):
        nb = client()
        env = dict(self.env, POLYCREW_BIN=self.launcher(), FAKE_MODE="json", FAKE_JSON='{"verdict": "pass"}')
        env.pop("POLYCREW", None)
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertTrue(nb.available())
            got = nb.ask_model("codex/gpt-test-big-high", "Judge it.", schema=SCHEMA, kind="review", timeout=60)
            self.assertEqual((got["ok"], got["data"], got["effort"]), (True, {"verdict": "pass"}, "high"), got)
        call = self.calls("codex")[-1]
        self.assertEqual(call["argv"][call["argv"].index("-m") + 1], "gpt-test-big")
        with mock.patch.dict(os.environ, dict(env, FAKE_MODE="limit"), clear=True):
            got = nb.ask("codex", "x", timeout=60)
            self.assertEqual((got["ok"], got["kind"], got["bridge_kind"]), (False, "rate", "limit"), got)

    def test_a_chat_completion_goes_as_one_prompt_and_comes_back_in_the_shape_an_app_reads(self):
        nb = client()
        env = dict(self.env, POLYCREW_BIN=self.launcher())
        payload = {"model": "codex/gpt-test-big-xhigh", "max_tokens": 9000, "temperature": 0.7, "messages": [
            {"role": "system", "content": "You are the writer. Write in French."}, {"role": "user", "content": "Write the opening."}]}
        with mock.patch.dict(os.environ, env, clear=True):
            status, body = nb.complete(payload, timeout=60, kind="script")
        got = json.loads(body)
        self.assertEqual((status, got["via"], got["choices"][0]["finish_reason"]), (200, "polycrew-bridge", "stop"), body)
        self.assertTrue(got["choices"][0]["message"]["content"].strip())
        call = self.calls("codex")[-1]
        self.assertEqual((call["argv"][call["argv"].index("-m") + 1], "xhigh" in " ".join(call["argv"])), ("gpt-test-big", True))
        self.assertTrue(call["stdin"].startswith("You are answering one request as a plain completion."))
        self.assertIn("=== INSTRUCTIONS ===\nYou are the writer. Write in French.", call["stdin"])
        self.assertIn("=== REQUEST ===\nWrite the opening.", call["stdin"])
        with mock.patch.dict(os.environ, dict(env, FAKE_MODE="limit"), clear=True):
            status, body = nb.complete(payload, timeout=60)
        self.assertEqual((status, json.loads(body)["error"]["kind"], "rate limit" in body), (429, "rate", True))
        with mock.patch.dict(os.environ, env, clear=True):
            status, body = nb.complete({"model": "claude/claude-opus-5-5", "messages": []})
        self.assertEqual((status, json.loads(body)["error"]["kind"]), (502, "unsupported"))
        self.assertEqual(nb.with_effort("agy", "gemini-4-neon-xhigh", "medium"), ("gemini-4-neon-medium", None))
        self.assertEqual(nb.with_effort("codex", "gpt-6.2-astra", "high"), ("gpt-6.2-astra", "high"))

    def test_switched_off_inside_a_run_and_faked_start_nothing(self):
        nb = client()
        base = dict(self.env, POLYCREW_BIN=self.launcher())
        with mock.patch.dict(os.environ, dict(base, POLYCREW="off"), clear=True):
            self.assertEqual((nb.available(), nb.ask("codex", "x")["kind"]), (False, "unsupported"))
        with mock.patch.dict(os.environ, dict(base, POLYCREW_DEPTH="1"), clear=True):
            self.assertEqual((nb.available(), nb.ask("codex", "x")["kind"]), (False, "unsupported"))
        with mock.patch.dict(os.environ, dict(base, POLYCREW_FAKE="1"), clear=True):
            self.assertEqual((nb.available(), nb.ask("codex", "x")["ok"]), (True, True))
        fake = self.tmp / "fake.json"
        fake.write_text(json.dumps({"agy": {"verdict": "fail"}, "*": {"__error__": "no room", "__kind__": "rate"}}))
        with mock.patch.dict(os.environ, dict(base, POLYCREW_FAKE_FILE=str(fake)), clear=True):
            self.assertEqual(nb.ask("agy", "x")["data"], {"verdict": "fail"})
            self.assertEqual(nb.ask("codex", "x")["kind"], "rate")
        self.assertEqual(self.calls(), [])
        with mock.patch.dict(os.environ, dict(base), clear=True):
            self.assertEqual(nb.watch(str(self.tmp / "no-such.mp4"), "what happens?")["kind"], "unsupported")

    def test_the_clients_status_names_each_targets_state_for_a_doctor(self):
        # 2026.12.12.1: `polycrew status --json` holds its targets as {NAME: {...}}; the client read them as a list of rows
        # and told every doctor that the bridge has no target at all
        nb = client()
        with mock.patch.dict(os.environ, dict(self.env, POLYCREW_BIN=self.launcher()), clear=True):
            st = nb.status()
        self.assertEqual((st["ok"], st["installed"]), (True, True), st)
        self.assertIn("codex", st["targets"], st)
        self.assertIn("agy", st["targets"], st)
        self.assertTrue(all(isinstance(v, str) and v for v in st["targets"].values()), st)
        with mock.patch.dict(os.environ, dict(self.env, POLYCREW_BIN=self.launcher(), POLYCREW="off"), clear=True):
            self.assertEqual(nb.status()["ok"], False)


if __name__ == "__main__":
    unittest.main()
