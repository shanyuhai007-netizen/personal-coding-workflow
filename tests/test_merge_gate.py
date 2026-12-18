"""V2 merge-gate contract tests through the public CLI with synthetic fixtures."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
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
        os.environ['PERSONAL_CODING_STATE_ROOT'] = str(self.root / 'state')
        self.addCleanup(os.environ.pop, 'PERSONAL_CODING_STATE_ROOT', None)
        self.script = SCRIPT
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.git('init', '-q')
        self.git('config', 'user.email', 'fixture@example.invalid')
        self.git('config', 'user.name', 'Fixture')
        (self.repo / 'app.txt').write_text('fixture\n')
        (self.repo / 'trusted_executables.json').write_text(json.dumps({
            'trusted_executables': [sys.executable]}))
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

    def cli_stdin(self, input_text, *args):
        return subprocess.run([sys.executable, str(self.script), *map(str, args)], cwd=self.repo,
                              capture_output=True, text=True, input=input_text)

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
            command = ['run', '--version', '2'] if self.state().get('schema') == 2 else ['run']
            self.assertEqual(self.cli(*command, '--out', check, '--',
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

    def finish_ok(self, *extra, base=None, head=None):
        state = self.state()
        base_value = base or state.get('base') or self.git('rev-parse', 'HEAD')
        head_value = head or self.git('rev-parse', 'HEAD')
        return self.cli('finish', self.record, '--pr', '11', '--base', base_value,
                        '--ci-sha', head_value, *extra)

    def commit(self, name='change.txt', text='change\n'):
        (self.repo / name).write_text(text)
        self.git('add', name)
        self.git('commit', '-qm', 'post-review change')

    def stage_state(self, stage_id):
        return {stage['id']: stage for stage in self.state()['stages']}[stage_id]

    def new_retest(self, name):
        out = self.root / name
        result = self.cli('run', '--version', '2', '--out', out, '--',
                          sys.executable, '-c', 'print("retest passes")')
        self.assertEqual(result.returncode, 0, result.stderr)
        return out / 'result.json'

    def closure_doc(self, name='closure.md'):
        path = self.root / name
        path.write_text('Independent closure record: finding verified fixed on the current commit.\n')
        return path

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
                            '--child-session', 'child-1', '--experiment-group', 'pilot',
                            '--host', 'fixture-host', '--started-at', '2026-12-15T10:00:00Z')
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
        # A second active coding worker on the same host is refused.
        blocked = self.cli('dispatch', self.record, '--role', 'implement', '--main-session', 'main-2',
                           '--child-session', 'child-2', '--host', 'fixture-host')
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn('one active coding worker', blocked.stderr)
        closed = self.cli('dispatch', self.record, '--dispatch-id', dispatch_id, '--ended-at', '2026-12-15T12:00:00Z')
        self.assertEqual(closed.returncode, 0, closed.stderr)
        self.assertEqual(self.state()['dispatches'][0]['ended_at'], '2026-12-15T12:00:00Z')
        self.pass_all_reviews()
        finish = self.finish_ok()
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
        self.assertEqual([review['verdict'] for review in closeout['reviews']], ['pass', 'pass'])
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
        self.assertEqual(self.cli('run', '--version', '2', '--out', retest, '--', sys.executable, '-c',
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
        finish = self.finish_ok()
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
        self.assertEqual(self.finish_ok().returncode, 0)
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
        self.assertEqual(self.finish_ok().returncode, 0)
        self.assertEqual(self.cli('merge-gate', self.record).returncode, 0)
        self.script = self.copied_scripts(lambda rules: rules.update(max_review_rounds=4))
        for command in (('merge-gate', self.record), ('finish', self.record),
                        ('review-input', self.record, '--stage', 'standards')):
            with self.subTest(command=command[0]):
                result = self.cli(*command)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('Unsupported or changed rules', result.stderr)
        self.assertEqual(self.state()['status'], 'VERIFIED')

    # A2: v2 checks are direct-exec argv steps from repo trusted_executables.json; shell
    # pipelines are rejected at the whitelist/schema and step exit codes are preserved.
    def test_shell_pipeline_is_refused_and_step_exit_codes_are_preserved(self):
        unsafe = self.cli('run', '--version', '2', '--out', self.root / 'unsafe', '--', 'bash', '-c',
                          'exit 7 | cat')
        self.assertNotEqual(unsafe.returncode, 0)
        for term in ('trusted_executables', 'direct argv'):
            self.assertIn(term, unsafe.stderr)
        self.assertFalse((self.root / 'unsafe').exists())
        safe = self.cli('run', '--version', '2', '--out', self.root / 'safe', '--',
                        sys.executable, '-c', 'import sys; sys.exit(7)')
        self.assertEqual(safe.returncode, 7, safe.stderr)
        safe_record = json.loads((self.root / 'safe/result.json').read_text())
        self.assertEqual(safe_record['exit_code'], 7)
        self.assertEqual(safe_record['steps'][0]['returncode'], 7)
        steps = self.root / 'steps.json'
        steps.write_text(json.dumps({'steps': [
            [sys.executable, '-c', 'print("first")'],
            [sys.executable, '-c', 'import sys; sys.exit(7)']]}))
        multi = self.cli('run', '--version', '2', '--out', self.root / 'multi', '--steps', steps)
        self.assertEqual(multi.returncode, 7, multi.stderr)
        multi_record = json.loads((self.root / 'multi/result.json').read_text())
        self.assertEqual([step['returncode'] for step in multi_record['steps']], [0, 7])
        ok = self.cli('run', '--version', '2', '--out', self.root / 'ok', '--',
                      sys.executable, '-c', 'print("ok")')
        self.assertEqual(ok.returncode, 0, ok.stderr)
        # A manually stored result with a shell/untracked argv is refused by the v2 check gate too.
        ok_record = json.loads((self.root / 'ok/result.json').read_text())
        tree = ok_record['tree_after']
        head = self.git('rev-parse', 'HEAD')
        forged = self.root / 'forged-check'
        forged.mkdir()
        (forged / 'result.json').write_text(json.dumps({
            'version': 2, 'cwd': ok_record['cwd'], 'head': head,
            'repo_root': ok_record['repo_root'], 'trusted_config': ok_record['trusted_config'],
            'tree_before': tree, 'tree_after': tree, 'exit_code': 0,
            'started_at': 0, 'duration_seconds': 0,
            'steps': [{'index': 1, 'argv': ['bash', '-c', 'exit 7 | cat'], 'returncode': 0,
                       'stdout': 'step-1.stdout.log', 'stderr': 'step-1.stderr.log',
                       'stdout_sha256': hashlib.sha256(b'').hexdigest(),
                       'stderr_sha256': hashlib.sha256(b'').hexdigest()}]}))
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
        self.assertIn('trusted_executables', verified.stderr)

    # F1: fix commits must descend from the first-seen head and change the tree.
    def test_finding_closure_requires_newer_tree_changing_fix_commit(self):
        self.review_task()
        self.commit('pre-review.txt', 'pre-reviewed delivery\n')
        accepted, _ = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        failed = self.complete('standards', 'code-review', reviewer='reviewer-a', verdict='fail',
                               findings=[{'id': 'F1', 'severity': 'P1', 'summary': 'Defect'}])
        self.assertNotEqual(failed.returncode, 0)
        state = self.state()
        first_head = state['findings']['F1']['first_seen']['head']
        base = state['base']
        self.assertNotEqual(base, first_head)
        self.commit('fix.txt', 'fixed\n')
        fix_head = self.git('rev-parse', 'HEAD')
        self.git('commit', '--allow-empty', '-qm', 'empty after report')
        empty_head = self.git('rev-parse', 'HEAD')
        self.commit('final-fix.txt', 'fixed deeper\n')
        final_head = self.git('rev-parse', 'HEAD')
        retest = self.new_retest('retest-f1')
        closure = self.closure_doc()

        def close(fix_ref):
            return self.cli('finding-close', self.record, '--finding-id', 'F1', '--fix-commit', fix_ref,
                            '--retest', retest, '--reviewer-id', 'reviewer-c', '--evidence', closure)

        for label, candidate in (('base', base), ('reviewed-head', first_head), ('empty', empty_head)):
            with self.subTest(case=label):
                refused = close(candidate)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn('fix commit', refused.stderr.lower())
        closed = close(final_head)
        self.assertEqual(closed.returncode, 0, closed.stderr)
        self.assertEqual(self.state()['findings']['F1']['closure']['fix_commit'], final_head)

    # F2: a closed finding can be re-closed with a fresh retest after new commits.
    def test_closed_finding_refreshes_after_new_commit_and_merge_gate_passes(self):
        self.review_task()
        failed = self.complete('standards', 'code-review', reviewer='reviewer-a', verdict='fail',
                               findings=[{'id': 'F1', 'severity': 'P1', 'summary': 'Defect'}])
        self.assertNotEqual(failed.returncode, 0)
        self.commit('fix1.txt', 'fix one\n')
        fix_head = self.git('rev-parse', 'HEAD')
        accepted, _ = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertEqual(self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[]).returncode, 0)
        self.assertEqual(self.complete('spec-review', 'code-review', reviewer='reviewer-b', findings=[]).returncode, 0)
        self.assertEqual(self.complete('close').returncode, 0)
        retest1 = self.new_retest('retest1')
        closure1 = self.closure_doc('closure1.md')
        closed = self.cli('finding-close', self.record, '--finding-id', 'F1', '--fix-commit', fix_head,
                          '--retest', retest1, '--reviewer-id', 'reviewer-c', '--evidence', closure1)
        self.assertEqual(closed.returncode, 0, closed.stderr)
        self.assertEqual(self.finish_ok().returncode, 0)
        self.assertEqual(self.cli('merge-gate', self.record).returncode, 0)
        original_record = self.record.read_text()
        tampered = json.loads(original_record)
        tampered['findings']['F1']['closure']['fix_commit'] = self.state()['findings']['F1']['first_seen']['head']
        self.record.write_text(json.dumps(tampered, ensure_ascii=False, indent=2) + '\n')
        old_commit_gate = self.cli('merge-gate', self.record)
        self.assertNotEqual(old_commit_gate.returncode, 0)
        self.assertIn('closure invalid', old_commit_gate.stderr)
        self.record.write_text(original_record)
        # A later commit invalidates the old retest; re-close with a fresh retest instead of sticking closed.
        self.commit('later.txt', 'later delivery change\n')
        later_head = self.git('rev-parse', 'HEAD')
        accepted, _ = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertEqual(self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[]).returncode, 0)
        self.assertEqual(self.complete('spec-review', 'code-review', reviewer='reviewer-b', findings=[]).returncode, 0)
        self.assertEqual(self.complete('close').returncode, 0)
        stale = self.cli('finish', self.record)
        self.assertNotEqual(stale.returncode, 0)
        self.assertIn('F1', stale.stderr)
        retest2 = self.new_retest('retest2')
        closure2 = self.closure_doc('closure2.md')
        refreshed = self.cli('finding-close', self.record, '--finding-id', 'F1', '--fix-commit', fix_head,
                             '--retest', retest2, '--reviewer-id', 'reviewer-c', '--evidence', closure2)
        self.assertEqual(refreshed.returncode, 0, refreshed.stderr)
        finding = self.state()['findings']['F1']
        self.assertEqual(finding['status'], 'closed')
        self.assertEqual(len(finding['closure_history']), 1)
        self.assertEqual(finding['closure_history'][0]['retest']['path'], str(retest1.resolve()))
        self.assertEqual(finding['closure']['retest']['path'], str(retest2.resolve()))
        finish = self.finish_ok()
        self.assertEqual(finish.returncode, 0, finish.stderr)
        self.assertEqual(self.state()['closeout']['head'], later_head)
        gate = self.cli('merge-gate', self.record)
        self.assertEqual(gate.returncode, 0, gate.stderr)
        self.assertIn('MERGE_ALLOWED commit ' + later_head, gate.stdout)

    def test_staggered_finding_closures_refresh_earlier_closure(self):
        self.review_task()
        failed = self.complete('standards', 'code-review', reviewer='reviewer-a', verdict='fail',
                               findings=[{'id': 'F1', 'severity': 'P1', 'summary': 'First defect'},
                                         {'id': 'F2', 'severity': 'P1', 'summary': 'Second defect'}])
        self.assertNotEqual(failed.returncode, 0)
        self.commit('fix1.txt', 'fix first\n')
        fix1 = self.git('rev-parse', 'HEAD')
        accepted, _ = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertEqual(self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[]).returncode, 0)
        self.assertEqual(self.complete('spec-review', 'code-review', reviewer='reviewer-b', findings=[]).returncode, 0)
        self.assertEqual(self.complete('close').returncode, 0)
        retest1 = self.new_retest('stagger-retest1')
        closure1 = self.closure_doc('stagger-closure1.md')
        first = self.cli('finding-close', self.record, '--finding-id', 'F1', '--fix-commit', fix1,
                         '--retest', retest1, '--reviewer-id', 'reviewer-c', '--evidence', closure1)
        self.assertEqual(first.returncode, 0, first.stderr)
        still_open = self.cli('finish', self.record)
        self.assertNotEqual(still_open.returncode, 0)
        self.assertIn('open blocking finding F2', still_open.stderr)
        self.commit('fix2.txt', 'fix second\n')
        fix2 = self.git('rev-parse', 'HEAD')
        accepted, _ = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertEqual(self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[]).returncode, 0)
        self.assertEqual(self.complete('spec-review', 'code-review', reviewer='reviewer-b', findings=[]).returncode, 0)
        self.assertEqual(self.complete('close').returncode, 0)
        retest2 = self.new_retest('stagger-retest2')
        closure2 = self.closure_doc('stagger-closure2.md')
        second = self.cli('finding-close', self.record, '--finding-id', 'F2', '--fix-commit', fix2,
                          '--retest', retest2, '--reviewer-id', 'reviewer-c', '--evidence', closure2)
        self.assertEqual(second.returncode, 0, second.stderr)
        stale = self.cli('finish', self.record)
        self.assertNotEqual(stale.returncode, 0)
        self.assertIn('finding F1 closure invalid', stale.stderr)
        refresh = self.cli('finding-close', self.record, '--finding-id', 'F1', '--fix-commit', fix1,
                           '--retest', retest2, '--reviewer-id', 'reviewer-c', '--evidence', closure2)
        self.assertEqual(refresh.returncode, 0, refresh.stderr)
        state = self.state()
        self.assertEqual(len(state['findings']['F1']['closure_history']), 1)
        finish = self.finish_ok()
        self.assertEqual(finish.returncode, 0, finish.stderr)
        gate = self.cli('merge-gate', self.record)
        self.assertEqual(gate.returncode, 0, gate.stderr)

    # F3/Plan A: v2 trusted-executables steps reject old shell bypass shapes via schema or
    # argv[0] whitelist, while v1 run behavior stays unchanged.
    # Plan A: v2 trusted steps reject legacy bypass shapes via schema/argv[0] whitelist;
    # v1 run behavior stays unchanged. One consolidated table replaces earlier duplicate lists.
    def test_trusted_steps_reject_combined_bypass_samples_and_keep_v1_behavior(self):
        (self.repo / 'sourced.sh').write_text('exit 7 | cat\n')
        direct_script = self.root / 'direct-unsafe.sh'
        direct_script.write_text('#!/bin/bash\nexit 7 | cat\n')
        direct_script.chmod(0o755)
        unsafe = (
            ('shell-template', ['bash', '-o', 'pipefail', '-c', 'exit 7 | cat'], None),
            ('bash-c', ['bash', '-c', 'exit 7 | cat'], None),
            ('bash-long-rcfile', ['bash', '--rcfile', '/dev/null', '-c', 'exit 7 | cat'], None),
            ('bash-long-init-file', ['bash', '--init-file', '/dev/null', '-c', 'exit 7 | cat'], None),
            ('nested-bash', ['bash', '-c', 'bash -c "exit 7 | cat"'], None),
            ('nested-sh', ['bash', '-c', "sh -c 'exit 7 | cat'"], None),
            ('eval', ['bash', '-c', 'eval "exit 7 | cat"'], None),
            ('dot-source', ['bash', '-c', '. ./sourced.sh'], None),
            ('cond-and-set', ['bash', '-c', 'false && set -o pipefail; exit 7 | cat'], None),
            ('subshell-set', ['bash', '-c', '(set -o pipefail); exit 7 | cat'], None),
            ('if-false-set', ['bash', '-c', 'if false; then set -o pipefail; fi; exit 7 | cat'], None),
            ('env-wrapper', ['env', 'bash', '-c', 'exit 7 | cat'], None),
            ('env-options', ['env', '-i', 'FOO=bar', 'bash', '-ec', 'exit 7 | cat'], None),
            ('env-split', ['env', '-iS', "bash -c 'exit 7 | cat'"], None),
            ('find-exec', ['find', '.', '-exec', 'bash', '-c', 'exit 7 | cat', ';'], None),
            ('xargs', ['xargs', 'bash', '-c', 'exit 7 | cat'], None),
            ('timeout', ['timeout', '5', 'bash', '-c', 'exit 7 | cat'], None),
            ('script', ['bash', str(self.repo / 'sourced.sh')], None),
            ('unlisted-script', [str(self.repo / 'sourced.sh')], None),
            ('bare-python', ['python3', '-c', 'print(1)'], None),
            ('relative-script', ['./direct-unsafe.sh'], None),
            ('direct-script', [str(direct_script)], None),
            ('unlisted-bash', ['/bin/bash', '-o', 'pipefail', '-c', 'exit 7 | cat'], None),
            ('command-string', ['echo ok | cat'], None),
            ('array-assign', ['bash', '-c', 'arr=(x); exit 7 | cat'], None),
            ('command-eval', ['bash', '-c', 'command eval "exit 7 | cat"'], None),
            ('builtin-eval', ['bash', '-c', 'builtin eval "exit 7 | cat"'], None),
            ('command-dot', ['bash', '-c', 'command . ./sourced.sh'], None),
            ('builtin-source', ['bash', '-c', 'builtin source ./sourced.sh'], None),
            ('eval-var-dq', ['bash', '-c', 'x="exit 7 | cat"; eval "$x"'], None),
            ('eval-var-bare', ['bash', '-c', 'x="exit 7 | cat"; eval $x'], None),
            ('nested-sh-var', ['bash', '-c', 'x="exit 7 | cat"; sh -c "$x"'], None),
            ('stdin-script', ['bash'], 'exit 7 | cat\n'),
            ('nested-herestring', ['bash', '-c', 'bash <<< "exit 7 | cat"'], None),
            ('arithmetic-subst', ['bash', '-c', 'echo $(( $(exit 7 | cat) ))'], None),
            ('brace-subst', ['bash', '-c', 'echo ${x:-$(exit 7 | cat)}'], None),
            ('heredoc-subst', ['bash', '-c', 'cat <<EOF\n$(exit 7 | cat)\nEOF'], None),
            ('shell-heredoc', ['bash', '-c', 'bash <<EOF\nexit 7 | cat\nEOF'], None),
        )
        for label, argv, stdin in unsafe:
            with self.subTest(case=label):
                out = self.root / ('guard-unsafe-' + label)
                refused = self.cli_stdin(stdin, 'run', '--version', '2', '--out', out, '--', *argv) if stdin else \
                    self.cli('run', '--version', '2', '--out', out, '--', *argv)
                self.assertNotEqual(refused.returncode, 0)
                for term in ('trusted_executables', 'direct argv'):
                    self.assertIn(term, refused.stderr)
                self.assertFalse(out.exists())
        safe = (
            ('direct-argv', [sys.executable, '-c', 'print("fixture okay")'], 0),
            ('exit-7', [sys.executable, '-c', 'import sys; sys.exit(7)'], 7),
            ('metachar-args', [sys.executable, '-c', 'import sys; print(sys.argv[1])', 'a|b;$(x)'], 0),
        )
        for label, argv, expected in safe:
            with self.subTest(case=label):
                out = self.root / ('guard-safe-' + label)
                allowed = self.cli('run', '--version', '2', '--out', out, '--', *argv)
                self.assertEqual(allowed.returncode, expected, allowed.stderr)
                self.assertEqual(json.loads((out / 'result.json').read_text())['exit_code'], expected)
        # v1 keeps its original behavior for the same shapes and never reads trusted config.
        v1_out = self.root / 'guard-v1-eval'
        v1 = self.cli('run', '--out', v1_out, '--', 'bash', '-c', 'command eval "exit 7 | cat"')
        self.assertEqual(v1.returncode, 0, v1.stderr)
        self.assertEqual(json.loads((v1_out / 'result.json').read_text())['exit_code'], 0)
    # F4/SPEC-4: cross-record host mutex, role classification, sessions and ordered intervals.
    def test_dispatch_cross_record_mutex_roles_sessions_and_times(self):
        self.review_task()
        first = self.cli('dispatch', self.record, '--role', 'implement', '--main-session', 'main-a',
                         '--child-session', 'child-a', '--host', 'shared-host',
                         '--started-at', '2026-12-15T10:00:00Z')
        self.assertEqual(first.returncode, 0, first.stderr)
        first_id = first.stdout.strip()
        for role in ('Implement', 'coding-worker', 'implement-2'):
            with self.subTest(role=role):
                blocked = self.cli('dispatch', self.record, '--role', role, '--main-session', 'main-x',
                                   '--child-session', 'child-x', '--host', 'shared-host')
                self.assertNotEqual(blocked.returncode, 0)
                self.assertIn('one active coding worker', blocked.stderr)
        unknown = self.cli('dispatch', self.record, '--role', 'mystery-role', '--main-session', 'main-x',
                           '--child-session', 'child-x', '--host', 'other-host')
        self.assertNotEqual(unknown.returncode, 0)
        self.assertIn('role', unknown.stderr.lower())
        empty_child = self.cli('dispatch', self.record, '--role', 'implement', '--main-session', 'main-x',
                               '--host', 'free-host')
        self.assertNotEqual(empty_child.returncode, 0)
        self.assertIn('child session', empty_child.stderr.lower())
        inverted = self.cli('dispatch', self.record, '--role', 'review', '--main-session', 'main-r',
                            '--child-session', 'child-r', '--host', 'free-host',
                            '--started-at', '2026-12-15T12:00:00Z', '--ended-at', '2026-12-15T11:00:00Z')
        self.assertNotEqual(inverted.returncode, 0)
        self.assertIn('ended_at', inverted.stderr.lower())
        malformed = self.cli('dispatch', self.record, '--role', 'review', '--main-session', 'main-r',
                             '--child-session', 'child-r', '--host', 'free-host',
                             '--started-at', 'not-a-time')
        self.assertNotEqual(malformed.returncode, 0)
        record_a = self.record
        self.record = self.root / 'task-b.json'
        planned = self.plan(version=2, max_attempts=12)
        self.assertEqual(planned.returncode, 0, planned.stderr)
        cross = self.cli('dispatch', self.record, '--role', 'fix-worker', '--main-session', 'main-b',
                         '--child-session', 'child-b', '--host', 'shared-host', '--ticket', 'ticket-b')
        self.assertNotEqual(cross.returncode, 0)
        self.assertIn('one active coding worker', cross.stderr)
        self.assertEqual(self.state()['dispatches'], [])
        review = self.cli('dispatch', self.record, '--role', 'review', '--main-session', 'main-r2',
                          '--child-session', 'child-r2', '--host', 'shared-host', '--ticket', 'ticket-b')
        self.assertEqual(review.returncode, 0, review.stderr)
        self.record = record_a
        early_close = self.cli('dispatch', self.record, '--dispatch-id', first_id,
                               '--ended-at', '2026-12-15T09:00:00Z')
        self.assertNotEqual(early_close.returncode, 0)
        self.assertIn('ended_at', early_close.stderr.lower())
        closed = self.cli('dispatch', self.record, '--dispatch-id', first_id,
                          '--ended-at', '2026-12-15T12:00:00Z')
        self.assertEqual(closed.returncode, 0, closed.stderr)
        self.record = self.root / 'task-b.json'
        after_close = self.cli('dispatch', self.record, '--role', 'implement', '--main-session', 'main-b2',
                               '--child-session', 'child-b2', '--host', 'shared-host', '--ticket', 'ticket-b')
        self.assertEqual(after_close.returncode, 0, after_close.stderr)

    # F5/STD-2/SPEC-3: mapping validation, preservation and merge-gate checks.
    def test_closeout_mapping_validated_on_finish_and_merge_gate_and_preserved(self):
        planned = self.plan(version=2, max_attempts=12)
        self.assertEqual(planned.returncode, 0, planned.stderr)
        self.assertEqual(self.complete('preflight').returncode, 0)
        accepted, _ = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.commit('delivery.txt', 'delivered\n')
        head = self.git('rev-parse', 'HEAD')
        accepted, _ = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.pass_all_reviews()
        base = self.state()['base']
        self.assertNotEqual(base, head)
        bad_cases = (
            ('bad-pr', ['--pr', 'not-a-pr'], 'pr'),
            ('bad-base', ['--base', 'deadbeef'], 'base'),
            ('bad-ci', ['--ci-sha', 'deadbeef'], 'ci_sha'),
            ('stale-ci', ['--ci-sha', base], 'ci_sha'),
            ('orphan-parent', ['--ci-parent', head], 'ci_parent'),
        )
        for label, args, word in bad_cases:
            with self.subTest(case=label):
                refused = self.cli('finish', self.record, *args)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn(word, refused.stderr.lower())
        finish = self.cli('finish', self.record, '--pr', '11', '--base', base, '--ci-sha', head)
        self.assertEqual(finish.returncode, 0, finish.stderr)
        closeout = self.state()['closeout']
        self.assertEqual((closeout['pr'], closeout['base'], closeout['ci_sha']), ('11', base, head))
        self.assertEqual([review['verdict'] for review in closeout['reviews']], ['pass', 'pass'])
        self.assertEqual(self.cli('merge-gate', self.record).returncode, 0)
        again = self.cli('finish', self.record)
        self.assertEqual(again.returncode, 0, again.stderr)
        preserved = self.state()['closeout']
        self.assertEqual((preserved['pr'], preserved['base'], preserved['ci_sha']),
                         ('11', base, head))
        tree = self.git('rev-parse', 'HEAD^{tree}')
        merge_sha = self.git('commit-tree', tree, '-p', head, '-p', base, '-m', 'ci merge result')
        mapped = self.cli('finish', self.record, '--pr', '11', '--base', base,
                          '--ci-sha', merge_sha, '--ci-parent', head)
        self.assertEqual(mapped.returncode, 0, mapped.stderr)
        closeout = self.state()['closeout']
        self.assertEqual((closeout['ci_sha'], closeout['ci_parent']), (merge_sha, head))
        self.assertEqual(self.cli('merge-gate', self.record).returncode, 0)
        wrong_parent = self.cli('finish', self.record, '--pr', '11', '--base', base,
                                '--ci-sha', merge_sha, '--ci-parent', base)
        self.assertNotEqual(wrong_parent.returncode, 0)
        self.assertIn('ci_parent', wrong_parent.stderr.lower())
        stale_parent = self.cli('finish', self.record, '--pr', '11', '--base', base,
                                '--ci-sha', base, '--ci-parent', head)
        self.assertNotEqual(stale_parent.returncode, 0)
        preserved_closeout = self.state()['closeout']
        self.assertEqual((preserved_closeout['pr'], preserved_closeout['base'],
                          preserved_closeout['ci_sha'], preserved_closeout['ci_parent']),
                         ('11', base, merge_sha, head))
        original = self.record.read_text()
        tamper_cases = (
            ('ci-sha', {'ci_sha': 'f' * 40, 'ci_parent': ''}, 'ci_sha'),
            ('ci-stale', {'ci_sha': base, 'ci_parent': ''}, 'ci_sha'),
            ('ci-parent', {'ci_sha': merge_sha, 'ci_parent': base}, 'ci_parent'),
            ('base', {'base': 'deadbeef'}, 'base'),
            ('pr', {'pr': 'forged'}, 'pr'),
            ('review-verdict', {'reviews': None}, 'review'),
        )
        for label, changes, word in tamper_cases:
            with self.subTest(tamper=label):
                changed = json.loads(original)
                for key, value in changes.items():
                    if key == 'reviews' and value is None:
                        for review in changed['closeout']['reviews']:
                            review['verdict'] = None
                    else:
                        changed['closeout'][key] = value
                self.record.write_text(json.dumps(changed, ensure_ascii=False, indent=2) + '\n')
                refused = self.cli('merge-gate', self.record)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn(word, refused.stderr.lower())
        self.record.write_text(original)

    def test_merge_gate_validates_recorded_dispatch_and_retrospective(self):
        self.review_task()
        dispatch = self.cli('dispatch', self.record, '--role', 'implement', '--main-session', 'main-1',
                            '--child-session', 'child-1', '--host', 'retro-host',
                            '--started-at', '2026-12-15T10:00:00Z')
        self.assertEqual(dispatch.returncode, 0, dispatch.stderr)
        dispatch_id = dispatch.stdout.strip()
        closed = self.cli('dispatch', self.record, '--dispatch-id', dispatch_id,
                          '--ended-at', '2026-12-15T12:00:00Z')
        self.assertEqual(closed.returncode, 0, closed.stderr)
        self.pass_all_reviews()
        self.assertEqual(self.finish_ok().returncode, 0)
        retro_report = self.root / 'retro.json'
        retro_report.write_text(json.dumps({'confirmed_fixed_findings': ['F1'],
                                            'reopened_findings': [], 'human_interventions': []}))
        self.assertEqual(self.cli('retrospective', self.record, '--report', retro_report).returncode, 0)
        self.assertEqual(self.cli('merge-gate', self.record).returncode, 0)
        retro_report.write_text(json.dumps({'confirmed_fixed_findings': ['tampered']}))
        altered = self.cli('merge-gate', self.record)
        self.assertNotEqual(altered.returncode, 0)
        self.assertIn('retrospective', altered.stderr)
        retro_report.write_text(json.dumps({'confirmed_fixed_findings': ['F1'], 'reopened_findings': [],
                                            'human_interventions': []}))
        original = json.loads(self.record.read_text())
        changed = json.loads(json.dumps(original))
        changed['dispatches'][0]['child_session'] = ''
        self.record.write_text(json.dumps(changed, ensure_ascii=False, indent=2) + '\n')
        empty_child = self.cli('merge-gate', self.record)
        self.assertNotEqual(empty_child.returncode, 0)
        self.assertIn('child_session', empty_child.stderr)
        changed = json.loads(json.dumps(original))
        changed['dispatches'][0]['ended_at'] = '2026-12-15T09:00:00Z'
        self.record.write_text(json.dumps(changed, ensure_ascii=False, indent=2) + '\n')
        inverted = self.cli('merge-gate', self.record)
        self.assertNotEqual(inverted.returncode, 0)
        self.assertIn('ended_at', inverted.stderr)
        self.record.write_text(json.dumps(original, ensure_ascii=False, indent=2) + '\n')

    # F6: duplicate failed or pass-with-blocking rounds do not spend attempts or append keys/findings.
    def test_duplicate_failed_and_pass_blocking_rounds_do_not_change_attempts_or_round_keys(self):
        self.review_task(max_attempts=5)
        receipt, made = self.make_receipt('standards', 'code-review', reviewer='reviewer-a', verdict='fail',
                                          findings=[{'id': 'F1', 'severity': 'P1', 'summary': 'Broken'}])
        self.assertEqual(made.returncode, 0, made.stderr)
        first = self.cli('stage-complete', self.record, '--stage', 'standards', '--receipt', receipt,
                         '--cost', self.cost)
        self.assertNotEqual(first.returncode, 0)
        state = self.state()
        stage = self.stage_state('standards')
        self.assertEqual((stage['attempts'], len(stage['round_keys']), len(state['findings']['F1']['reports'])),
                         (1, 1, 1))
        duplicate = receipt.with_name(receipt.stem + '-repeat.json')
        duplicate.write_text(receipt.read_text())
        before = self.record.read_bytes()
        repeated = self.cli('stage-complete', self.record, '--stage', 'standards', '--receipt', duplicate,
                            '--cost', self.cost)
        self.assertNotEqual(repeated.returncode, 0)
        self.assertIn('Duplicate review round', repeated.stderr)
        self.assertEqual(self.record.read_bytes(), before)
        stage = self.stage_state('standards')
        self.assertEqual((stage['attempts'], len(stage['round_keys']),
                          len(self.state()['findings']['F1']['reports'])), (1, 1, 1))
        # Pass verdict carrying blocking findings: first attempt records the round key; repeat changes nothing.
        self.record = self.root / 'task-pass-blocking.json'
        self.review_task(max_attempts=5)
        blocking_receipt, made = self.make_receipt(
            'standards', 'code-review', reviewer='reviewer-a',
            findings=[{'id': 'F2', 'severity': 'P1', 'summary': 'Still breaking'}])
        self.assertEqual(made.returncode, 0, made.stderr)
        refused = self.cli('stage-complete', self.record, '--stage', 'standards',
                           '--receipt', blocking_receipt, '--cost', self.cost)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('blocking findings still open', refused.stderr)
        stage = self.stage_state('standards')
        self.assertEqual((stage['attempts'], len(stage['round_keys'])), (1, 1))
        self.assertEqual(len(self.state()['findings']['F2']['reports']), 1)
        repeat = blocking_receipt.with_name(blocking_receipt.stem + '-repeat.json')
        repeat.write_text(blocking_receipt.read_text())
        before = self.record.read_bytes()
        repeated = self.cli('stage-complete', self.record, '--stage', 'standards', '--receipt', repeat,
                            '--cost', self.cost)
        self.assertNotEqual(repeated.returncode, 0)
        self.assertIn('Duplicate review round', repeated.stderr)
        self.assertEqual(self.record.read_bytes(), before)
        stage = self.stage_state('standards')
        self.assertEqual((stage['attempts'], len(stage['round_keys'])), (1, 1))
        self.assertEqual(len(self.state()['findings']['F2']['reports']), 1)

    # F7: reopening records its reporter and prevents that reporter from closing their own reopening.
    def test_reopened_finding_records_reporters_and_requires_non_proposer_closure(self):
        self.review_task()
        failed = self.complete('standards', 'code-review', reviewer='reviewer-a', verdict='fail',
                               findings=[{'id': 'F1', 'severity': 'P1', 'summary': 'Defect'}])
        self.assertNotEqual(failed.returncode, 0)
        self.commit('fix1.txt', 'fix one\n')
        fix1 = self.git('rev-parse', 'HEAD')
        accepted, _ = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertEqual(self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[]).returncode, 0)
        self.assertEqual(self.complete('spec-review', 'code-review', reviewer='reviewer-b', findings=[]).returncode, 0)
        self.assertEqual(self.complete('close').returncode, 0)
        retest1 = self.new_retest('reopen-retest1')
        closure1 = self.closure_doc('reopen-closure1.md')
        closed = self.cli('finding-close', self.record, '--finding-id', 'F1', '--fix-commit', fix1,
                          '--retest', retest1, '--reviewer-id', 'reviewer-c', '--evidence', closure1)
        self.assertEqual(closed.returncode, 0, closed.stderr)
        self.commit('regress.txt', 'regression\n')
        accepted, _ = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        reopened = self.complete('standards', 'code-review', reviewer='reviewer-b', verdict='fail',
                                 findings=[{'id': 'F1', 'severity': 'P1', 'summary': 'Regressed'}])
        self.assertNotEqual(reopened.returncode, 0)
        finding = self.state()['findings']['F1']
        self.assertEqual((finding['status'], finding['reopen_count']), ('open', 1))
        self.assertEqual(finding['reviewer_id'], 'reviewer-a')
        self.assertEqual(finding['reopened_by'], 'reviewer-b')
        self.assertEqual(finding['reviewer_ids'], ['reviewer-a', 'reviewer-b'])
        self.assertEqual(len(finding['closure_history']), 1)
        self.commit('fix2.txt', 'fix two\n')
        fix2 = self.git('rev-parse', 'HEAD')
        retest2 = self.new_retest('reopen-retest2')
        closure2 = self.closure_doc('reopen-closure2.md')
        for label, reviewer in (('reopener', 'reviewer-b'), ('original', 'reviewer-a')):
            with self.subTest(reviewer=label):
                refused = self.cli('finding-close', self.record, '--finding-id', 'F1',
                                   '--fix-commit', fix2, '--retest', retest2,
                                   '--reviewer-id', reviewer, '--evidence', closure2)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn('must differ from the reviewer', refused.stderr)
        accepted_close = self.cli('finding-close', self.record, '--finding-id', 'F1',
                                  '--fix-commit', fix2, '--retest', retest2,
                                  '--reviewer-id', 'reviewer-c', '--evidence', closure2)
        self.assertEqual(accepted_close.returncode, 0, accepted_close.stderr)
        self.assertEqual(self.state()['findings']['F1']['closure']['reviewer_id'], 'reviewer-c')

    # F8/STD-3: P2 confirmation must be nested with reviewer_id and non-empty evidence.
    def test_p2_confirmation_requires_nested_reviewer_id_and_evidence(self):
        base = {'id': 'F5', 'severity': 'P2', 'summary': 'Cleanup', 'owner': 'owner-1',
                'disposition': 'follow-up ticket'}
        cases = (
            ('top-level-evidence', dict(base, evidence='closure.md',
                                        non_blocking_confirmation={'reviewer_id': 'reviewer-c'})),
            ('empty-evidence', dict(base, non_blocking_confirmation={
                'reviewer_id': 'reviewer-c', 'evidence': '   '})),
            ('legacy-top-level', dict(base, independent_reviewer_id='reviewer-c',
                                      confirmation_evidence='closure.md')),
            ('same-reporter', dict(base, non_blocking_confirmation={
                'reviewer_id': 'reviewer-a', 'evidence': 'closure.md'})),
        )
        for label, finding in cases:
            with self.subTest(case=label):
                self.record = self.root / ('task-p2-' + label + '.json')
                self.review_task(max_attempts=5)
                refused = self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[finding])
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn('blocking findings still open', refused.stderr)

    # F8: workflow and acceptance must share the same v2 schema predicate.
    def test_v2_schema_predicate_is_shared_by_workflow_and_acceptance(self):
        self.review_task()
        data = self.state()
        data['schema'] = 1
        self.record.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
        accepted, _ = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertIn('head', self.state()['acceptance'])

    def test_dispatch_host_lock_held_until_row_persisted_and_released_on_failure(self):
        record_a = self.root / 'race-a.json'
        record_b = self.root / 'race-b.json'
        self.record = record_a
        self.assertEqual(self.plan(version=2, max_attempts=5).returncode, 0)
        self.record = record_b
        self.assertEqual(self.plan(version=2, max_attempts=5).returncode, 0)
        runner = self.root / 'race-runner.py'
        runner.write_text(
            "import sys, time\nfrom pathlib import Path\nfrom types import SimpleNamespace\n"
            "sys.path.insert(0, sys.argv[1])\nimport workflow\n"
            "record = Path(sys.argv[2]); marker = Path(sys.argv[3]); release = Path(sys.argv[4])\n"
            "orig = workflow.save\n"
            "def delayed(path, task):\n"
            "    if Path(path).resolve() == record.resolve() and task.get('dispatches'):\n"
            "        marker.write_text('saving')\n"
            "        while not release.exists():\n"
            "            time.sleep(0.02)\n"
            "    return orig(path, task)\n"
            "workflow.save = delayed\n"
            "workflow.record_dispatch(SimpleNamespace(record=str(record), dispatch_id='', role='implement',\n"
            "    main_session='main-a', child_session='child-a', host='race-host', parent='', ticket='ticket-a',\n"
            "    experiment_group='pilot', started_at='2026-12-15T10:00:00Z', ended_at=''))\n")
        marker = self.root / 'race-marker'
        release = self.root / 'race-release'
        delayed = subprocess.Popen([sys.executable, str(runner), str(self.script.parent), str(record_a),
                                    str(marker), str(release)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True)
        try:
            deadline = time.time() + 10
            while not marker.exists() and time.time() < deadline:
                time.sleep(0.02)
            self.assertTrue(marker.exists())
            contender = subprocess.Popen(
                [sys.executable, str(self.script), 'dispatch', str(record_b), '--role', 'implement',
                 '--main-session', 'main-b', '--child-session', 'child-b', '--host', 'race-host',
                 '--ticket', 'ticket-b'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            deadline = time.time() + 0.6
            while time.time() < deadline and contender.poll() is None:
                time.sleep(0.02)
            release.write_text('go')
            out_a, err_a = delayed.communicate(timeout=20)
            out_b, err_b = contender.communicate(timeout=20)
        finally:
            release.write_text('go')
            if delayed.poll() is None:
                delayed.kill()
            if 'contender' in locals() and contender.poll() is None:
                contender.kill()
        self.assertEqual(delayed.returncode, 0, err_a)
        self.assertNotEqual(contender.returncode, 0)
        self.assertIn('one active coding worker', err_b)
        self.assertEqual(len(json.loads(record_a.read_text())['dispatches']), 1)
        self.assertEqual(json.loads(record_b.read_text())['dispatches'], [])
        # Failure while persisting the row must release the host lock for the next dispatch.
        failing_runner = self.root / 'fail-runner.py'
        failing_runner.write_text(
            "import sys\nfrom pathlib import Path\nfrom types import SimpleNamespace\n"
            "sys.path.insert(0, sys.argv[1])\nimport workflow\n"
            "record = Path(sys.argv[2])\n"
            "orig = workflow.save\n"
            "def failing(path, task):\n"
            "    if Path(path).resolve() == record.resolve() and task.get('dispatches'):\n"
            "        raise RuntimeError('injected record save failure')\n"
            "    return orig(path, task)\n"
            "workflow.save = failing\n"
            "workflow.record_dispatch(SimpleNamespace(record=str(record), dispatch_id='', role='implement',\n"
            "    main_session='main-c', child_session='child-c', host='fail-host', parent='', ticket='ticket-c',\n"
            "    experiment_group='pilot', started_at='2026-12-15T10:00:00Z', ended_at=''))\n")
        before = record_b.read_text()
        failed = subprocess.run([sys.executable, str(failing_runner), str(self.script.parent), str(record_b)],
                                capture_output=True, text=True, timeout=20)
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(record_b.read_text(), before)
        retry = self.cli('dispatch', record_b, '--role', 'implement', '--main-session', 'main-d',
                         '--child-session', 'child-d', '--host', 'fail-host', '--ticket', 'ticket-d')
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(len(json.loads(record_b.read_text())['dispatches']), 1)
        # A stale lock file left by a crash before row persistence is ignored and replaced.
        record_c = self.root / 'race-c.json'
        self.record = record_c
        self.assertEqual(self.plan(version=2, max_attempts=5).returncode, 0)
        lock_name = 'dispatch-' + hashlib.sha256(
            json.dumps({'host': 'crash-host'}, sort_keys=True).encode()).hexdigest()[:24] + '.json'
        lock_file = self.root / 'state' / 'locks' / lock_name
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        lock_file.write_text(json.dumps({'host': 'crash-host', 'record': str(record_b.resolve()),
                                         'dispatch_id': 'dispatch-99', 'ticket': 'ticket-c',
                                         'parent': '', 'role': 'implement', 'started_at': '2026-12-15T10:00:00Z'}))
        crash_retry = self.cli('dispatch', record_c, '--role', 'implement', '--main-session', 'main-e',
                               '--child-session', 'child-e', '--host', 'crash-host', '--ticket', 'ticket-e')
        self.assertEqual(crash_retry.returncode, 0, crash_retry.stderr)
        self.assertEqual(len(json.loads(record_c.read_text())['dispatches']), 1)

    def test_closeout_requires_complete_remote_mapping_and_consistent_ci_parent_and_base(self):
        planned = self.plan(version=2, max_attempts=12)
        self.assertEqual(planned.returncode, 0, planned.stderr)
        self.assertEqual(self.complete('preflight').returncode, 0)
        self.accept()
        self.commit('delivery-1.txt', 'first delivery change\n')
        self.commit('delivery-2.txt', 'second delivery change\n')
        head = self.git('rev-parse', 'HEAD')
        accepted, _ = self.accept()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        base = self.state()['base']
        self.assertNotEqual(base, head)
        self.assertNotEqual(self.git('rev-parse', 'HEAD^'), base)
        self.pass_all_reviews()
        for label, args, words in (
            ('no-remote', [], ('PR', 'ci_sha')),
            ('missing-pr', ['--ci-sha', head], ('PR',)),
            ('missing-ci', ['--pr', '11'], ('ci_sha',)),
            ('non-parent-ci-parent', ['--pr', '11', '--base', base, '--ci-sha', head,
                                      '--ci-parent', base], ('ci_parent',)),
        ):
            with self.subTest(case=label):
                refused = self.cli('finish', self.record, *args)
                self.assertNotEqual(refused.returncode, 0)
                for word in words:
                    self.assertIn(word, refused.stderr)
        self.assertNotIn('closeout', self.state())
        tree = self.git('rev-parse', 'HEAD^{tree}')
        other = self.git('commit-tree', tree, '-p', base, '-m', 'other branch head')
        merge_bad = self.git('commit-tree', tree, '-p', head, '-p', other, '-m', 'ci merge result')
        bad_base = self.cli('finish', self.record, '--pr', '11', '--base', base,
                            '--ci-sha', merge_bad, '--ci-parent', head)
        self.assertNotEqual(bad_base.returncode, 0)
        self.assertIn('base', bad_base.stderr)
        finish = self.cli('finish', self.record, '--pr', '11', '--base', base, '--ci-sha', head)
        self.assertEqual(finish.returncode, 0, finish.stderr)
        closeout = self.state()['closeout']
        self.assertEqual((closeout['pr'], closeout['base'], closeout['ci_sha'], closeout['ci_parent']),
                         ('11', base, head, ''))
        self.assertEqual(self.cli('merge-gate', self.record).returncode, 0)
        merge_ok = self.git('commit-tree', tree, '-p', head, '-p', base, '-m', 'ci merge result ok')
        mapped = self.cli('finish', self.record, '--pr', '11', '--base', base,
                          '--ci-sha', merge_ok, '--ci-parent', head)
        self.assertEqual(mapped.returncode, 0, mapped.stderr)
        self.assertEqual((self.state()['closeout']['ci_sha'], self.state()['closeout']['ci_parent']),
                         (merge_ok, head))
        reset = self.cli('finish', self.record, '--pr', '11', '--base', base, '--ci-sha', head)
        self.assertEqual(reset.returncode, 0, reset.stderr)
        self.assertEqual((self.state()['closeout']['ci_sha'], self.state()['closeout']['ci_parent']),
                         (head, ''))
        self.assertEqual(self.cli('merge-gate', self.record).returncode, 0)

    def test_local_only_closeout_is_explicit_and_cannot_pass_merge_gate(self):
        self.review_task()
        self.pass_all_reviews()
        combined = self.cli('finish', self.record, '--local-only', '--pr', '11')
        self.assertNotEqual(combined.returncode, 0)
        local = self.cli('finish', self.record, '--local-only')
        self.assertEqual(local.returncode, 0, local.stderr)
        closeout = self.state()['closeout']
        self.assertTrue(closeout['local_only'])
        self.assertEqual((closeout['pr'], closeout['ci_sha']), ('', ''))
        gate = self.cli('merge-gate', self.record)
        self.assertNotEqual(gate.returncode, 0)
        self.assertIn('local-only', gate.stderr)

    def test_plan_revision_finish_preserves_prior_remote_mapping(self):
        self.review_task()
        head = self.git('rev-parse', 'HEAD')
        base = self.state()['base']
        self.pass_all_reviews()
        first = self.cli('finish', self.record, '--pr', '11', '--base', base, '--ci-sha', head)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual((self.state()['closeout']['pr'], self.state()['closeout']['ci_sha']), ('11', head))
        facts = json.loads(self.facts.read_text())
        facts['goal'] = 'Exercise the v2 merge gate, revised'
        revised_facts = self.root / 'facts-revised.json'
        revised_facts.write_text(json.dumps(facts))
        self.facts = revised_facts
        revised = self.cli('plan', '--facts', self.facts, '--record', self.record,
                           '--reason', 'Goal clarified after review')
        self.assertEqual(revised.returncode, 0, revised.stderr)
        state = self.state()
        self.assertEqual(len(state.get('closeout_history', [])), 1)
        self.assertNotIn('closeout', state)
        self.assertEqual(self.complete('preflight').returncode, 0)
        again = self.cli('finish', self.record)
        self.assertEqual(again.returncode, 0, again.stderr)
        closeout = self.state()['closeout']
        self.assertEqual((closeout['pr'], closeout['base'], closeout['ci_sha']), ('11', base, head))
        self.assertEqual(self.cli('merge-gate', self.record).returncode, 0)

    def test_reviewer_id_whitespace_variants_cannot_bypass_identity_checks(self):
        self.review_task(max_attempts=5)
        failed = self.complete('standards', 'code-review', reviewer=' reviewer-a ', verdict='fail',
                               findings=[{'id': 'F1', 'severity': 'P1', 'summary': 'Defect'}])
        self.assertNotEqual(failed.returncode, 0)
        finding = self.state()['findings']['F1']
        self.assertEqual(finding['reviewer_id'], 'reviewer-a')
        self.assertEqual(finding['reviewer_ids'], ['reviewer-a'])
        self.commit('fix.txt', 'fixed\n')
        fix_head = self.git('rev-parse', 'HEAD')
        self.accept()
        self.assertEqual(self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[]).returncode, 0)
        self.assertEqual(self.complete('spec-review', 'code-review', reviewer='reviewer-b', findings=[]).returncode, 0)
        self.assertEqual(self.complete('close').returncode, 0)
        retest = self.new_retest('padded-retest')
        closure = self.closure_doc('padded-closure.md')
        for closer in ('reviewer-a', ' reviewer-a '):
            refused = self.cli('finding-close', self.record, '--finding-id', 'F1', '--fix-commit', fix_head,
                               '--retest', retest, '--reviewer-id', closer, '--evidence', closure)
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn('must differ from the reviewer', refused.stderr)
        # P2 confirmation with a canonical id cannot confirm a padded reporter's own finding.
        self.record = self.root / 'task-padded-p2.json'
        self.review_task(max_attempts=5)
        confirmed = {'id': 'F2', 'severity': 'P2', 'summary': 'Cleanup', 'owner': 'owner-1',
                     'disposition': 'follow-up',
                     'non_blocking_confirmation': {'reviewer_id': 'reviewer-a', 'evidence': 'closure.md'}}
        refused = self.complete('standards', 'code-review', reviewer=' reviewer-a ', findings=[confirmed])
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('blocking findings still open', refused.stderr)
        # Padded ids on the two axes still identify the same reviewer.
        self.record = self.root / 'task-padded-axes.json'
        self.review_task(max_attempts=5)
        self.assertEqual(self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[]).returncode, 0)
        cross_axis = self.complete('spec-review', 'code-review', reviewer=' reviewer-a ', findings=[])
        self.assertNotEqual(cross_axis.returncode, 0)
        self.assertIn('separate reviewers', cross_axis.stderr)
        # Padded ids are normalized on write for legitimate use.
        self.record = self.root / 'task-padded-normalized.json'
        self.review_task(max_attempts=5)
        normalized = self.complete('standards', 'code-review', reviewer=' reviewer-a ', findings=[])
        self.assertEqual(normalized.returncode, 0, normalized.stderr)
        stage = self.stage_state('standards')
        self.assertEqual(stage['last_review']['reviewer_id'], 'reviewer-a')
        self.assertEqual(stage['round_keys'][-1]['reviewer_id'], 'reviewer-a')

    def test_p2_sensitive_categories_are_normalized_and_unknown_rejected(self):
        base = {'id': 'F5', 'severity': 'P2', 'summary': 'Sensitive', 'owner': 'owner-1',
                'disposition': 'follow-up ticket',
                'non_blocking_confirmation': {'reviewer_id': 'reviewer-c', 'evidence': 'closure.md'}}
        blocking_cases = (
            ('data_risk', dict(base, category='data_risk')),
            ('data-risk', dict(base, category='data-risk')),
            ('violating-acceptance', dict(base, category='violating-acceptance')),
            ('acceptance_violation', dict(base, category='acceptance_violation')),
            ('data_risk_flag', dict(base, data_risk=True)),
            ('violates_flag', dict(base, violates_acceptance=True)),
        )
        for label, finding in blocking_cases:
            with self.subTest(case=label):
                self.record = self.root / ('task-category-' + label + '.json')
                self.review_task(max_attempts=5)
                refused = self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[finding])
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn('blocking findings still open', refused.stderr)
        self.record = self.root / 'task-category-unknown.json'
        self.review_task(max_attempts=5)
        unknown = self.complete('standards', 'code-review', reviewer='reviewer-a',
                                findings=[dict(base, category='mystery-risk')])
        self.assertNotEqual(unknown.returncode, 0)
        self.assertIn('unknown category', unknown.stderr)
        self.record = self.root / 'task-category-style.json'
        self.review_task(max_attempts=5)
        accepted = self.complete('standards', 'code-review', reviewer='reviewer-a',
                                 findings=[dict(base, category='style')])
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        outcome = self.state()['stages'][1]['review_rounds'][-1]['outcome']
        self.assertEqual((outcome['blocking'], outcome['conditional']), (0, 1))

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

    # Plan A: wrapper/eval/stdin/expansion bypass samples are rejected directly by the step
    # schema or argv[0] whitelist; trusted argv steps run via direct exec; forged results fail.
    # Closing a dispatch interval releases the host lock so another dispatch can start.
    def test_dispatch_close_releases_lock_and_allows_next_dispatch(self):
        self.review_task()
        started = self.cli('dispatch', self.record, '--role', 'implement', '--main-session', 'm-close',
                           '--child-session', 'c-close', '--host', 'close-host',
                           '--started-at', '2026-12-15T10:00:00Z')
        self.assertEqual(started.returncode, 0, started.stderr)
        dispatch_id = started.stdout.strip()
        closed = self.cli('dispatch', self.record, '--dispatch-id', dispatch_id,
                          '--ended-at', '2026-12-15T12:00:00Z')
        self.assertEqual(closed.returncode, 0, closed.stderr)
        lock_name = 'dispatch-' + hashlib.sha256(
            json.dumps({'host': 'close-host'}, sort_keys=True).encode()).hexdigest()[:24] + '.json'
        self.assertFalse((self.root / 'state' / 'locks' / lock_name).exists())
        next_dispatch = self.cli('dispatch', self.record, '--role', 'implement', '--main-session', 'm-next',
                                 '--child-session', 'c-next', '--host', 'close-host',
                                 '--started-at', '2026-12-15T12:00:00Z')
        self.assertEqual(next_dispatch.returncode, 0, next_dispatch.stderr)

    # SPEC-2/SPEC-5: future ended_at cannot bypass the host mutex; overlap is order-independent;
    # closing requires --ended-at and future ends are refused.
    def test_dispatch_rejects_future_ended_at_and_closing_without_ended_at(self):
        from datetime import datetime, timedelta, timezone
        self.review_task()
        future = '2099-01-01T00:00:00Z'
        rejected = self.cli('dispatch', self.record, '--role', 'implement', '--main-session', 'm-f',
                            '--child-session', 'c-f', '--host', 'future-host',
                            '--started-at', '2026-12-15T10:00:00Z', '--ended-at', future)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn('ended_at', rejected.stderr.lower())
        self.assertEqual(self.state()['dispatches'], [])
        started = self.cli('dispatch', self.record, '--role', 'implement', '--main-session', 'm-1',
                           '--child-session', 'c-1', '--host', 'open-host',
                           '--started-at', '2026-12-15T10:00:00Z')
        self.assertEqual(started.returncode, 0, started.stderr)
        dispatch_id = started.stdout.strip()
        before = self.record.read_bytes()
        missing_end = self.cli('dispatch', self.record, '--dispatch-id', dispatch_id)
        self.assertNotEqual(missing_end.returncode, 0)
        self.assertIn('ended-at', missing_end.stderr)
        self.assertEqual(self.record.read_bytes(), before)
        self.assertIsNone(self.state()['dispatches'][0]['ended_at'])
        second = self.cli('dispatch', self.record, '--role', 'fix', '--main-session', 'm-2',
                          '--child-session', 'c-2', '--host', 'open-host')
        self.assertNotEqual(second.returncode, 0)
        self.assertIn('one active coding worker', second.stderr)
        future_close = self.cli('dispatch', self.record, '--dispatch-id', dispatch_id, '--ended-at', future)
        self.assertNotEqual(future_close.returncode, 0)
        self.assertIn('ended_at', future_close.stderr.lower())
        self.assertEqual(self.record.read_bytes(), before)
        self.assertIsNone(self.state()['dispatches'][0]['ended_at'])
        closed = self.cli('dispatch', self.record, '--dispatch-id', dispatch_id,
                          '--ended-at', '2026-12-15T12:00:00Z')
        self.assertEqual(closed.returncode, 0, closed.stderr)
        # Historical overlapping coding intervals conflict regardless of insertion order.
        now = datetime.now(timezone.utc)
        def iso(delta):
            return (now + delta).strftime('%Y-%m-%dT%H:%M:%SZ')
        for host, first_args, second_args in (
            ('overlap-a', ['--started-at', iso(timedelta(hours=-5)), '--ended-at', iso(timedelta(hours=-4))],
             ['--started-at', iso(timedelta(hours=-4.5)), '--ended-at', iso(timedelta(hours=-3.5))]),
            ('overlap-b', ['--started-at', iso(timedelta(hours=-4.5)), '--ended-at', iso(timedelta(hours=-3.5))],
             ['--started-at', iso(timedelta(hours=-5)), '--ended-at', iso(timedelta(hours=-4))]),
        ):
            with self.subTest(host=host):
                self.record = self.root / ('task-' + host + '.json')
                self.review_task()
                first = self.cli('dispatch', self.record, '--role', 'implement', '--main-session', 'm-a',
                                 '--child-session', 'c-a', '--host', host, *first_args)
                self.assertEqual(first.returncode, 0, first.stderr)
                overlap = self.cli('dispatch', self.record, '--role', 'implement', '--main-session', 'm-b',
                                   '--child-session', 'c-b', '--host', host, *second_args)
                self.assertNotEqual(overlap.returncode, 0)
                self.assertIn('overlap', overlap.stderr.lower())
        # Non-overlapping sequential intervals and overlapping non-coding roles stay allowed.
        self.record = self.root / 'task-overlap-ok.json'
        self.review_task()
        first = self.cli('dispatch', self.record, '--role', 'implement', '--main-session', 'm-a',
                         '--child-session', 'c-a', '--host', 'seq-host',
                         '--started-at', iso(timedelta(hours=-6)), '--ended-at', iso(timedelta(hours=-5)))
        self.assertEqual(first.returncode, 0, first.stderr)
        second = self.cli('dispatch', self.record, '--role', 'implement', '--main-session', 'm-b',
                          '--child-session', 'c-b', '--host', 'seq-host',
                          '--started-at', iso(timedelta(hours=-5)), '--ended-at', iso(timedelta(hours=-4)))
        self.assertEqual(second.returncode, 0, second.stderr)
        review = self.cli('dispatch', self.record, '--role', 'review', '--main-session', 'm-r',
                          '--child-session', 'c-r', '--host', 'seq-host',
                          '--started-at', iso(timedelta(hours=-5.5)), '--ended-at', iso(timedelta(hours=-4.5)))
        self.assertEqual(review.returncode, 0, review.stderr)

    # SPEC-3: P2 independent confirmation cannot come from any accumulated prior reporter/reopener.
    def test_p2_confirmation_excludes_all_accumulated_reporters_and_reopeners(self):
        self.review_task(max_attempts=12)
        first = self.complete('standards', 'code-review', reviewer='reviewer-a',
                              findings=[{'id': 'F2', 'severity': 'P3', 'summary': 'Initial advice'}])
        self.assertEqual(first.returncode, 0, first.stderr)
        confirmed = {'id': 'F2', 'severity': 'P2', 'summary': 'Now non-blocking cleanup',
                     'owner': 'owner-1', 'disposition': 'follow-up ticket',
                     'non_blocking_confirmation': {'reviewer_id': 'reviewer-a', 'evidence': 'closure.md'}}
        prior_reporter = self.complete('standards', 'code-review', reviewer='reviewer-b', findings=[confirmed])
        self.assertNotEqual(prior_reporter.returncode, 0)
        self.assertIn('blocking findings still open', prior_reporter.stderr)
        self.assertTrue(self.state()['findings']['F2']['blocking'])
        # Reopener identity is also excluded from confirming a later P2.
        self.record = self.root / 'task-p2-reopener.json'
        self.review_task(max_attempts=12)
        failed = self.complete('standards', 'code-review', reviewer='reviewer-a', verdict='fail',
                               findings=[{'id': 'F1', 'severity': 'P1', 'summary': 'Defect'}])
        self.assertNotEqual(failed.returncode, 0)
        self.commit('reopen-fix.txt', 'fixed\n')
        fix_head = self.git('rev-parse', 'HEAD')
        self.accept()
        self.assertEqual(self.complete('standards', 'code-review', reviewer='reviewer-a', findings=[]).returncode, 0)
        self.assertEqual(self.complete('spec-review', 'code-review', reviewer='reviewer-b', findings=[]).returncode, 0)
        self.assertEqual(self.complete('close').returncode, 0)
        retest = self.new_retest('p2-reopen-retest')
        closure = self.closure_doc('p2-reopen-closure.md')
        closed = self.cli('finding-close', self.record, '--finding-id', 'F1', '--fix-commit', fix_head,
                          '--retest', retest, '--reviewer-id', 'reviewer-d', '--evidence', closure)
        self.assertEqual(closed.returncode, 0, closed.stderr)
        self.commit('regress.txt', 'regression\n')
        self.accept()
        reopened = self.complete('standards', 'code-review', reviewer='reviewer-b', verdict='fail',
                                 findings=[{'id': 'F1', 'severity': 'P1', 'summary': 'Regressed'}])
        self.assertNotEqual(reopened.returncode, 0)
        self.assertEqual(self.state()['findings']['F1']['reopened_by'], 'reviewer-b')
        candidate = {'id': 'F1', 'severity': 'P2', 'summary': 'Downgraded after reopen',
                     'owner': 'owner-1', 'disposition': 'follow-up ticket',
                     'non_blocking_confirmation': {'reviewer_id': 'reviewer-b', 'evidence': 'closure.md'}}
        by_reopener = self.complete('standards', 'code-review', reviewer='reviewer-c', findings=[candidate])
        self.assertNotEqual(by_reopener.returncode, 0)
        self.assertIn('blocking findings still open', by_reopener.stderr)
        fresh = self.complete('standards', 'code-review', reviewer='reviewer-e',
                              findings=[dict(candidate, non_blocking_confirmation={
                                  'reviewer_id': 'reviewer-d', 'evidence': 'closure.md'})])
        self.assertEqual(fresh.returncode, 0, fresh.stderr)

    # SPEC-6: a later report's classification replaces stale severity/kind in accumulated findings.
    def test_accumulated_finding_updates_latest_severity_and_kind_on_reclassification(self):
        self.review_task(max_attempts=12)
        first = self.complete('standards', 'code-review', reviewer='reviewer-a',
                              findings=[{'id': 'F2', 'severity': 'P3', 'summary': 'Style suggestion'}])
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual((self.state()['findings']['F2']['severity'],
                          self.state()['findings']['F2']['kind']), ('P3', 'suggestion'))
        confirmed = {'id': 'F2', 'severity': 'P2', 'summary': 'Non-blocking cleanup', 'owner': 'owner-1',
                     'disposition': 'follow-up ticket',
                     'non_blocking_confirmation': {'reviewer_id': 'reviewer-c', 'evidence': 'closure.md'}}
        second = self.complete('standards', 'code-review', reviewer='reviewer-b', findings=[confirmed])
        self.assertEqual(second.returncode, 0, second.stderr)
        finding = self.state()['findings']['F2']
        self.assertEqual((finding['severity'], finding['kind'], finding['blocking']),
                         ('P2', 'conditional', False))
        self.assertEqual(len(finding['reports']), 2)
        self.assertEqual([report['severity'] for report in finding['reports']], ['P3', 'P2'])
        self.assertEqual(self.complete('spec-review', 'code-review', reviewer='reviewer-d', findings=[]).returncode, 0)
        self.assertEqual(self.complete('close').returncode, 0)
        finish = self.finish_ok()
        self.assertEqual(finish.returncode, 0, finish.stderr)
        closeout_finding = self.state()['closeout']['findings']['F2']
        self.assertEqual((closeout_finding['severity'], closeout_finding['kind']), ('P2', 'conditional'))

    # SPEC-7: closeout records project documentation digest and merge-gate revokes when it changes.
    def test_project_documentation_digest_recorded_and_rechecked_by_merge_gate(self):
        (self.repo / '.gitignore').write_text('notes.md\n')
        (self.repo / 'AGENTS.md').write_text('# Project contract\n\nEntry instructions.\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'project docs fixture')
        self.review_task()
        self.pass_all_reviews()
        finish = self.finish_ok()
        self.assertEqual(finish.returncode, 0, finish.stderr)
        closeout = self.state()['closeout']
        self.assertIn('project_docs', closeout)
        self.assertIn('AGENTS.md', [entry['path'] for entry in closeout['project_docs']['files']])
        self.assertTrue(closeout['project_docs']['digest'])
        self.assertEqual(self.cli('merge-gate', self.record).returncode, 0)
        original = self.record.read_text()
        tampered = json.loads(original)
        tampered['closeout']['project_docs']['digest'] = '0' * 64
        self.record.write_text(json.dumps(tampered, ensure_ascii=False, indent=2) + '\n')
        digest_refused = self.cli('merge-gate', self.record)
        self.assertNotEqual(digest_refused.returncode, 0)
        self.assertIn('project documentation', digest_refused.stderr)
        self.record.write_text(original)
        # An ignored documentation edit leaves the Git tree intact but changes the doc fingerprint.
        (self.repo / 'notes.md').write_text('new project note\n')
        changed = self.cli('merge-gate', self.record)
        self.assertNotEqual(changed.returncode, 0)
        self.assertIn('project documentation', changed.stderr)

    def test_finding_id_whitespace_and_case_variants_cannot_bypass_reporter_exclusion(self):
        self.review_task(max_attempts=12)
        first = self.complete('standards', 'code-review', reviewer='reviewer-a',
                              findings=[{'id': 'F2', 'severity': 'P3', 'summary': 'Initial advice'}])
        self.assertEqual(first.returncode, 0, first.stderr)
        for label, variant in (('padded', ' F2 '), ('tab', '\tF2'), ('case', 'f2')):
            with self.subTest(variant=label):
                finding = {'id': variant, 'severity': 'P2', 'summary': 'Now non-blocking',
                           'owner': 'owner-1', 'disposition': 'follow-up ticket',
                           'non_blocking_confirmation': {'reviewer_id': 'reviewer-a',
                                                         'evidence': 'closure.md'}}
                refused = self.complete('standards', 'code-review', reviewer='reviewer-b',
                                        findings=[finding])
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn('Finding id', refused.stderr)
        entry = self.state()['findings']['F2']
        self.assertEqual((entry['severity'], entry['kind'], entry['blocking']), ('P3', 'suggestion', False))
        self.assertEqual(entry['reviewer_ids'], ['reviewer-a'])
        self.record = self.root / 'task-case-duplicate.json'
        self.review_task(max_attempts=12)
        duplicate = self.complete('standards', 'code-review', reviewer='reviewer-a',
                                  findings=[{'id': 'F3', 'severity': 'P3', 'summary': 'First'}])
        self.assertEqual(duplicate.returncode, 0, duplicate.stderr)
        same_report = self.complete('standards', 'code-review', reviewer='reviewer-b',
                                    findings=[{'id': 'F4', 'severity': 'P3', 'summary': 'One'},
                                              {'id': 'f4', 'severity': 'P3', 'summary': 'Two'}])
        self.assertNotEqual(same_report.returncode, 0)
        self.assertIn('case', same_report.stderr.lower())

    def test_blocking_finding_reclassification_updates_latest_severity_kind_and_keeps_blocking(self):
        self.review_task(max_attempts=12)
        failed = self.complete('standards', 'code-review', reviewer='reviewer-a', verdict='fail',
                               findings=[{'id': 'F1', 'severity': 'P1', 'summary': 'Defect'}])
        self.assertNotEqual(failed.returncode, 0)
        entry = self.state()['findings']['F1']
        self.assertEqual((entry['severity'], entry['kind'], entry['blocking']), ('P1', 'blocking', True))
        self.commit('downgrade-fix.txt', 'fixed\n')
        self.accept()
        passed = self.complete('standards', 'code-review', reviewer='reviewer-b',
                               findings=[{'id': 'F1', 'severity': 'P3', 'summary': 'Downgraded advice'}])
        self.assertEqual(passed.returncode, 0, passed.stderr)
        entry = self.state()['findings']['F1']
        self.assertEqual((entry['severity'], entry['kind'], entry['blocking']), ('P3', 'suggestion', True))
        self.assertEqual([report['severity'] for report in entry['reports']], ['P1', 'P3'])
        self.assertEqual([report['kind'] for report in entry['reports']], ['blocking', 'suggestion'])

    def test_cross_record_coding_dispatch_intervals_reject_overlaps_in_both_orders(self):
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)

        def iso(delta):
            return (now + delta).strftime('%Y-%m-%dT%H:%M:%SZ')

        self.review_task()
        record_a = self.record
        record_b = self.root / 'task-cross-b.json'
        self.record = record_b
        self.assertEqual(self.plan(version=2, max_attempts=12).returncode, 0)
        host_a = 'cross-active-first'
        active = self.cli('dispatch', record_a, '--role', 'implement', '--main-session', 'm-a',
                          '--child-session', 'c-a', '--host', host_a,
                          '--started-at', iso(timedelta(hours=-1)))
        self.assertEqual(active.returncode, 0, active.stderr)
        closed = self.cli('dispatch', record_b, '--role', 'implement', '--main-session', 'm-b',
                          '--child-session', 'c-b', '--host', host_a,
                          '--started-at', iso(timedelta(hours=-2)),
                          '--ended-at', iso(timedelta(hours=-0.5)))
        self.assertNotEqual(closed.returncode, 0)
        self.assertIn('overlap', closed.stderr.lower())
        self.assertEqual(json.loads(record_b.read_text())['dispatches'], [])

        host_b = 'cross-closed-first'
        record_c = self.root / 'task-cross-c.json'
        closed_first = self.cli('dispatch', record_b, '--role', 'implement', '--main-session', 'm-b2',
                                '--child-session', 'c-b2', '--host', host_b,
                                '--started-at', iso(timedelta(hours=-2)),
                                '--ended-at', iso(timedelta(hours=-0.5)))
        self.assertEqual(closed_first.returncode, 0, closed_first.stderr)
        self.record = record_c
        self.assertEqual(self.plan(version=2, max_attempts=12).returncode, 0)
        active_later = self.cli('dispatch', record_c, '--role', 'implement', '--main-session', 'm-c',
                                '--child-session', 'c-c', '--host', host_b,
                                '--started-at', iso(timedelta(hours=-1)))
        self.assertNotEqual(active_later.returncode, 0)
        self.assertIn('overlap', active_later.stderr.lower())
        self.assertEqual(json.loads(record_c.read_text())['dispatches'], [])

        host_c = 'cross-sequential'
        first = self.cli('dispatch', record_b, '--role', 'implement', '--main-session', 'm-s1',
                         '--child-session', 'c-s1', '--host', host_c,
                         '--started-at', iso(timedelta(hours=-6)),
                         '--ended-at', iso(timedelta(hours=-5)))
        self.assertEqual(first.returncode, 0, first.stderr)
        second = self.cli('dispatch', record_c, '--role', 'implement', '--main-session', 'm-s2',
                          '--child-session', 'c-s2', '--host', host_c,
                          '--started-at', iso(timedelta(hours=-5)),
                          '--ended-at', iso(timedelta(hours=-4)))
        self.assertEqual(second.returncode, 0, second.stderr)
        review = self.cli('dispatch', record_c, '--role', 'review', '--main-session', 'm-r',
                          '--child-session', 'c-r', '--host', host_c,
                          '--started-at', iso(timedelta(hours=-5.5)),
                          '--ended-at', iso(timedelta(hours=-4.5)))
        self.assertEqual(review.returncode, 0, review.stderr)
        before = record_c.read_bytes()
        future = self.cli('dispatch', record_c, '--role', 'implement', '--main-session', 'm-f',
                          '--child-session', 'c-f', '--host', host_c,
                          '--started-at', iso(timedelta(hours=-1)),
                          '--ended-at', '2099-01-01T00:00:00Z')
        self.assertNotEqual(future.returncode, 0)
        self.assertIn('ended_at', future.stderr.lower())
        self.assertEqual(record_c.read_bytes(), before)

    def test_v1_reviewer_ids_keep_raw_byte_behavior(self):
        self.review_task(version=None, max_attempts=12)
        standards = self.complete('standards', 'code-review', reviewer=' reviewer-a ')
        self.assertEqual(standards.returncode, 0, standards.stderr)
        stage = self.stage_state('standards')
        self.assertEqual(stage['last_review']['reviewer_id'], ' reviewer-a ')
        self.assertEqual(json.loads(Path(stage['receipts'][0]).read_text())['reviewer_id'], ' reviewer-a ')
        spec = self.complete('spec-review', 'code-review', reviewer='reviewer-a')
        self.assertEqual(spec.returncode, 0, spec.stderr)
        self.assertEqual(self.stage_state('spec-review')['last_review']['reviewer_id'], 'reviewer-a')

    def test_review_input_and_receipt_identity_are_observable_through_cli(self):
        self.review_task()
        self.component_event('standards', 'code-review')
        loaded = self.cli('review-input', self.record, '--stage', 'standards')
        self.assertEqual(loaded.returncode, 0, loaded.stderr)
        reviewed = json.loads(loaded.stdout)
        self.assertEqual(set(reviewed),
                         {'task_id', 'stage_id', 'tree', 'head', 'acceptance',
                          'acceptance_revision', 'conditions'})
        tampered = self.root / 'tampered-review.json'
        tampered.write_text(json.dumps({
            'reviewed': {**reviewed, 'conditions': '0' * 64},
            'reviewer_id': 'reviewer-a', 'verdict': 'pass',
            'assessment': 'Synthetic tampered identity report.', 'findings': []}))
        result = self.complete('standards', 'code-review', reviewer='reviewer-a', review=tampered)
        self.assertIsNotNone(result)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('does not bind current review inputs', result.stderr)

    def test_merge_gate_rejects_unreviewed_or_changed_trusted_config(self):
        config = self.repo / 'trusted_executables.json'
        original = config.read_bytes()

        def fresh_finished_record(name):
            self.record = self.root / ('task-config-' + name + '.json')
            self.review_task()
            self.pass_all_reviews()
            self.assertEqual(self.finish_ok().returncode, 0)
            self.assertEqual(self.cli('merge-gate', self.record).returncode, 0)

        # Uncommitted modification of the reviewed config invalidates checks and merge-gate.
        fresh_finished_record('modified')
        config.write_text(json.dumps({'trusted_executables': [sys.executable, '/bin/true']}))
        modified = self.cli('merge-gate', self.record)
        self.assertNotEqual(modified.returncode, 0)
        self.assertIn('trusted_executables', modified.stderr)
        self.assertIn('differs from the committed HEAD blob', modified.stderr)
        self.git('checkout', '--', 'trusted_executables.json')

        # A committed symlink config on a clean tree is rejected even though git status is clean.
        fresh_finished_record('symlink')
        before_symlink = self.git('rev-parse', 'HEAD')
        config.unlink()
        outside = self.root / 'outside-trusted.json'
        outside.write_bytes(original)
        config.symlink_to(outside)
        self.git('add', 'trusted_executables.json')
        self.git('commit', '-qm', 'symlink config')
        self.assertEqual(self.git('status', '--porcelain'), '')
        linked = self.cli('merge-gate', self.record)
        self.assertNotEqual(linked.returncode, 0)
        self.assertIn('symbolic link', linked.stderr)
        self.git('reset', '--hard', before_symlink)

        # A new committed config on a clean tree no longer matches the recorded closeout binding.
        fresh_finished_record('committed')
        config.write_text(json.dumps({'trusted_executables': [sys.executable]}, indent=1))
        self.git('add', 'trusted_executables.json')
        self.git('commit', '-qm', 'changed config')
        self.assertEqual(self.git('status', '--porcelain'), '')
        changed = self.cli('merge-gate', self.record)
        self.assertNotEqual(changed.returncode, 0)
        self.assertIn('trusted config binding differs', changed.stderr)

    # pcfw #13 SPEC-1: finish binds the closure record to the committed trusted configuration. A
    # configuration that is not the committed one, in the working file or in the index only, leaves
    # the record open: no VERIFIED status and no closure record are persisted.
    def test_finish_refuses_unreviewed_trusted_config_and_binds_the_committed_one(self):
        name = 'trusted_executables.json'
        config = self.repo / name
        self.record = self.root / 'task-finish-config.json'
        self.review_task()
        self.pass_all_reviews()
        committed_blob = self.git('rev-parse', 'HEAD:' + name)

        def head_blob():
            return subprocess.check_output(['git', '-C', str(self.repo), 'show', 'HEAD:' + name])

        def restore():
            self.git('reset', '-q', 'HEAD', '--', name)
            config.write_bytes(head_blob())
            self.assertEqual(self.git('status', '--porcelain'), '')

        def refused(label, *terms):
            result = self.finish_ok()
            self.assertNotEqual(result.returncode, 0, label + ' :: ' + result.stdout)
            for term in terms:
                self.assertIn(term, result.stderr, label)
            state = self.state()
            self.assertNotEqual(state.get('status'), 'VERIFIED', label)
            self.assertNotIn('closeout', state, label)

        unreviewed = json.dumps({'trusted_executables': [sys.executable, '/bin/true']}).encode()

        # An uncommitted modification of the working file is part of the code tree, so the delivered
        # tree guard refuses it before the binding is computed; the record stays open either way.
        config.write_bytes(unreviewed)
        refused('modified')
        restore()

        # Staged-only modification: the index names an unreviewed executable, the working file is
        # still the committed blob, so the delivered tree and git status of HEAD are unchanged.
        config.write_bytes(unreviewed)
        self.git('add', name)
        config.write_bytes(head_blob())
        self.assertEqual(self.git('diff', 'HEAD', '--', name), '')
        refused('staged-only-modified', 'staged change')
        restore()

        # Staged-only deletion, a staged mode change and an unresolved conflict are index-only too.
        self.git('rm', '-q', '--cached', name)
        refused('staged-only-deleted', 'staged for deletion')
        restore()
        self.git('update-index', '--chmod=+x', name)
        refused('staged-mode-change', 'staged change')
        restore()

        # The committed configuration is bound into the closure record from HEAD, and the record
        # then passes merge-gate.
        finished = self.finish_ok()
        self.assertEqual(finished.returncode, 0, finished.stderr)
        closeout = self.state()['closeout']
        self.assertEqual(closeout['repo_root'], str(self.repo.resolve()))
        self.assertEqual(closeout['trusted_config'],
                         {'path': name, 'blob': committed_blob,
                          'sha256': hashlib.sha256(head_blob()).hexdigest()})
        self.assertEqual(self.cli('merge-gate', self.record).returncode, 0)

if __name__ == '__main__':
    unittest.main()
