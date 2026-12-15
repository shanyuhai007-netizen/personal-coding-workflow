"""Temporary CI diagnostic: rerun suite and surface failing test details as annotations."""
import os
import subprocess
import sys
import unittest


class DiagTests(unittest.TestCase):
    def test_rerun_suite_and_report_failures(self):
        if os.environ.get('PCW_DIAG_CHILD') == '1':
            return
        env = dict(os.environ, PCW_DIAG_CHILD='1')
        result = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-v'],
                                capture_output=True, text=True, env=env, input='')
        if result.returncode == 0:
            print('::notice title=CI_DIAG::child suite passed')
            return
        blocks = result.stderr.split('=' * 70)
        picked = []
        for block in blocks:
            if 'FAIL:' in block or 'ERROR:' in block:
                picked.append(block.strip()[:1200])
        summary = '\n---\n'.join(picked[:8]) if picked else result.stderr[-3000:]
        payload = summary.replace('%', '%25').replace('\r', '').replace('\n', '%0A')
        print('::error title=CI_DIAG::' + payload[:60000])
        self.fail('child suite failed: ' + (picked[0].splitlines()[0] if picked else 'unknown'))
