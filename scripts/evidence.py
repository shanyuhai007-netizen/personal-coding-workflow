#!/usr/bin/env python3
"""Local evidence helpers. Records are declarations, not runtime attestations."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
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



TRUSTED_CONFIG_NAME = 'trusted_executables.json'
# Fields only a v2 run result carries; the v1 reading of a result never looks at them.
V2_RESULT_FIELDS = ('version', 'steps', 'repo_root', 'trusted_config', 'stages', 'plan')
TRUSTED_STEP_GUIDANCE = (
    "rewrite each check step as a direct argv list whose argv[0] is an exact absolute path "
    "listed in trusted_executables.json (no command strings, shell interpretation, pipes, "
    "redirection, globbing, variable expansion, or command substitution); commit the reviewed "
    "regular trusted_executables.json at the repository root and migrate old v2 records by "
    "re-running checks with run --version 2; subprogram-internal behavior is outside "
    "this runner's gate"
)


def _trusted_message(detail):
    if not detail.startswith('v2 trusted-executables guard rejected'):
        detail = 'v2 trusted-executables guard rejected: ' + detail
    if 'direct argv' not in detail:
        detail += '; ' + TRUSTED_STEP_GUIDANCE
    if 'fail-closed' not in detail and 'fail closed' not in detail:
        detail += '; fail-closed'
    return detail


def _json_loads_strict(text):
    def pairs_hook(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate JSON key: ' + key)
            result[key] = value
        return result
    return json.loads(text, object_pairs_hook=pairs_hook)


def _is_normalized_absolute_path(value):
    if not isinstance(value, str) or not value:
        return False
    if any(char in value for char in ('\x00', '\n', '\r')):
        return False
    if not value.startswith('/') or value.endswith('/') or '//' in value:
        return False
    return all(part not in ('', '.', '..') for part in value.split('/')[1:])


def _repo_root(repo):
    """Resolve the checked repository root; reject subdirectory --repo paths fail-closed."""
    given = Path(repo)
    try:
        top = subprocess.check_output(
            ['git', '-C', str(given), 'rev-parse', '--show-toplevel'],
            stderr=subprocess.PIPE).decode().strip()
    except (OSError, subprocess.CalledProcessError, UnicodeDecodeError) as exc:
        raise ValueError(_trusted_message(
            'repository path %s is not a readable Git work tree; pass the checked repository root '
            'to --repo so %s is resolved from the repository root (fail-closed): %s'
            % (given, TRUSTED_CONFIG_NAME, exc)))
    root = Path(top).resolve()
    try:
        given_root = given.resolve()
    except OSError as exc:
        raise ValueError(_trusted_message(
            'repository path %s cannot be resolved (fail-closed): %s' % (given, exc)))
    if given_root != root:
        raise ValueError(_trusted_message(
            'repository path %s is not the repository top-level root %s; pass the repository root '
            '(top-level) to --repo and commit %s there (fail-closed)'
            % (given, root, TRUSTED_CONFIG_NAME)))
    return root


def _config_ignored(root):
    res = subprocess.run(
        ['git', '-C', str(root), 'check-ignore', '-q', '--no-index', '--', TRUSTED_CONFIG_NAME],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if res.returncode == 0:
        return True
    if res.returncode == 1:
        return False
    raise ValueError(_trusted_message(
        'git check-ignore could not determine whether %s is ignored (fail-closed)' % TRUSTED_CONFIG_NAME))


def _read_json_text(path, label):
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise ValueError(_trusted_message(
            '%s %s is unreadable (fail-closed): %s' % (label, path, exc)))
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise ValueError(_trusted_message(
            '%s %s is not valid UTF-8 JSON text (fail-closed): %s' % (label, path, exc)))
    if '\x00' in text:
        raise ValueError(_trusted_message(
            '%s %s contains a NUL byte; JSON text must not contain NUL bytes (fail-closed)'
            % (label, path)))
    return text


def load_trusted_config(repo):
    """Load the checked repository root's committed trusted_executables.json fail-closed.

    Returns (trusted, templates, provenance). Provenance binds the canonical repository root
    and the committed HEAD blob/content hashes of the configuration file, which must be the
    same entry in the index and byte-for-byte in the working tree.
    """
    root = _repo_root(repo)
    path = root / TRUSTED_CONFIG_NAME
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        raise ValueError(_trusted_message(
            '%s is missing at repository root %s (fail-closed); add a reviewed regular file at the '
            'repository root, git add it, and commit it' % (TRUSTED_CONFIG_NAME, root)))
    except OSError as exc:
        raise ValueError(_trusted_message(
            '%s is unreadable at repository root %s (fail-closed): %s'
            % (TRUSTED_CONFIG_NAME, root, exc)))
    if stat.S_ISLNK(info.st_mode):
        raise ValueError(_trusted_message(
            '%s at repository root %s is a symbolic link; symlinks are rejected (fail-closed); '
            'replace it with a regular committed file reviewed in the repository'
            % (TRUSTED_CONFIG_NAME, root)))
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(_trusted_message(
            '%s at repository root %s is not a regular file (fail-closed); replace it with a '
            'committed regular file at the repository root' % (TRUSTED_CONFIG_NAME, root)))
    if _config_ignored(root):
        raise ValueError(_trusted_message(
            '%s is ignored by .gitignore or .git/info/exclude (fail-closed); remove the ignore rule, '
            'add and commit the reviewed file at the repository root' % TRUSTED_CONFIG_NAME))
    try:
        tree_raw = subprocess.check_output(
            ['git', '-C', str(root), 'ls-tree', '-z', 'HEAD', '--', TRUSTED_CONFIG_NAME],
            stderr=subprocess.PIPE)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError(_trusted_message(
            'cannot inspect HEAD for committed %s at %s (fail-closed): %s'
            % (TRUSTED_CONFIG_NAME, root, exc)))
    entry = None
    for record in (part for part in tree_raw.split(b'\0') if part):
        meta, _, name = record.partition(b'\t')
        if name == TRUSTED_CONFIG_NAME.encode():
            fields = meta.decode('utf-8', 'replace').split()
            if len(fields) == 3:
                entry = fields
    if entry is None:
        staged = subprocess.run(
            ['git', '-C', str(root), 'ls-files', '--error-unmatch', '--', TRUSTED_CONFIG_NAME],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if staged.returncode == 0:
            raise ValueError(_trusted_message(
                '%s is staged but not committed at HEAD (fail-closed); commit the reviewed file at '
                'the repository root so HEAD blob binding can be verified' % TRUSTED_CONFIG_NAME))
        raise ValueError(_trusted_message(
            '%s is untracked or not committed at HEAD (fail-closed); add and commit the reviewed '
            'regular file at the repository root' % TRUSTED_CONFIG_NAME))
    mode, kind, blob_sha = entry
    if kind != 'blob' or mode not in ('100644', '100755'):
        raise ValueError(_trusted_message(
            '%s HEAD entry is not a committed regular file (mode %s type %s; fail-closed); replace '
            'the symlink/submodule/directory with a regular committed file'
            % (TRUSTED_CONFIG_NAME, mode, kind)))
    try:
        blob_data = subprocess.check_output(
            ['git', '-C', str(root), 'cat-file', 'blob', blob_sha], stderr=subprocess.PIPE)
        disk_data = path.read_bytes()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError(_trusted_message(
            'cannot read committed HEAD blob or working file for %s at %s (fail-closed): %s'
            % (TRUSTED_CONFIG_NAME, root, exc)))
    if disk_data != blob_data:
        raise ValueError(_trusted_message(
            '%s in the working tree differs from the committed HEAD blob (uncommitted or modified '
            'configuration rejected, fail-closed); commit the reviewed configuration change and re-run'
            % TRUSTED_CONFIG_NAME))
    # The index is what the next commit would contain: a staged-only change, deletion or conflict of
    # the committed configuration is unreviewed even while the working file still equals the HEAD blob.
    try:
        index_raw = subprocess.check_output(
            ['git', '-C', str(root), 'ls-files', '-z', '--stage', '--', TRUSTED_CONFIG_NAME],
            stderr=subprocess.PIPE)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError(_trusted_message(
            'cannot inspect the index for %s at %s (fail-closed): %s' % (TRUSTED_CONFIG_NAME, root, exc)))
    staged = [meta.decode('utf-8', 'replace').split()
              for meta, _, name in (record.partition(b'\t') for record in index_raw.split(b'\0') if record)
              if name == TRUSTED_CONFIG_NAME.encode()]
    if not staged:
        raise ValueError(_trusted_message(
            '%s is staged for deletion while still committed at HEAD (fail-closed); restore the index '
            'entry with git restore --staged -- %s before running v2 checks'
            % (TRUSTED_CONFIG_NAME, TRUSTED_CONFIG_NAME)))
    if staged != [[mode, blob_sha, '0']]:
        raise ValueError(_trusted_message(
            '%s has a staged change that is not committed at HEAD (staged modification, mode change '
            'or unresolved conflict; fail-closed); commit the reviewed configuration change and re-run, '
            'or unstage it with git restore --staged -- %s' % (TRUSTED_CONFIG_NAME, TRUSTED_CONFIG_NAME)))
    try:
        text = blob_data.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise ValueError(_trusted_message(
            '%s is not valid UTF-8 JSON text (fail-closed): %s' % (TRUSTED_CONFIG_NAME, exc)))
    if '\x00' in text:
        raise ValueError(_trusted_message(
            '%s contains a NUL byte; the trusted config must be UTF-8 JSON text without NUL bytes '
            '(fail-closed)' % TRUSTED_CONFIG_NAME))
    try:
        config = _json_loads_strict(text)
    except (ValueError, TypeError) as exc:
        raise ValueError(_trusted_message(
            'invalid %s JSON (fail-closed): %s' % (TRUSTED_CONFIG_NAME, exc)))
    if not isinstance(config, dict):
        raise ValueError(_trusted_message('%s must be a JSON object (fail-closed)' % TRUSTED_CONFIG_NAME))
    unknown = sorted(set(config) - {'trusted_executables', 'templates'})
    if unknown:
        raise ValueError(_trusted_message(
            '%s has unknown keys %s (fail-closed)' % (TRUSTED_CONFIG_NAME, ', '.join(unknown))))
    if 'trusted_executables' not in config:
        raise ValueError(_trusted_message(
            '%s must contain a trusted_executables list (fail-closed)' % TRUSTED_CONFIG_NAME))
    executables = config['trusted_executables']
    if not isinstance(executables, list) or not executables:
        raise ValueError(_trusted_message(
            'trusted_executables must be a non-empty list of normalized absolute executable paths (fail-closed)'))
    trusted = set()
    for item in executables:
        if not isinstance(item, str) or not _is_normalized_absolute_path(item):
            raise ValueError(_trusted_message(
                'trusted_executables entry %r must be a normalized absolute executable path (fail-closed)' % (item,)))
        if item in trusted:
            raise ValueError(_trusted_message(
                'trusted_executables contains duplicate entry %r (fail-closed)' % item))
        trusted.add(item)
    templates = {}
    if 'templates' in config:
        raw_templates = config['templates']
        if not isinstance(raw_templates, dict):
            raise ValueError(_trusted_message('templates must be a JSON object of fixed argv arrays (fail-closed)'))
        for name, argv in raw_templates.items():
            if not isinstance(name, str) or not name.strip() or name != name.strip():
                raise ValueError(_trusted_message(
                    'template names must be non-empty strings without padding (fail-closed)'))
            if not isinstance(argv, list) or not argv or any(not isinstance(item, str) for item in argv):
                raise ValueError(_trusted_message(
                    'template %r must be a non-empty fixed argv list of strings (fail-closed)' % name))
            for item in argv:
                if '\x00' in item:
                    raise ValueError(_trusted_message(
                        'template %r contains a NUL byte in its argv; NUL bytes are rejected (fail-closed)'
                        % name))
            if argv[0] not in trusted:
                raise ValueError(_trusted_message(
                    'template %r argv[0] %r must exactly match a trusted_executables entry (fail-closed)'
                    % (name, argv[0])))
            templates[name] = list(argv)
    provenance = {
        'repo_root': str(root),
        'trusted_config': {
            'path': TRUSTED_CONFIG_NAME,
            'blob': blob_sha,
            'sha256': hashlib.sha256(blob_data).hexdigest(),
        },
    }
    return trusted, templates, provenance


def trusted_config_binding(repo):
    """Return repo_root/trusted_config provenance for the committed repository-root config."""
    _, _, provenance = load_trusted_config(repo)
    return provenance


def _validate_argv(argv, trusted, label='argv'):
    if not isinstance(argv, list) or not argv or any(not isinstance(item, str) for item in argv):
        raise ValueError(_trusted_message('%s must be a non-empty argv list of strings' % label))
    for item in argv:
        if '\x00' in item:
            raise ValueError(_trusted_message(
                '%s contains a NUL byte; NUL bytes are not allowed in trusted step argv (fail-closed)'
                % label))
    first = argv[0]
    subject = 'argv[0]' if label == 'argv' else label + ' argv[0]'
    if not first or not first.startswith('/'):
        raise ValueError(_trusted_message(
            '%s %r must be an exact absolute path listed in %s (bare names and relative paths are rejected)'
            % (subject, first, TRUSTED_CONFIG_NAME)))
    if first not in trusted:
        raise ValueError(_trusted_message(
            '%s %r is not listed in %s' % (subject, first, TRUSTED_CONFIG_NAME)))
    return list(argv)


def validate_steps(steps, trusted, label='steps'):
    if not isinstance(steps, list) or not steps:
        raise ValueError(_trusted_message('%s must be a non-empty list of argv steps (fail-closed)' % label))
    validated = []
    for index, step in enumerate(steps, 1):
        if isinstance(step, str):
            raise ValueError(_trusted_message(
                '%s step %d is a command string; command strings are not accepted' % (label, index)))
        if not isinstance(step, list):
            raise ValueError(_trusted_message(
                '%s step %d must be an argv list of strings, not %s' % (label, index, type(step).__name__)))
        validated.append(_validate_argv(step, trusted, '%s step %d' % (label, index)))
    return validated


def _load_argv_file(path, trusted, key, validate):
    path = Path(path)
    text = _read_json_text(path, '%s file' % key)
    try:
        data = _json_loads_strict(text)
    except (ValueError, TypeError) as exc:
        raise ValueError(_trusted_message(
            'invalid %s file JSON %s (fail-closed): %s' % (key, path, exc)))
    if not isinstance(data, dict):
        raise ValueError(_trusted_message(
            '%s file %s must be a JSON object with a %s list (fail-closed)' % (key, path, key)))
    unknown = sorted(set(data) - {key})
    if unknown:
        raise ValueError(_trusted_message(
            '%s file %s has unknown keys %s (fail-closed)' % (key, path, ', '.join(unknown))))
    if key not in data:
        raise ValueError(_trusted_message(
            '%s file %s must contain a %s list (fail-closed)' % (key, path, key)))
    return validate(data[key], trusted)


def load_steps_file(path, trusted):
    return _load_argv_file(path, trusted, 'steps', validate_steps)


# Restricted stage plans (issue #12 phase 1). A stage is a direct argv list or one single-level
# pipeline of argv lists; the runner joins neighbouring segments itself. Shell text, a shell, a
# launcher or an interpreter option would bring interpretation back and hide segments from the
# per-segment record, and a whitelisted path does not bypass these rules.
RESTRICTED_SHELLS = frozenset((
    'sh', 'bash', 'dash', 'ash', 'zsh', 'ksh', 'mksh', 'lksh', 'pdksh', 'ksh93', 'yash', 'rbash',
    'bsh', 'csh', 'tcsh', 'fish', 'elvish', 'xonsh', 'rc'))
RESTRICTED_LAUNCHERS = frozenset((
    'env', 'xargs', 'find', 'nice', 'nohup', 'timeout', 'setsid', 'script', 'strace', 'ltrace',
    'sudo', 'doas', 'su', 'busybox', 'watch', 'parallel', 'time', 'stdbuf', 'flock', 'arch',
    'setpriv', 'runuser', 'pkexec', 'unshare', 'nsenter', 'make', 'gmake', 'cmake', 'ninja',
    'npm', 'npx', 'cargo', 'pip', 'pip3'))
INLINE_PROGRAM_TOOLS = frozenset(('awk', 'gawk', 'mawk', 'nawk', 'sed', 'gsed', 'ex', 'vim', 'nvim'))
# A known list, not a proof: a program that is not named here is not refused by these rules.
RESTRICTED_INTERPRETERS = frozenset((
    'python', 'pythonw', 'pypy', 'perl', 'ruby', 'jruby', 'node', 'nodejs', 'js', 'gjs', 'php', 'php-cgi',
    'lua', 'luajit', 'tclsh', 'wish', 'expect', 'rscript', 'r'))
# The version part of an interpreter name: python3.13t, perl5.38.2 or luajit-2.1.0-beta3.
INTERPRETER_VERSION = re.compile(r'-?\d+(?:[.\-][a-z]*\d[a-z0-9]*)*[a-z]?$')
# A script read from stdin or a file descriptor: in a pipeline the upstream output would run as the program.
FD_SCRIPT_PATHS = ('/dev/stdin', '/dev/fd')
PROC_FD_SCRIPT_PATH = re.compile(r'/proc/[^/]+/(?:task/[^/]+/)?fd(?:/.*)?$')
DEFAULT_RETAIN_BYTES = 65536
TERMINATE_GRACE = 2.0
STAGE_GUIDANCE = (
    "declare each command as its own direct argv stage, or one single-level pipeline as "
    "{\"pipe\": [[\"/abs/exe\", \"arg\"], [\"/abs/exe2\"]]} (run --version 2 --stages file); the "
    "runner joins neighbouring segments itself and never interprets shell text"
)
STREAM_SUFFIXES = ('', '_sha256', '_bytes', '_retained_bytes', '_truncated', '_raw_sha256')
SEGMENT_FIELDS = {'index', 'argv', 'returncode', 'signal', 'pid', 'started_at', 'duration_seconds'} | {
    stream + suffix for stream in ('stdout', 'stderr') for suffix in STREAM_SUFFIXES}
SEGMENT_REQUIRED = SEGMENT_FIELDS - {'started_at', 'duration_seconds'}
PLAN_FIELDS = {'sha256', 'stage_count', 'status', 'failed_stages', 'exit_code'}
STAGE_FIELDS = {'index', 'status', 'exit_code', 'segments'}


def _stage_reject(code, detail):
    return ValueError(_trusted_message(
        'stage plan rejected [%s]: %s; rewrite: %s' % (code, detail, STAGE_GUIDANCE)))


def _interpreter_names(argv0):
    """Names of argv[0] itself and of its link target."""
    names = {os.path.basename(argv0)}
    try:
        names.add(os.path.basename(os.path.realpath(argv0)))
    except (OSError, ValueError):
        pass
    return names


def _interpreter_root(name):
    """The interpreter a program name stands for: case and version are dropped (Rscript, python3.13t).

    python-config or perldoc stay what they are: only the whole name after its version part counts,
    so the rule neither misses Rscript nor catches every program that starts with python. R keeps
    its one-letter name, so r2 (radare2) is not taken for it.
    """
    # Case folding, not lowercasing: lower() leaves the long s (U+017F) as it is, and macOS reads
    # it as s, so BAſH would not be bash under lower().
    name = name.casefold()
    root = INTERPRETER_VERSION.sub('', name)
    return name if len(root) == 1 and len(name) > 1 else root


def _rule_names(program):
    """The names a program answers to under the stage rules: its own basename and that of its link
    target (the whole chain), each read the way an interpreter name is.

    macOS keeps /dev and the system volume case-insensitive, so BASH, Bash and bash are one program
    there, and a link whose own name says nothing (repo/bashlink -> /bin/bash) is known by its target.
    That file system folds by Unicode, so BAſH (long s) is bash there too; every name here is folded
    the same way before it is compared.
    """
    return {_interpreter_root(name) for name in _interpreter_names(program)}


def _is_fd_script_path(path):
    """stdin or a file descriptor of this or another process, as named under /dev or /proc.

    The path is case-folded first: macOS keeps /dev (devfs) case-insensitive, so /DEV/stdin,
    /Dev/fd/0 and /PROC/self/fd/0 are the same files there as their lowercase spellings.
    """
    path = path.casefold()
    return (path in FD_SCRIPT_PATHS or path.startswith('/dev/fd/')
            or PROC_FD_SCRIPT_PATH.fullmatch(path) is not None)


def _decided_path(path):
    """The path as the fd-script rule reads it: normalized, with a leading // read as one /.

    POSIX leaves a pathname that begins with exactly two slashes to the implementation, and
    os.path.normpath keeps that pair: walked upwards, //DEV/stdin never reaches a root. Read as
    one slash it is /DEV/stdin and is refused like every other spelling, and an operand written
    with a leading // that is no fd path is still refused afterwards as not normalized.
    """
    path = os.path.normpath(path)
    return path[1:] if path.startswith('//') else path


def _leads_to_fd_script(path):
    """True when a script operand is an fd path or reaches one through any chain of symbolic links.

    Each link is read as written and checked before its own target is followed, so a link to
    /proc/self/fd/0 is caught even where that path resolves further to whatever stdin is here, and
    a linked directory (repo/dev -> /dev) cannot name the fd path indirectly. A chain that cannot be
    read or that loops is taken as a match: the operand cannot be shown to be an ordinary file.
    The walk always ends: at most 40 links are followed, and upwards it stops at the root whatever
    that root is spelled like.
    """
    if not os.path.isabs(path):
        path = os.path.join(os.getcwd(), path)
    current = _decided_path(path)
    for _ in range(40):
        if _is_fd_script_path(current):
            return True
        component = current
        while True:
            if os.path.islink(component):
                try:
                    target = os.readlink(component)
                except OSError:
                    return True
                rest = current[len(component):]
                current = _decided_path(os.path.join(os.path.dirname(component), target) + rest)
                break
            parent = os.path.dirname(component)
            # dirname('//') is '//', so a fixed root name would walk in place for ever.
            if parent == component:
                return False
            component = parent
    return True


def _shebang_words(argv0):
    """Words of the #! line of argv[0], or None for a binary."""
    try:
        with open(os.path.realpath(argv0), 'rb') as handle:
            line = handle.read(1024)
    except (OSError, ValueError):
        return None
    if not line.startswith(b'#!'):
        return None
    return line[2:].splitlines()[0].decode('utf-8', 'replace').split()


def _validate_segment(argv, trusted, label):
    """One stage segment: a whitelisted program that neither interprets shell text nor hides segments."""
    _validate_argv(argv, trusted, label)
    names = _rule_names(argv[0])
    detail = '%s argv[0] %r' % (label, argv[0])
    if names & RESTRICTED_SHELLS:
        raise _stage_reject('stage-shell-interpreter', detail + (
            ' is a shell interpreter; nested shells, eval/source/exec, heredocs, command/process '
            'substitution, functions and pipefail resets are outside phase 1'))
    if names & RESTRICTED_LAUNCHERS:
        raise _stage_reject('stage-launcher', detail + (
            ' starts other programs or runs build recipes (env, xargs, find, timeout, make, ...)'))
    if names & INLINE_PROGRAM_TOOLS:
        raise _stage_reject('stage-inline-program', detail + (
            ' takes its program text from an argument (awk, sed, vim, ...)'))
    shebang = _shebang_words(argv[0])
    if shebang:
        # The #! interpreter is judged like argv[0] itself: by its link target and case-insensitively,
        # so #!/bin/BASH and #!/repo/bashlink (-> /bin/bash) are shells as much as #!/bin/bash.
        heads = _rule_names(shebang[0])
        if heads & RESTRICTED_SHELLS:
            raise _stage_reject('stage-shell-interpreter', detail + (
                ' is a script whose #! line starts %s' % shebang[0]))
        if heads & (RESTRICTED_LAUNCHERS | INLINE_PROGRAM_TOOLS):
            raise _stage_reject('stage-launcher-shebang', detail + (
                ' is a script whose #! line starts %s' % shebang[0]))
        if len(shebang) > 1:
            raise _stage_reject('stage-shebang-option', detail + (
                ' is a script whose #! line passes options (%s)' % ' '.join(shebang[1:])))
    if names & RESTRICTED_INTERPRETERS:
        # Options are refused outright (clusters such as -Ic can carry -c), and so is a script
        # read from stdin: in a pipeline that would run the upstream output as the script.
        if len(argv) < 2 or argv[1].startswith('-'):
            raise _stage_reject('stage-interpreter-option', detail + (
                ' is an interpreter that takes no options here: write "interpreter /abs/script.py '
                '[args]"; -c, -m, -e, --eval and every other interpreter option are rejected'))
        script = argv[1]
        if _leads_to_fd_script(script):
            raise _stage_reject('stage-stdin-script', detail + (
                ' reads its script from stdin or a file descriptor: %r is, or leads through symbolic '
                'links to, /dev/stdin, /dev/fd/N or /proc/*/fd/N in any spelling' % (script,)))
        if not _is_normalized_absolute_path(script):
            raise _stage_reject('stage-script-path', detail + (
                ' must name its script by an absolute normalized path (/abs/script.py), not %r: the '
                'plan is checked before the run while a relative path would be read from the '
                'repository root at run time' % (script,)))
    return list(argv)


def validate_stages(stages, trusted, label='stages'):
    """Return the normalized plan: [{'argv': [...]}, {'pipe': [[...], [...]]}, ...]."""
    if not isinstance(stages, list) or not stages:
        raise ValueError(_trusted_message(
            '%s must be a non-empty list of stages (fail-closed)' % label))
    validated = []
    for index, stage in enumerate(stages, 1):
        name = '%s stage %d' % (label, index)
        if isinstance(stage, str):
            raise _stage_reject('stage-command-string', (
                '%s is a command string; shell text with pipes, heredocs, $(...) or `...` '
                'substitution, function definitions, eval/source/exec and pipefail resets is not '
                'interpreted' % name))
        if isinstance(stage, list):
            validated.append({'argv': _validate_segment(stage, trusted, name)})
            continue
        if not isinstance(stage, dict) or set(stage) != {'pipe'}:
            raise ValueError(_trusted_message(
                '%s must be an argv list of strings or exactly {"pipe": [argv, ...]}, not %s'
                % (name, type(stage).__name__)))
        pipe = stage['pipe']
        if not isinstance(pipe, list) or len(pipe) < 2:
            raise ValueError(_trusted_message(
                '%s pipe must list at least 2 argv segments; one command is a direct argv stage' % name))
        segments = []
        for position, segment in enumerate(pipe, 1):
            if isinstance(segment, str):
                raise _stage_reject('stage-command-string', (
                    '%s pipe segment %d is a command string; shell text is not interpreted'
                    % (name, position)))
            segments.append(_validate_segment(segment, trusted, '%s pipe segment %d' % (name, position)))
        validated.append({'pipe': segments})
    return validated


def load_stages_file(path, trusted):
    return _load_argv_file(path, trusted, 'stages', validate_stages)


def plan_digest(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def stage_exit_code(returncodes):
    """(exit code, failed segment indexes) of one stage from its statuses in declaration order.

    Every non-zero status fails the stage. The code is the first non-zero status in declaration
    order, which differs from Bash under pipefail (the rightmost non-zero status): the earliest
    failing segment names the cause before a downstream segment reacts to the lost input.
    """
    failed = [index for index, code in enumerate(returncodes, 1) if code != 0]
    if not failed:
        return 0, failed
    status = returncodes[failed[0] - 1]
    return (status if status > 0 else 128 - status), failed


def _verify_run_item(item, position, trusted, result_path, label, noun, allowed, required,
                     validate, has_stdout, allow_nonzero=False):
    """Check one recorded step or segment against the committed trusted config and its log hashes."""
    prefix = '%s %d' % (label, position)
    if isinstance(item, str):
        raise ValueError(_trusted_message(
            '%s is a command string; command strings are not accepted' % prefix))
    if not isinstance(item, dict):
        raise ValueError(_trusted_message('%s must be an object with an argv list' % prefix))
    if 'command' in item:
        raise ValueError(_trusted_message(
            '%s uses a command string; command strings are not accepted' % prefix))
    unknown = sorted(set(item) - allowed)
    if unknown:
        raise ValueError(_trusted_message(
            '%s has unsupported fields: %s' % (prefix, ', '.join(unknown))))
    missing = sorted(required - set(item))
    if missing:
        raise ValueError(_trusted_message('%s missing fields: %s' % (prefix, ', '.join(missing))))
    if 'index' in item and (type(item['index']) is not int or item['index'] != position):
        raise ValueError(_trusted_message('%s index must equal its sequence position' % prefix))
    argv = item.get('argv')
    if not isinstance(argv, list) or not argv or any(not isinstance(part, str) for part in argv):
        raise ValueError(_trusted_message('%s argv must be a non-empty list of strings' % prefix))
    validate(argv, trusted, prefix)
    returncode = item.get('returncode')
    if type(returncode) is not int:
        raise ValueError(_trusted_message('%s returncode must be an integer' % prefix))
    if returncode != 0 and not allow_nonzero:
        raise ValueError('Failed verification %s %d (returncode %d)' % (noun, position, returncode))
    for stream in ('stdout', 'stderr'):
        name = item.get(stream)
        digest = item.get(stream + '_sha256')
        if stream == 'stdout' and not has_stdout:
            # A non-final segment writes into the pipe: none of its stdout fields may claim a stream.
            if any(item.get(stream + suffix) is not None for suffix in STREAM_SUFFIXES):
                raise ValueError(_trusted_message(
                    '%s must not record a stdout file or stdout counts; only the final segment of a '
                    'stage writes stdout (fail-closed)' % prefix))
            continue
        if not isinstance(name, str) or Path(name).name != name or name in ('', '.', '..'):
            raise ValueError('Result %s file name is invalid for %s %d' % (stream, noun, position))
        log_path = result_path.parent / name
        if not log_path.is_file() or not isinstance(digest, str) or sha(log_path) != digest:
            raise ValueError('Check %s changed for %s %d' % (stream, noun, position))
    if 'template' in item and (not isinstance(item['template'], str) or not item['template']):
        raise ValueError(_trusted_message('%s template must be a non-empty string' % prefix))


def _verify_stream(item, prefix, stream, result_path):
    """A recorded stream is complete only when its counts and raw digest match the kept log."""
    log_path = result_path.parent / item[stream]
    size, kept, truncated, raw = (
        item[stream + suffix] for suffix in ('_bytes', '_retained_bytes', '_truncated', '_raw_sha256'))
    if type(size) is not int or size < 0 or type(kept) is not int \
            or not isinstance(truncated, bool) or not isinstance(raw, str):
        raise ValueError(_trusted_message(
            '%s %s byte counts, truncation flag or raw digest are malformed (fail-closed)'
            % (prefix, stream)))
    if truncated:
        raise ValueError(_trusted_message(
            '%s %s is truncated (%d of %d raw bytes kept): the complete output cannot be verified, '
            'so the check does not pass (fail-closed)' % (prefix, stream, kept, size)))
    if kept != size or size != log_path.stat().st_size or raw != item[stream + '_sha256']:
        raise ValueError(_trusted_message(
            '%s %s byte counts or raw digest do not match its complete log (fail-closed)'
            % (prefix, stream)))


def _verify_segment(item, position, argv, trusted, result_path, final, prefix):
    _verify_run_item(item, position, trusted, result_path, prefix + ' segment', 'segment',
                     SEGMENT_FIELDS, SEGMENT_REQUIRED, _validate_segment, final, allow_nonzero=True)
    if item['argv'] != argv:
        raise ValueError(_trusted_message(
            '%s segment %d argv differs from its declared stage (edited or reordered segment, '
            'fail-closed)' % (prefix, position)))
    if item['signal'] != (-item['returncode'] if item['returncode'] < 0 else None):
        raise ValueError(_trusted_message(
            '%s segment %d signal %r does not match its returncode (fail-closed)'
            % (prefix, position, item['signal'])))
    if type(item['pid']) is not int or item['pid'] <= 0:
        raise ValueError(_trusted_message(
            '%s segment %d pid must be a positive integer' % (prefix, position)))
    for stream in ('stderr',) + (('stdout',) if final else ()):
        _verify_stream(item, '%s segment %d' % (prefix, position), stream, result_path)


def _verify_stage_result(result, trusted, result_path, stages=None):
    """Recompute the whole plan from the recorded stages; a stages file, when given, is compared too."""
    recorded = result.get('stages')
    if not isinstance(recorded, list) or not recorded:
        raise ValueError(_trusted_message('v2 stage check result must record a non-empty stages list'))
    if result.get('steps') != []:
        raise ValueError(_trusted_message(
            'v2 stage check result must record an empty steps list; steps and stages cannot be '
            'mixed (fail-closed)'))
    if 'abort' in result:
        raise ValueError(_trusted_message(
            'v2 stage check result records an aborted run (%r), not a finished one (fail-closed)'
            % (result['abort'],)))
    retain = result.get('retain_bytes')
    if type(retain) is not int or retain <= 0:
        raise ValueError(_trusted_message(
            'v2 stage check result retain_bytes must be a positive integer'))
    plan = []
    failed_stages = []
    for position, stage in enumerate(recorded, 1):
        prefix = 'result stage %d' % position
        if not isinstance(stage, dict) or not STAGE_FIELDS <= set(stage) \
                or set(stage) - STAGE_FIELDS - {'argv', 'pipe'} \
                or ('argv' in stage) == ('pipe' in stage):
            raise ValueError(_trusted_message(
                '%s must record exactly index, argv or pipe, status, exit_code and segments' % prefix))
        if type(stage['index']) is not int or stage['index'] != position:
            raise ValueError(_trusted_message(
                '%s index must equal its sequence position (reordered or deleted stage, fail-closed)'
                % prefix))
        shape = 'argv' if 'argv' in stage else 'pipe'
        argvs = [stage[shape]] if shape == 'argv' else stage[shape]
        if not isinstance(argvs, list) or len(argvs) < 1 or (shape == 'pipe' and len(argvs) < 2):
            raise ValueError(_trusted_message(
                '%s pipe must record at least 2 segments (fail-closed)' % prefix))
        try:
            argvs = [_validate_segment(argv, trusted, '%s segment %d' % (prefix, index))
                     for index, argv in enumerate(argvs, 1)]
        except TypeError as exc:
            raise ValueError(_trusted_message('%s holds a malformed segment: %s' % (prefix, exc)))
        plan.append({shape: argvs[0] if shape == 'argv' else argvs})
        status = stage['status']
        if failed_stages:
            # A dependent stage never starts after a failure: it must be recorded as skipped.
            if status != 'skipped' or stage['exit_code'] is not None or stage['segments'] != []:
                raise ValueError(_trusted_message(
                    '%s ran after the failed stage %d or lacks the skipped status (fail-closed)'
                    % (prefix, failed_stages[0])))
            continue
        if status not in ('completed', 'failed'):
            raise ValueError(_trusted_message(
                '%s status %r is not a finished stage (missing, aborted or forged status, fail-closed)'
                % (prefix, status)))
        segments = stage['segments']
        if not isinstance(segments, list) or len(segments) != len(argvs):
            raise ValueError(_trusted_message(
                '%s must record exactly one segment per declared argv' % prefix))
        for index, (segment, argv) in enumerate(zip(segments, argvs), 1):
            _verify_segment(segment, index, argv, trusted, result_path, index == len(argvs), prefix)
        code, _failed = stage_exit_code([segment['returncode'] for segment in segments])
        if stage['exit_code'] != code or status != ('completed' if code == 0 else 'failed'):
            raise ValueError(_trusted_message(
                '%s status %r / exit_code %r do not match its segment statuses (forged success or '
                'changed code, fail-closed)' % (prefix, status, stage['exit_code'])))
        if code:
            failed_stages.append(position)
    exit_code = recorded[failed_stages[0] - 1]['exit_code'] if failed_stages else 0
    recorded_plan = result.get('plan')
    expected = {'sha256': plan_digest(plan), 'stage_count': len(plan),
                'status': 'failed' if failed_stages else 'completed',
                'failed_stages': failed_stages, 'exit_code': exit_code}
    if not isinstance(recorded_plan, dict) or set(recorded_plan) != PLAN_FIELDS:
        raise ValueError(_trusted_message(
            'v2 stage check result must record exactly sha256, stage_count, status, failed_stages '
            'and exit_code (fail-closed)'))
    if recorded_plan != expected or result.get('exit_code') != exit_code:
        raise ValueError(_trusted_message(
            'v2 stage check result plan %r does not match the recorded stages %r (deleted, '
            'reordered, forged or partial result, fail-closed)' % (recorded_plan, expected)))
    if stages is not None and plan != stages:
        raise ValueError(_trusted_message(
            'v2 stage check result differs from the given stages file (deleted, reordered or edited '
            'stage or segment, fail-closed)'))
    if exit_code:
        raise ValueError('Failed stage check: stage %d failed with exit code %d'
                         % (failed_stages[0], exit_code))


def verify_check(result_path, repo, tree, head_value=None, require_trusted=False,
                 stages_file=None):
    """Verify a captured run result against the current tree and optional commit.

    A trusted (v2) result without head_value is compared with the repository's current HEAD.
    """
    result_path = Path(result_path)
    result = json.loads(result_path.read_text())
    if require_trusted:
        trusted, _, provenance = load_trusted_config(repo)
        if not isinstance(result, dict):
            raise ValueError(_trusted_message('v2 check result must be a JSON object'))
        allowed = {'version', 'cwd', 'head', 'tree_before', 'tree_after', 'exit_code',
                   'started_at', 'duration_seconds', 'steps', 'stages', 'plan', 'abort',
                   'retain_bytes', 'repo_root', 'trusted_config'}
        if 'command' in result:
            raise ValueError(_trusted_message(
                'v2 check result uses a command string; command strings are not accepted'))
        unknown = sorted(set(result) - allowed)
        if unknown:
            raise ValueError(_trusted_message(
                'v2 check result has unsupported fields: ' + ', '.join(unknown)))
        if result.get('version') != 2:
            raise ValueError(_trusted_message('v2 check result must record version 2 steps schema'))
        required = {'version', 'cwd', 'head', 'tree_before', 'tree_after', 'exit_code',
                    'started_at', 'duration_seconds', 'steps', 'repo_root', 'trusted_config'}
        missing = sorted(required - set(result))
        if missing:
            raise ValueError(_trusted_message(
                'v2 check result missing fields: ' + ', '.join(missing)))
        if result.get('repo_root') != provenance['repo_root']:
            raise ValueError(_trusted_message(
                'v2 check result repo_root %r does not match checked repository root %r '
                '(stale, changed or forged result, fail-closed)'
                % (result.get('repo_root'), provenance['repo_root'])))
        if result.get('cwd') != provenance['repo_root']:
            raise ValueError(_trusted_message(
                'v2 check result cwd %r does not match repository root %r (fail-closed)'
                % (result.get('cwd'), provenance['repo_root'])))
        if result.get('trusted_config') != provenance['trusted_config']:
            raise ValueError(_trusted_message(
                'v2 check result trusted_config binding %r does not match the committed HEAD %s '
                'blob/content %r (configuration changed, stale or forged result, fail-closed)'
                % (result.get('trusted_config'), TRUSTED_CONFIG_NAME, provenance['trusted_config'])))
        if type(result.get('exit_code')) is not int:
            raise ValueError(_trusted_message('v2 check result exit_code must be an integer'))
        steps = result.get('steps')
        if 'stages' in result or 'plan' in result:
            # The same loader validates a supplied plan file and the run that produced the result.
            stages = None if stages_file is None else load_stages_file(stages_file, trusted)
            _verify_stage_result(result, trusted, result_path, stages)
        else:
            if stages_file is not None:
                raise ValueError(_trusted_message(
                    'a stages file was given but the v2 check result records steps, not a stage plan; '
                    'stages_file is compared with --stages results only (fail-closed)'))
            if not isinstance(steps, list) or not steps:
                raise ValueError(_trusted_message(
                    'v2 check result steps must be a non-empty list of argv steps'))
            allowed_step = {'index', 'argv', 'returncode', 'stdout', 'stderr', 'stdout_sha256',
                            'stderr_sha256', 'started_at', 'duration_seconds', 'template'}
            required_step = {'argv', 'returncode', 'stdout', 'stderr', 'stdout_sha256',
                             'stderr_sha256'}
            for position, step in enumerate(steps, 1):
                _verify_run_item(step, position, trusted, result_path, 'result step', 'step',
                                 allowed_step, required_step, _validate_argv, True)
    elif isinstance(result, dict) and set(result) & set(V2_RESULT_FIELDS):
        # The v1 reading takes extra fields as an ordinary command record and never looks at the
        # steps, so a result shaped as v2 is verified only through the trusted schema above.
        raise ValueError(_trusted_message(
            'v2-shaped check result must record version 2 steps schema and is verified only by the '
            'trusted v2 path'))
    if result['exit_code'] != 0 or result['tree_before'] != tree or result['tree_after'] != tree:
        raise ValueError('Failed or stale verification check')
    if head_value is None and require_trusted:
        # A trusted result is bound to the checked repository's current commit: without an explicit
        # expected commit, a result recorded before a later (even empty) commit is stale.
        try:
            head_value = head(provenance['repo_root'])
        except (OSError, subprocess.CalledProcessError) as exc:
            raise ValueError(_trusted_message(
                'cannot read the current HEAD of %s to bind the v2 check result (fail-closed): %s'
                % (provenance['repo_root'], exc)))
    if head_value is not None and result.get('head') != head_value:
        raise ValueError('Stale verification check commit; re-run checks on the current HEAD')
    if not require_trusted and result['output_sha256'] != sha(result_path.parent / 'output.log'):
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


class _StageAbort(Exception):
    """A stage did not run to completion; its started segments were ended and reaped."""

    def __init__(self, reason, code, signum=None):
        super().__init__(reason)
        self.code = code
        self.signum = signum


class _Cancellation:
    """A cancelling signal is held here and raised only where every started segment is registered.

    The handler never raises: a signal that arrives while a segment is starting, or again while
    another one is being cleaned up, waits for the next check instead of escaping between a
    start and its registration or through the middle of the bounded SIGKILL recovery.
    """

    def __init__(self):
        self.signum = None

    def request(self, signum, _frame):
        if self.signum is None:
            self.signum = signum

    def check(self):
        if self.signum is not None:
            raise _StageAbort('cancelled by signal %d' % self.signum, 128 + self.signum, self.signum)


def _trap_termination(cancel):
    previous = {}
    if threading.current_thread() is threading.main_thread():
        for name in ('SIGINT', 'SIGTERM', 'SIGHUP'):
            number = getattr(signal, name, None)
            try:
                if number is not None:
                    previous[number] = signal.signal(number, cancel.request)
            except (OSError, ValueError):
                pass
    return previous


def _exit_by_signal(signum):
    """Leave with the cancelling signal, never with a status that reads as a finished run."""
    signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)


def _end_group(pgid, grace=TERMINATE_GRACE, taken=False):
    """Terminate what is left of a stage process group: TERM, a bounded wait, then KILL.

    Returns why the group could not be signalled, or None when it is gone or was ended. Cleanup is
    best-effort and never raises: a probe that fails, because the group is gone or may not be
    signalled from here (EPERM is seen on macOS while a leader is being reaped), ends the wait
    instead of failing the run and taking the collected evidence with it. The signals sent never
    depend on an earlier refusal; only a KILL refused after the group took TERM reads as ended:
    macOS skips the members that exited and wait to be reaped, and answers EPERM for such a group
    where Linux answers success or ESRCH. Only a group that refused both TERM and KILL is reported;
    ``taken`` marks a group that already took a signal of this run, such as the TERM that _shutdown
    sends to every group first.
    """
    problem = None
    for signum in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pgid, signum)
        except ProcessLookupError:
            return None
        except OSError as exc:
            if taken and signum is signal.SIGKILL:
                return None
            # The group may still take the next signal: a group that refused TERM takes KILL.
            problem = 'killpg(%d, %d) failed: %s' % (pgid, int(signum), exc)
            continue
        taken = True
        problem = None
        if signum is signal.SIGTERM and grace:
            deadline = time.monotonic() + grace
            while time.monotonic() < deadline:
                try:
                    os.killpg(pgid, 0)
                except OSError:
                    break
                time.sleep(0.01)
    return problem


def _shutdown(processes):
    """End every started segment group within the grace period and reap the direct children.

    Returns the groups that could not be ended; the caller turns those into an abort, so a run
    keeps its evidence and never reads as clean while a managed process may be alive.
    """
    problems = []
    taken = set()
    for process in processes:
        # A leader whose status a judging round already took is signalled by its process group as
        # well (os.killpg; a segment starts a session, so the pgid is the leader pid): its group
        # may still hold background children the segment left, and a group that is gone answers
        # ESRCH, which ends the wait instead of failing the run.
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except OSError:
            pass
        else:
            taken.add(process.pid)
    deadline = time.monotonic() + TERMINATE_GRACE
    for process in processes:
        try:
            process.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            pass
    for process in processes:
        problem = _end_group(process.pid, grace=0.0, taken=process.pid in taken)
        if problem is not None:
            problems.append(problem)
        try:
            process.wait(timeout=TERMINATE_GRACE)
        except subprocess.TimeoutExpired:
            problems.append('segment pid %d still runs after SIGKILL' % process.pid)
    return problems


class _Drain(threading.Thread):
    """Copy one captured stream to a bounded log while the segment runs.

    Every raw byte is counted and digested; the log keeps the first and the last half of the
    retention limit with a marker in between, so the stream never blocks and truncation shows.
    """

    def __init__(self, read_fd, log_path, retain_bytes):
        super().__init__(daemon=True)
        self.read_fd, self.log_path, self.retain_bytes = read_fd, log_path, retain_bytes
        self.total = 0
        self.kept = 0
        self.truncated = False
        self.digest = hashlib.sha256()

    def run(self):
        head_limit = self.retain_bytes - self.retain_bytes // 2
        tail_limit = self.retain_bytes // 2
        head, tail = bytearray(), bytearray()
        with os.fdopen(self.read_fd, 'rb') as source, open(self.log_path, 'wb') as log:
            while True:
                chunk = source.read(65536)
                if not chunk:
                    break
                self.total += len(chunk)
                self.digest.update(chunk)
                room = head_limit - len(head)
                if room > 0:
                    head += chunk[:room]
                # An odd limit of 1 keeps no tail: nothing is appended, so the tail never grows unbounded.
                if tail_limit:
                    tail += chunk
                    if len(tail) > tail_limit:
                        del tail[:-tail_limit]
            self.kept = min(self.total, self.retain_bytes)
            self.truncated = self.total > self.retain_bytes
            log.write(head)
            if self.truncated:
                log.write(b'\n[evidence runner kept the first %d and the last %d of %d raw bytes; '
                          b'the sha256 in result.json covers all raw bytes]\n'
                          % (len(head), len(tail), self.total))
                log.write(tail)
            elif self.total > len(head):
                log.write(tail[len(tail) - (self.total - len(head)):])


def _text_drain(path, text):
    """The stream record of a segment that never started: its log holds only the start error."""
    path.write_bytes(text)
    drain = _Drain(0, path, DEFAULT_RETAIN_BYTES)
    drain.total = drain.kept = len(text)
    drain.digest = hashlib.sha256(text)
    return drain


def _segment_record(index, argv, returncode, pid, stream_drains, started_at, ended_at):
    record = {'index': index, 'argv': list(argv), 'returncode': returncode,
              'signal': -returncode if returncode < 0 else None, 'pid': pid,
              'started_at': started_at, 'duration_seconds': ended_at - started_at}
    for stream in ('stdout', 'stderr'):
        drain = stream_drains.get(stream)
        if drain is None:
            # A non-final segment writes into the pipe; its stdout is not captured.
            record.update({stream: None, **{stream + suffix: None for suffix in STREAM_SUFFIXES}})
            continue
        record.update({
            stream: drain.log_path.name, stream + '_sha256': sha(drain.log_path),
            stream + '_bytes': drain.total, stream + '_retained_bytes': drain.kept,
            stream + '_truncated': drain.truncated,
            stream + '_raw_sha256': drain.digest.hexdigest()})
    return record


def _worsen(abort, reason, code=125):
    """Abort with a reason and its code; an abort already held keeps its own reason first.

    A group that could not be ended or a stream still open raises any earlier code to 125: a
    managed process may be alive, so a timeout or a start failure alone must not name the result.
    A start failure only sets 127 when nothing ended the stage before it, and a cancelling signal is
    kept so the runner still exits by it.
    """
    if abort is None:
        return _StageAbort(reason, code)
    return _StageAbort('%s; %s' % (abort, reason), 125 if code == 125 else abort.code, abort.signum)


def _run_stage(repo, out, position, argvs, retain_bytes, deadline, timeout, cancel):
    """Start the segments of one stage with direct exec; neighbours share one pipe and no shell.

    Returns (segment records, abort or None). Ordinary non-zero statuses are all collected before
    the stage is judged and no segment is killed at a first non-zero one; only a start failure,
    the deadline or a cancelling signal ends segments early. The limit is the limit of the whole
    plan: no segment starts once it passed. Each round of the wait reads the limit and a
    cancelling signal first and takes the statuses of the segments that already exited next, and a
    limit that passed or a signal that is held aborts only a stage with a segment still running
    after that, whatever it does before the cleanup takes its status. A stage whose segments the
    reap of that round finds exited is recorded by their statuses, even though the limit passed or
    the signal arrived after the previous round. A stage whose every segment ended is recorded
    by its statuses; a cancelling signal seen afterwards does not change that stage's record.
    The next stage, if its turn comes after the signal, reads the cancellation before starting
    any segment and is recorded aborted with a 127 placeholder (stages after it are skipped);
    when no stage follows, the signal only ends the runner. Inside a stage the signal is read
    before the limit; at a stage boundary _run_stage_plan checks the limit first, so when every
    earlier stage exited 0 and the limit has passed while a signal is held at the same time the
    next stage is recorded skipped as timed out (plan 124) while the runner still exits by the
    held signal; when an earlier stage failed or the plan already aborted, that failure or abort
    and its exit code stand instead. A cancelling signal is raised by cancel.check() inside the
    try, so the shutdown below always holds every started segment and is itself never
    interrupted: a signal that arrives meanwhile waits for the next check. A cleanup problem or
    a drain still alive after an escaped exception stays attached to that exception and is
    merged after its runner-error reason.
    """
    started, drains, clocks, ended, groups_ended = [], [], [], set(), set()
    live_drains = []
    abort = None
    failure = None
    problems = []
    read_fd = None
    last = len(argvs) - 1

    def close_unstarted(*fds):
        """Close every pipe end the parent still holds for a segment that will not start.

        The read end kept as the stdin of the next segment and the ends of a pipe cut short by a
        failed start belong to the parent alone; an end handed to a drain thread is never closed.
        """
        nonlocal read_fd
        for fd in (read_fd, *fds):
            if fd is not None:
                os.close(fd)
        read_fd = None

    def take_statuses(end_groups):
        """Reap the segments that exited since the last round and end the groups they left.

        A round that judges a passed limit or a held signal only takes the statuses: the groups
        are then ended by the one shutdown below, which shares a single grace period.
        """
        for index, process in enumerate(started):
            if index not in ended and process.poll() is not None:
                ended.add(index)
                if end_groups:
                    # A finished leader may leave background children holding pipe ends: end its group now.
                    groups_ended.add(index)
                    problem = _end_group(process.pid)
                    if problem is not None:
                        problems.append(problem)

    try:
        for index, argv in enumerate(argvs):
            cancel.check()
            if deadline is not None and time.monotonic() >= deadline:
                raise _StageAbort('timed out: the %s second limit passed' % timeout, 124)
            final = index == last
            prefix = 'stage-%d.seg-%d' % (position, index + 1)
            next_read = next_write = out_read = out_write = err_read = err_write = None
            try:
                if not final:
                    next_read, next_write = os.pipe()
                if final:
                    out_read, out_write = os.pipe()
                err_read, err_write = os.pipe()
            except OSError as exc:
                failure = exc
                close_unstarted(err_read, err_write, out_read, out_write, next_read, next_write)
                break
            except BaseException:
                close_unstarted(err_read, err_write, out_read, out_write, next_read, next_write)
                raise
            clocks.append(time.time())
            try:
                process = subprocess.Popen(
                    argv, cwd=repo,
                    stdin=read_fd if read_fd is not None else subprocess.DEVNULL,
                    stdout=out_write if final else next_write, stderr=err_write,
                    shell=False, executable=argv[0], start_new_session=True)
            except OSError as exc:
                failure = exc
                close_unstarted(err_read, err_write, out_read, out_write, next_read, next_write)
                break
            except BaseException:
                close_unstarted(err_read, err_write, out_read, out_write, next_read, next_write)
                raise
            # The parent keeps no end of a segment pipe, so a closed reader reaches its writer as EPIPE.
            for fd in (read_fd, err_write, out_write, next_write):
                if fd is not None:
                    os.close(fd)
            read_fd = next_read
            stream_drains = {'stderr': _Drain(err_read, out / (prefix + '.stderr.log'), retain_bytes)}
            if final:
                stream_drains['stdout'] = _Drain(out_read, out / (prefix + '.stdout.log'), retain_bytes)
            # Register the process before starting its drains: a drain that fails to start still
            # leaves this running segment to end and reap, and its unhanded read end to close.
            started.append(process)
            try:
                for drain in stream_drains.values():
                    drain.start()
                    live_drains.append(drain)
            except BaseException:
                for drain in stream_drains.values():
                    if drain in live_drains:
                        continue
                    if drain.ident is not None:
                        # The drain did start and its run owns the read end.
                        live_drains.append(drain)
                    else:
                        os.close(drain.read_fd)
                raise
            drains.append(stream_drains)
        while failure is None and any(process.returncode is None for process in started):
            # The limit and a cancelling signal are read before the statuses of this round, so a
            # segment found running below ran after the limit passed or after the signal arrived.
            pending = None
            try:
                cancel.check()
            except _StageAbort as seen:
                pending = seen
            if pending is None and deadline is not None and time.monotonic() >= deadline:
                pending = _StageAbort('timed out: the %s second limit passed' % timeout, 124)
            # Every round takes the statuses of the segments that already exited before anything is
            # judged, so a stage that ended is never aborted by a deadline or signal seen afterwards.
            take_statuses(end_groups=pending is None)
            if len(ended) == len(started):
                break
            if pending is not None:
                # A segment still runs after the limit passed or after the signal arrived: the stage
                # is aborted, and the cleanup ends it and records the status it ends with.
                raise pending
            time.sleep(0.005)
    except _StageAbort as exc:
        abort = exc
        close_unstarted()
    except BaseException as exc:
        cleanup_problems = _shutdown(
            [process for index, process in enumerate(started) if index not in groups_ended])
        close_unstarted()
        for drain in live_drains:
            drain.join(5)
        cleanup_reasons = []
        if any(drain.is_alive() for drain in live_drains):
            cleanup_reasons.append('a captured stream stayed open after every segment ended: a program '
                                   'left the managed process group')
        if cleanup_problems:
            cleanup_reasons.append('a segment process group could not be ended: '
                                   + '; '.join(cleanup_problems))
        if cleanup_reasons:
            # The plan turns the exception into a 125 runner error; keep cleanup facts with it.
            try:
                exc._stage_cleanup_reasons = cleanup_reasons
            except (AttributeError, TypeError):
                pass
        raise
    # Leaders whose group was ended in the loop are left alone; the rest are ended now, within
    # one shared grace period.
    problems += _shutdown([process for index, process in enumerate(started) if index not in groups_ended])
    every_drain = [drain for stream_drains in drains for drain in stream_drains.values()]
    for drain in every_drain:
        drain.join(5)
    # A problem found while ending the segments is never dropped in favour of the abort that led
    # here: the reason keeps both, and the code says a managed process may still be alive (125).
    if any(drain.is_alive() for drain in every_drain):
        abort = _worsen(abort, 'a captured stream stayed open after every segment ended: a program '
                               'left the managed process group')
    if problems:
        abort = _worsen(abort, 'a segment process group could not be ended: ' + '; '.join(problems))
    ended_at = time.time()
    if failure is not None:
        abort = _worsen(abort, 'segment %d could not start: %s' % (len(started) + 1, failure), 127)
    clocks.extend([ended_at] * (len(argvs) - len(clocks)))
    records = []
    for index, argv in enumerate(argvs):
        if index < len(started):
            process = started[index]
            # A leader that outlived SIGKILL has no status; its pid stays on record with 127.
            code = 127 if process.returncode is None else process.returncode
            records.append(_segment_record(index + 1, argv, code, process.pid,
                                           drains[index], clocks[index], ended_at))
        else:
            # A segment the stage never reached records 127 without a pid; its log says why.
            name = 'stage-%d.seg-%d.stderr.log' % (position, index + 1)
            why = ('could not start: %s' % failure if index == len(started) and failure is not None
                   else 'never started: %s' % abort)
            records.append(_segment_record(
                index + 1, argv, 127, None,
                {'stderr': _text_drain(out / name, ('[evidence runner] segment %d %s\n' % (index + 1, why)).encode())},
                clocks[index], ended_at))
    return records, abort


def _run_stage_plan(repo, out, plan, timeout, retain_bytes, cancel):
    """Run the stages in declaration order; a stage starts only when every earlier one exited 0.

    Returns (stage records, plan summary fields, abort or None). An aborted stage carries the
    statuses of the segments that started and is not a failed stage: failed_stages lists only the
    stages that ran to a non-zero end, so it is empty for every aborted plan. The limit is the
    limit of the whole plan: a stage whose turn comes after it passed never starts, is recorded as
    skipped and, when every earlier stage exited 0 and the plan has not already aborted, ends the
    plan as an abort of 124. A failed stage keeps its own status and exit code when the limit
    passes after it: the stages that follow it are skipped as its dependents, and the plan stays
    failed with that code instead of turning into the abort of 124; a plan that already aborted
    likewise keeps its abort and exit code. At a stage boundary the limit is checked before
    cancellation is read: when both are due and no earlier stage failed and the plan has not
    already aborted, the next stage is recorded skipped with exit_code None and segments [], the
    plan aborts as timed out with 124, and the runner still exits by the held cancelling signal;
    when an earlier stage failed or the plan already aborted, that failure or abort and its exit
    code stand and the next stage is recorded skipped while the runner still exits by the held
    cancelling signal.
    """
    started_at = time.monotonic()
    deadline = None if timeout is None else started_at + timeout
    records = []
    abort = None
    for position, stage in enumerate(plan, 1):
        shape = 'argv' if 'argv' in stage else 'pipe'
        argvs = [stage['argv']] if shape == 'argv' else stage['pipe']
        record = {'index': position, shape: [list(argv) for argv in argvs] if shape == 'pipe'
                  else list(argvs[0])}
        if (abort is None and deadline is not None and time.monotonic() >= deadline
                and (not records or records[-1]['exit_code'] == 0)):
            # The turn of this stage came after the limit passed: nothing of it starts.
            abort = _StageAbort('timed out: the %s second limit passed' % timeout, 124)
        if abort is not None or (records and records[-1]['exit_code'] != 0):
            # A dependent of an aborted or failed stage never starts.
            record.update({'status': 'skipped', 'exit_code': None, 'segments': []})
        else:
            try:
                segments, abort = _run_stage(repo, out, position, argvs, retain_bytes, deadline, timeout, cancel)
            except Exception as exc:
                # _run_stage ended its groups before anything escaped it: the run keeps the evidence
                # collected so far and ends as an aborted plan instead of an uncaught error.
                reason = 'runner error in stage %d: %r' % (position, exc)
                cleanup_reasons = getattr(exc, '_stage_cleanup_reasons', None)
                if cleanup_reasons:
                    reason = '%s; %s' % (reason, '; '.join(cleanup_reasons))
                segments, abort = [], _StageAbort(reason, 125)
            if abort is not None:
                record.update({'status': 'aborted', 'exit_code': None, 'segments': segments})
            else:
                code, _failed = stage_exit_code([segment['returncode'] for segment in segments])
                record.update({'status': 'completed' if code == 0 else 'failed',
                               'exit_code': code, 'segments': segments})
        records.append(record)
    failed = [record['index'] for record in records if record['status'] == 'failed']
    status = 'aborted' if abort is not None else ('failed' if failed else 'completed')
    exit_code = abort.code if abort is not None else (
        records[failed[0] - 1]['exit_code'] if failed else 0)
    summary = {'sha256': plan_digest(plan), 'stage_count': len(plan), 'status': status,
               'failed_stages': failed, 'exit_code': exit_code}
    return records, summary, abort


def _run_trusted_steps(repo, out, plan, provenance, stages=None, timeout=None, retain_bytes=None):
    repo = outside_repo(repo, out)
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    cancel = _Cancellation()
    previous = _trap_termination(cancel) if stages is not None else {}
    try:
        before = code_tree(repo)
        overall_start = time.time()
        if stages is not None:
            results, summary, abort = _run_stage_plan(repo, out, stages, timeout, retain_bytes, cancel)
            overall_exit = summary['exit_code']
            record = {'steps': [], 'retain_bytes': retain_bytes, 'plan': summary, 'stages': results}
            if abort is not None:
                record['abort'] = {'reason': str(abort), 'signal': abort.signum}
                print('stage plan aborted: %s' % abort, file=sys.stderr)
        else:
            results = []
            overall_exit = 0
            for index, item in enumerate(plan, 1):
                argv = item['argv']
                stdout_name = 'step-%d.stdout.log' % index
                stderr_name = 'step-%d.stderr.log' % index
                stdout_path = out / stdout_name
                stderr_path = out / stderr_name
                started = time.time()
                status = 0
                # Direct exec of the configured absolute path: no shell, no PATH lookup.
                with stdout_path.open('wb') as stdout_log, stderr_path.open('wb') as stderr_log:
                    try:
                        process = subprocess.run(argv, cwd=repo, stdout=stdout_log, stderr=stderr_log,
                                                 shell=False, executable=argv[0])
                        status = process.returncode
                    except OSError as exc:
                        stderr_log.write(str(exc).encode())
                        status = 127
                entry = {
                    'index': index, 'argv': argv, 'returncode': status,
                    'stdout': stdout_name, 'stderr': stderr_name,
                    'stdout_sha256': sha(stdout_path), 'stderr_sha256': sha(stderr_path),
                    'started_at': started, 'duration_seconds': time.time() - started,
                }
                if item.get('template') is not None:
                    entry['template'] = item['template']
                results.append(entry)
                if overall_exit == 0 and status != 0:
                    overall_exit = status
            record = {'steps': results}
        after = code_tree(repo)
        write_json(out / 'result.json', {
            'version': 2, 'cwd': str(repo), 'head': git(repo, 'rev-parse', 'HEAD'),
            'repo_root': provenance['repo_root'],
            'trusted_config': provenance['trusted_config'],
            'tree_before': before, 'tree_after': after, 'exit_code': overall_exit,
            'started_at': overall_start, 'duration_seconds': time.time() - overall_start,
            **record,
        })
        print(str(out / 'result.json'))
        # A signal that ended a segment, or one that arrived after the last segment had ended, is
        # honoured once the result is written: the record stands and the exit status reports the cancel.
        signum = (abort.signum if abort is not None and abort.signum is not None
                  else cancel.signum) if stages is not None else None
        if signum is not None:
            _exit_by_signal(signum)
        return overall_exit if overall_exit >= 0 else 128 - overall_exit
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)
        raise
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def run_check(repo, out, argv=None, require_trusted=False, steps_file=None, template=None,
              stages_file=None, timeout=None, retain_bytes=None):
    if not require_trusted:
        if steps_file is not None or template is not None or stages_file is not None \
                or timeout is not None or retain_bytes is not None:
            raise ValueError(
                '--steps, --template, --stages, --timeout and --retain-bytes require --version 2')
        repo = outside_repo(repo, out)
        if not argv:
            raise ValueError('A command is required after --')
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
    argv = list(argv or [])
    sources = [bool(argv), steps_file is not None, template is not None, stages_file is not None]
    if sum(sources) != 1:
        raise ValueError(_trusted_message(
            'v2 run requires exactly one of: direct argv after --, --steps <file>, '
            '--template <name>, or --stages <file>'))
    if timeout is not None and (stages_file is None or isinstance(timeout, bool)
                                or not isinstance(timeout, (int, float)) or not 0 < timeout < float('inf')):
        raise ValueError(_trusted_message(
            '--timeout requires --stages and a positive finite number of seconds'))
    if retain_bytes is not None and (stages_file is None or type(retain_bytes) is not int
                                     or retain_bytes <= 0):
        raise ValueError(_trusted_message(
            '--retain-bytes requires --stages and a positive whole number of bytes'))
    trusted, templates, provenance = load_trusted_config(repo)
    if template is not None:
        if not isinstance(template, str) or template not in templates:
            raise ValueError(_trusted_message(
                'template %r is not defined in %s' % (template, TRUSTED_CONFIG_NAME)))
        plan = [{'argv': list(templates[template]), 'template': template}]
    elif steps_file is not None:
        plan = [{'argv': argv_step} for argv_step in load_steps_file(steps_file, trusted)]
    elif stages_file is not None:
        # The whole plan is validated before any stage starts or the output directory exists.
        stages = load_stages_file(stages_file, trusted)
        return _run_trusted_steps(
            repo, out, [], provenance, stages=stages, timeout=timeout,
            retain_bytes=DEFAULT_RETAIN_BYTES if retain_bytes is None else retain_bytes)
    else:
        plan = [{'argv': _validate_argv(argv, trusted, 'argv')}]
    return _run_trusted_steps(repo, out, plan, provenance)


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


STATE_ENV = 'PERSONAL_CODING_STATE_ROOT'
DEFAULT_SKILLS_DIRS = ('.zcode/skills', '.agents/skills')
LIGHT_DECLARATIONS = ('no-formal-decision', 'no-nontrivial-design', 'no-risk-trigger', 'single-work-unit')
LIGHT_TRIGGER_FACTS = ('formal_decision', 'nontrivial', 'multi_unit', 'performance', 'business_unknown',
                       'unfamiliar_api', 'interaction', 'visual_change', 'ui', 'react')


def state_root():
    value = os.environ.get(STATE_ENV)
    return Path(value).expanduser() if value else Path.home() / '.local/state/personal-coding'


def tool_fingerprint():
    """Version label and short fingerprint of the installed tool plus its rule source."""
    scripts = Path(__file__).resolve().parent
    version = scripts.parent / 'VERSION'
    label = version.read_text().strip() if version.is_file() else 'source'
    parts = [label] + [hashlib.sha256((scripts / name).read_bytes()).hexdigest()
                       for name in ('workflow_rules.json', 'evidence.py', 'workflow.py')]
    return label, hashlib.sha256('\n'.join(parts).encode()).hexdigest()[:16]


def hit_components(stages):
    """Component obligations of the stages still owed: name -> required somewhere."""
    import workflow
    hits = {}
    for stage in stages:
        if stage.get('status') == 'passed':
            continue
        for obligation in workflow.obligations_of(stage):
            if obligation['type'] == 'component':
                hits[obligation['id']] = hits.get(obligation['id'], False) or obligation['required']
    return hits


def registration_hint(item):
    """What unblocks a component doctor reports: the canonical copy to register, or an install."""
    if not item['path']:
        return 'install it, or install it and register its canonical path'
    if item['status'] == 'registered_missing':
        return 're-register the canonical path in component_sources'
    return 'register its canonical path in component_sources: ' + item['path']


def doctor(args):
    """Read-only capability pre-check: hit components, canonical paths, hashes; blocks on required gaps."""
    # This command imports the ledger module; bytecode written next to it would be an unmanaged
    # file in an installation, so doctor never writes any.
    sys.dont_write_bytecode = True
    import workflow
    if bool(args.facts) == bool(args.record):
        raise ValueError('Pass exactly one of --facts (before planning) or --record (stages still owed)')
    if args.record:
        task = workflow.load(args.record)
        stages, sources = task['stages'], task.get('component_sources', {})
    else:
        source = json.loads(Path(args.facts).read_text())
        stages = workflow.compile_stages(source['facts'], json.loads((Path(__file__).with_name(
            'workflow_rules.json')).read_text()))
        sources = source.get('component_sources', {})
    if type(sources) is not dict:
        raise ValueError('component_sources must be an object mapping each component name to a source path')
    dirs = ([Path(value).expanduser().resolve() for value in args.skills_dir] if args.skills_dir
            else [Path.home() / part for part in DEFAULT_SKILLS_DIRS])
    host = socket.gethostname()
    label, fingerprint = tool_fingerprint()
    cache_dir = (Path(args.cache_dir).expanduser() if args.cache_dir
                 else state_root() / 'capabilities' / (host + '-' + fingerprint))
    cache_path = cache_dir / 'capabilities.json'
    try:
        cache = json.loads(cache_path.read_text())
    except (OSError, ValueError):
        cache = {}
    # A cache that is not the shape this tool writes proves no hit; it is rebuilt below.
    if (not isinstance(cache, dict) or not isinstance(cache.get('components'), dict)
            or not all(isinstance(entry, dict) for entry in cache['components'].values())):
        cache = {}
    if cache.get('skills_dirs') != [str(value) for value in dirs]:
        cache = {'skills_dirs': [str(value) for value in dirs], 'components': {}}
    components, hit, miss = {}, 0, 0
    for name in sorted(hit_components(stages)):
        required = hit_components(stages)[name]
        registered = sources.get(name)
        canonical = [directory / name / 'SKILL.md' for directory in dirs]
        # A registered source that cannot stand for a component (a workflow document, a copy of
        # one, an arbitrary file) is never used, even when its path exists; a canonical copy that
        # is not registered is reported, so the ledger commands that need the registration agree.
        # The rule binds records of the current rules only: one of the released rules keeps the
        # registration it was written with (item 140 ruling), as the ledger commands do.
        legacy = bool(args.record) and workflow.released(task)
        problem = workflow.component_source_problem(name, registered) if registered and not legacy else None
        usable = bool(registered) and not problem and Path(registered).expanduser().is_file()
        found = next((candidate for candidate in ([Path(registered).expanduser()] if usable else [])
                      + canonical if candidate.is_file()), None)
        if usable:
            status = 'available'
        elif problem:
            status = 'not_component'
        elif registered:
            status = 'registered_missing' if found else 'unavailable'
        else:
            status = 'unregistered' if found else 'unavailable'
        entry = cache['components'].get(name)
        current = {'path': str(found) if found else None}
        if found:
            info = found.stat()
            current.update(size=info.st_size, mtime_ns=info.st_mtime_ns)
        # The file is hashed on every read: a cached digest stands only for content that still hashes to
        # it. A same-length rewrite that restored mtime, or an entry carrying another, degenerate or
        # malformed digest, is a miss that reports what the file holds now and corrects the cache.
        digest = sha(found) if found else None
        if (entry and all(entry.get(key) == value for key, value in current.items())
                and entry.get('sha256') == digest):
            hit += 1
        else:
            cache['components'][name] = {**current, 'sha256': digest}
            miss += 1
        components[name] = {'required': required, 'status': status, 'path': str(found) if found else None,
                            'registered': registered or None, 'sha256': digest,
                            'canonical': [str(value) for value in canonical], 'problem': problem}
    cache_dir.mkdir(parents=True, exist_ok=True)
    write_json(cache_path, cache)
    blocked = sorted(name for name, item in components.items() if item['required'] and item['status'] != 'available')
    report = {'host': host, 'tool': label, 'fingerprint': fingerprint, 'cache': {
        'path': str(cache_path), 'hit': hit, 'miss': miss}, 'components': components, 'blocked': blocked,
        'attestation': 'read-only pre-check of declared sources; a present source does not prove host invocation'}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print('doctor: host %s | tool %s (%s) | cache %s | cached %d / hashed %d' % (
            host, label, fingerprint, cache_path, hit, miss))
        for name, item in components.items():
            kind = 'required' if item['required'] else 'optional'
            if item['sha256']:
                detail = item['path'] + ' sha256=' + item['sha256']
            elif item['status'] == 'not_component':
                detail = 'registered source ' + item['problem'] + ('; canonical copy at ' + item['path']
                                                                   if item['path'] else
                                                                   '; not found under: ' + ', '.join(item['canonical']))
            elif item['status'] == 'unregistered':
                detail = 'found at the canonical path but not registered: ' + item['path']
            else:
                detail = 'not registered and not found under: ' + ', '.join(item['canonical'])
            print('%s %s %s %s' % (name, kind, item['status'], detail))
        if not components:
            print('no component obligations hit by the pending stages')
    if blocked:
        hints = ['%s (%s; %s)' % (name, components[name]['status'], registration_hint(components[name]))
                 for name in blocked]
        print('BLOCKED: missing required component source before dispatch: ' + '; '.join(hints),
              file=sys.stderr if args.json else sys.stdout)
        return 2
    return 0


def lightweight_check(args):
    """Re-judge the lightweight criteria on the actual diff; eligibility never grants merge rights."""
    root = outside_repo(args.repo, args.out)
    base = git(root, 'rev-parse', '--verify', args.base + '^{commit}')
    if not is_ancestor(root, base):
        raise ValueError('Base is not an ancestor of HEAD; pass the task start or an explicit baseline')
    out = Path(args.out).resolve()
    if out.exists():
        raise ValueError('Record already exists; keep every re-judgement as a new file')
    tree = code_tree(root)
    files = git(root, 'diff', '--name-only', base, tree, '--').splitlines()
    problems = []
    if len(files) != 1:
        problems.append('single file: %d files changed since base %s' % (len(files), base))
    undeclared = [name for name in LIGHT_DECLARATIONS if name not in args.declare]
    if undeclared:
        problems.append('undeclared criteria (pass --declare for each one that holds): ' + ', '.join(undeclared))
    triggers = []
    if args.facts:
        document = json.loads(Path(args.facts).read_text())
        facts = document.get('facts') if isinstance(document, dict) else None
        if not isinstance(facts, dict) or not all(isinstance(fact, dict) for fact in facts.values()):
            raise ValueError('--facts must hold a JSON object whose "facts" maps each fact name to an '
                             'object with a value; pass the file the plan was made from')
        triggers = [name for name in LIGHT_TRIGGER_FACTS if facts.get(name, {}).get('value') is True]
        if triggers:
            problems.append('facts trigger the full path: ' + ', '.join(triggers))
    if not args.check:
        problems.append('existing checks must directly verify the change; pass at least one --check run result')
    checks = [artifact(path) for path in args.check]
    for path in args.check:
        result = json.loads(Path(path).read_text())
        if type(result) is not dict:
            raise ValueError('Check result must be a JSON object: ' + str(path))
        if result.get('version') == 2:
            # A v2 result only means something through the trusted schema, and it binds the commit.
            verify_check(path, root, tree, head_value=head(root), require_trusted=True)
        else:
            verify_check(path, root, tree)
    record = {'status': 'lightweight_eligible' if not problems else 'full_path_required',
              'base': base, 'head': head(root), 'tree': tree, 'files': files, 'checks': checks,
              'declarations': list(args.declare), 'fact_triggers': triggers, 'problems': problems,
              'notice': 'lightweight eligibility never grants merge rights; a pilot PR still needs the '
                        'records and merge checks it demands',
              'at': time.time(), 'attestation': 'declarations are caller-declared; the diff and checks are recomputed'}
    out.parent.mkdir(parents=True, exist_ok=True)
    write_json(out, record)
    print(json.dumps(record, ensure_ascii=False, indent=2))
    if problems:
        raise ValueError('Lightweight criteria not met; switch to the full path (facts, plan, receipts) and '
                         'reuse completed checks: ' + '; '.join(problems))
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
                     help='New directory outside the repository for output.log and result.json '
                          '(v2 writes per-step stdout/stderr logs and result.json)')
    run.add_argument('--version', type=int, choices=(1, 2), default=None,
                     help='Explicit workflow contract version for the check; only 2 enables v2 direct-exec '
                          'argv steps validated against repo trusted_executables.json. Omitted keeps v1 behavior')
    run.add_argument('--steps',
                     help='v2 JSON steps file {"steps": [["/abs/executable", "arg"], ...]}; each step is an '
                          'independent argv list validated against repo trusted_executables.json (v2 only)')
    run.add_argument('--template',
                     help='v2 fixed template name defined in repo trusted_executables.json; fixed argv array '
                          'without variable expansion, cannot be combined with --steps or argv (v2 only)')
    run.add_argument('--stages',
                     help='v2 JSON stage plan file {"stages": [["/abs/executable", "arg"], '
                          '{"pipe": [["/abs/a"], ["/abs/b"]]}, ...]}: stages run in order, each a direct '
                          'argv exec or one single-level pipeline whose neighbouring segments the runner '
                          'joins with direct pipes (no shell); a stage starts only when every earlier stage '
                          'exited 0, every segment status is recorded and any non-zero status fails the run '
                          '(exit code = first non-zero in declaration order); cannot be combined with '
                          '--steps, --template or argv (v2 only)')
    run.add_argument('--timeout', type=float,
                     help='Seconds after which a --stages pipeline is aborted: started stages are '
                          'killed and reaped, the aborted plan is recorded and the run fails '
                          '(v2 --stages only; a positive finite number)')
    run.add_argument('--retain-bytes', type=int,
                     help='Raw bytes kept per captured stdout/stderr stream of a --stages run, split between the first and the last half (default %d); more is counted, digested and marked truncated, and a truncated stream never verifies as a passing check (v2 --stages only)'
                     % DEFAULT_RETAIN_BYTES)
    run.add_argument('argv', nargs=argparse.REMAINDER,
                     help='Single-step argv list passed after -- (v2 requires argv[0] to be an absolute path '
                          'listed in repo trusted_executables.json)')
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
    doc = sub.add_parser('doctor', help='Read-only capability pre-check: component sources hit by the pending '
                                        'stages, with hashes cached per host and tool version; blocks on a '
                                        'missing required source')
    doc.add_argument('--facts', help='facts.json to check before planning; exactly one of --facts/--record')
    doc.add_argument('--record', help='task.json whose stages still owed select the components to check')
    doc.add_argument('--skills-dir', action='append',
                     help='Directory holding <name>/SKILL.md copies; repeatable; defaults to '
                          '~/.zcode/skills and ~/.agents/skills')
    doc.add_argument('--cache-dir', help='Directory for the capability cache; defaults to a per-host, '
                                         'per-tool-version directory under the personal-coding state root')
    doc.add_argument('--json', action='store_true', help='Print the capability report as JSON')
    light = sub.add_parser('lightweight-check', help='Re-judge the lightweight path criteria on the actual '
                                                     'diff and checks; never grants merge rights')
    light.add_argument('--repo', default='.', help='Path to the project repository the diff is judged in')
    light.add_argument('--base', required=True, help='Commit the task started from; the diff is base to the '
                                                     'current worktree')
    light.add_argument('--check', action='append', default=[],
                       help='run result.json that directly verifies the change on the current tree; repeatable')
    light.add_argument('--facts', help='facts.json whose trigger facts are checked mechanically')
    light.add_argument('--declare', action='append', default=[],
                       help='Criterion the caller asserts: ' + ', '.join(LIGHT_DECLARATIONS) + '; repeatable')
    light.add_argument('--out', required=True,
                       help='New file outside the repository for the short judgement record')
    if workflow is not None:
        workflow.add_parsers(sub)


def main():
    workflow_commands = {'plan', 'next', 'finish', 'acceptance', 'stage-complete', 'stage-receipt',
                         'receipt-refile', 'stage-resume', 'operation', 'component-event', 'review-input',
                         'dispatch', 'finding-close', 'retrospective', 'merge-gate'}
    workflow = None
    # Commands import the ledger module (doctor among them); none leaves bytecode behind in an
    # installation, where install --check reports every unmanaged file.
    sys.dont_write_bytecode = True
    if (sys.argv[1:2] and sys.argv[1] in workflow_commands) or sys.argv[1:] in (['--help'], ['-h']):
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
            return run_check(args.repo, args.out, argv,
                             require_trusted=getattr(args, 'version', None) == 2,
                             steps_file=getattr(args, 'steps', None),
                             stages_file=getattr(args, 'stages', None),
                             timeout=getattr(args, 'timeout', None),
                             retain_bytes=getattr(args, 'retain_bytes', None),
                             template=getattr(args, 'template', None))
        if args.command == 'archive':
            return archive(args.out, args.file)
        if args.command == 'verify-archive':
            return verify_archive(args.directory)
        if args.command == 'component':
            return component(args)
        if args.command == 'validate':
            return validate(args.record, args.repo)
        if args.command == 'doctor':
            return doctor(args)
        if args.command == 'lightweight-check':
            return lightweight_check(args)
    except (_StageAbort, OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError,
            StopIteration) as exc:
        # A stage abort that still reaches here (it is handled where the plan ran) is an error, not a traceback.
        print('ERROR: ' + str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
