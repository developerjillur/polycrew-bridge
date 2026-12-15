"""Release regressions: preserve answers and recognize only files the run produced."""
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_bridge import BridgeCase
from polycrew_bridge import cli, core, council, mcp_server, recover, review, runs, shrink
from polycrew_bridge.adapters.agy import Agy
from polycrew_bridge import client as client_module


class Release(BridgeCase):
    def setUp(self):
        super().setUp()
        self.brain = self.tmp / 'brain' / 'conv'
        self.brain.mkdir(parents=True)
        self.ad = Agy({'targets': {'agy': {'brain_dir': str(self.brain.parent)}}})
        self.task = {'cwd': str(self.work), 'access': 'write', 'expect': ['new-art.jpg']}

    def collect(self):
        return self.ad.collect(self.task, 'conv', time.time())

    def test_matching_output_and_alternates(self):
        for i in range(3):
            (self.brain / ('new_art_179691812408%d.jpg' % i)).write_bytes(bytes([i]))
        names = self.collect()
        self.assertEqual(len(names), 3)
        self.assertEqual((self.work / 'new-art.jpg').read_bytes(), b'\x02')
        self.assertIsNone(recover.verify(self.task, '', time.time()))
        self.assertEqual(self.collect(), [])

    def test_ambiguous_expectations_and_preexisting_links(self):
        (self.brain / 'new_art_1796918124081.jpg').write_bytes(b'photo')
        self.task['expect'] = ['new-art.jpg', 'new_art.jpg']
        self.assertEqual(self.collect(), ['new_art.jpg'])
        link = self.work / 'new-art.jpg'
        link.symlink_to(self.tmp / 'absent')
        self.task['expect'] = [link.name]
        self.collect()
        self.assertTrue(link.is_symlink())
        self.assertFalse(link.exists())

    def test_directory_is_not_a_deliverable(self):
        (self.work / 'new-art.jpg').mkdir()
        self.assertIsNotNone(recover.verify(self.task, '', time.time()))

    def test_cleanup_ignores_unowned_files(self):
        folder = self.work / ('a' * 16)
        folder.mkdir()
        file = folder / 'keep.txt'
        file.write_text('keep')
        os.utime(file, (1, 1))
        with patch.dict(os.environ, self.env):
            shrink._prune(str(self.work), '')
        self.assertTrue(file.is_file())

    def test_version_and_caps(self):
        self.assertEqual(self.polycrew('--version'), self.polycrew('version'))
        self.assertIn('100 MB', self.polycrew('caps', 'agy')[1])

    def test_failed_text_is_not_a_deliverable(self):
        args = cli.parser().parse_args(['result', 'r-12345678', '--text'])
        with patch('sys.stdout') as out, patch('sys.stderr') as err:
            self.assertTrue(cli._show(args, {'id':'r-12345678', 'state':'timeout', 'text':'partial'}))
            out.write.assert_not_called()
            self.assertIn('timeout', str(err.write.call_args))

    def test_page_from_mcp(self):
        text = '\u0995\u0996\u0997\u0998\u0999😀\n' * 3000
        r = {'id':'r-aabbccdd', 'state':'done', 'text':text, 'target':'agy', 'session':'s-123456'}
        parts = []
        with patch.object(runs, 'result', return_value=r), patch.object(runs, 'mark_seen'):
            a = {'run':r['id'], 'offset':0, 'limit':4000}
            for i in range(10):
                body, err = mcp_server._call('bridge_result', a, None, None)
                self.assertFalse(err)
                page = json.loads(body)
                parts.append(page['text'])
                if page['next_offset'] is None:
                    break
                a.update(offset=page['next_offset'], sha256=page['sha256'])
            self.assertEqual(''.join(parts), text)
            r['text'] += 'x'
            with self.assertRaises(core.BridgeError):
                mcp_server._call('bridge_result', a, None, None)

    def test_client_json_preserves_unicode_line_boundaries(self):
        text = 'a b c\u0085d'
        proc = subprocess.CompletedProcess([], 0, json.dumps({'ok':True,'text':text}, ensure_ascii=False), '')
        with patch.dict(os.environ, self.env, clear=True), patch.object(client_module, 'binary', return_value='polycrew'), patch('subprocess.run', return_value=proc):
            self.assertEqual(client_module.ask('agy','hello')['text'], text)

    def test_whole_reviews_and_explicit_council_limits(self):
        long = 'z' * 1400
        f = review.merge([('one', {'findings':[dict(claim=long, breaks=long, fix=long)]})])[0]
        self.assertEqual((f['claim'], f['breaks'], f['fix']), (long, long, long))
        got = council.read_first(json.dumps({'position':'x','points':[{'claim':long}]}))
        self.assertTrue(got['shortened'])

    def test_tiny_terminal_limit_never_prints_whole_answer(self):
        with patch.dict(os.environ, self.env):
            self.assertNotIn('123456789', runs.cut_answer({'id':'r-12345678'}, '123456789', 2))

    def test_bare_wait_is_not_instant_for_panels(self):
        self.assertIn('--wait=540', cli.spell_out(['review','--wait','something.py']))
        self.assertIn('--wait=0', cli.spell_out(['run','codex','--wait','something']))

    def test_queue_does_not_consume_execution_budget(self):
        queued = dict(id='r-12345678', state='queued', created=10)
        started = dict(queued, state='running', started=234)
        done = dict(started, state='done')
        with patch.object(runs, 'wait', side_effect=[queued, started, done]) as wait, patch.object(core, 'now', return_value=234):
            got = cli._ask_wait(queued, 150, 600)
        self.assertEqual(got['state'], 'done')
        self.assertGreaterEqual(wait.call_args.kwargs['timeout'], 150)

    def test_a_queue_timeout_is_named(self):
        queued = dict(id='r-12345678', state='queued', created=10)
        with patch.object(runs, 'wait', return_value=queued), patch.object(core, 'now', return_value=611):
            self.assertEqual(cli._ask_wait(queued, 150, 600)['state'], 'queued')

    def test_blocked_script_is_not_a_success(self):
        code, out, err = self.polycrew('ask', 'agy', 'read it', env={'FAKE_SAY_AGY':'BLOCKED: cannot read the attachment'})
        got = json.loads(out)
        self.assertEqual((code, got['ok'], got['kind']), (1, False, 'blocked'))

    def test_ambiguous_normalized_picture_names_are_not_guessed(self):
        for name in ('new_art', 'new-art'):
            (self.brain / (name + '_1796918124081.jpg')).write_bytes(name.encode())
        self.collect()
        self.assertEqual((self.work / 'new-art.jpg').read_bytes(), b'new-art')

    def test_blocked_answer_without_grade_is_not_positive_evidence(self):
        from polycrew_bridge import book
        self.assertIsNone(book.value({'state':'done', 'blocked':True}))
        row = book.row_of({'id':'r-00000001', 'target':'agy', 'state':'done', 'blocked':'cannot open input'})
        self.assertIs(row['blocked'], True)
        self.assertIsNone(book.value(row))

    def test_mcp_style_list_and_caps(self):
        self.assertEqual(self.js('list', '--running-only'), (0, []))
        self.assertEqual(self.js('list', '--limit', 2), (0, []))
        self.assertIn('100 MB', self.polycrew('status', '--detail', 'caps')[1])

    def test_review_lookup_and_inline_rubric(self):
        (self.work / 'doc.txt').write_text('check me')
        answer = json.dumps({'verdict':'ship', 'findings':[]})
        code, rec = self.js('review', 'doc.txt', '--by', 'codex', '--rubric-text', 'Keep each sentence clear.',
                            '--wait', '45', env={'FAKE_SAY_CODEX': answer})
        self.assertEqual(code, 0)
        self.assertEqual(self.js('show', rec['id'])[1]['verdict'], 'ship')
        with patch.dict(os.environ, self.env, clear=True):
            text, bad = mcp_server._call('bridge_show', {'key':rec['id']}, None, None)
        self.assertFalse(bad)
        self.assertIn('verdict: ship', text)
        self.assertIn('Keep each sentence clear.', self.calls('codex')[-1]['stdin'])

    def test_large_diff_is_available_as_an_attachment(self):
        repo = self.work
        def git(*args):
            subprocess.run(['git', '-C', str(repo), *args], check=True, env=self.env, capture_output=True)
        git('init')
        path = repo / 'data.txt'
        path.write_text('before')
        git('add', 'data.txt')
        git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.test', 'commit', '-m', 'Start')
        path.write_text('after\n' * 70000 + 'LAST LINE\n')
        self.assertIn('LAST LINE', review._diff(str(repo), 'HEAD'))
