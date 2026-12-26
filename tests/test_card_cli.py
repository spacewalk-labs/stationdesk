"""Verify actual CLI spool publication and native systemd exit handling."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


CLI = Path(__file__).parents[1] / 'bin/stationdesk-card'


class CardCliTests(unittest.TestCase):
    def test_spool_payload_and_unit_results(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            environment = {k: v for k, v in os.environ.items() if k != 'INVOCATION_ID'} | {'STATIONDESK_ROOT': directory}
            subprocess.run([str(CLI), '--group', 'test', '--level', 'urgent', '--title', 'Ready',
                            '--peek', '--cwd', directory, '--prompt', 'Inspect files'],
                           env=environment, check=True, capture_output=True)
            spool = root / 'state/cards-spool'
            paths = list((spool / 'new').glob('*.json'))
            self.assertEqual(1, len(paths))
            self.assertEqual(0o644, paths[0].stat().st_mode & 0o777)  # a writer account's card is readable by the box user
            card = json.loads(paths[0].read_text())
            self.assertEqual('urgent', card['level'])
            self.assertTrue(card['peek'])
            self.assertEqual({'cwd': directory, 'prompt': 'Inspect files'}, card['run'])
            self.assertEqual([], list((spool / 'tmp').iterdir()))
            fake = root / 'bin'
            fake.mkdir()
            for state in ('activating', 'failed'):
                # The CLI reports native state; the central notification policy suppresses routine peeks.
                (fake / 'systemctl').write_text(f"#!/bin/sh\nprintf 'Result=signal\\nActiveState={state}\\nInvocationID=\\n'\n")
                (fake / 'systemctl').chmod(0o755)
                subprocess.run([str(CLI), '--unit-result', 'stationdesk-example.service'],
                               env=environment | {'PATH': str(fake) + ':' + os.environ['PATH']}, check=True,
                               capture_output=True)
            cards = [json.loads(path.read_text()) for path in (spool / 'new').glob('*.json')]
            self.assertEqual(3, len(cards))
            failures = [card for card in cards if card['source'] == 'systemd']
            self.assertEqual([False, True], sorted(card['peek'] for card in failures))
            failure = failures[0]
            self.assertEqual('unit:stationdesk-example.service', failure['group'])
            self.assertEqual('normal', failure['level'])
            self.assertEqual('systemd result: signal', failure['body'])
            subprocess.run([str(CLI), '--group', failure['group'], '--title', 'Recovered', '--resolves'],
                           env=environment, check=True, capture_output=True)
            cards = [json.loads(path.read_text()) for path in (spool / 'new').glob('*.json')]
            recovery = next(card for card in cards if card.get('resolves'))
            self.assertEqual(failure['group'], recovery['resolves'])

    def test_successful_stop_does_not_publish_a_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / 'bin'
            fake.mkdir()
            (fake / 'systemctl').write_text("#!/bin/sh\nprintf 'Result=success\\nActiveState=inactive\\nInvocationID=\\n'\n")
            (fake / 'systemctl').chmod(0o755)
            environment = os.environ | {'STATIONDESK_ROOT': directory, 'PATH': str(fake) + ':' + os.environ['PATH']}
            subprocess.run([str(CLI), '--unit-result', 'u.service'], env=environment, check=True, capture_output=True)
            self.assertFalse((Path(directory) / 'state/cards-spool/new').exists())

    def test_unit_failure_body_is_the_last_short_plain_journal_line(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / 'bin'
            fake.mkdir()
            (fake / 'journalctl').write_text("#!/bin/sh\nprintf 'starting\\nboard unreachable: timeout\\n{\"json\":1}\\n'\n")
            (fake / 'journalctl').chmod(0o755)
            (fake / 'systemctl').write_text("#!/bin/sh\nprintf 'Result=exit-code\\nActiveState=failed\\nInvocationID=abc\\n'\n")
            (fake / 'systemctl').chmod(0o755)
            environment = os.environ | {'STATIONDESK_ROOT': directory, 'PATH': str(fake) + ':' + os.environ['PATH']}
            subprocess.run([str(CLI), '--unit-result', 'u.service'], env=environment, check=True, capture_output=True)
            card = json.loads(next((Path(directory) / 'state/cards-spool/new').glob('*.json')).read_text())
            self.assertEqual('board unreachable: timeout', card['body'])


if __name__ == '__main__':
    unittest.main()
