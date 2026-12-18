"""Plan A v2 trusted-executables step and config-provenance matrix.

Each v2 step is an argv list of strings whose argv[0] exactly matches an absolute path in the
checked repository's committed trusted_executables.json. No command strings, shell templates,
PATH lookup, pipes, redirection, globbing, variable expansion or command substitution are
accepted; steps run via direct exec and per-step stdout/stderr/returncode are recorded by the
runner. Old round1-6 shell/launcher bypass samples are rejected directly by schema or by the
argv[0] whitelist, not by shell recognizers.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts' / 'evidence.py'
CONFIG = 'trusted_executables.json'
class TrustedExecStepsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.git('init', '-q')
        self.git('config', 'user.email', 'fixture@example.invalid')
        self.git('config', 'user.name', 'Fixture')
        (self.repo / 'app.txt').write_text('fixture\n')
        (self.repo / 'untrusted.sh').write_text('#!/bin/bash\nexit 7 | cat\n')
        (self.repo / 'untrusted.sh').chmod(0o755)
        (self.repo / 'noshebang').write_text('exit 7 | cat\n')
        (self.repo / 'noshebang').chmod(0o755)
        (self.repo / 'symlink-unsafe').symlink_to(self.repo / 'untrusted.sh')
        self.trusted_config = {
            'trusted_executables': [sys.executable],
            'templates': {
                'ok': [sys.executable, '-c', 'print("template ok")'],
                'fails': [sys.executable, '-c',
                          'import sys; print("template out"); print("template err", file=sys.stderr); '
                          'sys.exit(7)'],
                'literal': [sys.executable, '-c', 'import sys; print("|".join(sys.argv[1:]))',
                            '$HOME', '{x}', 'a|b;$(x)'],
            },
        }
        self.write_config(self.trusted_config)
        self.git('add', '.')
        self.git('commit', '-qm', 'fixture')
        self.counter = 0

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args]).decode().strip()

    def write_config(self, value):
        path = self.repo / CONFIG
        path.write_text(value if isinstance(value, str) else json.dumps(value))

    def commit_config(self, value):
        path = self.repo / CONFIG
        if path.is_symlink():
            path.unlink()
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        self.git('add', CONFIG)
        self.git('commit', '-q', '--allow-empty', '-m', 'config')

    def commit_config_bytes(self, data):
        path = self.repo / CONFIG
        if path.is_symlink():
            path.unlink()
        path.write_bytes(data)
        self.git('add', CONFIG)
        self.git('commit', '-q', '--allow-empty', '-m', 'config')

    def new_repo(self, label, config=None, include_config=True, ignore_lines=(),
                 exclude_lines=()):
        repo = self.root / ('probe-repo-' + label)
        repo.mkdir()

        def git(*args):
            return subprocess.check_output(['git', '-C', str(repo), *args]).decode().strip()

        for args in (('init', '-q'), ('config', 'user.email', 'fixture@example.invalid'),
                     ('config', 'user.name', 'Fixture')):
            git(*args)
        (repo / 'app.txt').write_text('fixture\n')
        if ignore_lines:
            (repo / '.gitignore').write_text('\n'.join(ignore_lines) + '\n')
        if exclude_lines:
            exclude = repo / '.git' / 'info' / 'exclude'
            exclude.write_text(exclude.read_text() + '\n'.join(exclude_lines) + '\n')
        if config is not None and include_config:
            (repo / CONFIG).write_text(config if isinstance(config, str) else json.dumps(config))
        git('add', '-A')
        git('commit', '-qm', 'fixture')
        if config is not None and not include_config:
            (repo / CONFIG).write_text(config if isinstance(config, str) else json.dumps(config))
        return repo

    def assert_repo_refused(self, label, repo, terms=('trusted_executables', 'direct argv'),
                            expected=None, argv=None):
        out = self.next_out(label)
        result = self.cli('run', '--version', '2', '--repo', repo, '--out', out, '--',
                          *(argv or [sys.executable, '-c', 'print(1)']))
        self.assertNotEqual(result.returncode, 0, label + ' :: ' + result.stdout + result.stderr)
        for term in terms:
            self.assertIn(term, result.stderr, label + ' :: ' + result.stderr)
        if expected is not None:
            self.assertIn(expected, result.stderr, label + ' :: ' + result.stderr)
        self.assertFalse(out.exists(), label)
        return result

    def cli(self, *args, stdin=None):
        env = {**os.environ, 'PERSONAL_CODING_ALLOW_VOLATILE_RECORD': '1'}
        extra = {'input': stdin} if stdin is not None else {'stdin': subprocess.DEVNULL}
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], cwd=self.repo,
                              capture_output=True, text=True, env=env, **extra)

    def next_out(self, label):
        self.counter += 1
        return self.root / ('out-%d-%s' % (self.counter, label))

    def steps_file(self, value, raw=False):
        self.counter += 1
        path = self.root / ('steps-%d.json' % self.counter)
        path.write_text(value if raw or isinstance(value, str) else json.dumps(value))
        return path

    def assert_refused(self, label, argv=None, steps=None, template=None, stdin=None,
                       terms=('trusted_executables', 'direct argv')):
        out = self.next_out(label)
        args = ['run', '--version', '2', '--out', out]
        if steps is not None:
            args += ['--steps', self.steps_file(steps, raw=isinstance(steps, str))]
        elif template is not None:
            args += ['--template', template]
        else:
            args += ['--', *(argv or [])]
        result = self.cli(*args, stdin=stdin)
        self.assertNotEqual(result.returncode, 0, label + ' :: ' + result.stdout + result.stderr)
        for term in terms:
            self.assertIn(term, result.stderr, label + ' :: ' + result.stderr)
        self.assertFalse(out.exists(), label)
        return result

    def assert_allowed(self, label, argv=None, steps=None, template=None, expected=0):
        out = self.next_out(label)
        args = ['run', '--version', '2', '--out', out]
        if steps is not None:
            args += ['--steps', self.steps_file(steps)]
        elif template is not None:
            args += ['--template', template]
        else:
            args += ['--', *(argv or [])]
        result = self.cli(*args)
        self.assertEqual(result.returncode, expected, label + ' :: ' + result.stderr)
        self.assertTrue((out / 'result.json').exists(), label)
        record = json.loads((out / 'result.json').read_text())
        self.assertEqual(record['version'], 2)
        self.assertEqual(record['exit_code'], expected)
        self.assertEqual(record['tree_before'], record['tree_after'])
        return out, record

    def forge(self, label, record, files=()):
        folder = self.root / ('forged-' + label)
        folder.mkdir()
        for name, content in files:
            (folder / name).write_bytes(content if isinstance(content, bytes) else content.encode())
        (folder / 'result.json').write_text(json.dumps(record))
        return folder

    def verify(self, folder, repo=None, head='current'):
        """head='current' passes the current HEAD as head_value, None omits head_value, else the commit."""
        repo = Path(repo) if repo is not None else self.repo
        tree = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD^{tree}']).decode().strip()
        head = (subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD']).decode().strip()
                if head == 'current' else head)
        binding = 'head_value=sys.argv[5], ' if head is not None else ''
        command = [sys.executable, '-c',
                   'import sys; sys.path.insert(0, sys.argv[1]); import evidence; '
                   'evidence.verify_check(sys.argv[2], sys.argv[3], sys.argv[4], ' + binding +
                   'require_trusted=True)',
                   str(SCRIPT.parent), str(folder / 'result.json'), str(repo), tree]
        if head is not None:
            command.append(head)
        return subprocess.run(command, capture_output=True, text=True)

    # Positive cases: trusted argv steps, multi-step lists, fixed templates.
    def test_trusted_argv_single_step_records_stdout_stderr_and_returncode(self):
        out, record = self.assert_allowed(
            'stdout-stderr',
            [sys.executable, '-c', 'import sys; print("out-line"); print("err-line", file=sys.stderr)'])
        step, = record['steps']
        self.assertEqual(step['argv'][0], sys.executable)
        self.assertEqual(step['returncode'], 0)
        self.assertEqual((out / step['stdout']).read_text(), 'out-line\n')
        self.assertEqual((out / step['stderr']).read_text(), 'err-line\n')
        self.assertEqual(step['stdout_sha256'], hashlib.sha256((out / step['stdout']).read_bytes()).hexdigest())
        self.assertEqual(step['stderr_sha256'], hashlib.sha256((out / step['stderr']).read_bytes()).hexdigest())
        self.assertNotEqual(step['stdout'], step['stderr'])

        out, record = self.assert_allowed('exit-three', [sys.executable, '-c', 'import sys; sys.exit(3)'], expected=3)
        step, = record['steps']
        self.assertEqual(step['returncode'], 3)
        self.assertEqual(record['exit_code'], 3)

        out, record = self.assert_allowed(
            'literal-metachars',
            [sys.executable, '-c', 'import sys; print(sys.argv[1])', 'a|b;$(x)* `echo` $HOME'])
        self.assertEqual((out / record['steps'][0]['stdout']).read_text(), 'a|b;$(x)* `echo` $HOME\n')

    def test_multistep_steps_file_runs_independently_and_preserves_failure_codes(self):
        ok = lambda text: [sys.executable, '-c', 'print(%r)' % text]
        out, record = self.assert_allowed('two-ok', steps={'steps': [ok('one'), ok('two')]})
        self.assertEqual(len(record['steps']), 2)
        self.assertEqual([step['index'] for step in record['steps']], [1, 2])
        self.assertEqual((out / record['steps'][0]['stdout']).read_text(), 'one\n')
        self.assertEqual((out / record['steps'][1]['stdout']).read_text(), 'two\n')
        self.assertEqual([step['returncode'] for step in record['steps']], [0, 0])

        out, record = self.assert_allowed(
            'second-fails', steps={'steps': [ok('one'), [sys.executable, '-c', 'import sys; sys.exit(7)']]},
            expected=7)
        self.assertEqual([step['returncode'] for step in record['steps']], [0, 7])
        self.assertEqual(record['exit_code'], 7)

        out, record = self.assert_allowed(
            'first-fails', steps={'steps': [[sys.executable, '-c', 'import sys; sys.exit(7)'], ok('two')]},
            expected=7)
        self.assertEqual([step['returncode'] for step in record['steps']], [7, 0])
        self.assertEqual((out / record['steps'][1]['stdout']).read_text(), 'two\n')

        out, record = self.assert_allowed(
            'two-failures',
            steps={'steps': [[sys.executable, '-c', 'import sys; sys.exit(7)'],
                             [sys.executable, '-c', 'import sys; sys.exit(3)']]},
            expected=7)
        self.assertEqual([step['returncode'] for step in record['steps']], [7, 3])
        self.assertEqual(record['exit_code'], 7)

    def test_fixed_templates_use_trusted_config_without_expansion(self):
        out, record = self.assert_allowed('template-ok', template='ok')
        step, = record['steps']
        self.assertEqual(step['template'], 'ok')
        self.assertEqual(step['argv'], self.trusted_config['templates']['ok'])
        self.assertEqual((out / step['stdout']).read_text(), 'template ok\n')

        out, record = self.assert_allowed('template-fails', template='fails', expected=7)
        step, = record['steps']
        self.assertEqual(step['returncode'], 7)
        self.assertEqual((out / step['stderr']).read_text(), 'template err\n')

        out, record = self.assert_allowed('template-literal', template='literal')
        self.assertEqual((out / record['steps'][0]['stdout']).read_text(),
                         '$HOME|{x}|a|b;$(x)\n')

        self.assert_refused('unknown-template', template='missing')
        out = self.next_out('template-with-extra')
        result = self.cli('run', '--version', '2', '--out', out, '--template', 'ok', 'extra')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(out.exists())
        out = self.next_out('template-and-argv')
        result = self.cli('run', '--version', '2', '--out', out, '--template', 'ok',
                          '--', sys.executable, '-c', 'print(1)')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(out.exists())
        out = self.next_out('template-and-steps')
        result = self.cli('run', '--version', '2', '--out', out, '--template', 'ok',
                          '--steps', self.steps_file({'steps': [[sys.executable, '-c', 'print(1)']]}))
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(out.exists())

        # Templates are fixed argv arrays: untrusted executable, wrong types and malformed sets are rejected.
        bad_templates = (
            {'trusted_executables': [sys.executable], 'templates': {'bad': ['/bin/sh', '-c', 'exit 7']}},
            {'trusted_executables': [sys.executable], 'templates': {'bad': []}},
            {'trusted_executables': [sys.executable], 'templates': {'bad': '/bin/sh -c true'}},
            {'trusted_executables': [sys.executable], 'templates': {'bad': [sys.executable, 7]}},
            {'trusted_executables': [sys.executable], 'templates': []},
            {'trusted_executables': [sys.executable], 'templates': {'': [sys.executable, '-c', 'print(1)']}},
        )
        for index, config in enumerate(bad_templates):
            with self.subTest(bad_template=index):
                self.commit_config(config)
                self.assert_refused('bad-template-%d' % index, template='bad')
        self.commit_config(self.trusted_config)

    # Negative cases: command strings, relative/unlisted paths, shell templates, old bypasses.
    def test_command_strings_relative_unlisted_paths_and_shell_templates_rejected(self):
        cases = (
            ('command-string-single-arg', [sys.executable + ' -c print(1)']),
            ('command-string-shell', ['bash -o pipefail -c "exit 7 | cat"']),
            ('command-string-python', ['python3 -c "print(1)"']),
            ('bare-python', ['python3', '-c', 'print(1)']),
            ('bare-bash', ['bash', '-o', 'pipefail', '-c', 'exit 7 | cat']),
            ('relative-script', ['./untrusted.sh']),
            ('relative-python', ['./python3', '-c', 'print(1)']),
            ('unlisted-absolute', ['/bin/sh', '-c', 'exit 7 | cat']),
            ('unlisted-absolute-bash-template', ['/bin/bash', '-o', 'pipefail', '-c', 'exit 7 | cat']),
            ('unlisted-absolute-bash-c', ['/bin/bash', '-c', 'exit 7 | cat']),
            ('unlisted-repo-script', [str(self.repo / 'untrusted.sh')]),
            ('unlisted-no-shebang', [str(self.repo / 'noshebang')]),
            ('unlisted-symlink', [str(self.repo / 'symlink-unsafe')]),
            ('bare-script-name', ['untrusted.sh']),
            ('busybox-sh', ['busybox', 'sh', '-c', 'exit 7 | cat']),
            ('rbash-c', ['rbash', '-c', 'exit 7 | cat']),
            ('script-c', ['script', '-qec', 'exit 7 | cat', '/dev/null']),
            ('strace-f', ['strace', '-f', 'bash', '-c', 'exit 7 | cat']),
            ('jobs-x', ['jobs', '-x', 'bash', '-c', 'exit 7 | cat']),
            ('non-normalized-absolute', ['/usr/bin/../bin/bash', '-c', 'exit 7 | cat']),
        )
        for label, argv in cases:
            with self.subTest(case=label):
                self.assert_refused(label, argv=argv)

    def test_steps_schema_rejects_command_strings_and_malformed_step_lists(self):
        bad_steps = (
            ('string-step', {'steps': ['python3 -c "print(1)"']}),
            ('shell-string-step', {'steps': ['bash -o pipefail -c "exit 7 | cat"']}),
            ('command-object-step', {'steps': [{'command': '/usr/bin/python3 -c "print(1)"'}]}),
            ('argv-object-step', {'steps': [{'argv': [sys.executable, '-c', 'print(1)']}]}),
            ('empty-steps', {'steps': []}),
            ('missing-steps', {}),
            ('unknown-key', {'steps': [[sys.executable, '-c', 'print(1)']], 'extra': 1}),
            ('empty-argv', {'steps': [[]]}),
            ('non-string-arg', {'steps': [[sys.executable, 7]]}),
            ('steps-not-list', {'steps': 'python3 -c "print(1)"'}),
            ('top-level-list', [[sys.executable, '-c', 'print(1)']]),
            ('malformed-json', '{"steps": ['),
        )
        for label, value in bad_steps:
            with self.subTest(case=label):
                self.assert_refused(label, steps=value, terms=('trusted_executables', 'direct argv'))
        out = self.next_out('missing-steps-file')
        result = self.cli('run', '--version', '2', '--out', out, '--steps', self.root / 'nope.json')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(out.exists())
        out = self.next_out('steps-and-argv')
        result = self.cli('run', '--version', '2', '--out', out,
                          '--steps', self.steps_file({'steps': [[sys.executable, '-c', 'print(1)']]}),
                          '--', sys.executable, '-c', 'print(2)')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(out.exists())

    def test_old_round1_to_6_shell_and_launcher_bypass_samples_rejected_directly(self):
        # Round1-6 bypass samples: all are rejected by the argv[0] whitelist or step schema,
        # without any shell/launcher/shebang/ENOEXEC recognizer in the runner.
        refused = (
            ('env-iS', ['env', '-iS', "bash -c 'exit 7 | cat'"]),
            ('env-iS-attached', ['env', '-iSbash -c "exit 7 | cat"']),
            ('env-split-string', ['env', '--split-string=bash -c "exit 7 | cat"']),
            ('env-unknown-option', ['env', '-Z', 'bash', '-c', 'exit 7 | cat']),
            ('env-dashdash-assignment', ['env', '--', 'FOO=bar', 'bash', '-c', 'exit 7 | cat']),
            ('env-split-assignment', ['env', '-iS', 'FOO=bar bash -c "exit 7 | cat"']),
            ('env-wrapper', ['env', 'bash', '-c', 'set -o pipefail; exit 7 | cat']),
            ('command-p', ['command', '-p', 'bash', '-c', 'exit 7 | cat']),
            ('exec-a', ['exec', '-a', 'worker', 'bash', '-c', 'exit 7 | cat']),
            ('ansi-c-heredoc', ['bash', '-c', "cat <<$'EOF'\nhello\nEOF\nexit 7 | cat\n"]),
            ('ansi-c-escaped-heredoc', ['bash', '-c', "cat <<$'E\\x4fF'\nhello\nEOF\nexit 7 | cat\n"]),
            ('dollar-double-heredoc', ['bash', '-c', 'cat <<$"EOF"\nhello\nEOF\nexit 7 | cat\n']),
            ('escaped-heredoc', ['bash', '-c', 'cat <<\\EOF\nhello\nEOF\nexit 7 | cat\n']),
            ('double-quoted-heredoc', ['bash', '-c', 'cat <<"EOF"\nhello\nEOF\nexit 7 | cat\n']),
            ('unquoted-heredoc-substitution', ['bash', '-c', 'cat <<EOF\n$(exit 7 | cat)\nEOF\n']),
            ('quoted-star-case', ['bash', '-c', "case x in '*') set -o pipefail;; esac; exit 7 | cat"]),
            ('escaped-star-case', ['bash', '-c', "case x in \\*) set -o pipefail;; esac; exit 7 | cat"]),
            ('dynamic-case-subject', ['bash', '-c', "case \"$1\" in '*') set -o pipefail;; esac; exit 7 | cat"]),
            ('nonmatching-case', ['bash', '-c', 'case x in y) set -o pipefail;; esac; exit 7 | cat']),
            ('for-continue', ['bash', '-c', 'for i in a; do continue; set -o pipefail; done; exit 7 | cat']),
            ('for-break', ['bash', '-c', 'for i in a; do break; set -o pipefail; done; exit 7 | cat']),
            ('for-break-n', ['bash', '-c', 'for i in a; do break 2; set -o pipefail; done; exit 7 | cat']),
            ('while-break', ['bash', '-c', 'while true; do break; set -o pipefail; done; exit 7 | cat']),
            ('while-continue', ['bash', '-c', 'while true; do continue; set -o pipefail; done; exit 7 | cat']),
            ('conditional-break', ['bash', '-c', 'for i in a; do [ -f app.txt ] && break; set -o pipefail; done; exit 7 | cat']),
            ('if-continue', ['bash', '-c', 'while true; do if true; then continue; fi; set -o pipefail; done; exit 7 | cat']),
            ('bash-c', ['bash', '-c', 'exit 7 | cat']),
            ('bash-ec', ['bash', '-ec', 'exit 7 | cat']),
            ('bash-lc', ['bash', '-lc', 'exit 7 | cat']),
            ('bash-euo', ['bash', '-euo', 'pipefail', '-c', 'exit 7 | cat']),
            ('bash-c-o-pipefail', ['bash', '-c', '-o', 'pipefail', 'exit 7 | cat']),
            ('bash-c-dashdash', ['bash', '-c', '--', 'exit 7 | cat']),
            ('bash-c-e', ['bash', '-c', '-e', 'exit 7 | cat']),
            ('bash-rcfile', ['bash', '--rcfile', '/dev/null', '-c', 'exit 7 | cat']),
            ('bash-init-file', ['bash', '--init-file', '/dev/null', '-c', 'exit 7 | cat']),
            ('bash-extra-arg', ['bash', '-o', 'pipefail', '-c', 'exit 7 | cat', 'extra']),
            ('bash-missing-body', ['bash', '-o', 'pipefail', '-c']),
            ('bash-o-pipefail-no-c', ['bash', '-o', 'pipefail']),
            ('bash-script', ['bash', 'untrusted.sh']),
            ('bash-safe-script', ['bash', 'app.txt']),
            ('sh-c', ['sh', '-c', 'exit 7 | cat']),
            ('sh-c-dashdash', ['sh', '-c', '--', 'exit 7 | cat']),
            ('dash-c', ['dash', '-c', 'exit 7 | cat']),
            ('bash-stdin', ['bash']),
            ('bash-s-dev-null', ['bash', '-s', '/dev/null']),
            ('bash-dev-stdin', ['bash', '/dev/stdin']),
            ('source-dev-stdin', ['bash', '-c', 'source /dev/stdin']),
            ('nested-bash', ['bash', '-c', 'bash -c "exit 7 | cat"']),
            ('nested-sh', ['bash', '-c', "sh -c 'exit 7 | cat'"]),
            ('nested-pipefail-bash', ['bash', '-c', 'bash -o pipefail -c "exit 7 | cat"']),
            ('nested-herestring', ['bash', '-c', "bash <<< 'set -o pipefail; exit 7 | cat'"]),
            ('nested-heredoc', ['bash', '-c', 'bash <<EOF\nexit 7 | cat\nEOF']),
            ('eval-nested', ['bash', '-c', 'eval "exit 7 | cat"']),
            ('dot-source', ['bash', '-c', '. ./untrusted.sh']),
            ('source-builtin', ['bash', '-c', 'source ./untrusted.sh']),
            ('eval-var-dq', ['bash', '-c', 'x="exit 7 | cat"; eval "$x"']),
            ('eval-var-bare', ['bash', '-c', 'x="exit 7 | cat"; eval $x']),
            ('nested-sh-var', ['bash', '-c', 'x="exit 7 | cat"; sh -c "$x"']),
            ('dollar-paren-substitution', ['bash', '-c', 'echo $(exit 7 | cat)']),
            ('case-in-substitution', ['bash', '-c', 'false $(case x in x) echo ok;; esac) | cat']),
            ('case-body-in-substitution', ['bash', '-c', 'x=$(case x in x) exit 7 | cat;; esac)']),
            ('backtick-substitution', ['bash', '-c', 'echo `exit 7 | cat`']),
            ('process-substitution-script', ['bash', '-c', 'bash <(cat untrusted.sh)']),
            ('process-substitution-pipeline', ['bash', '-c', 'cat <(exit 7 | cat)']),
            ('arithmetic-substitution', ['bash', '-c', 'echo $(( $(exit 7 | cat) ))']),
            ('brace-substitution', ['bash', '-c', 'echo ${x:-$(exit 7 | cat)}']),
            ('arithmetic-substitution-script', ['bash', '-c', 'echo $((1+2)']),
            ('unclosed-parameter', ['bash', '-c', 'echo ${x']),
            ('unclosed-backtick', ['bash', '-c', 'echo `unterminated']),
            ('extglob-option', ['bash', '-O', 'extglob', '-c', 'false @(a|b) | cat']),
            ('extglob-default', ['bash', '-c', 'false @(a|b) | cat']),
            ('eval-process-substitution', ['bash', '-c', 'eval <(cat untrusted.sh)']),
            ('compound-semicolon', ['bash', '-o', 'pipefail', '-c', 'false; true']),
            ('compound-and', ['bash', '-o', 'pipefail', '-c', 'true && false']),
            ('compound-or', ['bash', '-o', 'pipefail', '-c', 'false || true']),
            ('compound-pipeamp', ['bash', '-o', 'pipefail', '-c', 'false |& true']),
            ('compound-background', ['bash', '-o', 'pipefail', '-c', 'false &']),
            ('compound-newline', ['bash', '-o', 'pipefail', '-c', 'false\ntrue']),
            ('compound-subshell', ['bash', '-o', 'pipefail', '-c', '(false | true)']),
            ('compound-brace', ['bash', '-o', 'pipefail', '-c', '{ false | true; }']),
            ('compound-if', ['bash', '-o', 'pipefail', '-c', 'if true; then false | true; fi']),
            ('compound-case', ['bash', '-o', 'pipefail', '-c', 'case x in x) false | true;; esac']),
            ('compound-for', ['bash', '-o', 'pipefail', '-c', 'for i in a; do false | true; done']),
            ('compound-while', ['bash', '-o', 'pipefail', '-c', 'while false; do true; done']),
            ('compound-negation', ['bash', '-o', 'pipefail', '-c', '! false | true']),
            ('compound-assignment', ['bash', '-o', 'pipefail', '-c', 'FOO=bar false | true']),
            ('expansion-dollar', ['bash', '-o', 'pipefail', '-c', 'echo $HOME | cat']),
            ('expansion-brace', ['bash', '-o', 'pipefail', '-c', 'echo ${HOME} | cat']),
            ('expansion-backtick', ['bash', '-o', 'pipefail', '-c', 'echo `echo hi` | cat']),
            ('expansion-dollarparen', ['bash', '-o', 'pipefail', '-c', 'echo $(echo hi) | cat']),
            ('expansion-arith', ['bash', '-o', 'pipefail', '-c', 'echo $((1)) | cat']),
            ('expansion-process', ['bash', '-o', 'pipefail', '-c', 'cat <(echo hi) | cat']),
            ('expansion-glob', ['bash', '-o', 'pipefail', '-c', 'echo *']),
            ('expansion-brace-word', ['bash', '-o', 'pipefail', '-c', 'echo {a,b}']),
            ('expansion-tilde', ['bash', '-o', 'pipefail', '-c', 'echo ~']),
            ('let-quoted-substitution', ['bash', '-o', 'pipefail', '-c', "let 'a[$(exit 7 | cat)]=1'"]),
            ('printf-v-quoted-subscript', ['bash', '-o', 'pipefail', '-c', "printf -v 'a[$(exit 7 | cat)]' y"]),
            ('read-quoted-subscript', ['bash', '-o', 'pipefail', '-c', "read -r 'a[$(exit 7 | cat)]'"]),
            ('quoted-backtick', ['bash', '-o', 'pipefail', '-c', "echo '`exit 7 | cat`' | cat"]),
            ('subshell-set', ['bash', '-c', '(set -o pipefail); exit 7 | cat']),
            ('subshell-pipeline', ['bash', '-c', '(exit 7) | cat']),
            ('subshell-terminate', ['bash', '-c', '(exit 0); exit 7 | cat']),
            ('cond-and-set', ['bash', '-c', 'false && set -o pipefail; exit 7 | cat']),
            ('cond-or-set', ['bash', '-c', 'true || set -o pipefail; exit 7 | cat']),
            ('if-false-set', ['bash', '-c', 'if false; then set -o pipefail; fi; exit 7 | cat']),
            ('redirect-stderr', ['bash', '-c', 'exit 7 | cat 2>&1']),
            ('redirect-devnull', ['bash', '-c', 'exit 7 | cat > /dev/null']),
            ('redirect-front', ['bash', '-c', 'exit 7 > /dev/null | cat']),
            ('redirect-failed-open', ['bash', '-o', 'pipefail', '-c', 'false 2>/dev/null | true']),
            ('redirect-output', ['bash', '-o', 'pipefail', '-c', 'false | true > out.log']),
            ('heredoc-supported-form', ['bash', '-o', 'pipefail', '-c', 'cat <<EOF\nx\nEOF']),
            ('herestring-supported-form', ['bash', '-o', 'pipefail', '-c', 'cat <<< x']),
            ('function-shadow-set', ['bash', '-c', 'set() { :; }; set -o pipefail; exit 7 | cat']),
            ('function-shadow-true', ['bash', '-c', 'true() { return 1; }; if true; then set -o pipefail; fi; exit 7 | cat']),
            ('function-shadow-false', ['bash', '-c', 'false() { return 0; }; if false; then set -o pipefail; fi; exit 7 | cat']),
            ('function-keyword-shadow', ['bash', '-c', 'function set { :; }; set -o pipefail; exit 7 | cat']),
            ('function-in-supported-form', ['bash', '-o', 'pipefail', '-c', 'set() { :; }; false | true']),
            ('pipefail-reset-list', ['bash', '-o', 'pipefail', '-c', 'set +o pipefail; false | true']),
            ('pipefail-reset-simple', ['bash', '-o', 'pipefail', '-c', 'set +o pipefail']),
            ('pipefail-set-body', ['bash', '-o', 'pipefail', '-c', 'set -o pipefail; false | true']),
            ('shopt-body', ['bash', '-o', 'pipefail', '-c', 'shopt -s xpg_echo | cat']),
            ('trap-body', ['bash', '-o', 'pipefail', '-c', "trap 'set +o pipefail' DEBUG | cat"]),
            ('find-exec-bash', ['find', '.', '-exec', 'bash', '-c', 'exit 7 | cat', ';']),
            ('find-exec-sh', ['find', '.', '-exec', 'sh', '-c', 'exit 7 | cat', ';']),
            ('find-exec-script', ['find', '.', '-exec', str(self.repo / 'untrusted.sh'), ';']),
            ('find-execdir-timeout', ['find', '.', '-execdir', 'timeout', '5', 'bash', '-c', 'exit 7 | cat', '+']),
            ('xargs-bash', ['xargs', 'bash', '-c', 'exit 7 | cat']),
            ('xargs-env', ['xargs', 'env', 'bash', '-c', 'exit 7 | cat']),
            ('timeout-bash', ['timeout', '5', 'bash', '-c', 'exit 7 | cat']),
            ('timeout-script', ['timeout', '5', str(self.repo / 'untrusted.sh')]),
            ('nice-bash', ['nice', 'bash', '-c', 'exit 7 | cat']),
            ('nohup-bash', ['nohup', 'bash', '-c', 'exit 7 | cat']),
            ('bash-timeout', ['bash', '-o', 'pipefail', '-c', "timeout 5 bash -c 'exit 7 | cat'"]),
            ('bash-xargs', ['bash', '-o', 'pipefail', '-c', "xargs bash -c 'exit 7 | cat'"]),
            ('bash-find-exec', ['bash', '-o', 'pipefail', '-c', "find . -exec bash -c 'exit 7 | cat' \\;"]),
            ('bash-find-execdir', ['bash', '-o', 'pipefail', '-c', "find . -execdir bash -c 'exit 7 | cat' \\;"]),
            ('assignment-prefix-bash', ['bash', '-o', 'pipefail', '-c', "A+=1 bash -c 'exit 7 | cat'"]),
            ('assignment-prefix-eval', ['bash', '-o', 'pipefail', '-c', "A+=1 eval 'exit 7 | cat'"]),
            ('assignment-prefix-env', ['bash', '-o', 'pipefail', '-c', "A+=1 env bash -c 'exit 7 | cat'"]),
            ('assignment-prefix-set', ['bash', '-o', 'pipefail', '-c', 'A+=1 set +o pipefail']),
            ('assignment-prefix-command', ['bash', '-o', 'pipefail', '-c', "A+=1 command bash -c 'exit 7 | cat'"]),
            ('assignment-pipe-stage', ['bash', '-o', 'pipefail', '-c', 'printf ok | A+=1 false']),
            ('assignment-quoted-name', ['bash', '-o', 'pipefail', '-c', "A'+'=1 bash -c 'exit 7 | cat'"]),
            ('jobs-x-body', ['bash', '-c', 'jobs -x exit 7 | cat']),
            ('legal-set-pipefail', ['bash', '-c', 'set -o pipefail; exit 7 | cat']),
            ('legal-option-cluster', ['bash', '-euo', 'pipefail', '-c', 'exit 7 | cat']),
            ('legal-c-before-o', ['bash', '-c', '-o', 'pipefail', 'exit 7 | cat']),
            ('legal-script-file', ['bash', str(self.repo / 'untrusted.sh')]),
            ('legal-case-branch', ['bash', '-c', 'case x in a|b) echo ok;; esac']),
            ('legal-arithmetic-pipe', ['bash', '-c', 'echo $((1 | 2))']),
            ('legal-heredoc-data', ['bash', '-c', 'cat <<EOF\nfoo | bar\nEOF']),
            ('legal-if-true-set', ['bash', '-c', 'if true; then set -o pipefail; fi; exit 7 | cat']),
            ('legal-brace-set', ['bash', '-c', '{ set -o pipefail; }; exit 7 | cat']),
            ('legal-command-set', ['bash', '-c', 'command set -o pipefail; exit 7 | cat']),
            ('legal-eval-pipefail', ['bash', '-c', 'eval "set -o pipefail; exit 7 | cat"']),
            ('legal-dot-source', ['bash', '-c', '. ./untrusted.sh']),
            ('legal-quoted-dollar', ['bash', '-o', 'pipefail', '-c', "printf '%s\\n' 'cost $5'"]),
            ('direct-shebang-script', [str(self.repo / 'untrusted.sh')]),
            ('direct-no-shebang-text', [str(self.repo / 'noshebang')]),
        )
        for label, argv in refused:
            with self.subTest(case=label):
                self.assert_refused(label, argv=argv)
        # Old env -S shebang script fixtures are rejected as unlisted argv paths; no shebang parser exists.
        scripts = {
            'env-S-attached': '#!/usr/bin/env -Sbash\nexit 7 | cat\n',
            'env-S-space': '#!/usr/bin/env -S bash\nexit 7 | cat\n',
            'env-split-eq': '#!/usr/bin/env --split-string=bash\nexit 7 | cat\n',
            'env-iS': '#!/usr/bin/env -iS bash\nexit 7 | cat\n',
            'env-S-command': "#!/usr/bin/env -Sbash -c 'printf ok'\n",
            'bin-sh': '#!/bin/sh\nexit 7 | cat\n',
            'env-S-assignment': '#!/usr/bin/env -S "FOO=1 bash -c \'exit 7 | cat\'"\n',
            'malformed-shebang': '#!\nexit 7 | cat\n',
            'env-S-no-arg': '#!/usr/bin/env -S\n',
        }
        for name, content in scripts.items():
            path = self.repo / name
            path.write_text(content)
            path.chmod(0o755)
            with self.subTest(case='env-shebang-' + name):
                self.assert_refused('direct-' + name, argv=[str(path)])
        # Launcher-looking argument text remains plain data when argv[0] is a trusted executable.
        self.assert_allowed(
            'launcher-text-as-data',
            [sys.executable, '-c', 'import sys; print(" ".join(sys.argv[1:]))',
             'find', '-exec', 'timeout', 'bash', '-c', 'exit 7 | cat'],
            expected=0)

    def test_trusted_config_missing_and_malformed_fail_closed(self):
        path = self.repo / CONFIG
        bad_configs = (
            ('empty-file', ''),
            ('malformed-json', '{"trusted_executables": ['),
            ('not-object', '[]'),
            ('duplicate-json-key',
             '{"trusted_executables": ["/bin/sh"], "trusted_executables": [%s]}' % json.dumps(sys.executable)),
        )
        for label, raw in bad_configs:
            with self.subTest(case=label):
                self.commit_config(raw)
                self.assert_refused(label, argv=[sys.executable, '-c', 'print(1)'])
                with self.subTest(case=label + '-verify'):
                    out = self.root / ('config-valid-' + label)
                    self.commit_config(self.trusted_config)
                    ok = self.cli('run', '--version', '2', '--out', out, '--', sys.executable, '-c', 'print(1)')
                    self.assertEqual(ok.returncode, 0, ok.stderr)
                    self.commit_config(raw)
                    checked = self.verify(out)
                    self.assertNotEqual(checked.returncode, 0)
                    self.assertIn('trusted_executables', checked.stderr)
        self.commit_config(self.trusted_config)
        out = self.root / 'config-valid-missing'
        self.assertEqual(self.cli('run', '--version', '2', '--out', out, '--',
                                  sys.executable, '-c', 'print(1)').returncode, 0)
        path.unlink()
        with self.subTest(case='missing-config'):
            self.assert_refused('missing-config', argv=[sys.executable, '-c', 'print(1)'])
            checked = self.verify(out)
            self.assertNotEqual(checked.returncode, 0)
            self.assertIn('trusted_executables', checked.stderr)
            # v1 run never reads the trusted config and keeps working without it.
            v1 = self.cli('run', '--out', self.root / 'v1-no-config', '--', 'bash', '-c', 'exit 7 | cat')
            self.assertEqual(v1.returncode, 0, v1.stderr)
        self.commit_config(self.trusted_config)
        # An explicitly empty templates object is valid.
        self.commit_config({'trusted_executables': [sys.executable], 'templates': {}})
        out, record = self.assert_allowed('empty-templates', argv=[sys.executable, '-c', 'print("ok")'])
        self.assertEqual(len(record['steps']), 1)

    def test_trusted_config_schema_rejects_bad_entries_and_keys(self):
        bad_configs = (
            ('missing-key', '{}'),
            ('empty-list', json.dumps({'trusted_executables': []})),
            ('not-list', json.dumps({'trusted_executables': sys.executable})),
            ('non-string-entry', json.dumps({'trusted_executables': [sys.executable, 7]})),
            ('empty-string-entry', json.dumps({'trusted_executables': ['']})),
            ('relative-entry', json.dumps({'trusted_executables': ['python3']})),
            ('dot-relative-entry', json.dumps({'trusted_executables': ['./python3']})),
            ('dotdot-entry', json.dumps({'trusted_executables': ['/usr/bin/../bin/python3']})),
            ('double-slash-entry', json.dumps({'trusted_executables': ['//usr/bin/python3']})),
            ('trailing-slash-entry', json.dumps({'trusted_executables': ['/usr/bin/']})),
            ('duplicate-entry', json.dumps({'trusted_executables': [sys.executable, sys.executable]})),
            ('unknown-key', json.dumps({'trusted_executables': [sys.executable], 'extra': 1})),
        )
        for label, raw in bad_configs:
            with self.subTest(case=label):
                self.commit_config(raw)
                self.assert_refused(label, argv=[sys.executable, '-c', 'print(1)'])
        self.commit_config(self.trusted_config)

    def test_run_source_exclusivity_and_output_location_are_fail_closed(self):
        out = self.next_out('v2-no-source')
        result = self.cli('run', '--version', '2', '--out', out)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('direct argv', result.stderr)
        self.assertFalse(out.exists())
        inside = self.repo / 'inside-out'
        result = self.cli('run', '--version', '2', '--out', inside, '--',
                          sys.executable, '-c', 'print(1)')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('outside the repository', result.stderr)
        self.assertFalse(inside.exists())

    def test_verify_check_validates_v2_steps_schema_trusted_config_and_hashes(self):
        out, record = self.assert_allowed('valid-result', [sys.executable, '-c', 'print("ok")'])
        checked = self.verify(out)
        self.assertEqual(checked.returncode, 0, checked.stderr)

        step = record['steps'][0]
        stdout_bytes = (out / step['stdout']).read_bytes()
        stderr_bytes = (out / step['stderr']).read_bytes()
        base_files = ((step['stdout'], stdout_bytes), (step['stderr'], stderr_bytes))

        def clone(**changes):
            data = json.loads(json.dumps(record))
            data.update(changes)
            return data

        def clone_step(**changes):
            data = json.loads(json.dumps(record))
            data['steps'][0].update(changes)
            return data

        malformed = (
            ('missing-version', clone(version=None), 'version'),
            ('wrong-version', clone(version=1), 'version'),
            ('missing-steps', clone(steps=None), 'steps'),
            ('empty-steps', clone(steps=[]), 'steps'),
            ('steps-string', clone(steps='python3 -c "print(1)"'), 'steps'),
            ('step-string', clone(steps=['python3 -c "print(1)"']), 'command string'),
            ('step-command-field', clone(steps=[{'command': sys.executable + ' -c print(1)'}]), 'command'),
            ('step-empty-argv', clone_step(argv=[]), 'argv'),
            ('step-string-argv', clone_step(argv=' '.join(step['argv'])), 'argv'),
            ('step-non-string-arg', clone_step(argv=[sys.executable, 7]), 'argv'),
            ('step-bare-exec', clone_step(argv=['python3', '-c', 'print(1)']), 'trusted_executables'),
            ('step-relative-exec', clone_step(argv=['./untrusted.sh']), 'trusted_executables'),
            ('step-unlisted-exec', clone_step(argv=['/bin/bash', '-c', 'exit 7 | cat']), 'trusted_executables'),
            ('step-shell-template', clone_step(argv=['bash', '-o', 'pipefail', '-c', 'exit 7 | cat']), 'trusted_executables'),
            ('step-unknown-field', clone_step(extra=1), 'unsupported'),
            ('step-nonzero', clone_step(returncode=7), 'Failed verification step'),
            ('step-stdout-missing', clone_step(stdout='missing.log'), 'stdout'),
            ('step-stderr-missing', clone_step(stderr='missing.log'), 'stderr'),
            ('step-stdout-traversal', clone_step(stdout='../result.json'), 'stdout'),
            ('step-stdout-hash', clone_step(stdout_sha256='0' * 64), 'stdout'),
            ('step-stderr-hash', clone_step(stderr_sha256='0' * 64), 'stderr'),
            ('result-exit-nonzero', clone(exit_code=3), 'Failed'),
            ('unknown-top-field', clone(extra=1), 'unsupported'),
        )
        for label, data, term in malformed:
            with self.subTest(case=label):
                if data.get('version') is None:
                    data.pop('version', None)
                if data.get('steps') is None:
                    data.pop('steps', None)
                folder = self.forge(label, data, base_files)
                result = self.verify(folder)
                self.assertNotEqual(result.returncode, 0, label)
                self.assertIn(term, result.stderr, label + ' :: ' + result.stderr)

        extra_malformed = []
        for label, mutate, term in (
            ('missing-repo-root', lambda d: d.pop('repo_root'), 'repo_root'),
            ('missing-trusted-config', lambda d: d.pop('trusted_config'), 'trusted_config'),
            ('wrong-repo-root', lambda d: d.update(repo_root='/tmp/other-repo'), 'repository root'),
            ('wrong-cwd', lambda d: d.update(cwd='/tmp/other-repo'), 'cwd'),
            ('wrong-config-blob', lambda d: d['trusted_config'].update(blob='0' * 40), 'trusted_config'),
            ('wrong-config-sha', lambda d: d['trusted_config'].update(sha256='0' * 64), 'trusted_config'),
            ('extra-config-key', lambda d: d['trusted_config'].update(extra='x'), 'trusted_config'),
        ):
            data = clone()
            mutate(data)
            extra_malformed.append((label, data, term))
        for label, data, term in extra_malformed:
            with self.subTest(case=label):
                folder = self.forge(label, data, base_files)
                result = self.verify(folder)
                self.assertNotEqual(result.returncode, 0, label)
                self.assertIn(term, result.stderr, label + ' :: ' + result.stderr)

        forged = clone()
        forged['steps'][0]['stdout'] = 'step-1.stdout.log'
        forged['steps'][0]['stderr'] = 'step-1.stderr.log'
        folder = self.forge('manual-valid', forged, base_files)
        self.assertEqual(self.verify(folder).returncode, 0)

    def test_subprogram_internal_shell_behavior_is_outside_gate_and_exit_code_is_recorded(self):
        # The runner only checks argv[0] and executes directly; anything the trusted subprogram
        # does internally (including spawning shells or swallowing a pipeline) is its own behavior.
        internal_zero = (
            'import subprocess, sys\n'
            'status = subprocess.run("exit 7 | cat", shell=True).returncode\n'
            'print("internal", status)\n'
            'sys.exit(status)\n')
        out, record = self.assert_allowed('subprogram-internal-zero',
                                          [sys.executable, '-c', internal_zero], expected=0)
        self.assertEqual(record['steps'][0]['returncode'], 0)
        self.assertIn('internal 0', (out / record['steps'][0]['stdout']).read_text())
        internal_fail = (
            'import subprocess, sys\n'
            'status = subprocess.run("set -o pipefail; exit 7 | cat", shell=True, executable="/bin/bash").returncode\n'
            'sys.exit(status)\n')
        out, record = self.assert_allowed('subprogram-internal-fail',
                                          [sys.executable, '-c', internal_fail], expected=7)
        self.assertEqual(record['steps'][0]['returncode'], 7)
        # Shell-looking text in an argument of a trusted executable is plain data, not runner shell use.
        out, record = self.assert_allowed(
            'trusted-exec-shell-looking-arg',
            [sys.executable, '-c', 'import sys; print(sys.argv[1])', "bash -o pipefail -c 'exit 7 | cat'"])
        self.assertEqual((out / record['steps'][0]['stdout']).read_text(),
                         "bash -o pipefail -c 'exit 7 | cat'\n")

    def test_v1_run_behavior_stays_unchanged_for_default_and_explicit_version_one(self):
        for label, extra in (('default', []), ('version-one', ['--version', '1'])):
            with self.subTest(case=label):
                out = self.next_out('v1-' + label)
                result = self.cli('run', *extra, '--out', out, '--', 'bash', '-c', 'exit 7 | cat')
                self.assertEqual(result.returncode, 0, result.stderr)
                record = json.loads((out / 'result.json').read_text())
                self.assertEqual(record['exit_code'], 0)
                self.assertEqual(record['argv'], ['bash', '-c', 'exit 7 | cat'])
                self.assertNotIn('steps', record)
                self.assertNotIn('version', record)
                self.assertTrue((out / 'output.log').exists())
                self.assertEqual(record['output_sha256'],
                                 hashlib.sha256((out / 'output.log').read_bytes()).hexdigest())
        # --steps and --template are v2-only; v1 rejects them without executing anything.
        out = self.next_out('v1-steps')
        result = self.cli('run', '--version', '1', '--out', out, '--steps',
                          self.steps_file({'steps': [[sys.executable, '-c', 'print(1)']]}))
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(out.exists())
        out = self.next_out('v1-template')
        result = self.cli('run', '--out', out, '--template', 'ok')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(out.exists())

    def test_old_recognizer_guidance_is_absent_from_observable_cli_errors(self):
        # Observable behavior: legacy shell/launcher shapes are rejected by the trusted
        # config/argv schema with current guidance, not by the removed shell recognizers.
        old_phrases = ('pipefail guard rejected', 'shell pipeline', 'shell script',
                       'direct invocation of shell script', 'env -S')
        for label, argv in (
            ('shell-template', ['bash', '-o', 'pipefail', '-c', 'exit 7 | cat']),
            ('direct-script', [str(self.repo / 'untrusted.sh')]),
            ('find-exec', ['find', '.', '-exec', 'bash', '-c', 'exit 7 | cat', ';']),
            ('env-split', ['env', '-iS', "bash -c 'exit 7 | cat'"]),
        ):
            with self.subTest(case=label):
                result = self.assert_refused(label, argv=argv)
                for phrase in old_phrases:
                    self.assertNotIn(phrase, result.stderr, label + ' :: ' + result.stderr)

    def test_config_rejects_subdirectory_repo_non_root_and_missing_repository(self):
        good = {'trusted_executables': [sys.executable]}
        # A subdirectory with its own config must not be read as the checked root.
        repo = self.new_repo('subdir-own')
        sub = repo / 'sub'
        sub.mkdir()
        (sub / CONFIG).write_text(json.dumps(good))
        subprocess.check_call(['git', '-C', str(repo), 'add', '-A'])
        subprocess.check_call(['git', '-C', str(repo), 'commit', '-qm', 'sub config'])
        result = self.assert_repo_refused('subdir-own-config', sub, expected='repository top-level')
        self.assertIn(str(repo.resolve()), result.stderr)
        # Root has a valid committed config, but --repo points to a subdirectory.
        repo2 = self.new_repo('subdir-root', config=good, include_config=True)
        (repo2 / 'sub').mkdir()
        self.assert_repo_refused('subdir-repo', repo2 / 'sub', expected='repository top-level')
        # Non-repository paths are rejected with trusted-config guidance.
        plain = self.root / 'plain-dir'
        plain.mkdir()
        self.assert_repo_refused('not-a-repo', plain, expected='not a readable Git work tree')

    def test_config_must_be_repo_root_committed_regular_file(self):
        good = {'trusted_executables': [sys.executable]}
        # Untracked config in a repository that otherwise has HEAD.
        repo = self.new_repo('untracked', config=good, include_config=False)
        self.assert_repo_refused('untracked', repo, expected='untracked or not committed at HEAD')
        # Staged-only config is not committed at HEAD.
        repo = self.new_repo('staged', include_config=False)
        (repo / CONFIG).write_text(json.dumps(good))
        subprocess.check_call(['git', '-C', str(repo), 'add', CONFIG])
        self.assert_repo_refused('staged-only', repo, expected='staged but not committed at HEAD')
        # Ignored via .gitignore and .git/info/exclude.
        repo = self.new_repo('ignored-gitignore', config=good, include_config=False,
                             ignore_lines=(CONFIG,))
        self.assert_repo_refused('ignored-gitignore', repo, expected='ignored by .gitignore or .git/info/exclude')
        repo = self.new_repo('ignored-exclude', config=good, include_config=False,
                             exclude_lines=(CONFIG,))
        self.assert_repo_refused('ignored-exclude', repo, expected='ignored by .gitignore or .git/info/exclude')
        # A force-added tracked file matching ignore rules is still rejected as ignored.
        repo = self.new_repo('ignored-tracked', ignore_lines=(CONFIG,))
        (repo / CONFIG).write_text(json.dumps(good))
        subprocess.check_call(['git', '-C', str(repo), 'add', '-f', CONFIG])
        subprocess.check_call(['git', '-C', str(repo), 'commit', '-qm', 'force add'])
        self.assert_repo_refused('ignored-tracked', repo, expected='ignored by .gitignore or .git/info/exclude')
        # Missing config.
        repo = self.new_repo('missing')
        self.assert_repo_refused('missing', repo, expected='missing at repository root')
        # Directory in place of the config file.
        repo = self.new_repo('directory-config')
        (repo / CONFIG).mkdir()
        self.assert_repo_refused('directory-config', repo, expected='not a regular file')
        # Uncommitted and staged modifications differing from the committed HEAD blob.
        committed = {'trusted_executables': ['/bin/true']}
        repo = self.new_repo('modified', config=committed)
        (repo / CONFIG).write_text(json.dumps(good))
        self.assert_repo_refused('modified-worktree', repo,
                                 expected='differs from the committed HEAD blob')
        subprocess.check_call(['git', '-C', str(repo), 'add', CONFIG])
        self.assert_repo_refused('modified-staged', repo,
                                 expected='differs from the committed HEAD blob')

    def test_config_symlinks_rejected_for_file_directory_outside_and_clean_tree(self):
        good = {'trusted_executables': [sys.executable]}
        outside = self.root / 'outside-config.json'
        outside.write_text(json.dumps(good))
        repo = self.new_repo('symlink-outside')
        (repo / CONFIG).symlink_to(outside)
        self.assert_repo_refused('symlink-outside', repo, expected='symbolic link')
        # Symlink to a regular file inside the repository.
        repo = self.new_repo('symlink-inside')
        (repo / 'real-config.json').write_text(json.dumps(good))
        subprocess.check_call(['git', '-C', str(repo), 'add', 'real-config.json'])
        subprocess.check_call(['git', '-C', str(repo), 'commit', '-qm', 'real config'])
        (repo / CONFIG).symlink_to(repo / 'real-config.json')
        self.assert_repo_refused('symlink-inside', repo, expected='symbolic link')
        # Symlink to a directory.
        repo = self.new_repo('symlink-dir')
        target_dir = repo / 'config-dir'
        target_dir.mkdir()
        (target_dir / 'inner.json').write_text(json.dumps(good))
        (repo / CONFIG).symlink_to(target_dir, target_is_directory=True)
        self.assert_repo_refused('symlink-dir', repo, expected='symbolic link')
        # Committed symlink on a clean tree.
        repo = self.new_repo('symlink-committed')
        (repo / CONFIG).symlink_to(outside)
        subprocess.check_call(['git', '-C', str(repo), 'add', CONFIG])
        subprocess.check_call(['git', '-C', str(repo), 'commit', '-qm', 'symlink config'])
        status = subprocess.check_output(['git', '-C', str(repo), 'status', '--porcelain']).decode()
        self.assertEqual(status, '')
        self.assert_repo_refused('symlink-committed-clean', repo, expected='symbolic link')

    def test_result_binds_repo_root_and_head_config_blob_and_content_sha256(self):
        out, record = self.assert_allowed('binding-positive', [sys.executable, '-c', 'print("ok")'])
        root = str(self.repo.resolve())
        blob = self.git('rev-parse', 'HEAD:' + CONFIG)
        content_sha = hashlib.sha256((self.repo / CONFIG).read_bytes()).hexdigest()
        self.assertEqual(record['repo_root'], root)
        self.assertEqual(record['cwd'], root)
        self.assertEqual(record['trusted_config'],
                         {'path': CONFIG, 'blob': blob, 'sha256': content_sha})
        self.assertEqual(self.verify(out).returncode, 0)
        # A clean tree with a changed committed config no longer matches the old result.
        self.commit_config({'trusted_executables': [sys.executable, '/bin/true']})
        changed = self.verify(out)
        self.assertNotEqual(changed.returncode, 0)
        self.assertIn('trusted_config', changed.stderr)
        self.assertIn('configuration changed', changed.stderr)
        # Working-tree modifications are rejected even when the result is recomputed.
        self.write_config(self.trusted_config)
        self.assert_refused('modified-after-commit', argv=[sys.executable, '-c', 'print(1)'])
        self.commit_config(self.trusted_config)

    def test_verify_check_rejects_unreviewed_config_on_clean_tree(self):
        good = {'trusted_executables': [sys.executable]}
        # Ignored config leaves git status clean but must still fail closed.
        repo = self.new_repo('clean-ignored', config=good, include_config=False,
                             ignore_lines=(CONFIG,))
        self.assertEqual(subprocess.check_output(
            ['git', '-C', str(repo), 'status', '--porcelain']).decode(), '')
        head = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD']).decode().strip()
        tree = subprocess.check_output(
            ['git', '-C', str(repo), 'rev-parse', 'HEAD^{tree}']).decode().strip()
        empty_sha = hashlib.sha256(b'').hexdigest()
        forged = {
            'version': 2, 'cwd': str(repo.resolve()), 'head': head,
            'repo_root': str(repo.resolve()),
            'trusted_config': {'path': CONFIG, 'blob': '0' * 40, 'sha256': '0' * 64},
            'tree_before': tree, 'tree_after': tree, 'exit_code': 0,
            'started_at': 0, 'duration_seconds': 0,
            'steps': [{'index': 1, 'argv': [sys.executable, '-c', 'print(1)'], 'returncode': 0,
                       'stdout': 'step-1.stdout.log', 'stderr': 'step-1.stderr.log',
                       'stdout_sha256': empty_sha, 'stderr_sha256': empty_sha}]}
        folder = self.root / 'forged-clean-ignored'
        folder.mkdir()
        (folder / 'step-1.stdout.log').write_bytes(b'')
        (folder / 'step-1.stderr.log').write_bytes(b'')
        (folder / 'result.json').write_text(json.dumps(forged))
        checked = self.verify(folder, repo=repo)
        self.assertNotEqual(checked.returncode, 0)
        self.assertIn('ignored by .gitignore or .git/info/exclude', checked.stderr)
        # A committed symlink config on a clean tree is rejected by verify_check too.
        repo_symlink = self.new_repo('clean-symlink')
        outside = self.root / 'clean-outside-config.json'
        outside.write_text(json.dumps(good))
        (repo_symlink / CONFIG).symlink_to(outside)
        subprocess.check_call(['git', '-C', str(repo_symlink), 'add', CONFIG])
        subprocess.check_call(['git', '-C', str(repo_symlink), 'commit', '-qm', 'symlink config'])
        self.assertEqual(subprocess.check_output(
            ['git', '-C', str(repo_symlink), 'status', '--porcelain']).decode(), '')
        symlink_head = subprocess.check_output(
            ['git', '-C', str(repo_symlink), 'rev-parse', 'HEAD']).decode().strip()
        symlink_tree = subprocess.check_output(
            ['git', '-C', str(repo_symlink), 'rev-parse', 'HEAD^{tree}']).decode().strip()
        symlink_forged = dict(forged)
        symlink_forged.update({
            'cwd': str(repo_symlink.resolve()), 'repo_root': str(repo_symlink.resolve()),
            'head': symlink_head, 'tree_before': symlink_tree, 'tree_after': symlink_tree})
        folder = self.root / 'forged-clean-symlink'
        folder.mkdir()
        (folder / 'step-1.stdout.log').write_bytes(b'')
        (folder / 'step-1.stderr.log').write_bytes(b'')
        (folder / 'result.json').write_text(json.dumps(symlink_forged))
        checked = self.verify(folder, repo=repo_symlink)
        self.assertNotEqual(checked.returncode, 0)
        self.assertIn('symbolic link', checked.stderr)

        # Same forged bindings cannot whitelist config that was modified in the worktree.
        repo2 = self.new_repo('clean-modified', config=good)
        out = self.root / 'clean-modified-result'
        result = self.cli('run', '--version', '2', '--repo', repo2, '--out', out, '--',
                          sys.executable, '-c', 'print(1)')
        self.assertEqual(result.returncode, 0, result.stderr)
        (repo2 / CONFIG).write_text(json.dumps({'trusted_executables': [sys.executable, '/bin/true']}))
        checked = self.verify(out, repo=repo2)
        self.assertNotEqual(checked.returncode, 0)
        self.assertIn('differs from the committed HEAD blob', checked.stderr)

    # pcfw #13 SPEC-2: a trusted verification that names no expected commit is bound to the current
    # HEAD, so a result recorded before a later empty commit (same tree) is stale, not accepted.
    def test_verify_check_without_head_value_binds_trusted_result_to_current_head(self):
        out, record = self.assert_allowed('head-binding', [sys.executable, '-c', 'print("ok")'])
        recorded_head = self.git('rev-parse', 'HEAD')
        self.assertEqual(record['head'], recorded_head)
        # Omitted head_value is accepted while the result was recorded on the current HEAD.
        self.assertEqual(self.verify(out, head=None).returncode, 0)
        # An empty commit leaves the tree unchanged: only the commit binding can see the staleness.
        self.git('commit', '-q', '--allow-empty', '-m', 'empty commit')
        self.assertEqual(self.git('rev-parse', 'HEAD^{tree}'), self.git('rev-parse', recorded_head + '^{tree}'))
        stale = self.verify(out, head=None)
        self.assertNotEqual(stale.returncode, 0)
        self.assertIn('Stale verification check commit', stale.stderr)
        # Explicit head_value keeps its meaning: the recorded commit is accepted for a caller that
        # names it, and any other expected commit is refused.
        self.assertEqual(self.verify(out, head=recorded_head).returncode, 0)
        mismatch = self.verify(out, head=self.git('rev-parse', 'HEAD'))
        self.assertNotEqual(mismatch.returncode, 0)
        self.assertIn('Stale verification check commit', mismatch.stderr)
        # A result re-run on the new HEAD is accepted, with and without an explicit head_value.
        fresh, _ = self.assert_allowed('head-binding-fresh', [sys.executable, '-c', 'print("ok")'])
        self.assertEqual(self.verify(fresh, head=None).returncode, 0)
        self.assertEqual(self.verify(fresh).returncode, 0)

    def test_v1_verification_without_head_value_stays_unchanged_across_later_commits(self):
        out = self.next_out('v1-later-commit')
        result = self.cli('run', '--out', out, '--', sys.executable, '-c', 'print("v1")')
        self.assertEqual(result.returncode, 0, result.stderr)
        recorded_head = self.git('rev-parse', 'HEAD')

        def verify_v1(head_value):
            tree = self.git('rev-parse', 'HEAD^{tree}')
            binding = 'head_value=%r, ' % head_value if head_value is not None else ''
            return subprocess.run(
                [sys.executable, '-c',
                 'import sys; sys.path.insert(0, sys.argv[1]); import evidence; '
                 'evidence.verify_check(sys.argv[2], sys.argv[3], sys.argv[4], ' + binding + ')',
                 str(SCRIPT.parent), str(out / 'result.json'), str(self.repo), tree],
                capture_output=True, text=True)

        self.assertEqual(verify_v1(None).returncode, 0)
        self.git('commit', '-q', '--allow-empty', '-m', 'empty commit')
        # v1 never compares commits unless the caller names one; the current HEAD binding is v2 only.
        self.assertEqual(verify_v1(None).returncode, 0)
        self.assertEqual(verify_v1(recorded_head).returncode, 0)
        refused = verify_v1(self.git('rev-parse', 'HEAD'))
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('Stale verification check commit', refused.stderr)

    # pcfw #13 SPEC-3: the index is what the next commit would contain, so a staged-only change to the
    # committed config is rejected even though the working file still equals the HEAD blob.
    def test_config_rejects_staged_only_modification_and_deletion_of_committed_config(self):
        good = {'trusted_executables': [sys.executable]}
        repo = self.new_repo('staged-only', config=good)

        def git(*args):
            return subprocess.check_output(['git', '-C', str(repo), *args]).decode().strip()

        head_blob = git('rev-parse', 'HEAD:' + CONFIG)
        clean = self.next_out('staged-only-clean')
        result = self.cli('run', '--version', '2', '--repo', repo, '--out', clean, '--',
                          sys.executable, '-c', 'print(1)')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.verify(clean, repo=repo).returncode, 0)

        # Staged-only modification: new content in the index, the working file restored to the HEAD blob.
        (repo / CONFIG).write_text(json.dumps({'trusted_executables': [sys.executable, '/bin/true']}))
        git('add', CONFIG)
        with (repo / CONFIG).open('wb') as working:
            subprocess.check_call(['git', '-C', str(repo), 'show', 'HEAD:' + CONFIG], stdout=working)
        self.assertEqual(git('status', '--porcelain'), 'MM ' + CONFIG)
        self.assertNotEqual(git('rev-parse', ':' + CONFIG), head_blob)
        self.assertEqual(git('diff', 'HEAD', '--', CONFIG), '')
        self.assert_repo_refused('staged-only-modified', repo, expected='staged')
        staged = self.verify(clean, repo=repo)
        self.assertNotEqual(staged.returncode, 0)
        self.assertIn('staged', staged.stderr)
        self.assertIn('direct argv', staged.stderr)
        # The same staged content as an ordinary staged+working modification keeps its own message.
        with (repo / CONFIG).open('wb') as working:
            subprocess.check_call(['git', '-C', str(repo), 'show', ':' + CONFIG], stdout=working)
        self.assert_repo_refused('staged-and-modified', repo, expected='differs from the committed HEAD blob')
        # Restoring the index entry to HEAD makes the committed config usable again.
        git('reset', '-q', 'HEAD', '--', CONFIG)
        with (repo / CONFIG).open('wb') as working:
            subprocess.check_call(['git', '-C', str(repo), 'show', 'HEAD:' + CONFIG], stdout=working)
        self.assertEqual(git('status', '--porcelain'), '')
        self.assertEqual(self.verify(clean, repo=repo).returncode, 0)

        # Staged-only deletion: removed from the index, the working file still equals the HEAD blob.
        git('rm', '-q', '--cached', CONFIG)
        self.assertEqual(git('status', '--porcelain'), 'D  ' + CONFIG + '\n?? ' + CONFIG)
        self.assert_repo_refused('staged-only-deleted', repo, expected='staged')
        deleted = self.verify(clean, repo=repo)
        self.assertNotEqual(deleted.returncode, 0)
        self.assertIn('staged', deleted.stderr)
        git('reset', '-q', 'HEAD', '--', CONFIG)
        self.assertEqual(git('status', '--porcelain'), '')

        # A staged mode change of the committed config is a staged modification too.
        git('update-index', '--chmod=+x', CONFIG)
        self.assertEqual(git('ls-files', '--stage', '--', CONFIG).split()[0], '100755')
        self.assert_repo_refused('staged-mode-change', repo, expected='staged')
        git('reset', '-q', 'HEAD', '--', CONFIG)

        # An unmerged config entry (conflict stages in the index) is not a committed clean binding.
        # The leading zero-mode line drops the stage-0 entry first: an index holding stage 0 next to
        # the conflict stages is not a conflict state git reset can restore from.
        subprocess.run(['git', '-C', str(repo), 'update-index', '--index-info'], check=True, text=True,
                       input='0 %040d\t%s\n' % (0, CONFIG) +
                             ''.join('100644 %s %d\t%s\n' % (head_blob, stage, CONFIG) for stage in (1, 2, 3)))
        self.assertEqual(git('status', '--porcelain'), 'UU ' + CONFIG)
        self.assert_repo_refused('unmerged-config', repo, expected='staged')
        git('reset', '-q', 'HEAD', '--', CONFIG)
        self.assertEqual(git('status', '--porcelain'), '')
        self.assertEqual(self.verify(clean, repo=repo).returncode, 0)

    def test_invalid_encoding_nul_and_failure_cleanup_leave_no_partial_output(self):
        good = {'trusted_executables': [sys.executable]}
        repo = self.new_repo('nonutf8')
        (repo / CONFIG).write_bytes(
            json.dumps(good).encode() + b'\xff')
        subprocess.check_call(['git', '-C', str(repo), 'add', CONFIG])
        subprocess.check_call(['git', '-C', str(repo), 'commit', '-qm', 'bad bytes'])
        self.assert_repo_refused('nonutf8-config', repo, terms=('trusted_executables', 'direct argv'),
                                 expected='UTF-8')
        repo = self.new_repo('nul-config')
        (repo / CONFIG).write_bytes(json.dumps(good).encode() + b'\x00')
        subprocess.check_call(['git', '-C', str(repo), 'add', CONFIG])
        subprocess.check_call(['git', '-C', str(repo), 'commit', '-qm', 'nul bytes'])
        self.assert_repo_refused('nul-config', repo, expected='NUL')
        repo = self.new_repo('template-nul')
        (repo / CONFIG).write_text(json.dumps({
            'trusted_executables': [sys.executable],
            'templates': {'bad': [sys.executable, '-c', 'print(1)\u0000']}}))
        subprocess.check_call(['git', '-C', str(repo), 'add', CONFIG])
        subprocess.check_call(['git', '-C', str(repo), 'commit', '-qm', 'nul template'])
        out = self.next_out('template-nul')
        result = self.cli('run', '--version', '2', '--repo', repo, '--out', out, '--template', 'bad')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('NUL', result.stderr)
        self.assertIn('direct argv', result.stderr)
        self.assertFalse(out.exists())
        # Steps JSON: non-UTF-8 and NUL bytes are rejected with trusted-config guidance.
        bad_steps = (
            ('nonutf8-steps', b'{"steps": [["' + sys.executable.encode() + b'", "-c", "1"]]}\xff'),
            ('nul-steps', b'{"steps": [["' + sys.executable.encode() + b'", "-c", "1"]]}\x00'),
        )
        for label, raw in bad_steps:
            with self.subTest(case=label):
                steps = self.root / (label + '.json')
                steps.write_bytes(raw)
                out = self.next_out(label)
                result = self.cli('run', '--version', '2', '--out', out, '--steps', steps)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('trusted_executables', result.stderr)
                self.assertIn('direct argv', result.stderr)
                self.assertFalse(out.exists(), label)
        nul_step = self.steps_file({'steps': [[sys.executable, '-c', 'print("x\u0000")']]})
        out = self.next_out('nul-step-arg')
        result = self.cli('run', '--version', '2', '--out', out, '--steps', nul_step)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('NUL', result.stderr)
        self.assertIn('direct argv', result.stderr)
        self.assertFalse(out.exists())
        # A failure after the output directory is created cleans up the partial directory: the step
        # itself corrupts the index, so the closing code-tree snapshot fails after the step ran
        # (a corrupt index found before the run is rejected by the config provenance checks instead).
        repo = self.new_repo('cleanup-after-mkdir', config=good)
        out = self.next_out('cleanup-after-mkdir')
        result = self.cli('run', '--version', '2', '--repo', repo, '--out', out, '--',
                          sys.executable, '-c',
                          'import pathlib, sys; pathlib.Path(sys.argv[1]).write_bytes(b"corrupt-index")',
                          '.git/index')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(out.exists())
        # An unreadable index is refused fail-closed before any output directory is created.
        (repo / '.git' / 'index').write_bytes(b'corrupt-index-for-cleanup-test')
        self.assert_repo_refused('corrupt-index', repo, expected='cannot inspect the index')
        self.write_config(self.trusted_config)


if __name__ == '__main__':
    unittest.main()
