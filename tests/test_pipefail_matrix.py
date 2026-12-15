"""Fail-closed v2 pipefail guard matrix: every round-3 finding with positive and negative cases."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts' / 'evidence.py'


class PipefailMatrixTests(unittest.TestCase):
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
        (self.repo / 'unsafe.sh').write_text('#!/bin/bash\nexit 7 | cat\n')
        (self.repo / 'safe.sh').write_text('#!/bin/bash\nset -o pipefail\nexit 7 | cat\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'fixture')
        self.counter = 0

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args]).decode().strip()

    def cli(self, *args, stdin=None):
        env = {**os.environ, 'PERSONAL_CODING_ALLOW_VOLATILE_RECORD': '1'}
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], cwd=self.repo,
                              capture_output=True, text=True, input=stdin, env=env)

    def next_out(self, label):
        self.counter += 1
        return self.root / ('out-%d-%s' % (self.counter, label))

    def assert_refused(self, label, argv, stdin=None):
        out = self.next_out(label)
        result = self.cli('run', '--version', '2', '--out', out, '--', *argv, stdin=stdin)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('pipefail', result.stderr)
        self.assertFalse(out.exists(), label)

    def assert_allowed(self, label, argv, expected, stdin=None):
        out = self.next_out(label)
        result = self.cli('run', '--version', '2', '--out', out, '--', *argv, stdin=stdin)
        self.assertEqual(result.returncode, expected, result.stderr)
        self.assertTrue((out / 'result.json').exists(), label)
        self.assertEqual(json.loads((out / 'result.json').read_text())['exit_code'], expected)

    def assert_guard_allows(self, label, argv, expected_exit=None):
        """Guard acceptance only: wrapper execution semantics can vary by host env implementation."""
        out = self.next_out(label)
        result = self.cli('run', '--version', '2', '--out', out, '--', *argv)
        self.assertTrue((out / 'result.json').exists(), result.stdout + result.stderr)
        self.assertNotIn('ERROR:', result.stderr)
        record = json.loads((out / 'result.json').read_text())
        if expected_exit is not None:
            self.assertEqual(result.returncode, expected_exit, result.stdout)
        self.assertEqual(record['exit_code'], result.returncode)

    def bash_parses_case_in_substitution(self):
        """Feature probe: bash 3.2 (macOS /bin/bash) cannot parse a case pattern inside $(...)."""
        probe = subprocess.run(['bash', '-c', 'echo $(case x in x) echo ok;; esac)'],
                               capture_output=True, text=True)
        return probe.returncode == 0 and probe.stdout == 'ok\n'

    def test_std1_env_option_clusters_split_string_and_wrappers_fail_closed(self):
        refused = (
            ('env-iS', ['env', '-iS', "bash -c 'exit 7 | cat'"]),
            ('env-iS-attached', ['env', '-iSbash -c "exit 7 | cat"']),
            ('env-split-string', ['env', '--split-string=bash -c "exit 7 | cat"']),
            ('env-unknown-option', ['env', '-Z', 'bash', '-c', 'exit 7 | cat']),
            ('env-dashdash-assignment', ['env', '--', 'FOO=bar', 'bash', '-c', 'exit 7 | cat']),
            ('env-split-assignment', ['env', '-iS', 'FOO=bar bash -c "exit 7 | cat"']),
            ('command-p', ['command', '-p', 'bash', '-c', 'exit 7 | cat']),
            ('exec-a', ['exec', '-a', 'worker', 'bash', '-c', 'exit 7 | cat']),
        )
        for label, argv in refused:
            with self.subTest(case=label):
                self.assert_refused(label, argv)
        self.assert_allowed('env-wrapper-pipefail',
                            ['env', 'bash', '-c', 'set -o pipefail; exit 7 | cat'], 7)
        # Option/split-string semantics differ across env implementations (GNU, uutils, BSD);
        # the guard must accept the safe pipeline form regardless of host env behavior.
        for label, argv in (
            ('env-options-pipefail', ['env', '-u', 'FOO', '-uBAR', '--chdir=.', 'FOO=bar',
                                      'bash', '-c', 'set -o pipefail; exit 7 | cat']),
            ('env-iS-pipefail', ['env', '-iS', "bash -c 'set -o pipefail; exit 7 | cat'"]),
            ('env-split-pipefail', ['env', '--split-string=bash -c "set -o pipefail; exit 7 | cat"']),
        ):
            with self.subTest(case=label):
                self.assert_guard_allows(label, argv)

    def test_std2_quoted_heredoc_delimiters_decode_and_following_commands_stay_checked(self):
        refused = (
            ('ansi-c-delimiter', "cat <<$'EOF'\nhello\nEOF\nexit 7 | cat\n"),
            ('ansi-c-escaped-delimiter', "cat <<$'E\\x4fF'\nhello\nEOF\nexit 7 | cat\n"),
            ('dollar-double-delimiter', 'cat <<$"EOF"\nhello\nEOF\nexit 7 | cat\n'),
            ('escaped-delimiter', 'cat <<\\EOF\nhello\nEOF\nexit 7 | cat\n'),
            ('double-quoted-delimiter', 'cat <<"EOF"\nhello\nEOF\nexit 7 | cat\n'),
            ('unquoted-body-substitution', 'cat <<EOF\n$(exit 7 | cat)\nEOF\n'),
        )
        for label, script in refused:
            with self.subTest(case=label):
                self.assert_refused(label, ['bash', '-c', script])
        allowed = (
            ('ansi-c-pipefail-after', "cat <<$'EOF'\nhello\nEOF\nset -o pipefail\nexit 7 | cat\n", 7),
            ('ansi-c-quoted-body-data', "cat <<$'EOF'\n$(exit 7 | cat)\nEOF\n", 0),
            ('double-quoted-body-data', 'cat <<$"EOF"\n$(exit 7 | cat)\nEOF\n', 0),
            ('single-quoted-body-data', "cat <<'EOF'\n$(exit 7 | cat)\nEOF\n", 0),
        )
        for label, script, expected in allowed:
            with self.subTest(case=label):
                self.assert_allowed(label, ['bash', '-c', script], expected)

    def test_std3_quoted_case_patterns_are_literals_not_defaults(self):
        refused = (
            ('quoted-star', "case x in '*') set -o pipefail;; esac; exit 7 | cat"),
            ('escaped-star', "case x in \\*) set -o pipefail;; esac; exit 7 | cat"),
            ('dynamic-subject-quoted-star', "case \"$1\" in '*') set -o pipefail;; esac; exit 7 | cat"),
            ('nonmatching-literal-branch', "case x in y) set -o pipefail;; esac; exit 7 | cat"),
        )
        for label, script in refused:
            with self.subTest(case=label):
                self.assert_refused(label, ['bash', '-c', script])
        allowed = (
            ('unquoted-star-default', 'case x in *) set -o pipefail;; esac; exit 7 | cat', 7),
            ('matching-literal', "case x in x) set -o pipefail;; esac; exit 7 | cat", 7),
            ('quoted-matching-literal', "case x in 'x') set -o pipefail;; esac; exit 7 | cat", 7),
            ('unreachable-else-star', "case x in x) set -o pipefail;; '*') echo hi | cat;; esac; exit 7 | cat", 7),
        )
        for label, script, expected in allowed:
            with self.subTest(case=label):
                self.assert_allowed(label, ['bash', '-c', script], expected)

    def test_std4_break_continue_and_control_transfers_disable_following_set_pipefail(self):
        refused = (
            ('for-continue', 'for i in a; do continue; set -o pipefail; done; exit 7 | cat'),
            ('for-break', 'for i in a; do break; set -o pipefail; done; exit 7 | cat'),
            ('while-break', 'while true; do break; set -o pipefail; done; exit 7 | cat'),
            ('while-continue', 'while true; do continue; set -o pipefail; done; exit 7 | cat'),
            ('conditional-break', 'for i in a; do [ -f app.txt ] && break; set -o pipefail; done; exit 7 | cat'),
            ('if-continue', 'while true; do if true; then continue; fi; set -o pipefail; done; exit 7 | cat'),
        )
        for label, script in refused:
            with self.subTest(case=label):
                self.assert_refused(label, ['bash', '-c', script])
        allowed = (
            ('for-set-then-continue', 'for i in a; do set -o pipefail; continue; done; exit 7 | cat', 7),
            ('for-set-then-break', 'for i in a; do set -o pipefail; break; done; exit 7 | cat', 7),
            ('while-set-then-break', 'while true; do set -o pipefail; break; done; exit 7 | cat', 7),
            ('for-set', 'for i in a; do set -o pipefail; done; exit 7 | cat', 7),
        )
        for label, script, expected in allowed:
            with self.subTest(case=label):
                self.assert_allowed(label, ['bash', '-c', script], expected)

    def test_std5_verify_check_rejects_missing_empty_or_malformed_argv(self):
        sys.path.insert(0, str(SCRIPT.parent))
        import evidence
        tree = self.git('rev-parse', 'HEAD^{tree}')
        head = self.git('rev-parse', 'HEAD')
        log_bytes = b'looks green\n'
        for label, argv in (('missing', None), ('empty', []), ('string', "bash -c 'exit 7 | cat'"),
                            ('non-string', ['bash', 7])):
            with self.subTest(case=label):
                folder = self.root / ('forged-' + label)
                folder.mkdir()
                (folder / 'output.log').write_bytes(log_bytes)
                result = {'cwd': str(self.repo), 'head': head, 'tree_before': tree,
                          'tree_after': tree, 'exit_code': 0,
                          'output_sha256': hashlib.sha256(log_bytes).hexdigest()}
                if argv is not None:
                    result['argv'] = argv
                (folder / 'result.json').write_text(json.dumps(result))
                with self.assertRaisesRegex(ValueError, 'argv'):
                    evidence.verify_check(folder / 'result.json', self.repo, tree,
                                          head_value=head, require_pipefail=True)
        valid = self.root / 'valid-check'
        valid.mkdir()
        (valid / 'output.log').write_bytes(log_bytes)
        argv = ['bash', '-o', 'pipefail', '-c', 'exit 0']
        (valid / 'result.json').write_text(json.dumps({
            'argv': argv, 'cwd': str(self.repo), 'head': head, 'tree_before': tree,
            'tree_after': tree, 'exit_code': 0,
            'output_sha256': hashlib.sha256(log_bytes).hexdigest()}))
        self.assertEqual(evidence.verify_check(valid / 'result.json', self.repo, tree,
                                               head_value=head, require_pipefail=True)['exit_code'], 0)
        unsafe = self.root / 'forged-unsafe'
        unsafe.mkdir()
        (unsafe / 'output.log').write_bytes(log_bytes)
        (unsafe / 'result.json').write_text(json.dumps({
            'argv': ['bash', '-c', 'exit 7 | cat'], 'cwd': str(self.repo), 'head': head,
            'tree_before': tree, 'tree_after': tree, 'exit_code': 0,
            'output_sha256': hashlib.sha256(log_bytes).hexdigest()}))
        with self.assertRaisesRegex(ValueError, 'pipefail'):
            evidence.verify_check(unsafe / 'result.json', self.repo, tree,
                                  head_value=head, require_pipefail=True)

    def test_spec1_hidden_pipelines_in_substitutions_extglob_stdin_and_process_substitution(self):
        refused = (
            ('case-in-substitution', ['bash', '-c', 'false $(case x in x) echo ok;; esac) | cat']),
            ('case-body-in-substitution', ['bash', '-c', 'x=$(case x in x) exit 7 | cat;; esac)']),
            ('extglob', ['bash', '-O', 'extglob', '-c', 'false @(a|b) | cat']),
            ('extglob-default', ['bash', '-c', 'false @(a|b) | cat']),
            ('bash-s-stdin', ['bash', '-s', '/dev/null']),
            ('process-substitution-script', ['bash', '-c', 'bash <(cat unsafe.sh)']),
            ('process-substitution-pipeline', ['bash', '-c', 'cat <(exit 7 | cat)']),
            ('nested-heredoc-script', ['bash', '-c', 'bash <<EOF\nexit 7 | cat\nEOF']),
        )
        for label, argv in refused:
            with self.subTest(case=label):
                stdin = 'exit 7 | cat\n' if label == 'bash-s-stdin' else None
                self.assert_refused(label, argv, stdin=stdin)
        allowed = (
            ('safe-case-substitution', ['bash', '-c', 'echo $(case x in x) echo ok;; esac)'], 0),
            ('pipefail-case-substitution',
             ['bash', '-c', 'set -o pipefail; false $(case x in x) echo ok;; esac) | cat'], 1),
            ('bash-s-pipefail-command', ['bash', '-s', '-c', 'set -o pipefail; exit 7 | cat'], 7),
            ('herestring-pipefail', ['bash', '-c', "bash <<< 'set -o pipefail; exit 7 | cat'"], 7),
        )
        case_substitution_supported = self.bash_parses_case_in_substitution()
        for label, argv, expected in allowed:
            with self.subTest(case=label):
                if (label in ('safe-case-substitution', 'pipefail-case-substitution')
                        and not case_substitution_supported):
                    # The guard is pure Python and must accept the legal form on every host.
                    # bash 3.2 (macOS /bin/bash) rejects the syntax at parse time with exit 2,
                    # so runtime exit codes are asserted only on bash 4+ hosts.
                    self.assert_guard_allows(label, argv, expected_exit=2)
                else:
                    self.assert_allowed(label, argv, expected)

    def test_spec5_unreachable_branches_do_not_reject_valid_pipefail_commands(self):
        allowed = (
            ('if-true-else-pipeline',
             'if true; then set -o pipefail; else echo hi | cat; fi; exit 7 | cat', 7),
            ('if-false-then-pipeline',
             'if false; then echo hi | cat; else set -o pipefail; fi; exit 7 | cat', 7),
            ('case-deterministic-unreachable',
             'case x in x) set -o pipefail;; y) echo hi | cat;; esac; exit 7 | cat', 7),
            ('case-quoted-unreachable',
             "case x in x) set -o pipefail;; '*') echo hi | cat;; esac; exit 7 | cat", 7),
        )
        for label, script, expected in allowed:
            with self.subTest(case=label):
                self.assert_allowed(label, ['bash', '-c', script], expected)
        self.assert_refused('if-false-no-else', ['bash', '-c',
                                                 'if false; then set -o pipefail; fi; exit 7 | cat'])

    def test_v1_run_behavior_stays_unchanged_for_default_and_explicit_version_one(self):
        for label, extra in (('default', []), ('version-one', ['--version', '1'])):
            with self.subTest(case=label):
                out = self.next_out('v1-' + label)
                result = self.cli('run', *extra, '--out', out, '--', 'bash', '-c', 'exit 7 | cat')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads((out / 'result.json').read_text())['exit_code'], 0)

    def test_std10_single_shared_wrapper_parser_and_shell_parse_definition(self):
        source = SCRIPT.read_text()
        self.assertEqual(source.count('\ndef _unwrap_command('), 1)
        self.assertNotIn('_unwrap_shell_command', source)
        self.assertEqual(source.count('\ndef _shell_parse('), 1)


    def test_fail_closed_rejects_unparseable_bodies_stdin_paths_and_eval_process_substitution(self):
        refused = (
            ('unclosed-arithmetic', ['bash', '-c', 'echo $((1+2)']),
            ('unclosed-parameter', ['bash', '-c', 'echo ${x']),
            ('unclosed-backtick', ['bash', '-c', 'echo `unterminated']),
            ('stdin-dev-path', ['bash', '/dev/stdin']),
            ('eval-process-substitution', ['bash', '-c', 'eval <(cat unsafe.sh)']),
            ('source-symlink-pipe', ['bash', '-c', 'source /dev/stdin']),
        )
        for label, argv in refused:
            with self.subTest(case=label):
                stdin = 'exit 0\n' if 'stdin' in label else None
                self.assert_refused(label, argv, stdin=stdin)


if __name__ == '__main__':
    unittest.main()
