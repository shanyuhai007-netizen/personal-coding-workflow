"""Temporary CI diagnostic: probe the env -iS safe case on the runner."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class DiagTests(unittest.TestCase):
    def test_probe_env_iS(self):
        if os.environ.get('PCW_DIAG_CHILD') == '1':
            return
        lines = []
        lines.append('env=' + str(shutil.which('env')))
        lines.append('bash=' + str(shutil.which('bash')))
        for argv in (['env', '--version'], ['bash', '--version'], ['env', '-iS', 'bash --version']):
            r = subprocess.run(argv, capture_output=True, text=True, input='')
            lines.append('CMD %r rc=%s out=%r err=%r' % (argv, r.returncode, r.stdout[:200], r.stderr[:200]))
        payload_argv = ['env', '-iS', "bash -c 'set -o pipefail; exit 7 | cat'"]
        r = subprocess.run(payload_argv, capture_output=True, text=True, input='')
        lines.append('DIRECT %r rc=%s out=%r err=%r' % (payload_argv, r.returncode, r.stdout[:300], r.stderr[:300]))
        r2 = subprocess.run(['bash', '-c', 'set -o pipefail; exit 7 | cat'], capture_output=True, text=True, input='')
        lines.append('BASH_DIRECT rc=%s out=%r err=%r' % (r2.returncode, r2.stdout[:200], r2.stderr[:200]))
        r3 = subprocess.run(['env', '-iS', "bash -c 'env; set -o pipefail; exit 7 | cat'"],
                            capture_output=True, text=True, input='')
        lines.append('ENV_PRINT rc=%s out=%r err=%r' % (r3.returncode, r3.stdout[:500], r3.stderr[:200]))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); repo = root / 'repo'; repo.mkdir()
            subprocess.run(['git', 'init', '-q'], cwd=repo)
            subprocess.run(['git', 'config', 'user.email', 'f@e.invalid'], cwd=repo)
            subprocess.run(['git', 'config', 'user.name', 'F'], cwd=repo)
            (repo / 'a.txt').write_text('x\n')
            subprocess.run(['git', 'add', '.'], cwd=repo)
            subprocess.run(['git', 'commit', '-qm', 'x'], cwd=repo)
            out = root / 'out'
            script = Path(__file__).resolve().parents[1] / 'scripts' / 'evidence.py'
            rr = subprocess.run([sys.executable, str(script), 'run', '--version', '2', '--out', str(out),
                                 '--', *payload_argv], cwd=repo, capture_output=True, text=True)
            lines.append('EVIDENCE_RC=%s out=%r err=%r' % (rr.returncode, rr.stdout[:200], rr.stderr[:400]))
            if (out / 'result.json').exists():
                lines.append('RESULT=' + (out / 'result.json').read_text()[:1000])
            if (out / 'output.log').exists():
                lines.append('LOG=' + (out / 'output.log').read_text()[:1000])
        msg = '\n'.join(lines).replace('%', '%25').replace('\r', '').replace('\n', '%0A')
        print('::error title=ENV_DIAG::' + msg[:60000])
