"""Only vendor CLI results drive account state; raw output never leaves the backend."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import os
import shutil
import subprocess
import tempfile
import time
import sys
import json
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / 'apps/dev-monitor/backend'))

spec = importlib.util.spec_from_file_location('accounts', Path(__file__).parents[1] / 'apps/dev-monitor/backend/accounts.py')
accounts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(accounts)


class AccountsTests(unittest.TestCase):
    def test_installed_account_panel_is_optional_and_removed_with_app(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(accounts, 'status_one',
                side_effect=lambda agent: dict(id=agent, logged_in=False)):
            self.assertNotIn('account_panel', accounts.status(directory))
            panel = Path(directory) / 'web/accounts/porthole.json'
            panel.parent.mkdir(parents=True)
            panel.write_text(json.dumps(dict(account_panel='/stationdesk-accounts/panel.html?p=accounts&embed=1')))
            configured = accounts.status(directory)
            self.assertEqual('/stationdesk-accounts/panel.html?p=accounts&embed=1', configured['account_panel'])
            self.assertEqual(4, len(configured['agents']))
            panel.write_text('invalid json')
            self.assertNotIn('account_panel', accounts.status(directory))
            panel.unlink()
            self.assertNotIn('account_panel', accounts.status(directory))

    def test_account_alert_lights_the_ring_and_only_raises_it(self):
        # The installed accounts app supplies provider notices. Only exhaustion and
        # login faults reach the box ring, and both old and new tabs explain that choice.
        grades = {}

        class Opened:
            def __init__(self, url, timeout):
                if url not in grades:
                    raise OSError('refused')
                self.body = json.dumps(grades[url]).encode()
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return self.body

        url = 'http://127.0.0.1:19904/acct-alert'
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(accounts, 'status_one', side_effect=lambda agent: dict(id=agent, logged_in=True)), \
                patch.object(accounts.urllib.request, 'urlopen', Opened):
            panel = Path(directory) / 'web/accounts/porthole.json'
            panel.parent.mkdir(parents=True)
            panel.write_text(json.dumps(dict(account_panel='/p', account_alert=url)))
            self.assertEqual('ok', accounts.status(directory)['status'])
            grades[url] = dict(ok=True, level='crit', reason='usage', use5h=None, use7d=100,
                               reset7d='2026-11-08T13:00:00Z', thresholds={}, claudeWindow='7d')
            grades[url]['notices'] = [dict(level='crit', kind='quota', agent='claude', window='7d', use=100,
                                            reset='2026-11-08T13:00:00Z', group=None, exhausted=True)]
            spent = accounts.status(directory)
            # A spent account stops every session of its provider: every app shows it (2026-12-01).
            self.assertEqual('critical', spent['status'])
            self.assertEqual(grades[url]['notices'][0], spent['notice'])
            self.assertEqual(dict(level='crit', reason='usage', use7d=100,
                                  reset7d='2026-11-08T13:00:00Z', thresholds={}, claudeWindow='7d'),
                             spent['account_alert'])
            self.assertEqual(dict(claude=spent['notice']), spent['notices'])
            # Mixed deployment: older accounts apps report 96% as critical.
            claude = dict(level='warn', kind='quota', agent='claude', window='7d', use=96, exhausted=False)
            old_claude = dict(claude, level='crit')
            del old_claude['exhausted']
            grades[url] = dict(level='crit', reason='usage', use7d=96, notices=[old_claude])
            low = accounts.status(directory)
            self.assertEqual(claude, low['notices']['claude'])
            self.assertIsNone(low['notice'])
            self.assertEqual('ok', low['status'])
            self.assertNotIn('account_alert', low)
            old_claude['use'] = 100
            self.assertEqual(True, accounts.status(directory)['notice']['exhausted'])
            # Gemini (agy) and OpenCode are graded too, and their fields reach the Porthole.
            grades[url] = dict(level='crit', reason='agy', agyUse=100, agyWindow='5h', agyGroup='GEMINI MODELS',
                               agyReset='2026-11-26T13:00:00Z', agyErr='private detail')
            agy = dict(level='crit', kind='quota', agent='agy', window='5h', use=100,
                       reset='2026-11-26T13:00:00Z', group='GEMINI MODELS', exhausted=True)
            grades[url]['notices'] = [agy, claude]
            gemini = accounts.status(directory)
            self.assertEqual(dict(agy=agy, claude=claude), gemini['notices'])
            self.assertEqual(('critical', agy), (gemini['status'], gemini['notice']))
            opencode = dict(level='crit', kind='quota', agent='opencode', window='monthly', use=100, exhausted=True)
            grades[url] = dict(level='crit', reason='opencode', use7d=7, reset7d='2026-12-11T00:00:00Z',
                               opencodeUse=100, opencodeWindow='monthly', notices=[opencode])
            spent_key = accounts.status(directory)
            self.assertEqual(('critical', opencode), (spent_key['status'], spent_key['notice']))
            scoped = accounts.status(directory, session_scope=True)
            self.assertEqual(dict(notice=None, notices=spent_key['notices'], account_panel='/p'), scoped)
            # Pre-#155 browsers mistake an unfamiliar aggregate reason for Claude's quota.
            self.assertNotIn('account_alert', spent_key)
            revoked = dict(level='crit', kind='signed-out', agent='codex')
            grades[url] = dict(level='crit', reason='codex-login', notices=[revoked])
            signed_out_in_provider = accounts.status(directory)
            self.assertEqual(revoked, signed_out_in_provider['notice'])
            self.assertEqual(dict(level='crit', reason='codex-login'), signed_out_in_provider['account_alert'])
            # A sign-in fault reaches every app too; the more severe box notice comes first.
            expired = dict(level='warn', kind='key-expired', agent='opencode')
            grades[url] = dict(level='crit', reason='agy', notices=[claude, expired])
            boxed = accounts.status(directory)
            self.assertEqual('warning', boxed['status'])
            self.assertEqual(expired, boxed['notice'])
            self.assertEqual(dict(claude=claude, opencode=expired), boxed['notices'])
            grades[url] = dict(level='crit', reason='agy', notices=[expired, agy])
            self.assertEqual(agy, accounts.status(directory)['notice'])
            grades[url] = dict(level='warn', reason='usage', use7d=90)
            legacy = accounts.status(directory)
            self.assertEqual('ok', legacy['status'])
            self.assertIsNone(legacy['notice'])
            self.assertNotIn('account_alert', legacy)
            grades[url] = dict(level='none')
            self.assertEqual('ok', accounts.status(directory)['status'])
            panel.write_text(json.dumps(dict(account_panel='/p', account_alert='https://elsewhere.example/acct-alert')))
            self.assertNotIn('account_alert', accounts.status(directory))
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(accounts, 'status_one', side_effect=lambda agent: dict(id=agent, logged_in=False)), \
                patch.object(accounts.urllib.request, 'urlopen', Opened):
            (Path(directory) / 'state').mkdir()
            (Path(directory) / 'state/accounts.json').write_text(json.dumps(dict(logged_in=['claude'])))
            panel = Path(directory) / 'web/accounts/porthole.json'
            panel.parent.mkdir(parents=True)
            panel.write_text(json.dumps(dict(account_panel='/p', account_alert=url)))
            grades[url] = dict(level='warn', reason='usage', use7d=90)
            signed_out = accounts.status(directory)
            self.assertEqual('critical', signed_out['status'])
            self.assertEqual(dict(level='crit', kind='signed-out', agent='claude'), signed_out['notice'])

    def test_status_recognizes_logout_and_hides_output(self):
        samples = [('claude', '{"loggedIn":false,"email":"private"}', 1),
                   ('codex', 'Not logged in', 1),
                   ('opencode', '└  0 credentials', 0)]
        with patch.object(accounts, 'executable', return_value='/vendor/cli'):
            for agent, output, code in samples:
                with patch.object(accounts.subprocess, 'run', return_value=SimpleNamespace(stdout=output, stderr='', returncode=code)):
                    row = accounts.status_one(agent)
                    self.assertIs(row['logged_in'], False)
                    self.assertEqual(row['status'], 'logged_out')
                    self.assertNotIn('private', str(row))
            with patch.object(accounts.subprocess, 'run') as run:
                self.assertEqual('unsupported', accounts.status_one('agy')['status'])
                run.assert_not_called()

    def test_signed_in_status_carries_only_named_fields(self):
        samples = [('claude', json.dumps(dict(loggedIn=True, email='owner@example.com', subscriptionType='max',
                                              orgId='secret-org', configDirectory='/home/owner/.claude')), 0,
                    dict(plan='Max', email='owner@example.com')),
                   ('codex', 'Logged in using an API key - sk-proj-***abcd', 0, dict(method='API key')),
                   ('codex', 'Logged in using ChatGPT', 0, dict(method='ChatGPT')),
                   ('opencode', '┌  Credentials ~/.local/share/opencode/auth.json\n│\n●  OpenAI \x1b[90mapi\n│\n●  Anthropic \x1b[90mapi\n│\n└  2 credentials\n\n'
                                '┌  Environment\n│\n●  Google \x1b[90mGEMINI_API_KEY\n│\n└  1 environment variable', 0,
                    dict(credentials=2, providers=['OpenAI', 'Anthropic']))]
        with patch.object(accounts, 'executable', return_value='/vendor/cli'):
            for agent, output, code, expected in samples:
                with self.subTest(agent=agent), patch.object(accounts.subprocess, 'run', return_value=SimpleNamespace(stdout=output, stderr='', returncode=code)):
                    row = accounts.status_one(agent)
                    self.assertEqual('logged_in', row['status'])
                    self.assertEqual(expected, {key: row[key] for key in expected})
                    self.assertEqual({'id', 'installed', 'logged_in', 'status', *expected}, set(row))
                    for leaked in ('secret-org', '/home/owner', 'sk-proj'):
                        self.assertNotIn(leaked, str(row))

    def test_cli_failure_is_unknown_and_logout_drives_red_ring(self):
        with patch.object(accounts, 'executable', return_value='/vendor/cli'), patch.object(accounts.subprocess, 'run', return_value=SimpleNamespace(stdout='bad output', stderr='', returncode=1)):
            self.assertIsNone(accounts.status_one('codex')['logged_in'])
        with tempfile.TemporaryDirectory() as directory:
            current = dict.fromkeys(accounts.COMMANDS, False)
            def row(agent):
                return dict(id=agent, logged_in=current[agent])
            with patch.object(accounts, 'status_one', side_effect=row):
                # Unknown / unsupported on a fresh install also stays stationary.
                current['agy'] = None
                first = accounts.status(directory)
                self.assertEqual('ok', first['status'])
                self.assertTrue(first['needs_login'])
                current['codex'] = True
                signed_in = accounts.status(directory)
                self.assertEqual('ok', signed_in['status'])
                self.assertFalse(signed_in['needs_login'])
                self.assertEqual({'logged_in': ['codex']}, json.loads((Path(directory) / 'state/accounts.json').read_text()))
                self.assertEqual(['codex'], signed_in['known'])
                current['codex'] = False
                for _ in range(2):
                    self.assertEqual('critical', accounts.status(directory)['status'])
                current['codex'] = None
                # A status check that merely failed reaches Paseo, not the box ring.
                unknown = accounts.status(directory)
                self.assertEqual('ok', unknown['status'])
                self.assertEqual(dict(level='warn', kind='unknown', agent='codex'), unknown['notices']['codex'])
                current['codex'] = True
                self.assertEqual('ok', accounts.status(directory)['status'])

    @unittest.skipIf(shutil.which('tmux') is None, 'tmux is not installed')
    def test_sign_in_reads_link_and_hands_input_through_tmux(self):
        # Fake CLIs print what the real ones printed on 2026-10-30, then record their input.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scripts = {
                'claude': 'echo "If the browser didn\'t open, visit: https://claude.com/cai/oauth/authorize?code=true&state=x"; '
                          'printf "Paste code here if prompted > "; read code; echo "$code" > got',
                'codex': 'echo "   https://auth.openai.com/codex/device"; echo "2. Enter this one-time code (expires in 15 minutes)"; '
                         'echo "   PEFB-WHRWW"; sleep 30',
                'opencode': 'echo "$@" > args; echo "◆  Enter your API key"; read key; echo "$key" > got',
                'agy': 'echo " Select login method:"; read pick; echo " https://accounts.google.com/o/oauth2/auth?x=1"; '
                       'echo " paste the authorization code below:"; read code; echo "$code" > got; '
                       '[ "$code" = bad ] && exit 1; clear; echo " Signed in"; sleep 30',
            }
            for agent, body in scripts.items():
                (root / agent).write_text('#!/bin/sh\ncd "%s"\n%s\n' % (root, body))
                (root / agent).chmod(0o755)
            socket = 'stationdesk-test-%d' % os.getpid()
            try:
                with patch.object(accounts, 'TMUX_SOCKET', socket), \
                        patch.object(accounts, 'executable', side_effect=lambda agent: str(root / agent)):
                    flow = accounts.action('claude', 'login', root)
                    self.assertEqual(dict(ok=True, url='https://claude.com/cai/oauth/authorize?code=true&state=x', code=None, input='code'), flow)
                    accounts.action('claude', 'submit', root, 'abc#def-123')
                    self.assertEqual('abc#def-123', self.wait_for(root / 'got'))
                    with self.assertRaises(ValueError):
                        accounts.action('claude', 'submit', root, 'two\nlines')

                    (root / 'claude').write_text('#!/usr/bin/env bash\necho "If the browser didn\'t open, visit:"\n'
                                                 'echo "https://claude.ai/oauth/authorize?z-token123"\n'
                                                 'printf "Paste code here if prompted > "; read code; echo "$code" > got\n')
                    (root / 'claude').chmod(0o755)
                    flow = accounts.action('claude', 'login', root)
                    self.assertEqual(dict(ok=True, url='https://claude.ai/oauth/authorize?z-token123', code=None, input='code'), flow)
                    accounts.action('claude', 'cancel', root)

                    flow = accounts.action('codex', 'login', root)
                    self.assertEqual(('https://auth.openai.com/codex/device', 'PEFB-WHRWW', None), (flow['url'], flow['code'], flow['input']))
                    self.assertTrue(accounts.action('codex', 'check', root)['running'])
                    accounts.action('codex', 'cancel', root)
                    self.assertFalse(accounts.action('codex', 'check', root)['running'])

                    (root / 'got').unlink()
                    with self.assertRaises(ValueError):
                        accounts.action('opencode', 'login', root, '--provider=x;rm')
                    self.assertEqual('key', accounts.action('opencode', 'login', root, 'openai')['input'])
                    self.assertEqual('auth login -p openai -m Manually enter API Key', self.wait_for(root / 'args'))
                    accounts.action('opencode', 'submit', root, 'sk-secret')
                    self.assertEqual('sk-secret', self.wait_for(root / 'got'))

                    (root / 'got').unlink()
                    flow = accounts.action('agy', 'login', root)
                    self.assertEqual(('https://accounts.google.com/o/oauth2/auth?x=1', 'code'), (flow['url'], flow['input']))
                    self.assertTrue(accounts.action('agy', 'check', root)['waiting'])
                    accounts.action('agy', 'submit', root, '4/0Ab-code')
                    self.assertEqual('4/0Ab-code', self.wait_for(root / 'got'))
                    time.sleep(0.5)
                    # Signed in: still running, past the prompt (and the session is let go).
                    self.assertEqual(dict(ok=True, running=True, waiting=False), accounts.action('agy', 'check', root))
                    self.assertFalse(accounts.action('agy', 'check', root)['running'])

                    # Transitional auth/plan screen must stay waiting instead of killing agy before saving tokens.
                    (root / 'agy').write_text(
                        '#!/bin/sh\ncd "%s"\n'
                        'echo " Select login method:"; read pick\n'
                        'echo " https://accounts.google.com/o/oauth2/auth?x=1"\n'
                        'echo " paste the authorization code below:"; read code; echo "$code" > got\n'
                        '[ "$code" = bad ] && exit 1\n'
                        'clear; echo " Authenticating..."; sleep 1.2\n'
                        'clear; echo " Do you trust the contents of this project?"; sleep 30\n' % root)
                    (root / 'agy').chmod(0o755)
                    (root / 'got').unlink()
                    accounts.action('agy', 'login', root)
                    accounts.action('agy', 'submit', root, '4/0Ab-code2')
                    self.assertEqual('4/0Ab-code2', self.wait_for(root / 'got'))
                    time.sleep(0.3)
                    self.assertEqual(dict(ok=True, running=True, waiting=True), accounts.action('agy', 'check', root))
                    time.sleep(1.2)
                    self.assertEqual(dict(ok=True, running=True, waiting=False), accounts.action('agy', 'check', root))
                    self.assertFalse(accounts.action('agy', 'check', root)['running'])

                    # Trusted workspace skips trust prompt and lands on the `? for shortcuts` prompt.
                    (root / 'agy').write_text(
                        '#!/bin/sh\ncd "%s"\n'
                        'echo " Select login method:"; read pick\n'
                        'echo " https://accounts.google.com/o/oauth2/auth?x=1"\n'
                        'echo " paste the authorization code below:"; read code; echo "$code" > got\n'
                        '[ "$code" = bad ] && exit 1\n'
                        'clear; echo " ? for shortcuts"; sleep 30\n' % root)
                    (root / 'agy').chmod(0o755)
                    (root / 'got').unlink()
                    accounts.action('agy', 'login', root)
                    accounts.action('agy', 'submit', root, '4/0Ab-code3')
                    self.assertEqual('4/0Ab-code3', self.wait_for(root / 'got'))
                    time.sleep(0.3)
                    self.assertEqual(dict(ok=True, running=True, waiting=False), accounts.action('agy', 'check', root))
                    self.assertFalse(accounts.action('agy', 'check', root)['running'])

                    # A rejected code ends agy: that is not running, never "signed in".
                    (root / 'got').unlink()
                    accounts.action('agy', 'login', root)
                    accounts.action('agy', 'submit', root, 'bad')
                    self.wait_for(root / 'got')
                    time.sleep(0.5)
                    self.assertEqual(dict(ok=True, running=False, waiting=False), accounts.action('agy', 'check', root))
            finally:
                subprocess.run(['tmux', '-L', socket, 'kill-server'], capture_output=True)

    def wait_for(self, path):
        for _ in range(50):
            if path.exists() and path.read_text().strip():
                return path.read_text().strip()
            time.sleep(0.1)
        self.fail(f'{path.name} was never written')

    def test_logout_runs_the_official_command_and_needs_a_provider_for_opencode(self):
        with patch.object(accounts, 'executable', return_value='/vendor/cli'), \
                patch.object(accounts.subprocess, 'run', return_value=SimpleNamespace(returncode=0)) as run:
            accounts.action('claude', 'logout', '/root')
            self.assertEqual(['/vendor/cli', 'auth', 'logout'], run.call_args.args[0])
            accounts.action('opencode', 'logout', '/root', 'OpenAI')
            self.assertEqual(['/vendor/cli', 'auth', 'logout', 'OpenAI'], run.call_args.args[0])
            with self.assertRaises(ValueError):
                accounts.action('opencode', 'logout', '/root')
        with self.assertRaises(ValueError):
            accounts.action('claude', 'install', '/root')
