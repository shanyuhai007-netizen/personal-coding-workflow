"""Issue #12 phase 1 (restricted A): v2 stage plans run by the evidence runner without a shell.

A stage plan is a list of stages. A stage is a direct argv list or one single-level pipeline
``{"pipe": [argv, ...]}`` whose neighbouring segments the runner joins with direct pipes. Stages
run in order and a dependent stage never starts after a failure; inside a pipeline the segments
run at once, every status is collected in declaration order and the exit code is the first
non-zero status (Bash under pipefail reports the rightmost one). The matrix follows the #12
advisor conditions: statuses and dependents, bounded evidence with full transfer, cleanup,
whole-plan preflight, and plan/result binding. Fixtures are controlled tools (a committed script
run through a whitelisted interpreter with a script path), never ``python3 -c``.
"""
import contextlib
import errno
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'
CONFIG = 'trusted_executables.json'
sys.path.insert(0, str(SCRIPTS))
import evidence  # noqa: E402

TOOL = '''import signal, subprocess, sys, time
name, *args = sys.argv[1:]
out, err = sys.stdout.buffer, sys.stderr.buffer
if name == 'emit':
    out.write(args[0].encode() + b'\\n')
elif name == 'upper':
    out.write(sys.stdin.buffer.read().upper())
elif name == 'take':
    sys.stdin.buffer.read(int(args[0]) if args else 10)
elif name == 'check':
    data = sys.stdin.buffer.read()
    with open(args[0], 'rb') as handle:
        expected = handle.read()
    sys.exit(0 if data == expected else 3)
elif name == 'exit':
    if len(args) > 1:
        time.sleep(float(args[1]))
    sys.exit(int(args[0]))
elif name == 'touch':
    with open(args[0], 'w') as handle:
        handle.write('touched\\n')
elif name == 'bg':
    child = subprocess.Popen([sys.executable, sys.argv[0], 'sleep', args[0]])
    err.write(b'%d\\n' % child.pid)
    err.flush()
elif name == 'orphan':
    child = subprocess.Popen([sys.executable, sys.argv[0], 'sleep', args[0], 'ignore-term'])
    err.write(b'%d\\n' % child.pid)
    err.flush()
    time.sleep(float(args[1]))
elif name == 'sleep':
    if len(args) > 1 and args[1] == 'ignore-term':
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(float(args[0]))
elif name == 'bg-sleep':
    child = subprocess.Popen([sys.executable, sys.argv[0], 'sleep', args[0]])
    err.write(b'%d\\n' % child.pid)
    err.flush()
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(float(args[0]))
elif name == 'flood':
    data = (args[2] if len(args) > 2 else 'x').encode() * int(args[1])
    try:
        if args[0] in ('stdout', 'both'):
            out.write(data)
            out.flush()
        if args[0] in ('stderr', 'both'):
            err.write(data)
            err.flush()
    except BrokenPipeError:
        sys.exit(141)
    if len(args) > 3:
        sys.exit(int(args[3]))
'''

# (label, stage argv, rejection code) for whitelisted argv[0]: argv[0] alone does not make a stage.
SHEBANG_SCRIPTS = {
    'sh-script': ('#!/bin/sh\nexit 7 | cat\n', 'stage-shell-interpreter'),
    'env-sh-script': ('#!/usr/bin/env sh\nexit 7 | cat\n', 'stage-launcher-shebang'),
    'env-S-script': ("#!/usr/bin/env -S bash -c 'exit 7 | cat'\n", 'stage-launcher-shebang'),
    'env-iS-script': ("#!/usr/bin/env -iS bash -c 'exit 7 | cat'\n", 'stage-launcher-shebang'),
    'python-option-script': ('#!/usr/bin/python3 -u\nprint("x")\n', 'stage-shebang-option'),
    'env-python-script': ('#!/usr/bin/env python3\nprint("x")\n', 'stage-launcher-shebang'),
}


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class _Clock:
    """The runner's clock: real time, then far past every deadline once ``passed`` is set."""

    def __init__(self):
        self.passed = False

    def monotonic(self):
        return time.monotonic() + (3600 if self.passed else 0)

    def __getattr__(self, name):
        return getattr(time, name)


class RestrictedStageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / 'repo'
        (self.repo / 'tools').mkdir(parents=True)
        (self.repo / 'tools' / 'tool.py').write_text(TOOL)
        (self.repo / 'app.txt').write_text('fixture\n')
        self.counter = 0
        self.git('init', '-q')
        self.git('config', 'user.email', 'fixture@example.invalid')
        self.git('config', 'user.name', 'Fixture')
        self.commit_config({'trusted_executables': [sys.executable], 'templates': {}})

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args]).decode().strip()

    def commit_config(self, value):
        path = self.repo / CONFIG
        path.write_text(json.dumps(value))
        self.git('add', '-A')
        self.git('commit', '-q', '--allow-empty', '-m', 'fixture')

    def tool(self, *args):
        return [sys.executable, str(self.repo / 'tools' / 'tool.py'), *map(str, args)]

    def path(self, name):
        self.counter += 1
        return self.root / ('%d-%s' % (self.counter, name))

    def plan_file(self, stages):
        path = self.path('stages.json')
        path.write_text(stages if isinstance(stages, str) else json.dumps({'stages': stages}))
        return path

    def cli(self, plan, out=None, *extra, version='2'):
        out = out or self.path('out')
        command = [sys.executable, str(SCRIPTS / 'evidence.py'), 'run', '--repo', str(self.repo),
                   '--version', version, '--out', str(out)]
        if plan is not None:
            command += ['--stages', str(self.plan_file(plan))]
        command += list(extra)
        result = subprocess.run(command, capture_output=True, text=True)
        record = json.loads((out / 'result.json').read_text()) if (out / 'result.json').is_file() else None
        return result, out, record

    def run_plan(self, stages, *extra):
        result, out, record = self.cli(stages, None, *extra)
        self.assertTrue(result.returncode == 0 or record is not None, result.stderr)
        return result, out, record

    def refused(self, label, plan, code, *extra, hint=True):
        """The whole plan is refused before any stage starts and before the output directory exists."""
        out = self.path('refused-' + label)
        result, out, record = self.cli(plan, out, *extra)
        self.assertNotEqual(result.returncode, 0, label + ' :: ' + result.stdout + result.stderr)
        self.assertIn(code, result.stderr, label + ' :: ' + result.stderr)
        self.assertTrue('rewrite' in result.stderr or not hint, label + ' :: ' + result.stderr)
        self.assertFalse(out.exists(), label)
        return result

    def verify(self, folder, head=None, stages_file=None, repo=None):
        record = json.loads((folder / 'result.json').read_text())
        binding = head if head != 'current' else self.git('rev-parse', 'HEAD')
        return evidence.verify_check(folder / 'result.json', str(repo or self.repo),
                                     record['tree_after'], head_value=binding, require_trusted=True,
                                     stages_file=stages_file)

    def pids(self, record):
        return [segment['pid'] for stage in record['stages'] for segment in stage['segments']
                if segment['pid'] is not None]

    def assert_gone(self, record, label):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and any(alive(pid) for pid in self.pids(record)):
            time.sleep(0.05)
        self.assertFalse([pid for pid in self.pids(record) if alive(pid)], label)

    # Advisor condition 1: independent steps versus real pipelines; statuses and dependents.

    def test_three_segment_pipeline_transfers_unique_content_and_verifies_bytes_and_eof(self):
        nonce = 'unique-%d' % time.time_ns()
        expected = self.path('expected.txt')
        expected.write_text((nonce + '\n').upper())
        # One real pipeline: the first segment produces unique content, the middle one
        # transforms it and the last one checks the exact bytes and EOF; then a dependent stage.
        pipeline = [self.tool('emit', nonce), self.tool('upper'), self.tool('check', expected)]
        plan = [{'pipe': pipeline}, self.tool('touch', self.path('later'))]
        _result, out, record = self.run_plan(plan)
        self.assertEqual(record['exit_code'], 0)
        self.assertEqual(record['steps'], [])
        self.assertEqual(record['plan']['status'], 'completed')
        self.assertEqual(record['plan']['failed_stages'], [])
        self.assertEqual(record['plan']['sha256'], evidence.plan_digest(
            [{'pipe': pipeline}, {'argv': plan[1]}]))
        first, second = record['stages']
        self.assertEqual([first['status'], second['status']], ['completed'] * 2)
        self.assertEqual([segment['returncode'] for segment in first['segments']], [0, 0, 0])
        self.assertIsNone(first['segments'][0]['stdout'], 'a middle segment writes into the pipe')
        self.assertIsNone(first['segments'][1]['stdout'])
        self.assertEqual((out / first['segments'][2]['stdout']).read_bytes(), b'')
        self.assertEqual(first['segments'][0]['stderr_bytes'], 0)
        self.assertEqual(record['retain_bytes'], evidence.DEFAULT_RETAIN_BYTES)
        self.verify(out, head='current')
        plan_file = self.plan_file([{'pipe': [s['argv'] for s in first['segments']]}, second['argv']])
        self.verify(out, head='current', stages_file=plan_file)

    def test_pipeline_collects_every_status_and_takes_the_first_nonzero_code(self):
        # Segment i sleeps i*0.2+0.2 seconds before exiting, so the three run at once and the
        # later ones outlive the first failure instead of being killed at it.
        cases = (((('7', '0.4'), ('0', '0.6'), ('0', '0.8')), [7, 0, 0], 7, 0),
                  ((('0', '0.4'), ('7', '0.6'), ('0', '0.8')), [0, 7, 0], 7, 1),
                  ((('0', '0.4'), ('0', '0.6'), ('3', '0.8')), [0, 0, 3], 3, 2),
                  ((('7', '0.4'), ('3', '0.6'), ('0', '0.8')), [7, 3, 0], 7, 0))
        for index, (delays, statuses, code, failed) in enumerate(cases):
            with self.subTest(case=statuses):
                _result, out, record = self.run_plan([{'pipe': [self.tool('exit', *delay) for delay in delays]}])
                segments = record['stages'][0]['segments']
                self.assertEqual([segment['returncode'] for segment in segments], statuses)
                self.assertEqual(record['exit_code'], code, 'first non-zero in declaration order')
                self.assertEqual(record['plan'], {
                    'sha256': record['plan']['sha256'], 'stage_count': 1, 'status': 'failed',
                    'failed_stages': [1], 'exit_code': code})
                self.assertEqual(record['stages'][0]['status'], 'failed')
                # Concurrent and not killed at the first failure: the last segment outlives the first.
                self.assertLess(segments[2]['started_at'], segments[0]['started_at'] + segments[0]['duration_seconds'])
                self.assertGreaterEqual(segments[2]['duration_seconds'], 0.75)
                self.assertGreaterEqual(segments[failed]['duration_seconds'], 0.35)
                with self.assertRaisesRegex(ValueError, 'Failed stage check: stage 1 failed with exit code %d' % code):
                    self.verify(out, head='current')
                self.assert_gone(record, 'statuses-%d' % index)

    def test_dependent_stage_never_runs_after_a_failed_stage(self):
        marker = self.path('dependent-marker')
        for first in (self.tool('exit', '7'), {'pipe': [self.tool('exit', '7', '0.3'), self.tool('exit', '0', '0.5')]}):
            with self.subTest(first=first):
                _result, out, record = self.run_plan([first, self.tool('touch', marker),
                                                 {'pipe': [self.tool('emit', 'x'), self.tool('upper')]}])
                self.assertEqual(record['exit_code'], 7)
                self.assertEqual(record['plan']['status'], 'failed')
                self.assertEqual(record['plan']['failed_stages'], [1])
                self.assertEqual([stage['status'] for stage in record['stages']],
                                 ['failed', 'skipped', 'skipped'])
                for stage in record['stages'][1:]:
                    self.assertIsNone(stage['exit_code'])
                    self.assertEqual(stage['segments'], [])
                self.assertFalse(marker.exists(), 'the dependent never ran')
                self.assertEqual([name for name in os.listdir(out) if name.startswith('stage-2')], [])

    def test_signal_terminated_segment_fails_where_bash_would_pass(self):
        # `yes | head -c 10` passes in Bash; here the writer dies from SIGPIPE and that fails the stage.
        yes = shutil.which('yes')
        self.assertIsNotNone(yes, 'coreutils yes is needed for the SIGPIPE sample')
        self.commit_config({'trusted_executables': [sys.executable, yes], 'templates': {}})
        _result, out, record = self.run_plan([{'pipe': [[yes], self.tool('take')]}])
        segments = record['stages'][0]['segments']
        self.assertEqual(segments[0]['returncode'], -signal.SIGPIPE)
        self.assertEqual(segments[0]['signal'], signal.SIGPIPE)
        self.assertEqual(segments[1]['returncode'], 0)
        self.assertEqual(record['exit_code'], 141)
        self.assertEqual(record['plan']['status'], 'failed')
        self.assertLessEqual(record['duration_seconds'], 5, 'no hang after the reader closed early')
        self.assert_gone(record, 'sigpipe')

    # Advisor condition 2: bounded evidence, full transfer, both streams drained, truncation visible.

    def test_large_output_flows_between_segments_while_captured_streams_are_bounded(self):
        for size in (100 * 1024, 1024 * 1024):
            with self.subTest(size=size):
                expected = self.path('expected-%d.bin' % size)
                expected.write_bytes(b'q' * size)
                _result, out, record = self.run_plan(
                    [{'pipe': [self.tool('flood', 'stdout', size, 'q'), self.tool('check', expected)]}])
                self.assertEqual(record['exit_code'], 0, 'every byte crossed the pipe')
                self.assertEqual((out / record['stages'][0]['segments'][1]['stdout']).read_bytes(), b'')
                self.verify(out, head='current')
        # Both streams at once, more than the limit, with a failing exit code that truncation keeps.
        result, out, record = self.run_plan([self.tool('flood', 'both', 200000, 'a', '7')], '--retain-bytes', '1000')
        self.assertEqual((result.returncode, record['exit_code']), (7, 7))
        segment, = record['stages'][0]['segments']
        self.assertEqual(record['retain_bytes'], 1000)
        for stream in ('stdout', 'stderr'):
            data = (out / segment[stream]).read_bytes()
            self.assertEqual((segment[stream + '_bytes'], segment[stream + '_retained_bytes'],
                              segment[stream + '_truncated']), (200000, 1000, True))
            self.assertTrue(data.startswith(b'a' * 500) and data.endswith(b'a' * 500))
            self.assertIn(b'evidence runner kept the first 500 and the last 500 of 200000 raw bytes', data)
            self.assertEqual(segment[stream + '_sha256'], hashlib.sha256(data).hexdigest())
            self.assertEqual(segment[stream + '_raw_sha256'], hashlib.sha256(b'a' * 200000).hexdigest())

    def test_retention_limit_boundary_one_byte_either_side(self):
        for size, truncated, kept in ((999, False, 999), (1000, False, 1000), (1001, True, 1000)):
            with self.subTest(size=size):
                result, out, record = self.run_plan([self.tool('flood', 'stdout', size)], '--retain-bytes', '1000')
                self.assertEqual(result.returncode, 0)
                segment, = record['stages'][0]['segments']
                data = (out / segment['stdout']).read_bytes()
                self.assertEqual((segment['stdout_bytes'], segment['stdout_retained_bytes'],
                                  segment['stdout_truncated']), (size, kept, truncated))
                self.assertEqual(len(data), size if not truncated else 1000 + len(
                    b'\n[evidence runner kept the first 500 and the last 500 of 1001 raw bytes; '
                    b'the sha256 in result.json covers all raw bytes]\n'))
                if truncated:
                    self.assertTrue(data.startswith(b'x' * 500) and data.endswith(b'x' * 500))
                    with self.assertRaisesRegex(ValueError, 'stdout is truncated \\(1000 of 1001 raw bytes kept\\)'):
                        self.verify(out, head='current')
                else:
                    self.assertEqual(data, b'x' * size)
                    self.assertEqual(segment['stdout_raw_sha256'], hashlib.sha256(data).hexdigest())
                    self.verify(out, head='current')

    # Advisor condition 3: start failure, timeout, cancellation, leftover children, early reader exit.

    def test_middle_segment_start_failure_ends_started_segments_and_records_the_abort(self):
        broken = self.repo / 'tools' / 'not-executable'
        broken.write_text('not a program\n')
        self.git('add', '-A')
        self.git('commit', '-qm', 'broken')
        self.commit_config({'trusted_executables': [sys.executable, str(broken)], 'templates': {}})
        result, out, record = self.run_plan([{'pipe': [self.tool('sleep', '30'), [str(broken)], self.tool('upper')]},
                                        self.tool('touch', self.path('never'))])
        self.assertEqual((result.returncode, record['exit_code']), (127, 127))
        self.assertEqual(record['plan']['status'], 'aborted')
        self.assertIn('segment 2 could not start', record['abort']['reason'])
        self.assertIsNone(record['abort']['signal'])
        statuses = [segment['returncode'] for segment in record['stages'][0]['segments']]
        self.assertEqual((statuses[0] < 0, statuses[1], statuses[2]), (True, 127, 127))
        self.assertIn(b'[evidence runner]', (out / record['stages'][0]['segments'][1]['stderr']).read_bytes())
        self.assertEqual(record['stages'][1]['status'], 'skipped')
        with self.assertRaisesRegex(ValueError, 'aborted run'):
            self.verify(out, head='current')
        self.assert_gone(record, 'start-failure')

    def test_timeout_ignoring_term_is_forced_to_end_and_records_the_abort(self):
        result, out, record = self.run_plan(
            [{'pipe': [self.tool('bg-sleep', '30'), self.tool('upper')]}], '--timeout', '0.5')
        self.assertEqual((result.returncode, record['exit_code']), (124, 124))
        self.assertEqual(record['plan']['status'], 'aborted')
        self.assertIn('timed out: the 0.5 second limit passed', record['abort']['reason'])
        segments = record['stages'][0]['segments']
        self.assertEqual([segment['returncode'] for segment in segments], [-int(signal.SIGKILL), -int(signal.SIGTERM)])
        self.assertLessEqual(record['duration_seconds'], 6, 'a bounded grace period, then a forced end')
        with self.assertRaisesRegex(ValueError, 'aborted run'):
            self.verify(out, head='current')
        # The background grandchild named on stderr is gone too: no managed leftover.
        grandchild = int((out / segments[0]['stderr']).read_text().split()[-1])
        self.assert_gone(record, 'timeout')
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and alive(grandchild):
            time.sleep(0.05)
        self.assertFalse(alive(grandchild), 'background grandchild')

    def test_cancellation_terminates_managed_groups_and_keeps_failure_evidence(self):
        out = self.path('out')
        command = [sys.executable, str(SCRIPTS / 'evidence.py'), 'run', '--repo', str(self.repo),
                   '--version', '2', '--out', str(out), '--stages',
                   str(self.plan_file([{'pipe': [self.tool('bg-sleep', '30', ), self.tool('upper')]}]))]
        runner = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: runner.poll() is None and runner.kill())
        time.sleep(0.8)
        runner.send_signal(signal.SIGTERM)
        stdout, stderr = runner.communicate(timeout=15)
        self.assertEqual(runner.returncode, -signal.SIGTERM, stdout + stderr)
        record = json.loads((out / 'result.json').read_text())
        self.assertEqual(record['plan']['status'], 'aborted')
        self.assertEqual(record['abort'], {'reason': 'cancelled by signal 15', 'signal': signal.SIGTERM})
        self.assert_gone(record, 'cancel')
        with self.assertRaisesRegex(ValueError, 'aborted run'):
            self.verify(out, head='current')

    def test_background_child_left_by_a_finished_segment_is_ended_and_downstream_sees_eof(self):
        _result, out, record = self.run_plan([{'pipe': [self.tool('bg', '30'), self.tool('upper')]}])
        self.assertEqual(record['exit_code'], 0)
        self.assertEqual([segment['returncode'] for segment in record['stages'][0]['segments']], [0, 0])
        self.assertLessEqual(record['duration_seconds'], 8, 'the reader got EOF without waiting 30s')
        child = int((out / record['stages'][0]['segments'][0]['stderr']).read_text().split()[-1])
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and alive(child):
            time.sleep(0.05)
        self.assertFalse(alive(child), 'the leftover background child')

    # Advisor condition 4: the whole plan is validated before any stage starts.

    def test_whitelisted_bash_in_the_middle_rejects_the_whole_plan_without_side_effects(self):
        bash = shutil.which('bash')
        self.assertIsNotNone(bash)
        self.commit_config({'trusted_executables': [sys.executable, bash], 'templates': {}})
        first, last = self.path('first-marker'), self.path('last-marker')
        self.refused('bash-middle', [self.tool('touch', first), [bash, '-c', 'exit 0'],
                                     {'pipe': [self.tool('emit', 'x'), [bash, '-c', 'cat']]},
                                     self.tool('touch', last)], 'stage-shell-interpreter')
        self.assertFalse(first.exists() or last.exists(), 'no stage had a side effect')

    # A host tool the stage rules name by basename alone. The program is never run: where the host
    # lacks it (macOS has no GNU timeout) a synthetic executable stands in, and its marker proves that
    # neither the host's nor the synthetic one was started.
    def host_tool(self, name):
        found = shutil.which(name)
        if found:
            return found
        fixture = self.root / 'host-tools'
        fixture.mkdir(exist_ok=True)
        path = fixture / name
        if not path.exists():
            path.write_text('#!%s\nimport pathlib, sys\npathlib.Path(%r).write_text("executed")\nsys.exit(120)\n'
                            % (sys.executable, str(self.root / (name + '-was-executed'))))
            path.chmod(0o755)
        return str(path)

    def test_stage_rules_cover_launchers_script_entries_stdin_fd_and_interpreter_options(self):
        names = ('bash', 'sh', 'env', 'xargs', 'find', 'timeout', 'awk', 'sed')
        # Every name stays in the matrix whatever the host has: a missing tool is covered by the
        # synthetic executable, which the rules reject by basename before anything starts.
        found = {name: self.host_tool(name) for name in names}
        self.assertTrue(all(found.values()), found)
        bash, env = found['bash'], found['env']
        scripts = {}
        for name, (content, _code) in SHEBANG_SCRIPTS.items():
            path = self.repo / name
            path.write_text(content)
            path.chmod(0o755)
            scripts[name] = str(path)
        link = self.repo / 'renamed-shell'
        link.symlink_to(bash)
        self.git('add', '-A')
        self.git('commit', '-qm', 'scripts')
        self.commit_config({'trusted_executables': [sys.executable, *found.values(), *scripts.values(),
                                                     str(link)], 'templates': {}})
        cases = (
            ('bash-c', [bash, '-c', 'exit 7 | cat'], 'stage-shell-interpreter'),
            ('bash-stdin', [bash], 'stage-shell-interpreter'),
            ('renamed-shell', [str(link), '-c', 'true'], 'stage-shell-interpreter'),
            ('env-bash', [env, 'bash', '-c', 'exit 7 | cat'], 'stage-launcher'),
            ('env-split-string', [env, '--split-string=bash -c "exit 7 | cat"'], 'stage-launcher'),
            ('xargs-bash', [found['xargs'], 'bash', '-c', 'exit 7 | cat'], 'stage-launcher'),
            ('find-exec-bash', [found['find'], '.', '-exec', bash, '-c', 'exit 7 | cat', ';'], 'stage-launcher'),
            ('timeout-bash', [found['timeout'], '5', bash, '-c', 'exit 7 | cat'], 'stage-launcher'),
            ('awk-system', [found['awk'], 'BEGIN { system("exit 7 | cat") }'], 'stage-inline-program'),
            ('sed-e', [found['sed'], 'e/exit 7 | cat/'], 'stage-inline-program'),
            ('python-c', [sys.executable, '-c', 'print(1)'], 'stage-interpreter-option'),
            ('python-cluster', [sys.executable, '-Ic', 'print(1)'], 'stage-interpreter-option'),
            ('python-m', [sys.executable, '-m', 'http.server'], 'stage-interpreter-option'),
            ('python-stdin-script', [sys.executable], 'stage-interpreter-option'),
            ('python-dash', [sys.executable, '-'], 'stage-interpreter-option'),
            ('python-dev-stdin', [sys.executable, '/dev/stdin'], 'stage-stdin-script'),
            ('python-fd', [sys.executable, '/dev/fd/0'], 'stage-stdin-script'),
            ('python-proc-fd', [sys.executable, '/proc/self/fd/0'], 'stage-stdin-script'),
            ('bare-name', ['python3', 'script.py'], 'exact absolute path'),
            ('relative-path', ['tools/tool.py'], 'exact absolute path'),
            ('unlisted-path', [str(self.repo / 'app.txt')], 'is not listed in trusted_executables.json'),
            ('command-string', 'exit 7 | cat', 'stage-command-string'),
            ('pipe-command-string', {'pipe': [self.tool('emit', 'x'), 'cat']}, 'stage-command-string'),
        )
        for label, stage, code in cases:
            with self.subTest(case=label):
                self.refused(label, [self.tool('emit', 'first'), stage], code)
        for name, (_content, code) in SHEBANG_SCRIPTS.items():
            with self.subTest(case='shebang-' + name):
                self.refused('shebang-' + name, [[scripts[name]]], code)
        self.assertEqual([path.name for path in self.root.glob('*-was-executed')], [],
                         'no launcher named in a rejected sample was started')
        self.assertTrue(all(Path(path).is_absolute() for path in found.values()), found)
        # An interpreter may only run a script by path; arguments after the script are plain data
        # and shell-looking symbols in them are never reinterpreted.
        literal = self.tool('emit', 'a|b;$(x) `echo` $HOME', '-c', '--eval=1', '/dev/stdin')
        _result, out, record = self.run_plan([literal, {'pipe': [self.tool('emit', '-'), self.tool('upper')]}])
        self.assertEqual(record['exit_code'], 0)
        self.assertEqual((out / record['stages'][0]['segments'][0]['stdout']).read_text(),
                         'a|b;$(x) `echo` $HOME\n')

    # Advisor condition 5: plan, order, argv, statuses, output, HEAD and config are bound.

    def test_verify_check_recomputes_the_plan_and_rejects_edited_results(self):
        plan = [self.tool('emit', 'one'), {'pipe': [self.tool('emit', 'two'), self.tool('upper')]}]
        _result, out, record = self.run_plan(plan)
        passing = self.path('passing')
        shutil.copytree(out, passing)
        self.verify(passing, head='current')
        failing_out = self.run_plan([{'pipe': [self.tool('exit', '7', '0.2'), self.tool('exit', '3', '0.4')]},
                                 self.tool('touch', self.path('never'))])[1]
        failing = json.loads((failing_out / 'result.json').read_text())
        self.assertEqual(failing['exit_code'], 7, 'first non-zero in declaration order, not the Bash 3')

        def forged(label, change, message, base=record, source=out):
            copy = json.loads(json.dumps(base))
            change(copy)
            folder = self.path('forged-' + label)
            folder.mkdir()
            for name in os.listdir(source):
                shutil.copy2(source / name, folder / name)
            (folder / 'result.json').write_text(json.dumps(copy))
            with self.assertRaisesRegex(ValueError, message):
                self.verify(folder, head='current')

        forged('deleted-stage', lambda r: r['stages'].pop(), 'does not match the recorded stages')
        forged('reordered-stages', lambda r: r['stages'].reverse(), 'index must equal its sequence position')
        forged('deleted-segment', lambda r: r['stages'][1]['pipe'].pop(), 'pipe must record at least 2')
        forged('reordered-segments', lambda r: r['stages'][1]['segments'].reverse(),
               'index must equal its sequence position')
        forged('changed-code', lambda r: r['stages'][0].update(exit_code=1), 'do not match its segment statuses')
        forged('missing-status', lambda r: r['stages'][0].pop('status'), 'result stage 1 must record exactly')
        forged('missing-stream-field', lambda r: r['stages'][0]['segments'][0].pop('stdout_truncated'),
               'missing fields')
        forged('edited-segment-argv', lambda r: r['stages'][1]['segments'][0]['argv'].append('extra'),
               'differs from its declared stage')
        forged('edited-exit-code', lambda r: r.update(exit_code=3), 'does not match the recorded stages')
        forged('unexpected-abort', lambda r: r.update(abort={'reason': 'x', 'signal': None}), 'aborted run')
        forged('forged-success', lambda r: r['stages'][0].update(status='completed', exit_code=0),
               'do not match its segment statuses', base=failing, source=failing_out)
        forged('nonfinal-stdout-counts', lambda r: r['stages'][1]['segments'][0].update(stdout_bytes=5),
               'must not record a stdout file or stdout counts')
        forged('dependent-ran-after-failure', lambda r: r['stages'][1].update(status='completed', exit_code=0),
               'ran after the failed stage 1', base=failing, source=failing_out)
        forged('changed-failure-code', lambda r: r.update(exit_code=3), 'does not match the recorded stages',
               base=failing, source=failing_out)
        # A plan file is compared with the recorded plan through the same loader.
        consistent = json.loads(json.dumps(record))
        consistent['stages'][0]['argv'].append('extra')
        consistent['stages'][0]['segments'][0]['argv'].append('extra')
        consistent['plan']['sha256'] = evidence.plan_digest([
            {'argv': consistent['stages'][0]['argv']}, {'pipe': consistent['stages'][1]['pipe']}])
        folder = self.path('forged-consistent')
        folder.mkdir()
        for name in os.listdir(out):
            shutil.copy2(out / name, folder / name)
        (folder / 'result.json').write_text(json.dumps(consistent))
        # Editing stage and segment argv is caught by the plan digest; an edit that also
        # reforges the digest is only caught against the plan file.
        consistent2 = json.loads(json.dumps(record))
        consistent2['stages'][0]['argv'].append('extra')
        consistent2['stages'][0]['segments'][0]['argv'].append('extra')
        folder2 = self.path('forged-consistent-argv')
        folder2.mkdir()
        for name in os.listdir(out):
            shutil.copy2(out / name, folder2 / name)
        (folder2 / 'result.json').write_text(json.dumps(consistent2))
        with self.assertRaisesRegex(ValueError, 'does not match the recorded stages'):
            self.verify(folder2, head='current')
        self.verify(folder, head='current')
        with self.assertRaisesRegex(ValueError, 'differs from the given stages file'):
            self.verify(folder, head='current', stages_file=self.plan_file(plan))
        self.verify(passing, head='current', stages_file=self.plan_file(plan))
        with self.assertRaisesRegex(ValueError, 'differs from the given stages file'):
            self.verify(passing, head='current', stages_file=self.plan_file(
                [{'pipe': [plan[0], plan[1]['pipe'][1]]}, plan[1]]))
        # HEAD and config drift revoke the result.
        self.git('commit', '-q', '--allow-empty', '-m', 'later')
        # Without an expected commit a trusted result is compared with the current HEAD.
        with self.assertRaises(ValueError):
            evidence.verify_check(out / 'result.json', str(self.repo), record['tree_after'],
                                   head_value=None, require_trusted=True)
        self.commit_config({'trusted_executables': [sys.executable], 'templates': {'ok': [sys.executable]}})
        with self.assertRaisesRegex(ValueError, 'trusted_config binding'):
            self.verify(out, head='current')
        # A stages result is never read as v1 or as an ordinary steps result.
        with self.assertRaisesRegex(ValueError, 'v2-shaped check result'):
            evidence.verify_check(out / 'result.json', str(self.repo), record['tree_after'])

    # Review round of PR #25: the boundaries of verify_check are recorded facts, not forgotten claims.
    # result.json and its logs are local declarations: the plan is recomputed from the recorded
    # segments, so a rewrite that keeps every field consistent is not detectable from the result
    # directory, with or without the plan file. Detecting it needs a binding outside that directory,
    # which phase 1 does not have; merge-gate, validate and lightweight-check pass no plan file.

    def test_verify_check_boundary_a_self_consistent_status_rewrite_is_not_detected(self):
        failing_out = self.run_plan([{'pipe': [self.tool('exit', '7', '0.2'), self.tool('exit', '3', '0.4')]}])[1]
        failing = json.loads((failing_out / 'result.json').read_text())
        self.assertEqual(failing['exit_code'], 7, 'the record as run is refused')
        with self.assertRaisesRegex(ValueError, 'Failed stage check: stage 1 failed with exit code 7'):
            self.verify(failing_out, head='current')
        for segment in failing['stages'][0]['segments']:
            segment.update(returncode=0, signal=None)
        failing['stages'][0].update(status='completed', exit_code=0)
        failing['plan'].update(status='completed', failed_stages=[], exit_code=0)
        failing['exit_code'] = 0
        folder = self.path('rewritten-status')
        shutil.copytree(failing_out, folder)
        (folder / 'result.json').write_text(json.dumps(failing))
        self.assertEqual(self.verify(folder, head='current')['exit_code'], 0)
        plan_file = self.plan_file([{'pipe': [segment['argv'] for segment in failing['stages'][0]['segments']]}])
        # The plan file binds argv only: unchanged argv let the rewritten statuses through.
        self.assertEqual(self.verify(folder, head='current', stages_file=plan_file)['exit_code'], 0)

    def test_verify_check_boundary_b_truncation_is_judged_by_the_recorded_flag(self):
        truncated_out = self.run_plan([self.tool('flood', 'stdout', 2000, 'x', '0')], '--retain-bytes', '1000')[1]
        with self.assertRaisesRegex(ValueError, 'stdout is truncated \\(1000 of 2000 raw bytes kept\\)'):
            self.verify(truncated_out, head='current')
        rewritten = json.loads((truncated_out / 'result.json').read_text())
        segment = rewritten['stages'][0]['segments'][0]
        data = (truncated_out / segment['stdout']).read_bytes()
        segment.update(stdout_truncated=False, stdout_bytes=len(data), stdout_retained_bytes=len(data),
                       stdout_raw_sha256=hashlib.sha256(data).hexdigest())
        folder = self.path('rewritten-truncation')
        shutil.copytree(truncated_out, folder)
        (folder / 'result.json').write_text(json.dumps(rewritten))
        self.assertEqual(self.verify(folder, head='current')['exit_code'], 0)
        self.assertEqual(self.verify(folder, head='current', stages_file=self.plan_file([segment['argv']]))['exit_code'], 0)

    def test_a_stages_file_is_refused_for_a_steps_result(self):
        steps = self.path('steps.json')
        steps.write_text(json.dumps({'steps': [[sys.executable, '-c', 'print(1)']]}))
        compat = self.path('steps-out')
        result = subprocess.run([sys.executable, str(SCRIPTS / 'evidence.py'), 'run', '--repo', str(self.repo),
                                 '--version', '2', '--out', str(compat), '--steps', str(steps)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.verify(compat, head='current')
        with self.assertRaisesRegex(ValueError, 'records steps, not a stage plan'):
            self.verify(compat, head='current', stages_file=self.plan_file([self.tool('emit', 'x')]))

    # Review round of PR #25: cleanup faults, cancelling signals and the retention floor.

    def run_in_process(self, stages, out, patches=(), **options):
        """Run a stage plan inside this process, so cleanup faults and signal timing can be injected."""
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            code = evidence.run_check(str(self.repo), out, require_trusted=True,
                                      stages_file=str(self.plan_file(stages)), **options)
        return code, out, json.loads((out / 'result.json').read_text())

    def test_group_probe_eperm_ends_the_wait_without_failing_the_run(self):
        real_killpg = os.killpg

        def probe_refused(pgid, signum):
            if signum == 0:
                raise PermissionError(1, 'Operation not permitted')
            return real_killpg(pgid, signum)

        def nothing_signalled(pgid, signum):
            raise PermissionError(1, 'Operation not permitted')

        leader = subprocess.Popen(self.tool('sleep', '30'), start_new_session=True)
        self.addCleanup(lambda: leader.poll() is None and leader.kill())
        started = time.monotonic()
        with mock.patch.object(evidence.os, 'killpg', probe_refused):
            self.assertIsNone(evidence._end_group(leader.pid, grace=5))
        self.assertLess(time.monotonic() - started, 3, 'the refused probe ended the wait, not the 5 second grace')
        self.assertIn(leader.wait(timeout=5), (-signal.SIGTERM, -signal.SIGKILL))
        # A group that may not be signalled at all is reported as a problem, never raised.
        with mock.patch.object(evidence.os, 'killpg', nothing_signalled):
            self.assertRegex(evidence._end_group(leader.pid, grace=0.0), r'killpg\(\d+, 9\) failed: \[Errno 1\]')
        # The same refused probe during a run that leaves a background child: the plan result stands.
        code, _out, record = self.run_in_process(
            [{'pipe': [self.tool('bg', '30'), self.tool('upper')]}], self.path('eperm-run'),
            patches=[mock.patch.object(evidence.os, 'killpg', probe_refused)])
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (0, 0, 'completed'))

    def test_a_refused_kill_after_a_taken_term_reads_as_ended(self):
        # CI on macOS (PR #25 at 1efae73) answered the SIGKILL of an ended group with EPERM where
        # Linux answers success or ESRCH: the leader killed by the taken TERM still waited to be
        # reaped. A refused KILL after a taken TERM means "ended": the group is not reported, and a
        # run that leaves a background child keeps its plan result instead of aborting with 125.
        real_killpg = os.killpg
        calls = []

        def ended_group(pgid, signum):
            calls.append(signum)
            if signum != signal.SIGTERM:
                raise PermissionError(1, 'Operation not permitted')
            return real_killpg(pgid, signum)

        leader = subprocess.Popen(self.tool('sleep', '30'), start_new_session=True)
        self.addCleanup(lambda: leader.poll() is None and leader.kill())
        with mock.patch.object(evidence.os, 'killpg', ended_group):
            self.assertIsNone(evidence._end_group(leader.pid, grace=5))
        self.assertEqual(calls, [signal.SIGTERM, 0, signal.SIGKILL],
                         'the refused probe ended the wait')
        self.assertEqual(leader.wait(timeout=5), -signal.SIGTERM,
                         'the group was ended by the taken TERM')
        code, _out, record = self.run_in_process(
            [{'pipe': [self.tool('bg', '30'), self.tool('upper')]}], self.path('ended-group-run'),
            patches=[mock.patch.object(evidence.os, 'killpg', ended_group)])
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (0, 0, 'completed'))

    def test_shutdown_counts_the_term_it_sends_first_as_taken(self):
        # The same macOS answers while a run shuts down: _shutdown sends TERM to every group before
        # it calls _end_group, so a group whose members died of that TERM already took a signal.
        real_killpg = os.killpg
        calls, first = [], []

        def ended_by_first_term(pgid, signum):
            calls.append(signum)
            if first or signum != signal.SIGTERM:
                raise PermissionError(1, 'Operation not permitted')
            first.append(signum)
            return real_killpg(pgid, signum)

        leader = subprocess.Popen(self.tool('sleep', '30'), start_new_session=True)
        self.addCleanup(lambda: leader.poll() is None and leader.kill())
        with mock.patch.object(evidence.os, 'killpg', ended_by_first_term):
            self.assertEqual(evidence._shutdown([leader]), [])
        self.assertEqual(calls, [signal.SIGTERM, signal.SIGTERM, signal.SIGKILL])
        self.assertEqual(leader.wait(timeout=5), -signal.SIGTERM)

    def test_a_group_that_cannot_be_signalled_keeps_the_evidence_and_reads_as_aborted(self):
        def nothing_signalled(pgid, signum):
            if signum == 0:
                return None
            raise PermissionError(1, 'Operation not permitted')

        code, _out, record = self.run_in_process(
            [self.tool('exit', '0', '0.3')], self.path('unsignallable'),
            patches=[mock.patch.object(evidence.os, 'killpg', nothing_signalled)])
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (125, 125, 'aborted'))
        self.assertIn('a segment process group could not be ended: killpg(', record['abort']['reason'])
        self.assertEqual(record['stages'][0]['segments'][0]['returncode'], 0, 'the real status is kept')

    def test_a_cleanup_problem_keeps_the_earlier_reason_and_names_the_result_125(self):
        # A group that cannot be signalled does not turn a finished run into an abort (above). Here
        # the stage was already being aborted when cleanup failed: the timeout stays in the reason,
        # and the code says a managed process may be alive instead of the timeout's 124. The segment
        # ends by itself, so no process outlives the test whatever the refused signals say.
        def nothing_signalled(pgid, signum):
            if signum == 0:
                return None
            raise PermissionError(1, 'Operation not permitted')

        code, _out, record = self.run_in_process(
            [self.tool('sleep', '1.2')], self.path('timed-out-unsignallable'),
            patches=[mock.patch.object(evidence.os, 'killpg', nothing_signalled)], timeout=0.3)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (125, 125, 'aborted'))
        self.assertRegex(record['abort']['reason'],
                         r'^timed out: the 0\.3 second limit passed; a segment process group could not '
                         r'be ended: killpg\(\d+, 9\) failed')
        self.assertIsNone(record['abort']['signal'])
        with self.assertRaisesRegex(ValueError, 'aborted run'):
            self.verify(_out, head='current')
        # A start failure is 127 on its own; after a group that could not be ended the 125 stands.
        broken = self.repo / 'tools' / 'not-executable'
        broken.write_text('not a program\n')
        self.git('add', '-A')
        self.git('commit', '-qm', 'broken')
        self.commit_config({'trusted_executables': [sys.executable, str(broken)], 'templates': {}})
        code, _out, record = self.run_in_process(
            [{'pipe': [self.tool('sleep', '1.2'), [str(broken)]]}], self.path('start-failure-unsignallable'),
            patches=[mock.patch.object(evidence.os, 'killpg', nothing_signalled)])
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (125, 125, 'aborted'))
        self.assertIn('could not be ended: killpg(', record['abort']['reason'])
        self.assertIn('; segment 2 could not start', record['abort']['reason'])
        self.assertEqual([segment['returncode'] for segment in record['stages'][0]['segments']], [0, 127])
        self.assertIn(b'[evidence runner] segment 2 could not start',
                      (_out / record['stages'][0]['segments'][1]['stderr']).read_bytes())

    def test_a_signal_during_segment_start_still_ends_and_records_that_segment(self):
        real_popen = subprocess.Popen

        def popen_then_cancel(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            if kwargs.get('start_new_session'):
                # Only a stage segment starts a session; the window between its start and its
                # registration is where the handler holds the signal instead of raising.
                os.kill(os.getpid(), signal.SIGINT)
            return process

        exited = mock.patch.object(evidence, '_exit_by_signal')
        with exited as exit_by_signal:
            code, out, record = self.run_in_process(
                [{'pipe': [self.tool('bg-sleep', '30'), self.tool('upper')]}], self.path('start-window'),
                patches=[mock.patch.object(evidence.subprocess, 'Popen', popen_then_cancel)])
        exit_by_signal.assert_called_once_with(signal.SIGINT)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (130, 130, 'aborted'))
        self.assertEqual(record['abort'], {'reason': 'cancelled by signal 2', 'signal': signal.SIGINT})
        first, second = record['stages'][0]['segments']
        self.assertGreater(first['pid'], 0, 'the segment started in the window is registered by pid')
        self.assertLess(first['returncode'], 0)
        self.assertEqual((second['pid'], second['returncode']), (None, 127))
        self.assertEqual((out / second['stderr']).read_text(),
                         '[evidence runner] segment 2 never started: cancelled by signal 2\n')
        self.assert_gone(record, 'start-window')

    def test_signals_during_cleanup_wait_for_the_bounded_recovery_and_keep_the_abort_record(self):
        real_shutdown = evidence._shutdown

        def shutdown_signalled(processes):
            # A second and a third signal while the grace period runs must not cut the SIGKILL short.
            os.kill(os.getpid(), signal.SIGTERM)
            os.kill(os.getpid(), signal.SIGINT)
            return real_shutdown(processes)

        exited = mock.patch.object(evidence, '_exit_by_signal')
        with exited as exit_by_signal:
            started = time.monotonic()
            code, _out, record = self.run_in_process(
                [{'pipe': [self.tool('bg-sleep', '30'), self.tool('upper')]}], self.path('cleanup-window'),
                patches=[mock.patch.object(evidence, '_shutdown', shutdown_signalled)], timeout=0.5)
        self.assertLess(time.monotonic() - started, 10)
        exit_by_signal.assert_called_once_with(signal.SIGTERM)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (124, 124, 'aborted'))
        self.assertIn('timed out: the 0.5 second limit passed', record['abort']['reason'])
        self.assertEqual([segment['returncode'] for segment in record['stages'][0]['segments']],
                         [-int(signal.SIGKILL), -int(signal.SIGTERM)])
        self.assert_gone(record, 'cleanup-window')

    def test_a_signal_after_the_last_segment_ended_keeps_the_finished_record_and_exits_by_it(self):
        real_shutdown = evidence._shutdown

        def shutdown_signalled(processes):
            os.kill(os.getpid(), signal.SIGTERM)
            return real_shutdown(processes)

        exited = mock.patch.object(evidence, '_exit_by_signal')
        with exited as exit_by_signal:
            code, _out, record = self.run_in_process(
                [self.tool('emit', 'x')], self.path('late-signal'),
                patches=[mock.patch.object(evidence, '_shutdown', shutdown_signalled)])
        exit_by_signal.assert_called_once_with(signal.SIGTERM)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (0, 0, 'completed'))

    # Issue #25 leftover: the wait loop judged the deadline and a cancelling signal before it took
    # the statuses of the segments that had already exited, so a finished stage read as aborted
    # (124 or 128+signal) and verify_check refused a check that had passed.

    def patch_segments(self, after_poll):
        """Patch Popen so a stage segment hides for one poll the exit its real poll found.

        The segment really runs and really exits. The runner is told once that it still runs, and
        ``after_poll(status)`` runs with the status the real poll found. The runner's next deadline
        or cancel decision therefore falls after the exit and before it took the status: the window
        of the race, met on every run instead of by timing.
        """
        real_popen = subprocess.Popen

        class Segment:
            def __init__(self, process):
                self.process, self.hidden, self.pid = process, None, process.pid

            def poll(self):
                if self.hidden is not None:
                    status, self.hidden = self.hidden, None
                    return status
                status = self.process.poll()
                after_poll(status)
                if status is not None:
                    self.hidden, status = status, None
                return status

            @property
            def returncode(self):
                # The status stays hidden until the next poll takes it or the cleanup waits.
                return None if self.hidden is not None else self.process.returncode

            def wait(self, timeout=None):
                self.hidden = None
                return self.process.wait(timeout=timeout)

            def __getattr__(self, name):
                return getattr(self.process, name)

        def popen(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            # Only a stage segment starts a session; git and other calls keep the real Popen.
            return Segment(process) if kwargs.get('start_new_session') else process

        return mock.patch.object(evidence.subprocess, 'Popen', popen)

    def test_a_deadline_seen_after_every_segment_exited_keeps_the_completed_record(self):
        clock = _Clock()

        def exit_seen(status):
            if status is not None:
                clock.passed = True

        code, out, record = self.run_in_process(
            [self.tool('emit', 'x')], self.path('exited-before-deadline'),
            patches=[self.patch_segments(exit_seen), mock.patch.object(evidence, 'time', clock)], timeout=5)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (0, 0, 'completed'))
        self.assertNotIn('abort', record)
        self.assertEqual([segment['returncode'] for segment in record['stages'][0]['segments']], [0])
        self.verify(out, head='current')

    def test_a_signal_in_the_unpolled_window_keeps_the_completed_record_and_exits_by_it(self):
        def exit_seen(status):
            if status is not None:
                os.kill(os.getpid(), signal.SIGTERM)

        exited = mock.patch.object(evidence, '_exit_by_signal')
        with exited as exit_by_signal:
            code, out, record = self.run_in_process(
                [self.tool('emit', 'x')], self.path('exited-before-signal'), patches=[self.patch_segments(exit_seen)])
        exit_by_signal.assert_called_once_with(signal.SIGTERM)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (0, 0, 'completed'))
        self.assertNotIn('abort', record)
        self.verify(out, head='current')

    def test_a_deadline_seen_while_a_segment_still_runs_still_aborts_as_124(self):
        clock = _Clock()

        def still_running(status):
            if status is None:
                clock.passed = True

        def exit_seen(status):
            if status is not None:
                clock.passed = True

        patches = [self.patch_segments(still_running), mock.patch.object(evidence, 'time', clock)]
        code, out, record = self.run_in_process(
            [self.tool('sleep', '30')], self.path('live-at-deadline'), patches=patches, timeout=5)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (124, 124, 'aborted'))
        self.assertEqual(record['abort'], {'reason': 'timed out: the 5 second limit passed', 'signal': None})
        self.assertEqual([segment['returncode'] for segment in record['stages'][0]['segments']],
                         [-int(signal.SIGTERM)])
        with self.assertRaisesRegex(ValueError, 'aborted run'):
            self.verify(out, head='current')
        self.assert_gone(record, 'live-at-deadline')
        # A neighbour that already exited keeps its own status; the one still running ends the stage.
        # The same clock again, wound back: the closure above passes the limit of this clock only.
        clock.passed = False
        started = time.monotonic()
        patches = [self.patch_segments(exit_seen), mock.patch.object(evidence, 'time', clock)]
        code, _out, record = self.run_in_process(
            [{'pipe': [self.tool('emit', 'x'), self.tool('sleep', '30')]}], self.path('pipe-live-at-deadline'),
            patches=patches, timeout=5)
        self.assertLess(time.monotonic() - started, 2, 'the injected clock meets the limit long before the real timeout')
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (124, 124, 'aborted'))
        self.assertEqual([segment['returncode'] for segment in record['stages'][0]['segments']],
                         [0, -int(signal.SIGTERM)])
        self.assert_gone(record, 'pipe-live-at-deadline')

    def test_a_signal_while_a_segment_still_runs_still_aborts_and_exits_by_it(self):
        def still_running(status):
            if status is None:
                os.kill(os.getpid(), signal.SIGTERM)

        exited = mock.patch.object(evidence, '_exit_by_signal')
        with exited as exit_by_signal:
            code, out, record = self.run_in_process(
                [self.tool('sleep', '30')], self.path('live-at-signal'), patches=[self.patch_segments(still_running)])
        exit_by_signal.assert_called_once_with(signal.SIGTERM)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (143, 143, 'aborted'))
        self.assertEqual(record['abort'], {'reason': 'cancelled by signal 15', 'signal': signal.SIGTERM})
        with self.assertRaisesRegex(ValueError, 'aborted run'):
            self.verify(out, head='current')
        self.assert_gone(record, 'live-at-signal')

    # Review rounds of PR #27: --timeout is the limit of the whole plan. A segment still running
    # when the round that reads the limit or a cancelling signal takes its statuses aborts its
    # stage, and no further segment or stage starts once the limit passed. A segment that exited
    # before that reap is recorded by its status and the stage keeps its record; only what comes
    # after the limit is held back.

    def patch_at_start(self, met_at_start):
        """Patch Popen so ``met_at_start()`` runs right after a stage segment really started.

        The limit or the signal is therefore read as pending while that segment still runs, met
        on every run instead of by timing. Only a stage segment starts a session; git and other
        calls keep the real Popen.
        """
        real_popen = subprocess.Popen

        def popen(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            if kwargs.get('start_new_session'):
                met_at_start()
            return process

        return mock.patch.object(evidence.subprocess, 'Popen', popen)

    def limit_at_start(self):
        """The runner's clock passes the limit as soon as a segment runs."""
        clock = _Clock()
        return [self.patch_at_start(lambda: setattr(clock, 'passed', True)),
                mock.patch.object(evidence, 'time', clock)]

    def patch_exit_before_reap(self, met_at_start):
        """Patch Popen so the limit or a signal is met while the segment runs and the segment
        exits before the round that reads it takes its status.

        ``met_at_start()`` runs right after the real start, so the first round reads the limit or
        the signal as pending. The poll of that round then waits for the real end and reports it:
        the segment ran past the limit, exited, and the reap of the round that saw the limit takes
        its status. Met on every run instead of by timing. ``Segment.poll()`` waits for the real
        end without a limit, so the fixture is only for segments that end on their own (a short
        sleep or a quick exit): with a long-running or hung segment the test hangs instead of
        timing out.
        """
        real_popen = subprocess.Popen

        class Segment:
            def __init__(self, process):
                self.process, self.pid = process, process.pid

            def poll(self):
                return self.process.wait()

            @property
            def returncode(self):
                return self.process.returncode

            def wait(self, timeout=None):
                return self.process.wait(timeout=timeout)

            def __getattr__(self, name):
                return getattr(self.process, name)

        def popen(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            if kwargs.get('start_new_session'):
                met_at_start()
                return Segment(process)
            return process

        return mock.patch.object(evidence.subprocess, 'Popen', popen)

    def limit_before_reap(self):
        """The runner's clock passes the limit while the segment runs, before the reap takes its exit."""
        clock = _Clock()
        return [self.patch_exit_before_reap(lambda: setattr(clock, 'passed', True)),
                mock.patch.object(evidence, 'time', clock)]

    def limit_before_first_segment(self):
        """The runner's clock passes the limit at the call site of the first stage's _run_stage.

        The plan took its start time and the stage-level check read the limit before that call, so
        the check before the first segment is the first to see it. Injecting by call site keeps the
        window independent of how many monotonic reads the plan takes earlier: extra reads before
        the stage keep it targeting this window, and removing the segment check lets the segment
        start and fails the test on its placeholder assertion.
        """
        clock = _Clock()
        real_run_stage = evidence._run_stage

        def run_stage(*args, **kwargs):
            clock.passed = True
            return real_run_stage(*args, **kwargs)

        return [mock.patch.object(evidence, '_run_stage', run_stage),
                mock.patch.object(evidence, 'time', clock)]

    def test_a_segment_still_running_when_the_limit_is_read_aborts_the_stage_as_124(self):
        code, out, record = self.run_in_process(
            [self.tool('sleep', '30')], self.path('running-at-limit'),
            patches=self.limit_at_start(), timeout=5)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (124, 124, 'aborted'))
        self.assertEqual(record['abort'], {'reason': 'timed out: the 5 second limit passed', 'signal': None})
        self.assertEqual([segment['returncode'] for segment in record['stages'][0]['segments']],
                         [-int(signal.SIGTERM)], 'it still ran when the abort was carried out')
        self.assert_gone(record, 'running-at-limit')
        with self.assertRaisesRegex(ValueError, 'aborted run'):
            self.verify(out, head='current')

    def test_a_dependent_stage_never_starts_after_the_limit_passed(self):
        marker = self.path('late-marker')
        code, out, record = self.run_in_process(
            [self.tool('sleep', '30'), self.tool('touch', marker)], self.path('dependent-after-limit'),
            patches=self.limit_at_start(), timeout=5)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (124, 124, 'aborted'))
        self.assertEqual([stage['status'] for stage in record['stages']], ['aborted', 'skipped'])
        self.assertEqual([segment['returncode'] for segment in record['stages'][0]['segments']],
                         [-int(signal.SIGTERM)], 'it still ran when the abort was carried out')
        self.assertEqual(record['stages'][1]['segments'], [])
        self.assertFalse(marker.exists(), 'the dependent never ran after the limit passed')
        self.assertEqual([name for name in os.listdir(out) if name.startswith('stage-2')], [])
        with self.assertRaisesRegex(ValueError, 'aborted run'):
            self.verify(out, head='current')

    def test_a_stage_recorded_as_the_limit_passed_still_never_starts_its_dependent(self):
        # The limit passes as the real poll finds the exit; the next round reads the limit, takes
        # the status it hid and keeps the record. The limit has passed, so the dependent never starts.
        marker = self.path('boundary-marker')
        clock = _Clock()

        def exit_seen(status):
            if status is not None:
                clock.passed = True

        patches = [self.patch_segments(exit_seen), mock.patch.object(evidence, 'time', clock)]
        code, out, record = self.run_in_process(
            [self.tool('emit', 'x'), self.tool('touch', marker)], self.path('dependent-at-limit'),
            patches=patches, timeout=5)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (124, 124, 'aborted'))
        self.assertEqual([stage['status'] for stage in record['stages']], ['completed', 'skipped'])
        self.assertEqual(record['abort'], {'reason': 'timed out: the 5 second limit passed', 'signal': None})
        self.assertEqual(record['plan']['failed_stages'], [])
        self.assertFalse(marker.exists(), 'the dependent never ran after the limit passed')
        self.assertEqual([name for name in os.listdir(out) if name.startswith('stage-2')], [])
        with self.assertRaisesRegex(ValueError, 'aborted run'):
            self.verify(out, head='current')

    def test_a_signal_read_while_a_segment_still_runs_aborts_and_exits_by_it(self):
        def signal_now():
            os.kill(os.getpid(), signal.SIGTERM)

        exited = mock.patch.object(evidence, '_exit_by_signal')
        with exited as exit_by_signal:
            code, out, record = self.run_in_process(
                [self.tool('sleep', '30')], self.path('running-at-signal'),
                patches=[self.patch_at_start(signal_now)])
        exit_by_signal.assert_called_once_with(signal.SIGTERM)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (143, 143, 'aborted'))
        self.assertEqual(record['abort'], {'reason': 'cancelled by signal 15', 'signal': signal.SIGTERM})
        self.assertEqual([segment['returncode'] for segment in record['stages'][0]['segments']],
                         [-int(signal.SIGTERM)], 'it still ran when the abort was carried out')
        with self.assertRaisesRegex(ValueError, 'aborted run'):
            self.verify(out, head='current')

    def test_a_segment_never_starts_once_the_limit_passed(self):
        code, out, record = self.run_in_process(
            [{'pipe': [self.tool('emit', 'x'), self.tool('sleep', '30')]}], self.path('limit-between-starts'),
            patches=self.limit_at_start(), timeout=5)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (124, 124, 'aborted'))
        self.assertEqual(record['abort'], {'reason': 'timed out: the 5 second limit passed', 'signal': None})
        first, second = record['stages'][0]['segments']
        self.assertGreater(first['pid'], 0, 'the segment that started before the limit is registered by pid')
        self.assertEqual((second['pid'], second['returncode']), (None, 127))
        self.assertEqual((out / second['stderr']).read_text(),
                         '[evidence runner] segment 2 never started: timed out: the 5 second limit passed\n')
        self.assert_gone(record, 'limit-between-starts')

    def test_the_abort_after_the_limit_ends_every_group_within_one_grace_period(self):
        # The first segment ended leaving a child that ignores SIGTERM and the second ignores it
        # itself: both are ended within one shared grace period, not one per reap. Only the stage
        # plan is timed, so the checks before and after it on a slow host do not count.
        clock = _Clock()

        def exit_seen(status):
            if status is not None:
                clock.passed = True

        spans = []
        real_plan = evidence._run_stage_plan

        def timed_plan(*args):
            started = time.monotonic()
            try:
                return real_plan(*args)
            finally:
                spans.append(time.monotonic() - started)

        patches = [self.patch_segments(exit_seen), mock.patch.object(evidence, 'time', clock),
                   mock.patch.object(evidence, '_run_stage_plan', timed_plan)]
        code, out, record = self.run_in_process(
            [{'pipe': [self.tool('orphan', '30', '0.3'), self.tool('bg-sleep', '30')]}], self.path('one-grace'),
            patches=patches, timeout=5)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (124, 124, 'aborted'))
        self.assertEqual(len(spans), 1)
        self.assertLess(spans[0], 4, 'one grace period after the limit, not one per reap: %.2f s' % spans[0])
        segments = record['stages'][0]['segments']
        self.assertEqual([segment['returncode'] for segment in segments], [0, -int(signal.SIGKILL)])
        self.assert_gone(record, 'one-grace')
        for segment in segments:
            self.assertFalse(alive(int((out / segment['stderr']).read_text().split()[-1])), 'background child')

    # A segment that exited before the reap of the round that read the limit or the signal: the
    # stage is recorded by the status that reap takes, and the limit only holds back what comes
    # after it.

    def test_a_segment_that_exited_before_the_reap_of_the_limit_round_keeps_the_stage_completed(self):
        code, out, record = self.run_in_process(
            [self.tool('exit', '0', '0.3')], self.path('exited-at-limit-reap'),
            patches=self.limit_before_reap(), timeout=5)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (0, 0, 'completed'))
        self.assertNotIn('abort', record)
        self.assertEqual([segment['returncode'] for segment in record['stages'][0]['segments']], [0])
        self.verify(out, head='current')

    def test_a_final_stage_that_exited_before_the_reap_of_the_limit_round_keeps_the_plan_completed(self):
        clock, starts = _Clock(), []

        def last_stage_running():
            starts.append(1)
            if len(starts) == 2:
                clock.passed = True

        patches = [self.patch_exit_before_reap(last_stage_running), mock.patch.object(evidence, 'time', clock)]
        code, out, record = self.run_in_process(
            [self.tool('emit', 'x'), self.tool('exit', '0', '0.3')], self.path('final-stage-at-limit-reap'),
            patches=patches, timeout=5)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (0, 0, 'completed'))
        self.assertNotIn('abort', record)
        self.assertEqual([stage['status'] for stage in record['stages']], ['completed', 'completed'])
        self.verify(out, head='current')

    def test_an_earlier_stage_that_exited_before_the_reap_of_the_limit_round_keeps_its_record(self):
        # The stage keeps its completed record; the limit has passed, so its dependent never starts
        # and the plan ends as the abort of 124.
        marker = self.path('reap-marker')
        code, out, record = self.run_in_process(
            [self.tool('exit', '0', '0.3'), self.tool('touch', marker)], self.path('earlier-stage-at-limit-reap'),
            patches=self.limit_before_reap(), timeout=5)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (124, 124, 'aborted'))
        self.assertEqual(record['abort'], {'reason': 'timed out: the 5 second limit passed', 'signal': None})
        self.assertEqual([stage['status'] for stage in record['stages']], ['completed', 'skipped'])
        self.assertEqual(record['plan']['failed_stages'], [])
        self.assertFalse(marker.exists(), 'the dependent never ran after the limit passed')
        self.assertEqual([name for name in os.listdir(out) if name.startswith('stage-2')], [])
        with self.assertRaisesRegex(ValueError, 'aborted run'):
            self.verify(out, head='current')

    def test_a_segment_that_exited_before_the_reap_of_the_signal_round_keeps_the_completed_record(self):
        def signal_now():
            os.kill(os.getpid(), signal.SIGTERM)

        exited = mock.patch.object(evidence, '_exit_by_signal')
        with exited as exit_by_signal:
            code, out, record = self.run_in_process(
                [self.tool('exit', '0', '0.3')], self.path('exited-at-signal-reap'),
                patches=[self.patch_exit_before_reap(signal_now)])
        exit_by_signal.assert_called_once_with(signal.SIGTERM)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (0, 0, 'completed'))
        self.assertNotIn('abort', record)
        self.assertEqual([segment['returncode'] for segment in record['stages'][0]['segments']], [0])
        self.verify(out, head='current')

    def test_a_dependent_is_recorded_aborted_when_the_signal_lands_in_the_reap_window_of_its_predecessor(self):
        # The cancel lands in the window of an earlier stage: that stage keeps its completed
        # record, and the dependent is not skipped but aborted before any segment starts, with
        # the 127 placeholder; the runner ends by the signal and verify refuses the aborted plan.
        def signal_now():
            os.kill(os.getpid(), signal.SIGTERM)

        marker = self.path('signal-reap-marker')
        exited = mock.patch.object(evidence, '_exit_by_signal')
        with exited as exit_by_signal:
            code, out, record = self.run_in_process(
                [self.tool('exit', '0', '0.3'), self.tool('touch', marker)], self.path('dependent-at-signal-reap'),
                patches=[self.patch_exit_before_reap(signal_now)])
        exit_by_signal.assert_called_once_with(signal.SIGTERM)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (143, 143, 'aborted'))
        self.assertEqual(record['abort'], {'reason': 'cancelled by signal 15', 'signal': signal.SIGTERM})
        self.assertEqual(record['plan']['failed_stages'], [])
        first, second = record['stages']
        self.assertEqual((first['status'], first['exit_code'], [segment['returncode'] for segment in first['segments']]),
                         ('completed', 0, [0]))
        self.assertEqual((second['status'], [(segment['returncode'], segment['pid']) for segment in second['segments']]),
                         ('aborted', [(127, None)]))
        self.assertEqual((out / second['segments'][0]['stderr']).read_bytes(),
                         b'[evidence runner] segment 1 never started: cancelled by signal 15\n')
        self.assertFalse(marker.exists(), 'the dependent never ran after the signal')
        with self.assertRaisesRegex(ValueError, 'aborted run'):
            self.verify(out, head='current')

    def test_stages_after_the_aborted_stage_are_skipped_when_the_signal_lands_in_the_first_reap_window(self):
        # With three stages the cancel lands in the first stage's reap window: stage 1 keeps its
        # completed record, the immediately following stage is aborted before any segment starts
        # with the 127 placeholder, and the stage after it is skipped because the abort already
        # holds. The runner ends by the signal once and verify refuses the aborted plan.
        def signal_now():
            os.kill(os.getpid(), signal.SIGTERM)

        marker_two, marker_three = self.path('signal-reap-marker-2'), self.path('signal-reap-marker-3')
        exited = mock.patch.object(evidence, '_exit_by_signal')
        with exited as exit_by_signal:
            code, out, record = self.run_in_process(
                [self.tool('exit', '0', '0.3'), self.tool('touch', marker_two), self.tool('touch', marker_three)],
                self.path('three-stage-at-signal-reap'),
                patches=[self.patch_exit_before_reap(signal_now)])
        exit_by_signal.assert_called_once_with(signal.SIGTERM)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (143, 143, 'aborted'))
        self.assertEqual(record['abort'], {'reason': 'cancelled by signal 15', 'signal': signal.SIGTERM})
        self.assertEqual(record['plan']['failed_stages'], [])
        first, second, third = record['stages']
        self.assertEqual([stage['status'] for stage in record['stages']],
                         ['completed', 'aborted', 'skipped'])
        self.assertEqual((first['exit_code'], [segment['returncode'] for segment in first['segments']]),
                         (0, [0]))
        self.assertEqual((second['status'], second['exit_code'],
                          [(segment['returncode'], segment['pid']) for segment in second['segments']]),
                         ('aborted', None, [(127, None)]))
        self.assertEqual((out / second['segments'][0]['stderr']).read_bytes(),
                         b'[evidence runner] segment 1 never started: cancelled by signal 15\n')
        self.assertEqual((third['status'], third['exit_code'], third['segments']),
                         ('skipped', None, []))
        self.assertFalse(marker_two.exists(), 'the aborted stage never started its segment')
        self.assertFalse(marker_three.exists(), 'the skipped stage never ran')
        self.assertEqual([name for name in os.listdir(out) if name.startswith('stage-3')], [])
        with self.assertRaisesRegex(ValueError, 'aborted run'):
            self.verify(out, head='current')

    def test_a_limit_read_before_the_first_segment_records_the_stage_aborted_with_a_placeholder(self):
        # The limit lands after the stage-level check and before the first segment: the stage is
        # recorded as aborted with its segment never started (127, no pid), not as skipped; the
        # plan ends as 124, nothing starts and verify refuses the aborted result.
        marker = self.path('limit-before-first-segment-marker')
        code, out, record = self.run_in_process(
            [self.tool('touch', marker)], self.path('limit-before-first-segment'),
            patches=self.limit_before_first_segment(), timeout=5)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (124, 124, 'aborted'))
        self.assertEqual(record['abort'], {'reason': 'timed out: the 5 second limit passed', 'signal': None})
        self.assertEqual(record['plan']['failed_stages'], [])
        stage = record['stages'][0]
        self.assertEqual((stage['status'], [(segment['returncode'], segment['pid']) for segment in stage['segments']]),
                         ('aborted', [(127, None)]))
        self.assertEqual((out / stage['segments'][0]['stderr']).read_bytes(),
                         b'[evidence runner] segment 1 never started: timed out: the 5 second limit passed\n')
        self.assertFalse(marker.exists(), 'no process started')
        with self.assertRaisesRegex(ValueError, 'aborted run'):
            self.verify(out, head='current')

    def test_a_failed_stage_keeps_its_code_when_the_limit_passes_before_its_dependent(self):
        # The failure code comes first: the limit that passes afterwards does not turn the plan
        # into the abort of 124; the dependent is skipped either way.
        clock = _Clock()

        def exit_seen(status):
            if status is not None:
                clock.passed = True

        marker = self.path('failed-marker')
        patches = [self.patch_segments(exit_seen), mock.patch.object(evidence, 'time', clock)]
        code, out, record = self.run_in_process(
            [self.tool('exit', '3'), self.tool('touch', marker)], self.path('failed-before-limit'),
            patches=patches, timeout=5)
        self.assertEqual((code, record['exit_code'], record['plan']['status']), (3, 3, 'failed'))
        self.assertNotIn('abort', record)
        self.assertEqual([stage['status'] for stage in record['stages']], ['failed', 'skipped'])
        self.assertEqual(record['plan']['failed_stages'], [1])
        self.assertFalse(marker.exists(), 'the dependent never ran after the failure')
        self.assertEqual([name for name in os.listdir(out) if name.startswith('stage-2')], [])

    def test_a_limit_met_between_pipe_segments_leaks_no_descriptor(self):
        # The read end kept as the stdin of the segment that never started is the parent's alone:
        # it is closed when the limit stops the stage between two segments, on every run.
        def open_descriptors():
            return len(os.listdir('/dev/fd'))

        before = open_descriptors()
        for _ in range(2):
            code, _out, record = self.run_in_process(
                [{'pipe': [self.tool('emit', 'x'), self.tool('sleep', '30')]}], self.path('limit-between-starts'),
                patches=self.limit_at_start(), timeout=5)
            self.assertEqual((code, record['plan']['status']), (124, 'aborted'))
        # Kept as <=, not ==: a serial unittest process can open or close unrelated descriptors
        # between the probes; a leaked pipe end is usually detectable above the baseline, though
        # an unrelated close in between can mask a single one.
        self.assertLessEqual(open_descriptors(), before,
                             'the read end of the pipe waiting for the second segment is closed')

    def count_open_descriptors(self):
        # Parent-level /dev/fd count; assertLessEqual against the baseline tolerates unrelated fd
        # noise in the serial unittest process, and a leaked end is usually detectable above the
        # baseline. If tests ever run concurrently, filter by pipe type or take a per-run difference.
        return len(os.listdir('/dev/fd'))

    def test_a_signal_met_between_pipe_segments_leaks_no_descriptor(self):
        # The same read end is closed when a cancelling signal stops the stage between two segments.
        def signal_now():
            os.kill(os.getpid(), signal.SIGTERM)

        before = self.count_open_descriptors()
        for _ in range(2):
            exited = mock.patch.object(evidence, '_exit_by_signal')
            with exited as exit_by_signal:
                code, _out, record = self.run_in_process(
                    [{'pipe': [self.tool('emit', 'x'), self.tool('sleep', '30')]}], self.path('signal-between-starts'),
                    patches=[self.patch_at_start(signal_now)])
            exit_by_signal.assert_called_once_with(signal.SIGTERM)
            self.assertEqual((code, record['plan']['status']), (143, 'aborted'))
        self.assertLessEqual(self.count_open_descriptors(), before,
                             'the read end of the pipe waiting for the second segment is closed')

    def test_a_start_failure_between_pipe_segments_leaks_no_descriptor(self):
        # And when the next segment cannot start: its read end is closed on the OSError path too.
        broken = self.repo / 'tools' / 'not-executable'
        broken.write_text('not a program\n')
        self.git('add', '-A')
        self.git('commit', '-qm', 'broken')
        self.commit_config({'trusted_executables': [sys.executable, str(broken)], 'templates': {}})
        before = self.count_open_descriptors()
        for _ in range(2):
            code, _out, record = self.run_in_process(
                [{'pipe': [self.tool('sleep', '30'), [str(broken)], self.tool('upper')]}],
                self.path('start-failure-between-starts'))
            self.assertEqual((code, record['plan']['status']), (127, 'aborted'))
        self.assertLessEqual(self.count_open_descriptors(), before,
                             'the read end of the pipe waiting for the segment that could not start is closed')

    def assert_group_gone(self, pid, label):
        deadline = time.monotonic() + 5
        while True:
            try:
                os.killpg(pid, 0)
            except ProcessLookupError:
                return
            if time.monotonic() >= deadline:
                self.fail('%s: process group %d is still alive' % (label, pid))
            time.sleep(0.05)

    def patch_pipe_fault(self, fail_at, error):
        """Make the given os.pipe() call in the evidence runner raise ``error`` instead.

        The proxy replaces only the runner's os reference, so pipes opened inside subprocess.Popen
        (and any other module) keep the real os.pipe; the injected call is deterministic.
        """
        real_os = evidence.os

        class OsProxy:
            def __init__(self):
                self.calls = 0

            def pipe(self):
                self.calls += 1
                if self.calls == fail_at:
                    raise error
                return real_os.pipe()

            def __getattr__(self, name):
                return getattr(real_os, name)

        proxy = OsProxy()
        return proxy, mock.patch.object(evidence, 'os', proxy)

    def patch_drain_start_failure(self, fail_at, error):
        """Make the given _Drain.start() call raise ``error`` instead of starting its thread."""
        real_start = evidence._Drain.start
        calls = []

        def start(drain):
            calls.append(drain)
            if len(calls) == fail_at:
                raise error
            return real_start(drain)

        return calls, mock.patch.object(evidence._Drain, 'start', start)

    def test_a_pipe_failure_while_starting_segments_closes_allocated_ends_and_aborts(self):
        # The start loop creates the not-final next pipe, the final out pipe and the err pipe in
        # that order. When a later os.pipe() fails (EMFILE here), every end the round allocated
        # and the read end carried as stdin must be closed, started segments ended within the
        # bounded shutdown, and the stage recorded aborted with a start failure (127), never done.
        error = OSError(errno.EMFILE, 'Too many open files')
        cases = [
            ('final-out-pipe', [self.tool('sleep', '30')], 1,
             ['could not start'], 'segment 1 could not start'),
            ('final-stderr-pipe', [self.tool('sleep', '30')], 2,
             ['could not start'], 'segment 1 could not start'),
            ('pipeline-next-pipe', [{'pipe': [self.tool('sleep', '30'), self.tool('upper')]}], 1,
             ['could not start', 'never started'], 'segment 1 could not start'),
            ('pipeline-err-pipe', [{'pipe': [self.tool('sleep', '30'), self.tool('upper')]}], 2,
             ['could not start', 'never started'], 'segment 1 could not start'),
            ('pipeline-second-final-out-pipe', [{'pipe': [self.tool('sleep', '30'), self.tool('upper')]}], 3,
             ['started', 'could not start'], 'segment 2 could not start'),
            ('pipeline-second-final-err-pipe', [{'pipe': [self.tool('sleep', '30'), self.tool('upper')]}], 4,
             ['started', 'could not start'], 'segment 2 could not start'),
        ]
        for label, plan, fail_at, kinds, subject in cases:
            with self.subTest(case=label):
                before = self.count_open_descriptors()
                proxy, patch = self.patch_pipe_fault(fail_at, error)
                code, out, record = self.run_in_process(
                    plan, self.path('pipe-failure-' + label), patches=[patch])
                self.assertEqual(proxy.calls, fail_at, 'the injected os.pipe() call was reached')
                self.assertEqual((code, record['exit_code'], record['plan']['status']),
                                 (127, 127, 'aborted'))
                self.assertEqual(record['abort'],
                                 {'reason': '%s: %s' % (subject, error), 'signal': None})
                self.assertEqual(record['plan']['failed_stages'], [])
                stage = record['stages'][0]
                self.assertEqual((stage['status'], stage['exit_code']), ('aborted', None))
                segments = stage['segments']
                self.assertEqual(len(segments), len(kinds))
                if kinds == ['started', 'could not start']:
                    self.assertGreater(segments[0]['pid'], 0)
                    self.assertEqual(segments[0]['returncode'], -int(signal.SIGTERM))
                else:
                    self.assertEqual([(segment['returncode'], segment['pid']) for segment in segments],
                                     [(127, None)] * len(segments))
                reason = str(error)
                if 'never started' in kinds:
                    stderr = ('[evidence runner] segment 2 never started: segment 1 could not start: %s\n'
                              % reason).encode()
                    self.assertEqual((out / segments[1]['stderr']).read_bytes(), stderr)
                if kinds[-1] == 'could not start':
                    number = len(kinds)
                    stderr = ('[evidence runner] segment %d could not start: %s\n' % (number, reason)).encode()
                    self.assertEqual((out / segments[-1]['stderr']).read_bytes(), stderr)
                self.assertLessEqual(self.count_open_descriptors(), before,
                                     label + ': a pipe end allocated this round leaked')
                for pid in self.pids(record):
                    self.assertFalse(alive(pid), '%s: pid %d still alive' % (label, pid))
                    self.assert_group_gone(pid, label)
                with self.assertRaisesRegex(ValueError, 'aborted run'):
                    self.verify(out, head='current')

    def test_a_drain_start_failure_ends_the_registered_segment_and_closes_unstarted_ends(self):
        # Popen succeeded and a drain may already be started when a later _Drain.start() raises.
        # The process must already be registered for the bounded shutdown and reaped, the read end
        # of every drain that never started must be closed, started drains joined, and the run
        # must fail explicitly as a runner error (125) instead of a completed stage.
        for fail_at, label in ((1, 'first-drain'), (2, 'second-drain')):
            with self.subTest(case=label):
                error = RuntimeError('cannot start drain thread')
                before = self.count_open_descriptors()
                calls, drain_patch = self.patch_drain_start_failure(fail_at, error)
                real_popen = subprocess.Popen
                processes = []

                def popen(*args, **kwargs):
                    process = real_popen(*args, **kwargs)
                    if kwargs.get('start_new_session'):
                        processes.append(process)
                    return process

                popen_patch = mock.patch.object(evidence.subprocess, 'Popen', popen)
                code, out, record = self.run_in_process(
                    [self.tool('sleep', '30')], self.path('drain-failure-' + label),
                    patches=[popen_patch, drain_patch])

                def cleanup_leftover(processes):
                    for process in processes:
                        if process.poll() is None:
                            try:
                                os.killpg(process.pid, signal.SIGKILL)
                            except OSError:
                                pass
                            try:
                                process.wait(timeout=5)
                            except OSError:
                                pass

                self.addCleanup(cleanup_leftover, processes)
                self.assertEqual(len(calls), fail_at, 'the injected _Drain.start() call was reached')
                for drain in calls:
                    if drain.ident is not None:
                        self.assertFalse(drain.is_alive(), '%s: the started drain was joined' % label)
                self.assertEqual((code, record['exit_code'], record['plan']['status']),
                                 (125, 125, 'aborted'))
                self.assertEqual(record['abort'],
                                 {'reason': 'runner error in stage 1: RuntimeError(\'cannot start drain thread\')',
                                  'signal': None})
                self.assertEqual(record['plan']['failed_stages'], [])
                stage = record['stages'][0]
                self.assertEqual((stage['status'], stage['exit_code'], stage['segments']),
                                 ('aborted', None, []))
                self.assertEqual(len(processes), 1)
                self.assertIsNotNone(processes[0].poll(), 'the started segment was ended and reaped')
                self.assertFalse(alive(processes[0].pid), '%s: segment pid still alive' % label)
                self.assert_group_gone(processes[0].pid, label)
                self.assertLessEqual(self.count_open_descriptors(), before,
                                     label + ': a drain read end or carried stdin leaked')
                with self.assertRaisesRegex(ValueError, 'aborted run'):
                    self.verify(out, head='current')

    def test_a_drain_start_failure_covers_pipeline_read_fds_started_drains_and_base_exceptions(self):
        # The non-final segment of a pipeline carries the next pipe's read end in read_fd; a drain
        # whose start raises after the thread started has ident set and must be joined, not have
        # its read end closed again; a non-OSError BaseException takes the same outer cleanup but
        # is not turned into a 125 result by the Exception handler. A drain that is slow to finish
        # is joined before the runner error escapes, so dropping that join leaves it alive here.
        def capture_processes():
            real_popen = subprocess.Popen
            processes = []

            def popen(*args, **kwargs):
                process = real_popen(*args, **kwargs)
                if kwargs.get('start_new_session'):
                    processes.append(process)
                return process

            return processes, mock.patch.object(evidence.subprocess, 'Popen', popen)

        def cleanup_processes(processes):
            for process in processes:
                if process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    try:
                        process.wait(timeout=5)
                    except (OSError, subprocess.TimeoutExpired):
                        pass

        with self.subTest(case='pipeline-nonfinal-drain'):
            error = RuntimeError('cannot start drain thread')
            before = self.count_open_descriptors()
            processes, popen_patch = capture_processes()
            self.addCleanup(cleanup_processes, processes)
            calls, drain_patch = self.patch_drain_start_failure(1, error)
            code, out, record = self.run_in_process(
                [{'pipe': [self.tool('sleep', '30'), self.tool('upper')]}],
                self.path('pipeline-nonfinal-drain-failure'), patches=[popen_patch, drain_patch])
            self.assertEqual(len(calls), 1)
            self.assertEqual((code, record['exit_code'], record['plan']['status']), (125, 125, 'aborted'))
            self.assertEqual(record['abort'],
                             {'reason': "runner error in stage 1: RuntimeError('cannot start drain thread')",
                              'signal': None})
            self.assertEqual(record['stages'][0]['segments'], [])
            self.assertEqual(len(processes), 1, 'the second segment never started')
            self.assertIsNotNone(processes[0].poll())
            self.assertFalse(alive(processes[0].pid))
            self.assert_group_gone(processes[0].pid, 'pipeline-nonfinal-drain')
            self.assertLessEqual(self.count_open_descriptors(), before,
                                 'the carried read_fd and drain read end were closed')
            with self.assertRaisesRegex(ValueError, 'aborted run'):
                self.verify(out, head='current')

        with self.subTest(case='ident-set-drain'):
            error = RuntimeError('cannot start drain thread')
            before = self.count_open_descriptors()
            processes, popen_patch = capture_processes()
            real_start = evidence._Drain.start
            real_join = evidence._Drain.join
            real_run = evidence._Drain.run
            real_os = evidence.os
            calls, joined, thread_errors, closed = [], [], [], []

            class OsProxy:
                def close(self, fd):
                    closed.append(fd)
                    return real_os.close(fd)

                def __getattr__(self, name):
                    return getattr(real_os, name)

            def start_then_raise(drain):
                calls.append(drain)
                real_start(drain)
                raise error

            def slow_run(drain):
                try:
                    time.sleep(0.25)
                    return real_run(drain)
                except BaseException as exc:
                    thread_errors.append(exc)
                    raise

            def record_join(drain, timeout=None):
                joined.append(drain)
                return real_join(drain, timeout)

            self.addCleanup(lambda calls=calls: [drain.join(5) for drain in calls if drain.ident is not None])
            self.addCleanup(cleanup_processes, processes)
            drain_patch = mock.patch.object(evidence._Drain, 'start', start_then_raise)
            code, out, record = self.run_in_process(
                [self.tool('sleep', '30')], self.path('ident-set-drain-failure'),
                patches=[popen_patch, drain_patch,
                         mock.patch.object(evidence._Drain, 'run', slow_run),
                         mock.patch.object(evidence._Drain, 'join', record_join),
                         mock.patch.object(evidence, 'os', OsProxy())])
            self.assertEqual(len(calls), 1)
            self.assertIsNotNone(calls[0].ident, 'the drain thread started before the error')
            self.assertIn(calls[0], joined, 'the started drain was joined before the error escaped')
            self.assertFalse(calls[0].is_alive(), 'the started drain was joined')
            self.assertEqual(thread_errors, [], 'the started drain finished without an error')
            self.assertNotIn(calls[0].read_fd, closed,
                             'the parent never closed the read end owned by the started drain')
            self.assertEqual((code, record['exit_code'], record['plan']['status']), (125, 125, 'aborted'))
            self.assertEqual(record['abort'],
                             {'reason': "runner error in stage 1: RuntimeError('cannot start drain thread')",
                              'signal': None})
            self.assertEqual(record['stages'][0]['segments'], [])
            self.assertEqual(len(processes), 1)
            self.assertIsNotNone(processes[0].poll())
            self.assertFalse(alive(processes[0].pid))
            self.assert_group_gone(processes[0].pid, 'ident-set-drain')
            self.assertLessEqual(self.count_open_descriptors(), before,
                                 'no descriptor was closed twice or leaked')
            with self.assertRaisesRegex(ValueError, 'aborted run'):
                self.verify(out, head='current')

        with self.subTest(case='base-exception'):
            class DrainBaseFailure(BaseException):
                pass

            before = self.count_open_descriptors()
            processes, popen_patch = capture_processes()
            self.addCleanup(cleanup_processes, processes)
            calls, drain_patch = self.patch_drain_start_failure(1, DrainBaseFailure('not an Exception'))
            out = self.path('base-exception-drain-failure')
            with self.assertRaises(DrainBaseFailure):
                self.run_in_process([self.tool('sleep', '30')], out, patches=[popen_patch, drain_patch])
            self.assertEqual(len(calls), 1)
            self.assertFalse(out.exists(), 'the failed run leaves no half-written output directory')
            self.assertEqual(len(processes), 1)
            self.assertIsNotNone(processes[0].poll())
            self.assertFalse(alive(processes[0].pid))
            self.assert_group_gone(processes[0].pid, 'base-exception')
            self.assertLessEqual(self.count_open_descriptors(), before,
                                 'no descriptor leaked on the escape')

        with self.subTest(case='delayed-drain-join'):
            error = RuntimeError('cannot start drain thread')
            real_run = evidence._Drain.run

            def delayed_run(drain):
                time.sleep(0.5)
                return real_run(drain)

            processes, popen_patch = capture_processes()
            self.addCleanup(cleanup_processes, processes)
            calls, drain_patch = self.patch_drain_start_failure(2, error)
            code, _out, record = self.run_in_process(
                [self.tool('sleep', '30')], self.path('delayed-drain-failure'),
                patches=[popen_patch, drain_patch, mock.patch.object(evidence._Drain, 'run', delayed_run)])
            self.assertEqual(len(calls), 2)
            self.assertIsNotNone(calls[0].ident)
            self.assertFalse(calls[0].is_alive(), 'the started drain was joined before the error escaped')
            self.assertEqual((code, record['exit_code'], record['plan']['status']), (125, 125, 'aborted'))
            self.assertEqual(record['abort'],
                             {'reason': "runner error in stage 1: RuntimeError('cannot start drain thread')",
                              'signal': None})

    def test_a_runner_error_merges_cleanup_problems_and_live_drains_into_the_abort_reason(self):
        # The outer BaseException cleanup of _run_stage keeps the problems returned by _shutdown
        # and a drain still alive after the bounded join, and the 125 runner error reports them
        # after its own reason; the plan stays fail-closed and the process is still ended.
        def capture_processes():
            real_popen = subprocess.Popen
            processes = []

            def popen(*args, **kwargs):
                process = real_popen(*args, **kwargs)
                if kwargs.get('start_new_session'):
                    processes.append(process)
                return process

            return processes, mock.patch.object(evidence.subprocess, 'Popen', popen)

        def cleanup_processes(processes):
            for process in processes:
                if process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    try:
                        process.wait(timeout=5)
                    except (OSError, subprocess.TimeoutExpired):
                        pass

        with self.subTest(case='shutdown-problem'):
            error = RuntimeError('cannot start drain thread')
            before = self.count_open_descriptors()
            processes, popen_patch = capture_processes()
            self.addCleanup(cleanup_processes, processes)
            real_shutdown = evidence._shutdown

            def shutdown_with_problem(started):
                return real_shutdown(started) + ['synthetic cleanup problem']

            calls, drain_patch = self.patch_drain_start_failure(1, error)
            code, out, record = self.run_in_process(
                [self.tool('sleep', '30')], self.path('runner-error-shutdown-problem'),
                patches=[popen_patch, drain_patch,
                         mock.patch.object(evidence, '_shutdown', shutdown_with_problem)])
            self.assertEqual(len(calls), 1)
            self.assertEqual((code, record['exit_code'], record['plan']['status']), (125, 125, 'aborted'))
            self.assertEqual(record['abort'], {
                'reason': "runner error in stage 1: RuntimeError('cannot start drain thread'); "
                          'a segment process group could not be ended: synthetic cleanup problem',
                'signal': None})
            self.assertEqual(record['plan']['failed_stages'], [])
            self.assertEqual((record['stages'][0]['status'], record['stages'][0]['exit_code'],
                              record['stages'][0]['segments']), ('aborted', None, []))
            self.assertEqual(len(processes), 1)
            self.assertIsNotNone(processes[0].poll())
            self.assertFalse(alive(processes[0].pid))
            self.assert_group_gone(processes[0].pid, 'shutdown-problem')
            self.assertLessEqual(self.count_open_descriptors(), before)
            with self.assertRaisesRegex(ValueError, 'aborted run'):
                self.verify(out, head='current')

        with self.subTest(case='live-drain'):
            error = RuntimeError('cannot start drain thread')
            before = self.count_open_descriptors()
            release = threading.Event()
            real_run = evidence._Drain.run
            real_join = evidence._Drain.join

            def blocked_run(drain):
                release.wait(10)
                return real_run(drain)

            def short_join(drain, timeout=None):
                return real_join(drain, 0.05)

            processes, popen_patch = capture_processes()
            self.addCleanup(cleanup_processes, processes)
            calls, drain_patch = self.patch_drain_start_failure(2, error)
            try:
                code, out, record = self.run_in_process(
                    [self.tool('sleep', '30')], self.path('runner-error-live-drain'),
                    patches=[popen_patch, drain_patch,
                             mock.patch.object(evidence._Drain, 'run', blocked_run),
                             mock.patch.object(evidence._Drain, 'join', short_join)])
                self.assertEqual(len(calls), 2)
                self.assertIsNotNone(calls[0].ident)
                self.assertEqual((code, record['exit_code'], record['plan']['status']), (125, 125, 'aborted'))
                self.assertEqual(record['abort'], {
                    'reason': "runner error in stage 1: RuntimeError('cannot start drain thread'); "
                              'a captured stream stayed open after every segment ended: a program '
                              'left the managed process group',
                    'signal': None})
                self.assertEqual(record['stages'][0]['segments'], [])
                self.assertEqual(len(processes), 1)
                self.assertIsNotNone(processes[0].poll())
                self.assertFalse(alive(processes[0].pid))
                self.assert_group_gone(processes[0].pid, 'live-drain')
                self.assertTrue(calls[0].is_alive(), 'the stuck drain was still alive when reported')
                with self.assertRaisesRegex(ValueError, 'aborted run'):
                    self.verify(out, head='current')
            finally:
                release.set()
                for drain in calls:
                    if drain.ident is not None:
                        real_join(drain, 5)
            self.assertLessEqual(self.count_open_descriptors(), before, 'the released drain closed its read end')

    def test_second_signal_during_the_grace_period_keeps_the_abort_record(self):
        out = self.path('out')
        runner = subprocess.Popen([sys.executable, str(SCRIPTS / 'evidence.py'), 'run', '--repo', str(self.repo),
                                   '--version', '2', '--out', str(out), '--stages',
                                   str(self.plan_file([{'pipe': [self.tool('bg-sleep', '30'), self.tool('upper')]}]))],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: runner.poll() is None and runner.kill())
        deadline = time.monotonic() + 10
        while not out.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        # The leader ignores SIGTERM, so the first signal opens the 2 second grace period in which the second arrives.
        time.sleep(0.8)
        runner.send_signal(signal.SIGTERM)
        time.sleep(0.4)
        runner.send_signal(signal.SIGINT)
        stdout, stderr = runner.communicate(timeout=15)
        self.assertEqual(runner.returncode, -signal.SIGTERM, stdout + stderr)
        self.assertNotIn('Traceback', stderr)
        record = json.loads((out / 'result.json').read_text())
        self.assertEqual(record['plan']['status'], 'aborted')
        self.assertEqual(record['abort'], {'reason': 'cancelled by signal 15', 'signal': signal.SIGTERM})
        self.assertEqual(record['exit_code'], 128 + signal.SIGTERM)
        self.assert_gone(record, 'double-signal')

    def test_retention_of_one_two_and_odd_limits_keeps_the_log_bounded(self):
        marker = (b'\n[evidence runner kept the first %d and the last %d of %d raw bytes; '
                  b'the sha256 in result.json covers all raw bytes]\n')
        for limit in (1, 2, 3, 5, 7):
            with self.subTest(limit=limit):
                result, out, record = self.run_plan([self.tool('flood', 'stdout', 200000, 'x', '0')],
                                                    '--retain-bytes', str(limit))
                self.assertEqual(result.returncode, 0)
                segment, = record['stages'][0]['segments']
                data = (out / segment['stdout']).read_bytes()
                head, tail = limit - limit // 2, limit // 2
                self.assertEqual((segment['stdout_bytes'], segment['stdout_retained_bytes'],
                                  segment['stdout_truncated']), (200000, limit, True))
                self.assertEqual(data, b'x' * head + marker % (head, tail, 200000) + b'x' * tail)
                self.assertEqual(segment['stdout_sha256'], hashlib.sha256(data).hexdigest())
                self.assertEqual(segment['stdout_raw_sha256'], hashlib.sha256(b'x' * 200000).hexdigest())
                with self.assertRaisesRegex(ValueError, 'stdout is truncated \\(%d of 200000 raw bytes kept\\)' % limit):
                    self.verify(out, head='current')
        # At or below the limit nothing is cut, also with a limit of 1 that keeps no tail.
        for size in (0, 1):
            with self.subTest(size=size):
                _result, out, record = self.run_plan([self.tool('flood', 'stdout', size, 'x', '0')],
                                                     '--retain-bytes', '1')
                segment, = record['stages'][0]['segments']
                self.assertEqual((segment['stdout_bytes'], segment['stdout_retained_bytes'],
                                  segment['stdout_truncated']), (size, size, False))
                self.assertEqual((out / segment['stdout']).read_bytes(), b'x' * size)
                self.verify(out, head='current')

    # Review round of PR #25: the script operand of an interpreter.

    def test_stdin_fd_script_operand_is_rejected_in_every_spelling_and_through_symlinks(self):
        marker = self.path('first-marker')
        links = {'link-stdin.py': '/dev/stdin', 'link-proc.py': '/proc/self/fd/0', 'link-fd.py': '/dev/fd/0',
                 'chain.py': 'link-proc.py', 'dirlink': '/dev'}
        for name, target in links.items():
            (self.repo / name).symlink_to(target)
        self.git('add', '-A')
        self.git('commit', '-qm', 'links')
        cases = (
            ('dev-dot', '/dev/./stdin'), ('dev-double-slash', '/dev//stdin'), ('dev-updown', '/dev/../dev/stdin'),
            ('dev-stdin', '/dev/stdin'), ('fd', '/dev/fd/0'), ('fd-dot', '/dev/./fd/0'), ('fd-slash', '/dev//fd/0'),
            ('proc-self', '/proc/self/fd/0'), ('proc-self-dot', '/proc/self/./fd/0'),
            ('proc-self-slash', '/proc/self//fd/0'), ('proc-thread', '/proc/thread-self/fd/0'),
            ('proc-task', '/proc/self/task/1/fd/0'), ('proc-pid', '/proc/1234/fd/0'),
            ('link-stdin', str(self.repo / 'link-stdin.py')), ('link-proc', str(self.repo / 'link-proc.py')),
            ('link-fd', str(self.repo / 'link-fd.py')), ('link-chain', str(self.repo / 'chain.py')),
            ('dir-link', str(self.repo / 'dirlink' / 'stdin')),
        )
        for label, operand in cases:
            with self.subTest(case=label):
                self.refused('stdin-' + label,
                             [{'pipe': [self.tool('touch', marker), [sys.executable, operand]]}], 'stage-stdin-script')
        self.assertFalse(marker.exists(), 'no segment started for a refused spelling')
        # A link to an ordinary script is still a script by path.
        (self.repo / 'alias.py').symlink_to(self.repo / 'tools' / 'tool.py')
        _result, out, record = self.run_plan([[sys.executable, str(self.repo / 'alias.py'), 'emit', 'via link']])
        self.assertEqual(record['exit_code'], 0)
        self.assertEqual((out / record['stages'][0]['segments'][0]['stdout']).read_text(), 'via link\n')

    # Final review round of PR #25: macOS keeps /dev (devfs) case-insensitive, so /DEV/stdin is
    # /dev/stdin there. The operands need not exist here: the rule judges the path as written,
    # link by link, before anything starts. The link names are created in the temp repo, which macOS
    # also keeps case-insensitive: no two of them may differ by case alone.

    def test_fd_script_operand_case_aliases_are_rejected_like_the_lowercase_spellings(self):
        marker = self.path('first-marker')
        links = {'DEV-link.py': '/DEV/stdin', 'Dev-fd-link.py': '/Dev/fd/0', 'chain.py': 'DEV-link.py',
                 'DEV-dir': '/DEV', 'Dev-fd-dir': '/Dev'}
        for name, target in links.items():
            (self.repo / name).symlink_to(target)
        self.git('add', '-A')
        self.git('commit', '-qm', 'case links')
        cases = (
            ('DEV-stdin', '/DEV/stdin'), ('Dev-stdin', '/Dev/stdin'), ('sTDIN', '/dev/STDIN'),
            ('DEV-fd-0', '/DEV/fd/0'), ('Dev-fd-0', '/Dev/fd/0'), ('DEV-fd-1', '/DEV/fd/1'),
            ('Dev-FD-1', '/Dev/FD/1'), ('DEV-dot', '/DEV/./stdin'), ('DEV-updown', '/DEV/../DEV/stdin'),
            ('PROC-thread-self', '/PROC/thread-self/FD/0'),
            ('link-DEV-stdin', str(self.repo / 'DEV-link.py')), ('link-Dev-fd', str(self.repo / 'Dev-fd-link.py')),
            ('link-chain', str(self.repo / 'chain.py')), ('dir-DEV', str(self.repo / 'DEV-dir' / 'stdin')),
            ('dir-Dev', str(self.repo / 'Dev-fd-dir' / 'fd' / '0')),
        )
        for label, operand in cases:
            with self.subTest(case=label):
                self.refused('case-' + label,
                             [{'pipe': [self.tool('touch', marker), [sys.executable, operand]]}, self.tool('emit', 'x')],
                             'stage-stdin-script')
        self.assertFalse(marker.exists(), 'no segment started for a case alias of an fd path')
        # verify_check loads a supplied plan through the same rule, whatever result it is given.
        _result, out, record = self.run_plan([self.tool('emit', 'ordinary script by path')])
        self.assertEqual(record['exit_code'], 0)
        self.verify(out, head='current', stages_file=self.plan_file([self.tool('emit', 'ordinary script by path')]))
        for label, operand in cases[:6]:
            with self.subTest(verify=label):
                variant = self.plan_file([self.tool('emit', 'x'), [sys.executable, operand]])
                with self.assertRaisesRegex(ValueError, 'stage-stdin-script'):
                    self.verify(out, head='current', stages_file=variant)
        self.verify(out, head='current', stages_file=self.plan_file([self.tool('emit', 'ordinary script by path')]))

    def bounded(self, function, *args, seconds=20, **kwargs):
        """Call in a thread and fail when it has not returned: a preflight that never returns would
        otherwise hang this test the same way it hangs run --stages."""
        box = {}

        def call():
            try:
                box['value'] = function(*args, **kwargs)
            except BaseException as exc:  # re-raised below, so unittest reports it for this test
                box['error'] = exc

        thread = threading.Thread(target=call, daemon=True)
        thread.start()
        thread.join(seconds)
        if 'error' in box:
            raise box['error']
        if 'value' not in box:
            self.fail('%s(%s) did not return within %s seconds'
                      % (getattr(function, '__name__', function), ', '.join(map(repr, args)), seconds))
        return box['value']

    def test_long_s_aliases_of_restricted_names_are_rejected_like_the_lowercase_spellings(self):
        # Review round 3 of PR #25: macOS folds file names by Unicode, where the long s (U+017F)
        # is s, so /bin/BAſH runs /bin/bash there, and lower() keeps ſ, so the preflight passed it.
        # The #! line is read as text and argv[0] is judged by its name, so no case-insensitive
        # file system is needed; the names made in the temp repo differ by more than case.
        long_s, marker = '\u017f', self.path('long-s-marker')
        # (file, #! interpreter, rejection code or None to run)
        scripts = (
            ('long-s-sh', '/bin/%sh' % long_s, 'stage-shell-interpreter'),
            ('long-s-bash', '/bin/BA%sH' % long_s, 'stage-shell-interpreter'),
            ('long-s-dash', '/bin/Da%sh' % long_s, 'stage-shell-interpreter'),
            ('long-s-dir-sh', '/tool%r/bin/%sh' % (long_s, long_s), 'stage-shell-interpreter'),
            ('long-s-env', '/u%sr/bin/env' % long_s, 'stage-launcher-shebang'),
            ('long-s-sed', '/usr/bin/%sed' % long_s, 'stage-launcher-shebang'),
            ('long-s-python', sys.executable, None),
        )
        paths = {}
        for name, interpreter, code in scripts:
            path = self.repo / name
            content = ('printf SHELL_RAN > %s\n' % shlex.quote(str(marker)) if code
                       else 'import sys\nsys.stdout.write("via %s\\n")\n' % name)
            path.write_text('#!' + interpreter + '\n' + content)
            path.chmod(0o755)
            paths[name] = str(path)
        # The documented positive example is judged, not run: the host need not have it.
        plain = self.repo / 'long-s-usr-bin-python3'
        plain.write_text('#!/usr/bin/python3\nprint("x")\n')
        self.assertEqual(evidence.validate_stages([[str(plain)]], {str(plain)}), [{'argv': [str(plain)]}])
        self.git('add', '-A')
        self.git('commit', '-qm', 'long s scripts')
        self.commit_config({'trusted_executables': [
            sys.executable, '/bin/%sh' % long_s, '/usr/bin/%sed' % long_s,
            '/tool%r/%sh' % (long_s, long_s), *paths.values()], 'templates': {}})
        for name, _interpreter, code in scripts:
            if code:
                self.refused('long-s-' + name, [self.tool('touch', marker), [paths[name]]], code)
        for label, segment, code in (
                ('sh', ['/bin/%sh' % long_s, '-c', 'true'], 'stage-shell-interpreter'),
                ('dir-sh', ['/tool%r/%sh' % (long_s, long_s), '-c', 'true'], 'stage-shell-interpreter'),
                ('sed', ['/usr/bin/%sed' % long_s, 's/x/y/', 'f'], 'stage-inline-program'),
                ('stdin-operand', [sys.executable, '/DEV/%sTDIN' % long_s], 'stage-stdin-script')):
            self.refused('long-s-argv0-' + label,
                         [self.tool('touch', marker), segment], code)
        self.assertFalse(marker.exists(), 'no long s alias of a shell, sed or an fd path ran')
        # The names are folded, not lowercased: lower() alone leaves the long s as it is.
        for name, root in (('ſh', 'sh'), ('BAſH', 'bash'), ('python3.13T', 'python'), ('Rscript', 'rscript'),
                           ('perldoc', 'perldoc'), ('r2', 'r2')):
            with self.subTest(root=name):
                self.assertEqual(evidence._interpreter_root(name), root)
        _result, out, record = self.run_plan([[paths['long-s-python']]])
        self.assertEqual(record['exit_code'], 0)
        self.assertEqual((out / record['stages'][0]['segments'][0]['stdout']).read_text(),
                         'via long-s-python\n')
        # verify_check loads a supplied plan through the same rule, whatever result it is given.
        for label, stage, code in (
                ('shebang', [paths['long-s-sh']], 'stage-shell-interpreter'),
                ('argv0', ['/bin/%sh' % long_s, '-c', 'true'], 'stage-shell-interpreter'),
                ('inline', ['/usr/bin/%sed' % long_s, 's/x/y/', 'f'], 'stage-inline-program'),
                ('stdin-operand', [sys.executable, '/DEV/%sTDIN' % long_s], 'stage-stdin-script')):
            with self.subTest(verify=label):
                variant = self.plan_file([self.tool('emit', 'x'), stage])
                with self.assertRaisesRegex(ValueError, code):
                    self.verify(out, head='current', stages_file=variant)

    def test_leading_double_slash_script_operands_are_refused_without_hanging(self):
        # Review round 3 of PR #25: os.path.normpath keeps a leading // and dirname('//') is '//',
        # so the link walk upwards never reached a root and run --stages and
        # verify_check(stages_file=) hung. Every call is bounded here so a regression fails
        # instead of hanging. POSIX leaves a leading // to the implementation; the rule reads it
        # as one slash, so an fd path spelled that way is an fd path and anything else written
        # with // is refused as not normalized.
        marker = self.path('double-slash-marker')
        (self.repo / 'double-link.py').symlink_to('//DEV/stdin')
        self.git('add', '-A')
        self.git('commit', '-qm', 'double slash link')
        repo = str(self.repo)
        cases = (
            ('DEV-stdin', '//DEV/stdin', 'stage-stdin-script'),
            ('dev-stdin', '//dev/stdin', 'stage-stdin-script'),
            ('dev-fd', '//dev/fd/0', 'stage-stdin-script'),
            ('three-slashes', '///DEV/stdin', 'stage-stdin-script'),
            ('DEV-dot', '//DEV/./stdin', 'stage-stdin-script'),
            ('link', repo + '/double-link.py', 'stage-stdin-script'),
            ('only', '//', 'stage-script-path'),
            ('ordinary', '//tmp/ordinary.py', 'stage-script-path'),
            ('ordinary-dot', '//tmp/./x/../ordinary.py', 'stage-script-path'),
        )
        for label, operand, code in cases:
            self.bounded(self.refused, 'double-slash-' + label,
                         [{'pipe': [self.tool('touch', marker), [sys.executable, operand]]},
                          self.tool('emit', 'x')], code)
        self.assertFalse(marker.exists(), 'no segment started for an operand written with a leading //')
        self.assertIs(self.bounded(evidence._leads_to_fd_script, '//DEV/stdin'), True)
        self.assertIs(self.bounded(evidence._leads_to_fd_script, '//tmp/ordinary.py'), False)
        self.assertIs(self.bounded(evidence._leads_to_fd_script, '//'), False)
        _result, out, record = self.run_plan([self.tool('emit', 'ordinary script by path')])
        self.assertEqual(record['exit_code'], 0)
        for label, operand, code in (cases[0], cases[7]):
            with self.subTest(verify=label):
                variant = self.plan_file([self.tool('emit', 'x'), [sys.executable, operand]])
                with self.assertRaisesRegex(ValueError, code):
                    self.bounded(self.verify, out, head='current', stages_file=variant)
        self.bounded(self.verify, out, head='current',
                     stages_file=self.plan_file([self.tool('emit', 'ordinary script by path')]))

    def test_shebang_interpreter_is_judged_by_its_link_target_and_case(self):
        bash, env = shutil.which('bash'), shutil.which('env')
        self.assertIsNotNone(bash)
        self.assertIsNotNone(env)
        marker = self.path('shebang-marker')
        (self.repo / 'bashlink').symlink_to(bash)
        (self.repo / 'sub').mkdir()
        (self.repo / 'sub' / 'bashrel').symlink_to('../bashlink')
        (self.repo / 'envlink').symlink_to(env)
        (self.repo / 'pylink').symlink_to(sys.executable)
        repo = str(self.repo)
        # (file, #! interpreter, rejection code or None to run)
        scripts = (
            ('case-sh', '/bin/SH', 'stage-shell-interpreter'),
            ('case-bash', '/bin/BASH', 'stage-shell-interpreter'),
            ('case-bash-mixed', '/bin/Bash', 'stage-shell-interpreter'),
            ('link-bash', repo + '/bashlink', 'stage-shell-interpreter'),
            ('link-bash-chain', repo + '/sub/bashrel', 'stage-shell-interpreter'),
            ('link-bash-dotdot', repo + '/sub/../bashlink', 'stage-shell-interpreter'),
            ('case-env', '/usr/bin/ENV', 'stage-launcher-shebang'),
            ('link-env', repo + '/envlink', 'stage-launcher-shebang'),
            ('case-awk', '/usr/bin/AWK', 'stage-launcher-shebang'),
            ('case-sed', '/usr/bin/SED', 'stage-launcher-shebang'),
            ('case-bash-option', '/bin/BASH -c', 'stage-shell-interpreter'),
            ('plain-python', sys.executable, None),
            ('link-python', repo + '/pylink', None),
            ('link-python-dotdot', repo + '/sub/../pylink', None),
        )
        paths = {}
        for name, interpreter, code in scripts:
            path = self.repo / name
            # A refused script would leave the marker behind had its interpreter run; an allowed one prints.
            content = ('printf SHELL_RAN > %s\n' % shlex.quote(str(marker)) if code
                       else 'import sys\nsys.stdout.write("via %s\\n")\n' % name)
            path.write_text('#!' + interpreter + '\n' + content)
            path.chmod(0o755)
            paths[name] = str(path)
        self.git('add', '-A')
        self.git('commit', '-qm', 'shebang scripts')
        self.commit_config({'trusted_executables': [sys.executable, *paths.values()], 'templates': {}})
        for name, _interpreter, code in scripts:
            with self.subTest(script=name):
                if code:
                    self.refused('shebang-' + name, [self.tool('touch', marker), [paths[name]]], code)
                else:
                    _result, out, record = self.run_plan([[paths[name]]])
                    self.assertEqual(record['exit_code'], 0)
                    self.assertEqual((out / record['stages'][0]['segments'][0]['stdout']).read_text(),
                                     'via %s\n' % name)
        self.assertFalse(marker.exists(), 'no shebang interpreter that is a shell or a launcher ran')
        # argv[0] itself is read the same way: its case, a trailing version and its link target.
        for argv0, code in (('/bin/BASH', 'stage-shell-interpreter'), ('/bin/Sh', 'stage-shell-interpreter'),
                            ('/opt/tools/bash5', 'stage-shell-interpreter'), ('/usr/bin/ENV', 'stage-launcher'),
                            ('/usr/bin/TIMEOUT', 'stage-launcher'), ('/usr/bin/AWK', 'stage-inline-program')):
            with self.subTest(argv0=argv0):
                with self.assertRaisesRegex(ValueError, code):
                    evidence.validate_stages([[argv0, 'x']], {argv0})

    def test_interpreter_script_operand_must_be_an_absolute_normalized_path(self):
        repo = str(self.repo)
        for label, operand in (('relative', 'tools/tool.py'), ('dot-segment', repo + '/tools/./tool.py'),
                               ('double-slash', repo + '//tools/tool.py'),
                               ('parent', repo + '/tools/../tools/tool.py'), ('trailing-slash', repo + '/tools/')):
            with self.subTest(case=label):
                self.refused('path-' + label, [[sys.executable, operand, 'emit', 'x']], 'stage-script-path')

    def test_interpreter_names_match_case_and_version_but_not_a_shared_prefix(self):
        restricted = ('Rscript', 'R', 'PHP', 'python3.13t', 'pythonw', 'perl5.38.2', 'luajit-2.1.0-beta3',
                      'nodejs', 'js78')
        plain = ('python-config', 'python3-config', 'perldoc', 'r2', 'node-red', 'perltidy')
        for name in restricted + plain:
            argv = ['/opt/tools/' + name, '-e', 'system("id")']
            with self.subTest(name=name):
                if name in restricted:
                    with self.assertRaisesRegex(ValueError, 'stage-interpreter-option'):
                        evidence.validate_stages([argv], {'/opt/tools/' + name})
                else:
                    self.assertEqual(evidence.validate_stages([argv], {'/opt/tools/' + name}), [{'argv': argv}])
        # Rscript with its canonical capital R is refused at the CLI like lowercase rscript.
        self.commit_config({'trusted_executables': [sys.executable, '/opt/tools/Rscript'], 'templates': {}})
        self.refused('rscript-e', [['/opt/tools/Rscript', '-e', 'system("id")']], 'stage-interpreter-option')
        # A whitelisted program that only shares the python prefix runs when it is a plain script.
        config = self.repo / 'python-config'
        config.write_text('#!%s\nimport sys\nsys.stdout.write("config\\n")\n' % sys.executable)
        config.chmod(0o755)
        self.commit_config({'trusted_executables': [sys.executable, str(config)], 'templates': {}})
        _result, out, record = self.run_plan([[str(config)]])
        self.assertEqual(record['exit_code'], 0)
        self.assertEqual((out / record['stages'][0]['segments'][0]['stdout']).read_text(), 'config\n')

    def test_v1_contrast_and_compat_entries_keep_their_behaviour(self):
        # v1 stays as it was: the shell swallows the 7 and the run returns 0.
        bash = shutil.which('bash')
        self.assertIsNotNone(bash)
        v1_out = self.path('v1')
        result = subprocess.run([sys.executable, str(SCRIPTS / 'evidence.py'), 'run', '--repo', str(self.repo),
                                 '--out', str(v1_out), '--', bash, '-c', 'exit 7 | cat'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        # PIPE-01 only shows the old behaviour of the compat entry: a subprogram's own shell pipeline
        # is that program's business, so the step exit code is 0. The stage entry refuses python -c.
        steps = self.path('steps.json')
        steps.write_text(json.dumps({'steps': [[sys.executable, '-c',
                                               'import subprocess; subprocess.run(["bash", "-c", "exit 7 | cat"])']]}))
        compat = self.path('compat')
        result = subprocess.run([sys.executable, str(SCRIPTS / 'evidence.py'), 'run', '--repo', str(self.repo),
                                 '--version', '2', '--out', str(compat), '--steps', str(steps)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads((compat / 'result.json').read_text())['steps'][0]['returncode'], 0)
        self.refused('python-c-stage', [[sys.executable, '-c', 'print(1)']], 'stage-interpreter-option')

    def test_stage_source_options_and_plan_shapes_fail_closed(self):
        good = [self.tool('emit', 'x')]
        extra = [str(self.repo / 'tools' / 'tool.py')]
        refused = (
            ('stages-with-argv', good, ['--', *extra]),
            ('stages-with-template', good, ['--template', 'ok']),
            ('timeout-without-stages', None, ['--timeout', '5', '--', *self.tool('emit', 'x')]),
            ('retain-without-stages', None, ['--retain-bytes', '5', '--', *self.tool('emit', 'x')]),
            ('retain-zero', good, ['--retain-bytes', '0']),
            ('retain-negative', good, ['--retain-bytes', '-1']),
            ('timeout-zero', good, ['--timeout', '0']),
            ('timeout-inf', good, ['--timeout', 'inf']),
            ('timeout-nan', good, ['--timeout', 'nan']),
        )
        for label, plan, extra_args in refused:
            with self.subTest(case=label):
                out = self.path('refused-' + label)
                result, out, _record = self.cli(plan, out, *extra_args)
                self.assertNotEqual(result.returncode, 0, label)
                self.assertFalse(out.exists(), label)
        out = self.path('refused-v1')
        result, out, _record = self.cli(good, out, version='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(out.exists())
        shapes = (
            ('empty', {'stages': []}, 'must be a non-empty list of stages'),
            ('not-a-list', {'stages': {'pipe': good}}, 'must be a non-empty list of stages'),
            ('unknown-key', {'stages': good, 'extra': 1}, 'has unknown keys'),
            ('nested-pipe', {'stages': [{'pipe': [{'pipe': [good, good]}, good]}]},
             'must be a non-empty argv list of strings'),
            ('pipe-single', {'stages': [{'pipe': [good]}]}, 'at least 2 argv segments', False),
            ('pipe-dict', {'stages': [{'pipe': [good, {'argv': good}]}]},
             'must be a non-empty argv list of strings'),
            ('stage-unknown-key', {'stages': [{'pipe': [good, good], 'name': 'x'}]},
             'must be an argv list of strings or exactly'),
            ('nul-argv', {'stages': [[sys.executable, str(self.repo / 'tools' / 'tool.py'), 'a\x00b']]},
             'NUL byte'),
        )
        for label, value, message, *hint in shapes:
            with self.subTest(case=label):
                self.refused('shape-' + label, json.dumps(value), message, hint=not hint or hint[0])
        self.refused('bare-text', 'exit 7 | cat', 'invalid stages file JSON')


if __name__ == '__main__':
    unittest.main()
