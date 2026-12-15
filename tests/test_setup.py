"""Installation checks run only in a throwaway home with a recording stand-in."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent


class Installer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.bin = self.home / '.local/bin'
        self.bin.mkdir(parents=True)
        self.env = dict(HOME=str(self.home), PATH=str(self.bin) + ':/usr/bin:/bin', POLYCREW_PYTHON=sys.executable)
        fake = self.bin / 'claude'
        fake.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$HOME/calls"\necho polycrew-bridge@polycrew-local\n')
        fake.chmod(0o700)

    def command(self, option):
        return subprocess.run([str(ROOT / 'setup.sh'), option], env=self.env, capture_output=True, timeout=30)

    def test_check_is_read_only(self):
        self.command('--check')
        self.assertFalse((self.home / '.polycrew').exists())
        self.assertFalse((self.home / 'calls').exists())

    def test_check_honors_interpreter_selection(self):
        self.env['POLYCREW_PYTHON'] = str(self.home / 'absent')
        self.assertEqual(self.command('--check').returncode, 2)

    def test_other_checkout_cannot_uninstall(self):
        link = self.bin / 'polycrew'
        link.symlink_to(self.home / 'other')
        self.assertNotEqual(self.command('--uninstall').returncode, 0)
        self.assertTrue(link.is_symlink())
        self.assertFalse((self.home / 'calls').exists())

    def test_unknown_marketplace_is_preserved(self):
        link = self.bin / 'polycrew'
        link.symlink_to(ROOT / 'bin/polycrew')
        self.assertNotEqual(self.command('--uninstall').returncode, 0)
        self.assertTrue(link.is_symlink())
        self.assertNotIn('plugin uninstall', (self.home / 'calls').read_text())
