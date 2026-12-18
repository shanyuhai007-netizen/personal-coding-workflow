"""Task-scoped cooperative workflow guards; not an execution attestation system."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time

import evidence as ev
import acceptance as ac

RULES = Path(__file__).with_name('workflow_rules.json')


def is_v2(task):
    """Only records that explicitly selected the v2 contract take the merge gate rules."""
    return ev.is_v2(task)


def now_iso():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def read(path):
    return json.loads(Path(path).read_text())


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def save(path, value):
    path = Path(path)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as out:
        json.dump(value, out, ensure_ascii=False, indent=2)
        out.write('\n')
        out.flush()
        os.fsync(out.fileno())
        temporary = out.name
    os.replace(temporary, path)


def normalize_reviewer_id(value, field='reviewer_id'):
    """Canonical reviewer identity: whitespace runs collapse and surrounding whitespace is removed."""
    if not isinstance(value, str):
        raise ValueError(field.capitalize() + ' must be a nonempty string')
    normalized = ' '.join(value.split())
    if not normalized:
        raise ValueError(field.capitalize() + ' must be nonempty')
    return normalized


def reviewer_key(value):
    """Comparison key for a reviewer identity, including legacy padded values."""
    return ' '.join(value.split()) if isinstance(value, str) else ''


def finding_id_key(value):
    """Canonical finding id: a stable non-empty token without padding or whitespace variants."""
    if not isinstance(value, str) or not value:
        raise ValueError('Finding needs a stable non-empty id')
    if value != value.strip() or any(character.isspace() for character in value):
        raise ValueError('Finding id must not contain whitespace or padding: ' + repr(value))
    return value


REVIEW_IDENTITY_KEYS = ('tree', 'head', 'acceptance', 'acceptance_revision', 'conditions')

# Rules hash of each released rule source whose records stay readable: their stages are stored in
# the record, so read/close commands keep working; revising them needs the original tool version.
LEGACY_RULES_HASHES = {'a0f9a2f40e4db15ae2e4cefea5b75dd6da98f19901123d6d2d2bc2ee026c88ad': '0.7.2'}
TOOL_MODULES = ('evidence.py', 'workflow.py', 'acceptance.py')
# Reading these never loads a component, so they cannot serve as a component execution proof.
WORKFLOW_DOCUMENTS = ('SKILL.md', 'WORKFLOW.md', 'ROUTING.md', 'ADAPTERS.md', 'EXECUTION.md', 'TOOLS.md',
                      'COMPONENTS.md', 'ZCODE.md', 'CONTEXT.md', 'VISUAL.md', 'GLOSSARY.md')


TOOL_ROOT = Path(__file__).resolve().parent.parent
_workflow_document_hashes = None


def tool_identity():
    """Hashes of the modules that verify evidence; a preflight bound to them cannot outlive an upgrade."""
    scripts = Path(__file__).resolve().parent
    return {str(scripts / name): ev.sha(scripts / name) for name in TOOL_MODULES}


def workflow_document_hashes():
    """Hashes of the Markdown documents published with this tool, under whatever name they are copied.

    They are read next to the running tool, top level and docs/. A copy that carries only scripts/ has
    none to compare with; there the name and installation rules below are what refuse a source."""
    global _workflow_document_hashes
    if _workflow_document_hashes is None:
        shipped = sorted(TOOL_ROOT.glob('*.md')) + sorted((TOOL_ROOT / 'docs').rglob('*.md'))
        _workflow_document_hashes = {ev.sha(item) for item in shipped if item.is_file()}
    return _workflow_document_hashes


def component_source_problem(name, value):
    """Why a registered source cannot stand for component `name`; None when it can."""
    if not isinstance(value, str) or not value.strip():
        return 'must be a nonempty path'
    path = Path(value).expanduser()
    if ((path.name != 'SKILL.md' and path.name in WORKFLOW_DOCUMENTS)
            or (path.is_file() and ev.sha(path) in workflow_document_hashes())):
        return ('is a workflow document or a copy of one; reading WORKFLOW/ROUTING/EXECUTION does not '
                'load a component')
    if path.resolve().is_relative_to(TOOL_ROOT):
        return 'is inside this workflow installation, whose documents are not a component'
    # Canonical is <skills-dir>/<name>/SKILL.md, what doctor looks up, so the directory must carry the
    # component's name: another directory's SKILL.md (code-review/SKILL.md for tdd) is not it. A flat
    # file named after the component is accepted too. Anything else (app.txt, another project's
    # document) is not a component.
    if path.name == 'SKILL.md':
        if path.parent.name != name:
            return 'is the SKILL.md of another directory (expected <skills-dir>/' + name + '/SKILL.md)'
    elif path.name != name + '.md':
        return 'is not named as the component (expected <skills-dir>/' + name + '/SKILL.md)'
    return None


def registered_sources(sources):
    """The component source table of a facts file or record; an unusable registration is refused."""
    if type(sources) is not dict:
        raise ValueError('component_sources must be an object mapping each component name to a source path')
    for name, value in sources.items():
        problem = component_source_problem(name, value)
        if problem:
            raise ValueError('component_sources.' + str(name) + ' ' + problem + ': ' + str(value))
    return sources


def obligations_of(stage):
    """Typed obligations of a stage: declared components, plus 'output' when no component is required."""
    optional = stage.get('optional_obligations', [])
    derived = [{'id': component, 'type': 'component', 'required': component not in optional,
                'source': 'component_sources.' + component} for component in stage['components']]
    if not stage['required_obligations']:
        derived.insert(0, {'id': 'output', 'type': 'output', 'required': True})
    return derived


def component_availability(task):
    """Declared component sources that exist now; gaps are reported, required gaps block before dispatch."""
    availability = {}
    registered = task.get('component_sources')
    registered = registered if isinstance(registered, dict) else {}
    for stage in task['stages']:
        for obligation in obligations_of(stage):
            if obligation['type'] != 'component':
                continue
            name = obligation['id']
            expected = registered.get(name)
            # A registration that cannot stand for a component is as unusable as a missing one; a
            # record of the released rules keeps the registration it was written with.
            available = (bool(expected) and (released(task) or component_source_problem(name, expected) is None)
                         and Path(expected).expanduser().is_file())
            previous = availability.get(name, {'required': False})
            availability[name] = {'status': 'available' if available else 'missing',
                                  'required': previous['required'] or obligation['required'],
                                  'path': str(Path(expected).expanduser().resolve()) if available else None}
    return availability


def tree_blob_sha(repo, tree, relative):
    """sha256 of the bytes a recorded tree holds at a repository-relative path; None when absent."""
    result = subprocess.run(['git', '-C', str(repo), 'cat-file', 'blob', tree + ':' + relative],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if result.returncode != 0:
        return None
    return hashlib.sha256(result.stdout).hexdigest()


def pins_before_checks(task, pinned, checks, parent):
    """Pinned inputs are fixed before the checks run: the checked tree already holds the pinned bytes,
    or the source was last modified no later than the earliest check started."""
    if not pinned or not checks:
        return
    results = [read(ev.resolve_file(parent, ref['path'])) for ref in checks]
    repo = Path(task['repo']).resolve()
    for origin, snapshot in pinned.items():
        path = Path(origin).resolve()
        relative = path.relative_to(repo).as_posix() if path.is_relative_to(repo) else None
        if relative and all(tree_blob_sha(repo, result['tree_before'], relative) == snapshot['sha256']
                            for result in results):
            continue
        if snapshot.get('source_mtime', 0) > min(result['started_at'] for result in results):
            raise ValueError('Pinned input was captured after the verification check; pin inputs before '
                             'running checks: ' + origin)


@contextmanager
def locked(path):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(path.suffix + '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield path


def selected(when, facts):
    terms = []
    if 'intents' in when:
        terms.append(facts['intent']['value'] in when['intents'])
    for key in ('any', 'all', 'none'):
        if key in when:
            values = [facts.get(f, {}).get('value', False) for f in when[key]]
            terms.append(any(values) if key == 'any' else all(values) if key == 'all' else not any(values))
    match = any(terms) if when.get('match') == 'or' else all(terms)
    if when.get('design_nontrivial') and facts['intent']['value'] == 'design' and facts.get('nontrivial', {}).get('value'):
        match = True
    return match


def stage_rule(rule):
    """The stage a rule produces, with the obligations mapped from its components."""
    # Every stage takes the scope of its rule, preflight included: a completed implementation binds
    # the preflight to its dependencies like any other ticket (item 140 ruling).
    stage = {k: v for k, v in rule.items() if k not in ('when', 'after', 'optional_components')}
    optional = [c for c in stage['components'] if c in rule.get('optional_components', [])]
    stage.update(required_obligations=[c for c in stage['components'] if c not in optional],
                 optional_obligations=optional[:])
    # The stage carries the mapping derived from its components. A rule that declares no obligations
    # takes that mapping; one that declares it must agree with it, so the table never holds two
    # disagreeing maps.
    derived = obligations_of(stage)
    if 'obligations' in rule and rule['obligations'] != derived:
        raise ValueError('Rule source obligations disagree with the components of stage '
                         + rule['id'] + '; fix the rule source')
    stage['obligations'] = derived
    return stage


def compile_stages(facts, rules):
    # The rule source is checked whole, before any selection: a stage these facts do not select, or
    # that no intent selects, is still a rule that other records are planned from.
    checked = [stage_rule(rule) for rule in rules['stages']]
    if facts['intent']['value'] == 'question':
        return []
    stages = []
    for rule, stage in zip(rules['stages'], checked):
        if rule['id'] == 'implement' and facts.get('implementation_complete', {}).get('value', False):
            continue
        if selected(rule['when'], facts):
            stage.update(status='pending', receipts=[], attempts=0, goal_refs=['user-goal'])
            stages.append(stage)
    set_dependencies(stages, rules)
    return stages


def set_dependencies(stages, rules):
    ids = {s['id'] for s in stages}
    for stage in stages:
        rule = next(r for r in rules['stages'] if r['id'] == stage['id'])
        candidates = ids - {stage['id']} if rule['after'] == ['*'] else rule['after']
        stage['depends_on'] = sorted(set(candidates) & ids)
        if stage['id'] != 'preflight' and 'preflight' not in stage['depends_on']:
            stage['depends_on'].append('preflight')


def plan(args):
    source = read(args.facts)
    rules = read(RULES)
    review_round_limit(rules)
    version = getattr(args, 'version', None)
    source_version = source.get('version')
    if source_version is not None:
        if version is not None and source_version != version:
            raise ValueError('Conflicting workflow versions in facts and command line')
        version = source_version
    explicit_version = version is not None
    if version is None:
        version = 1
    if type(version) is not int or version not in (1, 2):
        raise ValueError('Workflow version must be 1 or 2')
    facts = source['facts']
    if set(facts) - set(rules['facts']) - {'intent'}:
        raise ValueError('Unknown facts; revise the rule source explicitly')
    if not source['task_id'].strip() or not source['goal'].strip():
        raise ValueError('Task identity and goal are required')
    for name, value in facts.items():
        if not isinstance(value['evidence'], str) or not value['evidence'].strip():
            raise ValueError('Every supplied fact needs an evidence reference: ' + name)
        if name == 'intent':
            if value['value'] not in rules['intents']:
                raise ValueError('Unknown intent')
        elif type(value['value']) is not bool:
            raise ValueError('Feature facts must be boolean')
    if facts.get('implementation_complete', {}).get('value', False) and not facts.get('existing_implementation', {}).get('value', False):
        raise ValueError('A complete implementation must be identified as existing')
    if 'intent' not in facts:
        raise ValueError('Intent is required')
    registered_sources(source.get('component_sources', {}))
    budget = source.get('max_attempts', 3)
    if type(budget) is not int or budget < 1:
        raise ValueError('Positive max_attempts required')
    root = ev.outside_repo(args.repo, args.record)
    if ev.volatile(args.record):
        raise ValueError('Record location is periodically purged; keep task records in a durable directory outside the repository (docs/EXECUTION.md)')
    stages = compile_stages(facts, rules)
    conditions = ac.conditions(source, Path(args.facts).resolve().parent) if stages else []
    with locked(args.record) as path:
        if path.exists():
            old = load(path, root)
            if old['task_id'] != source['task_id']:
                raise ValueError('Cannot replace another task')
            if old['rules_hash'] != ev.sha(RULES):
                raise ValueError('Record binds the released ' + LEGACY_RULES_HASHES[old['rules_hash']] +
                                 ' rules; revise it with the original tool version or create a new record')
            old_version = 2 if is_v2(old) else 1
            if not explicit_version:
                version = old_version
            elif old_version != version:
                raise ValueError('Cannot change workflow version on an existing task; create a new record')
            if not args.reason:
                raise ValueError('Plan revision needs a reason')
            previous = {s['id']: s for s in old['stages']}
            # Obligations accumulate. Changing labels never silently removes debt.
            for stage in stages:
                if stage['id'] in previous:
                    stage.update(previous.pop(stage['id']))
            stages.extend(previous.values())
            order = {r['id']: i for i, r in enumerate(rules['stages'])}
            stages.sort(key=lambda s: order[s['id']])
            set_dependencies(stages, rules)
            changed_plan_facts = old['facts'] != facts or old['goal'] != source['goal'] or old.get('conditions') != conditions
            if changed_plan_facts:
                preflight = stage_by_id({'stages': stages}, 'preflight')
                preflight['status'] = 'needs_verification'
                # A revision demands explicit re-verification; mechanical revalidation must not satisfy it.
                preflight['recheck_required'] = True
            revisions = old['revisions'] + [{'reason': args.reason, 'goal': source['goal'], 'facts': facts, 'conditions': conditions, 'at': time.time()}]
            task = old
            if changed_plan_facts and is_v2(task) and task.get('closeout'):
                task.setdefault('closeout_history', []).append(task.pop('closeout'))
            task.update(stages=stages, revisions=revisions, facts=facts, goal=source['goal'], status='IN_PROGRESS')
        else:
            task = {'schema': version, 'task_id': source['task_id'], 'repo': str(root),
                    'goal': source['goal'], 'facts': facts, 'stages': stages, 'status': 'IN_PROGRESS',
                    'revisions': [{'reason': 'initial', 'goal': source['goal'], 'facts': facts, 'conditions': conditions, 'at': time.time()}],
                    'max_attempts': budget, 'events': [], 'external_actions': {},
                    'component_sources': source.get('component_sources', {}),
                    'rules_hash': ev.sha(RULES), 'host': {'status': 'not_observed'}}
            if version == 2:
                task.update(version=2, base=ev.head(root),
                            parent=source.get('parent', ''),
                            dispatches=[], retrospectives=[], findings={})
        task['component_sources'] = {**task.get('component_sources', {}), **source.get('component_sources', {})}
        registered_sources(task['component_sources'])
        task['conditions'] = conditions
        task['rules_hash'] = ev.sha(RULES)
        refresh(task)
        save(path, task)
    print(view(task))
    return 0


def load(path, repo=None):
    task = read(path)
    if task.get('schema') not in (1, 2) or task['rules_hash'] not in {ev.sha(RULES)} | set(LEGACY_RULES_HASHES):
        raise ValueError('Unsupported or changed rules; explicitly revise plan')
    if repo is not None and Path(task['repo']).resolve() != Path(repo).resolve():
        raise ValueError('Task repository identity mismatch')
    task['record_path'] = str(Path(path).resolve())
    return task


def released(task):
    """Whether the record is bound to a released rule source and keeps the semantics it was written under."""
    return task.get('rules_hash') in LEGACY_RULES_HASHES


def stage_by_id(task, name):
    stage = next((s for s in task['stages'] if s['id'] == name), None)
    if stage is None:
        raise ValueError('Unknown stage: ' + str(name))
    return stage


def declared_obligations(stage):
    """Required plus optional component obligations; 'output' is tracked separately."""
    return stage['required_obligations'] + stage.get('optional_obligations', [])


def obligation_failures(stage, receipts):
    """Explain every way the receipt set misses the declared obligations; empty means satisfied."""
    needed = set(stage['required_obligations'] or ['output'])
    optional = set(stage.get('optional_obligations', []))
    covered = {r['obligation_id'] for r in receipts}
    counts = {}
    for receipt in receipts:
        counts[receipt['obligation_id']] = counts.get(receipt['obligation_id'], 0) + 1
    failures = []
    if not needed <= covered:
        failures.append('missing required obligations: ' + ', '.join(sorted(needed - covered)))
    if covered - needed - optional:
        failures.append('undeclared extra obligations: ' + ', '.join(sorted(covered - needed - optional)))
    if len(receipts) != len(covered):
        failures.append('duplicate obligation receipts: ' + ', '.join(sorted(o for o, n in counts.items() if n > 1)))
    return failures


def identity(task, stage, inputs, pinned=None):
    value = {'files': {str(Path(p).resolve()): ev.sha(p) for p in inputs}}
    if pinned:
        value['pinned'] = pinned
    if stage.get('scope') == 'tree':
        value['tree'] = ev.code_tree(task['repo'])
    if stage.get('scope') == 'dependencies':
        # Preflight verified a baseline, the verifying tool and the files it read; later
        # implementation edits the tree without touching any of them.
        value.update(base=ev.head(task['repo']), tools=tool_identity(), rules=ev.sha(RULES))
        if not value['files'] and not pinned:
            # Dependencies that cannot be enumerated fall back to the whole tree.
            value['tree'] = ev.code_tree(task['repo'])
    if is_v2(task) and (stage.get('scope') == 'tree' or stage['id'] in ACCEPTANCE_STAGES):
        value['head'] = ev.head(task['repo'])
    if stage['id'] in ACCEPTANCE_STAGES:
        value['acceptance'] = digest(task.get('acceptance'))
        value['acceptance_revision'] = len(task.get('acceptance_history', []))
        value['conditions'] = digest(task.get('conditions'))
    if not value['files'] and not value.get('pinned') and 'tree' not in value:
        raise ValueError('Stage needs relevant input files')
    return value


def verify_identity(task, value):
    for path, expected in value['files'].items():
        if ev.sha(path) != expected:
            raise ValueError('Changed stage input: ' + path)
    for path, snapshot in value.get('pinned', {}).items():
        if not Path(snapshot['path']).is_file() or ev.sha(snapshot['path']) != snapshot['sha256']:
            raise ValueError('Pinned input snapshot missing or changed: ' + path)
    if 'tree' in value and ev.code_tree(task['repo']) != value['tree']:
        raise ValueError('Changed code tree')
    if 'head' in value and ev.head(task['repo']) != value['head']:
        raise ValueError('Changed code commit; re-sign checks and review on the current HEAD')
    if 'base' in value and not ev.is_ancestor(task['repo'], value['base']):
        raise ValueError('Baseline commit left the repository history; re-run preflight on the current baseline')
    if 'tools' in value:
        # Compare by module name with the tool verifying now, whichever path it runs from: the
        # recorded paths alone stay unchanged when a modified copy verifies an old preflight.
        modules = lambda table: {Path(path).name: expected for path, expected in table.items()}
        if type(value['tools']) is not dict or modules(value['tools']) != modules(tool_identity()):
            raise ValueError('Verification tool changed since preflight; re-run preflight with the current tool')
    if 'rules' in value and value['rules'] != ev.sha(RULES):
        raise ValueError('Rules changed since preflight; re-run preflight')
    for key in ('conditions', 'acceptance'):
        if key in value and value[key] != digest(task.get(key)):
            raise ValueError('Changed ' + key + '; recheck review/closure inputs')
    if 'acceptance_revision' in value and value['acceptance_revision'] != len(task.get('acceptance_history', [])):
        raise ValueError('Changed acceptance revision; recheck review/closure inputs')


REVIEW_AXES = ('standards', 'spec-review')
# Stages whose receipts bind the original conditions and the acceptance: both review axes, and close.
ACCEPTANCE_STAGES = (*REVIEW_AXES, 'close')
REVIEW_ROUND_CAP = 'review_round_cap'  # blocked_by value of a review stage the cap stopped.


def review_round_limit(rules=None):
    """Passing rounds a review stage may record; the rule source carries the number, never a default."""
    limit = (rules if rules is not None else read(RULES)).get('max_review_rounds')
    if type(limit) is not int or limit < 1:
        raise ValueError('Rule source needs max_review_rounds as a positive integer: '
                         'the passing rounds allowed per review stage')
    return limit


def review_cap_reason(stage, limit):
    """The passing-round cap this completion would exceed; None while the stage stays within it."""
    if stage['id'] not in REVIEW_AXES or len(stage.get('completions', [])) < limit:
        return None
    return ('Review round cap reached for ' + stage['id'] + ': ' + str(len(stage['completions'])) +
            ' passing rounds, the most allowed (max_review_rounds ' + str(limit) + ')')


def review_input(task, stage):
    if stage['id'] not in REVIEW_AXES:
        raise ValueError('Select a Standards or Spec review stage')
    if any(stage_by_id(task, dep)['status'] != 'passed' for dep in stage['depends_on']):
        raise ValueError('Complete review dependencies first')
    errors = ac.problems(task)
    if errors:
        raise ValueError('Record current acceptance before review: ' + '; '.join(errors))
    value = {'task_id': task['task_id'], 'stage_id': stage['id'],
             'tree': task['acceptance']['tree'], 'acceptance': digest(task['acceptance']),
             'acceptance_revision': len(task.get('acceptance_history', [])),
             'conditions': digest(task['conditions'])}
    if is_v2(task):
        value['head'] = ev.head(task['repo'])
    return value


def review_identity_keys(record):
    return [key for key in REVIEW_IDENTITY_KEYS if key in record]


def dispatch_round(stage, reviewed, void_reason):
    """Bookkeep one review-round dispatch on the stage; returns (stderr notes, record changed?)."""
    rounds = stage.setdefault('review_rounds', [])
    identity = {key: reviewed[key] for key in review_identity_keys(reviewed)}
    latest = rounds[-1] if rounds else None
    if void_reason is not None:
        if not void_reason.strip():
            raise ValueError('--void-reason needs the reason text')
        if latest is None or latest.get('outcome'):
            raise ValueError('No result-less review round to void on ' + stage['id'])
        latest['outcome'] = {'status': 'voided', 'reason': void_reason, 'at': time.time()}
    elif latest is not None and not latest.get('outcome'):
        if all(latest.get(key) == identity[key] for key in identity):
            return (['review round ' + str(len(rounds)) + ' on ' + stage['id'] +
                     ' already dispatched; awaiting its result'], False)
        raise ValueError('Review round ' + str(len(rounds)) + ' on ' + stage['id'] + ' has no result yet; '
                         'register its receipt with stage-complete (passed or failed), '
                         'or re-dispatch with --void-reason documenting why that round is void')
    rounds.append({'at': time.time(), **identity, 'outcome': None})
    return (['review round ' + str(len(rounds)) + ' dispatched on ' + stage['id']], True)


class ReviewRoundFailed(ValueError):
    """A report bound to the current inputs whose matching reviewer returned a failing verdict."""

    def __init__(self, message, counts, findings=None, report=None, review_key=None):
        super().__init__(message)
        self.counts = counts
        self.findings = findings or []
        self.report = report
        self.review_key = review_key


class BlockingFindingsError(ValueError):
    """A passing verdict carrying blocking findings; the round stays pending."""

    def __init__(self, message, counts, findings=None, report=None, review_key=None):
        super().__init__(message)
        self.counts = counts
        self.findings = findings or []
        self.report = report
        self.review_key = review_key


class DuplicateReviewRound(ValueError):
    """The same delivery tree and reviewer already consumed a review round."""


class DeclarationMismatch(ValueError):
    """A completion argument that contradicts what it is checked against; the call is refused and, like a
    replayed round, consumes no attempt."""


V2_SEVERITIES = {'P0', 'P1', 'P2', 'P3', 'blocking', 'suggestion'}
SENSITIVE_FINDING_CATEGORIES = {'security', 'data', 'data-risk', 'sensitive-data', 'sensitive'}
VIOLATING_FINDING_CATEGORIES = {
    'acceptance', 'acceptance-violation', 'violating-acceptance', 'violates-acceptance',
    'acceptance-violating',
}
NEUTRAL_FINDING_CATEGORIES = {
    'bug', 'correctness', 'style', 'performance', 'maintainability', 'documentation',
    'docs', 'testing', 'tests', 'process', 'other', 'suggestion',
}
ALLOWED_FINDING_CATEGORIES = (SENSITIVE_FINDING_CATEGORIES | VIOLATING_FINDING_CATEGORIES
                              | NEUTRAL_FINDING_CATEGORIES)


def findings_counts(report):
    """Blocking (necessary) and suggestion finding counts; empty when findings are missing or not a list."""
    findings = report.get('findings') if isinstance(report, dict) else None
    if not isinstance(findings, list):
        return {}
    return {'blocking': sum(1 for item in findings
                            if isinstance(item, dict) and item.get('severity') == 'blocking'),
            'suggestion': sum(1 for item in findings
                              if isinstance(item, dict) and item.get('severity') == 'suggestion')}


def collected_finding_reporters(task):
    """Accumulated reporters/reopeners per finding id, used to exclude self-confirmation across rounds."""
    collected = {}
    for finding_id, entry in (task.get('findings') or {}).items():
        if isinstance(entry, dict):
            canonical = finding_id_key(finding_id) if isinstance(finding_id, str) and finding_id else finding_id
            collected[canonical] = finding_reporters(entry)
    return collected


def v2_finding(reviewer_id, item, prior_reporters=()):
    """Normalize one v2 finding; missing ids, severities or dispositions are refused, never ignored."""
    if not isinstance(item, dict):
        raise ValueError('Finding must be a JSON object')
    finding_id = finding_id_key(item.get('id'))
    severity = item.get('severity')
    if severity not in V2_SEVERITIES:
        raise ValueError('Finding ' + finding_id + ' has missing or unknown severity: ' + repr(severity))
    raw_category = item.get('category', '')
    if raw_category is None:
        raw_category = ''
    if not isinstance(raw_category, str):
        raise ValueError('Finding ' + finding_id + ' category must be a string')
    category = re.sub(r'[\s_]+', '-', raw_category.strip().lower()).strip('-')
    if category and category not in ALLOWED_FINDING_CATEGORIES:
        raise ValueError('Finding ' + finding_id + ' has unknown category: ' + repr(raw_category))
    sensitive = (item.get('security') is True or item.get('data_risk') is True
                 or item.get('data-risk') is True or item.get('security_risk') is True
                 or category in SENSITIVE_FINDING_CATEGORIES)
    violates = (item.get('violates_acceptance') is True or item.get('violating_acceptance') is True
                or item.get('acceptance') is True or category in VIOLATING_FINDING_CATEGORIES)
    confirmation = item.get('non_blocking_confirmation')
    confirmed_by = None
    confirmation_evidence = None
    if isinstance(confirmation, dict):
        candidate = confirmation.get('reviewer_id')
        if isinstance(candidate, str) and candidate.strip():
            confirmed_by = normalize_reviewer_id(candidate, 'non_blocking_confirmation reviewer_id')
        evidence = confirmation.get('evidence')
        if isinstance(evidence, str) and evidence.strip():
            confirmation_evidence = evidence
        elif isinstance(evidence, (list, dict)) and evidence:
            confirmation_evidence = evidence
    owner = item.get('owner')
    disposition = item.get('disposition')
    prior_keys = {reviewer_key(name) for name in prior_reporters if reviewer_key(name)}
    disposition_ok = (isinstance(owner, str) and owner.strip()
                      and isinstance(disposition, str) and disposition.strip()
                      and confirmed_by is not None
                      and reviewer_key(confirmed_by) != reviewer_key(reviewer_id)
                      and reviewer_key(confirmed_by) not in prior_keys
                      and confirmation_evidence is not None)
    if severity in ('P0', 'P1', 'blocking'):
        blocking, kind = True, 'blocking'
    elif severity == 'P2':
        if sensitive or violates or not disposition_ok:
            blocking, kind = True, 'blocking'
        else:
            blocking, kind = False, 'conditional'
    else:
        blocking, kind = False, 'suggestion'
    summary = item.get('summary', item.get('description', item.get('title', '')))
    return {'id': finding_id, 'severity': severity, 'blocking': blocking, 'kind': kind,
            'summary': summary if isinstance(summary, str) else ''}


def validate_v2_report(report, reviewer_id, prior_reporters=None):
    """Require an explicit findings list and known severity on every entry; return findings and counts."""
    if not isinstance(report, dict):
        raise ValueError('Reviewer report must be a JSON object')
    verdict = report.get('verdict')
    if verdict not in ('pass', 'fail'):
        raise ValueError('Reviewer report needs a pass or fail verdict')
    if not isinstance(report.get('assessment'), str) or not report['assessment'].strip():
        raise ValueError('Reviewer report needs a nonempty assessment')
    if 'findings' not in report:
        raise ValueError('Reviewer report needs an explicit findings list, including an empty list')
    findings = report.get('findings')
    if not isinstance(findings, list):
        raise ValueError('Reviewer report findings must be a list')
    normalized = []
    seen = {}
    seen_folds = {}
    prior_reporters = prior_reporters or {}
    canonical_prior = {}
    prior_folds = {}
    for key, value in prior_reporters.items():
        try:
            canonical = finding_id_key(key)
        except ValueError:
            canonical = str(key).strip()
        canonical_prior[canonical] = value
        prior_folds.setdefault(canonical.casefold(), canonical)
    for item in findings:
        raw_id = item.get('id') if isinstance(item, dict) else None
        canonical_id = finding_id_key(raw_id)
        known = prior_folds.get(canonical_id.casefold())
        if known is not None and known != canonical_id:
            raise ValueError('Finding id ' + repr(canonical_id) +
                             ' differs only by case from existing finding ' + repr(known))
        seen_known = seen_folds.get(canonical_id.casefold())
        if seen_known is not None and seen_known != canonical_id:
            raise ValueError('Finding id ' + repr(canonical_id) +
                             ' differs only by case from another finding in this report: ' + repr(seen_known))
        prior = canonical_prior.get(canonical_id, ())
        finding = v2_finding(reviewer_id, item, prior)
        if finding['id'] in seen:
            raise ValueError('Duplicate finding id in one report: ' + finding['id'])
        seen[finding['id']] = finding['id']
        seen_folds[finding['id'].casefold()] = finding['id']
        normalized.append(finding)
    counts = {'blocking': sum(1 for f in normalized if f['kind'] == 'blocking'),
              'conditional': sum(1 for f in normalized if f['kind'] == 'conditional'),
              'suggestion': sum(1 for f in normalized if f['kind'] == 'suggestion')}
    return normalized, counts


def review_round_key(receipt):
    """Identity of one review round on one axis: tree, commit, acceptance and reviewer."""
    current = receipt['input_identity']
    key = {name: current.get(name) for name in REVIEW_IDENTITY_KEYS if name in current}
    key['reviewer_id'] = reviewer_key(receipt['reviewer_id'])
    return key


def raw_review_round_key(receipt):
    """Round identity readable before full receipt verification for early duplicate refusal."""
    if not isinstance(receipt, dict):
        return None
    current = receipt.get('input_identity')
    reviewer_id = receipt.get('reviewer_id')
    required = set(REVIEW_IDENTITY_KEYS)
    if (not isinstance(current, dict) or not required <= set(current)
            or not isinstance(reviewer_id, str) or not reviewer_id.strip()):
        return None
    key = {name: current.get(name) for name in REVIEW_IDENTITY_KEYS}
    key['reviewer_id'] = reviewer_key(reviewer_id)
    return key


def duplicate_review_round(stage, key):
    return any(all(existing.get(name) == key.get(name) for name in key)
               for existing in stage.get('round_keys', []))


def submitted_review_keys(task, stage, receipt_paths):
    keys = []
    for receipt_path in receipt_paths:
        try:
            receipt = read(receipt_path)
        except (OSError, ValueError):
            continue
        if not isinstance(receipt, dict):
            continue
        if (receipt.get('task_id'), receipt.get('stage_id')) != (task['task_id'], stage['id']):
            continue
        key = raw_review_round_key(receipt)
        if key is not None:
            keys.append(key)
    return keys


def finding_reporters(entry):
    """Every reviewer recorded as raising or reopening a finding, oldest first."""
    names = []
    candidates = [entry.get('reviewer_id'), *entry.get('reviewer_ids', []), entry.get('reopened_by')]
    candidates.extend(report.get('reviewer_id') for report in entry.get('reports', [])
                      if isinstance(report, dict))
    for value in candidates:
        canonical = reviewer_key(value)
        if canonical and canonical not in names:
            names.append(canonical)
    return names


def record_findings(task, stage, findings, report, reviewer_id):
    """Accumulate stable finding ids across rounds; omissions never clear an earlier finding."""
    ledger = task.setdefault('findings', {})
    reviewer_id = reviewer_key(reviewer_id)
    reviewed = report.get('reviewed', {}) if isinstance(report, dict) else {}
    for item in findings:
        seen = {'tree': reviewed.get('tree'), 'head': reviewed.get('head'),
                'acceptance': reviewed.get('acceptance'),
                'acceptance_revision': reviewed.get('acceptance_revision'),
                'conditions': reviewed.get('conditions'), 'reviewer_id': reviewer_id,
                'verdict': report.get('verdict') if isinstance(report, dict) else None,
                'severity': item['severity'], 'blocking': item['blocking'], 'kind': item['kind'],
                'stage_id': stage['id'], 'at': time.time()}
        entry = ledger.get(item['id'])
        if entry is None:
            entry = {'id': item['id'], 'severity': item['severity'], 'blocking': item['blocking'],
                     'kind': item['kind'], 'summary': item.get('summary', ''), 'stage_id': stage['id'],
                     'reviewer_id': reviewer_id, 'reviewer_ids': [reviewer_id],
                     'latest_reviewer_id': reviewer_id, 'status': 'open', 'first_seen': seen,
                     'reports': [seen], 'reopen_count': 0}
        else:
            entry.setdefault('reports', []).append(seen)
            reporters = finding_reporters(entry)
            if reviewer_id and reviewer_id not in reporters:
                reporters.append(reviewer_id)
            entry['reviewer_ids'] = reporters
            entry['latest_reviewer_id'] = reviewer_id
            if entry.get('status') == 'closed':
                entry.setdefault('closure_history', []).append(entry.pop('closure', None))
                entry['closure_history'] = [item for item in entry['closure_history'] if item is not None]
                entry['status'] = 'open'
                entry['reopen_count'] = entry.get('reopen_count', 0) + 1
                entry['reopened_at'] = time.time()
                entry['reopened_by'] = reviewer_id
            if item['blocking']:
                entry['blocking'] = True
            entry['severity'] = item['severity']
            entry['kind'] = item['kind']
            if item.get('summary'):
                entry['summary'] = item['summary']
        ledger[item['id']] = entry


def settle_round(stage, status, counts):
    """Write the outcome onto the stage's latest dispatched round; legacy stages without rounds stay as they are."""
    rounds = stage.get('review_rounds')
    if not rounds or rounds[-1].get('outcome'):
        return
    rounds[-1]['outcome'] = {'status': status, **counts, 'at': time.time()}


def verify_review(task, stage, receipt, parent):
    if not receipt.get('review'):
        raise ValueError('Independent reviewer report required; pass --review with the reviewer output')
    if is_v2(task):
        reviewer_id = normalize_reviewer_id(receipt.get('reviewer_id'))
        receipt['reviewer_id'] = reviewer_id
    else:
        reviewer_id = receipt.get('reviewer_id')
    ref = receipt['review']
    ev.verify_artifact(parent, ref)
    report = read(ev.resolve_file(parent, ref['path']))
    current = review_input(task, stage)
    if not isinstance(report, dict):
        raise ValueError('Reviewer report must be a JSON object')
    if (report.get('reviewed') != current
            or any(receipt['input_identity'].get(key) != current[key]
                   for key in REVIEW_IDENTITY_KEYS if key in current)):
        raise ValueError('Reviewer report does not bind current review inputs; request an independent recheck')
    if is_v2(task):
        try:
            report_reviewer = normalize_reviewer_id(report.get('reviewer_id'))
        except ValueError:
            report_reviewer = report.get('reviewer_id')
        if report_reviewer != reviewer_id:
            raise ValueError('Reviewer report needs the matching reviewer identity, passing verdict, and assessment')
    elif report.get('reviewer_id') != reviewer_id:
        raise ValueError('Reviewer report needs the matching reviewer identity, passing verdict, and assessment')
    if is_v2(task):
        findings, counts = validate_v2_report(report, reviewer_id, collected_finding_reporters(task))
        review_key = {key: receipt['input_identity'].get(key)
                      for key in REVIEW_IDENTITY_KEYS if key in current}
        review_key['reviewer_id'] = reviewer_id
        if report.get('verdict') == 'fail':
            raise ReviewRoundFailed('Reviewer report carries a failing verdict; the round registers as failed',
                                    counts, findings, report, review_key)
        if counts.get('blocking'):
            raise BlockingFindingsError('Report claims a passing verdict with ' + str(counts['blocking']) +
                                        ' blocking findings still open; necessary findings must be cleared before the verdict is pass',
                                        counts, findings, report, review_key)
    else:
        findings, counts = None, findings_counts(report)
        if report.get('verdict') == 'fail':
            raise ReviewRoundFailed('Reviewer report carries a failing verdict; the round registers as failed', counts)
        if (report.get('verdict') != 'pass'
                or not isinstance(report.get('assessment'), str) or not report['assessment'].strip()):
            raise ValueError('Reviewer report needs the matching reviewer identity, passing verdict, and assessment')
        if counts.get('blocking'):
            raise ValueError('Report claims a passing verdict with ' + str(counts['blocking']) +
                             ' blocking findings still open; necessary findings must be cleared before the verdict is pass')
    prior = stage.get('last_review', {})
    if is_v2(task):
        prior_reviewer = reviewer_key(prior.get('reviewer_id'))
        report_identity = reviewer_id
    else:
        prior_reviewer = prior.get('reviewer_id')
        report_identity = report.get('reviewer_id')
    if (prior.get('tree') == report['reviewed']['tree']
            and (prior.get('acceptance') != current['acceptance']
                 or prior.get('acceptance_revision') != current['acceptance_revision'])
            and prior_reviewer != report_identity):
        reason = report.get('replacement_reason')
        if not isinstance(reason, str) or not reason.strip() or report.get('scope') != 'full':
            raise ValueError('Acceptance-only changes need the original reviewer or a documented full replacement review')
    return report


def verify_component_event(task, stage, obligation, mode, ref, parent, expected):
    if not ref:
        raise ValueError('Component obligation requires an observed event; register one or recreate the receipt')
    ev.verify_artifact(parent, ref)
    event = read(ev.resolve_file(parent, ref['path']))
    if not isinstance(event, dict):
        raise ValueError('Component event must be a JSON object')
    event_path = str(ev.resolve_file(parent, ref['path']).resolve())
    if event_path not in {str(Path(value).resolve()) for value in task['events']}:
        raise ValueError('Component event is not registered to this task')
    if (event.get('task_id'), event.get('stage_id'), event.get('component'), event.get('mode'), event.get('status')) != (task['task_id'], stage['id'], obligation, mode, 'success'):
        raise ValueError('A successful component event bound to this task/stage/mode is required')
    if event.get('observer') not in ('zcode_hook', 'agent_declared'):
        raise ValueError('Component event observer is unsupported')
    if mode == 'native' and event.get('observer') != 'zcode_hook':
        raise ValueError('Native mode requires a host-observed event')
    if task['host']['status'] == 'events_observed' and event.get('observer') != 'zcode_hook':
        raise ValueError('This task has host observation enabled; manual events cannot replace it')
    if event.get('observer') == 'zcode_hook':
        binding = read(Path(task['record_path'] + '.events') / 'binding.json')
        sessions = set(binding.get('previous_sessions', [])) | {binding['session_id']}
        if event.get('session_id') not in sessions:
            raise ValueError('Component event session is not bound to this task')
        raw_ref = event['raw_event_ref']
        ev.verify_artifact(parent, raw_ref)
        raw_event = read(ev.resolve_file(parent, raw_ref['path']))
        if not isinstance(raw_event, dict):
            raise ValueError('Raw host event must be a JSON object')
        raw_name = raw_event.get('hook_event_name', raw_event.get('hookEventName'))
        raw_session = raw_event.get('session_id', raw_event.get('sessionId'))
        raw_tool = raw_event.get('tool_name', raw_event.get('toolName'))
        raw_input = raw_event.get('tool_input', raw_event.get('toolInput', {}))
        raw_response = raw_event.get('tool_response', raw_event.get('toolResponse', {}))
        raw_path = raw_input.get('file_path') if isinstance(raw_input, dict) else None
        response_path = raw_response.get('filePath', raw_response.get('file_path')) if isinstance(raw_response, dict) else None
        response_content = raw_response.get('content') if isinstance(raw_response, dict) else None
        raw_path = Path(raw_path or '')
        response_path = Path(response_path or '')
        if not raw_path.is_absolute():
            raw_path = Path(task['repo']) / raw_path
        if not response_path.is_absolute():
            response_path = Path(task['repo']) / response_path
        if (raw_name != 'PostToolUse' or raw_session != event['session_id'] or raw_tool != 'Read'
                or str(raw_path.resolve()) != str(Path(expected).resolve())
                or str(response_path.resolve()) != str(Path(expected).resolve())
                or not isinstance(response_content, str)
                or hashlib.sha256(response_content.encode('utf-8')).hexdigest() != event['source_hash']
                or any(raw_response.get(key) is True for key in ('isError', 'is_error', 'truncated'))):
            raise ValueError('Raw host event does not prove a complete read of this component source')
    if event.get('observer') == 'agent_declared':
        ev.verify_artifact(parent, event['execution_proof'])
    if str(Path(event.get('source', '')).resolve()) != str(Path(expected).resolve()):
        raise ValueError('Component event source identity mismatch')
    if event.get('source_hash') != ev.sha(expected):
        raise ValueError('Component event source hash differs from current source')
    return event


def verify_receipt(task, stage, receipt_path):
    receipt_path = Path(receipt_path)
    receipt = read(receipt_path)
    if (receipt['task_id'], receipt['stage_id']) != (task['task_id'], stage['id']):
        raise ValueError('Receipt task/stage identity mismatch')
    if receipt['obligation_id'] not in declared_obligations(stage) + ['output']:
        raise ValueError('Unexpected obligation')
    if receipt['mode'] not in ('native', 'read', 'reuse', 'degraded'):
        raise ValueError('Invalid component mode')
    if receipt['mode'] == 'degraded':
        raise ValueError('Degraded receipt preserves a limitation; it cannot satisfy a required stage')
    if not receipt.get('adaptation', '').strip():
        raise ValueError('Component adaptation is required')
    if receipt['verification'] != 'pass':
        raise ValueError('Stage verification is not pass')
    if stage['id'] in ACCEPTANCE_STAGES and not {'conditions', 'acceptance'} <= receipt['input_identity'].keys():
        raise ValueError('Original conditions and acceptance identity required; recheck legacy review/closure')
    verify_identity(task, receipt['input_identity'])
    # Rules added after a release bind records of the current rules only: a ledger of a released rule
    # source is read and closed with the semantics it was written under (item 140 ruling).
    current = not released(task)
    if current and receipt['obligation_id'] == 'output' and receipt.get('sources'):
        raise ValueError('output receipts verify execution artifacts and carry no component sources; '
                         'a workflow document is not a component receipt')
    if current:
        pins_before_checks(task, receipt['input_identity'].get('pinned', {}), receipt.get('checks', []),
                           receipt_path.parent)
    refs = receipt['sources'] + receipt['artifacts']
    if receipt.get('refile'):
        refs.append(receipt['refile']['source_receipt'])
    for item in refs:
        ev.verify_artifact(receipt_path.parent, item)
    if stage['id'] == 'verify' and not receipt.get('checks'):
        raise ValueError('Actual verification needs at least one captured check')
    if stage.get('doctor_check') and not any(item.get('role') == 'doctor' for item in receipt.get('checks', [])):
        raise ValueError('Doctor-gated interaction verification needs a captured doctor check proving the running instance; run the project doctor via the run tool and pass --doctor-check')
    for check_ref in receipt.get('checks', []):
        ev.verify_artifact(receipt_path.parent, check_ref)
        check_path = ev.resolve_file(receipt_path.parent, check_ref['path'])
        tree = ev.code_tree(task['repo'])
        verified_check(task, check_path, tree)
    if not receipt['artifacts'] and not receipt.get('review'):
        raise ValueError('Verified stage needs output artifacts')
    if receipt['obligation_id'] != 'output':
        expected = task.get('component_sources', {}).get(receipt['obligation_id'])
        actual = [str(ev.resolve_file(receipt_path.parent, item['path']).resolve()) for item in receipt['sources']]
        problem = component_source_problem(receipt['obligation_id'], expected) if expected and current else None
        if not expected or problem or str(Path(expected).resolve()) not in actual:
            raise ValueError('Target component canonical source identity missing'
                             + (': the registered source ' + problem if problem else ''))
        if receipt['mode'] in ('native', 'read', 'reuse'):
            event = verify_component_event(task, stage, receipt['obligation_id'], receipt['mode'],
                                           receipt.get('observed_event_ref'), receipt_path.parent, expected)
            if event.get('source_hash') not in {source['sha256'] for source in receipt['sources']
                                                if str(ev.resolve_file(receipt_path.parent, source['path']).resolve()) == str(Path(expected).resolve())}:
                raise ValueError('Component event source hash differs from captured source')
    if stage.get('independent'):
        if (receipt['independent'] is not True
                or not isinstance(receipt.get('reviewer_id'), str)
                or (not reviewer_key(receipt.get('reviewer_id')) if is_v2(task)
                    else not receipt.get('reviewer_id').strip())):
            raise ValueError('Independent reviewer required')
        if is_v2(task):
            receipt['reviewer_id'] = normalize_reviewer_id(receipt.get('reviewer_id'))
    if stage['id'] in REVIEW_AXES:
        receipt['review_report'] = verify_review(task, stage, receipt, receipt_path.parent)
    elif receipt.get('review'):
        raise ValueError('Reviewer report applies only to Standards and Spec')
    if receipt['mode'] == 'reuse':
        if not receipt.get('reuse_check'):
            raise ValueError('Reuse needs applicability verification')
        ev.verify_artifact(receipt_path.parent, receipt['reuse_check'])
    return receipt


def receipt_problems(task, stage):
    """Receipt-level verification only; independent of the stage status field."""
    try:
        receipts = [verify_receipt(task, stage, p) for p in stage['receipts']]
        failures = obligation_failures(stage, receipts)
        if failures:
            raise ValueError('Stage obligation set mismatch: ' + '; '.join(failures))
        if stage.get('independent'):
            others = [read(p) for s in task['stages'] if s['id'] in REVIEW_AXES
                      and s['id'] != stage['id'] and s['status'] == 'passed' for p in s['receipts']]
            if is_v2(task):
                same_reviewer = any(reviewer_key(a.get('reviewer_id')) == reviewer_key(b.get('reviewer_id'))
                                    for a in receipts for b in others)
            else:
                same_reviewer = any(a.get('reviewer_id') == b.get('reviewer_id')
                                    for a in receipts for b in others)
            if same_reviewer:
                raise ValueError('Standards and Spec require separate reviewers')
        return []
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return [stage['id'] + ': ' + str(exc)]


def problems(task, stage):
    if stage['status'] != 'passed':
        return ['stage ' + stage['id'] + ' is ' + stage['status']]
    return receipt_problems(task, stage)


def refresh(task):
    for stage in task['stages']:
        deps = [s for s in task['stages'] if s['id'] in stage['depends_on']]
        if stage['status'] == 'passed':
            errors = receipt_problems(task, stage)
            if errors or any(s['status'] != 'passed' for s in deps):
                reason = errors or ['Dependency changed']
                stage['status'] = 'needs_verification'
                stage['invalidated_reason'] = reason
                stage.setdefault('invalidation_history', []).append({'at': time.time(), 'reason': reason})
                task['status'] = 'IN_PROGRESS'
        elif stage['status'] == 'needs_verification' and stage.get('receipts') and not stage.get('recheck_required'):
            # A stage demoted only by a dependency failure still holds valid evidence
            # once the dependency recovers; revalidate instead of forcing manual replay.
            if all(s['status'] == 'passed' for s in deps) and not receipt_problems(task, stage):
                stage['status'] = 'passed'
                stage.pop('invalidated_reason', None)
                stage.setdefault('revalidations', []).append({'at': time.time()})
    if task['stages'] and ac.problems(task) and task['status'] == 'VERIFIED':
        task['status'] = 'IN_PROGRESS'


def round_totals(stage):
    """Dispatched rounds on one review stage split by registered outcome."""
    totals = {'passed': 0, 'failed': 0, 'voided': 0, 'pending': 0}
    for record in stage.get('review_rounds', []):
        outcome = record.get('outcome')
        status = outcome.get('status') if isinstance(outcome, dict) else None
        totals[status if status in totals else 'pending'] += 1
    return totals


def clean_round_registered(task):
    """Both review axes passed on the same delivery tree with zero necessary findings."""
    axes = [s for s in task['stages'] if s['id'] in REVIEW_AXES]
    if len(axes) < len(REVIEW_AXES) or not all(s['status'] == 'passed' for s in axes):
        return False
    trees = set()
    for stage in axes:
        rounds = stage.get('review_rounds', [])
        if not rounds:
            return False
        outcome = rounds[-1].get('outcome') or {}
        # A passing verdict without listed findings carries no recorded counts; the verdict
        # itself claims no open necessary findings, so missing counts read as zero here.
        if outcome.get('status') != 'passed' or outcome.get('blocking', 0) != 0:
            return False
        trees.add(rounds[-1]['tree'])
    return trees == {task.get('acceptance', {}).get('tree')}


def view(task):
    labels = {'pending': '待开始', 'passed': '通过', 'needs_verification': '待验证', 'blocked': '受阻'}
    lines = [f"目标：{task['goal']} | 修订 {len(task['revisions'])} | 本地 {task['status']} | 宿主 {task['host']['status']}",
             '| 阶段 | 所需组件 | 通过依据 | 状态 |', '|---|---|---|---|']
    for s in task['stages']:
        lines.append('| ' + ' | '.join([s['id'] + ' · ' + s['goal'], ', '.join(s['components']) or '核心流程',
                                        s['done_when'], labels[s['status']]]) + ' |')
        if s['id'] in REVIEW_AXES:
            totals = round_totals(s)
            lines.append(s['id'] + ' 评审轮：派发 ' + str(sum(totals.values())) +
                         '，通过 ' + str(totals['passed']) + '，失败 ' + str(totals['failed']) +
                         '，作废 ' + str(totals['voided']) + '，无结果 ' + str(totals['pending']))
    if clean_round_registered(task):
        lines.append('干净轮已登记，评审到此为止，建议项记后续事项')
    # Obligation names and source gaps come from one mapping; a pending optional gap is not a debt.
    lines.append('义务映射：' + ' | '.join(
        s['id'] + '=' + '+'.join(o['id'] + ('(必需,执行产物)' if o['type'] == 'output' else
                                             '(必需,组件)' if o['required'] else '(可选,组件)')
                                 for o in obligations_of(s)) for s in task['stages']))
    availability = component_availability(task)
    if availability:
        lines.append('组件来源：' + '；'.join(
            name + (' 可用' if item['status'] == 'available' else
                    ' 必需来源缺失（派前阻塞：安装或登记规范路径后再派）' if item['required'] else
                    ' 不可用（可选，未装；保留执行产物验证输出）')
            for name, item in sorted(availability.items())))
    return '\n'.join(lines)


def verify_reading(metric, key):
    """One context reading is measured tokens with their own basis, or exactly unavailable."""
    if metric == {'basis': 'unavailable'}:
        return
    if (not isinstance(metric, dict) or metric.get('basis') == 'unavailable'
            or type(metric.get('tokens')) is not int or metric['tokens'] < 0
            or not isinstance(metric.get('basis'), str) or not metric['basis'].strip()):
        raise ValueError('Cost ' + key + ' needs {"tokens": <non-negative integer>, "basis": <non-empty string>} '
                         'or exactly {"basis": "unavailable"}')


STAGE_COST_SCHEMA = 'personal-coding/cost-stage/1'
UNAVAILABLE = {'basis': 'unavailable'}
USAGE_FIELDS = ('input_tokens', 'output_tokens', 'total_tokens', 'cache_read_tokens', 'cache_write_tokens')
# Counts of one part of a stage cost: the requests counted up to the stage boundary, their tokens, and what their
# records show of failure, abort, retry and missing usage. Units and keys are those of the cost rollup (docs/COST.md).
STAGE_COUNTS = ('requests_count', *USAGE_FIELDS, 'failed_requests', 'aborted_requests', 'retried_requests',
                'requests_without_usage')
STAGE_COVERAGE_COUNTS = ('requests_total', 'usage_complete', 'stage_mapped', 'stage_unmapped')


def whole(value):
    """A count: an integer that is not negative; True and 1.0 are not counts."""
    return type(value) is int and value >= 0


def cost_moment(value):
    """POSIX time of an ISO-8601 moment, taken as UTC where it has no zone, read as cost_rollup.moment reads it;
    None for anything else."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value[:-1] + '+00:00' if value.endswith('Z') else value)
    except ValueError:
        return None
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()


def verify_stage_cost(cost):
    """The usage of the requests up to one stage boundary as docs/COST.md defines it, or exactly unavailable.
    A missing or unknown number is never filled in with 0: an unreadable part is unavailable, a lower bound says so."""
    if cost == UNAVAILABLE:
        return
    where = 'Cost cumulative'
    if not isinstance(cost, dict) or cost.get('schema') != STAGE_COST_SCHEMA:
        raise ValueError(where + ' needs schema ' + STAGE_COST_SCHEMA)
    if any(not isinstance(cost.get(key), str) or not cost[key].strip() for key in ('basis', 'stage', 'session')):
        raise ValueError(where + ' needs a non-empty basis, the stage it was read for and the session it was read of')
    window = cost.get('window')
    start, until = (cost_moment(window.get(key)) if isinstance(window, dict) else None for key in ('from', 'until'))
    if (not isinstance(window, dict) or window.get('basis') not in ('explicit', 'ledger')
            or (window.get('from') is not None and start is None) or until is None):
        raise ValueError(where + ' window needs basis "explicit" or "ledger", until as an ISO-8601 moment and from as '
                                   'one or null for the beginning of time')
    if start is not None and start > until:
        raise ValueError(where + ' window opens after it closes: from is later than until')

    def part(key):
        box = cost.get(key)
        if box == UNAVAILABLE:
            return None
        if not isinstance(box, dict) or any(not whole(box.get(name)) for name in STAGE_COUNTS):
            raise ValueError(where + ' ' + key + ' needs the request and token counts of docs/COST.md as '
                                       'non-negative integers, or exactly {"basis": "unavailable"}')
        fields = box.get('unknown_fields')
        if (not isinstance(fields, list) or any(field not in USAGE_FIELDS for field in fields)
                or fields != sorted(set(fields))):
            raise ValueError(where + ' ' + key + ' unknown_fields must list distinct usage fields in sorted order')
        if (box['requests_without_usage'] > box['requests_count']
                or (box['requests_without_usage'] and len(fields) != len(USAGE_FIELDS))):
            raise ValueError(where + ' ' + key + ' counts a request without usage among more requests than it has, '
                                       'or without listing every usage field as unknown')
        return box

    main, child, total = (part(key) for key in ('main_total', 'child_total', 'total'))
    if (main is None or child is None) != (total is None):
        raise ValueError(where + ' total is unavailable exactly when main_total or child_total is')
    if total is not None:
        # The parent's total counts each request of the main session and of its children once, never twice.
        counted = {name: main[name] + child[name] for name in STAGE_COUNTS}
        counted['unknown_fields'] = sorted(set(main['unknown_fields']) | set(child['unknown_fields']))
        if any(total.get(name) != value for name, value in counted.items()):
            raise ValueError(where + ' total must count each request of main_total and child_total exactly once')
    coverage = cost.get('coverage')
    coverage = coverage if isinstance(coverage, dict) else {}
    children = coverage.get('children_without_records')
    if (not isinstance(children, list) or any(not isinstance(item, str) or not item.strip() for item in children)
            or children != sorted(set(children))):
        raise ValueError(where + ' coverage.children_without_records must list distinct session ids in sorted order')
    counts = [coverage.get(name) for name in STAGE_COVERAGE_COUNTS]
    ratios = [coverage.get(name) for name in ('usage_complete_ratio', 'stage_coverage_ratio')]
    if total is None:
        if any(value is not None for value in counts + ratios):
            raise ValueError(where + ' coverage counts and ratios are null while total is unavailable, never 0')
        unmapped = False
    else:
        if any(not whole(value) for value in counts):
            raise ValueError(where + ' coverage counts must be non-negative integers')
        requests, complete, mapped, missed = counts
        # A request of another stage is neither mapped here nor unmapped, so the two counts need not add up to the
        # whole; they never exceed it.
        if (mapped != total['requests_count'] or mapped + missed > requests or complete > requests
                or (total['unknown_fields'] or total['requests_without_usage']) and complete == requests
                or complete > requests - total['requests_without_usage']):
            raise ValueError(where + ' coverage must count the requests of total, with those in no window unmapped '
                                       'and those lacking a field not usage-complete')
        if ratios != [complete / requests if requests else None, mapped / requests if requests else None]:
            raise ValueError(where + ' coverage ratios must be their counts over requests_total, null when it is 0')
        unmapped = bool(missed)
    unknown, compactions, lower = cost.get('unknown'), cost.get('compactions'), cost.get('lower_bound')
    if (not isinstance(unknown, list) or unknown != sorted(set(unknown))
            or any(not isinstance(item, str) or not item.strip() for item in unknown)):
        raise ValueError(where + ' unknown must list what is unknown as distinct strings in sorted order')
    if compactions is not None and not whole(compactions):
        raise ValueError(where + ' compactions must be a count of compactions or null when unknown, never 0 by default')
    if ('compactions' in unknown) != (compactions is None):
        raise ValueError(where + ' names compactions in unknown exactly while compactions is null')
    if total is not None and counts[3] and 'unmapped_requests' not in unknown:
        raise ValueError(where + ' names unmapped requests in unknown while coverage counts them')
    if type(lower) is not bool or lower != (total is None or child is None or unmapped or bool(children)
                                            or (total is not None and bool(total['unknown_fields']))):
        raise ValueError(where + ' lower_bound must be true exactly while a part is unavailable, a usage field is '
                                   'unknown, a request is unmapped or a child left no records')


def declared_cost(path):
    unread = ('Stage completion needs --cost, a JSON object with basis, the non-empty source of its measurement, '
              'and at least one of cumulative, the usage of the requests up to the stage boundary, or last_request, '
              'the context size of the latest request; {"basis": "unavailable"} is the shape of one part that cannot '
              'be read, not of the file, which is then {"basis": "<why it cannot be read>", '
              '"last_request": {"basis": "unavailable"}}')
    if not path:
        raise ValueError(unread)
    cost = read(path)
    if not isinstance(cost, dict) or not isinstance(cost.get('basis'), str) or not cost['basis'].strip():
        raise ValueError('Cost declaration needs a non-empty basis describing its measurement source')
    if 'cumulative' in cost:
        verify_stage_cost(cost['cumulative'])
    if 'last_request' not in cost and 'cumulative' not in cost:
        raise ValueError(unread)
    for key in ('tokens', 'duration_ms'):
        # NaN is never below zero and infinity never negative: a measurement is a finite number.
        value = cost.get(key)
        if key in cost and (type(value) not in (int, float) or value < 0
                            or type(value) is float and not math.isfinite(value)):
            raise ValueError('Cost ' + key + ' must be a non-negative number')
    for key in ('last_request', 'main_total', 'child_total'):
        if key in cost:
            verify_reading(cost[key], key)
    keys = ('tokens', 'duration_ms', 'basis', 'note', 'last_request', 'main_total', 'child_total', 'cumulative')
    return {key: cost[key] for key in keys if key in cost}


def child_peak_cost(paths):
    """Highest last_request reading across child-context cost files, shaped like one reading; a file of the
    stage-cost shape without a last_request contributes no reading."""
    readings = [declared_cost(path).get('last_request') for path in paths]
    readable = [r for r in readings if r and 'tokens' in r]
    if not readable:
        return {'basis': 'unavailable'}
    peak = max(readable, key=lambda reading: reading['tokens'])
    return {'tokens': peak['tokens'],
            'basis': 'max of ' + str(len(readable)) + ' child readings; ' + peak['basis']}


def resolve_commit(repo, value):
    return ev.git(repo, 'rev-parse', '--verify', str(value) + '^{commit}')


def commit_changes_tree(repo, commit):
    """False for an empty/no-op commit whose tree matches every parent."""
    line = ev.git(repo, 'rev-list', '--parents', '-n', '1', commit)
    parts = line.split()
    if len(parts) < 2:
        return True
    tree = ev.commit_tree(repo, commit)
    return any(ev.commit_tree(repo, parent) != tree for parent in parts[1:])


def validate_fix_commit(repo, entry, raw_commit):
    """The closure fix commit must descend from the first-seen head and change the tree."""
    if not isinstance(raw_commit, str) or not raw_commit.strip():
        raise ValueError('closure needs a fix commit')
    try:
        fix_commit = resolve_commit(repo, raw_commit.strip())
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError('Finding closure needs an existing fix commit: ' + str(exc))
    if not ev.is_ancestor(repo, fix_commit, 'HEAD'):
        raise ValueError('Fix commit is not part of the current HEAD')
    first_seen = entry.get('first_seen') if isinstance(entry.get('first_seen'), dict) else {}
    baseline = first_seen.get('head')
    if not isinstance(baseline, str) or not baseline.strip():
        raise ValueError('Finding has no recorded first-seen head; cannot validate its fix commit')
    try:
        baseline_commit = resolve_commit(repo, baseline.strip())
    except (OSError, subprocess.CalledProcessError):
        raise ValueError('Finding first-seen head is not a real commit')
    if fix_commit == baseline_commit or not ev.is_ancestor(repo, baseline_commit, fix_commit):
        raise ValueError('Fix commit must be a later commit than the finding first-seen head')
    if ev.commit_tree(repo, fix_commit) == ev.commit_tree(repo, baseline_commit):
        raise ValueError('Fix commit does not change the code tree from the finding first-seen head')
    if not commit_changes_tree(repo, fix_commit):
        raise ValueError('Fix commit does not change the code tree; a no-op commit cannot close a finding')
    return fix_commit


def closure_problems(task):
    """Every open blocking finding must carry a valid independent closure on the current commit."""
    if not is_v2(task):
        return []
    problems = []
    repo = task['repo']
    parent = Path(task['record_path']).parent
    tree = ev.code_tree(repo)
    head_value = ev.head(repo)
    for finding_id, entry in sorted(task.get('findings', {}).items()):
        if entry.get('blocking') and entry.get('status') != 'closed':
            problems.append('open blocking finding ' + finding_id + ' (' + str(entry.get('severity')) + ')')
        if entry.get('status') == 'closed':
            closure = entry.get('closure')
            try:
                if not isinstance(closure, dict) or closure.get('status') != 'closed':
                    raise ValueError('closure record is missing')
                reviewer = normalize_reviewer_id(closure.get('reviewer_id'))
                if reviewer in finding_reporters(entry):
                    raise ValueError('closure reviewer must differ from the reviewers who raised or reopened the finding')
                validate_fix_commit(repo, entry, closure.get('fix_commit'))
                ev.verify_artifact(parent, closure.get('evidence'))
                ev.verify_artifact(parent, closure.get('retest'))
                retest = ev.resolve_file(parent, closure['retest']['path'])
                ev.verify_check(retest, repo, tree, head_value=head_value, require_trusted=True)
            except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
                problems.append('finding ' + finding_id + ' closure invalid: ' + str(exc))
    return problems


def review_records(task):
    """Review records derived from current receipts and their archived reports, never null verdicts."""
    reviews = []
    for stage in task['stages']:
        if stage['id'] not in REVIEW_AXES:
            continue
        for receipt_path in stage.get('receipts', []):
            receipt = read(receipt_path)
            verdict = None
            ref = receipt.get('review')
            if isinstance(ref, dict):
                ev.verify_artifact(Path(receipt_path).parent, ref)
                report = read(ev.resolve_file(Path(receipt_path).parent, ref['path']))
                if not isinstance(report, dict):
                    raise ValueError('Reviewer report must be a JSON object')
                verdict = report.get('verdict')
            reviews.append({'stage': stage['id'], 'reviewer_id': reviewer_key(receipt.get('reviewer_id')),
                            'report': ref, 'verdict': verdict,
                            'tree': receipt.get('input_identity', {}).get('tree'),
                            'head': receipt.get('input_identity', {}).get('head')})
    return reviews


def finding_records(task):
    findings = {}
    for finding_id, entry in sorted(task.get('findings', {}).items()):
        findings[finding_id] = {'severity': entry.get('severity'), 'blocking': entry.get('blocking'),
                                'kind': entry.get('kind'), 'status': entry.get('status'),
                                'reopen_count': entry.get('reopen_count', 0),
                                'closure': entry.get('closure') if entry.get('status') == 'closed' else None}
    return findings


PR_PATTERN = re.compile(r'^(?:\d+|#\d+|[\w.-]+/[\w.-]+#\d+|https?://\S+/pull/\d+)$')


def closeout_mapping_problems(repo, head, base, pr, ci_sha, ci_parent, require_remote=True):
    """Validate recorded PR/base/CI mapping against real commits and the current HEAD."""
    problems = []
    base_canonical = None
    if not isinstance(base, str) or not base.strip():
        problems.append('closeout base commit is missing')
    else:
        try:
            base_canonical = resolve_commit(repo, base.strip())
        except (OSError, subprocess.CalledProcessError):
            problems.append('closeout base is not a real commit: ' + base)
        else:
            if not ev.is_ancestor(repo, base_canonical, head):
                problems.append('closeout base is not an ancestor of current HEAD')
    if pr is None or (isinstance(pr, str) and not pr.strip()):
        if require_remote:
            problems.append('closeout PR identifier is missing')
    elif not isinstance(pr, str) or not PR_PATTERN.match(pr.strip()):
        problems.append('closeout PR identifier is malformed: ' + repr(pr))
    if isinstance(ci_sha, str):
        ci_sha = ci_sha.strip() or None
    if isinstance(ci_parent, str):
        ci_parent = ci_parent.strip() or None
    if require_remote and ci_sha is None:
        problems.append('closeout ci_sha (CI-tested commit) is missing')
    if ci_parent is not None and ci_sha is None:
        problems.append('closeout ci_parent requires ci_sha')
    if ci_sha is not None:
        if not isinstance(ci_sha, str):
            problems.append('closeout ci_sha must be a commit string: ' + repr(ci_sha))
        else:
            try:
                ci_canonical = resolve_commit(repo, ci_sha)
            except (OSError, subprocess.CalledProcessError):
                problems.append('closeout ci_sha is not a real commit: ' + ci_sha)
            else:
                parent_canonical = None
                if ci_parent is not None:
                    try:
                        parent_canonical = resolve_commit(repo, str(ci_parent))
                    except (OSError, subprocess.CalledProcessError):
                        problems.append('closeout ci_parent is not a real commit: ' + str(ci_parent))
                parents = ev.git(repo, 'rev-list', '--parents', '-n', '1', ci_canonical).split()[1:]
                if ci_canonical == head:
                    if parent_canonical is not None and parent_canonical not in parents:
                        problems.append('closeout ci_parent is not a consistent parent of ci_sha')
                elif parent_canonical is None:
                    problems.append('closeout ci_sha differs from current HEAD and needs ci_parent mapping to HEAD')
                elif parent_canonical != head:
                    problems.append('closeout ci_parent does not map ci_sha to current HEAD')
                else:
                    if head not in parents:
                        problems.append('closeout ci_parent is not a parent of ci_sha')
                    if base_canonical is not None and base_canonical not in parents:
                        problems.append('closeout base is not a parent of ci_sha')
    return problems


def project_docs_fingerprint(repo):
    """Digest of the repository Markdown project documentation baseline (outside .git)."""
    root = Path(repo)
    files = []
    for path in sorted(root.rglob('*.md')):
        if '.git' in path.parts or path.is_symlink() or not path.is_file():
            continue
        files.append({'path': str(path.relative_to(root)), 'sha256': ev.sha(path)})
    payload = json.dumps(files, sort_keys=True, ensure_ascii=False).encode()
    return {'scope': 'repository markdown files (*.md) outside .git', 'files': files,
            'digest': hashlib.sha256(payload).hexdigest()}


def closeout_record(task, args=None):
    """Closure record: final commit, acceptance summary, independent review evidence and finding status."""
    repo = task['repo']
    head_value = ev.head(repo)
    tree = ev.code_tree(repo)
    previous = task.get('closeout') if isinstance(task.get('closeout'), dict) else {}
    if not previous:
        for archived in reversed(task.get('closeout_history') or []):
            if isinstance(archived, dict):
                previous = archived
                break

    def supplied(attribute):
        value = getattr(args, attribute, None) if args is not None else None
        return value.strip() if isinstance(value, str) and value.strip() else None

    explicit = {key: supplied(key) for key in ('pr', 'base', 'ci_sha', 'ci_parent')}
    explicit_remote = any(explicit[key] is not None for key in explicit)
    local_only_arg = bool(getattr(args, 'local_only', False)) if args is not None else False
    if local_only_arg and explicit_remote:
        raise ValueError('--local-only cannot be combined with explicit PR/base/CI mapping fields')
    if local_only_arg:
        local_only = True
    elif explicit_remote:
        local_only = False
    else:
        local_only = previous.get('local_only') is True
    if local_only and any(previous.get(key) for key in ('pr', 'ci_sha', 'ci_parent')):
        raise ValueError('Local-only closeout cannot erase recorded PR/CI mapping; supply remote mapping fields')
    if explicit['pr'] is not None:
        tracked = explicit['pr']
    elif local_only:
        tracked = ''
    else:
        tracked = previous.get('pr') or ''
    base_input = explicit['base'] or previous.get('base') or task.get('base')
    if explicit['ci_sha'] is not None:
        ci_sha_input = explicit['ci_sha']
    elif local_only:
        ci_sha_input = ''
    else:
        ci_sha_input = previous.get('ci_sha') or ''
    if explicit['ci_parent'] is not None:
        ci_parent_input = explicit['ci_parent']
    elif local_only:
        ci_parent_input = ''
    elif (explicit['ci_sha'] is not None
          and str(explicit['ci_sha']).strip() != str(previous.get('ci_sha') or '').strip()):
        ci_parent_input = ''
    else:
        ci_parent_input = previous.get('ci_parent') or ''
    mapping_errors = closeout_mapping_problems(repo, head_value, base_input, tracked,
                                               ci_sha_input, ci_parent_input,
                                               require_remote=not local_only)
    if mapping_errors:
        raise ValueError('Invalid closeout mapping: ' + '; '.join(mapping_errors))
    base_value = resolve_commit(repo, base_input.strip())
    ci_sha_value = (resolve_commit(repo, ci_sha_input.strip())
                    if isinstance(ci_sha_input, str) and ci_sha_input.strip() else '')
    ci_parent_value = (resolve_commit(repo, ci_parent_input.strip())
                       if isinstance(ci_parent_input, str) and ci_parent_input.strip() else '')
    acceptance = task.get('acceptance') or {}
    evidence = []
    for stage in task['stages']:
        for receipt_path in stage.get('receipts', []):
            receipt = read(receipt_path)
            if receipt.get('review'):
                evidence.append(receipt['review'])
            evidence.extend(receipt.get('checks', []))
            evidence.extend(receipt.get('artifacts', []))
    for observation in acceptance.get('observations', []):
        evidence.extend(observation.get('evidence', []))
    reviews = review_records(task)
    findings = finding_records(task)
    trusted_binding = ev.trusted_config_binding(repo)
    record = {'at': time.time(), 'repo': repo, 'pr': tracked, 'base': base_value,
              'head': head_value, 'tree': tree,
              'repo_root': trusted_binding['repo_root'],
              'trusted_config': trusted_binding['trusted_config'],
              'ci_sha': ci_sha_value, 'ci_parent': ci_parent_value,
              'acceptance': {'report': acceptance.get('report'), 'digest': digest(acceptance),
                             'revision': len(task.get('acceptance_history', [])),
                             'tree': acceptance.get('tree'), 'head': acceptance.get('head'),
                             'conditions': [{'id': c['id'], 'requirement': c['requirement'], 'target': c['target']}
                                            for c in task.get('conditions', [])],
                             'observations': [{'id': o['id'], 'status': o['status']}
                                              for o in acceptance.get('observations', [])]},
              'rules_hash': ev.sha(RULES), 'rules_version': read(RULES).get('version'),
              'project_docs': project_docs_fingerprint(repo),
              'reviews': reviews, 'findings': findings, 'evidence': evidence,
              'attestation': 'caller-declared records checked for identity and hashes; semantic quality needs review'}
    if local_only:
        record['local_only'] = True
    return record


def adaptation_mismatch(task, stage, receipt_paths, declared):
    """The refusal for a declared adaptation the bound receipts contradict, read from the receipts alone;
    None when nothing is declared, the receipts agree, or one fails verification, which the completion
    then reports in its own order."""
    if not declared:
        return None
    try:
        receipts = [verify_receipt(task, stage, p) for p in receipt_paths]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    carried = sorted({r['adaptation'] for r in receipts})
    if carried == [declared]:
        return None
    return DeclarationMismatch('Adaptation mismatch: completion declares ' + declared +
                               ' but receipts carry ' + ', '.join(carried))


def register_failure(task, stage, error, status, attempt=None, blocked_by=None):
    """Put one failed completion on the record: the stage status and its error, what blocks the stage when
    something does, one attempt-history entry naming the attempt it spent (none when the completion was refused
    before spending one), and the task status that follows. The caller saves, once the record is whole."""
    stage['status'] = status
    stage['last_error'] = error
    if blocked_by is not None:
        stage['blocked_by'] = blocked_by
    entry = {} if attempt is None else {'attempt': attempt}
    entry.update(error=error, at=time.time())
    stage.setdefault('attempt_history', []).append(entry)
    task['status'] = 'BLOCKED' if status == 'blocked' else 'IN_PROGRESS'


def operate(args):
    # An explicitly empty adaptation is neither omitted nor an identifier: refused before the record is read.
    if getattr(args, 'adaptation', None) is not None and not args.adaptation.strip():
        raise DeclarationMismatch('--adaptation was given as an empty value; omit it to leave the adaptation '
                                  'undeclared, or pass the identifier every bound receipt carries')
    with locked(args.record) as path:
        task = load(path)
        refresh(task)
        if args.command == 'next':
            stage = next((s for s in task['stages'] if s['status'] not in ('passed', 'blocked')
                          and all(stage_by_id(task, dep)['status'] == 'passed' for dep in s['depends_on'])), None)
            save(path, task)
            print(json.dumps(stage, ensure_ascii=False) if args.json else view(task))
            return 0
        if args.command == 'finish':
            if ev.volatile(path):
                save(path, task)
                raise ValueError('Record location is periodically purged; VERIFIED evidence would not persist')
            if args.follow_ups:
                task['follow_ups'] = capture_follow_ups(args.follow_ups)
            missing = (ac.problems(task) if task['stages'] else []) + ['operation ' + k + ' remains unknown; reconcile before retry' for k, v in task.get('operations', {}).items() if v['status'] == 'unknown'] + [p for s in task['stages'] for p in problems(task, s)]
            if is_v2(task) and task['stages']:
                if ev.commit_tree(task['repo']) != ev.code_tree(task['repo']):
                    missing.append('final commit does not contain the delivered tree; commit the delivered changes first')
                missing.extend(closure_problems(task))
                missing.extend(dispatch_problems(task))
                missing.extend(retrospective_problems(task, Path(path).parent))
            if missing:
                save(path, task)
                raise ValueError('Missing requirements; complete/verify: ' + '; '.join(missing))
            if task['status'] != 'VERIFIED':
                task.pop('delivery_read', None)
            task['status'] = 'VERIFIED' if task['stages'] else 'ANSWER_ONLY'
            if is_v2(task) and task['stages']:
                task['closeout'] = closeout_record(task, args)
            save(path, task)
            print(task['status'] + ': record consistency only; external actions require separate authorization')
            print(ac.summary(task))
            if is_v2(task) and task.get('closeout'):
                closeout = task['closeout']
                print('Closeout: commit ' + closeout['head'] + ' tree ' + closeout['tree'] +
                      ' acceptance revision ' + str(closeout['acceptance']['revision']))
            for item in task.get('follow_ups', []):
                print(f"Follow-up {item['id']} | {item['summary']} | " + follow_up_status(task, item))
            return 0
        stage = stage_by_id(task, args.stage)
        if any(v['stage_id'] == stage['id'] and v['status'] == 'unknown' for v in task.get('operations', {}).values()):
            raise ValueError('Operation outcome unknown; reconcile before retry or completion')
        # The cross-check reads the receipts only, so it comes before every budget, cap and dependency
        # decision: none of them may record a state for an argument the receipts already contradict.
        mismatch = adaptation_mismatch(task, stage, args.receipt, getattr(args, 'adaptation', None))
        if mismatch is not None:
            raise mismatch
        if stage['attempts'] >= task['max_attempts']:
            raise ValueError('Stage budget exhausted; preserve evidence and resolve blocker')
        capped = review_cap_reason(stage, review_round_limit())
        if (stage['id'] in REVIEW_AXES and stage['status'] == 'passed' and stage.get('receipts')
                and {str(Path(p).resolve()) for p in args.receipt} == set(stage['receipts'])):
            # A review round reviews one fixed tree: the receipt set already on a passed review stage is
            # that round replayed, whatever the round count, so this completion records no new round.
            raise ValueError((capped + '; ' if capped else '') + 'the stage ' + stage['id'] +
                             ' has already passed with this receipt; a replayed completion records no new round')
        if capped and stage['status'] == 'passed':
            # The stage passed on this tree: a fresh completion at the cap is not a new review round either.
            raise ValueError(capped + '; the stage has already passed, so this completion records no new round')
        if capped:
            # Refused before any attempt is spent: the record only says what blocks the stage.
            capped += '; resume only on the owner instruction, cited in stage-resume --reason'
            register_failure(task, stage, capped, 'blocked', blocked_by=REVIEW_ROUND_CAP)
            save(path, task)
            raise ValueError(capped)
        cost = declared_cost(args.cost)
        declared = cost.get('cumulative')
        if declared not in (None, UNAVAILABLE) and declared['stage'] != stage['id']:
            raise ValueError('Cost cumulative was read for stage ' + declared['stage'] + '; this completion is '
                             + stage['id'])
        peak = child_peak_cost(args.child_cost) if args.child_cost else None
        deps = [s for s in task['stages'] if s['id'] in stage['depends_on']]
        if any(s['status'] != 'passed' for s in deps):
            save(path, task)
            raise ValueError('Dependencies unmet: ' + ', '.join(s['id'] for s in deps if s['status'] != 'passed'))
        old_receipts = stage['receipts'][:]
        try:
            if is_v2(task) and stage['id'] in REVIEW_AXES:
                try:
                    current_inputs = review_input(task, stage)
                except ValueError:
                    current_inputs = None
                if current_inputs is not None:
                    for key in submitted_review_keys(task, stage, args.receipt):
                        if (all(key.get(name) == current_inputs.get(name) for name in REVIEW_IDENTITY_KEYS)
                                and duplicate_review_round(stage, key)):
                            raise DuplicateReviewRound('Duplicate review round on ' + stage['id'] +
                                                       ': the same tree, commit, acceptance and reviewer already '
                                                       'recorded a round; it does not consume another round')
            receipts = [verify_receipt(task, stage, p) for p in args.receipt]
            failures = obligation_failures(stage, receipts)
            if failures:
                raise ValueError('Stage obligation set mismatch: ' + '; '.join(failures))
            if is_v2(task) and stage['id'] in REVIEW_AXES:
                key = review_round_key(receipts[0])
                if duplicate_review_round(stage, key):
                    raise DuplicateReviewRound('Duplicate review round on ' + stage['id'] +
                                               ': the same tree, commit, acceptance and reviewer already '
                                               'recorded a round; it does not consume another round')
            stage.update(status='passed', receipts=[str(Path(p).resolve()) for p in args.receipt])
            errors = problems(task, stage)
            if errors:
                raise ValueError('; '.join(errors))
            stage.pop('recheck_required', None)
            completion = {'at': time.time()}
            if getattr(args, 'adaptation', None):
                completion['adaptation'] = args.adaptation
            if stage['id'] in REVIEW_AXES:
                reviewed = receipts[0]
                review_keys = ['tree', 'acceptance', 'acceptance_revision']
                if 'head' in reviewed['input_identity']:
                    review_keys.append('head')
                stage['last_review'] = {key: reviewed['input_identity'][key] for key in review_keys}
                stage['last_review']['reviewer_id'] = reviewed['reviewer_id']
                if is_v2(task):
                    findings, counts = validate_v2_report(reviewed['review_report'], reviewed['reviewer_id'],
                                                          collected_finding_reporters(task))
                    record_findings(task, stage, findings, reviewed['review_report'], reviewed['reviewer_id'])
                    stage.setdefault('round_keys', []).append(review_round_key(reviewed))
                else:
                    counts = findings_counts(reviewed.get('review_report'))
                completion.update(counts)
                settle_round(stage, 'passed', counts)
            stage.setdefault('completions', []).append(completion)
            # child_peak is recorded only for stages that dispatched child contexts with a reading.
            stage.setdefault('costs', []).append({'at': time.time(), **cost,
                                                  **({'child_peak': peak} if peak is not None else {})})
            # One completion can recover dependencies; cascade revalidation immediately.
            refresh(task)
        except DuplicateReviewRound:
            # A refused call, not a failed attempt: the record is left as it was, budget included.
            stage['receipts'] = old_receipts
            raise
        except (OSError, ValueError, KeyError, TypeError) as exc:
            stage['receipts'] = old_receipts
            if is_v2(task) and stage['id'] in REVIEW_AXES and getattr(exc, 'findings', None):
                report = getattr(exc, 'report', None) or {}
                record_findings(task, stage, exc.findings, report, reviewer_key(report.get('reviewer_id', '')))
            stage['attempts'] += 1
            # Saved after the round is settled below: a failed attempt and its round reach the record together.
            register_failure(task, stage, str(exc),
                             'blocked' if stage['attempts'] >= task['max_attempts'] else 'needs_verification',
                             attempt=stage['attempts'])
            if isinstance(exc, ReviewRoundFailed):
                # The report bound the current inputs and the reviewer matched; only the verdict failed.
                settle_round(stage, 'failed', exc.counts)
            if is_v2(task) and stage['id'] in REVIEW_AXES and getattr(exc, 'review_key', None):
                if not duplicate_review_round(stage, exc.review_key):
                    stage.setdefault('round_keys', []).append(exc.review_key)
            save(path, task)
            raise
        save(path, task)
        print(view(task))
        return 0


def latest_event(task, stage, obligation, mode):
    """Newest registered success event matching this receipt; events are append-ordered."""
    match = None
    for value in task['events']:
        try:
            event = read(value)
        except (OSError, ValueError):
            continue
        if isinstance(event, dict) and (event.get('task_id'), event.get('stage_id'), event.get('component'),
                event.get('mode'), event.get('status')) == (task['task_id'], stage['id'], obligation, mode, 'success'):
            match = ev.artifact(value)
    return match


def check_component_load(task, stage, obligation, parent):
    expected = task.get('component_sources', {}).get(obligation)
    if expected:
        errors = []
        for mode in ('read', 'native', 'reuse'):
            ref = latest_event(task, stage, obligation, mode)
            if ref:
                try:
                    verify_component_event(task, stage, obligation, mode, ref, parent, expected)
                    return
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    errors.append(str(exc))
        if errors:
            raise ValueError('Invalid component load for ' + obligation + ': ' + '; '.join(errors))
    raise ValueError('Load and record ' + obligation + ' before dispatching review')


def receipt(args):
    task = load(args.record)
    stage = stage_by_id(task, args.stage)
    out = Path(args.out).resolve()
    ev.outside_repo(task['repo'], out)
    if out.exists():
        raise ValueError('Receipt already exists; preserve history with a new path')
    inputs = [str(Path(p).resolve()) for p in args.input]
    pins = [str(Path(p).resolve()) for p in args.pin_input]
    overlap = sorted(set(inputs) & set(pins))
    if overlap:
        raise ValueError('Inputs are live-bound or pinned, not both: ' + ', '.join(overlap))
    if len(set(pins)) != len(pins):
        raise ValueError('Duplicate pinned inputs')
    expected = task.get('component_sources', {}).get(args.obligation)
    # Rules added after a release bind records of the current rules. A record of the released rules is
    # written as the released tool wrote it (item 140 ruling), here as in doctor and verification: an
    # output receipt may carry --source, and the registration it was written with stands.
    legacy = released(task)
    if args.obligation == 'output' and args.source and not legacy:
        raise ValueError('output receipts verify execution artifacts and carry no --source; component '
                         'sources belong to the component obligation receipt')
    problem = (component_source_problem(args.obligation, expected)
               if args.obligation != 'output' and expected and not legacy else None)
    if problem:
        raise ValueError('Target component canonical source is not a component source: the registered source '
                         + problem)
    if args.obligation != 'output' and (not expected or str(Path(expected).resolve()) not in
                                        {str(Path(p).resolve()) for p in args.source}):
        raise ValueError('Target component canonical source identity missing; pass --source ' +
                         str(expected or 'matching the registered component source for ' + args.obligation))
    if pins and stage.get('scope') == 'tree':
        # Final gates must keep binding the delivered tree; pinned snapshots would weaken that.
        raise ValueError('Tree-scoped stages bind the full tree; inputs cannot be pinned here')
    pinned = {}
    if pins:
        store = out.parent / (out.stem + '.inputs')
        store.mkdir(parents=True, exist_ok=False)
        try:
            for index, source in enumerate(pins):
                target = store / (str(index) + '-' + Path(source).name)
                shutil.copyfile(source, target)
                pinned[source] = {**ev.artifact(target), 'source_mtime': os.stat(source).st_mtime}
            return receipt_body(args, task, stage, out, inputs, pinned)
        except BaseException:
            # No receipt, no snapshots: a refused receipt leaves the path free for the retry.
            shutil.rmtree(store, ignore_errors=True)
            raise
    return receipt_body(args, task, stage, out, inputs, pinned)


def receipt_body(args, task, stage, out, inputs, pinned):
    event_ref = None
    if args.event:
        event_ref = ev.artifact(args.event)
        if args.obligation != 'output':
            try:
                json.loads(Path(args.event).resolve().read_text())
            except ValueError:
                raise ValueError('component 阶段的 --event 必须是 component-event 产出的 JSON 文件')
    elif args.obligation != 'output':
        event_ref = latest_event(task, stage, args.obligation, args.mode)
        if event_ref is None:
            raise ValueError('No registered success event for obligation ' + args.obligation + ' on stage ' +
                             stage['id'] + ' mode ' + args.mode + '; run component-event first or pass --event')
    data = {'task_id': task['task_id'], 'stage_id': stage['id'], 'obligation_id': args.obligation,
            'mode': args.mode, 'verification': args.verification, 'adaptation': args.adaptation,
            'input_identity': identity(task, stage, args.input, pinned),
            'sources': [ev.artifact(p) for p in args.source],
            'checks': [ev.artifact(p) for p in args.check] +
                      ([{**ev.artifact(args.doctor_check), 'role': 'doctor'}] if args.doctor_check else []),
            'observed_event_ref': event_ref, 'artifacts': [ev.artifact(p) for p in args.artifact],
            'independent': args.independent,
            'reviewer_id': ((normalize_reviewer_id(args.reviewer_id) if args.reviewer_id.strip() else '')
                            if is_v2(task) else args.reviewer_id),
            'at': time.time(),
            'attestation': 'caller-declared; source/event hashes do not prove method quality'}
    if args.reuse_check:
        data['reuse_check'] = ev.artifact(args.reuse_check)
    if args.review:
        data['review'] = ev.artifact(args.review)
    if not args.adaptation.strip():
        raise ValueError('Adaptation is required')
    # The pin order binds records of the current rules too: the released tool fixed a pinned input
    # before or after the checks, and verification of a released record reads it that way.
    if not released(task):
        pins_before_checks(task, pinned, data['checks'], out.parent)
    out.parent.mkdir(parents=True, exist_ok=True)
    save(out, data)
    print(out)
    return 0


def verified_check(task, check_path, tree):
    """A check result read through the one verifier. A v2 record takes the trusted v2 reading; a v1
    record the ordinary command record reading, which still refuses a result shaped as v2."""
    return ev.verify_check(check_path, task['repo'], tree,
                           head_value=ev.head(task['repo']) if is_v2(task) else None,
                           require_trusted=is_v2(task))


def current_check(task, ref, tree):
    """A check result verified on the tree now; raises when it failed, is stale or malformed."""
    return verified_check(task, ref['path'], tree)


def refile(args):
    """Rebind a file-bound receipt to current hashes after a semantics-neutral change."""
    task = load(args.record)
    # The stage is named before the receipt is read: an unplanned name is reported like every other command.
    stage = stage_by_id(task, args.stage)
    source_path = Path(args.receipt).resolve()
    source = read(source_path)
    if (source.get('task_id'), source.get('stage_id')) != (task['task_id'], args.stage):
        raise ValueError('Receipt task/stage identity mismatch')
    if not args.reason.strip():
        raise ValueError('Refile needs an explicit reason for why semantics are unchanged')
    if source.get('obligation_id') not in declared_obligations(stage) + ['output']:
        raise ValueError('Unexpected obligation')
    previous = source.get('input_identity')
    if not previous or set(previous) - {'files', 'pinned', 'base', 'tools', 'rules'}:
        raise ValueError('Only file-bound receipts can be refiled; tree/condition-bound work needs a fresh receipt')
    files = {str(Path(p).resolve()): ev.sha(p) for p in previous['files']}
    changed = sorted(path for path, value in files.items() if previous['files'][path] != value)
    # New hashes cannot be swapped in on a claim: each changed input needs a passing check that
    # ran after its last modification, or the stage gets a fresh receipt. A new check is verified on
    # the current tree either way, so nothing unverified enters the receipt.
    checks = [ev.artifact(p) for p in args.check]
    tree = ev.code_tree(task['repo'])
    started = None
    for ref in checks:
        try:
            result = current_check(task, ref, tree)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError('Refile checks must pass on the current tree: ' + ref['path']) from exc
        started = result['started_at'] if started is None else min(started, result['started_at'])
    if changed:
        if not checks:
            raise ValueError('Input equivalence is unproven: changed inputs need --check results that pass '
                             'on the current bytes, or create a fresh receipt')
        late = [path for path in changed
                if not Path(path).is_file() or Path(path).stat().st_mtime > started]
        if late:
            raise ValueError('Input equivalence is unproven: these inputs changed after the refile check; '
                             'run the check on the current bytes or create a fresh receipt: ' + ', '.join(late))
    data = {key: value for key, value in source.items() if key not in ('input_identity', 'refile')}
    # A check the source receipt carried proved an earlier tree. It cannot verify the refiled receipt
    # (stage-complete would refuse it as stale), so it is dropped here and named in the refile record;
    # the new --check results and the source checks still passing on the current tree remain.
    kept, dropped = [], []
    for ref in source.get('checks', []):
        try:
            current_check(task, ref, tree)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            dropped.append({**ref, 'reason': str(exc)})
        else:
            kept.append(ref)
    data['checks'] = kept + checks
    # The refiled receipt must stay one stage-complete can verify, and a refile cannot add a check
    # role: a doctor-gated stage keeps its doctor check.
    if stage.get('doctor_check') and not any(item.get('role') == 'doctor' for item in kept):
        raise ValueError('Doctor-gated interaction verification needs a captured doctor check, which a '
                         'refile cannot add; create a fresh receipt with --doctor-check')
    identity_value = {'files': files}
    for key in ('base', 'tools', 'rules'):
        if key in previous:
            identity_value[key] = previous[key]
    if 'pinned' in previous:
        identity_value['pinned'] = previous['pinned']
    data['input_identity'] = identity_value
    data['refile'] = {'source_receipt': ev.artifact(source_path), 'reason': args.reason.strip(),
                      'changed_paths': changed, 'dropped_checks': dropped, 'at': time.time()}
    out = Path(args.out).resolve()
    ev.outside_repo(task['repo'], out)
    if out.exists():
        raise ValueError('Receipt already exists; preserve history with a new path')
    out.parent.mkdir(parents=True, exist_ok=True)
    save(out, data)
    print(out)
    return 0


def operation(args):
    with locked(args.record) as path:
        task = load(path)
        stage_by_id(task, args.stage)
        operations = task.setdefault('operations', {})
        old = operations.get(args.operation_id)
        if not args.operation_id.strip():
            raise ValueError('Stable operation identity required')
        if args.late:
            if old or args.result != 'applied' or not args.proof:
                raise ValueError('Late reconciliation needs a new identity, applied result, and proof')
            proof = ev.artifact(args.proof)
            ev.verify_artifact(path.parent, proof)
            if ev.volatile(proof['path']) or not Path(proof['path']).stat().st_size:
                raise ValueError('Late reconciliation proof must be durable and nonempty')
            operations[args.operation_id] = {'stage_id': args.stage, 'status': 'applied',
                                             'late': True, 'recorded_at': time.time(),
                                             'reconciliation': proof}
        elif args.result == 'begin':
            if old:
                raise ValueError('Operation identity already exists; reconcile instead of retry')
            if args.proof:
                raise ValueError('Reconciliation proof belongs to a terminal result')
            operations[args.operation_id] = {'stage_id': args.stage, 'status': 'unknown'}
            task['status'] = 'IN_PROGRESS'
        else:
            if not old or old['stage_id'] != args.stage or not args.proof:
                raise ValueError('Reconciliation needs existing operation identity and proof')
            proof = ev.artifact(args.proof)
            if old['status'] == 'unknown':
                old.update(status=args.result, reconciliation=proof)
            elif old['status'] != args.result or old.get('reconciliation') != proof:
                raise ValueError('Operation is already reconciled; preserve the terminal result and proof')
        save(path, task)
    print('Operation recorded; no side effect executed by this command')
    return 0


def capture_follow_ups(path):
    items = read(path)
    if not isinstance(items, list):
        raise ValueError('Follow-ups must be a JSON list')
    result = []
    seen = set()
    for entry in items:
        keys = ('id', 'summary', 'ticket', 'operation_id')
        if not isinstance(entry, dict) or any(not isinstance(entry[key], str) for key in keys if key in entry):
            raise ValueError('Follow-up fields must be strings')
        item = {key: entry[key].strip() for key in keys if key in entry}
        if not item.get('id') or not item.get('summary') or item['id'] in seen:
            raise ValueError('Follow-ups need unique IDs and nonempty summaries')
        seen.add(item['id'])
        result.append(item)
    return result


def follow_up_status(task, item):
    ticket = item.get('ticket', '')
    if re.fullmatch(r'https?://[^/\s]+/\S+|[\w.-]+/[\w.-]+#\d+|[A-Z][A-Z0-9]+-\d+', ticket):
        return ticket
    operation_id = item.get('operation_id')
    operation = task.get('operations', {}).get(operation_id, {})
    if operation.get('status') == 'applied':
        try:
            ev.verify_artifact(Path(task['record_path']).parent, operation['reconciliation'])
            return 'operation ' + operation_id
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return 'untracked; record a durable ticket or applied operation'


def resume_stage(args):
    if not args.reason.strip():
        raise ValueError('Stage resume needs a reason: the fix, or the owner instruction when the review round cap blocked the stage')
    with locked(args.record) as path:
        task = load(path)
        stage = stage_by_id(task, args.stage)
        if stage['status'] != 'blocked':
            raise ValueError('Only a blocked stage can be explicitly resumed: attempts exhausted, or the review round cap reached')
        cap_resume = stage.get('blocked_by') == REVIEW_ROUND_CAP
        if not cap_resume and stage.get('resume_cycles', 0) >= 1:
            raise ValueError('The single bounded resume cycle was exhausted; resume after the review round cap '
                             'needs the owner instruction, otherwise create a reviewed new task for a new attempt')
        proof = ev.artifact(args.proof)
        stage.setdefault('attempt_history', []).append({'resume_reason': args.reason,
                                                        'recovery_proof': proof, 'at': time.time()})
        if stage.pop('blocked_by', None) == REVIEW_ROUND_CAP:
            # Only the resume after the cap restarts the round count, on the owner instruction; the rounds
            # behind it stay on record. A fix after spent attempts keeps the count, so the cap still holds.
            # Cap resumes are unbounded — each cites the owner instruction — while resume_cycles
            # counts only the single fix resume a stage may spend after its attempts were exhausted.
            stage['completion_history'] = stage.get('completion_history', []) + stage.get('completions', [])
            stage['completions'] = []
        else:
            stage['resume_cycles'] = stage.get('resume_cycles', 0) + 1
        stage.update(status='needs_verification', attempts=0, last_error='')
        task['status'] = 'IN_PROGRESS'
        save(path, task)
    print('Stage resumed with a new bounded attempt cycle; prior failures are preserved')
    return 0


def component_event(args):
    with locked(args.record) as path:
        task = load(path)
        stage = stage_by_id(task, args.stage)
        if args.obligation not in declared_obligations(stage):
            raise ValueError('Component is not declared for this stage')
        if args.mode not in ('read', 'reuse'):
            raise ValueError('Manual events can record read or reuse; native requires host observation')
        source = Path(args.source).resolve()
        expected = task.get('component_sources', {}).get(args.obligation)
        problem = (component_source_problem(args.obligation, expected)
                   if expected and not released(task) else None)
        if problem:
            raise ValueError('Registered component source ' + problem)
        if not expected or source != Path(expected).resolve():
            raise ValueError('Source path does not match the registered component')
        proof = ev.artifact(args.proof)
        proof_path = Path(args.proof).resolve()
        # The proof must be execution output: this workflow's documents (copied or renamed as well),
        # and the component source itself, are listings that show nothing was executed.
        if (proof_path.resolve().is_relative_to(TOOL_ROOT)
                or proof_path.name in WORKFLOW_DOCUMENTS or proof['sha256'] in workflow_document_hashes()):
            raise ValueError('Execution proof is a workflow document; reading WORKFLOW/ROUTING/EXECUTION '
                             'does not load a component; pass the actual execution trace')
        if Path(proof['path']).stat().st_size == 0:
            raise ValueError('Execution proof must be nonempty')
        if proof_path.read_bytes() == source.read_bytes():
            raise ValueError('Execution proof is a source listing, not an execution trace')
        events_dir = Path(str(path) + '.events')
        events_dir.mkdir(exist_ok=True)
        index = len(list(events_dir.glob('manual-*.json')))
        event_path = events_dir / ('manual-' + str(index) + '.json')
        value = {'task_id': task['task_id'], 'stage_id': stage['id'], 'component': args.obligation,
                 'source': str(source), 'source_hash': ev.sha(source), 'mode': args.mode,
                 'status': args.status, 'observer': 'agent_declared', 'execution_proof': proof,
                 'attestation': 'agent declared after reading/rechecking; no host auto-observation'}
        save(event_path, value)
        task['events'].append(str(event_path))
        save(path, task)
    print(event_path)
    return 0


def acceptance(args):
    with locked(args.record) as path:
        task = load(path)
        value = ac.capture(task, args.report)
        if task.get('acceptance') != value:
            if task.get('acceptance'):
                task.setdefault('acceptance_history', []).append(task['acceptance'])
            task['acceptance'] = value
            task['status'] = 'IN_PROGRESS'
        refresh(task)
        save(path, task)
    print(ac.summary(task))
    print('Observations captured; run finish after required acceptance and reviews')
    return 0


CODING_ROLE_MARKERS = {'implement', 'implementer', 'implementation', 'coding', 'worker',
                       'fix', 'fixer', 'repair', 'developer', 'dev', 'author', 'build', 'builder', 'engineer'}
NONCODING_ROLE_MARKERS = {'review', 'reviewer', 'standards', 'spec', 'specification', 'coordinator',
                          'commander', 'planner', 'plan', 'research', 'triage', 'integrate', 'integrator',
                          'doc', 'docs', 'observer', 'interrogate', 'critic', 'orchestrator'}


def dispatch_role_kind(role):
    """Classify a dispatch role into coding or non-coding; unknown roles are refused."""
    if not isinstance(role, str) or not role.strip():
        raise ValueError('Dispatch needs a role')
    normalized = re.sub(r'[^a-z0-9]+', '-', role.strip().lower()).strip('-')
    tokens = {token for token in normalized.split('-') if token and not token.isdigit()}
    if not normalized or not tokens:
        raise ValueError('Unknown dispatch role: ' + role)
    coding = bool(tokens & CODING_ROLE_MARKERS)
    noncoding = bool(tokens & NONCODING_ROLE_MARKERS)
    if coding and noncoding:
        raise ValueError('Ambiguous dispatch role mixes coding and non-coding markers: ' + role)
    if coding:
        return 'coding'
    if noncoding:
        return 'noncoding'
    raise ValueError('Unknown dispatch role: ' + role +
                     '; use a coding worker role (implement/fix) or a review/coordinator role')


def parse_dispatch_time(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Dispatch ' + field + ' needs a timestamp')
    text = value.strip()
    normalized = text[:-1] + '+00:00' if text.endswith(('Z', 'z')) else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        raise ValueError('Dispatch ' + field + ' must be an ISO-8601 timestamp: ' + text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def dispatch_state_root():
    override = os.environ.get('PERSONAL_CODING_STATE_ROOT')
    return Path(override) if override else Path.home() / '.local' / 'state' / 'personal-coding'


def host_dispatch_lock_path(host):
    return dispatch_state_root() / 'locks' / ('dispatch-' + digest({'host': host})[:24] + '.json')


def active_host_dispatch_lock(lock_path):
    if not lock_path.exists():
        return None
    try:
        data = read(lock_path)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    record_path = data.get('record')
    if not isinstance(record_path, str):
        return None
    try:
        other = read(record_path)
    except (OSError, ValueError):
        return None
    match = next((item for item in other.get('dispatches', [])
                  if isinstance(item, dict) and item.get('id') == data.get('dispatch_id')), None)
    if not match:
        return None
    if match.get('ended_at'):
        try:
            ended = parse_dispatch_time(match.get('ended_at'), 'ended_at')
        except ValueError:
            return data  # Malformed end must not silently release the host lock.
        if ended <= datetime.now(timezone.utc):
            return None
    try:
        kind = dispatch_role_kind(str(match.get('role', '')))
    except ValueError:
        kind = 'coding'
    if kind != 'coding':
        return None
    return data


def host_dispatch_intervals_path(host):
    return dispatch_state_root() / 'locks' / ('dispatch-' + digest({'host': host})[:24] + '-intervals.json')


def dispatch_interval_overlaps(start, end, other_start, other_end):
    return (end is None or other_start < end) and (other_end is None or start < other_end)


def read_dispatch_intervals(intervals_path, host):
    """Read the per-host coding interval registry; malformed state fails closed."""
    if not intervals_path.exists():
        return [], False
    try:
        data = read(intervals_path)
    except (OSError, ValueError) as exc:
        raise ValueError('Dispatch interval registry unreadable for host ' + host + ': ' + str(exc))
    if not isinstance(data, dict) or not isinstance(data.get('intervals'), list):
        raise ValueError('Dispatch interval registry malformed for host ' + host)
    entries = []
    for item in data['intervals']:
        if not isinstance(item, dict):
            raise ValueError('Dispatch interval registry entry malformed for host ' + host)
        entries.append(item)
    return entries, True


def prune_dispatch_intervals(entries):
    """Drop stale active entries whose dispatch row was never persisted (crashed save)."""
    kept = []
    for item in entries:
        if not item.get('ended_at'):
            record_path = item.get('record')
            dispatch_id = item.get('dispatch_id')
            row = None
            try:
                other = read(record_path)
                row = next((candidate for candidate in other.get('dispatches', [])
                            if isinstance(candidate, dict) and candidate.get('id') == dispatch_id), None)
            except (OSError, ValueError, TypeError, AttributeError):
                row = None
            if row is None:
                continue
        kept.append(item)
    return kept


def save_dispatch_intervals(intervals_path, host, entries):
    save(intervals_path, {'host': host, 'intervals': entries})


def restore_dispatch_intervals(intervals_path, host, had_file, entries):
    if had_file:
        save_dispatch_intervals(intervals_path, host, entries)
    else:
        try:
            intervals_path.unlink()
        except OSError:
            pass


def upsert_dispatch_interval(entries, entry):
    result = []
    replaced = False
    for item in entries:
        if (item.get('record') == entry['record']
                and item.get('dispatch_id') == entry['dispatch_id']):
            if not replaced:
                result.append(entry)
                replaced = True
        else:
            result.append(item)
    if not replaced:
        result.append(entry)
    return result


def dispatch_overlap_problem(host, record_ref, dispatch_id, started, ended, entries, active_lock):
    """Check one coding interval against cross-record intervals and the active host lock."""
    if active_lock is not None:
        active_record = active_lock.get('record')
        active_id = active_lock.get('dispatch_id')
        if not (active_record == record_ref and active_id == dispatch_id):
            try:
                active_start = parse_dispatch_time(active_lock.get('started_at'), 'started_at')
            except ValueError:
                raise ValueError('Active dispatch lock on host ' + host +
                                 ' has an invalid interval; reconcile before dispatch')
            if dispatch_interval_overlaps(started, ended, active_start, None):
                return ('Coding dispatch interval overlap with active coding worker on host ' + host +
                        ' (' + str(active_id) + '); keep one active coding worker per host')
    for item in entries:
        if item.get('record') == record_ref and item.get('dispatch_id') == dispatch_id:
            continue
        try:
            other_start = parse_dispatch_time(item.get('started_at'), 'started_at')
            other_end = None
            if item.get('ended_at'):
                other_end = parse_dispatch_time(item.get('ended_at'), 'ended_at')
        except ValueError as exc:
            raise ValueError('Dispatch interval registry entry on host ' + host + ' is invalid: ' + str(exc))
        if dispatch_interval_overlaps(started, ended, other_start, other_end):
            return ('Coding dispatch interval overlap with worker on host ' + host + ' (' +
                    str(item.get('dispatch_id')) + '); keep one active coding worker per host')
    return None


def record_dispatch(args):
    """Record one dispatch/ticket-to-session association, or close its ownership interval."""
    with locked(args.record) as path:
        task = load(path)
        if not is_v2(task):
            raise ValueError('Dispatch records require an explicitly selected v2 plan record')
        dispatches = task.setdefault('dispatches', [])
        record_ref = str(Path(path).resolve())
        if args.dispatch_id:
            existing = next((item for item in dispatches if item.get('id') == args.dispatch_id), None)
            if existing is None:
                raise ValueError('Unknown dispatch id: ' + args.dispatch_id)
            if existing.get('ended_at'):
                raise ValueError('Dispatch interval already closed')
            if not args.ended_at or not args.ended_at.strip():
                raise ValueError('Closing a dispatch needs --ended-at with --dispatch-id')
            ended_raw = args.ended_at.strip()
            started = parse_dispatch_time(existing.get('started_at'), 'started_at')
            ended = parse_dispatch_time(ended_raw, 'ended_at')
            if ended < started:
                raise ValueError('Dispatch ended_at cannot precede started_at')
            if ended > datetime.now(timezone.utc):
                raise ValueError('Dispatch ended_at cannot be in the future')
            try:
                kind = dispatch_role_kind(str(existing.get('role', '')))
            except ValueError:
                kind = 'coding'
            if kind == 'coding':
                host = str(existing.get('host', ''))
                lock_path = host_dispatch_lock_path(host)
                intervals_path = host_dispatch_intervals_path(host)
                with locked(lock_path) as host_lock:
                    entries, had_file = read_dispatch_intervals(intervals_path, host)
                    entries = prune_dispatch_intervals(entries)
                    old_entries = list(entries)
                    active = active_host_dispatch_lock(host_lock)
                    problem = dispatch_overlap_problem(host, record_ref, existing['id'], started, ended,
                                                       entries, active)
                    if problem:
                        raise ValueError(problem)
                    entry = {'host': host, 'record': record_ref, 'dispatch_id': existing['id'],
                             'role': existing.get('role', ''), 'started_at': existing.get('started_at'),
                             'ended_at': ended_raw}
                    new_entries = upsert_dispatch_interval(entries, entry)
                    existing['ended_at'] = ended_raw
                    try:
                        save_dispatch_intervals(intervals_path, host, new_entries)
                        save(path, task)
                    except BaseException:
                        restore_dispatch_intervals(intervals_path, host, had_file, old_entries)
                        raise
                    try:
                        current = read(host_lock)
                    except (OSError, ValueError):
                        current = None
                    if (isinstance(current, dict) and current.get('record') == record_ref
                            and current.get('dispatch_id') == existing['id']):
                        try:
                            host_lock.unlink()
                        except OSError:
                            pass
                print(existing['id'])
                return 0
            existing['ended_at'] = ended_raw
            save(path, task)
            print(existing['id'])
            return 0
        role = args.role.strip()
        if not role:
            raise ValueError('Dispatch needs a role')
        kind = dispatch_role_kind(role)
        main_session = args.main_session.strip()
        if not main_session:
            raise ValueError('Dispatch needs a main session')
        child_session = args.child_session.strip() if args.child_session else ''
        if not child_session:
            raise ValueError('Dispatch needs a non-empty child session for the dispatched worker')
        parent = (args.parent or task.get('parent') or task['goal']).strip()
        ticket = (args.ticket or task['task_id']).strip()
        host = (args.host or socket.gethostname()).strip()
        experiment_group = (args.experiment_group or 'unset').strip()
        if not all((parent, ticket, host, experiment_group)):
            raise ValueError('Dispatch needs parent, ticket, host and experiment group')
        started_raw = args.started_at.strip() if args.started_at else now_iso()
        started = parse_dispatch_time(started_raw, 'started_at')
        ended_raw = args.ended_at.strip() if args.ended_at else None
        ended = None
        if ended_raw:
            ended = parse_dispatch_time(ended_raw, 'ended_at')
            if ended < started:
                raise ValueError('Dispatch ended_at cannot precede started_at')
            if ended > datetime.now(timezone.utc):
                raise ValueError('Dispatch ended_at cannot be in the future')
        item = {'id': 'dispatch-' + str(len(dispatches) + 1), 'parent': parent, 'ticket': ticket,
                'role': role, 'host': host, 'main_session': main_session, 'child_session': child_session,
                'started_at': started_raw, 'ended_at': ended_raw,
                'experiment_group': experiment_group, 'at': time.time()}
        if kind == 'coding':
            lock_path = host_dispatch_lock_path(host)
            intervals_path = host_dispatch_intervals_path(host)
            with locked(lock_path) as host_lock:
                entries, had_file = read_dispatch_intervals(intervals_path, host)
                entries = prune_dispatch_intervals(entries)
                old_entries = list(entries)
                active = active_host_dispatch_lock(host_lock)
                problem = dispatch_overlap_problem(host, record_ref, item['id'], started, ended,
                                                   entries, active)
                if problem is None:
                    for existing in dispatches:
                        if existing.get('id') == item['id'] or existing.get('host') != host:
                            continue
                        try:
                            existing_kind = dispatch_role_kind(str(existing.get('role', '')))
                        except ValueError:
                            existing_kind = 'coding'
                        if existing_kind != 'coding':
                            continue
                        try:
                            existing_start = parse_dispatch_time(existing.get('started_at'), 'started_at')
                            existing_end = None
                            if existing.get('ended_at'):
                                existing_end = parse_dispatch_time(existing.get('ended_at'), 'ended_at')
                        except ValueError as exc:
                            raise ValueError('Recorded dispatch interval on host ' + host + ' is invalid: ' + str(exc))
                        if dispatch_interval_overlaps(started, ended, existing_start, existing_end):
                            problem = ('Coding dispatch interval overlap with worker on host ' + host + ' (' +
                                       str(existing.get('id')) + '); keep one active coding worker per host')
                            break
                if problem:
                    raise ValueError(problem)
                if ended_raw is None:
                    save(host_lock, {'host': host, 'record': record_ref,
                                     'dispatch_id': item['id'], 'ticket': item['ticket'],
                                     'parent': item['parent'], 'role': item['role'],
                                     'started_at': item['started_at'], 'at': time.time()})
                entry = {'host': host, 'record': record_ref, 'dispatch_id': item['id'],
                         'role': role, 'started_at': started_raw, 'ended_at': ended_raw}
                new_entries = upsert_dispatch_interval(entries, entry)
                try:
                    save_dispatch_intervals(intervals_path, host, new_entries)
                    dispatches.append(item)
                    save(path, task)
                except BaseException:
                    restore_dispatch_intervals(intervals_path, host, had_file, old_entries)
                    if ended_raw is None:
                        try:
                            current = read(host_lock)
                        except (OSError, ValueError):
                            current = None
                        if (isinstance(current, dict) and current.get('record') == record_ref
                                and current.get('dispatch_id') == item['id']):
                            try:
                                host_lock.unlink()
                            except OSError:
                                pass
                    raise
            print(item['id'])
            return 0
        dispatches.append(item)
        save(path, task)
        print(item['id'])
    return 0

def close_finding(args):
    """Close one finding with a fix commit, current retest check and independent closure record."""
    with locked(args.record) as path:
        task = load(path)
        if not is_v2(task):
            raise ValueError('Finding closure records require an explicitly selected v2 plan record')
        finding_id = finding_id_key(args.finding_id)
        entry = task.get('findings', {}).get(finding_id)
        if not isinstance(entry, dict):
            raise ValueError('Unknown finding id: ' + finding_id)
        if not args.reviewer_id.strip():
            raise ValueError('Finding closure needs an independent reviewer id')
        reviewer = normalize_reviewer_id(args.reviewer_id)
        if reviewer in finding_reporters(entry):
            raise ValueError('Finding closure reviewer must differ from the reviewer who raised or reopened the finding')
        fix_commit = validate_fix_commit(task['repo'], entry, args.fix_commit)
        tree = ev.code_tree(task['repo'])
        head_value = ev.head(task['repo'])
        try:
            ev.verify_check(Path(args.retest).resolve(), task['repo'], tree, head_value=head_value,
                            require_trusted=True)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError('Finding closure retest must pass on the current tree and commit: ' + str(exc))
        evidence = Path(args.evidence).resolve()
        if not evidence.is_file() or not evidence.stat().st_size:
            raise ValueError('Finding closure needs a nonempty independent closure record')
        closure = {'status': 'closed', 'fix_commit': fix_commit,
                   'retest': ev.artifact(Path(args.retest).resolve()),
                   'reviewer_id': reviewer, 'evidence': ev.artifact(evidence),
                   'note': args.note.strip() if args.note else '', 'at': time.time()}
        if entry.get('closure'):
            entry.setdefault('closure_history', []).append(entry['closure'])
        entry['closure'] = closure
        entry['status'] = 'closed'
        entry['closed_at'] = closure['at']
        save(path, task)
    print('Finding closed: ' + finding_id)
    return 0


def record_retrospective(args):
    """Append the minimal retrospective record: confirmed-fixed findings, reopenings, human interventions."""
    with locked(args.record) as path:
        task = load(path)
        if not is_v2(task):
            raise ValueError('Retrospective records require an explicitly selected v2 plan record')
        report_path = Path(args.report).resolve()
        data = read(report_path)
        if not isinstance(data, dict):
            raise ValueError('Retrospective report must be a JSON object')
        fields = ('confirmed_fixed_findings', 'reopened_findings', 'human_interventions')
        for key in fields:
            if key in data and not isinstance(data[key], list):
                raise ValueError('Retrospective field ' + key + ' must be a list')
        if not any(key in data for key in fields):
            raise ValueError('Retrospective report needs confirmed_fixed_findings, reopened_findings '
                             'or human_interventions')
        entry = {'at': time.time(), 'report': ev.artifact(report_path)}
        for key in fields:
            entry[key] = data.get(key, [])
        if 'notes' in data:
            if not isinstance(data['notes'], str):
                raise ValueError('Retrospective notes must be a string')
            entry['notes'] = data['notes']
        task.setdefault('retrospectives', []).append(entry)
        save(path, task)
    print('Retrospective recorded')
    return 0


def dispatch_problems(task):
    """Validate any recorded v2 dispatch rows for completeness, role and interval ordering."""
    problems = []
    dispatches = task.get('dispatches', [])
    if not isinstance(dispatches, list):
        return ['dispatches record must be a list']
    seen = set()
    for index, item in enumerate(dispatches):
        label = item.get('id') if isinstance(item, dict) and item.get('id') else '#' + str(index + 1)
        if not isinstance(item, dict):
            problems.append('dispatch ' + label + ' must be an object')
            continue
        if item.get('id') in seen:
            problems.append('dispatch ' + str(label) + ' duplicates an existing id')
        if isinstance(item.get('id'), str):
            seen.add(item['id'])
        for key in ('id', 'parent', 'ticket', 'role', 'host', 'main_session', 'child_session',
                    'started_at', 'experiment_group'):
            value = item.get(key)
            if not isinstance(value, str) or not value.strip():
                problems.append('dispatch ' + str(label) + ' is missing ' + key)
        try:
            dispatch_role_kind(item.get('role', ''))
        except ValueError as exc:
            problems.append('dispatch ' + str(label) + ': ' + str(exc))
        try:
            started = parse_dispatch_time(item.get('started_at'), 'started_at')
            if item.get('ended_at'):
                ended = parse_dispatch_time(item.get('ended_at'), 'ended_at')
                if ended < started:
                    problems.append('dispatch ' + str(label) + ' ended_at precedes started_at')
                if ended > datetime.now(timezone.utc):
                    problems.append('dispatch ' + str(label) + ' ended_at is in the future')
        except ValueError as exc:
            problems.append('dispatch ' + str(label) + ': ' + str(exc))
    return problems


def retrospective_problems(task, parent):
    problems = []
    entries = task.get('retrospectives', [])
    if not isinstance(entries, list):
        return ['retrospectives record must be a list']
    fields = ('confirmed_fixed_findings', 'reopened_findings', 'human_interventions')
    for index, entry in enumerate(entries):
        label = '#' + str(index + 1)
        if not isinstance(entry, dict):
            problems.append('retrospective ' + label + ' must be an object')
            continue
        if not any(key in entry for key in fields):
            problems.append('retrospective ' + label + ' has no recorded field')
        for key in fields:
            if key in entry and not isinstance(entry[key], list):
                problems.append('retrospective ' + label + ' field ' + key + ' must be a list')
        try:
            ev.verify_artifact(parent, entry.get('report'))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            problems.append('retrospective ' + label + ' report missing or changed: ' + str(exc))
    return problems


def merge_gate(args):
    """Allow merge only when the closure record matches the current committed tree and evidence."""
    with locked(args.record) as path:
        task = load(path)
        if not is_v2(task):
            raise ValueError('Merge gate applies only to an explicitly selected v2 record; v1 keeps the old flow')
        refresh(task)
        missing = []
        if task['stages']:
            missing.extend(ac.problems(task))
            missing.extend('operation ' + key + ' remains unknown; reconcile before retry'
                           for key, value in task.get('operations', {}).items() if value['status'] == 'unknown')
            missing.extend(problem for stage in task['stages'] for problem in problems(task, stage))
            tree = ev.code_tree(task['repo'])
            head_value = ev.head(task['repo'])
            if ev.commit_tree(task['repo']) != tree:
                missing.append('final commit does not contain the delivered tree')
            missing.extend(closure_problems(task))
            missing.extend(dispatch_problems(task))
            missing.extend(retrospective_problems(task, path.parent))
            closeout = task.get('closeout')
            if not isinstance(closeout, dict):
                missing.append('closure record missing; run finish')
            else:
                if closeout.get('head') != head_value:
                    missing.append('closure commit differs from current HEAD')
                if closeout.get('tree') != tree:
                    missing.append('closure tree differs from current code tree')
                if closeout.get('rules_hash') != ev.sha(RULES):
                    missing.append('closure rules version changed')
                if closeout.get('project_docs') != project_docs_fingerprint(task['repo']):
                    missing.append('closure project documentation fingerprint differs from current project docs')
                try:
                    trusted_binding = ev.trusted_config_binding(task['repo'])
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    missing.append('closure trusted_executables.json invalid: ' + str(exc))
                else:
                    if closeout.get('repo_root') != trusted_binding['repo_root']:
                        missing.append('closure repository root differs from current repository root '
                                       'or trusted config binding is missing')
                    if closeout.get('trusted_config') != trusted_binding['trusted_config']:
                        missing.append('closure trusted config binding differs from the committed HEAD '
                                       'trusted_executables.json (configuration changed or unreviewed)')
                acceptance = task.get('acceptance') or {}
                if (closeout.get('acceptance') or {}).get('digest') != digest(acceptance):
                    missing.append('closure acceptance differs from current acceptance')
                if (closeout.get('acceptance') or {}).get('revision') != len(task.get('acceptance_history', [])):
                    missing.append('closure acceptance revision changed')
                local_only_closeout = closeout.get('local_only') is True
                if local_only_closeout:
                    missing.append('local-only closeout cannot pass merge-gate; '
                                   'record PR/base/CI mapping with finish')
                missing.extend(closeout_mapping_problems(
                    task['repo'], head_value, closeout.get('base'), closeout.get('pr'),
                    closeout.get('ci_sha'), closeout.get('ci_parent'),
                    require_remote=not local_only_closeout))
                try:
                    expected_reviews = review_records(task)
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    missing.append('closure review records invalid: ' + str(exc))
                else:
                    if closeout.get('reviews') != expected_reviews:
                        missing.append('closure review records differ from current stage receipts')
                    elif any(review.get('verdict') != 'pass' for review in expected_reviews):
                        missing.append('closure review verdicts must all be pass')
                if closeout.get('findings') != finding_records(task):
                    missing.append('closure finding records differ from current findings')
                for ref in closeout.get('evidence', []):
                    try:
                        ev.verify_artifact(path.parent, ref)
                    except (OSError, ValueError, KeyError, TypeError) as exc:
                        missing.append('closure evidence missing or changed: ' + str(exc))
        if task['status'] != 'VERIFIED':
            missing.append('task status is ' + task['status'])
        if missing:
            save(path, task)
            raise ValueError('Merge gate rejected: ' + '; '.join(missing))
        closeout = task['closeout']
        save(path, task)
        print('MERGE_ALLOWED commit ' + closeout['head'] + ' tree ' + closeout['tree'])
    return 0


V2_FIELDS_HELP = (
    'V2 persisted ledger fields: schema, version, base, parent, dispatches (role, host, sessions, '
    'started_at/ended_at, experiment_group), closeout and closeout_history (commit/tree, PR/base/CI '
    'mapping, repo_root/trusted_config committed trusted_executables.json provenance, acceptance '
    'digest/revision, rules_hash/rules_version, project_docs project documentation '
    'digest/files, reviews/verdicts, findings, evidence), retrospectives, round_keys, and findings '
    'with reports, first_seen, closure, closure_history, reviewer_ids, latest_reviewer_id, reopened_by; '
    'severities P0/P1/P2/P3, kinds blocking/suggestion/conditional. Detailed semantics: docs/EXECUTION.md.'
)


def add_parsers(sub):
    p = sub.add_parser('acceptance', help='Capture observations against original conditions; never grants completion')
    p.add_argument('record', help='Path to the task.json ledger to update')
    p.add_argument('--report', required=True,
                   help='Report file observing each original condition, used to update the acceptance state')
    p = sub.add_parser('stage-resume', help='Begin a new bounded attempt cycle after a concrete fix, or on the owner '
                                             'instruction after the review round cap; the reason is recorded, not verified')
    p.add_argument('record', help='Path to the task.json ledger to update')
    p.add_argument('--stage', required=True, help='Id of the blocked stage to reopen')
    p.add_argument('--reason', required=True,
                   help='The fix that unblocks the stage; after the review round cap, the owner instruction '
                        '(recorded, not verified)')
    p.add_argument('--proof', required=True, help='File evidencing the fix or the cited owner instruction')
    p = sub.add_parser('component-event', help='Record a declared read/reuse event; native requires the host adapter')
    p.add_argument('record', help='Path to the task.json ledger to append the event to')
    for name, meaning in (('stage', 'Id of the stage the event belongs to'),
                          ('obligation', 'Component obligation id declared for the stage, e.g. tdd'),
                          ('source', 'Path matching the registered component source for this obligation'),
                          ('proof', 'File proving the actual execution, not just a listing')):
        p.add_argument('--' + name, required=True, help=meaning)
    p.add_argument('--mode', choices=['read', 'reuse'], required=True,
                   help='read for a fresh read of the source; reuse for rechecking a prior load')
    p.add_argument('--status', choices=['success', 'failed', 'unknown'], required=True,
                   help='Outcome of the load at event time; only success events satisfy the obligation')
    p = sub.add_parser('operation', help='Persist unknown outcome before an authorized side effect; reconcile before retry')
    p.add_argument('record', help='Path to the task.json ledger to update')
    p.add_argument('--stage', required=True, help='Id of the stage the operation runs in')
    p.add_argument('--operation-id', required=True,
                   help='Stable identity of the side effect; reuse it when reconciling, never for a retry')
    p.add_argument('--result', choices=['begin', 'applied', 'not_applied'], required=True,
                   help='begin before the effect, then applied or not_applied once observed')
    p.add_argument('--proof', help='Evidence of the observed terminal outcome; required when reconciling, refused on begin')
    p.add_argument('--late', action='store_true', help='Backfill an observed applied operation without a begin record')
    p = sub.add_parser('review-input', help='Print the current tree and acceptance identity for an independent reviewer')
    p.add_argument('record', help='Path to the task.json ledger to dispatch from')
    # No argparse choices: an unplanned name is reported as Unknown stage by the stage lookup, like
    # every other --stage command; a planned stage outside the axes is refused by review_input.
    p.add_argument('--stage', required=True,
                   help='Review axis to dispatch: standards or spec-review')
    p.add_argument('--void-reason',
                   help='Void the dispatched round still awaiting its result, recording this reason, '
                        'before dispatching a new round')
    p = sub.add_parser('plan', help='Compile evidenced task facts into cumulative obligations')
    p.add_argument('--facts', required=True,
                   help='Facts JSON with task_id, goal, conditions, facts and component_sources')
    p.add_argument('--record', required=True, help='Path of the task.json ledger to create or revise')
    p.add_argument('--repo', default='.', help='Path to the project repository the obligations bind to')
    p.add_argument('--version', type=int, choices=(1, 2), default=None,
                   help='Explicit workflow contract version for a new task; omitted means v1. '
                        'Existing records keep their version')
    p.add_argument('--reason', default='', help='Required when revising an existing plan: why the facts changed')
    p = sub.add_parser('dispatch', help='Record a v2 dispatch ticket-to-session association and ownership interval')
    p.add_argument('record', help='Path to the v2 task.json ledger to update')
    p.add_argument('--parent', default='', help='Parent requirement; defaults to the task parent or goal')
    p.add_argument('--ticket', default='', help='Ticket id; defaults to the task id')
    p.add_argument('--role', default='', help='Worker role, e.g. implement or review; required when starting; '
                        'unknown or mixed coding/non-coding roles are refused')
    p.add_argument('--main-session', default='', help='Main session identity; required when starting')
    p.add_argument('--child-session', default='', help='Child session identity for the dispatched worker; required and non-empty')
    p.add_argument('--host', default='', help='Host identity; defaults to this host name')
    p.add_argument('--experiment-group', default='unset', help='Experiment group label recorded with the dispatch')
    p.add_argument('--started-at', default='', help='Ownership interval start; defaults to the current UTC time')
    p.add_argument('--ended-at', default='',
                   help='Ownership interval end; required with --dispatch-id, cannot be in the future, '
                        'omit when starting to leave the dispatch active')
    p.add_argument('--dispatch-id', default='',
                   help='Existing dispatch id to close together with --ended-at instead of starting a new dispatch')
    p = sub.add_parser('finding-close', help='Close a v2 finding with a fix commit, retest check and independent record')
    p.add_argument('record', help='Path to the v2 task.json ledger holding the finding')
    p.add_argument('--finding-id', required=True, help='Stable id of the finding to close')
    p.add_argument('--fix-commit', required=True,
                   help='Tree-changing commit later than the finding first-seen head and part of current HEAD')
    p.add_argument('--retest', required=True,
                   help='run result.json of the passing retest on the current tree and commit')
    p.add_argument('--reviewer-id', required=True,
                   help='Independent reviewer identity closing the finding; must differ from every reporter/reopener')
    p.add_argument('--evidence', required=True, help='Nonempty independent closure record artifact')
    p.add_argument('--note', default='', help='Optional closure note kept with the closure record')
    p = sub.add_parser('retrospective', help='Append a minimal v2 retrospective record from a JSON report')
    p.add_argument('record', help='Path to the v2 task.json ledger to update')
    p.add_argument('--report', required=True,
                   help='JSON object with confirmed_fixed_findings, reopened_findings or human_interventions lists')
    p = sub.add_parser('merge-gate', help='Allow a v2 merge only when closure matches the current commit and evidence')
    p.add_argument('record', help='Path to the VERIFIED v2 task.json ledger to gate')
    for name in ('next', 'finish', 'stage-complete'):
        p = sub.add_parser(name, help={
            'next': 'Show the goal, revision, current stage, required components and exits; '
                    'picks the first dependency-ready stage',
            'finish': 'Close the record once acceptance and every stage obligation pass; '
                      'consistency only, external actions need separate authorization',
            'stage-complete': 'Mark a stage complete by verifying its receipts and recording the cost reading',
        }[name])
        p.add_argument('record', help='Path to the task.json ledger to read or update')
        if name == 'next':
            p.add_argument('--json', action='store_true',
                           help='Print the selected stage as JSON instead of the task view')
        if name == 'finish':
            p.add_argument('--follow-ups', help='Optional JSON list of deferred work and its tracking references')
            p.add_argument('--local-only', action='store_true',
                           help='Record an explicit local-only v2 closeout without remote PR/CI mapping; '
                                'merge-gate still requires remote mapping')
            p.add_argument('--pr', default='',
                           help='PR identifier (number, #number, owner/repo#number or PR URL) '
                                'required for a v2 PR-release closeout unless --local-only')
            p.add_argument('--base', default='',
                           help='Base commit recorded in the v2 closeout record; must be a real ancestor of current HEAD')
            p.add_argument('--ci-sha', default='',
                           help='CI-tested commit SHA recorded in the v2 closeout record; required unless --local-only; '
                                'must equal HEAD or map to HEAD through --ci-parent')
            p.add_argument('--ci-parent', default='',
                           help='Parent commit equal to current HEAD when ci_sha is a CI merge result commit')
        if name == 'stage-complete':
            p.add_argument('--stage', required=True, help='Id of the stage completing now')
            p.add_argument('--adaptation', default=None,
                           help='When given, every bound receipt must carry exactly this adaptation '
                                'identifier and the completion records it; an empty value is refused')
            p.add_argument('--receipt', action='append', required=True,
                           help='Receipt file to bind; repeat once per obligation receipt of the stage')
            p.add_argument('--cost', help='Required cost JSON: {basis, cumulative?, last_request?, main_total?, '
                                          'child_total?, tokens?, duration_ms?}; cumulative is the usage of the requests '
                                          'up to the stage boundary (docs/COST.md) or {"basis": "unavailable"}; '
                                          'last_request is a context snapshot, {"tokens": n, "basis": "..."} or '
                                          '{"basis": "unavailable"}; at least one of the two')
            p.add_argument('--child-cost', action='append',
                           help='Repeatable cost JSON, one file per child context; the ledger records '
                                'the highest last_request reading as child_peak, unavailable when none read')
    p = sub.add_parser('receipt-refile', help='Rebind a file-bound receipt to current hashes after a semantics-neutral change')
    p.add_argument('record', help='Path to the task.json ledger the receipt belongs to')
    for name, meaning in (('receipt', 'Existing file-bound receipt to rebind'),
                          ('stage', 'Id of the stage the receipt belongs to'),
                          ('reason', 'Why the change is semantics-neutral and only hashes moved'),
                          ('out', 'Path of the new receipt file; the old receipt stays on record')):
        p.add_argument('--' + name, required=True, help=meaning)
    p.add_argument('--check', action='append', default=[],
                   help='run-tool result.json that passes on the current tree; repeatable. Required when any '
                        'bound input changed: it is the only proof that the new bytes were verified')
    p = sub.add_parser('stage-receipt', help='Write one receipt per obligation, binding inputs, sources, '
                                             'checks and the component event for later verification')
    p.add_argument('record', help='Path to the task.json ledger the receipt binds to')
    for name, meaning in (('stage', 'Id of the stage the obligation belongs to'),
                          ('obligation', 'Component obligation id, or output when no skill component applies'),
                          ('out', 'Path of the new receipt file; must not already exist'),
                          ('adaptation', 'Identifier of the adaptation applied, e.g. pc-0.3')):
        p.add_argument('--' + name, required=True, help=meaning)
    p.add_argument('--event', default='', help='Optional; auto-matches the latest registered success event when omitted')
    p.add_argument('--mode', choices=['native', 'read', 'reuse', 'degraded'], required=True,
                   help='native host invocation, read of the source, reuse of prior verification, '
                        'or degraded without the skill')
    p.add_argument('--verification', choices=['pass', 'fail', 'unknown'], required=True,
                   help='Observed outcome: pass, fail, or unknown when not yet verified')
    for name, meaning in (('input', 'File the conclusion depends on; live-bound by hash; repeatable'),
                          ('pin-input', 'Like --input but frozen as a byte copy; for files the task will modify'),
                          ('source', 'Component source file recorded with its hash; repeatable'),
                          ('artifact', 'Produced artifact bound to the receipt; repeatable'),
                          ('check', 'run-tool result.json; verify receipts need at least one; repeatable')):
        p.add_argument('--' + name, action='append', default=[], help=meaning)
    p.add_argument('--doctor-check', default='',
                   help='Captured run-tool result proving the running instance for doctor-gated stages')
    p.add_argument('--independent', action='store_true',
                   help='Declare an independent context produced this receipt; requires --reviewer-id')
    p.add_argument('--reviewer-id', default='',
                   help='Identity of the independent context; the two review axes need distinct ids')
    p.add_argument('--reuse-check', help='Verification evidence backing a reuse-mode receipt')
    p.add_argument('--review',
                   help='Independent reviewer report JSON binding the reviewed identity, reviewer id, '
                        'verdict and assessment')


    for command_name in ('plan', 'stage-complete', 'finish', 'dispatch', 'finding-close',
                         'retrospective', 'merge-gate', 'review-input', 'acceptance'):
        target = sub.choices.get(command_name)
        if target is not None:
            target.epilog = V2_FIELDS_HELP


def dispatch(args):
    if args.command == 'review-input':
        with locked(args.record) as path:
            task = load(path)
            refresh(task)
            stage = stage_by_id(task, args.stage)
            reviewed = review_input(task, stage)
            for obligation in stage['required_obligations']:
                check_component_load(task, stage, obligation, path.parent)
            notes, changed = dispatch_round(stage, reviewed, getattr(args, 'void_reason', None))
            if changed:
                save(path, task)
            print(json.dumps(reviewed, ensure_ascii=False, indent=2))
            for note in notes:
                print(note, file=sys.stderr)
        return 0
    if args.command == 'acceptance':
        return acceptance(args)
    if args.command == 'component-event':
        return component_event(args)
    if args.command == 'stage-resume':
        return resume_stage(args)
    if args.command == 'operation':
        return operation(args)
    if args.command == 'dispatch':
        return record_dispatch(args)
    if args.command == 'finding-close':
        return close_finding(args)
    if args.command == 'retrospective':
        return record_retrospective(args)
    if args.command == 'merge-gate':
        return merge_gate(args)
    if args.command == 'plan':
        return plan(args)
    if args.command == 'stage-receipt':
        return receipt(args)
    if args.command == 'receipt-refile':
        return refile(args)
    return operate(args)
