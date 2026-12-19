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
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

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

    def test_stage_rules_cover_launchers_script_entries_stdin_fd_and_interpreter_options(self):
        names = ('bash', 'sh', 'env', 'xargs', 'find', 'timeout', 'awk', 'sed')
        found = {name: shutil.which(name) for name in names}
        self.assertFalse([name for name in found if not found[name]], found)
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
