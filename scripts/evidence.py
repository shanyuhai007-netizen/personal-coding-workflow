#!/usr/bin/env python3
"""Local evidence helpers. Records are declarations, not runtime attestations."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time


def is_v2(task):
    """Only records that explicitly selected the v2 contract take the v2 rules."""
    return task.get('schema') == 2 or task.get('version') == 2


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def git(repo, *args, env=None):
    return subprocess.check_output(['git', '-C', str(repo), *args], env=env).decode().strip()


def head(repo):
    return git(repo, 'rev-parse', 'HEAD')


def commit_tree(repo, ref='HEAD'):
    return git(repo, 'rev-parse', ref + '^{tree}')


def is_ancestor(repo, ancestor, descendant='HEAD'):
    return subprocess.run(['git', '-C', str(repo), 'merge-base', '--is-ancestor', ancestor, descendant],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0



SHELLS = {'bash', 'sh', 'dash', 'zsh', 'ksh', 'mksh', 'ash', 'fish', 'csh', 'tcsh'}
SHELL_WRAPPERS = {'env', 'command', 'exec', 'eval', 'source', '.', 'builtin'}
LAUNCHER_WRAPPERS = {
    'timeout', 'gtimeout', 'nice', 'nohup', 'stdbuf', 'setsid', 'ionice', 'taskset', 'chrt',
    'flock', 'unbuffer', 'watch', 'xargs', 'parallel', 'chroot', 'sudo', 'doas', 'su',
    'nsenter', 'unshare', 'time',
}
SHELL_RESERVED = {
    'if', 'then', 'elif', 'else', 'fi', 'case', 'esac', 'for', 'select', 'while', 'until',
    'do', 'done', 'in', 'function', 'time', 'coproc',
}
SHELL_STATE_BUILTINS = {
    'set', 'shopt', 'trap', 'alias', 'unalias', 'enable', 'hash', 'declare', 'typeset',
    'readonly', 'local', 'export', 'unset', 'return', 'break', 'continue',
}
ASSIGNMENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*(\+)?=')
FIND_EXEC_OPTIONS = {'-exec', '-execdir', '-ok', '-okdir'}
REWRITE_HINT = ("rewrite as direct argv (preferred, no shell) or as 'bash -o pipefail -c' "
                "with a single simple command or pipeline")


class _SimpleShellError(ValueError):
    """Shell text is outside the narrow v2 single-layer command/pipeline subset."""


def _guard_message(detail):
    if not detail.startswith('v2 pipefail guard'):
        detail = 'v2 pipefail guard rejected: ' + detail
    if 'direct argv' not in detail:
        detail += '; ' + REWRITE_HINT
    return detail


def _shebang_tokens(text):
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def _env_split_tokens(value):
    try:
        return shlex.split(value)
    except ValueError:
        return value.split()


def _expand_env_args(args):
    """Flatten args as env would see them, expanding -S/--split-string split strings."""
    expanded = []
    index = 0
    while index < len(args):
        token = args[index]
        if token == '--':
            expanded.extend(args[index + 1:])
            break
        if token.startswith('--split-string='):
            expanded.extend(_env_split_tokens(token.split('=', 1)[1]))
            index += 1
            continue
        if token == '--split-string':
            if index + 1 < len(args):
                expanded.extend(_env_split_tokens(args[index + 1]))
                index += 2
            else:
                index += 1
            continue
        if token.startswith('--'):
            if token in ('--unset', '--chdir', '--argv0') and index + 1 < len(args):
                index += 2
            else:
                index += 1
            continue
        if token.startswith('-') and token != '-':
            chars = token[1:]
            position = 0
            while position < len(chars):
                char = chars[position]
                if char in ('S', 'u', 'C'):
                    attached = chars[position + 1:]
                    if attached:
                        value = attached
                    elif index + 1 < len(args):
                        index += 1
                        value = args[index]
                    else:
                        value = ''
                    if char == 'S' and value:
                        expanded.extend(_env_split_tokens(value))
                    break
                position += 1
            index += 1
            continue
        expanded.append(token)
        index += 1
    return expanded


def _shebang_is_shell(line):
    parts = _shebang_tokens(line)
    if not parts:
        return False
    first = Path(parts[0]).name
    if first in SHELLS:
        return True
    if first != 'env':
        return False
    risky = SHELLS | SHELL_WRAPPERS | LAUNCHER_WRAPPERS
    for token in _expand_env_args(parts[1:]):
        if not token or token == '--' or token.startswith('-'):
            continue
        if ASSIGNMENT.match(token):
            continue
        return Path(token).name in risky or any(
            Path(part).name in risky for part in _env_split_tokens(token))
    return False


def _shell_shebang_file(path):
    """Whether executing a file would run shell text (shebang shell or ENOEXEC text fallback)."""
    try:
        with path.open('rb') as handle:
            first = handle.readline(512)
    except OSError:
        return False
    if not first.startswith(b'#!'):
        # Bash falls back to interpreting executable text files without a shebang as shell scripts.
        return os.access(path, os.X_OK) and b'\x00' not in first
    line = first[2:].decode('utf-8', 'replace').strip()
    return _shebang_is_shell(line)


def _is_shell_script(value, base):
    path = Path(value)
    if not path.is_absolute():
        path = Path(base) / path
    return path.is_file() and _shell_shebang_file(path)


def _scan_simple_pipeline(body):
    """Tokenize only a single simple command or pipeline; anything else fails closed."""
    if not isinstance(body, str) or not body.strip():
        raise _SimpleShellError('empty shell body is not a single simple command or pipeline')
    if any(char in body for char in ('\x00', '\n', '\r')):
        raise _SimpleShellError('multiline or NUL shell bodies are not a single-layer command or pipeline')
    # Builtins such as let/printf -v/read evaluate array subscripts in their arguments,
    # so hidden substitutions are refused even inside single quotes.
    if '$' in body:
        raise _SimpleShellError('command, parameter, or arithmetic expansion is not in the supported shell subset (including inside quotes)')
    if '`' in body:
        raise _SimpleShellError('backtick command substitution is not in the supported shell subset (including inside quotes)')
    tokens = []
    index = 0
    length = len(body)
    while index < length:
        char = body[index]
        if char in ' \t':
            index += 1
            continue
        if char == '#':
            break
        if char == '|':
            if index + 1 < length and body[index + 1] in '|&':
                raise _SimpleShellError("compound list operator '||' or '|&' is not a single pipeline")
            tokens.append(('pipe',))
            index += 1
            continue
        if char in '<>':
            raise _SimpleShellError('redirection, here-document/here-string, or process substitution is not in the supported shell subset')
        if char in ';&':
            raise _SimpleShellError("compound list/background operator ';' or '&' is not in the supported shell subset")
        if char in '()':
            raise _SimpleShellError('subshell, group, function definition, or extglob syntax is not in the supported shell subset')
        if char == '`':
            raise _SimpleShellError('backtick command substitution is not in the supported shell subset')
        parts = []
        quoted = False
        while index < length:
            char = body[index]
            if char in ' \t|':
                break
            if char == "'":
                quoted = True
                end = body.find("'", index + 1)
                if end < 0:
                    raise _SimpleShellError('unterminated single quote in shell body')
                parts.append(body[index + 1:end])
                index = end + 1
                continue
            if char == '"':
                quoted = True
                index += 1
                buffer = []
                closed = False
                while index < length:
                    char = body[index]
                    if char == '"':
                        closed = True
                        index += 1
                        break
                    if char == '\\':
                        if index + 1 >= length:
                            raise _SimpleShellError('dangling backslash in double-quoted shell word')
                        following = body[index + 1]
                        if following in '$`"\\':
                            buffer.append(following)
                        else:
                            buffer.append('\\' + following)
                        index += 2
                        continue
                    if char in '$`':
                        raise _SimpleShellError('command/parameter/arithmetic expansion in double quotes is not in the supported shell subset')
                    buffer.append(char)
                    index += 1
                if not closed:
                    raise _SimpleShellError('unterminated double quote in shell body')
                parts.append(''.join(buffer))
                continue
            if char == '\\':
                if index + 1 >= length:
                    raise _SimpleShellError('dangling backslash in shell word')
                parts.append(body[index + 1])
                index += 2
                continue
            if char == '$':
                raise _SimpleShellError('command, parameter, or arithmetic expansion is not in the supported shell subset')
            if char == '`':
                raise _SimpleShellError('backtick command substitution is not in the supported shell subset')
            if char in '<>':
                raise _SimpleShellError('redirection, here-document/here-string, or process substitution is not in the supported shell subset')
            if char in '; &()':
                raise _SimpleShellError('compound list, control flow, subshell, or function syntax is not in the supported shell subset')
            if char in '*?[]{}~':
                raise _SimpleShellError('unquoted glob, brace, or tilde expansion is not in the supported shell subset')
            if char == '!' and not parts and not quoted:
                raise _SimpleShellError('pipeline negation/control operator is not in the supported shell subset')
            if ord(char) < 32 and char != '\t':
                raise _SimpleShellError('control characters are not allowed in a shell body')
            parts.append(char)
            index += 1
        tokens.append(('word', ''.join(parts), quoted))
    stages = []
    current = []
    for token in tokens:
        if token[0] == 'pipe':
            if not current:
                raise _SimpleShellError('empty pipeline stage in shell body')
            stages.append(current)
            current = []
        else:
            current.append(token)
    if not current:
        raise _SimpleShellError('empty shell body or trailing pipe is not a single simple command or pipeline')
    stages.append(current)
    return stages


def _command_word_problem(name, base):
    """Why a command-position token is outside the supported subset, or None."""
    if not name:
        return 'empty command name in shell body'
    if name in SHELL_RESERVED or name in ('!', '{', '}'):
        return 'control flow, function definition, or compound command %r is not in the supported shell subset' % name
    if ASSIGNMENT.match(name):
        return 'shell variable assignment %r is not in the supported shell subset' % name
    basename = Path(name).name
    if name in SHELL_WRAPPERS or basename in SHELL_WRAPPERS:
        return 'eval/source/exec/command/env wrapper %r is not in the supported shell subset' % name
    if name in LAUNCHER_WRAPPERS or basename in LAUNCHER_WRAPPERS:
        return 'launcher wrappers such as timeout/xargs (%r) are not in the supported shell subset' % name
    if basename in SHELLS:
        return 'nested shell invocation %r is not in the supported shell subset' % name
    if name in SHELL_STATE_BUILTINS or basename in SHELL_STATE_BUILTINS:
        return 'shell state/control builtin %r (including pipefail reset via set +o pipefail) is not in the supported shell subset' % name
    if _is_shell_script(name, base):
        return 'shell script execution %r is not in the supported shell subset' % name
    return None


def _argument_exec_problem(words, base, depth=0):
    """Inspect argument-position nested command execution such as find -exec/xargs."""
    if depth > 4 or not words or Path(words[0]).name not in ('find', 'gfind'):
        return None
    index = 1
    while index < len(words):
        if words[index] in FIND_EXEC_OPTIONS:
            nested = []
            cursor = index + 1
            while cursor < len(words) and words[cursor] not in (';', '+'):
                nested.append(words[cursor])
                cursor += 1
            if not nested:
                return 'find %s requires a command and is not in the supported shell subset' % words[index]
            problem = _command_word_problem(nested[0], base)
            if problem:
                return problem
            problem = _argument_exec_problem(nested, base, depth + 1)
            if problem:
                return problem
            index = cursor + 1
            continue
        index += 1
    return None


def _validate_simple_pipeline(body, base):
    for stage in _scan_simple_pipeline(body):
        words = [token[1] for token in stage]
        problem = _command_word_problem(words[0], base)
        if problem:
            raise _SimpleShellError(problem)
        problem = _argument_exec_problem(words, base)
        if problem:
            raise _SimpleShellError(problem)


def shell_pipeline_problem(argv, base=None):
    """v2 checks allow direct argv or one bash -o pipefail -c simple command/pipeline."""
    if not argv:
        return None
    if not isinstance(argv, (list, tuple)) or any(not isinstance(item, str) for item in argv):
        return _guard_message('argv must be a non-empty list of strings')
    base = Path(base) if base is not None else Path.cwd()
    first = argv[0]
    if not first:
        return _guard_message('empty executable in argv')
    name = Path(first).name
    if first in ('.', 'source') or name in SHELL_WRAPPERS:
        return _guard_message('eval/source/exec/command/env wrapper invocation is not supported')
    if name in LAUNCHER_WRAPPERS:
        return _guard_message('launcher wrapper %r invocation is not supported' % name)
    if name in SHELLS:
        if name != 'bash':
            return _guard_message('shell %r is not supported; only the exact form bash -o pipefail -c is accepted' % name)
        if len(argv) != 5 or list(argv[1:4]) != ['-o', 'pipefail', '-c']:
            return _guard_message("only the exact shell form 'bash -o pipefail -c <single simple command or pipeline>' is supported; shell scripts, stdin shells, extra options, nested shells, and other shells are rejected")
        try:
            _validate_simple_pipeline(argv[4], base)
        except _SimpleShellError as exc:
            return _guard_message(str(exc))
        return None
    if _is_shell_script(first, base):
        return _guard_message('direct invocation of shell script %r is not supported' % first)
    problem = _argument_exec_problem(list(argv), base)
    if problem:
        return _guard_message(problem)
    return None


def verify_check(result_path, repo, tree, head_value=None, require_pipefail=False):
    """Verify a captured run result against the current tree and optional commit."""
    result_path = Path(result_path)
    result = json.loads(result_path.read_text())
    if require_pipefail:
        argv = result.get('argv')
        if (not isinstance(argv, list) or not argv
                or any(not isinstance(item, str) for item in argv)):
            raise ValueError('Check result argv must be a non-empty list of strings for pipefail verification')
        problem = shell_pipeline_problem(argv, result.get('cwd') or repo)
        if problem:
            raise ValueError(problem)
    if result['exit_code'] != 0 or result['tree_before'] != tree or result['tree_after'] != tree:
        raise ValueError('Failed or stale verification check')
    if head_value is not None and result.get('head') != head_value:
        raise ValueError('Stale verification check commit; re-run checks on the current HEAD')
    if result['output_sha256'] != sha(result_path.parent / 'output.log'):
        raise ValueError('Check output changed')
    return result


def code_tree(repo):
    """Use an alternate index; Git stores objects, but no refs/index are changed."""
    with tempfile.TemporaryDirectory(prefix='workflow-index-') as temp:
        env = os.environ.copy()
        env['GIT_INDEX_FILE'] = str(Path(temp) / 'index')
        # Start with staged files too, including explicitly force-added ignored files.
        real_index = Path(git(repo, 'rev-parse', '--git-path', 'index'))
        if not real_index.is_absolute():
            real_index = Path(repo) / real_index
        if real_index.exists():
            shutil.copyfile(real_index, env['GIT_INDEX_FILE'])
        else:
            git(repo, 'read-tree', 'HEAD', env=env)
        git(repo, 'add', '-A', '--', '.', env=env)
        return git(repo, 'write-tree', env=env)


def outside_repo(repo, out):
    root = Path(git(repo, 'rev-parse', '--show-toplevel')).resolve()
    if Path(out).resolve().is_relative_to(root):
        raise ValueError('Evidence output must be outside the repository')
    return root


def volatile(path):
    """Temp directories are periodically purged; durable records cannot live there."""
    if os.environ.get('PERSONAL_CODING_ALLOW_VOLATILE_RECORD') == '1':
        return False
    resolved = Path(path).resolve()
    roots = {Path('/tmp').resolve(), Path('/var/tmp').resolve(), Path(tempfile.gettempdir()).resolve()}
    return any(root == resolved or root in resolved.parents for root in roots)


def snapshot(repo, base, out):
    repo = outside_repo(repo, out)
    base = git(repo, 'rev-parse', '--verify', base + '^{commit}')
    tree = code_tree(repo)
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    patch = subprocess.check_output(['git', '-C', str(repo), 'diff', '--binary', base, tree, '--'])
    (out / 'review.patch').write_bytes(patch)
    write_json(out / 'snapshot.json', {
        'base': base, 'head': git(repo, 'rev-parse', 'HEAD'), 'tree': tree,
        'patch_sha256': sha(out / 'review.patch'), 'empty': not bool(patch),
        'review_command': ['git', 'diff', '--binary', base, tree, '--'],
    })
    return 0


def run_check(repo, out, argv, require_pipefail=False):
    repo = outside_repo(repo, out)
    if not argv:
        raise ValueError('A command is required after --')
    if require_pipefail:
        problem = shell_pipeline_problem(argv, repo)
        if problem:
            raise ValueError(problem)
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    before = code_tree(repo)
    start = time.time()
    # No shell wrapper: capture the command status rather than tail/tee status.
    with (out / 'output.log').open('wb') as log:
        try:
            process = subprocess.run(argv, cwd=repo, stdout=log, stderr=subprocess.STDOUT)
            status = process.returncode
        except OSError as exc:
            log.write(str(exc).encode())
            status = 127
    after = code_tree(repo)
    write_json(out / 'result.json', {
        'argv': argv, 'cwd': str(repo), 'head': git(repo, 'rev-parse', 'HEAD'),
        'tree_before': before, 'tree_after': after, 'exit_code': status,
        'started_at': start, 'duration_seconds': time.time() - start,
        'output_sha256': sha(out / 'output.log'),
    })
    print(str(out / 'result.json'))
    return status if status >= 0 else 128 - status


def archive(out, files):
    files = [Path(p).resolve() for p in files]
    if not files or len({p.name for p in files}) != len(files) or any(p.name == 'manifest.json' for p in files):
        raise ValueError('Archive needs files with distinct names, excluding manifest.json')
    payload = {p.name: p.read_bytes() for p in files}
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    for name, data in payload.items():
        (out / name).write_bytes(data)
    write_json(out / 'manifest.json', {name: sha(out / name) for name in payload})
    return 0


def verify_archive(out):
    out = Path(out)
    manifest = json.loads((out / 'manifest.json').read_text())
    if not manifest:
        raise ValueError('Empty archive manifest')
    for name, expected in manifest.items():
        if Path(name).name != name or sha(out / name) != expected:
            raise ValueError('Archive hash mismatch: ' + name)
    print('ARCHIVE_HASHES_VALID')
    return 0


def artifact(path):
    return {'path': str(Path(path).resolve()), 'sha256': sha(path)}


def component(args):
    if args.mode == 'degraded' and not args.reason:
        raise ValueError('Degradation requires an observed restriction or absence reason')
    if args.mode != 'degraded' and not args.skill:
        raise ValueError('A component source is required for native/read/reuse modes')
    out = Path(args.out).resolve()
    proof = Path(args.proof).read_bytes()
    if not proof.strip():
        raise ValueError('Execution proof must be nonempty')
    sources = [Path(p).resolve() for p in ([args.skill] if args.skill else []) + args.file]
    data = [(p, p.read_bytes()) for p in sources]
    out.mkdir(parents=True, exist_ok=False)
    (out / 'execution.md').write_bytes(proof)
    captured = []
    for index, (source, content) in enumerate(data):
        target = out / (str(index) + '-' + source.name)
        target.write_bytes(content)
        captured.append({'origin': str(source), 'path': target.name, 'sha256': sha(target)})
    write_json(out / 'component.json', {
        'name': args.name, 'mode': args.mode, 'adaptation': args.adaptation,
        'reason': args.reason, 'sources': captured,
        'evidence': {'path': 'execution.md', 'sha256': sha(out / 'execution.md')},
        'attestation': 'caller-declared; hash capture does not prove execution',
    })
    return 0


def resolve_file(parent, value):
    path = Path(value)
    return path if path.is_absolute() else parent / path


def verify_artifact(parent, value):
    path = resolve_file(parent, value['path'])
    if not path.is_file() or not path.stat().st_size or sha(path) != value['sha256']:
        raise ValueError('Missing, empty or changed evidence: ' + str(path))


def validate(record, repo):
    path = Path(record).resolve()
    parent = path.parent
    task = json.loads(path.read_text())
    independent_required = task.get('independent_required', True)
    if type(independent_required) is not bool:
        raise ValueError('independent_required must be a boolean')
    reason = task.get('independence_reason', '')
    if not independent_required and (not isinstance(reason, str) or not reason.strip()):
        raise ValueError('Limited review requires an independence_reason')
    root = git(repo, 'rev-parse', '--show-toplevel')
    tree = code_tree(root)
    if task['tree'] != tree:
        raise ValueError('Current code tree differs from task evidence')
    if not task['conditions']:
        raise ValueError('At least one observable condition is required')
    for condition in task['conditions']:
        if condition.get('required', True):
            if condition['status'] != 'pass':
                raise ValueError('Required condition is unverified: ' + condition['id'])
            verify_artifact(parent, condition['evidence'])
    if not task['checks']:
        raise ValueError('At least one check record is required')
    for value in task['checks']:
        result_path = resolve_file(parent, value)
        result = json.loads(result_path.read_text())
        if result['exit_code'] != 0 or result['tree_before'] != tree or result['tree_after'] != tree:
            raise ValueError('Failed or stale check: ' + str(result_path))
        if sha(result_path.parent / 'output.log') != result['output_sha256']:
            raise ValueError('Check output hash mismatch')
    # Every triggered component belongs here, including reused or degraded stages.
    if not task['components']:
        raise ValueError('At least one component receipt is required')
    for value in task['components']:
        receipt_path = resolve_file(parent, value)
        receipt = json.loads(receipt_path.read_text())
        if not receipt['name'] or not receipt['adaptation']:
            raise ValueError('Component needs name and adaptation')
        if receipt['mode'] not in ('native', 'read', 'reuse', 'degraded'):
            raise ValueError('Invalid component mode')
        if receipt['mode'] == 'degraded':
            if not receipt['reason']:
                raise ValueError('Degradation requires a reason')
        elif not receipt['sources']:
            raise ValueError('Component needs source hashes')
        for source in receipt['sources']:
            verify_artifact(receipt_path.parent, source)
        verify_artifact(receipt_path.parent, receipt['evidence'])
    reviews = task['reviews']
    for axis in ('standards', 'spec'):
        matching = [r for r in reviews if r['axis'] == axis]
        if len(matching) != 1:
            raise ValueError('Exactly one review required for ' + axis)
        review = matching[0]
        if review['status'] != 'pass' or review['tree'] != tree:
            raise ValueError('Unresolved or stale review: ' + axis)
        if type(review['independent']) is not bool:
            raise ValueError('Review independence must be a boolean')
        if independent_required and review['independent'] is not True:
            raise ValueError('Independent review missing: ' + axis)
        verify_artifact(parent, review['evidence'])
    print('RECORD_VALID: declared evidence checks passed; semantic review remains agent responsibility')
    return 0


def add_evidence_parsers(sub, workflow=None):
    """Build the CLI surface: evidence commands plus workflow ledger commands when the module is given."""
    snap = sub.add_parser('snapshot', help='Capture full worktree diff without touching real index')
    snap.add_argument('--base', required=True,
                      help='Commit-ish the diff starts from; the task start or an explicit baseline, not always HEAD')
    snap.add_argument('--repo', default='.', help='Path to the project repository; needs an existing HEAD')
    snap.add_argument('--out', required=True,
                      help='New directory outside the repository for review.patch and snapshot.json')
    run = sub.add_parser('run', help='Save full output and original exit status')
    run.add_argument('--repo', default='.', help='Path to the project repository; needs an existing HEAD')
    run.add_argument('--out', required=True,
                     help='New directory outside the repository for output.log and result.json')
    run.add_argument('--version', type=int, choices=(1, 2), default=None,
                     help='Explicit workflow contract version for the check; only 2 enables the pipefail '
                          'pipeline guard. Omitted keeps v1 behavior')
    run.add_argument('argv', nargs=argparse.REMAINDER,
                     help='Command with its arguments to wrap, passed after --')
    arc = sub.add_parser('archive', help='Copy selected files to durable evidence with hashes')
    arc.add_argument('--out', required=True,
                     help='New durable directory outside the repository for manifest.json and the copies')
    arc.add_argument('--file', action='append', required=True,
                     help='File to archive; repeat per file, unique names, no whole directories')
    verify = sub.add_parser('verify-archive', help='Verify archived copies and task pointers against the '
                                                    'manifest before deleting sources')
    verify.add_argument('directory', help='Archive directory to re-verify')
    comp = sub.add_parser('component', help='Capture declared component use and source hashes')
    comp.add_argument('--name', required=True, help='Component identity, e.g. the skill name tdd')
    comp.add_argument('--mode', required=True, choices=['native', 'read', 'reuse', 'degraded'],
                      help='native host invocation, read of the source, reuse of prior verification, '
                           'or degraded without the skill')
    comp.add_argument('--skill', help='Path to the component source file; required unless degraded')
    comp.add_argument('--file', action='append', default=[],
                      help='Referenced component file to copy alongside the record; repeatable')
    comp.add_argument('--proof', required=True, help='Execution trace/output, not just a source listing')
    comp.add_argument('--adaptation', required=True, help='Identifier of the adaptation applied, e.g. pc-0.3')
    comp.add_argument('--reason', default='', help='Observed missing capability or limit; required for degraded')
    comp.add_argument('--out', required=True,
                      help='New directory outside the repository for component.json and the copies')
    val = sub.add_parser('validate', help='Check supplied evidence records against current tree')
    val.add_argument('record', help='Path to the task.json record to check')
    val.add_argument('--repo', default='.', help='Path to the project repository the record binds')
    if workflow is not None:
        workflow.add_parsers(sub)


def main():
    workflow_commands = {'plan', 'next', 'finish', 'acceptance', 'stage-complete', 'stage-receipt',
                         'receipt-refile', 'stage-resume', 'operation', 'component-event', 'review-input',
                         'dispatch', 'finding-close', 'retrospective', 'merge-gate'}
    workflow = None
    if (sys.argv[1:2] and sys.argv[1] in workflow_commands) or sys.argv[1:] in (['--help'], ['-h']):
        sys.dont_write_bytecode = True
        import workflow
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    add_evidence_parsers(sub, workflow)
    args = parser.parse_args()
    try:
        if args.command in workflow_commands:
            return workflow.dispatch(args)
        if args.command == 'snapshot':
            return snapshot(args.repo, args.base, args.out)
        if args.command == 'run':
            argv = args.argv[1:] if args.argv[:1] == ['--'] else args.argv
            return run_check(args.repo, args.out, argv, require_pipefail=getattr(args, 'version', None) == 2)
        if args.command == 'archive':
            return archive(args.out, args.file)
        if args.command == 'verify-archive':
            return verify_archive(args.directory)
        if args.command == 'component':
            return component(args)
        if args.command == 'validate':
            return validate(args.record, args.repo)
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError, StopIteration) as exc:
        print('ERROR: ' + str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
