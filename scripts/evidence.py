#!/usr/bin/env python3
"""Local evidence helpers. Records are declarations, not runtime attestations."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import stat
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



TRUSTED_CONFIG_NAME = 'trusted_executables.json'
# Fields only a v2 run result carries; the v1 reading of a result never looks at them.
V2_RESULT_FIELDS = ('version', 'steps', 'repo_root', 'trusted_config')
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


def load_steps_file(path, trusted):
    path = Path(path)
    text = _read_json_text(path, 'steps file')
    try:
        data = _json_loads_strict(text)
    except (ValueError, TypeError) as exc:
        raise ValueError(_trusted_message('invalid steps file JSON %s (fail-closed): %s' % (path, exc)))
    if not isinstance(data, dict):
        raise ValueError(_trusted_message(
            'steps file %s must be a JSON object with a steps list (fail-closed)' % path))
    unknown = sorted(set(data) - {'steps'})
    if unknown:
        raise ValueError(_trusted_message(
            'steps file %s has unknown keys %s (fail-closed)' % (path, ', '.join(unknown))))
    if 'steps' not in data:
        raise ValueError(_trusted_message('steps file %s must contain a steps list (fail-closed)' % path))
    return validate_steps(data['steps'], trusted)


def verify_check(result_path, repo, tree, head_value=None, require_trusted=False):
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
                   'started_at', 'duration_seconds', 'steps', 'repo_root', 'trusted_config'}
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
        if not isinstance(steps, list) or not steps:
            raise ValueError(_trusted_message(
                'v2 check result steps must be a non-empty list of argv steps'))
        allowed_step = {'index', 'argv', 'returncode', 'stdout', 'stderr', 'stdout_sha256',
                        'stderr_sha256', 'started_at', 'duration_seconds', 'template'}
        required_step = {'argv', 'returncode', 'stdout', 'stderr', 'stdout_sha256', 'stderr_sha256'}
        for position, step in enumerate(steps, 1):
            if isinstance(step, str):
                raise ValueError(_trusted_message(
                    'result step %d is a command string; command strings are not accepted' % position))
            if not isinstance(step, dict):
                raise ValueError(_trusted_message(
                    'result step %d must be an object with an argv list' % position))
            if 'command' in step:
                raise ValueError(_trusted_message(
                    'result step %d uses a command string; command strings are not accepted' % position))
            unknown_step = sorted(set(step) - allowed_step)
            if unknown_step:
                raise ValueError(_trusted_message(
                    'result step %d has unsupported fields: %s' % (position, ', '.join(unknown_step))))
            missing_step = sorted(required_step - set(step))
            if missing_step:
                raise ValueError(_trusted_message(
                    'result step %d missing fields: %s' % (position, ', '.join(missing_step))))
            if 'index' in step and (type(step['index']) is not int or step['index'] != position):
                raise ValueError(_trusted_message(
                    'result step %d index must equal its sequence position' % position))
            argv = step.get('argv')
            if not isinstance(argv, list) or not argv or any(not isinstance(item, str) for item in argv):
                raise ValueError(_trusted_message(
                    'result step %d argv must be a non-empty list of strings' % position))
            _validate_argv(argv, trusted, 'result step %d' % position)
            returncode = step.get('returncode')
            if type(returncode) is not int:
                raise ValueError(_trusted_message(
                    'result step %d returncode must be an integer' % position))
            if returncode != 0:
                raise ValueError('Failed verification step %d (returncode %d)' % (position, returncode))
            for stream in ('stdout', 'stderr'):
                name = step.get(stream)
                digest = step.get(stream + '_sha256')
                if not isinstance(name, str) or Path(name).name != name or name in ('', '.', '..'):
                    raise ValueError('Result %s file name is invalid for step %d' % (stream, position))
                log_path = result_path.parent / name
                if not log_path.is_file() or not isinstance(digest, str) or sha(log_path) != digest:
                    raise ValueError('Check %s changed for step %d' % (stream, position))
            if 'template' in step and (not isinstance(step['template'], str) or not step['template']):
                raise ValueError(_trusted_message(
                    'result step %d template must be a non-empty string' % position))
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


def _run_trusted_steps(repo, out, plan, provenance):
    repo = outside_repo(repo, out)
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    try:
        before = code_tree(repo)
        overall_start = time.time()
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
        after = code_tree(repo)
        write_json(out / 'result.json', {
            'version': 2, 'cwd': str(repo), 'head': git(repo, 'rev-parse', 'HEAD'),
            'repo_root': provenance['repo_root'],
            'trusted_config': provenance['trusted_config'],
            'tree_before': before, 'tree_after': after, 'exit_code': overall_exit,
            'started_at': overall_start, 'duration_seconds': time.time() - overall_start,
            'steps': results,
        })
        print(str(out / 'result.json'))
        return overall_exit if overall_exit >= 0 else 128 - overall_exit
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)
        raise

def run_check(repo, out, argv=None, require_trusted=False, steps_file=None, template=None):
    if not require_trusted:
        if steps_file is not None or template is not None:
            raise ValueError('--steps and --template require --version 2')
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
    sources = [bool(argv), steps_file is not None, template is not None]
    if sum(sources) != 1:
        raise ValueError(_trusted_message(
            'v2 run requires exactly one of: direct argv after --, --steps <file>, or --template <name>'))
    trusted, templates, provenance = load_trusted_config(repo)
    if template is not None:
        if not isinstance(template, str) or template not in templates:
            raise ValueError(_trusted_message(
                'template %r is not defined in %s' % (template, TRUSTED_CONFIG_NAME)))
        plan = [{'argv': list(templates[template]), 'template': template}]
    elif steps_file is not None:
        plan = [{'argv': argv_step} for argv_step in load_steps_file(steps_file, trusted)]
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
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError, StopIteration) as exc:
        print('ERROR: ' + str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
