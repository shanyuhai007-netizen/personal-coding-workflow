"""Task-scoped cooperative workflow guards; not an execution attestation system."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

import evidence as ev
import acceptance as ac

RULES = Path(__file__).with_name('workflow_rules.json')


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


def compile_stages(facts, rules):
    if facts['intent']['value'] == 'question':
        return []
    stages = []
    for rule in rules['stages']:
        if rule['id'] == 'implement' and facts.get('implementation_complete', {}).get('value', False):
            continue
        if selected(rule['when'], facts):
            stage = {k: v for k, v in rule.items() if k not in ('when', 'after', 'optional_components')}
            if rule['id'] == 'preflight' and facts.get('implementation_complete', {}).get('value', False):
                stage['scope'] = 'tree'
            optional = [c for c in stage['components'] if c in rule.get('optional_components', [])]
            stage.update(status='pending', receipts=[], attempts=0, goal_refs=['user-goal'],
                         required_obligations=[c for c in stage['components'] if c not in optional],
                         optional_obligations=optional[:])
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
            task.update(stages=stages, revisions=revisions, facts=facts, goal=source['goal'], status='IN_PROGRESS')
        else:
            task = {'schema': 1, 'task_id': source['task_id'], 'repo': str(root), 'goal': source['goal'],
                    'facts': facts, 'stages': stages, 'status': 'IN_PROGRESS',
                    'revisions': [{'reason': 'initial', 'goal': source['goal'], 'facts': facts, 'conditions': conditions, 'at': time.time()}],
                    'max_attempts': budget, 'events': [], 'external_actions': {},
                    'component_sources': source.get('component_sources', {}),
                    'rules_hash': ev.sha(RULES), 'host': {'status': 'not_observed'}}
        task['component_sources'] = {**task.get('component_sources', {}), **source.get('component_sources', {})}
        task['conditions'] = conditions
        task['rules_hash'] = ev.sha(RULES)
        refresh(task)
        save(path, task)
    print(view(task))
    return 0


def load(path, repo=None):
    task = read(path)
    if task['schema'] != 1 or task['rules_hash'] != ev.sha(RULES):
        raise ValueError('Unsupported or changed rules; explicitly revise plan')
    if repo is not None and Path(task['repo']).resolve() != Path(repo).resolve():
        raise ValueError('Task repository identity mismatch')
    task['record_path'] = str(Path(path).resolve())
    return task


def stage_by_id(task, name):
    return next(s for s in task['stages'] if s['id'] == name)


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
    if stage['id'] in ('standards', 'spec-review', 'close'):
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
    for key in ('conditions', 'acceptance'):
        if key in value and value[key] != digest(task.get(key)):
            raise ValueError('Changed ' + key + '; recheck review/closure inputs')
    if 'acceptance_revision' in value and value['acceptance_revision'] != len(task.get('acceptance_history', [])):
        raise ValueError('Changed acceptance revision; recheck review/closure inputs')


REVIEW_AXES = ('standards', 'spec-review')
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
    return {'task_id': task['task_id'], 'stage_id': stage['id'],
            'tree': task['acceptance']['tree'], 'acceptance': digest(task['acceptance']),
            'acceptance_revision': len(task.get('acceptance_history', [])),
            'conditions': digest(task['conditions'])}


def dispatch_round(stage, reviewed, void_reason):
    """Bookkeep one review-round dispatch on the stage; returns (stderr notes, record changed?)."""
    rounds = stage.setdefault('review_rounds', [])
    identity = {key: reviewed[key] for key in ('tree', 'acceptance', 'acceptance_revision', 'conditions')}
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

    def __init__(self, message, counts):
        super().__init__(message)
        self.counts = counts


def findings_counts(report):
    """Blocking (necessary) and suggestion finding counts; empty when findings are missing or not a list."""
    findings = report.get('findings') if isinstance(report, dict) else None
    if not isinstance(findings, list):
        return {}
    return {'blocking': sum(1 for item in findings
                            if isinstance(item, dict) and item.get('severity') == 'blocking'),
            'suggestion': sum(1 for item in findings
                              if isinstance(item, dict) and item.get('severity') == 'suggestion')}


def settle_round(stage, status, counts):
    """Write the outcome onto the stage's latest dispatched round; legacy stages without rounds stay as they are."""
    rounds = stage.get('review_rounds')
    if not rounds or rounds[-1].get('outcome'):
        return
    rounds[-1]['outcome'] = {'status': status, **counts, 'at': time.time()}


def verify_review(task, stage, receipt, parent):
    if not receipt.get('review'):
        raise ValueError('Independent reviewer report required; pass --review with the reviewer output')
    ref = receipt['review']
    ev.verify_artifact(parent, ref)
    report = read(ev.resolve_file(parent, ref['path']))
    current = review_input(task, stage)
    if not isinstance(report, dict):
        raise ValueError('Reviewer report must be a JSON object')
    if (report.get('reviewed') != current
            or any(receipt['input_identity'].get(key) != current[key]
                   for key in ('tree', 'acceptance', 'acceptance_revision', 'conditions'))):
        raise ValueError('Reviewer report does not bind current review inputs; request an independent recheck')
    if report.get('reviewer_id') != receipt['reviewer_id']:
        raise ValueError('Reviewer report needs the matching reviewer identity, passing verdict, and assessment')
    counts = findings_counts(report)
    if report.get('verdict') == 'fail':
        raise ReviewRoundFailed('Reviewer report carries a failing verdict; the round registers as failed', counts)
    if (report.get('verdict') != 'pass'
            or not isinstance(report.get('assessment'), str) or not report['assessment'].strip()):
        raise ValueError('Reviewer report needs the matching reviewer identity, passing verdict, and assessment')
    if counts.get('blocking'):
        raise ValueError('Report claims a passing verdict with ' + str(counts['blocking']) +
                         ' blocking findings still open; necessary findings must be cleared before the verdict is pass')
    prior = stage.get('last_review', {})
    if (prior.get('tree') == report['reviewed']['tree']
            and (prior.get('acceptance') != current['acceptance']
                 or prior.get('acceptance_revision') != current['acceptance_revision'])
            and prior.get('reviewer_id') != report['reviewer_id']):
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
    if stage['id'] in ('standards', 'spec-review', 'close') and not {'conditions', 'acceptance'} <= receipt['input_identity'].keys():
        raise ValueError('Original conditions and acceptance identity required; recheck legacy review/closure')
    verify_identity(task, receipt['input_identity'])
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
        check = read(check_path)
        tree = ev.code_tree(task['repo'])
        if check['exit_code'] != 0 or check['tree_before'] != tree or check['tree_after'] != tree:
            raise ValueError('Failed or stale verification check')
        if check['output_sha256'] != ev.sha(check_path.parent / 'output.log'):
            raise ValueError('Check output changed')
    if not receipt['artifacts'] and not receipt.get('review'):
        raise ValueError('Verified stage needs output artifacts')
    if receipt['obligation_id'] != 'output':
        expected = task.get('component_sources', {}).get(receipt['obligation_id'])
        actual = [str(ev.resolve_file(receipt_path.parent, item['path']).resolve()) for item in receipt['sources']]
        if not expected or str(Path(expected).resolve()) not in actual:
            raise ValueError('Target component canonical source identity missing')
        if receipt['mode'] in ('native', 'read', 'reuse'):
            event = verify_component_event(task, stage, receipt['obligation_id'], receipt['mode'],
                                           receipt.get('observed_event_ref'), receipt_path.parent, expected)
            if event.get('source_hash') not in {source['sha256'] for source in receipt['sources']
                                                if str(ev.resolve_file(receipt_path.parent, source['path']).resolve()) == str(Path(expected).resolve())}:
                raise ValueError('Component event source hash differs from captured source')
    if stage.get('independent') and (receipt['independent'] is not True or not receipt['reviewer_id'].strip()):
        raise ValueError('Independent reviewer required')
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
            others = [read(p) for s in task['stages'] if s['id'] in ('standards', 'spec-review')
                      and s['id'] != stage['id'] and s['status'] == 'passed' for p in s['receipts']]
            if any(a['reviewer_id'] == b['reviewer_id'] for a in receipts for b in others):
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


def declared_cost(path):
    unread = ('Stage completion needs --cost carrying last_request, the context size of the latest request; '
              'pass {"basis": "unavailable"} when it cannot be read')
    if not path:
        raise ValueError(unread)
    cost = read(path)
    if not isinstance(cost, dict) or not str(cost.get('basis', '')).strip():
        raise ValueError('Cost declaration needs a non-empty basis describing its measurement source')
    if 'last_request' not in cost:
        raise ValueError(unread)
    for key in ('tokens', 'duration_ms'):
        if key in cost and (type(cost[key]) not in (int, float) or cost[key] < 0):
            raise ValueError('Cost ' + key + ' must be a non-negative number')
    for key in ('last_request', 'main_total', 'child_total'):
        if key in cost:
            verify_reading(cost[key], key)
    keys = ('tokens', 'duration_ms', 'basis', 'note', 'last_request', 'main_total', 'child_total')
    return {key: cost[key] for key in keys if key in cost}


def child_peak_cost(paths):
    """Highest last_request reading across child-context cost files, shaped like one reading."""
    readings = [declared_cost(path)['last_request'] for path in paths]
    readable = [r for r in readings if 'tokens' in r]
    if not readable:
        return {'basis': 'unavailable'}
    peak = max(readable, key=lambda reading: reading['tokens'])
    return {'tokens': peak['tokens'],
            'basis': 'max of ' + str(len(readable)) + ' child readings; ' + peak['basis']}


def operate(args):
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
            if missing:
                save(path, task)
                raise ValueError('Missing requirements; complete/verify: ' + '; '.join(missing))
            if task['status'] != 'VERIFIED':
                task.pop('delivery_read', None)
            task['status'] = 'VERIFIED' if task['stages'] else 'ANSWER_ONLY'
            save(path, task)
            print(task['status'] + ': record consistency only; external actions require separate authorization')
            print(ac.summary(task))
            for item in task.get('follow_ups', []):
                print(f"Follow-up {item['id']} | {item['summary']} | " + follow_up_status(task, item))
            return 0
        stage = stage_by_id(task, args.stage)
        if any(v['stage_id'] == stage['id'] and v['status'] == 'unknown' for v in task.get('operations', {}).values()):
            raise ValueError('Operation outcome unknown; reconcile before retry or completion')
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
            capped += '; resume only on the owner instruction, cited in stage-resume --reason'
            stage.update(status='blocked', last_error=capped, blocked_by=REVIEW_ROUND_CAP)
            stage.setdefault('attempt_history', []).append({'error': capped, 'at': time.time()})
            task['status'] = 'BLOCKED'
            save(path, task)
            raise ValueError(capped)
        cost = declared_cost(args.cost)
        peak = child_peak_cost(args.child_cost) if args.child_cost else None
        deps = [s for s in task['stages'] if s['id'] in stage['depends_on']]
        if any(s['status'] != 'passed' for s in deps):
            save(path, task)
            raise ValueError('Dependencies unmet: ' + ', '.join(s['id'] for s in deps if s['status'] != 'passed'))
        old_receipts = stage['receipts'][:]
        try:
            receipts = [verify_receipt(task, stage, p) for p in args.receipt]
            failures = obligation_failures(stage, receipts)
            if failures:
                raise ValueError('Stage obligation set mismatch: ' + '; '.join(failures))
            stage.update(status='passed', receipts=[str(Path(p).resolve()) for p in args.receipt])
            errors = problems(task, stage)
            if errors:
                raise ValueError('; '.join(errors))
            stage.pop('recheck_required', None)
            completion = {'at': time.time()}
            if stage['id'] in REVIEW_AXES:
                reviewed = receipts[0]
                stage['last_review'] = {key: reviewed['input_identity'][key]
                                        for key in ('tree', 'acceptance', 'acceptance_revision')}
                stage['last_review']['reviewer_id'] = reviewed['reviewer_id']
                counts = findings_counts(reviewed.get('review_report'))
                completion.update(counts)
                settle_round(stage, 'passed', counts)
            stage.setdefault('completions', []).append(completion)
            # child_peak is recorded only for stages that dispatched child contexts with a reading.
            stage.setdefault('costs', []).append({'at': time.time(), **cost,
                                                  **({'child_peak': peak} if peak is not None else {})})
            # One completion can recover dependencies; cascade revalidation immediately.
            refresh(task)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            stage['receipts'] = old_receipts
            stage['attempts'] += 1
            stage.setdefault('attempt_history', []).append({'attempt': stage['attempts'], 'error': str(exc),
                                                           'at': time.time()})
            stage['status'] = 'blocked' if stage['attempts'] >= task['max_attempts'] else 'needs_verification'
            stage['last_error'] = str(exc)
            task['status'] = 'BLOCKED' if stage['status'] == 'blocked' else 'IN_PROGRESS'
            if isinstance(exc, ReviewRoundFailed):
                # The report bound the current inputs and the reviewer matched; only the verdict failed.
                settle_round(stage, 'failed', exc.counts)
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
    if pins and stage.get('scope') == 'tree':
        # Final gates must keep binding the delivered tree; pinned snapshots would weaken that.
        raise ValueError('Tree-scoped stages bind the full tree; inputs cannot be pinned here')
    pinned = {}
    if pins:
        store = out.parent / (out.stem + '.inputs')
        store.mkdir(parents=True, exist_ok=False)
        for index, source in enumerate(pins):
            target = store / (str(index) + '-' + Path(source).name)
            shutil.copyfile(source, target)
            pinned[source] = ev.artifact(target)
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
            'independent': args.independent, 'reviewer_id': args.reviewer_id,
            'at': time.time(),
            'attestation': 'caller-declared; source/event hashes do not prove method quality'}
    if args.reuse_check:
        data['reuse_check'] = ev.artifact(args.reuse_check)
    if args.review:
        data['review'] = ev.artifact(args.review)
    if not args.adaptation.strip():
        raise ValueError('Adaptation is required')
    out.parent.mkdir(parents=True, exist_ok=True)
    save(out, data)
    print(out)
    return 0


def refile(args):
    """Rebind a file-bound receipt to current hashes after a semantics-neutral change."""
    task = load(args.record)
    source_path = Path(args.receipt).resolve()
    source = read(source_path)
    if (source.get('task_id'), source.get('stage_id')) != (task['task_id'], args.stage):
        raise ValueError('Receipt task/stage identity mismatch')
    if not args.reason.strip():
        raise ValueError('Refile needs an explicit reason for why semantics are unchanged')
    stage = stage_by_id(task, args.stage)
    if source.get('obligation_id') not in declared_obligations(stage) + ['output']:
        raise ValueError('Unexpected obligation')
    previous = source.get('input_identity')
    if not previous or set(previous) - {'files', 'pinned'}:
        raise ValueError('Only file-bound receipts can be refiled; tree/condition-bound work needs a fresh receipt')
    files = {str(Path(p).resolve()): ev.sha(p) for p in previous['files']}
    changed = sorted(path for path, value in files.items() if previous['files'][path] != value)
    data = {key: value for key, value in source.items() if key not in ('input_identity', 'refile')}
    identity_value = {'files': files}
    if 'pinned' in previous:
        identity_value['pinned'] = previous['pinned']
    data['input_identity'] = identity_value
    data['refile'] = {'source_receipt': ev.artifact(source_path), 'reason': args.reason.strip(),
                      'changed_paths': changed, 'at': time.time()}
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
        if not expected or source != Path(expected).resolve():
            raise ValueError('Source path does not match the registered component')
        proof = ev.artifact(args.proof)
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
    p.add_argument('--stage', required=True, choices=REVIEW_AXES,
                   help='Review axis to dispatch: standards or spec-review')
    p.add_argument('--void-reason',
                   help='Void the dispatched round still awaiting its result, recording this reason, '
                        'before dispatching a new round')
    p = sub.add_parser('plan', help='Compile evidenced task facts into cumulative obligations')
    p.add_argument('--facts', required=True,
                   help='Facts JSON with task_id, goal, conditions, facts and component_sources')
    p.add_argument('--record', required=True, help='Path of the task.json ledger to create or revise')
    p.add_argument('--repo', default='.', help='Path to the project repository the obligations bind to')
    p.add_argument('--reason', default='', help='Required when revising an existing plan: why the facts changed')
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
        if name == 'stage-complete':
            p.add_argument('--stage', required=True, help='Id of the stage completing now')
            p.add_argument('--receipt', action='append', required=True,
                           help='Receipt file to bind; repeat once per obligation receipt of the stage')
            p.add_argument('--cost', help='Required cost JSON: {basis, last_request, main_total?, child_total?, tokens?, '
                                          'duration_ms?}; a reading is {"tokens": n, "basis": "..."} '
                                          'or {"basis": "unavailable"}')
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
    if args.command == 'plan':
        return plan(args)
    if args.command == 'stage-receipt':
        return receipt(args)
    if args.command == 'receipt-refile':
        return refile(args)
    return operate(args)
