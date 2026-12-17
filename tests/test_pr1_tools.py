"""PR-1 (item 140): dependency binding, obligation mapping, CLI/doc alignment, receipt provenance,
the lightweight criteria and the read-only capability pre-check. Synthetic repositories only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'
SCRIPT = SCRIPTS / 'evidence.py'
# Rules hash of the released 0.7.2 rules; records bound to it stay readable.
LEGACY_RULES_HASH = 'a0f9a2f40e4db15ae2e4cefea5b75dd6da98f19901123d6d2d2bc2ee026c88ad'
COST = {'basis': 'synthetic fixture measurement',
        'last_request': {'tokens': 200, 'basis': 'synthetic last request'}}
DOCS = ('WORKFLOW.md', 'ROUTING.md', 'ADAPTERS.md', 'docs/TOOLS.md', 'docs/EXECUTION.md', 'docs/ZCODE.md')


def subparsers():
    sys.path.insert(0, str(SCRIPTS))
    import evidence
    import workflow
    parser = argparse.ArgumentParser(prog='evidence.py')
    sub = parser.add_subparsers(dest='command', required=True)
    evidence.add_evidence_parsers(sub, workflow)
    return sub


class Pr1ToolTests(unittest.TestCase):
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
        self.cost = self.root / 'cost.json'
        self.cost.write_text(json.dumps(COST))
        self.proof = self.root / 'proof.md'
        self.proof.write_text('Synthetic execution trace: red then green runs.\n')
        self.contract = self.root / 'acceptance.md'
        self.contract.write_text('Local fixture behavior must be checked.\n')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args]).decode().strip()

    def cli(self, *args):
        return subprocess.run([sys.executable, str(self.script), *map(str, args)], cwd=self.repo,
                              capture_output=True, text=True)

    def facts_path(self, features=None, sources=('tdd', 'code-review'), missing=()):
        features = {'behavior_change': True} if features is None else features
        facts = {'intent': {'value': 'implement', 'evidence': 'synthetic user request'}}
        facts.update({k: {'value': v, 'evidence': 'synthetic fixture contract'} for k, v in features.items()})
        paths = {}
        for name in sources:
            source = self.root / name / 'SKILL.md'
            source.parent.mkdir(exist_ok=True)
            if name not in missing:
                source.write_text('Synthetic ' + name + ' source.\n')
            paths[name] = str(source)
        path = self.root / ('facts-' + str(len(list(self.root.glob('facts-*.json')))) + '.json')
        path.write_text(json.dumps({
            'component_sources': paths, 'task_id': 'fixture-task', 'goal': 'Exercise public contract',
            'facts': facts, 'max_attempts': 3,
            'conditions': [{'id': 'local', 'source': str(self.contract), 'locator': 'line 1',
                            'requirement': 'Local fixture behavior must be checked.',
                            'target': 'local fixture'}]}))
        return path

    def plan(self, features=None, sources=('tdd', 'code-review'), missing=()):
        self.facts = self.facts_path(features, sources, missing)
        return self.cli('plan', '--facts', self.facts, '--record', self.record)

    def state(self):
        return json.loads(self.record.read_text())

    def stage(self, name):
        return next(s for s in self.state()['stages'] if s['id'] == name)

    def receipt(self, stage, out, *extra, obligation='output'):
        return self.cli('stage-receipt', self.record, '--stage', stage, '--obligation', obligation,
                        '--mode', 'read', '--verification', 'pass', '--adaptation', 'pc-0.3',
                        '--artifact', self.proof, '--out', out, *extra)

    def complete(self, stage, out, *extra):
        return self.cli('stage-complete', self.record, '--stage', stage, '--receipt', out,
                        '--cost', self.cost, *extra)

    def run_check(self, name, code='print("checked")'):
        out = self.root / name
        self.assertEqual(self.cli('run', '--out', out, '--', sys.executable, '-c', code).returncode, 0)
        return out / 'result.json'

    def light_declares(self):
        return [item for name in ('no-formal-decision', 'no-nontrivial-design', 'no-risk-trigger',
                                  'single-work-unit') for item in ('--declare', name)]

    # ③ CLI alignment
    def test_stage_complete_accepts_matching_adaptation_and_rejects_mismatch(self):
        self.assertEqual(self.plan().returncode, 0)
        out = self.root / 'preflight-1.json'
        self.assertEqual(self.receipt('preflight', out, '--input', self.repo / 'app.txt').returncode, 0)
        mismatch = self.complete('preflight', out, '--adaptation', 'other-1')
        self.assertEqual(mismatch.returncode, 2)
        self.assertIn('Adaptation', mismatch.stderr)
        matched = self.complete('preflight', out, '--adaptation', 'pc-0.3')
        self.assertEqual(matched.returncode, 0, matched.stderr)
        self.assertEqual(self.stage('preflight')['completions'][-1]['adaptation'], 'pc-0.3')

    def test_documented_commands_and_options_exist_in_the_cli(self):
        sub = subparsers()
        commands = set(sub.choices)
        pattern = re.compile(r'^\s*python3 scripts/evidence\.py ([a-z][a-z-]*)(.*)$')
        for doc in DOCS:
            for line in (ROOT / doc).read_text(encoding='utf-8').splitlines():
                match = pattern.match(line)
                if not match:
                    continue
                command, rest = match.groups()
                self.assertIn(command, commands, doc + ': ' + line)
                options = {text for action in sub.choices[command]._actions for text in action.option_strings}
                for option in re.findall(r'(?<![\w-])(--[a-z][a-z-]*)', rest):
                    self.assertIn(option, options, doc + ': ' + line)

    # ② obligation mapping
    def test_rules_map_each_stage_to_typed_obligations_with_a_unique_source(self):
        rules = json.loads((SCRIPTS / 'workflow_rules.json').read_text())
        for rule in rules['stages']:
            ids = [o['id'] for o in rule['obligations']]
            self.assertEqual(len(ids), len(set(ids)), rule['id'])
            for obligation in rule['obligations']:
                self.assertIn(obligation['type'], ('component', 'output'), rule['id'])
                self.assertIs(type(obligation['required']), bool, rule['id'])
                if obligation['type'] == 'component':
                    self.assertEqual(obligation['source'], 'component_sources.' + obligation['id'], rule['id'])
            self.assertEqual([o['id'] for o in rule['obligations'] if o['type'] == 'component'],
                             rule['components'], rule['id'])
        verify = next(r for r in rules['stages'] if r['id'] == 'verify')
        self.assertEqual([(o['id'], o['type'], o['required']) for o in verify['obligations']],
                         [('output', 'output', True), ('interrogate', 'component', False)])
        self.assertEqual(self.plan(sources=('tdd', 'code-review', 'interrogate'),
                                   missing=('tdd',)).returncode, 0)
        verify = self.stage('verify')
        self.assertEqual((verify['required_obligations'], verify['optional_obligations']), ([], ['interrogate']))
        self.assertEqual([o['id'] for o in verify['obligations']], ['output', 'interrogate'])
        view = self.cli('next', self.record).stdout
        self.assertIn('verify', view)
        self.assertIn('tdd 必需来源缺失', view)

    def test_uninstalled_optional_component_is_unavailable_and_keeps_the_output_receipt(self):
        self.assertEqual(self.plan(features={'behavior_change': False}, sources=('interrogate',),
                                   missing=('interrogate',)).returncode, 0)
        view = self.cli('next', self.record).stdout
        self.assertIn('interrogate 不可用', view)
        self.assertNotIn('必需来源缺失', view)
        for stage in ('preflight', 'document', 'verify'):
            out = self.root / (stage + '-1.json')
            extra = ['--input', self.repo / 'app.txt']
            if stage == 'verify':
                extra += ['--check', self.run_check('check-verify')]
            result = self.receipt(stage, out, *extra)
            self.assertEqual(result.returncode, 0, result.stderr)
            done = self.complete(stage, out)
            self.assertEqual(done.returncode, 0, done.stderr)

    # ⑥ read-only capability pre-check
    def test_doctor_blocks_missing_required_sources_and_caches_unchanged_fingerprints(self):
        skills = self.root / 'skills'
        registered = {'code-review': str(skills / 'code-review' / 'SKILL.md')}
        (skills / 'code-review').mkdir(parents=True)
        (skills / registered['code-review'].split('/')[-2] / 'SKILL.md').write_text('Synthetic code-review source.\n')
        facts = self.facts_path(sources=())
        value = json.loads(facts.read_text())
        value['component_sources'] = registered
        facts.write_text(json.dumps(value))
        cache = self.root / 'cache'
        blocked = self.cli('doctor', '--facts', facts, '--skills-dir', skills, '--cache-dir', cache)
        self.assertEqual(blocked.returncode, 2, blocked.stdout)
        self.assertIn('BLOCKED', blocked.stdout)
        self.assertIn('tdd required unavailable', blocked.stdout)
        self.assertIn('interrogate optional unavailable', blocked.stdout)
        (skills / 'tdd').mkdir()
        (skills / 'tdd' / 'SKILL.md').write_text('Synthetic tdd source.\n')
        first = self.cli('doctor', '--facts', facts, '--skills-dir', skills, '--cache-dir', cache)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertIn('interrogate optional unavailable', first.stdout)
        second = self.cli('doctor', '--facts', facts, '--skills-dir', skills, '--cache-dir', cache, '--json')
        report = json.loads(second.stdout)
        self.assertEqual((report['cache']['hit'], report['cache']['miss']), (2, 0))
        self.assertEqual(report['components']['tdd']['sha256'],
                         __import__('hashlib').sha256(b'Synthetic tdd source.\n').hexdigest())
        # A ledger is read, never rewritten; a registered path that is gone while a canonical
        # copy exists (the ~/.zcode/skills vs ~/.agents/skills case) blocks with that pointer.
        self.assertEqual(self.plan(missing=('tdd',)).returncode, 0)
        raw = self.record.read_bytes()
        from_record = self.cli('doctor', '--record', self.record, '--skills-dir', skills, '--cache-dir', cache)
        self.assertEqual(from_record.returncode, 2)
        self.assertIn('BLOCKED', from_record.stdout)
        self.assertIn('re-register', from_record.stdout)
        self.assertEqual(self.record.read_bytes(), raw)
        self.assertEqual(json.loads(self.cli('doctor', '--record', self.record, '--skills-dir', skills,
                                             '--cache-dir', cache, '--json').stdout)['blocked'], ['tdd'])

    # ① dependency binding
    def test_preflight_binds_enumerated_dependencies_not_the_implementation_tree(self):
        self.assertEqual(self.plan().returncode, 0)
        contract = self.repo / 'AGENTS.md'
        contract.write_text('# fixture contract\n')
        out = self.root / 'preflight-1.json'
        self.assertEqual(self.receipt('preflight', out, '--input', contract).returncode, 0)
        done = self.complete('preflight', out)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn('tree', json.loads(out.read_text())['input_identity'])
        (self.repo / 'feature.py').write_text('print("pure implementation")\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'implement')
        self.assertEqual(self.cli('next', self.record).returncode, 0)
        self.assertEqual(self.stage('preflight')['status'], 'passed')
        contract.write_text('# fixture contract changed\n')
        self.assertEqual(self.cli('next', self.record).returncode, 0)
        self.assertEqual(self.stage('preflight')['status'], 'needs_verification')

    def test_preflight_without_enumerable_dependencies_still_binds_the_tree(self):
        self.assertEqual(self.plan().returncode, 0)
        out = self.root / 'preflight-1.json'
        self.assertEqual(self.receipt('preflight', out).returncode, 0)
        self.assertEqual(self.complete('preflight', out).returncode, 0)
        self.assertIn('tree', json.loads(out.read_text())['input_identity'])
        (self.repo / 'feature.py').write_text('print("pure implementation")\n')
        self.assertEqual(self.cli('next', self.record).returncode, 0)
        self.assertEqual(self.stage('preflight')['status'], 'needs_verification')

    def test_dependency_identity_survives_new_commits_but_not_rewritten_baseline_or_tool(self):
        tool = self.root / 'tool'
        shutil.copytree(SCRIPTS, tool / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
        self.script = tool / 'scripts' / 'evidence.py'
        self.assertEqual(self.plan().returncode, 0)
        out = self.root / 'preflight-1.json'
        self.assertEqual(self.receipt('preflight', out, '--input', self.repo / 'app.txt').returncode, 0)
        self.assertEqual(self.complete('preflight', out).returncode, 0)
        base = json.loads(out.read_text())['input_identity']['base']
        self.assertEqual(base, self.git('rev-parse', 'HEAD'))
        (self.repo / 'feature.py').write_text('print("pure implementation")\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'implement')
        self.assertEqual(self.cli('next', self.record).returncode, 0)
        self.assertEqual(self.stage('preflight')['status'], 'passed')
        self.git('reset', '-q', '--hard', base)
        self.git('commit', '-q', '--amend', '-m', 'rewritten baseline')
        self.assertEqual(self.cli('next', self.record).returncode, 0)
        self.assertIn('Baseline', ' '.join(self.stage('preflight')['invalidated_reason']))
        out2 = self.root / 'preflight-2.json'
        self.assertEqual(self.receipt('preflight', out2, '--input', self.repo / 'app.txt').returncode, 0)
        self.assertEqual(self.complete('preflight', out2).returncode, 0, 'second completion')
        with (tool / 'scripts' / 'workflow.py').open('a') as handle:
            handle.write('\n# upgraded tool\n')
        self.assertEqual(self.cli('next', self.record).returncode, 0)
        self.assertIn('tool', ' '.join(self.stage('preflight')['invalidated_reason']))

    def test_receipt_refile_needs_provable_input_equivalence(self):
        self.assertEqual(self.plan().returncode, 0)
        out = self.root / 'preflight-1.json'
        self.assertEqual(self.receipt('preflight', out, '--input', self.repo / 'app.txt').returncode, 0)
        self.assertEqual(self.complete('preflight', out).returncode, 0)
        (self.repo / 'app.txt').write_text('reflowed fixture\n')
        self.assertEqual(self.cli('next', self.record).returncode, 0)
        refused_path = self.root / 'refused.json'
        refused = self.cli('receipt-refile', self.record, '--receipt', out, '--stage', 'preflight',
                           '--reason', 'trust me, semantics unchanged', '--out', refused_path)
        self.assertEqual(refused.returncode, 2)
        self.assertIn('equivalence', refused.stderr)
        self.assertFalse(refused_path.exists())
        # A claim alone stays unproven even for whitespace-only drift: hashes cannot show it.
        (self.repo / 'app.txt').write_text('fixture\n\n')
        drift = self.cli('receipt-refile', self.record, '--receipt', out, '--stage', 'preflight',
                         '--reason', 'blank line only', '--out', self.root / 'drifted.json')
        self.assertEqual(drift.returncode, 2)
        self.assertIn('equivalence', drift.stderr)
        # A passing check that ran on the current bytes is the proof.
        (self.repo / 'app.txt').write_text('reflowed fixture\n')
        self.assertEqual(self.cli('next', self.record).returncode, 0)
        self.run_check('check-stale')
        (self.repo / 'app.txt').write_text('reflowed again\n')
        stale = self.cli('receipt-refile', self.record, '--receipt', out, '--stage', 'preflight',
                         '--reason', 'stale check', '--check', self.root / 'check-stale' / 'result.json',
                         '--out', self.root / 'stale.json')
        self.assertEqual(stale.returncode, 2)
        self.assertIn('current tree', stale.stderr)
        check = self.run_check('check-refile')
        proved_path = self.root / 'proved.json'
        proved = self.cli('receipt-refile', self.record, '--receipt', out, '--stage', 'preflight',
                          '--reason', 'reflow re-verified', '--check', check, '--out', proved_path)
        self.assertEqual(proved.returncode, 0, proved.stderr)
        self.assertEqual(len(json.loads(proved_path.read_text())['checks']), 1)
        self.assertEqual(self.complete('preflight', proved_path).returncode, 0)

    def test_pin_captured_after_the_verification_check_is_rejected(self):
        self.assertEqual(self.plan().returncode, 0)
        early = self.root / 'early.md'
        early.write_text('pinned before the check\n')
        check = self.run_check('check-pin')
        ok_path = self.root / 'preflight-1.json'
        ok = self.receipt('preflight', ok_path, '--pin-input', early, '--check', check)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(self.complete('preflight', ok_path).returncode, 0)
        late = self.root / 'late.md'
        late.write_text('pinned after the check\n')
        late_path = self.root / 'preflight-2.json'
        refused = self.receipt('preflight', late_path, '--pin-input', late, '--check', check)
        self.assertEqual(refused.returncode, 2)
        self.assertIn('before', refused.stderr)
        self.assertFalse(late_path.exists())

    # ④ receipt provenance
    def test_component_event_rejects_workflow_documents_and_source_listings_as_proof(self):
        self.assertEqual(self.plan().returncode, 0)
        source = self.root / 'tdd' / 'SKILL.md'
        base = ['component-event', self.record, '--stage', 'implement', '--obligation', 'tdd',
                '--mode', 'read', '--status', 'success']
        document = self.cli(*base, '--source', source, '--proof', ROOT / 'WORKFLOW.md')
        self.assertEqual(document.returncode, 2)
        self.assertIn('workflow document', document.stderr)
        listing = self.root / 'listing.md'
        shutil.copyfile(source, listing)
        copied = self.cli(*base, '--source', source, '--proof', listing)
        self.assertEqual(copied.returncode, 2)
        self.assertIn('source listing', copied.stderr)
        stranger = self.cli(*base, '--source', ROOT / 'SKILL.md', '--proof', self.proof)
        self.assertEqual(stranger.returncode, 2)
        self.assertIn('registered component', stranger.stderr)
        self.assertEqual(self.cli(*base, '--source', source, '--proof', self.proof).returncode, 0)
        self.assertEqual(len(self.state()['events']), 1)

    def test_output_receipt_rejects_component_sources_at_creation(self):
        self.assertEqual(self.plan().returncode, 0)
        out = self.root / 'preflight-1.json'
        result = self.receipt('preflight', out, '--source', ROOT / 'WORKFLOW.md')
        self.assertEqual(result.returncode, 2)
        self.assertIn('output', result.stderr)
        self.assertFalse(out.exists())
        wrong = self.cli('stage-receipt', self.record, '--stage', 'implement', '--obligation', 'tdd',
                         '--mode', 'read', '--verification', 'pass', '--adaptation', 'pc-0.3',
                         '--source', ROOT / 'WORKFLOW.md', '--artifact', self.proof,
                         '--out', self.root / 'implement-1.json')
        self.assertEqual(wrong.returncode, 2)
        self.assertIn('canonical source', wrong.stderr)

    def test_canonical_component_receipt_passes_and_forged_output_receipt_fails_verification(self):
        self.assertEqual(self.plan().returncode, 0)
        source = self.root / 'tdd' / 'SKILL.md'
        # Positive example: the component receipt carries exactly the registered canonical source.
        event = self.cli('component-event', self.record, '--stage', 'implement', '--obligation', 'tdd',
                         '--mode', 'read', '--status', 'success', '--source', source, '--proof', self.proof)
        self.assertEqual(event.returncode, 0, event.stderr)
        component = self.cli('stage-receipt', self.record, '--stage', 'implement', '--obligation', 'tdd',
                             '--mode', 'read', '--verification', 'pass', '--adaptation', 'pc-0.3',
                             '--source', source, '--artifact', self.proof, '--input', self.repo / 'app.txt',
                             '--out', self.root / 'implement-1.json')
        self.assertEqual(component.returncode, 0, component.stderr)
        # Reverse direction: a workflow document added to an output receipt after creation is refused
        # when the receipt is verified, on first use and again on a stage that had already passed.
        out = self.root / 'preflight-1.json'
        self.assertEqual(self.receipt('preflight', out, '--input', self.repo / 'app.txt').returncode, 0)
        # The forged reference is a genuine artifact of the real file, so only the provenance rule
        # (not the generic evidence hash check) can refuse it.
        forged = {**json.loads(out.read_text()),
                  'sources': [{'path': str(ROOT / 'WORKFLOW.md'),
                               'sha256': hashlib.sha256((ROOT / 'WORKFLOW.md').read_bytes()).hexdigest()}]}
        forged_path = self.root / 'forged-1.json'
        forged_path.write_text(json.dumps(forged))
        refused = self.complete('preflight', forged_path)
        self.assertEqual(refused.returncode, 2)
        self.assertIn('carry no component sources', refused.stderr)
        self.assertNotEqual(self.stage('preflight')['status'], 'passed')
        self.assertEqual(self.complete('preflight', out).returncode, 0)
        out.write_text(json.dumps(forged))
        self.assertEqual(self.cli('next', self.record).returncode, 0)
        stage = self.stage('preflight')
        self.assertEqual(stage['status'], 'needs_verification')
        self.assertIn('carry no component sources', ' '.join(stage['invalidated_reason']))

    def test_record_bound_to_legacy_rules_reads_without_migration_but_is_not_revised(self):
        self.assertEqual(self.plan().returncode, 0)
        out = self.root / 'preflight-1.json'
        self.assertEqual(self.receipt('preflight', out, '--input', self.repo / 'app.txt').returncode, 0)
        self.assertEqual(self.complete('preflight', out).returncode, 0)
        task = self.state()
        # Released-shape stages carry no derived obligations map; closing still verifies the stored
        # receipts and derives the mapping again from the stage components.
        for stage in task['stages']:
            stage.pop('obligations', None)
        task['rules_hash'] = LEGACY_RULES_HASH
        self.record.write_text(json.dumps(task))
        seen = self.cli('next', self.record)
        self.assertEqual(seen.returncode, 0, seen.stderr)
        self.assertEqual(self.stage('preflight')['status'], 'passed')
        self.assertIn('verify=output(必需,执行产物)+interrogate(可选,组件)', seen.stdout)
        revised = self.cli('plan', '--facts', self.facts, '--record', self.record, '--reason', 'any change')
        self.assertEqual(revised.returncode, 2)
        self.assertIn('original', revised.stderr)
        task['rules_hash'] = 'f' * 64
        self.record.write_text(json.dumps(task))
        self.assertEqual(self.cli('next', self.record).returncode, 2)

    # ⑤ lightweight path
    def test_lightweight_check_judges_the_actual_diff(self):
        (self.repo / 'app.txt').write_text('fixture fixed\n')
        single = self.run_check('check-light')
        base = ['lightweight-check', '--repo', self.repo, '--base', 'HEAD']
        declares = [item for name in ('no-formal-decision', 'no-nontrivial-design', 'no-risk-trigger',
                                      'single-work-unit') for item in ('--declare', name)]

        def judge(name, *extra):
            return self.cli(*base, '--out', self.root / (name + '.json'), *extra)

        undeclared = judge('undeclared', '--check', single)
        self.assertEqual(undeclared.returncode, 2)
        self.assertIn('no-formal-decision', undeclared.stderr)
        eligible = judge('eligible', '--check', single, *declares)
        self.assertEqual(eligible.returncode, 0, eligible.stderr)
        value = json.loads((self.root / 'eligible.json').read_text())
        self.assertEqual(value['files'], ['app.txt'])
        self.assertIn('merge', value['notice'])
        (self.repo / 'second.txt').write_text('scope grew\n')
        grew = judge('grew', '--check', self.run_check('check-light-2'), *declares)
        self.assertEqual(grew.returncode, 2)
        self.assertIn('full path', grew.stderr)
        (self.repo / 'second.txt').unlink()
        facts = self.facts_path(features={'behavior_change': True, 'formal_decision': True})
        decision = judge('decision', '--check', single, '--facts', facts, *declares)
        self.assertEqual(decision.returncode, 2)
        self.assertIn('formal_decision', decision.stderr)
        self.cli('run', '--out', self.root / 'check-light-3', '--', sys.executable, '-c', 'raise SystemExit(3)')
        failed = judge('failed', '--check', self.root / 'check-light-3' / 'result.json', *declares)
        self.assertEqual(failed.returncode, 2)
        self.assertIn('Failed or stale', failed.stderr)

    def test_lightweight_check_rejects_a_check_that_ran_on_an_earlier_tree(self):
        (self.repo / 'app.txt').write_text('fixture fixed\n')
        early = self.run_check('check-light-early')
        # Still a single file, but the tree moved after the check: it proves nothing about the current bytes.
        (self.repo / 'app.txt').write_text('fixture fixed twice\n')
        base = ['lightweight-check', '--repo', self.repo, '--base', 'HEAD']
        stale = self.cli(*base, '--out', self.root / 'stale.json', '--check', early, *self.light_declares())
        self.assertEqual(stale.returncode, 2)
        self.assertIn('Failed or stale', stale.stderr)
        self.assertFalse((self.root / 'stale.json').exists())
        fresh = self.cli(*base, '--out', self.root / 'fresh.json', '--check', self.run_check('check-light-fresh'),
                         *self.light_declares())
        self.assertEqual(fresh.returncode, 0, fresh.stderr)
        self.assertEqual(json.loads((self.root / 'fresh.json').read_text())['files'], ['app.txt'])

    def test_lightweight_record_or_missing_plan_cannot_drive_the_ledger(self):
        (self.repo / 'app.txt').write_text('fixture fixed\n')
        light = self.root / 'lightweight-1.json'
        eligible = self.cli('lightweight-check', '--repo', self.repo, '--base', 'HEAD', '--out', light,
                            '--check', self.run_check('check-light'), *self.light_declares())
        self.assertEqual(eligible.returncode, 0, eligible.stderr)
        self.assertEqual(json.loads(light.read_text())['status'], 'lightweight_eligible')
        # Self-declared eligibility is a judgement, not a plan: no ledger command, the merge gate
        # included, reads it, and a missing plan is refused the same way.
        commands = [['next', light], ['finish', light], ['merge-gate', light],
                    ['stage-complete', light, '--stage', 'preflight', '--receipt', light,
                     '--cost', self.cost]]
        for command in commands:
            refused = self.cli(*command)
            self.assertEqual(refused.returncode, 2, ' '.join(map(str, command)))
            self.assertIn('Unsupported or changed rules', refused.stderr)
        self.assertEqual(self.cli('finish', self.root / 'no-plan.json').returncode, 2)
        self.assertEqual(self.cli('merge-gate', self.root / 'no-plan.json').returncode, 2)
        # Positive example: a planned record is what these commands read.
        self.assertEqual(self.plan().returncode, 0)
        self.assertEqual(self.cli('next', self.record).returncode, 0)


if __name__ == '__main__':
    unittest.main()
