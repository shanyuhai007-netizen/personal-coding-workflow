"""V2 merge-gate contract tests through the public CLI with synthetic fixtures."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/evidence.py'
COST = {'basis': 'synthetic v2 fixture measurement',
        'last_request': {'tokens': 200, 'basis': 'synthetic last request'}}


class MergeGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        os.environ['PERSONAL_CODING_ALLOW_VOLATILE_RECORD'] = '1'
        self.addCleanup(os.environ.pop, 'PERSONAL_CODING_ALLOW_VOLATILE_RECORD', None)
        self.root = Path(self.temp.name)
        self.script = SCRIPT
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.git('init', '-q')
        self.git('config', 'user.email', 'fixture@example.invalid')
        self.git('config', 'user.name', 'Fixture')
        (self.repo / 'app.txt').write_text('fixture\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'fixture')
        self.record = self.root / 'task.json'
        self.contract = self.root / 'acceptance.md'
        self.contract.write_text('Local fixture behavior must be checked.\n')
        self.cost = self.root / 'cost-default.json'
        self.cost.write_text(json.dumps(COST))
        self.observations = 0
        self.reports = 0

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args]).decode().strip()

    def cli(self, *args):
        return subprocess.run([sys.executable, str(self.script), *map(str, args)], cwd=self.repo,
                              capture_output=True, text=True)

    def plan(self, version=2, intent='review', max_attempts=12, **features):
        facts = {'intent': {'value': intent, 'evidence': 'synthetic user request'}}
        facts.update({k: {'value': v, 'evidence': 'synthetic fixture contract'} for k, v in features.items()})
        path = self.root / ('facts-' + str(len(list(self.root.glob('facts-*.json')))) + '.json')
        sources = {}
        names = ('tdd', 'code-review', 'grilling', 'research', 'diagnosing-bugs', 'modern-web-guidance',
                 'vercel-react-best-practices', 'ui-taste-loop', 'frontend-design', 'web-gui-tester')
        for name in names:
            source = self.root / (name + '.md')
            if not source.exists():
                source.write_text('Synthetic ' + name + ' source.\n')
            sources[name] = str(source)
        path.write_text(json.dumps({'component_sources': sources, 'task_id': 'fixture-v2-task',
                                    'goal': 'Exercise the v2 merge gate', 'facts': facts,
                                    'max_attempts': max_attempts,
                                    'conditions': [{'id': 'local', 'source': str(self.contract),
                                                    'locator': 'line 1',
                                                    'requirement': 'Local fixture behavior must be checked.',
                                                    'target': 'local fixture'}]}))
        self.facts = path
        args = ['plan', '--facts', path, '--record', self.record]
        if version is not None:
            args += ['--version', version]
        return self.cli(*args)

    def state(self):
        return json.loads(self.record.read_text())

    def accept(self, rows=None, report=None, status='pass'):
        self.observations += 1
        raw = self.root / ('observation-%d.txt' % self.observations)
        raw.write_text('Observed fixture operation result %d.\n' % self.observations)
        rows = rows if rows is not None else [{
            'id': 'local', 'status': status, 'behavior': 'Run fixture operation',
            'target': 'local fixture', 'observation': 'Returned expected fixture result %d' % self.observations,
            'evidence': [str(raw)]}]
        if report is None:
            self.reports += 1
            report = self.root / ('acceptance-%d.json' % self.reports)
        report = Path(report)
        report.write_text(json.dumps(rows))
        return self.cli('acceptance', self.record, '--report', report), report

    def component_event(self, stage='standards', obligation='code-review'):
        proof = self.root / 'proof.md'
        proof.write_text('Synthetic successful execution and verification trace.\n')
        source = self.root / (obligation + '.md')
        if not source.exists():
            source.write_text('Synthetic ' + obligation + ' source.\n')
        result = self.cli('component-event', self.record, '--stage', stage, '--obligation', obligation,
                          '--mode', 'read', '--source', source, '--proof', proof, '--status', 'success')
        self.assertEqual(result.returncode, 0, result.stderr)
        return Path(result.stdout.strip())

    def make_receipt(self, stage, obligation='output', mode='read', **options):
        proof = self.root / 'proof.md'
        proof.write_text('Synthetic successful execution and verification trace.\n')
        source = self.root / (obligation + '.md')
        if not source.exists():
            source.write_text('Synthetic ' + obligation + ' source.\n')
        out = self.root / ('receipt-%d.json' % len(list(self.root.glob('receipt-*.json'))))
        event = None
        if obligation != 'output' and mode in ('read', 'reuse'):
            event = self.component_event(stage, obligation)
        args = ['stage-receipt', self.record, '--stage', stage, '--obligation', obligation,
                '--mode', mode, '--verification', options.get('verification', 'pass'),
                '--adaptation', 'synthetic pc contract', '--artifact', proof,
                '--input', self.facts, '--out', out]
        if event:
            args += ['--event', event]
        if options.get('check'):
            args += ['--check', options['check']]
        elif stage == 'verify':
            check = self.root / ('check-%d' % len(list(self.root.glob('check-*'))))
            self.assertEqual(self.cli('run', '--out', check, '--',
                                      sys.executable, '-c', 'print("fixture verified")').returncode, 0)
            args += ['--check', check / 'result.json']
        if obligation != 'output':
            args += ['--source', source]
        if options.get('reviewer'):
            args += ['--independent', '--reviewer-id', options['reviewer']]
            if stage in ('standards', 'spec-review'):
                if options.get('review'):
                    review_path = Path(options['review'])
                else:
                    loaded = self.cli('review-input', self.record, '--stage', stage)
                    if loaded.returncode != 0:
                        return None, loaded
                    review_path = out.with_name(out.stem + '-review.json')
                    report = {'reviewed': json.loads(loaded.stdout),
                              'reviewer_id': options['reviewer'],
                              'verdict': options.get('verdict', 'pass'),
                              'assessment': 'Fixture evidence reviewed independently.'}
                    if not options.get('omit_findings'):
                        report['findings'] = options.get('findings', [])
                    if 'review_details' in options:
                        report.update(options['review_details'])
                    review_path.write_text(json.dumps(report))
                args += ['--review', review_path]
        result = self.cli(*args)
        if options.get('expect_receipt_failure'):
            return None, result
        self.assertEqual(result.returncode, 0, result.stderr)
        return out, result

    def complete(self, stage, obligation='output', **options):
        if stage in ('standards', 'spec-review', 'close') and not self.state().get('acceptance'):
            accepted, _ = self.accept()
            self.assertEqual(accepted.returncode, 0, accepted.stderr)
        path, result = self.make_receipt(stage, obligation, **options)
        if path is None:
            return result
        return self.cli('stage-complete', self.record, '--stage', stage,
                        '--receipt', path, '--cost', self.cost)

    def review_task(self, version=2, max_attempts=12):
        result = self.plan(version=version, max_attempts=max_attempts)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.complete('preflight').returncode, 0)
        accepted, _ = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)

    def pass_all_reviews(self, findings=None):
        findings = findings if findings is not None else []
        standards = self.complete('standards', 'code-review', reviewer='reviewer-a', findings=findings)
        self.assertEqual(standards.returncode, 0, standards.stderr)
        spec = self.complete('spec-review', 'code-review', reviewer='reviewer-b', findings=findings)
        self.assertEqual(spec.returncode, 0, spec.stderr)
        close = self.complete('close')
        self.assertEqual(close.returncode, 0, close.stderr)

    def commit(self, name='change.txt', text='change\n'):
        (self.repo / name).write_text(text)
        self.git('add', name)
        self.git('commit', '-qm', 'post-review change')

    def copied_scripts(self, edit):
        scripts = Path(tempfile.mkdtemp(prefix='copied-rules-', dir=self.root)) / 'scripts'
        shutil.copytree(SCRIPT.parent, scripts, ignore=shutil.ignore_patterns('__pycache__'))
        rules = json.loads((scripts / 'workflow_rules.json').read_text())
        edit(rules)
        (scripts / 'workflow_rules.json').write_text(json.dumps(rules, ensure_ascii=False, indent=2) + '\n')
        return scripts / 'evidence.py'

    # A1: complete independent evidence and closure records allow the merge gate.
    def test_v2_independent_evidence_and_closure_records_allow_merge(self):
        self.review_task()
        dispatch = self.cli('dispatch', self.record, '--role', 'implement', '--main-session', 'main-1',
                            '--child-session', 'child-1', '--experiment-group', 'pilot')
        self.assertEqual(dispatch.returncode, 0, dispatch.stderr)
        dispatch_id = dispatch.stdout.strip()
        self.assertTrue(dispatch_id.startswith('dispatch-'))
        record = self.state()['dispatches'][0]
        self.assertEqual(record['parent'], 'Exercise the v2 merge gate')
        self.assertEqual(record['ticket'], 'fixture-v2-task')
        self.assertEqual(record['main_session'], 'main-1')
        self.assertEqual(record['child_session'], 'child-1')
        self.assertEqual(record['experiment_group'], 'pilot')
        self.assertTrue(record['host'])
        self.assertTrue(record['started_at'])
        self.assertIsNone(record['ended_at'])
        # A second active coding worker on the same 8GB host is refused.
        blocked = self.cli('dispatch', self.record, '--role', 'implement', '--main-session', 'main-2')
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn('one active coding worker', blocked.stderr)
        closed = self.cli('dispatch', self.record, '--dispatch-id', dispatch_id, '--ended-at', '2026-12-15T12:00:00Z')
        self.assertEqual(closed.returncode, 0, closed.stderr)
        self.assertEqual(self.state()['dispatches'][0]['ended_at'], '2026-12-15T12:00:00Z')
        self.pass_all_reviews()
        finish = self.cli('finish', self.record)
        self.assertEqual(finish.returncode, 0, finish.stderr)
        self.assertIn('VERIFIED', finish.stdout)
        head = self.git('rev-parse', 'HEAD')
        self.assertIn('Closeout: commit ' + head, finish.stdout)
        state = self.state()
        self.assertEqual(state['status'], 'VERIFIED')
        closeout = state['closeout']
        self.assertEqual(closeout['head'], head)
        self.assertEqual(closeout['tree'], self.git('rev-parse', 'HEAD^{tree}'))
        self.assertEqual(closeout['rules_hash'], hashlib.sha256(
            (SCRIPT.parent / 'workflow_rules.json').read_bytes()).hexdigest())
        self.assertEqual([review['reviewer_id'] for review in closeout['reviews']],
                         ['reviewer-a', 'reviewer-b'])
        self.assertEqual(closeout['acceptance']['revision'], 0)
        self.assertEqual(closeout['acceptance']['observations'][0]['status'], 'pass')
        self.assertTrue(closeout['evidence'])
        gate = self.cli('merge-gate', self.record)
        self.assertEqual(gate.returncode, 0, gate.stderr)
        self.assertIn('MERGE_ALLOWED commit ' + head, gate.stdout)
        retrospective = self.root / 'retro.json'
        retrospective.write_text(json.dumps({
            'confirmed_fixed_findings': ['F1'], 'reopened_findings': [],
            'human_interventions': ['Owner released the CI slot']}))
        retro = self.cli('retrospective', self.record, '--report', retrospective)
        self.assertEqual(retro.returncode, 0, retro.stderr)
        saved = self.state()['retrospectives'][0]
        self.assertEqual(saved['confirmed_fixed_findings'], ['F1'])
        self.assertEqual(saved['human_interventions'], ['Owner released the CI slot'])
        self.assertTrue(Path(saved['report']['path']).is_file())

    # A2: missing or unknown severity, missing findings and findings list are refused.
    def test_v2_review_refuses_missing_and_unknown_severity_and_explicit_list(self):
        cases = (
            ('missing-list', {'omit_findings': True}, 'explicit findings list'),
            ('non-list', {'findings': 'none'}, 'findings must be a list'),
            ('missing-severity', {'findings': [{'id': 'F1'}]}, 'missing or unknown severity'),
            ('unknown-severity', {'findings': [{'id': 'F1', 'severity': 'P9'}]}, 'missing or unknown severity'),
            ('legacy-unknown', {'findings': [{'id': 'F1', 'severity': 'note'}]}, 'missing or unknown severity'),
            ('missing-id', {'findings': [{'severity': 'P1'}]}, 'stable non-empty id'),
            ('missing-verdict', {'review_details': {'verdict': 'maybe'}},
             'pass or fail verdict'),
        )
        for label, options, message in cases:
            with self.subTest(label=label):
                self.record = self.root / ('task-' + label + '.json')
                self.review_task(max_attempts=5)
                result = self.complete('standards', 'code-review', reviewer='reviewer-a', **options)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                stage = {s['id']: s for s in self.state()['stages']}['standards']
                self.assertNotEqual(stage['status'], 'passed')

    def test_v2_blocking_findings_rejected_on_pass_and_omission_never_clears(self):
        self.review_task()
        failed = self.complete('standards', 'code-review', reviewer='reviewer-a', verdict='fail',
                               findings=[{'id': 'F1', 'severity': 'P1', 'summary': 'Broken behavior'}])
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn('failing verdict', failed.stderr)
        finding = self.state()['findings']['F1']
        self.assertEqual((finding['status'], finding['blocking'], finding['severity']),
                         ('open', True, 'P1'))
        accepted, _ = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        passed = self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[])
        self.assertEqual(passed.returncode, 0, passed.stderr)
        # The later clean report omitted F1; it stays open and blocks closure.
        self.assertEqual(self.state()['findings']['F1']['status'], 'open')
        self.assertEqual(self.complete('spec-review', 'code-review', reviewer='reviewer-b', findings=[]).returncode, 0)
        self.assertEqual(self.complete('close').returncode, 0)
        finish = self.cli('finish', self.record)
        self.assertNotEqual(finish.returncode, 0)
        self.assertIn('open blocking finding F1', finish.stderr)
        self.assertNotEqual(self.state()['status'], 'VERIFIED')

    # A2: severity behavior P0/P1/P2/P3 and closure evidence.
    def test_v2_severity_classification_controls_blocking(self):
        self.review_task()
        refused = self.complete('standards', 'code-review', reviewer='reviewer-a',
                                findings=[{'id': 'F2', 'severity': 'P2', 'summary': 'Needs disposition'}])
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('blocking findings still open', refused.stderr)
        accepted, _ = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        voided = self.cli('review-input', self.record, '--stage', 'standards',
                          '--void-reason', 'Contradictory pass report left its round pending')
        self.assertEqual(voided.returncode, 0, voided.stderr)
        confirmed = {'id': 'F2', 'severity': 'P2', 'summary': 'Non-blocking cleanup', 'owner': 'owner-1',
                     'disposition': 'follow-up ticket',
                     'non_blocking_confirmation': {'reviewer_id': 'reviewer-c', 'evidence': 'closure.md'}}
        passed = self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[confirmed])
        self.assertEqual(passed.returncode, 0, passed.stderr)
        outcome = self.state()['stages'][1]['review_rounds'][-1]['outcome']
        self.assertEqual((outcome['blocking'], outcome['conditional'], outcome['suggestion']), (0, 1, 0))
        # Security/data P2 cannot be downgraded by a disposition.
        accepted, _ = self.accept()
        insecure = dict(confirmed, id='F3', category='security')
        refused = self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[insecure])
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('blocking findings still open', refused.stderr)
        accepted, _ = self.accept()
        voided = self.cli('review-input', self.record, '--stage', 'standards',
                          '--void-reason', 'Security finding kept its round pending')
        self.assertEqual(voided.returncode, 0, voided.stderr)
        suggestion = {'id': 'F4', 'severity': 'P3', 'summary': 'Style suggestion'}
        passed = self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[suggestion])
        self.assertEqual(passed.returncode, 0, passed.stderr)
        outcome = self.state()['stages'][1]['review_rounds'][-1]['outcome']
        self.assertEqual((outcome['blocking'], outcome['suggestion']), (0, 1))

    def test_v2_finding_closure_requires_fix_commit_retest_and_independent_record(self):
        self.review_task()
        failed = self.complete('standards', 'code-review', reviewer='reviewer-a', verdict='fail',
                               findings=[{'id': 'F1', 'severity': 'P1', 'summary': 'Defect'}])
        self.assertNotEqual(failed.returncode, 0)
        reobserve = self.accept()
        self.assertEqual(reobserve[0].returncode, 0, reobserve[0].stderr)
        # Fix commit changes the delivered tree; old closure evidence must bind the new HEAD.
        self.commit('fix.txt', 'fixed\n')
        accepted, _ = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        passed = self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[])
        self.assertEqual(passed.returncode, 0, passed.stderr)
        self.assertEqual(self.complete('spec-review', 'code-review', reviewer='reviewer-b', findings=[]).returncode, 0)
        self.assertEqual(self.complete('close').returncode, 0)
        blocked = self.cli('finish', self.record)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn('open blocking finding F1', blocked.stderr)
        closure_doc = self.root / 'closure.md'
        closure_doc.write_text('Independent closure record: F1 verified fixed on the current commit.\n')
        retest = self.root / 'retest'
        self.assertEqual(self.cli('run', '--out', retest, '--', sys.executable, '-c',
                                  'print("retest passes")').returncode, 0)
        head = self.git('rev-parse', 'HEAD')
        same_reviewer = self.cli('finding-close', self.record, '--finding-id', 'F1', '--fix-commit', head,
                                 '--retest', retest / 'result.json', '--reviewer-id', 'reviewer-a',
                                 '--evidence', closure_doc)
        self.assertNotEqual(same_reviewer.returncode, 0)
        self.assertIn('must differ from the reviewer', same_reviewer.stderr)
        bad_commit = self.cli('finding-close', self.record, '--finding-id', 'F1', '--fix-commit', 'deadbeef',
                              '--retest', retest / 'result.json', '--reviewer-id', 'reviewer-c',
                              '--evidence', closure_doc)
        self.assertNotEqual(bad_commit.returncode, 0)
        self.assertIn('existing fix commit', bad_commit.stderr)
        closed = self.cli('finding-close', self.record, '--finding-id', 'F1', '--fix-commit', head,
                          '--retest', retest / 'result.json', '--reviewer-id', 'reviewer-c',
                          '--evidence', closure_doc)
        self.assertEqual(closed.returncode, 0, closed.stderr)
        finding = self.state()['findings']['F1']
        self.assertEqual(finding['status'], 'closed')
        self.assertEqual(finding['closure']['reviewer_id'], 'reviewer-c')
        self.assertEqual(finding['closure']['fix_commit'], head)
        finish = self.cli('finish', self.record)
        self.assertEqual(finish.returncode, 0, finish.stderr)
        self.assertEqual(self.cli('merge-gate', self.record).returncode, 0)

    # A2: old acceptance re-sign and post-review rebind.
    def test_v2_old_acceptance_resign_is_refused_after_code_change(self):
        self.review_task()
        passed = self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[])
        self.assertEqual(passed.returncode, 0, passed.stderr)
        passed = self.complete('spec-review', 'code-review', reviewer='reviewer-b', findings=[])
        self.assertEqual(passed.returncode, 0, passed.stderr)
        self.assertEqual(self.complete('close').returncode, 0)
        old_report = Path(self.state()['acceptance']['report']['path'])
        old_receipt = self.state()['stages'][1]['receipts'][-1]
        self.commit('later.txt', 'new code\n')
        # Re-signing the old acceptance report on the changed commit is refused.
        resign = self.cli('acceptance', self.record, '--report', old_report)
        self.assertNotEqual(resign.returncode, 0)
        self.assertIn('Old acceptance report cannot be re-signed', resign.stderr)
        accepted, new_report = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertTrue(new_report.is_file())
        self.assertEqual(json.loads(self.record.read_text())['status'], 'IN_PROGRESS')
        stale = self.cli('stage-complete', self.record, '--stage', 'standards', '--receipt', old_receipt,
                         '--cost', self.cost)
        self.assertNotEqual(stale.returncode, 0)
        self.assertIn('Changed', stale.stderr)
        # Acceptance-only text changes still require the original reviewer or a full replacement.
        self.assertEqual(self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[]).returncode, 0)
        self.assertEqual(self.complete('spec-review', 'code-review', reviewer='reviewer-b', findings=[]).returncode, 0)
        self.assertEqual(self.complete('close').returncode, 0)
        accepted, _ = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        fresh = self.complete('standards', 'code-review', reviewer='reviewer-c', findings=[])
        self.assertNotEqual(fresh.returncode, 0)
        self.assertIn('original reviewer', fresh.stderr)
        self.assertEqual(self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[]).returncode, 0)

    def test_v2_post_review_commit_revokes_pass_and_blocks_merge(self):
        self.review_task()
        self.pass_all_reviews()
        self.assertEqual(self.cli('finish', self.record).returncode, 0)
        self.assertEqual(self.cli('merge-gate', self.record).returncode, 0)
        self.git('commit', '--allow-empty', '-qm', 'empty post-review commit')
        gate = self.cli('merge-gate', self.record)
        self.assertNotEqual(gate.returncode, 0)
        state = self.state()
        self.assertNotEqual(state['status'], 'VERIFIED')
        stages = {stage['id']: stage for stage in state['stages']}
        self.assertNotEqual(stages['standards']['status'], 'passed')
        self.assertNotEqual(stages['spec-review']['status'], 'passed')
        self.commit('after-review.txt', 'changed code\n')
        finish = self.cli('finish', self.record)
        self.assertNotEqual(finish.returncode, 0)
        self.assertIn('standards', finish.stderr)

    # A2: duplicate rounds never consume another passing round.
    def test_v2_duplicate_review_round_is_refused_without_consuming_the_cap(self):
        self.script = self.copied_scripts(lambda rules: rules.update(max_review_rounds=2))
        self.review_task()
        first = self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[])
        self.assertEqual(first.returncode, 0, first.stderr)
        stage = {s['id']: s for s in self.state()['stages']}['standards']
        original_receipt = Path(stage['receipts'][-1])
        duplicate = original_receipt.with_name(original_receipt.stem + '-duplicate.json')
        duplicate.write_text(original_receipt.read_text())
        before = self.record.read_text()
        refused = self.cli('stage-complete', self.record, '--stage', 'standards',
                           '--receipt', duplicate, '--cost', self.cost)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('Duplicate review round', refused.stderr)
        self.assertEqual(self.record.read_text(), before)
        self.assertEqual(len(self.state()['stages'][1]['completions']), 1)
        # Two distinct rounds still fit the rule source's max_review_rounds = 2.
        accepted, _ = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        second = self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[])
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(len(self.state()['stages'][1]['completions']), 2)
        accepted, _ = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        capped = self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[])
        self.assertNotEqual(capped.returncode, 0)
        self.assertIn('Review round cap reached', capped.stderr)
        stage = {s['id']: s for s in self.state()['stages']}['standards']
        self.assertEqual(stage['blocked_by'], 'review_round_cap')

    # A2: changed rule source invalidates old signatures instead of silently re-signing.
    def test_v2_rule_source_change_invalidates_old_closure(self):
        self.review_task()
        self.pass_all_reviews()
        self.assertEqual(self.cli('finish', self.record).returncode, 0)
        self.assertEqual(self.cli('merge-gate', self.record).returncode, 0)
        self.script = self.copied_scripts(lambda rules: rules.update(max_review_rounds=4))
        for command in (('merge-gate', self.record), ('finish', self.record),
                        ('review-input', self.record, '--stage', 'standards')):
            with self.subTest(command=command[0]):
                result = self.cli(*command)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('Unsupported or changed rules', result.stderr)
        self.assertEqual(self.state()['status'], 'VERIFIED')

    # A2: shell pipelines without pipefail cannot pass as green checks.
    def test_pipeline_swallow_is_refused_and_pipefail_preserves_status(self):
        unsafe = self.cli('run', '--out', self.root / 'unsafe', '--', 'bash', '-c', 'exit 7 | cat')
        self.assertNotEqual(unsafe.returncode, 0)
        self.assertIn('pipefail', unsafe.stderr)
        self.assertFalse((self.root / 'unsafe').exists())
        safe = self.cli('run', '--out', self.root / 'safe', '--', 'bash', '-o', 'pipefail', '-c',
                        'exit 7 | cat')
        self.assertEqual(safe.returncode, 7)
        self.assertEqual(json.loads((self.root / 'safe/result.json').read_text())['exit_code'], 7)
        ok = self.cli('run', '--out', self.root / 'ok', '--', 'bash', '-o', 'pipefail', '-c',
                      'printf "ok\\n" | cat')
        self.assertEqual(ok.returncode, 0, ok.stderr)
        # A manually stored result with a swallowing pipeline is refused by the v2 check gate too.
        tree = json.loads((self.root / 'ok/result.json').read_text())['tree_after']
        head = self.git('rev-parse', 'HEAD')
        forged = self.root / 'forged-check'
        forged.mkdir()
        log = forged / 'output.log'
        log.write_text('looks green\n')
        (forged / 'result.json').write_text(json.dumps({
            'argv': ['bash', '-c', 'exit 7 | cat'], 'cwd': str(self.repo), 'head': head,
            'tree_before': tree, 'tree_after': tree, 'exit_code': 0,
            'started_at': 0, 'duration_seconds': 0,
            'output_sha256': hashlib.sha256(log.read_bytes()).hexdigest()}))
        result = self.plan(version=2, intent='implement')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.complete('preflight').returncode, 0)
        self.assertEqual(self.complete('document').returncode, 0)
        proof = self.root / 'proof.md'
        proof.write_text('Synthetic successful execution and verification trace.\n')
        out = self.root / 'receipt-unsafe-verify.json'
        made = self.cli('stage-receipt', self.record, '--stage', 'verify', '--obligation', 'output',
                        '--mode', 'read', '--verification', 'pass', '--adaptation', 'synthetic pc contract',
                        '--input', self.facts, '--artifact', proof,
                        '--check', forged / 'result.json', '--out', out)
        self.assertEqual(made.returncode, 0, made.stderr)
        verified = self.cli('stage-complete', self.record, '--stage', 'verify',
                            '--receipt', out, '--cost', self.cost)
        self.assertNotEqual(verified.returncode, 0)
        self.assertIn('pipefail', verified.stderr)

    def test_v1_records_keep_old_flow_and_refuse_v2_only_records(self):
        result = self.plan(version=None)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.state()['schema'], 1)
        self.assertNotIn('version', self.state())
        refused = self.cli('dispatch', self.record, '--role', 'implement', '--main-session', 'main-1')
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('explicitly selected v2', refused.stderr)
        gate = self.cli('merge-gate', self.record)
        self.assertNotEqual(gate.returncode, 0)
        self.assertIn('v1 keeps the old flow', gate.stderr)


if __name__ == '__main__':
    unittest.main()
