"""Contract tests through the installed public CLI, with synthetic repositories."""
import datetime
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
ROLLUP = SCRIPT.parent / 'cost_rollup.py'
COST_SESSION = 'sess_11111111-1111-4111-8111-000000000001'  # A main session id in the host's format.
# Cost files are read-only and not hash-bound, so every completion can share one reading.
COST = {'basis': 'synthetic fixture measurement',
        'last_request': {'tokens': 200, 'basis': 'synthetic last request'}}


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # Synthetic fixtures live under temp dirs; the production guard stays covered below.
        os.environ['PERSONAL_CODING_ALLOW_VOLATILE_RECORD'] = '1'
        self.addCleanup(os.environ.pop, 'PERSONAL_CODING_ALLOW_VOLATILE_RECORD', None)
        self.root = Path(self.temp.name)
        self.script = SCRIPT  # Tests with copied rule sets point this at the copy's CLI.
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

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args]).decode().strip()

    def cli(self, *args):
        return subprocess.run([sys.executable, str(self.script), *map(str, args)], cwd=self.repo,
                              capture_output=True, text=True)

    def plan(self, intent='implement', extra_sources=(), **features):
        facts = {'intent': {'value': intent, 'evidence': 'synthetic user request'}}
        facts.update({k: {'value': v, 'evidence': 'synthetic fixture contract'} for k, v in features.items()})
        path = self.root / 'facts.json'
        sources = {}
        names = ('tdd', 'code-review', 'grilling', 'research', 'diagnosing-bugs', 'modern-web-guidance',
                 'vercel-react-best-practices', 'ui-taste-loop', 'frontend-design', 'web-gui-tester')
        for name in names + tuple(extra_sources):
            source = self.root / (name + '.md')
            source.write_text('Synthetic ' + name + ' source.\n')
            sources[name] = str(source)
        path.write_text(json.dumps({'component_sources': sources, 'task_id': 'fixture-task', 'goal': 'Exercise public contract',
                                    'facts': facts, 'max_attempts': 3,
                                    'conditions': [{'id': 'local', 'source': str(self.contract),
                                                    'locator': 'line 1', 'requirement': 'Local fixture behavior must be checked.',
                                                    'target': 'local fixture'}]}))
        return self.cli('plan', '--facts', path, '--record', self.record)

    def state(self):
        return json.loads(self.record.read_text())

    def test_plan_unions_ui_react_obligations_and_finish_rejects_omission(self):
        result = self.plan(behavior_change=True, ui=True, react=True, interaction=True, nontrivial=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        stages = self.state()['stages']
        required = {c for s in stages for c in s['components']}
        self.assertTrue({'modern-web-guidance', 'vercel-react-best-practices', 'tdd', 'code-review', 'web-gui-tester'} <= required)
        result = self.cli('finish', self.record)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('preflight', result.stderr)
        result = self.cli('next', self.record, '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['id'], 'preflight')
        self.assertNotEqual(self.state()['status'], 'VERIFIED')

    def test_interaction_stage_gates_on_fact_and_wires_dependencies(self):
        result = self.plan(behavior_change=True, ui=True, visual_change=True, interaction=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        stages = {s['id']: s for s in self.state()['stages']}
        self.assertEqual(stages['interaction-verify']['required_obligations'], ['web-gui-tester'])
        self.assertIn('interaction-verify', stages['verify']['depends_on'])
        self.assertIn('interaction-verify', stages['visual-review']['depends_on'])
        finish = self.cli('finish', self.record)
        self.assertNotEqual(finish.returncode, 0)
        self.assertIn('interaction-verify', finish.stderr)

    def test_interaction_stage_absent_without_fact(self):
        result = self.plan(behavior_change=True, ui=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        ids = {s['id'] for s in self.state()['stages']}
        self.assertNotIn('interaction-verify', ids)

    def doctor_result(self, name, code=0):
        out = self.root / name
        statement = 'print("doctor ok")' if code == 0 else 'raise SystemExit(%d)' % code
        status = self.cli('run', '--out', out, '--', sys.executable, '-c', statement).returncode
        self.assertEqual(status, code)
        return out / 'result.json'

    def test_doctor_check_gates_interaction_verify_receipts(self):
        self.assertEqual(self.plan(behavior_change=True, interaction=True).returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        self.assertEqual(self.complete('implement', 'tdd').returncode, 0)
        # Screenshots bind the code tree, not the running instance; only a captured
        # doctor check proves the driven instance is the current workspace/code/port/data.
        result = self.complete('interaction-verify', 'web-gui-tester')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('doctor', result.stderr)
        failed = self.complete('interaction-verify', 'web-gui-tester',
                               doctor=self.doctor_result('doctor-failing', code=3))
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn('Failed or stale verification check', failed.stderr)
        passed = self.complete('interaction-verify', 'web-gui-tester',
                               doctor=self.doctor_result('doctor-ok'))
        self.assertEqual(passed.returncode, 0, passed.stderr)

    def test_interaction_verify_degrades_without_doctor_and_stays_unmet(self):
        # A project contract without a Doctor field degrades like a missing component:
        # the limitation is recorded, the interaction conditions stay unverified.
        self.assertEqual(self.plan(behavior_change=True, interaction=True).returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        self.assertEqual(self.complete('implement', 'tdd').returncode, 0)
        result = self.complete('interaction-verify', 'web-gui-tester', mode='degraded')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Degraded', result.stderr)
        finish = self.cli('finish', self.record)
        self.assertNotEqual(finish.returncode, 0)
        self.assertIn('interaction-verify', finish.stderr)
        self.assertNotEqual(self.state()['status'], 'VERIFIED')

    def test_doctor_gate_failures_block_after_budget_with_single_resume(self):
        # Persistent doctor drift exhausts the stage budget into blocked, and the
        # stage gets exactly one bounded resume cycle, never unlimited retries.
        self.assertEqual(self.plan(behavior_change=True, interaction=True).returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        self.assertEqual(self.complete('implement', 'tdd').returncode, 0)
        drift = self.doctor_result('doctor-drift', code=3)
        for _ in range(3):
            self.assertNotEqual(self.complete('interaction-verify', 'web-gui-tester', doctor=drift).returncode, 0)
        self.assertIn('budget exhausted', self.complete('interaction-verify', 'web-gui-tester', doctor=drift).stderr)
        stage = {s['id']: s for s in self.state()['stages']}['interaction-verify']
        self.assertEqual(stage['status'], 'blocked')
        self.assertEqual(self.state()['status'], 'BLOCKED')
        recovery = self.root / 'doctor-recovery.md'
        recovery.write_text('Doctor drift fixed once; new doctor run captured.\n')
        resumed = self.cli('stage-resume', self.record, '--stage', 'interaction-verify',
                           '--reason', 'Doctor drift fixed once', '--proof', recovery)
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        for _ in range(3):
            self.assertNotEqual(self.complete('interaction-verify', 'web-gui-tester', doctor=drift).returncode, 0)
        second = self.cli('stage-resume', self.record, '--stage', 'interaction-verify',
                          '--reason', 'Another doctor attempt', '--proof', recovery)
        self.assertNotEqual(second.returncode, 0)
        self.assertIn('single bounded resume cycle', second.stderr)

    def test_visual_only_work_has_direction_build_and_final_visual_gate(self):
        result = self.plan(ui=True, visual_change=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        stages = {s['id']: s for s in self.state()['stages']}
        self.assertIn('visual-build', stages)
        self.assertNotIn('document', stages)
        self.assertIn('visual-direction', stages['visual-build']['depends_on'])
        self.assertIn('web', stages['visual-direction']['depends_on'])
        self.assertIn('visual-review', stages['verify']['depends_on'])
        self.assertEqual(stages['visual-review']['components'], ['ui-taste-loop'])
        self.assertEqual(stages['visual-review']['scope'], 'tree')
        self.assertTrue(stages['visual-review']['independent'])

    def test_visual_completion_and_behavior_paths_keep_visual_review(self):
        for flags in ({'implementation_complete': True, 'existing_implementation': True},
                      {'behavior_change': True}, {}):
            with self.subTest(flags=flags):
                self.record = self.root / ('task-' + str(len(list(self.root.glob('task-*.json')))) + '.json')
                result = self.plan(ui=True, visual_change=True, **flags)
                self.assertEqual(result.returncode, 0, result.stderr)
                stages = {s['id']: s for s in self.state()['stages']}
                self.assertIn('visual-review', stages['verify']['depends_on'])
                self.assertIn('visual-direction', stages['visual-review']['depends_on'])
                if flags.get('behavior_change'):
                    self.assertIn('implement', stages['visual-review']['depends_on'])
                else:
                    self.assertIn('visual-build', stages['visual-review']['depends_on'])

    def test_logic_only_ui_does_not_start_taste_loop(self):
        result = self.plan(ui=True, behavior_change=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(s['id'].startswith('visual-') for s in self.state()['stages']))

    def make_receipt(self, stage, obligation='output', mode='read', **options):
        proof = self.root / 'proof.md'
        proof.write_text('Synthetic successful execution and verification trace.\n')
        source = self.root / (obligation + '.md')
        source.write_text('Synthetic ' + obligation + ' source.\n')
        out = self.root / ('receipt-' + str(len(list(self.root.glob('receipt-*.json')))) + '.json')
        event = self.root / ('event-' + str(len(list(self.root.glob('receipt-*.json')))) + '.json')
        if obligation != 'output' and mode in ('read', 'reuse'):
            result = self.cli('component-event', self.record, '--stage', stage, '--obligation', obligation,
                              '--mode', mode, '--source', source, '--proof', proof,
                              '--status', options.get('event_status', 'success'))
            self.assertEqual(result.returncode, 0, result.stderr)
            event = Path(result.stdout.strip())
        else:
            event.write_text(json.dumps({'task_id': 'fixture-task', 'stage_id': stage, 'component': obligation,
                                         'source': str(source), 'source_hash': hashlib.sha256(source.read_bytes()).hexdigest(),
                                         'mode': mode, 'status': options.get('event_status', 'success')}))
        args = ['stage-receipt', self.record, '--stage', stage, '--obligation', obligation,
                '--mode', mode, '--verification', options.get('verification', 'pass'),
                '--adaptation', 'synthetic pc contract', '--event', event, '--artifact', proof,
                '--input', self.root / 'facts.json', '--out', out]
        if stage in ('implement', 'document'):
            args += ['--input', self.repo / 'app.txt']
        if stage == 'verify':
            check = self.root / ('check-' + out.stem)
            self.assertEqual(self.cli('run', '--out', check, '--', sys.executable, '-c', 'print("fixture behavior checked")').returncode, 0)
            args += ['--check', check / 'result.json']
        if options.get('doctor'):
            args += ['--doctor-check', options['doctor']]
        if obligation != 'output':
            args += ['--source', source]
        if options.get('reviewer'):
            args += ['--independent', '--reviewer-id', options['reviewer']]
            if stage in ('standards', 'spec-review'):
                review = options.get('review', out.with_name(out.stem + '-review.json'))
                if 'review' not in options:
                    result = self.cli('review-input', self.record, '--stage', stage)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    review.write_text(json.dumps({'reviewed': json.loads(result.stdout),
                                                  'reviewer_id': options['reviewer'], 'verdict': 'pass',
                                                  'assessment': 'Fixture evidence reviewed independently.',
                                                  **options.get('review_details', {})}))
                args += ['--review', review]
        if options.get('reuse_check'):
            args += ['--reuse-check', proof]
        result = self.cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return out

    def complete(self, stage, obligation='output', **options):
        if stage in ('standards', 'spec-review', 'close') and not self.state().get('acceptance'):
            self.assertEqual(self.accept().returncode, 0)
        path = self.make_receipt(stage, obligation, **options)
        return self.cli('stage-complete', self.record, '--stage', stage, '--receipt', path,
                        '--cost', self.cost)

    def accept(self, rows=None):
        raw = self.root / 'observation.txt'
        raw.write_text('Observed fixture operation returns expected result locally.\n')
        rows = rows if rows is not None else [{'id': 'local', 'status': 'pass',
                'behavior': 'Run fixture operation', 'target': 'local fixture',
                'observation': 'Returned expected fixture result', 'evidence': [str(raw)]}]
        report = self.root / 'acceptance-report.json'
        report.write_text(json.dumps(rows))
        return self.cli('acceptance', self.record, '--report', report)

    def test_green_stages_do_not_replace_missing_original_acceptance(self):
        self.assertEqual(self.plan().returncode, 0)
        for stage in ('preflight', 'document', 'verify', 'close'):
            receipt = self.make_receipt(stage)
            self.assertEqual(self.cli('stage-complete', self.record, '--stage', stage,
                                     '--receipt', receipt, '--cost', self.cost).returncode, 0)
        # Every stage and captured check passed, but the original required behavior is unverified.
        result = self.cli('finish', self.record)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('local', result.stderr)
        self.assertNotEqual(self.state()['status'], 'VERIFIED')

    def test_unknown_original_environment_cannot_be_replaced_by_neighbor(self):
        self.assertEqual(self.plan().returncode, 0)
        self.assertEqual(self.accept([{'id': 'local', 'status': 'unknown',
            'next_action': 'Replay original operation in local fixture'}]).returncode, 0)
        self.assertIn('Replay original', self.cli('finish', self.record).stderr)
        result = self.accept([{'id': 'local', 'status': 'pass', 'behavior': 'Run operation',
            'target': 'neighbor fixture', 'observation': 'OK', 'evidence': ['observation.txt']}])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('target differs', result.stderr)

    def test_one_passing_condition_does_not_cover_required_production_replay(self):
        self.assertEqual(self.plan().returncode, 0)
        path = self.root / 'facts.json'
        facts = json.loads(path.read_text())
        facts['conditions'].append({'id': 'original-webview', 'source': str(self.contract),
            'locator': 'original issue / required environment', 'requirement': 'Replay original cancellation',
            'target': 'production original webview'})
        path.write_text(json.dumps(facts))
        self.assertEqual(self.cli('plan', '--facts', path, '--record', self.record,
            '--reason', 'Original issue requires production webview replay as well as local checks').returncode, 0)
        for stage in ('preflight', 'document', 'verify', 'close'):
            self.assertEqual(self.complete(stage).returncode, 0)
        result = self.cli('finish', self.record)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('original-webview: unverified', result.stderr)
        self.assertNotEqual(self.state()['status'], 'VERIFIED')

    def test_acceptance_changes_invalidate_review_and_sources_require_explicit_revision(self):
        self.assertEqual(self.plan(intent='review').returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        self.assertEqual(self.complete('standards', 'code-review', reviewer='reviewer-a').returncode, 0)
        self.assertEqual(self.complete('spec-review', 'code-review', reviewer='reviewer-b').returncode, 0)
        self.assertEqual(self.complete('close').returncode, 0)
        self.assertEqual(self.cli('finish', self.record).returncode, 0)
        self.assertEqual(self.accept([{'id': 'local', 'status': 'unknown',
                                     'next_action': 'Recheck contradicted observation'}]).returncode, 0)
        self.assertNotEqual(self.state()['status'], 'VERIFIED')
        self.assertEqual(json.loads(self.cli('next', self.record, '--json').stdout)['id'], 'standards')
        self.assertEqual(len(self.state()['acceptance_history']), 1)
        self.contract.write_text('Changed original environment requirement.\n')
        self.assertNotEqual(self.accept().returncode, 0)
        self.assertIn('changed evidence', self.cli('finish', self.record).stderr)
        self.assertEqual(self.plan(intent='review').returncode, 2)
        revised = self.cli('plan', '--facts', self.root / 'facts.json', '--record', self.record,
                           '--reason', 'Original environment contract changed; recheck projected conditions')
        self.assertEqual(revised.returncode, 0, revised.stderr)
        self.assertEqual(json.loads(self.cli('next', self.record, '--json').stdout)['id'], 'preflight')

    def test_legacy_review_receipt_must_bind_new_acceptance_inputs_after_migration(self):
        self.assertEqual(self.plan(intent='review').returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        self.assertEqual(self.accept().returncode, 0)
        path = self.make_receipt('standards', 'code-review', reviewer='legacy-reviewer')
        legacy = json.loads(path.read_text())
        # Synthetic v0.3.0 receipt shape, which predates acceptance identity fields.
        legacy['input_identity'].pop('acceptance')
        legacy['input_identity'].pop('conditions')
        path.write_text(json.dumps(legacy))
        result = self.cli('stage-complete', self.record, '--stage', 'standards', '--receipt', path, '--cost', self.cost)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('acceptance identity', result.stderr)

    def test_changed_acceptance_cannot_be_resigned_with_old_review(self):
        self.assertEqual(self.plan(intent='review').returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        self.assertIn('Record current acceptance', self.cli('review-input', self.record, '--stage', 'standards').stderr)
        self.assertEqual(self.accept().returncode, 0)
        self.assertIn('Load and record code-review', self.cli('review-input', self.record, '--stage', 'standards').stderr)
        old = self.make_receipt('standards', 'code-review', reviewer='reviewer-a')
        self.assertEqual(self.cli('stage-complete', self.record, '--stage', 'standards', '--receipt', old,
                                  '--cost', self.cost).returncode, 0)
        row = self.state()['acceptance']['observations'][0]
        row['observation'] = 'Returned a reformatted fixture result'
        row['evidence'] = [row['evidence'][0]['path']]
        self.assertEqual(self.accept([row]).returncode, 0)
        old_report = Path(json.loads(old.read_text())['review']['path'])
        result = self.complete('standards', 'code-review', reviewer='reviewer-a', review=old_report)
        self.assertIn('does not bind current review inputs', result.stderr)
        result = self.complete('standards', 'code-review', reviewer='reviewer-c')
        self.assertIn('original reviewer', result.stderr)
        self.assertEqual(self.complete('standards', 'code-review', reviewer='reviewer-a').returncode, 0)
        row['observation'] = 'Returned the final fixture result'
        self.assertEqual(self.accept([row]).returncode, 0)
        result = self.complete('standards', 'code-review', reviewer='reviewer-c',
                               review_details={'scope': 'full', 'replacement_reason': 'Original context expired'})
        self.assertEqual(result.returncode, 0, result.stderr)
        malformed = self.root / 'malformed-review.json'
        malformed.write_text('[]')
        result = self.complete('spec-review', 'code-review', reviewer='reviewer-b', review=malformed)
        self.assertEqual(result.returncode, 2)
        self.assertIn('Reviewer report must be a JSON object', result.stderr)

    def test_acceptance_evidence_and_code_tree_remain_current_after_finish(self):
        self.test_short_document_path_recovers_across_processes_and_finishes()
        (self.root / 'observation.txt').write_text('Contradicting new observation.\n')
        result = self.cli('finish', self.record)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('changed evidence', result.stderr)
        self.assertNotEqual(self.state()['status'], 'VERIFIED')
        self.assertEqual(self.accept().returncode, 0)
        (self.repo / 'new-untracked.txt').write_text('New deliverable invalidates observations.\n')
        self.assertIn('Stale acceptance', self.cli('finish', self.record).stderr)

    def test_missing_duplicate_and_unknown_conditions_are_rejected(self):
        self.assertEqual(self.plan().returncode, 0)
        facts_path = self.root / 'facts.json'
        facts = json.loads(facts_path.read_text())
        facts['conditions'] = []
        facts_path.write_text(json.dumps(facts))
        self.assertIn('conditions are required', self.cli('plan', '--facts', facts_path,
                      '--record', self.root / 'other.json').stderr)
        self.assertNotEqual(self.accept([{'id': 'wrong', 'status': 'unknown', 'next_action': 'Recheck'}]).returncode, 0)
        row = {'id': 'local', 'status': 'unknown', 'next_action': 'Recheck'}
        self.assertNotEqual(self.accept([row, row]).returncode, 0)
        self.assertEqual(self.accept([]).returncode, 0)
        self.assertIn('local: unverified', self.cli('finish', self.record).stderr)

    def test_failed_acceptance_reports_actual_observation_and_remaining_action(self):
        self.assertEqual(self.plan().returncode, 0)
        (self.root / 'failed.log').write_text('fixture operation returned unexpected error code 7\n')
        result = self.accept([{'id': 'local', 'status': 'fail', 'behavior': 'Invoke fixture operation',
            'target': 'local fixture', 'observation': 'Returned unexpected error code 7',
            'evidence': ['failed.log'], 'next_action': 'Fix error 7 and rerun original operation'}])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Returned unexpected error code 7', result.stdout)
        self.assertIn('failed.log', result.stdout)
        self.assertIn('Fix error 7', self.cli('finish', self.record).stderr)

    def numbers_report(self, numbers, log, status='pass'):
        raw = self.root / 'observation.txt'
        raw.write_text('Observed fixture operation returns expected result locally.\n')
        row = {'id': 'local', 'status': status, 'behavior': 'Run fixture checks',
               'target': 'local fixture', 'observation': 'Sealed sample summarized',
               'evidence': [str(raw)], 'numbers': numbers}
        if status == 'unknown':
            row['next_action'] = 'Recheck against the sealed sample'
        report = self.root / ('acceptance-numbers-' + str(len(list(self.root.glob('acceptance-numbers-*.json')))) + '.json')
        report.write_text(json.dumps([row]))
        return self.cli('acceptance', self.record, '--report', report)

    def complete_before_numbers(self):
        self.assertEqual(self.plan().returncode, 0)
        for stage in ('preflight', 'document', 'verify'):
            self.assertEqual(self.complete(stage).returncode, 0)

    def test_recomputable_number_claims_keep_observation_pass(self):
        self.complete_before_numbers()
        log = self.root / 'checks.log'
        log.write_text('latency 2.9\nlatency 3.7\nlatency 4.1\n' + 'ok\n' * 21)
        result = self.numbers_report([
            {'claim': 3.7, 'source': 'checks.log', 'pattern': r'latency ([0-9.]+)', 'compute': 'median'},
            {'claim': 21, 'source': 'checks.log', 'pattern': r'\bok\b', 'compute': 'count'},
            {'claim': 87.5, 'kind': 'approx', 'tolerance': 0.1, 'source': 'checks.log',
             'numerator': r'\bok\b', 'denominator': r'\bok\b|\blatency\b', 'compute': 'ratio', 'scale': 100},
        ], log)
        self.assertEqual(result.returncode, 0, result.stderr)
        observation = self.state()['acceptance']['observations'][0]
        self.assertEqual(observation['status'], 'pass')
        self.assertTrue(all(item['verdict'] for item in observation['numbers']))
        self.assertEqual(self.complete('close').returncode, 0)
        self.assertEqual(self.cli('finish', self.record).returncode, 0)
        self.assertEqual(self.state()['status'], 'VERIFIED')

    def test_number_claims_that_do_not_recompute_downgrade_to_unknown(self):
        self.complete_before_numbers()
        log = self.root / 'baseline.log'
        log.write_text('sample 8.2\nsample 7.4\nsample 9.0\n')
        result = self.numbers_report([
            {'claim': 7.4, 'source': 'baseline.log', 'pattern': r'sample ([0-9.]+)', 'compute': 'median'},
            {'claim': 76.4, 'kind': 'approx', 'tolerance': 0.5, 'source': 'baseline.log',
             'numerator': r'sample 8', 'denominator': r'sample', 'compute': 'ratio', 'scale': 100},
        ], log)
        self.assertEqual(result.returncode, 0, result.stderr)
        observation = self.state()['acceptance']['observations'][0]
        self.assertEqual(observation['status'], 'unknown')
        self.assertIn('do not recompute', observation['next_action'])
        self.assertEqual(self.complete('close').returncode, 0)
        finish = self.cli('finish', self.record)
        self.assertNotEqual(finish.returncode, 0)
        self.assertIn('Number claims do not recompute', finish.stderr)
        self.assertIn('Claimed 7.4 but recomputed 8.2', finish.stderr)
        self.assertNotEqual(self.state()['status'], 'VERIFIED')
        # A declared-unknown row keeps its own next_action; failed claims only add detail.
        again = self.numbers_report([{'claim': 99, 'source': 'baseline.log', 'pattern': 'sample', 'compute': 'count'}],
                                    log, status='unknown')
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn('Recheck against the sealed sample', self.cli('finish', self.record).stderr)

    def test_number_claim_sources_remain_hash_bound_after_capture(self):
        self.complete_before_numbers()
        log = self.root / 'checks.log'
        log.write_text('ok\n' * 21)
        result = self.numbers_report(
            [{'claim': 21, 'source': 'checks.log', 'pattern': r'\bok\b', 'compute': 'count'}], log)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.complete('close').returncode, 0)
        self.assertEqual(self.cli('finish', self.record).returncode, 0)
        # The number source is separate from the observation evidence list; tampering only it must still fail closure.
        log.write_text('ok\n' * 20 + 'FAIL\n')
        finish = self.cli('finish', self.record)
        self.assertNotEqual(finish.returncode, 0)
        self.assertIn('changed evidence', finish.stderr)

    def test_malformed_number_claims_are_rejected(self):
        self.assertEqual(self.plan().returncode, 0)
        log = self.root / 'checks.log'
        log.write_text('ok\n')
        base = {'source': 'checks.log'}
        cases = [
            {'claim': 1, 'compute': 'median'},
            {'claim': 1, 'pattern': 'ok', 'kind': 'approx'},
            {'claim': 1, 'pattern': 'ok', 'tolerance': 0.5},
            {'claim': 'three', 'pattern': 'ok'},
            {'claim': 1, 'pattern': 'ok', 'compute': 'median', 'scale': 2},
            {'claim': 1, 'pattern': 'ok', 'compute': 'ratio'},
            {'claim': 1, 'pattern': 'ok', 'compute': 'wow'},
            {'claim': 1, 'pattern': 'ok', 'kind': 'rough'},
        ]
        for numbers in cases + [[]]:
            with self.subTest(numbers=numbers):
                result = self.numbers_report({**base, **numbers} if isinstance(numbers, dict) else numbers, log)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('ERROR', result.stderr)

    def test_short_document_path_recovers_across_processes_and_finishes(self):
        self.assertEqual(self.plan().returncode, 0)
        self.assertEqual([s['id'] for s in self.state()['stages']],
                         ['preflight', 'document', 'verify', 'close'])
        for stage in ('preflight', 'document', 'verify', 'close'):
            self.assertEqual(json.loads(self.cli('next', self.record, '--json').stdout)['id'], stage)
            result = self.complete(stage)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.cli('finish', self.record).returncode, 0)
        self.assertEqual(self.state()['status'], 'VERIFIED')
        self.assertEqual(self.state()['external_actions'], {})

    def table_row(self, result, stage):
        """The stage-table row exactly as the CLI printed it for one stage."""
        rows = [line for line in result.stdout.splitlines() if line.startswith('| ' + stage + ' · ')]
        self.assertEqual(len(rows), 1, result.stdout)
        return rows[0]

    def test_table_printed_after_a_build_stage_passes_carries_the_snapshot_criterion(self):
        # The snapshot rule applies the moment a build stage passes. WORKFLOW.md is read once
        # at task start, so the rule has to be in the table that stage-complete prints then.
        self.assertEqual(self.plan().returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        result = self.complete('document')
        self.assertEqual(result.returncode, 0, result.stderr)
        row = self.table_row(result, 'document')
        self.assertIn('最小可收口快照已落盘', row)
        self.assertTrue(row.rstrip().endswith('通过 |'), row)

    def test_implement_and_review_rows_carry_their_time_point_criteria(self):
        result = self.plan(behavior_change=True, nontrivial=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        table = self.cli('next', self.record)
        self.assertEqual(table.returncode, 0, table.stderr)
        self.assertIn('最小可收口快照已落盘', self.table_row(table, 'implement'))
        for stage in ('standards', 'spec-review'):
            with self.subTest(stage=stage):
                row = self.table_row(table, stage)
                self.assertIn('深度随通道余量定并披露', row)
                self.assertIn('取不到独立上下文不得判通过', row)

    def test_independent_visual_stages_carry_their_time_point_criteria(self):
        self.assertEqual(self.plan(visual_change=True).returncode, 0)
        table = self.cli('next', self.record)
        self.assertEqual(table.returncode, 0, table.stderr)
        self.assertIn('最小可收口快照已落盘', self.table_row(table, 'visual-build'))
        self.assertIn('取不到独立上下文不得判通过', self.table_row(table, 'visual-review'))

    def test_fact_review_row_carries_the_independence_criterion(self):
        self.assertEqual(self.plan(intent='design', formal_decision=True, nontrivial=True).returncode, 0)
        table = self.cli('next', self.record)
        self.assertEqual(table.returncode, 0, table.stderr)
        self.assertIn('取不到独立上下文不得判通过', self.table_row(table, 'fact-review'))

    def test_old_task_receipt_dependencies_and_degraded_do_not_pass(self):
        self.assertEqual(self.plan().returncode, 0)
        self.assertIn('Dependencies unmet', self.complete('verify').stderr)
        path = self.make_receipt('preflight')
        value = json.loads(path.read_text())
        value['task_id'] = 'other-task'
        path.write_text(json.dumps(value))
        result = self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', path, '--cost', self.cost)
        self.assertIn('identity mismatch', result.stderr)
        self.assertIn('Degraded', self.complete('preflight', mode='degraded').stderr)
        self.assertEqual(self.complete('preflight').returncode, 0)

    def test_changed_inputs_invalidate_evidence_and_budget_preserves_blocker(self):
        self.assertEqual(self.plan().returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        self.assertEqual(self.complete('document').returncode, 0)
        (self.repo / 'app.txt').write_text('changed implementation\n')
        result = self.cli('next', self.record, '--json')
        self.assertEqual(json.loads(result.stdout)['id'], 'document')
        # Preflight has explicit stable inputs; code edits do not erase it.
        self.assertEqual(self.state()['stages'][0]['status'], 'passed')
        for _ in range(3):
            self.assertNotEqual(self.complete('document', verification='unknown').returncode, 0)
        self.assertEqual(self.state()['status'], 'BLOCKED')
        self.assertIn('budget exhausted', self.complete('document').stderr)
        self.assertNotEqual(self.cli('finish', self.record).returncode, 0)
        recovery = self.root / 'recovery.md'
        recovery.write_text('Root cause fixed; starting a new bounded cycle.\n')
        resumed = self.cli('stage-resume', self.record, '--stage', 'document', '--reason', 'Repaired fixture input', '--proof', recovery)
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        self.assertEqual(self.complete('document').returncode, 0)
        self.assertEqual(self.state()['stages'][1]['attempt_history'][-1]['resume_reason'], 'Repaired fixture input')
        for _ in range(3):
            self.assertNotEqual(self.complete('document', verification='unknown').returncode, 0)
        self.assertEqual(self.state()['stages'][1]['status'], 'blocked')
        second_resume = self.cli('stage-resume', self.record, '--stage', 'document',
                                 '--reason', 'Another attempt', '--proof', recovery)
        self.assertNotEqual(second_resume.returncode, 0)
        self.assertIn('single bounded resume cycle', second_resume.stderr)

    def test_reuse_needs_current_applicability_and_review_needs_independence(self):
        self.assertEqual(self.plan(intent='review').returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        self.assertIn('Independent', self.complete('standards', 'code-review').stderr)
        self.assertEqual(self.complete('standards', 'code-review', reviewer='reviewer-a').returncode, 0)
        self.assertIn('separate reviewers', self.complete('spec-review', 'code-review', reviewer='reviewer-a').stderr)
        self.assertEqual(self.complete('spec-review', 'code-review', reviewer='reviewer-b').returncode, 0)
        self.assertIn('applicability', self.complete('close', mode='reuse').stderr)
        self.assertEqual(self.complete('close', mode='reuse', reuse_check=True).returncode, 0)
        self.assertEqual(self.cli('finish', self.record).returncode, 0)

    def test_business_clarification_allows_independent_research(self):
        self.assertEqual(self.plan(business_unknown=True, unfamiliar_api=True).returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        self.assertEqual(self.complete('research', 'research').returncode, 0)
        self.assertIn('Dependencies unmet', self.complete('document').stderr)

    def test_unknown_side_effect_requires_reconciliation_before_completion(self):
        self.assertEqual(self.plan().returncode, 0)
        for stage in ('preflight', 'document', 'verify', 'close'):
            self.assertEqual(self.complete(stage).returncode, 0)
        args = ['operation', self.record, '--stage', 'close', '--operation-id', 'fixture-write']
        self.assertEqual(self.cli(*args, '--result', 'begin').returncode, 0)
        applied = self.root / 'applied.txt'
        applied.write_text('authorized fixture side effect applied once\n')
        self.assertNotEqual(self.cli(*args, '--result', 'begin').returncode, 0)
        self.assertIn('unknown', self.cli('finish', self.record).stderr)
        self.assertEqual(self.cli(*args, '--result', 'applied', '--proof', applied).returncode, 0)
        self.assertEqual(self.cli('finish', self.record).returncode, 0)
        self.assertEqual(self.cli(*args, '--result', 'applied', '--proof', applied).returncode, 0)
        self.assertNotEqual(self.cli(*args, '--result', 'not_applied', '--proof', applied).returncode, 0)
        self.assertEqual(self.state()['status'], 'VERIFIED')

    def test_late_operation_tracks_follow_up_after_finish(self):
        self.assertEqual(self.plan().returncode, 0)
        for stage in ('preflight', 'document', 'verify', 'close'):
            self.assertEqual(self.complete(stage).returncode, 0)
        follow_ups = self.root / 'follow-ups.json'
        follow_ups.write_text(json.dumps([{'id': 'fixture', 'summary': 'Verify in another environment',
                                          'ticket': 'TODO', 'operation_id': 'ticket-fixture'}]))
        result = self.cli('finish', self.record, '--follow-ups', follow_ups)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('untracked', result.stdout)
        args = ['operation', self.record, '--stage', 'close', '--operation-id', 'ticket-fixture',
                '--result', 'applied', '--late']
        self.assertNotEqual(self.cli(*args).returncode, 0)
        proof = self.root / 'ticket.md'
        proof.write_text('Independent observation of an already recorded issue.')
        result = self.cli(*args, '--proof', proof)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.state()['operations']['ticket-fixture']['late'])
        self.assertEqual(self.state()['status'], 'VERIFIED')
        self.assertNotEqual(self.cli(*args, '--proof', proof).returncode, 0)
        self.assertIn('operation ticket-fixture', self.cli('finish', self.record).stdout)
        proof.write_text('Changed observation')
        self.assertIn('untracked', self.cli('finish', self.record).stdout)

    def test_structured_routing_fixtures_not_natural_language_classification(self):
        cases = json.loads((SCRIPT.parents[1] / 'tests/fixtures/routes.json').read_text())
        for case in cases:
            with self.subTest(case=case['id']):
                # Each case is a fresh task, not a revision that accumulates debt.
                self.record = self.root / (case['id'] + '.json')
                result = self.plan(case['intent'], **case['features'])
                self.assertEqual(result.returncode, 0, result.stderr)
                selected = {s['id'] for s in self.state()['stages']}
                self.assertTrue(set(case['required']) <= selected)
                self.assertFalse(set(case['forbidden']) & selected)

    def test_unrelated_component_source_cannot_satisfy_named_obligation(self):
        self.assertEqual(self.plan(behavior_change=True).returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        path = self.make_receipt('implement', 'tdd')
        value = json.loads(path.read_text())
        other = self.root / 'unrelated.md'
        other.write_text('Unrelated source with valid hash\n')
        value['sources'] = [{'path': str(other), 'sha256': hashlib.sha256(other.read_bytes()).hexdigest()}]
        path.write_text(json.dumps(value))
        result = self.cli('stage-complete', self.record, '--stage', 'implement', '--receipt', path, '--cost', self.cost)
        self.assertIn('canonical source identity', result.stderr)

    def test_unregistered_success_event_cannot_satisfy_component_obligation(self):
        self.assertEqual(self.plan(behavior_change=True).returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        receipt = self.make_receipt('implement', 'tdd')
        value = json.loads(receipt.read_text())
        original = Path(value['observed_event_ref']['path'])
        spoof = self.root / 'unregistered-success.json'
        spoof.write_bytes(original.read_bytes())
        value['observed_event_ref'] = {'path': str(spoof), 'sha256': hashlib.sha256(spoof.read_bytes()).hexdigest()}
        receipt.write_text(json.dumps(value))
        result = self.cli('stage-complete', self.record, '--stage', 'implement', '--receipt', receipt, '--cost', self.cost)
        self.assertIn('not registered to this task', result.stderr)

    def test_completed_existing_implementation_skips_work_and_binds_preflight_dependencies(self):
        # The rule source scopes preflight to its dependencies for every ticket: a completed
        # implementation does not widen it to the tree (item 140 ruling of 2026-12-18).
        self.assertEqual(self.plan(behavior_change=True, nontrivial=True, existing_implementation=True,
                                   implementation_complete=True).returncode, 0)
        stages = {stage['id']: stage for stage in self.state()['stages']}
        self.assertNotIn('implement', stages)
        self.assertEqual(stages['preflight']['scope'], 'dependencies')
        self.assertTrue({'verify', 'standards', 'spec-review'} <= set(stages))
        self.assertEqual(self.complete('preflight').returncode, 0)
        preflight = self.state()['stages'][0]
        receipt = json.loads(Path(preflight['receipts'][0]).read_text())
        self.assertNotIn('tree', receipt['input_identity'])
        # A pure implementation edit reuses the preflight; a changed dependency runs it again.
        (self.repo / 'app.txt').write_text('new code after preflight\n')
        seen = self.cli('next', self.record, '--json')
        self.assertEqual(seen.returncode, 0, seen.stderr)
        self.assertEqual(self.state()['stages'][0]['status'], 'passed')
        self.assertNotEqual(json.loads(seen.stdout)['id'], 'preflight')
        (self.root / 'facts.json').write_text((self.root / 'facts.json').read_text() + '\n')
        self.assertEqual(self.cli('next', self.record).returncode, 0)
        self.assertEqual(self.state()['stages'][0]['status'], 'needs_verification')

    def test_failed_component_event_cannot_be_claimed_success(self):
        self.assertEqual(self.plan(behavior_change=True).returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        result = self.complete('implement', 'tdd', event_status='failed')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('successful component event', result.stderr)

    def test_plan_revision_adds_formal_review_and_retains_old_obligations(self):
        self.assertEqual(self.plan().returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        result = self.plan(intent='design', formal_decision=True)
        self.assertNotEqual(result.returncode, 0)
        result = self.cli('plan', '--facts', self.root / 'facts.json', '--record', self.record,
                          '--reason', 'New ADR scope from user')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('fact-review', [s['id'] for s in self.state()['stages']])
        # Independent fact verification is an internal procedure, not an external skill slot.
        self.assertEqual({s['id']: s for s in self.state()['stages']}['fact-review']['components'], [])
        self.assertIn('document', [s['id'] for s in self.state()['stages']])
        self.assertTrue(all(s['status'] == 'needs_verification' for s in self.state()['stages']
                            if s['status'] == 'passed'))
        self.assertEqual(json.loads(self.cli('next', self.record, '--json').stdout)['id'], 'preflight')
        self.assertEqual(len(self.state()['revisions']), 2)

    def cli_env(self, env, *args):
        return subprocess.run([sys.executable, str(self.script), *map(str, args)], cwd=self.repo,
                              capture_output=True, text=True, env=env)

    def test_purged_record_locations_are_refused_at_plan_and_finish(self):
        purged = {key: value for key, value in os.environ.items()
                  if key != 'PERSONAL_CODING_ALLOW_VOLATILE_RECORD'}
        path = self.root / 'facts.json'
        path.write_text(json.dumps({'task_id': 'fixture-task', 'goal': 'Exercise public contract',
                                    'facts': {'intent': {'value': 'implement', 'evidence': 'synthetic'}},
                                    'conditions': [], 'max_attempts': 1}))
        result = self.cli_env(purged, 'plan', '--facts', path, '--record', self.record)
        self.assertEqual(result.returncode, 2)
        self.assertIn('purged', result.stderr)
        self.assertFalse(self.record.exists())
        self.assertEqual(self.plan().returncode, 0)
        result = self.cli_env(purged, 'finish', self.record)
        self.assertEqual(result.returncode, 2)
        self.assertIn('purged', result.stderr)
        self.assertNotEqual(self.state()['status'], 'VERIFIED')

    def test_output_obligation_receipts_no_longer_need_event_files(self):
        self.assertEqual(self.plan().returncode, 0)
        proof = self.root / 'proof.md'
        proof.write_text('Synthetic stage completed without any hand-written event JSON.\n')
        out = self.root / 'preflight-no-event.json'
        result = self.cli('stage-receipt', self.record, '--stage', 'preflight', '--obligation', 'output',
                          '--mode', 'read', '--verification', 'pass', '--adaptation', 'synthetic pc contract',
                          '--artifact', proof, '--input', self.root / 'facts.json', '--out', out)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(json.loads(out.read_text())['observed_event_ref'])
        self.assertEqual(self.cli('stage-complete', self.record, '--stage', 'preflight',
                                  '--receipt', out, '--cost', self.cost).returncode, 0)

    def test_component_receipts_auto_match_the_latest_registered_event(self):
        self.assertEqual(self.plan(behavior_change=True).returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        # Dedicated files: overwriting a hash-bound artifact of a passed stage would
        # invalidate it, which is exactly the guard tested elsewhere.
        proof = self.root / 'red-green.md'
        proof.write_text('Synthetic red-green execution trace.\n')
        source = self.root / 'tdd.md'
        source.write_text('Synthetic tdd source.\n')
        self.assertEqual(self.cli('component-event', self.record, '--stage', 'implement', '--obligation', 'tdd',
                                  '--mode', 'read', '--source', source, '--proof', proof,
                                  '--status', 'success').returncode, 0)
        out = self.root / 'implement-auto.json'
        result = self.cli('stage-receipt', self.record, '--stage', 'implement', '--obligation', 'tdd',
                          '--mode', 'read', '--verification', 'pass', '--adaptation', 'synthetic pc contract',
                          '--source', source, '--artifact', proof, '--input', self.repo / 'app.txt', '--out', out)
        self.assertEqual(result.returncode, 0, result.stderr)
        event = json.loads(Path(json.loads(out.read_text())['observed_event_ref']['path']).read_text())
        self.assertEqual(event['component'], 'tdd')
        self.assertEqual(event['stage_id'], 'implement')
        self.assertEqual(self.cli('stage-complete', self.record, '--stage', 'implement',
                                  '--receipt', out, '--cost', self.cost).returncode, 0)
        missing = self.cli('stage-receipt', self.record, '--stage', 'verify', '--obligation', 'tdd',
                           '--mode', 'read', '--verification', 'pass', '--adaptation', 'synthetic pc contract',
                           '--source', source, '--artifact', proof, '--input', self.repo / 'app.txt',
                           '--out', self.root / 'no-event.json')
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn('No registered success event', missing.stderr)

    def preflight_receipt(self, name, inputs=(), pins=()):
        """Preflight receipt with caller-chosen live and pinned inputs."""
        proof = self.root / (name + '-proof.md')
        proof.write_text('Synthetic preflight trace over fixture inputs.\n')
        out = self.root / (name + '.json')
        args = ['stage-receipt', self.record, '--stage', 'preflight', '--obligation', 'output',
                '--mode', 'read', '--verification', 'pass', '--adaptation', 'synthetic pc contract',
                '--artifact', proof, '--out', out]
        for value in inputs:
            args += ['--input', value]
        for value in pins:
            args += ['--pin-input', value]
        self.assertEqual(self.cli(*args).returncode, 0)
        return out

    def test_pinned_inputs_survive_intended_modification_and_tampering_fails(self):
        self.assertEqual(self.plan(behavior_change=True).returncode, 0)
        out = self.preflight_receipt('preflight-pinned', pins=[self.repo / 'app.txt'])
        receipt = json.loads(out.read_text())
        (origin, snapshot), = receipt['input_identity']['pinned'].items()
        self.assertEqual(origin, str((self.repo / 'app.txt').resolve()))
        self.assertEqual(Path(snapshot['path']).parent.name, 'preflight-pinned.inputs')
        self.assertEqual(self.cli('stage-complete', self.record, '--stage', 'preflight',
                                  '--receipt', out, '--cost', self.cost).returncode, 0)
        # The task's own planned edit no longer demotes the early receipt.
        (self.repo / 'app.txt').write_text('intended task modification\n')
        self.assertEqual(self.cli('next', self.record, '--json').returncode, 0)
        self.assertEqual(self.state()['stages'][0]['status'], 'passed')
        # The sealed bytes are the evidence; tampering with the snapshot fails.
        Path(snapshot['path']).write_text('tampered\n')
        self.assertEqual(self.cli('next', self.record, '--json').returncode, 0)
        self.assertEqual(self.state()['stages'][0]['status'], 'needs_verification')

    def test_pin_input_is_rejected_for_tree_scopes_and_double_binding(self):
        self.assertEqual(self.plan(behavior_change=True).returncode, 0)
        (self.root / 'proof.md').write_text('Synthetic trace.\n')
        result = self.cli('stage-receipt', self.record, '--stage', 'verify', '--obligation', 'output',
                          '--mode', 'read', '--verification', 'pass', '--adaptation', 'synthetic',
                          '--artifact', self.root / 'proof.md', '--input', self.repo / 'app.txt',
                          '--pin-input', self.root / 'facts.json', '--out', self.root / 'verify-pin.json')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Tree-scoped', result.stderr)
        result = self.cli('stage-receipt', self.record, '--stage', 'preflight', '--obligation', 'output',
                          '--mode', 'read', '--verification', 'pass', '--adaptation', 'synthetic',
                          '--artifact', self.root / 'proof.md', '--input', self.repo / 'app.txt',
                          '--pin-input', self.repo / 'app.txt', '--out', self.root / 'double.json')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('not both', result.stderr)
        self.assertFalse((self.root / 'double.json').exists())

    def test_receipt_refile_rebinds_hashes_and_promotes_demoted_dependents(self):
        self.assertEqual(self.plan(unfamiliar_api=True).returncode, 0)
        self.assertIn('research', {s['id'] for s in self.state()['stages']})
        preflight = self.preflight_receipt('preflight-live', inputs=[self.repo / 'app.txt'])
        self.assertEqual(self.cli('stage-complete', self.record, '--stage', 'preflight',
                                  '--receipt', preflight, '--cost', self.cost).returncode, 0)
        research = self.make_receipt('research', 'research')
        self.assertEqual(self.cli('stage-complete', self.record, '--stage', 'research',
                                  '--receipt', research, '--cost', self.cost).returncode, 0)
        # A semantics-neutral edit invalidates preflight (live input) and cascades to research.
        (self.repo / 'app.txt').write_text('reflowed fixture\n')
        self.assertEqual(self.cli('next', self.record, '--json').returncode, 0)
        statuses = {s['id']: s['status'] for s in self.state()['stages']}
        self.assertEqual(statuses['preflight'], 'needs_verification')
        self.assertEqual(statuses['research'], 'needs_verification')
        refiled = self.root / 'preflight-refiled.json'
        # New hashes are only rebound behind a check that already passed on the new bytes.
        recheck = self.root / 'preflight-refile-check'
        self.assertEqual(self.cli('run', '--out', recheck, '--', sys.executable, '-c',
                                  'print("fixture")').returncode, 0)
        result = self.cli('receipt-refile', self.record, '--receipt', preflight, '--stage', 'preflight',
                          '--reason', 'comment reflow only; verified facts unchanged',
                          '--check', recheck / 'result.json', '--out', refiled)
        self.assertEqual(result.returncode, 0, result.stderr)
        new_receipt, old_receipt = json.loads(refiled.read_text()), json.loads(preflight.read_text())
        self.assertEqual(new_receipt['refile']['changed_paths'], [str((self.repo / 'app.txt').resolve())])
        self.assertEqual(new_receipt['refile']['source_receipt']['sha256'],
                         hashlib.sha256(preflight.read_bytes()).hexdigest())
        for key in ('task_id', 'stage_id', 'obligation_id', 'mode', 'verification', 'adaptation',
                    'sources', 'artifacts', 'at'):
            self.assertEqual(new_receipt[key], old_receipt[key])
        completed = self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', refiled, '--cost', self.cost)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        # The dependent stage revalidated mechanically; no manual receipt replay needed.
        statuses = {s['id']: s for s in self.state()['stages']}
        self.assertEqual(statuses['preflight']['status'], 'passed')
        self.assertEqual(statuses['research']['status'], 'passed')
        self.assertTrue(statuses['research'].get('revalidations'))
        self.assertTrue(statuses['research'].get('invalidation_history'))

    def test_receipt_refile_rejects_tree_bindings_missing_inputs_and_blank_reasons(self):
        self.assertEqual(self.plan(behavior_change=True).returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        check = self.root / 'verify-check'
        self.assertEqual(self.cli('run', '--out', check, '--', sys.executable, '-c',
                                  'print("fixture")').returncode, 0)
        verify_receipt = self.root / 'verify-1.json'
        result = self.cli('stage-receipt', self.record, '--stage', 'verify', '--obligation', 'output',
                          '--mode', 'read', '--verification', 'pass', '--adaptation', 'synthetic',
                          '--artifact', self.root / 'proof.md', '--input', self.repo / 'app.txt',
                          '--check', check / 'result.json', '--out', verify_receipt)
        self.assertEqual(result.returncode, 0, result.stderr)
        refile = self.cli('receipt-refile', self.record, '--receipt', verify_receipt, '--stage', 'verify',
                          '--reason', 'comment reflow', '--out', self.root / 'verify-2.json')
        self.assertNotEqual(refile.returncode, 0)
        self.assertIn('file-bound', refile.stderr)
        gone = self.preflight_receipt('preflight-gone', inputs=[self.repo / 'app.txt'])
        (self.repo / 'app.txt').unlink()
        missing = self.cli('receipt-refile', self.record, '--receipt', gone, '--stage', 'preflight',
                           '--reason', 'file removed', '--out', self.root / 'gone.json')
        self.assertNotEqual(missing.returncode, 0)
        blank = self.cli('receipt-refile', self.record,
                         '--receipt', self.state()['stages'][0]['receipts'][0], '--stage', 'preflight',
                         '--reason', '   ', '--out', self.root / 'blank.json')
        self.assertNotEqual(blank.returncode, 0)
        self.assertIn('reason', blank.stderr)

    def test_plan_revision_recheck_is_not_satisfied_by_mechanical_revalidation(self):
        self.assertEqual(self.plan(behavior_change=True).returncode, 0)
        # Preflight binds only app.txt, so a goal-only revision leaves its hashes intact.
        preflight = self.preflight_receipt('preflight-goal', inputs=[self.repo / 'app.txt'])
        self.assertEqual(self.cli('stage-complete', self.record, '--stage', 'preflight',
                                  '--receipt', preflight, '--cost', self.cost).returncode, 0)
        path = self.root / 'facts.json'
        facts = json.loads(path.read_text())
        facts['goal'] = 'Revised goal with the same facts'
        path.write_text(json.dumps(facts))
        revised = self.cli('plan', '--facts', path, '--record', self.record,
                           '--reason', 'User sharpened the goal wording')
        self.assertEqual(revised.returncode, 0, revised.stderr)
        self.assertEqual(self.state()['stages'][0]['status'], 'needs_verification')
        self.assertTrue(self.state()['stages'][0]['recheck_required'])
        # Repeated mechanical revalidation must not silently satisfy the recheck.
        self.assertEqual(self.cli('next', self.record, '--json').returncode, 0)
        self.assertEqual(self.state()['stages'][0]['status'], 'needs_verification')
        # Explicit re-verification clears the recheck flag.
        refiled = self.root / 'preflight-goal-2.json'
        self.assertEqual(self.cli('receipt-refile', self.record, '--receipt', preflight,
                                  '--stage', 'preflight', '--reason', 'goal wording only',
                                  '--out', refiled).returncode, 0)
        self.assertEqual(self.cli('stage-complete', self.record, '--stage', 'preflight',
                                  '--receipt', refiled, '--cost', self.cost).returncode, 0)
        self.assertNotIn('recheck_required', self.state()['stages'][0])

    def test_stage_complete_records_declared_costs_and_rejects_malformed_ones(self):
        self.assertEqual(self.plan().returncode, 0)
        preflight = self.make_receipt('preflight')
        cost = self.root / 'cost.json'
        usage = {
            'last_request': {'tokens': 200, 'basis': 'last fixture request'},
            'main_total': {'tokens': 1100, 'basis': 'fixture sum including cached input'},
            'child_total': {'tokens': 100, 'basis': 'archived fixture child token counts'},
        }
        cost.write_text(json.dumps({'tokens': 1200, 'duration_ms': 3400,
                                   'basis': 'fixture measurement sources', **usage}))
        result = self.cli('stage-complete', self.record, '--stage', 'preflight',
                          '--receipt', preflight, '--cost', cost)
        self.assertEqual(result.returncode, 0, result.stderr)
        stage = self.state()['stages'][0]
        self.assertEqual(stage['costs'][-1]['tokens'], 1200)
        self.assertEqual(stage['costs'][-1]['basis'], 'fixture measurement sources')
        for key, metric in usage.items():
            self.assertEqual(stage['costs'][-1][key], metric)
        self.assertIn('at', stage['costs'][-1])
        self.assertTrue(stage['completions'])
        # Each shape carries a valid reading, so the check it was written for is the one that rejects it.
        for bad, error in (({'tokens': -5, 'basis': 'x'}, 'tokens must be a non-negative number'),
                           ({'tokens': 5}, 'non-empty basis'),
                           ({'tokens': 'many', 'basis': 'x'}, 'tokens must be a non-negative number'),
                           ({'main_total': {'tokens': 10}, 'basis': 'root basis only'}, 'Cost main_total')):
            with self.subTest(bad=bad):
                path = self.root / ('bad-cost-' + str(len(list(self.root.glob('bad-cost-*.json')))) + '.json')
                path.write_text(json.dumps({**bad, 'last_request': usage['last_request']}))
                document = self.make_receipt('document')
                failed = self.cli('stage-complete', self.record, '--stage', 'document',
                                  '--receipt', document, '--cost', path)
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn('Cost', failed.stderr)
                self.assertIn(error, failed.stderr)
                stage = {s['id']: s for s in self.state()['stages']}['document']
                self.assertFalse(stage.get('costs'))
                self.assertEqual(stage['attempts'], 0)

    def test_stage_complete_without_cost_is_rejected_and_leaves_the_record_untouched(self):
        # Every completion carries a context reading; the refusal names what to pass instead.
        self.assertEqual(self.plan().returncode, 0)
        receipt = self.make_receipt('preflight')
        before = self.state()
        result = self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', receipt)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('last_request', result.stderr)
        self.assertIn('"basis": "unavailable"', result.stderr)
        self.assertEqual(self.state(), before)

    def cost_records(self, *tokens):
        """Main-session model-io records, completed as they are written, under a host root of their own."""
        root = self.root / 'host'
        path = root / 'cli' / 'rollout' / ('model-io-' + COST_SESSION + '.jsonl')
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.fromtimestamp(time.time(), datetime.timezone.utc).isoformat().replace('+00:00', 'Z')
        order = len(path.read_text().splitlines()) if path.is_file() else 0
        with open(path, 'a', encoding='utf-8') as out:
            for offset, count in enumerate(tokens):
                out.write(json.dumps({
                    'attempt': 1, 'completedAt': stamp, 'model': {'modelId': 'big', 'providerId': 'plan'},
                    'querySource': 'main_turn', 'requestId': 'req-%d' % (order + offset), 'sessionId': COST_SESSION,
                    'response': {'finishReason': 'stop', 'usage': {'inputTokens': count, 'outputTokens': 0, 'totalTokens': count,
                                                                   'cacheReadTokens': 0, 'cacheWriteTokens': 0}},
                    'type': 'model_io'}) + '\n')
        return root

    def cost_rollup(self, root, *args):
        """What cost_rollup.py prints with this task record as the ledger of the one main session."""
        mapping = self.root / 'cost-map.json'
        mapping.write_text(json.dumps({'sessions': {COST_SESSION: {'ledger': str(self.record)}}}))
        result = subprocess.run([sys.executable, str(ROLLUP), '--root', str(root), '--session', COST_SESSION,
                                 '--map', str(mapping), *args], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_stage_complete_cost_records_the_boundary_the_rollup_then_reads(self):
        # cost_rollup.py --stage-cost reads the requests up to now and stage-complete keeps that reading: the next
        # rollup opens the stage window on the reading's boundary, whatever the time the completion was recorded at.
        self.assertEqual(self.plan().returncode, 0)
        root = self.cost_records(1000, 2000)
        cost = self.root / 'stage-cost.json'
        cost.write_text(json.dumps(self.cost_rollup(root, '--stage-cost', 'preflight')))
        receipt = self.make_receipt('preflight')
        result = self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', receipt, '--cost', cost)
        self.assertEqual(result.returncode, 0, result.stderr)
        [entry] = self.state()['stages'][0]['costs']
        boundary = entry['cumulative']['window']['until']
        # The completion goes on the ledger an hour late: work done in that hour is after the boundary all the same.
        task = self.state()
        task['stages'][0]['costs'][0]['at'] = time.time() + 3600
        self.record.write_text(json.dumps(task))
        root = self.cost_records(3000)
        whole = self.cost_rollup(root)
        self.assertEqual({item['scope']['stage']: item['requests_count'] for item in whole['by_stage']},
                         {'preflight': 2, 'unknown': 1})
        following = self.cost_rollup(root, '--stage-cost', 'implement')
        self.assertEqual(following['cumulative']['window']['from'], boundary)
        self.assertEqual(following['cumulative']['total']['requests_count'], 1)

    def test_stage_complete_cost_rejects_a_cumulative_read_for_another_stage(self):
        self.assertEqual(self.plan().returncode, 0)
        cost = self.root / 'stage-cost.json'
        cost.write_text(json.dumps(self.cost_rollup(self.cost_records(1000), '--stage-cost', 'implement')))
        receipt = self.make_receipt('preflight')
        before = self.state()
        result = self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', receipt, '--cost', cost)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Cost cumulative was read for stage implement; this completion is preflight', result.stderr)
        self.assertEqual(self.state(), before)

    def test_stage_complete_cost_without_last_request_is_rejected(self):
        self.assertEqual(self.plan().returncode, 0)
        receipt = self.make_receipt('preflight')
        cost = self.root / 'no-reading.json'
        cost.write_text(json.dumps({'tokens': 1200, 'basis': 'synthetic fixture measurement'}))
        before = self.state()
        result = self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', receipt, '--cost', cost)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('last_request', result.stderr)
        self.assertEqual(self.state(), before)

    def test_unavailable_readings_are_accepted_and_stored_as_declared(self):
        self.assertEqual(self.plan().returncode, 0)
        receipt = self.make_receipt('preflight')
        unavailable = {'basis': 'unavailable'}
        cost = self.root / 'unavailable-cost.json'
        cost.write_text(json.dumps({'basis': 'synthetic fixture measurement', 'last_request': unavailable,
                                    'main_total': unavailable, 'child_total': unavailable}))
        result = self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', receipt, '--cost', cost)
        self.assertEqual(result.returncode, 0, result.stderr)
        stage = self.state()['stages'][0]
        self.assertEqual(stage['status'], 'passed')
        for key in ('last_request', 'main_total', 'child_total'):
            self.assertEqual(stage['costs'][-1][key], unavailable)

    def test_reading_cannot_carry_tokens_and_unavailable_together(self):
        self.assertEqual(self.plan().returncode, 0)
        receipt = self.make_receipt('preflight')
        cost = self.root / 'mixed-reading.json'
        before = self.state()
        for key in ('last_request', 'main_total', 'child_total'):
            with self.subTest(key=key):
                cost.write_text(json.dumps({**COST, key: {'tokens': 3, 'basis': 'unavailable'}}))
                result = self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', receipt,
                                  '--cost', cost)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('Cost ' + key, result.stderr)
                self.assertEqual(self.state(), before)

    def test_stage_complete_rejects_a_number_or_basis_that_is_not_a_measurement(self):
        # NaN never compares below zero, and null or a list reads as non-empty once wrapped in str().
        self.assertEqual(self.plan().returncode, 0)
        receipt = self.make_receipt('preflight')
        cost = self.root / 'not-a-measurement.json'
        before = self.state()
        for bad, error in (({'tokens': float('nan'), 'basis': 'x'}, 'tokens must be a non-negative number'),
                           ({'tokens': float('inf'), 'basis': 'x'}, 'tokens must be a non-negative number'),
                           ({'duration_ms': float('nan'), 'basis': 'x'}, 'duration_ms must be a non-negative number'),
                           ({'duration_ms': float('inf'), 'basis': 'x'}, 'duration_ms must be a non-negative number'),
                           ({'basis': None}, 'non-empty basis'),
                           ({'basis': 7}, 'non-empty basis'),
                           ({'basis': ['x']}, 'non-empty basis'),
                           ({'basis': '  '}, 'non-empty basis')):
            with self.subTest(bad=bad):
                cost.write_text(json.dumps({**bad, 'last_request': COST['last_request']}))
                result = self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', receipt,
                                  '--cost', cost)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(error, result.stderr)
                self.assertEqual(self.state(), before)
        # A finite number is a measurement, a fractional one included.
        cost.write_text(json.dumps({**COST, 'duration_ms': 12.5}))
        result = self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', receipt, '--cost', cost)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.state()['stages'][0]['costs'][-1]['duration_ms'], 12.5)

    def test_refusal_without_a_usable_cost_file_gives_the_shape_of_the_whole_file(self):
        # {"basis": "unavailable"} is one unreadable reading, not a cost file: a reader offered only that
        # shape passes it as the file and is refused again the same way.
        self.assertEqual(self.plan().returncode, 0)
        receipt = self.make_receipt('preflight')
        cost = self.root / 'reading-as-file.json'
        cost.write_text(json.dumps({'basis': 'unavailable'}))
        before = self.state()
        refusals = (self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', receipt),
                    self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', receipt,
                             '--cost', cost))
        for refused in refusals:
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn('not of the file', refused.stderr)
            self.assertIn('"last_request": {"basis": "unavailable"}', refused.stderr)
            self.assertEqual(self.state(), before)
        # The shape the refusal gives is the file the completion accepts.
        cost.write_text(json.dumps({'basis': 'fixture records rotated', 'last_request': {'basis': 'unavailable'}}))
        accepted = self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', receipt, '--cost', cost)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertEqual(self.state()['stages'][0]['costs'][-1]['last_request'], {'basis': 'unavailable'})

    def test_stage_complete_records_child_peak_of_declared_child_costs(self):
        # Each --child-cost file is a child context's own cost file; the ledger keeps the highest reading.
        self.assertEqual(self.plan().returncode, 0)
        receipt = self.make_receipt('preflight')
        first = self.root / 'child-cost-first.json'
        first.write_text(json.dumps({'basis': 'child transcript reading',
                                     'last_request': {'tokens': 400, 'basis': 'transcript inputTokens'}}))
        second = self.root / 'child-cost-second.json'
        second.write_text(json.dumps({'basis': 'child rollout reading',
                                      'last_request': {'tokens': 900, 'basis': 'rollout inputTokens including cached input'}}))
        result = self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', receipt,
                          '--cost', self.cost, '--child-cost', first, '--child-cost', second)
        self.assertEqual(result.returncode, 0, result.stderr)
        entry = self.state()['stages'][0]['costs'][-1]
        self.assertEqual(entry['last_request'], COST['last_request'])
        self.assertEqual(entry['child_peak']['tokens'], 900)
        self.assertEqual(entry['child_peak']['basis'],
                         'max of 2 child readings; rollout inputTokens including cached input')
        self.assertIn('rollout inputTokens including cached input', entry['child_peak']['basis'])

    def test_stage_complete_child_costs_all_unavailable_record_unavailable_child_peak(self):
        self.assertEqual(self.plan().returncode, 0)
        receipt = self.make_receipt('preflight')
        unavailable = {'basis': 'unavailable', 'last_request': {'basis': 'unavailable'},
                       'reason': 'rollout file gone'}
        first = self.root / 'child-cost-gone.json'
        first.write_text(json.dumps(unavailable))
        second = self.root / 'child-cost-empty.json'
        second.write_text(json.dumps({'basis': 'unavailable', 'last_request': {'basis': 'unavailable'},
                                      'reason': 'no qualifying record'}))
        result = self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', receipt,
                          '--cost', self.cost, '--child-cost', first, '--child-cost', second)
        self.assertEqual(result.returncode, 0, result.stderr)
        entry = self.state()['stages'][0]['costs'][-1]
        self.assertEqual(entry['child_peak'], {'basis': 'unavailable'})

    def test_stage_complete_child_cost_without_last_request_is_rejected_and_keeps_the_ledger(self):
        self.assertEqual(self.plan().returncode, 0)
        receipt = self.make_receipt('preflight')
        child = self.root / 'child-no-reading.json'
        child.write_text(json.dumps({'tokens': 1200, 'basis': 'synthetic child measurement'}))
        before = self.state()
        result = self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', receipt,
                          '--cost', self.cost, '--child-cost', child)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('last_request', result.stderr)
        self.assertEqual(self.state(), before)

    def test_stage_complete_without_child_cost_records_no_child_peak(self):
        # --child-cost is optional: a stage that dispatched no child contexts carries no child_peak.
        self.assertEqual(self.plan().returncode, 0)
        receipt = self.make_receipt('preflight')
        result = self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', receipt,
                          '--cost', self.cost)
        self.assertEqual(result.returncode, 0, result.stderr)
        entry = self.state()['stages'][0]['costs'][-1]
        self.assertEqual(entry['last_request'], COST['last_request'])
        self.assertNotIn('child_peak', entry)

    def test_stage_complete_child_cost_does_not_excuse_missing_cost(self):
        # --child-cost records child readings only; the completing session still passes --cost.
        self.assertEqual(self.plan().returncode, 0)
        receipt = self.make_receipt('preflight')
        child = self.root / 'child-cost-only.json'
        child.write_text(json.dumps({'basis': 'child rollout reading',
                                     'last_request': {'tokens': 400, 'basis': 'rollout inputTokens'}}))
        before = self.state()
        result = self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', receipt,
                          '--child-cost', child)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('last_request', result.stderr)
        self.assertEqual(self.state(), before)

    def test_rule_source_needs_a_positive_integer_max_review_rounds(self):
        # The cap carries no built-in default: a rule source without the number is refused up front.
        for limit in (None, 0, '3'):
            with self.subTest(limit=limit):
                self.record = self.root / ('cap-rule-' + str(limit) + '.json')
                def break_limit(rules):
                    rules.pop('max_review_rounds', None)
                    if limit is not None:
                        rules['max_review_rounds'] = limit
                self.script = self.copied_scripts(break_limit)
                result = self.plan()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('max_review_rounds', result.stderr)
                self.assertFalse(self.record.exists())

    def review_task(self):
        """Intent-review plan with preflight passed and the first observation recorded."""
        self.rounds = 0
        self.assertEqual(self.plan(intent='review').returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        self.assertEqual(self.accept().returncode, 0)

    def reobserve(self):
        """Record a fresh observation; it sends a passed review axis back to needs_verification."""
        self.rounds += 1
        row = self.state()['acceptance']['observations'][0]
        row['observation'] = 'Fixture result observed before review round %d' % self.rounds
        row['evidence'] = [row['evidence'][0]['path']]
        self.assertEqual(self.accept([row]).returncode, 0)

    def stage(self, stage_id):
        return {s['id']: s for s in self.state()['stages']}[stage_id]

    def assert_failure_record(self, stage, status):
        """What every failed completion writes: the stage status, its error and one attempt-history entry
        carrying the same error; the task is blocked exactly when the stage is."""
        self.assertEqual(stage['status'], status)
        self.assertEqual(stage['last_error'], stage['attempt_history'][-1]['error'])
        self.assertEqual(self.state()['status'], 'BLOCKED' if status == 'blocked' else 'IN_PROGRESS')

    def review_round(self):
        """Review a fresh observation on the Standards axis; the result is the completion's."""
        self.reobserve()
        return self.complete('standards', 'code-review', reviewer='reviewer-a')

    def three_review_rounds(self):
        """Standards with three passing rounds: the most the rule source allows."""
        self.review_task()
        for _ in range(3):
            self.assertEqual(self.review_round().returncode, 0)

    def test_review_stage_blocks_at_the_passing_round_cap(self):
        self.three_review_rounds()
        passed = self.stage('standards')
        refused = self.review_round()
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(len(passed['completions']), 3)
        for phrase in ('Review round cap reached for standards', '3 passing rounds',
                       'max_review_rounds 3', 'resume only on the owner instruction'):
            self.assertIn(phrase, refused.stderr)
        stage = self.stage('standards')
        # The refusal sits before receipts are checked and before an attempt is spent.
        for key in ('attempts', 'receipts', 'completions'):
            self.assertEqual(stage.get(key), passed.get(key))
        self.assertEqual(stage['status'], 'blocked')
        self.assert_failure_record(stage, 'blocked')
        # The same failure record as a failed completion, minus the attempt it did not spend.
        self.assertEqual(set(stage['attempt_history'][-1]), {'error', 'at'})
        self.assertIn('owner', stage['last_error'])
        # The stage carries why it is blocked: only this resume restarts the round count.
        self.assertEqual(stage['blocked_by'], 'review_round_cap')
        self.assertEqual(json.loads(self.cli('next', self.record, '--json').stdout)['id'], 'spec-review')
        self.assertTrue(self.table_row(self.cli('next', self.record), 'standards').rstrip().endswith('受阻 |'))
        finish = self.cli('finish', self.record)
        self.assertNotEqual(finish.returncode, 0)
        self.assertIn('stage standards is blocked', finish.stderr)

    def test_adaptation_mismatch_at_the_review_round_cap_is_refused_before_the_cap_records_anything(self):
        # At the cap a mistyped --adaptation is still the refused call, not the cap: the stage is not
        # recorded as blocked and the record stays byte-identical. The agreeing declaration then caps.
        self.three_review_rounds()
        self.reobserve()
        path = self.make_receipt('standards', 'code-review', reviewer='reviewer-a')
        before = self.record.read_bytes()
        refused = self.cli('stage-complete', self.record, '--stage', 'standards', '--receipt', path,
                           '--cost', self.cost, '--adaptation', 'pc-x')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('Adaptation mismatch: completion declares pc-x but receipts carry synthetic pc contract',
                      refused.stderr)
        self.assertNotIn('Review round cap', refused.stderr)
        self.assertEqual(self.record.read_bytes(), before)
        self.assertEqual(self.stage('standards')['status'], 'needs_verification')
        self.assertNotIn('blocked_by', self.stage('standards'))
        capped = self.cli('stage-complete', self.record, '--stage', 'standards', '--receipt', path,
                          '--cost', self.cost, '--adaptation', 'synthetic pc contract')
        self.assertEqual(capped.returncode, 2)
        self.assertIn('Review round cap reached for standards', capped.stderr)
        self.assertEqual(self.stage('standards')['blocked_by'], 'review_round_cap')

    def test_replayed_completion_on_a_passed_capped_review_stage_changes_nothing(self):
        # A review round reviews one fixed tree; replaying its receipt is not another round, so nothing is recorded.
        self.three_review_rounds()
        before = self.state()
        self.assertEqual((self.stage('standards')['status'], len(self.stage('standards')['completions'])), ('passed', 3))
        replay = self.cli('stage-complete', self.record, '--stage', 'standards',
                          '--receipt', self.stage('standards')['receipts'][-1], '--cost', self.cost)
        self.assertNotEqual(replay.returncode, 0)
        for part in ('Review round cap reached for standards', 'already passed', 'no new round'):
            self.assertIn(part, replay.stderr)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.state()['status'], 'IN_PROGRESS')

    def test_replayed_completion_on_a_passed_review_stage_under_the_cap_is_refused(self):
        # The replay refusal must not wait for the cap: a receipt already on a passed
        # review stage is the same round replayed, so it records nothing at any count.
        self.review_task()
        self.assertEqual(self.review_round().returncode, 0)
        stage = self.stage('standards')
        self.assertEqual((stage['status'], len(stage['completions'])), ('passed', 1))
        before = self.record.read_bytes()
        replay = self.cli('stage-complete', self.record, '--stage', 'standards',
                          '--receipt', stage['receipts'][-1], '--cost', self.cost)
        self.assertNotEqual(replay.returncode, 0)
        # Refused with no round recorded: the record stays byte-identical.
        self.assertEqual(self.record.read_bytes(), before)

    def test_a_fresh_receipt_on_a_passed_review_stage_records_a_new_round(self):
        # The refusal is for the same receipt set: a fresh receipt on the same tree is a
        # genuinely new review round and records normally at any round count.
        self.review_task()
        self.assertEqual(self.review_round().returncode, 0)
        result = self.complete('standards', 'code-review', reviewer='reviewer-b')
        self.assertEqual(result.returncode, 0, result.stderr)
        stage = self.stage('standards')
        self.assertEqual((stage['status'], len(stage['completions'])), ('passed', 2))

    def test_an_expired_receipt_on_a_passed_review_stage_hits_receipt_validation(self):
        # Expiry is a receipt problem, not a replay: the new observation demotes the stage
        # before the replay check, so the old receipt fails verification and spends an attempt.
        self.review_task()
        self.assertEqual(self.review_round().returncode, 0)
        expired = self.stage('standards')['receipts'][-1]
        self.reobserve()
        self.assertEqual(self.stage('standards')['status'], 'needs_verification')
        result = self.cli('stage-complete', self.record, '--stage', 'standards',
                          '--receipt', expired, '--cost', self.cost)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Changed acceptance; recheck review/closure inputs', result.stderr)
        self.assertNotIn('replayed completion', result.stderr)
        stage = self.stage('standards')
        self.assertEqual((stage['status'], stage['attempts']), ('needs_verification', 1))
        # A failed completion spends an attempt: its history entry names it, nothing marks the stage blocked.
        self.assert_failure_record(stage, 'needs_verification')
        self.assertEqual(set(stage['attempt_history'][-1]), {'attempt', 'error', 'at'})
        self.assertEqual(stage['attempt_history'][-1]['attempt'], 1)
        self.assertNotIn('blocked_by', stage)

    def test_a_replayed_receipt_on_a_passed_non_review_stage_still_records(self):
        # Only review rounds are bound to one fixed tree: an ordinary stage resubmitting
        # its own receipt stays an ordinary completion.
        self.assertEqual(self.plan().returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        receipt = self.make_receipt('document')
        self.assertEqual(self.cli('stage-complete', self.record, '--stage', 'document',
                                  '--receipt', receipt, '--cost', self.cost).returncode, 0)
        again = self.cli('stage-complete', self.record, '--stage', 'document',
                         '--receipt', receipt, '--cost', self.cost)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual((self.stage('document')['status'], len(self.stage('document')['completions'])), ('passed', 2))

    def test_capped_review_stage_resumes_on_each_owner_instruction_with_a_fresh_round_count(self):
        self.three_review_rounds()
        self.assertNotEqual(self.review_round().returncode, 0)
        self.assertEqual(self.stage('standards')['status'], 'blocked')
        self.assertEqual(self.stage('standards')['blocked_by'], 'review_round_cap')
        instruction = self.root / 'owner-instruction.md'
        instruction.write_text('Owner instructed one more Standards round after the cap.\n')
        blank = self.cli('stage-resume', self.record, '--stage', 'standards', '--reason', '  ',
                         '--proof', instruction)
        self.assertNotEqual(blank.returncode, 0)
        self.assertIn('reason', blank.stderr)
        self.assertEqual(self.stage('standards')['status'], 'blocked')
        resumed = self.cli('stage-resume', self.record, '--stage', 'standards',
                           '--reason', 'Owner instructed one more Standards round', '--proof', instruction)
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        # The three capped rounds stay on record; the new count starts empty, cleared of the marker, costs untouched.
        stage = self.stage('standards')
        self.assertEqual(len(stage['completion_history']), 3)
        self.assertEqual(stage['completions'], [])
        self.assertNotIn('blocked_by', stage)
        self.assertEqual(len(stage['costs']), 3)
        self.assertEqual(stage['attempt_history'][-1]['resume_reason'], 'Owner instructed one more Standards round')
        self.assertEqual(self.state()['status'], 'IN_PROGRESS')
        # The cap refusal left the fourth round dispatched without a result; the fresh count
        # starts by voiding that orphan on the owner instruction, then three pass again.
        self.reobserve()
        orphan = self.dispatch(void_reason='Cap refused the round; owner instructed a fresh count')
        self.assertEqual(orphan.returncode, 0, orphan.stderr)
        settled = self.complete('standards', 'code-review', reviewer='reviewer-a')
        self.assertEqual(settled.returncode, 0, settled.stderr)
        for _ in range(2):
            self.assertEqual(self.review_round().returncode, 0)
        self.assertNotEqual(self.review_round().returncode, 0)
        second = self.cli('stage-resume', self.record, '--stage', 'standards',
                          '--reason', 'Owner instructed a second time', '--proof', instruction)
        # Each cap resume cites the owner instruction; none spends the single fix resume cycle.
        self.assertEqual(second.returncode, 0, second.stderr)
        stage = self.stage('standards')
        self.assertEqual((stage['status'], stage['completions']), ('needs_verification', []))
        self.assertEqual(len(stage['completion_history']), 6)
        self.assertNotIn('resume_cycles', stage)
        self.assertEqual(stage['attempt_history'][-1]['resume_reason'], 'Owner instructed a second time')

    def test_owner_instruction_resumes_a_cap_blocked_stage_after_its_fix_resume_was_spent(self):
        # Spent-attempt recovery by fix and cap recovery by owner instruction are separate:
        # spending the single fix resume must not close the owner path after a later cap.
        self.review_task()
        for _ in range(3):
            self.assertNotEqual(self.complete('standards', 'code-review').returncode, 0)
        self.assertEqual(self.stage('standards')['status'], 'blocked')
        self.assertNotIn('blocked_by', self.stage('standards'))
        fix = self.root / 'reviewer-fix.md'
        fix.write_text('Fixture reviewer dispatch repaired.\n')
        self.assertEqual(self.cli('stage-resume', self.record, '--stage', 'standards',
                                  '--reason', 'Reviewer dispatch repaired', '--proof', fix).returncode, 0)
        for _ in range(3):
            self.assertEqual(self.review_round().returncode, 0)
        self.assertNotEqual(self.review_round().returncode, 0)
        self.assertEqual(self.stage('standards')['blocked_by'], 'review_round_cap')
        instruction = self.root / 'owner-instruction.md'
        instruction.write_text('Owner instructed one more Standards round after the cap.\n')
        resumed = self.cli('stage-resume', self.record, '--stage', 'standards',
                           '--reason', 'Owner instructed one more Standards round after the fix resume',
                           '--proof', instruction)
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        stage = self.stage('standards')
        self.assertEqual(stage['status'], 'needs_verification')
        self.assertNotIn('blocked_by', stage)
        self.assertEqual(stage['completions'], [])
        self.assertEqual(len(stage['completion_history']), 3)

    def test_a_second_fix_resume_after_a_cap_resume_is_refused(self):
        # resume_cycles counts only fix resumes: the cap resume on the owner instruction does
        # not buy a second fix resume once the attempts are spent again.
        self.review_task()
        for _ in range(3):
            self.assertNotEqual(self.complete('standards', 'code-review').returncode, 0)
        fix = self.root / 'reviewer-fix.md'
        fix.write_text('Fixture reviewer dispatch repaired.\n')
        self.assertEqual(self.cli('stage-resume', self.record, '--stage', 'standards',
                                  '--reason', 'Reviewer dispatch repaired', '--proof', fix).returncode, 0)
        for _ in range(3):
            self.assertEqual(self.review_round().returncode, 0)
        self.assertNotEqual(self.review_round().returncode, 0)
        instruction = self.root / 'owner-instruction.md'
        instruction.write_text('Owner instructed one more Standards round after the cap.\n')
        self.assertEqual(self.cli('stage-resume', self.record, '--stage', 'standards',
                                  '--reason', 'Owner instructed one more round', '--proof', instruction).returncode, 0)
        for _ in range(3):
            self.assertNotEqual(self.complete('standards', 'code-review').returncode, 0)
        stage = self.stage('standards')
        self.assertEqual((stage['status'], stage.get('resume_cycles')), ('blocked', 1))
        refused = self.cli('stage-resume', self.record, '--stage', 'standards',
                           '--reason', 'Another reviewer dispatch fix', '--proof', fix)
        self.assertNotEqual(refused.returncode, 0)
        for part in ('single bounded resume cycle', 'owner instruction'):
            self.assertIn(part, refused.stderr)
        self.assertEqual(self.stage('standards')['status'], 'blocked')

    def test_each_consecutive_cap_resumes_once_on_the_owner_instruction(self):
        # Two caps in a row on one stage: each owner-instruction resume restarts the count.
        self.three_review_rounds()
        self.assertNotEqual(self.review_round().returncode, 0)
        instruction = self.root / 'owner-instruction.md'
        instruction.write_text('Owner instructed further Standards rounds after each cap.\n')
        first = self.cli('stage-resume', self.record, '--stage', 'standards',
                         '--reason', 'Owner instructed one more Standards round', '--proof', instruction)
        self.assertEqual(first.returncode, 0, first.stderr)
        # The cap refusal left its round dispatched without a result; void it on the owner instruction.
        self.reobserve()
        orphan = self.dispatch(void_reason='Cap refused the round; owner instructed a fresh count')
        self.assertEqual(orphan.returncode, 0, orphan.stderr)
        settled = self.complete('standards', 'code-review', reviewer='reviewer-a')
        self.assertEqual(settled.returncode, 0, settled.stderr)
        for _ in range(2):
            self.assertEqual(self.review_round().returncode, 0)
        self.assertNotEqual(self.review_round().returncode, 0)
        second = self.cli('stage-resume', self.record, '--stage', 'standards',
                          '--reason', 'Owner instructed a second Standards round', '--proof', instruction)
        self.assertEqual(second.returncode, 0, second.stderr)
        stage = self.stage('standards')
        self.assertEqual(stage['status'], 'needs_verification')
        self.assertNotIn('blocked_by', stage)
        self.assertEqual(stage['completions'], [])
        self.assertEqual(len(stage['completion_history']), 6)

    def test_review_stage_blocked_by_spent_attempts_resumes_without_a_fresh_round_count(self):
        # Two passing rounds, then a reviewer that keeps failing: spent attempts block the stage, not the cap.
        self.review_task()
        for _ in range(2):
            self.assertEqual(self.review_round().returncode, 0)
        for _ in range(3):
            self.assertNotEqual(self.complete('standards', 'code-review').returncode, 0)
        stage = self.stage('standards')
        self.assertEqual((stage['status'], stage['attempts'], len(stage['completions'])), ('blocked', 3, 2))
        self.assertNotIn('blocked_by', stage)
        fix = self.root / 'reviewer-fix.md'
        fix.write_text('Fixture reviewer dispatch repaired.\n')
        resumed = self.cli('stage-resume', self.record, '--stage', 'standards', '--reason', 'Reviewer dispatch repaired',
                           '--proof', fix)
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        # Only the owner instruction after the cap restarts the count; a fix keeps the two rounds on record.
        stage = self.stage('standards')
        self.assertEqual(len(stage['completions']), 2)
        for key in ('completion_history', 'blocked_by'):
            self.assertNotIn(key, stage)
        # The count carries on: the third round passes, the fourth meets the cap.
        self.assertEqual(self.review_round().returncode, 0)
        self.assertNotEqual(self.review_round().returncode, 0)
        stage = self.stage('standards')
        self.assertEqual((len(stage['completions']), stage['status']), (3, 'blocked'))
        self.assertEqual(stage['blocked_by'], 'review_round_cap')

    def test_stages_outside_the_review_axes_keep_completing_past_the_cap(self):
        self.assertEqual(self.plan().returncode, 0)
        facts = self.root / 'facts.json'
        for _ in range(4):
            # A changed input sends a passed preflight back; nothing caps how often that repeats.
            facts.write_text(facts.read_text() + '\n')
            self.assertEqual(self.complete('preflight').returncode, 0)
        self.assertEqual(len(self.stage('preflight')['completions']), 4)
        self.assertEqual(self.stage('preflight')['status'], 'passed')
        # Resuming a stage outside the review axes leaves its rounds where they are.
        for _ in range(3):
            self.assertNotEqual(self.complete('preflight', verification='unknown').returncode, 0)
        self.assertEqual(self.stage('preflight')['status'], 'blocked')
        recovery = self.root / 'recovery.md'
        recovery.write_text('Fixture input repaired.\n')
        resumed = self.cli('stage-resume', self.record, '--stage', 'preflight', '--reason', 'Fixture input repaired',
                           '--proof', recovery)
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        self.assertEqual(len(self.stage('preflight')['completions']), 4)
        for key in ('completion_history', 'blocked_by'):
            self.assertNotIn(key, self.stage('preflight'))

    def test_resume_names_both_ways_a_stage_gets_blocked(self):
        # A stage is blocked by spent attempts or by the review round cap; the refusal names both.
        self.assertEqual(self.plan().returncode, 0)
        refused = self.cli('stage-resume', self.record, '--stage', 'preflight', '--reason', 'Nothing to resume',
                           '--proof', self.root / 'nothing.md')
        self.assertNotEqual(refused.returncode, 0)
        for part in ('Only a blocked stage', 'attempts', 'review round cap'):
            self.assertIn(part, refused.stderr)

    def test_help_text_states_the_mandatory_reading_and_the_owner_cited_resume_reason(self):
        complete = ' '.join(self.cli('stage-complete', '--help').stdout.split())
        self.assertIn('last_request', complete)
        self.assertNotIn('Optional', complete)
        resume = ' '.join(self.cli('stage-resume', '--help').stdout.split())
        for phrase in ('The fix that unblocks the stage; after the review round cap, the owner instruction '
                       '(recorded, not verified)',
                       'File evidencing the fix or the cited owner instruction'):
            self.assertIn(phrase, resume)

    def load_component(self, stage='standards'):
        obligation = self.stage(stage)['required_obligations'][0]
        source = self.root / (obligation + '.md')
        proof = self.root / 'proof.md'
        proof.write_text('Synthetic successful execution and verification trace.\n')
        loaded = self.cli('component-event', self.record, '--stage', stage, '--obligation', obligation,
                          '--mode', 'read', '--source', source, '--proof', proof,
                          '--status', 'success')
        self.assertEqual(loaded.returncode, 0, loaded.stderr)

    def dispatch(self, stage='standards', **options):
        """Dispatch review input on one axis; the dispatch itself is the behavior under test."""
        self.load_component(stage)
        args = ['review-input', self.record, '--stage', stage]
        for key, value in options.items():
            args += ['--' + key.replace('_', '-'), value]
        return self.cli(*args)


    def round_records(self, stage='standards'):
        return self.stage(stage).get('review_rounds')

    def test_review_input_dispatch_appends_one_round_and_prints_the_same_object(self):
        # Dispatching is bookkept on the stage; the printed object stays exactly the review identity.
        self.review_task()
        first = self.dispatch()
        self.assertEqual(first.returncode, 0, first.stderr)
        identity = json.loads(first.stdout)
        self.assertEqual(set(identity), {'task_id', 'stage_id', 'tree', 'acceptance',
                                         'acceptance_revision', 'conditions'})
        rounds = self.round_records()
        self.assertEqual(len(rounds), 1)
        recorded = {key: rounds[0][key] for key in ('tree', 'acceptance', 'acceptance_revision', 'conditions')}
        self.assertEqual(recorded, {key: identity[key] for key in recorded})
        self.assertIsNone(rounds[0]['outcome'])
        self.assertIn('at', rounds[0])
        # Only the two review axes carry dispatch records.
        self.assertNotIn('review_rounds', self.stage('preflight'))
        self.assertNotIn('review_rounds', self.stage('spec-review'))

    def test_redispatch_with_the_same_identity_waits_for_the_result(self):
        # The dispatched round is still pending, so the same identity prints the object
        # again but adds no second round; the round info goes to stderr.
        self.review_task()
        first = self.dispatch()
        again = self.dispatch()
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(again.stdout, first.stdout)
        self.assertIn('awaiting', again.stderr)
        rounds = self.round_records()
        self.assertEqual(len(rounds), 1)
        self.assertIsNone(rounds[0]['outcome'])

    def test_redispatch_with_a_new_identity_while_pending_is_refused_unchanged(self):
        # A pending round must get its result first; a different identity is refused
        # with the way out named, and the record stays byte-identical.
        self.review_task()
        self.dispatch()
        self.reobserve()
        self.load_component()
        before = self.record.read_bytes()
        refused = self.cli('review-input', self.record, '--stage', 'standards')
        self.assertNotEqual(refused.returncode, 0)
        for part in ('round 1', 'no result', 'stage-complete', '--void-reason'):
            self.assertIn(part, refused.stderr)
        self.assertEqual(self.record.read_bytes(), before)

    def test_void_reason_voids_the_pending_round_and_appends_a_new_one(self):
        self.review_task()
        self.dispatch()
        self.reobserve()
        voided = self.dispatch(void_reason='Reviewer context was lost before reporting')
        self.assertEqual(voided.returncode, 0, voided.stderr)
        first, second = self.round_records()
        self.assertEqual(first['outcome']['status'], 'voided')
        self.assertEqual(first['outcome']['reason'], 'Reviewer context was lost before reporting')
        self.assertIn('at', first['outcome'])
        self.assertIsNone(second['outcome'])
        # Voiding needs a pending round: with every round settled it is refused.
        self.complete('standards', 'code-review', reviewer='reviewer-a')
        nothing_to_void = self.dispatch(void_reason='Nothing pending anymore')
        self.assertNotEqual(nothing_to_void.returncode, 0)
        self.assertIn('No result-less review round to void', nothing_to_void.stderr)

    def test_a_passed_review_round_registers_outcome_and_finding_counts(self):
        # Completing the stage settles the pending round as passed and counts the
        # report findings; the latest completion carries the same counts.
        self.review_task()
        result = self.complete('standards', 'code-review', reviewer='reviewer-a',
                               review_details={'findings': [{'severity': 'suggestion'},
                                                            {'severity': 'suggestion'},
                                                            {'severity': 'note'}]})
        self.assertEqual(result.returncode, 0, result.stderr)
        outcome = self.round_records()[0]['outcome']
        self.assertEqual((outcome['status'], outcome['blocking'], outcome['suggestion']), ('passed', 0, 2))
        self.assertIn('at', outcome)
        completion = self.stage('standards')['completions'][-1]
        self.assertEqual((completion['blocking'], completion['suggestion']), (0, 2))
        # A report without a findings list records no counts at all.
        self.reobserve()
        second = self.complete('standards', 'code-review', reviewer='reviewer-a')
        self.assertEqual(second.returncode, 0, second.stderr)
        plain = self.round_records()[-1]['outcome']
        self.assertEqual(plain['status'], 'passed')
        self.assertNotIn('blocking', plain)
        self.assertNotIn('suggestion', self.stage('standards')['completions'][-1])

    def test_a_failing_verdict_registers_the_round_as_failed(self):
        # The report binds the current inputs and the reviewer matches, so the pending
        # round settles as failed with its counts; the completion itself is refused.
        self.review_task()
        failed = self.complete('standards', 'code-review', reviewer='reviewer-a',
                               review_details={'verdict': 'fail',
                                               'findings': [{'severity': 'blocking'},
                                                            {'severity': 'suggestion'}]})
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn('failing verdict', failed.stderr)
        outcome = self.round_records()[0]['outcome']
        self.assertEqual((outcome['status'], outcome['blocking'], outcome['suggestion']), ('failed', 1, 1))
        self.assertEqual(self.stage('standards')['status'], 'needs_verification')
        # A refusal from another cause leaves the dispatched round pending.
        self.reobserve()
        mismatch = self.complete('standards', 'code-review', reviewer='reviewer-a',
                                 review_details={'reviewer_id': 'someone-else'})
        self.assertNotEqual(mismatch.returncode, 0)
        self.assertIn('matching reviewer identity', mismatch.stderr)
        self.assertIsNone(self.round_records()[-1]['outcome'])

    def test_a_passing_verdict_with_blocking_findings_is_refused(self):
        self.review_task()
        refused = self.complete('standards', 'code-review', reviewer='reviewer-a',
                                review_details={'findings': [{'severity': 'blocking'},
                                                             {'severity': 'suggestion'}]})
        self.assertNotEqual(refused.returncode, 0)
        for part in ('blocking', 'necessary findings', 'pass'):
            self.assertIn(part, refused.stderr)
        # Not a failed round: the report shape itself is contradictory, so the round stays pending.
        self.assertIsNone(self.round_records()[0]['outcome'])
        self.assertEqual(self.stage('standards')['status'], 'needs_verification')

    def test_a_legacy_ledger_without_dispatch_records_completes_as_before(self):
        # Old records predate dispatch bookkeeping; completing their review stages changes nothing about that.
        self.review_task()
        receipt = self.make_receipt('standards', 'code-review', reviewer='reviewer-a')
        legacy = self.state()
        for stage in legacy['stages']:
            stage.pop('review_rounds', None)
        self.record.write_text(json.dumps(legacy))
        result = self.cli('stage-complete', self.record, '--stage', 'standards',
                          '--receipt', receipt, '--cost', self.cost)
        self.assertEqual(result.returncode, 0, result.stderr)
        stage = self.stage('standards')
        self.assertEqual(stage['status'], 'passed')
        self.assertNotIn('review_rounds', stage)
        self.assertEqual(list(self.stage('standards')['completions'][-1]), ['at'])

    def test_view_lists_round_counts_and_the_clean_round_line(self):
        # Each review stage row is followed by its round counts; once both axes pass on
        # the same tree with zero necessary findings, the clean-round line closes the table.
        self.review_task()
        failed = self.complete('standards', 'code-review', reviewer='reviewer-a',
                               review_details={'verdict': 'fail', 'findings': [{'severity': 'blocking'}]})
        self.assertNotEqual(failed.returncode, 0)
        table = self.cli('next', self.record)
        self.assertIn('standards 评审轮：派发 1，通过 0，失败 1，作废 0，无结果 0', table.stdout)
        self.assertIn('spec-review 评审轮：派发 0，通过 0，失败 0，作废 0，无结果 0', table.stdout)
        self.assertNotIn('干净轮', table.stdout)
        self.complete('standards', 'code-review', reviewer='reviewer-a',
                      review_details={'findings': [{'severity': 'suggestion'}]})
        self.dispatch('spec-review')
        pending = self.cli('next', self.record)
        self.assertIn('spec-review 评审轮：派发 1，通过 0，失败 0，作废 0，无结果 1', pending.stdout)
        self.assertNotIn('干净轮', pending.stdout)
        self.complete('spec-review', 'code-review', reviewer='reviewer-b')
        clean = self.cli('next', self.record)
        self.assertIn('standards 评审轮：派发 2，通过 1，失败 1，作废 0，无结果 0', clean.stdout)
        self.assertIn('spec-review 评审轮：派发 1，通过 1，失败 0，作废 0，无结果 0', clean.stdout)
        self.assertIn('干净轮已登记，评审到此为止，建议项记后续事项', clean.stdout)

    def assert_interrogate_optional_wiring(self, stage):
        """Production-rule verify slot: interrogate is the sole component and it is optional."""
        self.assertEqual(stage['components'], ['interrogate'])
        self.assertEqual(stage['required_obligations'], [])
        self.assertEqual(stage['optional_obligations'], ['interrogate'])

    def test_default_ruleset_keeps_components_required_except_verify(self):
        # The production rule set wires exactly one optional component (interrogate on
        # verify); every other stage keeps all components required, as before.
        result = self.plan(behavior_change=True, ui=True, react=True, interaction=True,
                           nontrivial=True, unfamiliar_api=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        stages = self.state()['stages']
        self.assertTrue(stages)
        for stage in stages:
            if stage['id'] == 'verify':
                self.assert_interrogate_optional_wiring(stage)
            else:
                self.assertEqual(stage['required_obligations'], stage['components'])
                self.assertEqual(stage['optional_obligations'], [])

    def test_verify_optional_interrogate_slot_from_production_rules(self):
        # Production rules wire interrogate as verify's optional obligation: the slot
        # shows up in plan/next, and skipping it opens no obligation gap.
        self.assertEqual(self.plan().returncode, 0)
        verify = {s['id']: s for s in self.state()['stages']}['verify']
        self.assert_interrogate_optional_wiring(verify)
        self.assertEqual(self.complete('preflight').returncode, 0)
        self.assertEqual(self.complete('document').returncode, 0)
        result = self.cli('next', self.record, '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['id'], 'verify')
        self.assertEqual(json.loads(result.stdout)['optional_obligations'], ['interrogate'])
        # An output receipt alone completes verify: no interrogate receipt blocks nothing.
        self.assertEqual(self.complete('verify').returncode, 0)
        self.assertEqual({s['id']: s for s in self.state()['stages']}['verify']['status'], 'passed')


    def copied_scripts(self, edit):
        """Copied scripts whose rule set `edit` changes in place; production rule bytes stay untouched."""
        scripts = Path(tempfile.mkdtemp(prefix='copied-rules-', dir=self.root)) / 'scripts'
        shutil.copytree(SCRIPT.parent, scripts, ignore=shutil.ignore_patterns('__pycache__'))
        rules = json.loads((scripts / 'workflow_rules.json').read_text())
        edit(rules)
        (scripts / 'workflow_rules.json').write_text(json.dumps(rules, ensure_ascii=False, indent=2) + '\n')
        return scripts / 'evidence.py'

    def optional_scripts(self, stage_id='research', required=('research', 'diagnosing-bugs'), optional=('grilling',)):
        """Copied rule set declaring optional components on a stage; production rule bytes stay untouched."""
        def declare_optional(rules):
            stage = next(s for s in rules['stages'] if s['id'] == stage_id)
            stage['components'] = list(required) + list(optional)
            stage['optional_components'] = list(optional)
            # The declared mapping follows the components the copied rule names; plan refuses a
            # rule source whose obligations disagree with them.
            stage['obligations'] = [{'id': 'output', 'type': 'output', 'required': True}] * (not required) + [
                {'id': component, 'type': 'component', 'required': component not in optional,
                 'source': 'component_sources.' + component} for component in stage['components']]
        return self.copied_scripts(declare_optional)

    def plan_optional_research(self):
        self.script = self.optional_scripts()
        self.assertEqual(self.plan(unfamiliar_api=True).returncode, 0)
        research = {s['id']: s for s in self.state()['stages']}['research']
        self.assertEqual(research['components'], ['research', 'diagnosing-bugs', 'grilling'])
        self.assertEqual(research['required_obligations'], ['research', 'diagnosing-bugs'])
        self.assertEqual(research['optional_obligations'], ['grilling'])
        self.assertEqual(self.complete('preflight').returncode, 0)

    def test_optional_component_absence_leaves_no_obligation_gap(self):
        # Not executing an optional component is a valid outcome; it opens no receipt gap.
        self.plan_optional_research()
        result = self.cli('stage-complete', self.record, '--stage', 'research',
                          '--receipt', self.make_receipt('research', 'research'),
                          '--receipt', self.make_receipt('research', 'diagnosing-bugs'), '--cost', self.cost)
        self.assertEqual(result.returncode, 0, result.stderr)
        research = {s['id']: s for s in self.state()['stages']}['research']
        self.assertEqual(research['status'], 'passed')

    def test_optional_component_receipt_passes_full_verification(self):
        self.plan_optional_research()
        result = self.cli('stage-complete', self.record, '--stage', 'research',
                          '--receipt', self.make_receipt('research', 'research'),
                          '--receipt', self.make_receipt('research', 'diagnosing-bugs'),
                          '--receipt', self.make_receipt('research', 'grilling'), '--cost', self.cost)
        self.assertEqual(result.returncode, 0, result.stderr)
        research = {s['id']: s for s in self.state()['stages']}['research']
        self.assertEqual(research['status'], 'passed')

    def test_missing_required_receipt_still_rejected_alongside_optional(self):
        self.plan_optional_research()
        for missing in ('research', 'diagnosing-bugs'):
            with self.subTest(missing=missing):
                present = [o for o in ('research', 'diagnosing-bugs') if o != missing]
                result = self.cli('stage-complete', self.record, '--stage', 'research',
                                  '--receipt', self.make_receipt('research', present[0]),
                                  '--receipt', self.make_receipt('research', 'grilling'), '--cost', self.cost)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('obligation set mismatch', result.stderr)
                research = {s['id']: s for s in self.state()['stages']}['research']
                self.assertNotEqual(research['status'], 'passed')

    def test_receipt_outside_declared_obligations_is_rejected(self):
        self.plan_optional_research()
        stranger = self.make_receipt('research', 'grilling')
        value = json.loads(stranger.read_text())
        value['obligation_id'] = 'tdd'
        stranger.write_text(json.dumps(value))
        result = self.cli('stage-complete', self.record, '--stage', 'research',
                          '--receipt', self.make_receipt('research', 'research'),
                          '--receipt', self.make_receipt('research', 'diagnosing-bugs'),
                          '--receipt', stranger, '--cost', self.cost)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Unexpected obligation', result.stderr)

    def test_duplicate_optional_receipt_is_rejected(self):
        self.plan_optional_research()
        result = self.cli('stage-complete', self.record, '--stage', 'research',
                          '--receipt', self.make_receipt('research', 'research'),
                          '--receipt', self.make_receipt('research', 'diagnosing-bugs'),
                          '--receipt', self.make_receipt('research', 'grilling'),
                          '--receipt', self.make_receipt('research', 'grilling'), '--cost', self.cost)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('obligation set mismatch', result.stderr)

    def test_degraded_optional_receipt_satisfies_no_obligation(self):
        # Skipping an optional component means no receipt at all; a degraded receipt satisfies nothing.
        self.plan_optional_research()
        result = self.cli('stage-complete', self.record, '--stage', 'research',
                          '--receipt', self.make_receipt('research', 'research'),
                          '--receipt', self.make_receipt('research', 'diagnosing-bugs'),
                          '--receipt', self.make_receipt('research', 'grilling', mode='degraded'), '--cost', self.cost)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Degraded', result.stderr)
        research = {s['id']: s for s in self.state()['stages']}['research']
        self.assertNotEqual(research['status'], 'passed')

    def test_optional_receipt_supports_manual_events_and_refile(self):
        # The optional obligation stays usable through component-event and receipt-refile.
        self.plan_optional_research()
        grilling = self.make_receipt('research', 'grilling')
        result = self.cli('stage-complete', self.record, '--stage', 'research',
                          '--receipt', self.make_receipt('research', 'research'),
                          '--receipt', self.make_receipt('research', 'diagnosing-bugs'),
                          '--receipt', grilling, '--cost', self.cost)
        self.assertEqual(result.returncode, 0, result.stderr)
        facts = self.root / 'facts.json'
        facts.write_text(facts.read_text() + '\n')
        self.assertEqual(self.cli('next', self.record, '--json').returncode, 0)
        research = {s['id']: s for s in self.state()['stages']}['research']
        self.assertEqual(research['status'], 'needs_verification')
        refiled = self.root / 'grilling-refiled.json'
        recheck = self.root / 'grilling-refile-check'
        self.assertEqual(self.cli('run', '--out', recheck, '--', sys.executable, '-c',
                                  'print("fixture")').returncode, 0)
        result = self.cli('receipt-refile', self.record, '--receipt', grilling, '--stage', 'research',
                          '--reason', 'fixture whitespace drift only',
                          '--check', recheck / 'result.json', '--out', refiled)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(refiled.read_text())['obligation_id'], 'grilling')

    def plan_optional_verify(self):
        """Verify stage wired like the planned interrogate hosting: optional-only components."""
        self.script = self.optional_scripts(stage_id='verify', required=(), optional=('interrogate',))
        self.assertEqual(self.plan(extra_sources=('interrogate',)).returncode, 0)
        verify = {s['id']: s for s in self.state()['stages']}['verify']
        self.assertEqual(verify['required_obligations'], [])
        self.assertEqual(verify['optional_obligations'], ['interrogate'])
        for stage in ('preflight', 'document'):
            self.assertEqual(self.complete(stage).returncode, 0)
        return verify

    def test_finish_verifies_task_with_optional_verify_participation_end_to_end(self):
        # Optional participation enters through explicit registration (component-event) and a
        # verify-stage optional receipt; the executed receipt keeps full verification.
        self.plan_optional_verify()
        output = self.make_receipt('verify', 'output')
        optional = self.make_receipt('verify', 'interrogate')
        # Executing an optional component means a complete receipt, captured checks included.
        self.assertTrue(json.loads(optional.read_text())['checks'])
        event = json.loads(Path(json.loads(optional.read_text())['observed_event_ref']['path']).read_text())
        self.assertEqual((event['component'], event['stage_id']), ('interrogate', 'verify'))
        result = self.cli('stage-complete', self.record, '--stage', 'verify',
                          '--receipt', output, '--receipt', optional, '--cost', self.cost)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.complete('close').returncode, 0)
        self.assertEqual(self.cli('finish', self.record).returncode, 0)
        self.assertEqual(self.state()['status'], 'VERIFIED')

    def test_degraded_optional_receipt_satisfies_nothing_but_absence_finishes(self):
        # Both calibers at once: a stage-level degraded receipt is rejected even for an optional
        # obligation (component-level degraded registration with a reason is the separate
        # validate-layer trace), while leaving the optional obligation unexecuted — no receipt
        # at all — opens no gap and finishes.
        self.plan_optional_verify()
        output = self.make_receipt('verify', 'output')
        degraded = self.make_receipt('verify', 'interrogate', mode='degraded')
        result = self.cli('stage-complete', self.record, '--stage', 'verify',
                          '--receipt', output, '--receipt', degraded, '--cost', self.cost)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Degraded', result.stderr)
        verify = {s['id']: s for s in self.state()['stages']}['verify']
        self.assertNotEqual(verify['status'], 'passed')
        self.assertNotEqual(self.cli('finish', self.record).returncode, 0)
        # Skipping the optional component is the valid path: required coverage alone passes.
        passed = self.cli('stage-complete', self.record, '--stage', 'verify', '--receipt', output, '--cost', self.cost)
        self.assertEqual(passed.returncode, 0, passed.stderr)
        self.assertEqual(self.complete('close').returncode, 0)
        self.assertEqual(self.cli('finish', self.record).returncode, 0)
        self.assertEqual(self.state()['status'], 'VERIFIED')

    def test_optional_receipt_without_adaptation_keeps_finish_open(self):
        # The finish layer still checks every registered component receipt for an adaptation;
        # optional obligations get no lighter treatment.
        self.plan_optional_verify()
        output = self.make_receipt('verify', 'output')
        broken = self.make_receipt('verify', 'interrogate')
        value = json.loads(broken.read_text())
        value['adaptation'] = ''
        broken.write_text(json.dumps(value))
        result = self.cli('stage-complete', self.record, '--stage', 'verify',
                          '--receipt', output, '--receipt', broken, '--cost', self.cost)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('adaptation is required', result.stderr)
        finish = self.cli('finish', self.record)
        self.assertNotEqual(finish.returncode, 0)
        self.assertIn('verify', finish.stderr)
        self.assertNotEqual(self.state()['status'], 'VERIFIED')

    def test_finish_conditions_unchanged_for_tasks_without_optional_participation(self):
        # The production rule set declares exactly one optional component (interrogate on
        # verify); this run files no optional receipt, and the finish gate behaves as
        # before: incomplete tasks are rejected with their missing stages named.
        self.assertEqual(self.plan(behavior_change=True).returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        early = self.cli('finish', self.record)
        self.assertNotEqual(early.returncode, 0)
        self.assertIn('implement', early.stderr)
        self.assertIn('Degraded', self.complete('implement', 'tdd', mode='degraded').stderr)
        self.assertEqual(self.complete('implement', 'tdd').returncode, 0)
        for stage in ('verify', 'close'):
            self.assertEqual(self.complete(stage).returncode, 0)
        self.assertEqual(self.cli('finish', self.record).returncode, 0)
        self.assertEqual(self.state()['status'], 'VERIFIED')


if __name__ == '__main__':
    unittest.main()
