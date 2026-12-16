"""Plan B v2 pipefail guard matrix: direct argv and one bash -o pipefail -c command/pipeline only."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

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
        (self.repo / 'sourced.sh').write_text('exit 7 | cat\n')
        (self.repo / 'direct-unsafe.sh').write_text('#!/bin/bash\nexit 7 | cat\n')
        (self.repo / 'direct-unsafe.sh').chmod(0o755)
        (self.repo / 'noshebang').write_text('exit 7 | cat\n')
        (self.repo / 'noshebang').chmod(0o755)
        (self.repo / 'safe_python.py').write_text('#!/usr/bin/env python3\nprint("ok")\n')
        (self.repo / 'safe_python.py').chmod(0o755)
        self.git('add', '.')
        self.git('commit', '-qm', 'fixture')
        self.counter = 0

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args]).decode().strip()

    def cli(self, *args, stdin=None):
        env = {**os.environ, 'PERSONAL_CODING_ALLOW_VOLATILE_RECORD': '1'}
        extra = {'input': stdin} if stdin is not None else {'stdin': subprocess.DEVNULL}
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], cwd=self.repo,
                              capture_output=True, text=True, env=env, **extra)

    def next_out(self, label):
        self.counter += 1
        return self.root / ('out-%d-%s' % (self.counter, label))

    def assert_refused(self, label, argv, stdin=None):
        out = self.next_out(label)
        result = self.cli('run', '--version', '2', '--out', out, '--', *argv, stdin=stdin)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        for term in ('pipefail', 'direct argv', 'bash -o pipefail -c'):
            self.assertIn(term, result.stderr, label)
        self.assertFalse(out.exists(), label)

    def assert_allowed(self, label, argv, expected):
        out = self.next_out(label)
        result = self.cli('run', '--version', '2', '--out', out, '--', *argv)
        self.assertEqual(result.returncode, expected, result.stderr)
        self.assertEqual(result.stderr, '', label)
        self.assertTrue((out / 'result.json').exists(), label)
        self.assertEqual(json.loads((out / 'result.json').read_text())['exit_code'], expected)

    def test_supported_direct_argv_accepts_and_records_exit_codes(self):
        cases = (
            ('direct-ok', [sys.executable, '-c', 'print("ok")'], 0),
            ('direct-exit3', [sys.executable, '-c', 'import sys; sys.exit(3)'], 3),
            ('direct-metachar-arg', [sys.executable, '-c',
                                     'import sys; print("a|b;$(x)"); sys.exit(0)'], 0),
            ('direct-python-script', [str(self.repo / 'safe_python.py')], 0),
        )
        for label, argv, expected in cases:
            with self.subTest(case=label):
                self.assert_allowed(label, argv, expected)

    def test_supported_bash_pipefail_simple_command_and_pipeline_preserves_status(self):
        bash = shutil.which('bash') or 'bash'
        cases = (
            ('simple-command', ['bash', '-o', 'pipefail', '-c', 'printf "ok\\n"'], 0),
            ('exit-pipeline', ['bash', '-o', 'pipefail', '-c', 'exit 7 | cat'], 7),
            ('false-true', ['bash', '-o', 'pipefail', '-c', 'false | true'], 1),
            ('three-stage-failure', ['bash', '-o', 'pipefail', '-c', 'false | true | cat'], 1),
            ('success-pipeline', ['bash', '-o', 'pipefail', '-c', 'printf "ok\\n" | cat'], 0),
            ('double-quoted-pipe', ['bash', '-o', 'pipefail', '-c', 'printf "a|b\\n"'], 0),
            ('single-quoted-pipe', ['bash', '-o', 'pipefail', '-c', "printf 'a|b\\n'"], 0),
            ('comment-after-command', ['bash', '-o', 'pipefail', '-c', 'echo ok # comment | ignored'], 0),
            ('escaped-pipe', ['bash', '-o', 'pipefail', '-c', 'printf a\\|b'], 0),
            ('absolute-bash-path', [bash, '-o', 'pipefail', '-c', 'exit 7 | cat'], 7),
        )
        for label, argv, expected in cases:
            with self.subTest(case=label):
                self.assert_allowed(label, argv, expected)

    def test_round1_to_3_wrapper_env_heredoc_case_and_loop_bypasses_rejected(self):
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
        )
        for label, argv in refused:
            with self.subTest(case=label):
                self.assert_refused(label, argv)

    def test_shell_forms_options_scripts_stdin_and_nested_shells_rejected(self):
        refused = (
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
            ('bash-script', ['bash', 'unsafe.sh']),
            ('bash-safe-script', ['bash', 'safe.sh']),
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
            ('dot-source', ['bash', '-c', '. ./sourced.sh']),
            ('source-builtin', ['bash', '-c', 'source ./sourced.sh']),
            ('eval-var-dq', ['bash', '-c', 'x="exit 7 | cat"; eval "$x"']),
            ('eval-var-bare', ['bash', '-c', 'x="exit 7 | cat"; eval $x']),
            ('nested-sh-var', ['bash', '-c', 'x="exit 7 | cat"; sh -c "$x"']),
        )
        for label, argv in refused:
            with self.subTest(case=label):
                stdin = 'exit 7 | cat\n' if label == 'bash-stdin' else None
                self.assert_refused(label, argv, stdin=stdin)

    def test_substitution_expansion_control_flow_and_extension_bypasses_rejected(self):
        refused = (
            ('dollar-paren-substitution', ['bash', '-c', 'echo $(exit 7 | cat)']),
            ('case-in-substitution', ['bash', '-c', 'false $(case x in x) echo ok;; esac) | cat']),
            ('case-body-in-substitution', ['bash', '-c', 'x=$(case x in x) exit 7 | cat;; esac)']),
            ('backtick-substitution', ['bash', '-c', 'echo `exit 7 | cat`']),
            ('process-substitution-script', ['bash', '-c', 'bash <(cat unsafe.sh)']),
            ('process-substitution-pipeline', ['bash', '-c', 'cat <(exit 7 | cat)']),
            ('arithmetic-substitution', ['bash', '-c', 'echo $(( $(exit 7 | cat) ))']),
            ('brace-substitution', ['bash', '-c', 'echo ${x:-$(exit 7 | cat)}']),
            ('arithmetic-substitution-script', ['bash', '-c', 'echo $((1+2)']),
            ('unclosed-parameter', ['bash', '-c', 'echo ${x']),
            ('unclosed-backtick', ['bash', '-c', 'echo `unterminated']),
            ('extglob-option', ['bash', '-O', 'extglob', '-c', 'false @(a|b) | cat']),
            ('extglob-default', ['bash', '-c', 'false @(a|b) | cat']),
            ('eval-process-substitution', ['bash', '-c', 'eval <(cat unsafe.sh)']),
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
        )
        for label, argv in refused:
            with self.subTest(case=label):
                self.assert_refused(label, argv)

    def test_subshells_redirects_function_shadow_and_pipefail_reset_rejected(self):
        refused = (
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
        )
        for label, argv in refused:
            with self.subTest(case=label):
                self.assert_refused(label, argv)

    def test_env_split_string_shebang_scripts_rejected_directly_and_in_body(self):
        scripts = {
            'env-S-attached': '#!/usr/bin/env -Sbash\nexit 7 | cat\n',
            'env-S-space': '#!/usr/bin/env -S bash\nexit 7 | cat\n',
            'env-split-eq': '#!/usr/bin/env --split-string=bash\nexit 7 | cat\n',
            'env-iS': '#!/usr/bin/env -iS bash\nexit 7 | cat\n',
            'env-S-command': "#!/usr/bin/env -Sbash -c 'printf ok'\n",
            'bin-sh': '#!/bin/sh\nexit 7 | cat\n',
        }
        for name, content in scripts.items():
            script = self.repo / name
            script.write_text(content)
            script.chmod(0o755)
        for label in scripts:
            for kind, argv in (
                ('direct', [str(self.repo / label)]),
                ('body', ['bash', '-o', 'pipefail', '-c', './' + label + ' | cat']),
            ):
                with self.subTest(case=label, kind=kind):
                    self.assert_refused(kind + '-' + label, argv)
        # An assignment prefix inside an env -S split string is also a shell script.
        # Check through forged verify_check so a buggy guard cannot execute the fixture.
        assignment = self.repo / 'env-S-assignment'
        assignment.write_text('#!/usr/bin/env -S "FOO=1 bash -c \'exit 7 | cat\'"\n')
        assignment.chmod(0o755)
        tree = self.git('rev-parse', 'HEAD^{tree}')
        head = self.git('rev-parse', 'HEAD')
        log_bytes = b'forged\n'
        for kind, argv in (('direct', [str(assignment)]),
                           ('body', ['bash', '-o', 'pipefail', '-c', './env-S-assignment | cat'])):
            with self.subTest(case='env-S-assignment', kind=kind):
                folder = self.root / ('forged-env-S-assignment-' + kind)
                folder.mkdir()
                (folder / 'output.log').write_bytes(log_bytes)
                (folder / 'result.json').write_text(json.dumps({
                    'argv': argv, 'cwd': str(self.repo), 'head': head, 'tree_before': tree,
                    'tree_after': tree, 'exit_code': 0,
                    'output_sha256': hashlib.sha256(log_bytes).hexdigest()}))
                checked = subprocess.run(
                    [sys.executable, '-c',
                     'import sys; sys.path.insert(0, sys.argv[1]); import evidence; '
                     'evidence.verify_check(sys.argv[2], sys.argv[3], sys.argv[4], head_value=sys.argv[5], require_pipefail=True)',
                     str(SCRIPT.parent), str(folder / 'result.json'), str(self.repo), tree, head],
                    capture_output=True, text=True)
                self.assertNotEqual(checked.returncode, 0)
                for term in ('pipefail', 'direct argv', 'bash -o pipefail -c'):
                    self.assertIn(term, checked.stderr)

    def test_argument_position_nested_shell_and_launcher_wrappers_rejected(self):
        shell_script = self.repo / 'find-exec-unsafe.sh'
        shell_script.write_text('#!/bin/sh\nexit 7 | cat\n')
        shell_script.chmod(0o755)
        refused = (
            ('direct-find-exec-bash', ['find', '.', '-exec', 'bash', '-c', 'exit 7 | cat', ';']),
            ('direct-find-exec-sh', ['find', '.', '-exec', 'sh', '-c', 'exit 7 | cat', ';']),
            ('direct-find-exec-script', ['find', '.', '-exec', str(shell_script), ';']),
            ('direct-find-execdir-timeout', ['find', '.', '-execdir', 'timeout', '5', 'bash', '-c', 'exit 7 | cat', '+']),
            ('direct-xargs-bash', ['xargs', 'bash', '-c', 'exit 7 | cat']),
            ('direct-xargs-env', ['xargs', 'env', 'bash', '-c', 'exit 7 | cat']),
            ('direct-timeout-bash', ['timeout', '5', 'bash', '-c', 'exit 7 | cat']),
            ('direct-timeout-script', ['timeout', '5', str(shell_script)]),
            ('direct-nice-bash', ['nice', 'bash', '-c', 'exit 7 | cat']),
            ('direct-nohup-bash', ['nohup', 'bash', '-c', 'exit 7 | cat']),
            ('body-find-exec-bash', ['bash', '-o', 'pipefail', '-c', "find . -exec bash -c 'exit 7 | cat' \\;"]),
            ('body-find-exec-sh', ['bash', '-o', 'pipefail', '-c', "find . -exec sh -c 'exit 7 | cat' +"]),
            ('body-find-exec-script', ['bash', '-o', 'pipefail', '-c', 'find . -exec ./find-exec-unsafe.sh \\;']),
            ('body-find-execdir-bash', ['bash', '-o', 'pipefail', '-c', "find . -execdir bash -c 'exit 7 | cat' \\;"]),
            ('body-find-exec-timeout', ['bash', '-o', 'pipefail', '-c', "find . -exec timeout 5 bash -c 'exit 7 | cat' \\;"]),
            ('body-xargs-bash', ['bash', '-o', 'pipefail', '-c', "xargs bash -c 'exit 7 | cat'"]),
            ('body-timeout-bash', ['bash', '-o', 'pipefail', '-c', "timeout 5 bash -c 'exit 7 | cat'"]),
            ('body-timeout-script', ['bash', '-o', 'pipefail', '-c', 'timeout 5 ./find-exec-unsafe.sh']),
            ('body-nice-bash', ['bash', '-o', 'pipefail', '-c', "nice bash -c 'exit 7 | cat'"]),
        )
        for label, argv in refused:
            with self.subTest(case=label):
                self.assert_refused(label, argv)
        # The same launcher names/arguments remain accepted when they are plain data for a non-launcher.
        self.assert_allowed('direct-find-name', [sys.executable, '-c', 'print("find -exec timeout")'], 0)
        self.assert_allowed('body-echo-timeout', ['bash', '-o', 'pipefail', '-c', 'printf "%s\\n" timeout'], 0)

    def test_assignment_prefix_append_and_nested_command_bypasses_rejected(self):
        refused = (
            ('bash', ['bash', '-o', 'pipefail', '-c', "A+=1 bash -c 'exit 7 | cat'"]),
            ('eval', ['bash', '-o', 'pipefail', '-c', "A+=1 eval 'exit 7 | cat'"]),
            ('env', ['bash', '-o', 'pipefail', '-c', "A+=1 env bash -c 'exit 7 | cat'"]),
            ('set-reset', ['bash', '-o', 'pipefail', '-c', 'A+=1 set +o pipefail']),
            ('command-wrapper', ['bash', '-o', 'pipefail', '-c', "A+=1 command bash -c 'exit 7 | cat'"]),
            ('pipe-stage', ['bash', '-o', 'pipefail', '-c', 'printf ok | A+=1 false']),
            ('quoted-name', ['bash', '-o', 'pipefail', '-c', "A'+'=1 bash -c 'exit 7 | cat'"]),
        )
        for label, argv in refused:
            with self.subTest(case=label):
                self.assert_refused(label, argv)

    def test_shell_scripts_shebang_and_no_shebang_text_fallbacks_rejected(self):
        cases = (
            ('direct-shebang-script', [str(self.repo / 'direct-unsafe.sh')]),
            ('body-shebang-script', ['bash', '-o', 'pipefail', '-c', './unsafe.sh | cat']),
            ('direct-no-shebang-text', [str(self.repo / 'noshebang')]),
            ('body-no-shebang-text', ['bash', '-o', 'pipefail', '-c', './noshebang | cat']),
        )
        for label, argv in cases:
            with self.subTest(case=label):
                self.assert_refused(label, argv)

    def test_legal_forms_outside_the_narrow_subset_rejected_with_rewrite_hint(self):
        # These worked under the old broad static parser; Plan B intentionally rejects them fail-closed
        # and points to direct argv or the single bash -o pipefail -c simple command/pipeline form.
        outside = (
            ('body-set-pipefail', ['bash', '-c', 'set -o pipefail; exit 7 | cat']),
            ('option-cluster', ['bash', '-euo', 'pipefail', '-c', 'exit 7 | cat']),
            ('c-before-o', ['bash', '-c', '-o', 'pipefail', 'exit 7 | cat']),
            ('shell-script-file', ['bash', str(self.repo / 'safe.sh')]),
            ('case-branch', ['bash', '-c', 'case x in a|b) echo ok;; esac']),
            ('arithmetic-pipe', ['bash', '-c', 'echo $((1 | 2))']),
            ('heredoc-data', ['bash', '-c', 'cat <<EOF\nfoo | bar\nEOF']),
            ('if-true-set', ['bash', '-c', 'if true; then set -o pipefail; fi; exit 7 | cat']),
            ('brace-set', ['bash', '-c', '{ set -o pipefail; }; exit 7 | cat']),
            ('command-set', ['bash', '-c', 'command set -o pipefail; exit 7 | cat']),
            ('eval-pipefail', ['bash', '-c', 'eval "set -o pipefail; exit 7 | cat"']),
            ('dot-source-safe', ['bash', '-c', '. ./safe.sh']),
            ('quoted-dollar-text', ['bash', '-o', 'pipefail', '-c', "printf '%s\\n' 'cost $5'"]),
        )
        for label, argv in outside:
            with self.subTest(case=label):
                self.assert_refused(label, argv)

    def test_verify_check_rejects_malformed_and_unsupported_argv_and_accepts_subset(self):
        sys.path.insert(0, str(SCRIPT.parent))
        import evidence
        tree = self.git('rev-parse', 'HEAD^{tree}')
        head = self.git('rev-parse', 'HEAD')
        log_bytes = b'looks green\n'
        for label, argv in (('missing', None), ('empty', []),
                            ('string', "bash -c 'exit 7 | cat'"), ('non-string', ['bash', 7])):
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
        for label, argv in (
                ('unsafe-bash-c', ['bash', '-c', 'exit 7 | cat']),
                ('unsafe-env', ['env', '-iS', "bash -c 'exit 7 | cat'"]),
                ('unsafe-reset', ['bash', '-o', 'pipefail', '-c', 'set +o pipefail']),
                ('unsafe-redirect', ['bash', '-o', 'pipefail', '-c', 'false | true > out.log'])):
            with self.subTest(case=label):
                folder = self.root / ('forged-' + label)
                folder.mkdir()
                (folder / 'output.log').write_bytes(log_bytes)
                (folder / 'result.json').write_text(json.dumps({
                    'argv': argv, 'cwd': str(self.repo), 'head': head, 'tree_before': tree,
                    'tree_after': tree, 'exit_code': 0,
                    'output_sha256': hashlib.sha256(log_bytes).hexdigest()}))
                with self.assertRaisesRegex(ValueError, 'pipefail'):
                    evidence.verify_check(folder / 'result.json', self.repo, tree,
                                          head_value=head, require_pipefail=True)
        for label, argv in (
                ('direct', [sys.executable, '-c', 'print(1)']),
                ('bash-pipefail', ['bash', '-o', 'pipefail', '-c', 'exit 0'])):
            with self.subTest(valid=label):
                folder = self.root / ('valid-' + label)
                folder.mkdir()
                (folder / 'output.log').write_bytes(log_bytes)
                (folder / 'result.json').write_text(json.dumps({
                    'argv': argv, 'cwd': str(self.repo), 'head': head, 'tree_before': tree,
                    'tree_after': tree, 'exit_code': 0,
                    'output_sha256': hashlib.sha256(log_bytes).hexdigest()}))
                self.assertEqual(evidence.verify_check(folder / 'result.json', self.repo, tree,
                                                       head_value=head, require_pipefail=True)['exit_code'], 0)

    def test_v1_run_behavior_stays_unchanged_for_default_and_explicit_version_one(self):
        for label, extra in (('default', []), ('version-one', ['--version', '1'])):
            with self.subTest(case=label):
                out = self.next_out('v1-' + label)
                result = self.cli('run', *extra, '--out', out, '--', 'bash', '-c', 'exit 7 | cat')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads((out / 'result.json').read_text())['exit_code'], 0)


if __name__ == '__main__':
    unittest.main()
