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
DOCS = ('WORKFLOW.md', 'ROUTING.md', 'ADAPTERS.md', 'README.md', 'docs/TOOLS.md', 'docs/EXECUTION.md',
        'docs/ZCODE.md', 'docs/COMPONENTS.md', 'docs/CONTEXT.md', 'docs/VISUAL.md', 'docs/SPEC.md',
        'docs/BENCHMARK.md', 'docs/COMPATIBILITY.md')
# Output of the released 0.7.2 tool (base 358c1de) on this fixture: its plan and a preflight it passed
# with an output receipt. Captured verbatim; @ROOT@ marks the paths of the fixture directory.
BASE_RECORD = (
    '{"schema":1,"task_id":"fixture-task","repo":"@ROOT@/repo","goal":"Exercise public contract",'
    '"facts":{"intent":{"value":"implement","evidence":"synthetic user request"},'
    '"behavior_change":{"value":true,"evidence":"synthetic fixture contract"}},'
    '"stages":[{"id":"preflight","goal":"核对目标、授权、当前树和旧产物","components":[],'
    '"done_when":"目标、边界、完成条件及可复用产物已核验","status":"passed",'
    '"receipts":["@ROOT@/preflight-1.json"],"attempts":0,"goal_refs":["user-goal"],'
    '"required_obligations":[],"optional_obligations":[],"depends_on":[],'
    '"completions":[{"at":1797531421.1296313}],"costs":[{"at":1797531421.1296334,'
    '"basis":"synthetic fixture measurement","last_request":{"tokens":200,'
    '"basis":"synthetic last request"}}]},{"id":"implement","goal":"按独立行为契约实现切片",'
    '"components":["tdd"],'
    '"done_when":"公共边界逐切片red→green；已有实现可核验复用；首版最小可收口快照已落盘'
    '（报告骨架、已有证据指针、未验项声明）","status":"pending","receipts":[],"attempts":0,'
    '"goal_refs":["user-goal"],"required_obligations":["tdd"],"optional_obligations":[],'
    '"depends_on":["preflight"]},{"id":"verify","goal":"驱动实际产物并验证完成条件",'
    '"components":["interrogate"],"scope":"tree",'
    '"done_when":"适用成功/失败/交互/恢复路径有实际观察","status":"pending","receipts":[],'
    '"attempts":0,"goal_refs":["user-goal"],"required_obligations":[],'
    '"optional_obligations":["interrogate"],"depends_on":["implement","preflight"]},'
    '{"id":"close","goal":"封存证据并核对本地收口","components":[],"scope":"tree",'
    '"done_when":"必需阶段和条件齐备，未覆盖项及外部授权单列","status":"pending","receipts":[],'
    '"attempts":0,"goal_refs":["user-goal"],"required_obligations":[],"optional_obligations":[],'
    '"depends_on":["implement","preflight","verify"]}],"status":"IN_PROGRESS","revisions":[{"reason":"initial",'
    '"goal":"Exercise public contract","facts":{"intent":{"value":"implement",'
    '"evidence":"synthetic user request"},"behavior_change":{"value":true,'
    '"evidence":"synthetic fixture contract"}},"conditions":[{"id":"local","locator":"line 1",'
    '"requirement":"Local fixture behavior must be checked.","target":"local fixture",'
    '"source":{"path":"@ROOT@/acceptance.md",'
    '"sha256":"000b643d68cb281aace2a2c554403937c3ad5cb51a5329d030c4cdba8ea5cd35"}}],'
    '"at":1797531420.9048014}],"max_attempts":3,"events":[],"external_actions":{},'
    '"component_sources":{"tdd":"@ROOT@/skills/tdd/SKILL.md",'
    '"code-review":"@ROOT@/skills/code-review/SKILL.md"},'
    '"rules_hash":"' + LEGACY_RULES_HASH + '","host":{"status":"not_observed"},'
    '"conditions":[{"id":"local","locator":"line 1",'
    '"requirement":"Local fixture behavior must be checked.","target":"local fixture",'
    '"source":{"path":"@ROOT@/acceptance.md",'
    '"sha256":"000b643d68cb281aace2a2c554403937c3ad5cb51a5329d030c4cdba8ea5cd35"}}],'
    '"record_path":"@ROOT@/task.json"}')
BASE_RECEIPT = (
    '{"task_id":"fixture-task","stage_id":"preflight","obligation_id":"output","mode":"read",'
    '"verification":"pass","adaptation":"pc-0.3","input_identity":{"files":{'
    '"@ROOT@/repo/app.txt":"e80b71cd14d3cbd65f4173abcbfcf01a545dbca32a72d575108b553a648cc96f"}},'
    '"sources":[],"checks":[],"observed_event_ref":null,"artifacts":[{"path":"@ROOT@/proof.md",'
    '"sha256":"c066d63918cb5e427b615179c7b47c3fe97e4ae754cddc84e5272955c22ea374"}],"independent":false,'
    '"reviewer_id":"","at":1797531421.0136607,'
    '"attestation":"caller-declared; source/event hashes do not prove method quality"}')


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

    def tool_copy(self, name):
        """A second copy of the tool at another path; later commands run that copy."""
        scripts = self.root / name / 'scripts'
        shutil.copytree(SCRIPTS, scripts, ignore=shutil.ignore_patterns('__pycache__'))
        self.script = scripts / 'evidence.py'
        return scripts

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

    def test_adaptation_mismatch_is_refused_without_an_attempt_or_a_state_change(self):
        # A mistyped --adaptation is a refused call, not a failed attempt: three of them at a budget of
        # three leave the record byte-identical, and the correct call then completes the stage.
        self.assertEqual(self.plan().returncode, 0)
        out = self.root / 'preflight-1.json'
        self.assertEqual(self.receipt('preflight', out, '--input', self.repo / 'app.txt').returncode, 0)
        raw = self.record.read_bytes()
        for typo in ('pc-x', 'pc-0', 'pc-0.30'):
            refused = self.complete('preflight', out, '--adaptation', typo)
            self.assertEqual(refused.returncode, 2, typo)
            self.assertIn('Adaptation mismatch: completion declares ' + typo, refused.stderr)
            self.assertIn('receipts carry pc-0.3', refused.stderr)
            self.assertEqual(self.record.read_bytes(), raw, typo)
        pending = self.stage('preflight')
        self.assertEqual((pending['status'], pending['attempts'], len(pending.get('completions', []))),
                         ('pending', 0, 0))
        done = self.complete('preflight', out, '--adaptation', 'pc-0.3')
        self.assertEqual(done.returncode, 0, done.stderr)
        passed = self.stage('preflight')
        self.assertEqual((passed['status'], passed['attempts']), ('passed', 0))
        self.assertEqual(passed['completions'][-1]['adaptation'], 'pc-0.3')
        # A receipt that fails verification is still a failed attempt: it consumes the budget.
        stale = self.root / 'preflight-2.json'
        self.record = self.root / 'task-2.json'
        self.assertEqual(self.plan().returncode, 0)
        (self.repo / 'app.txt').write_text('changed after the receipt\n')
        self.assertEqual(self.cli('stage-receipt', self.record, '--stage', 'preflight', '--obligation', 'output',
                                  '--mode', 'read', '--verification', 'pass', '--adaptation', 'pc-0.3',
                                  '--artifact', self.proof, '--input', self.repo / 'app.txt', '--out', stale,
                                  ).returncode, 0)
        (self.repo / 'app.txt').write_text('changed again\n')
        failed = self.complete('preflight', stale)
        self.assertEqual(failed.returncode, 2, failed.stdout)
        self.assertEqual(self.stage('preflight')['attempts'], 1)

    def test_empty_adaptation_is_refused_and_an_omitted_one_stays_undeclared(self):
        self.assertEqual(self.plan().returncode, 0)
        out = self.root / 'preflight-1.json'
        self.assertEqual(self.receipt('preflight', out, '--input', self.repo / 'app.txt').returncode, 0)
        raw = self.record.read_bytes()
        for empty in ('', '   '):
            refused = self.complete('preflight', out, '--adaptation', empty)
            self.assertEqual(refused.returncode, 2, repr(empty))
            self.assertIn('ERROR: --adaptation was given as an empty value', refused.stderr)
            self.assertEqual(self.record.read_bytes(), raw, repr(empty))
        self.assertEqual(self.stage('preflight')['status'], 'pending')
        # Omitted is the undeclared completion: no cross-check, and the completion records nothing.
        done = self.complete('preflight', out)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.stage('preflight')['completions'][-1].keys(), {'at'})

    def test_commands_naming_an_unplanned_stage_name_it(self):
        self.assertEqual(self.plan().returncode, 0)
        raw = self.record.read_bytes()
        source = self.root / 'tdd.md'
        source.write_text('Synthetic tdd source.\n')
        event = self.cli('component-event', self.record, '--stage', 'implament', '--obligation', 'tdd',
                         '--mode', 'read', '--source', source, '--proof', self.proof, '--status', 'success')
        self.assertEqual(event.returncode, 2)
        self.assertEqual(event.stderr.strip(), 'ERROR: Unknown stage: implament')
        self.assertEqual(event.stdout, '')
        receipt = self.cli('stage-receipt', self.record, '--stage', 'implament', '--obligation', 'output',
                           '--mode', 'read', '--verification', 'pass', '--adaptation', 'pc-0.3',
                           '--artifact', self.proof, '--out', self.root / 'receipt.json')
        self.assertEqual(receipt.returncode, 2)
        self.assertEqual(receipt.stderr.strip(), 'ERROR: Unknown stage: implament')
        complete = self.complete('implament', self.root / 'receipt.json')
        self.assertEqual(complete.returncode, 2)
        self.assertEqual(complete.stderr.strip(), 'ERROR: Unknown stage: implament')
        self.assertEqual(self.record.read_bytes(), raw)

    def test_adaptation_mismatch_is_refused_before_unmet_dependencies_save_the_record(self):
        # On a stage whose dependencies are unmet, a mistyped --adaptation is the refused call, not the
        # dependency refusal: nothing is saved for it. The agreeing declaration is refused by the
        # dependencies with their own wording, as before.
        self.assertEqual(self.plan().returncode, 0)
        out = self.root / 'implement-1.json'
        self.assertEqual(self.receipt('implement', out, '--input', self.repo / 'app.txt').returncode, 0)
        raw = self.record.read_bytes()
        refused = self.complete('implement', out, '--adaptation', 'pc-x')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('ERROR: Adaptation mismatch: completion declares pc-x but receipts carry pc-0.3',
                      refused.stderr)
        self.assertNotIn('Dependencies unmet', refused.stderr)
        self.assertEqual(self.record.read_bytes(), raw)
        stage = self.stage('implement')
        self.assertEqual((stage['status'], stage['attempts'], stage['receipts']), ('pending', 0, []))
        self.assertNotIn('last_error', stage)
        unmet = self.complete('implement', out, '--adaptation', 'pc-0.3')
        self.assertEqual(unmet.returncode, 2)
        self.assertIn('ERROR: Dependencies unmet: preflight', unmet.stderr)
        self.assertEqual(self.stage('implement')['status'], 'pending')

    def test_every_stage_option_names_an_unplanned_stage_the_same_way(self):
        # review-input no longer lets argparse name the stage, and receipt-refile looks the stage up
        # before reading the receipt: both report the stage like the other --stage commands.
        self.assertEqual(self.plan().returncode, 0)
        out = self.root / 'preflight-1.json'
        self.assertEqual(self.receipt('preflight', out, '--input', self.repo / 'app.txt').returncode, 0)
        raw = self.record.read_bytes()
        named = self.cli('review-input', self.record, '--stage', 'implament')
        refiled = self.cli('receipt-refile', self.record, '--receipt', out, '--stage', 'implament',
                           '--reason', 'comment only', '--out', self.root / 'refiled.json')
        resumed = self.cli('stage-resume', self.record, '--stage', 'implament', '--reason', 'fixed',
                           '--proof', self.proof)
        operation = self.cli('operation', self.record, '--stage', 'implament', '--operation-id', 'op-1',
                             '--result', 'begin')
        for result in (named, refiled, resumed, operation):
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stderr.strip(), 'ERROR: Unknown stage: implament')
            self.assertEqual(result.stdout, '')
        self.assertEqual(self.record.read_bytes(), raw)
        self.assertFalse((self.root / 'refiled.json').exists())
        # A planned stage outside the review axes still cannot take a review dispatch.
        axis = self.cli('review-input', self.record, '--stage', 'implement')
        self.assertEqual(axis.returncode, 2)
        self.assertIn('Select a Standards or Spec review stage', axis.stderr)
        self.assertEqual(self.record.read_bytes(), raw)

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
        # A canonical copy that is not registered does not clear the block; the hint names the fix.
        unregistered = self.cli('doctor', '--facts', facts, '--skills-dir', skills, '--cache-dir', cache)
        self.assertEqual(unregistered.returncode, 2)
        self.assertIn('tdd required unregistered', unregistered.stdout)
        self.assertIn('register', unregistered.stdout)
        value['component_sources']['tdd'] = str(skills / 'tdd' / 'SKILL.md')
        facts.write_text(json.dumps(value))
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

    def test_doctor_trusts_a_cached_digest_only_while_the_file_still_hashes_to_it(self):
        skills = self.root / 'skills'
        registered = {}
        for name in ('tdd', 'interrogate'):
            (skills / name).mkdir(parents=True)
            (skills / name / 'SKILL.md').write_text('Synthetic ' + name + ' source.\n')
            registered[name] = str(skills / name / 'SKILL.md')
        facts = self.facts_path(sources=())
        value = json.loads(facts.read_text())
        value['component_sources'] = registered
        facts.write_text(json.dumps(value))
        cache = self.root / 'cache'
        stored = cache / 'capabilities.json'

        def doctor(*extra):
            return self.cli('doctor', '--facts', facts, '--skills-dir', skills, '--cache-dir', cache, *extra)

        def digests(result):
            report = json.loads(result.stdout)
            return (report['cache']['hit'], report['cache']['miss'],
                    {name: item['sha256'] for name, item in report['components'].items()})

        self.assertEqual(doctor().returncode, 0)
        self.assertEqual(digests(doctor('--json'))[:2], (2, 0))
        # A same-length rewrite that restores mtime keeps the size and mtime the cache stored; the
        # digest reported is the one of the content present now, and the cache is corrected.
        source = skills / 'tdd' / 'SKILL.md'
        before = source.stat()
        source.write_text('Synthetic Xdd source.\n')
        os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
        after = source.stat()
        self.assertEqual((after.st_size, after.st_mtime_ns), (before.st_size, before.st_mtime_ns))
        rewritten = hashlib.sha256(source.read_bytes()).hexdigest()
        self.assertEqual(digests(doctor('--json')), (1, 1, {
            'interrogate': hashlib.sha256(b'Synthetic interrogate source.\n').hexdigest(), 'tdd': rewritten}))
        self.assertEqual(json.loads(stored.read_text())['components']['tdd']['sha256'], rewritten)
        # A cache edited to carry a degenerate, malformed or missing digest, or one that is not a
        # string, is not reported as it stands: the lines show the digests of the files present.
        interrogate = hashlib.sha256(b'Synthetic interrogate source.\n').hexdigest()
        lines = ['interrogate optional available ' + registered['interrogate'] + ' sha256=' + interrogate,
                 'tdd required available ' + str(source) + ' sha256=' + rewritten]
        for bogus in ('0' * 64, 'f' * 64, 'not-a-digest', '', 0):
            edited = json.loads(stored.read_text())
            edited['components']['tdd']['sha256'] = bogus
            stored.write_text(json.dumps(edited))
            plain = doctor()
            self.assertEqual((plain.returncode, plain.stdout.splitlines()[1:]), (0, lines), repr(bogus))
            self.assertEqual(digests(doctor('--json'))[:2], (2, 0), repr(bogus))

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
        # A rules hash this tool does not know is refused everywhere; it never reads as a released record.
        task['rules_hash'] = 'f' * 64
        self.record.write_text(json.dumps(task))
        for command in (['next', self.record], ['finish', self.record],
                        ['stage-complete', self.record, '--stage', 'preflight', '--receipt', out,
                         '--cost', self.cost]):
            refused = self.cli(*command)
            self.assertEqual(refused.returncode, 2, ' '.join(map(str, command)))
            self.assertIn('Unsupported or changed rules', refused.stderr)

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

    # PR-1 review round 1
    def doctor(self, facts, skills=None, *extra):
        skills = self.root if skills is None else skills
        return self.cli('doctor', '--facts', facts, '--skills-dir', skills,
                        '--cache-dir', self.root / 'cache', *extra)

    def test_doctor_leaves_no_files_behind_in_an_installed_copy(self):
        home = self.root / 'home'
        env = dict(os.environ, HOME=str(home))

        def install(*extra):
            return subprocess.run([sys.executable, str(SCRIPTS / 'install.py'), '--target', 'zcode', *extra],
                                  cwd=self.repo, capture_output=True, text=True, env=env, check=False)

        self.assertEqual(install().returncode, 0)
        installed = home / '.zcode' / 'skills' / 'personal-coding'
        listing = lambda: sorted(str(path.relative_to(installed)) for path in installed.rglob('*'))
        before = listing()
        result = subprocess.run([sys.executable, str(installed / 'scripts' / 'evidence.py'), 'doctor',
                                 '--facts', str(self.facts_path()), '--skills-dir', str(self.root),
                                 '--cache-dir', str(self.root / 'cache')],
                                cwd=self.repo, capture_output=True, text=True, env=env, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('tdd required available', result.stdout)
        self.assertEqual(listing(), before)
        checked = install('--check')
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)

    def test_tool_identity_binds_the_running_tool_not_only_the_recorded_paths(self):
        original = self.script
        self.tool_copy('tool-a')
        self.assertEqual(self.plan().returncode, 0)
        out = self.root / 'preflight-1.json'
        self.assertEqual(self.receipt('preflight', out, '--input', self.repo / 'app.txt').returncode, 0)
        self.assertEqual(self.complete('preflight', out).returncode, 0)
        # An unmodified copy at another path is the same tool by content: the preflight holds.
        self.tool_copy('tool-b')
        self.assertEqual(self.cli('next', self.record).returncode, 0)
        self.assertEqual(self.stage('preflight')['status'], 'passed')
        # A copy whose module differs is another tool: the recorded paths are unchanged, so only the
        # running tool's own hashes can show that the old preflight cannot verify with it.
        changed = self.tool_copy('tool-c')
        with (changed / 'workflow.py').open('a') as handle:
            handle.write('\n# another build of the tool\n')
        seen = self.cli('next', self.record, '--json')
        self.assertEqual(seen.returncode, 0, seen.stderr)
        self.assertEqual(json.loads(seen.stdout)['id'], 'preflight')
        stage = self.stage('preflight')
        self.assertEqual(stage['status'], 'needs_verification')
        self.assertIn('Verification tool changed', ' '.join(stage['invalidated_reason']))
        # The tool preflight ran under still verifies it; reading with that tool recovers the stage.
        self.script = original
        self.assertEqual(self.cli('next', self.record).returncode, 0)
        self.assertEqual(self.stage('preflight')['status'], 'passed')

    def test_registered_component_sources_must_be_component_documents(self):
        renamed = self.root / 'renamed-document.md'
        shutil.copyfile(ROOT / 'WORKFLOW.md', renamed)
        for label, value, reason in (('workflow document', ROOT / 'WORKFLOW.md', 'workflow document'),
                                     ('renamed copy of a workflow document', renamed, 'workflow document'),
                                     ('arbitrary project file', self.repo / 'app.txt', 'not named as the component'),
                                     ('file inside this tool', ROOT / 'scripts' / 'install.py',
                                      'workflow installation')):
            facts = self.facts_path()
            source = json.loads(facts.read_text())
            source['component_sources']['tdd'] = str(value)
            facts.write_text(json.dumps(source))
            refused = self.cli('plan', '--facts', facts, '--record', self.root / (label + '.json'))
            self.assertEqual(refused.returncode, 2, label)
            self.assertIn(reason, refused.stderr)
            self.assertFalse((self.root / (label + '.json')).exists())
            blocked = self.doctor(facts)
            self.assertEqual(blocked.returncode, 2, label + ': ' + blocked.stdout)
            self.assertIn('tdd required not_component', blocked.stdout)
        # Positive example: the component's own SKILL.md plans, passes doctor and carries a receipt.
        facts = self.facts_path()
        self.assertEqual(self.cli('plan', '--facts', facts, '--record', self.record).returncode, 0)
        self.assertEqual(self.doctor(facts).returncode, 0)
        source = self.root / 'tdd' / 'SKILL.md'
        event = ['component-event', self.record, '--stage', 'implement', '--obligation', 'tdd',
                 '--mode', 'read', '--status', 'success', '--source', source]
        # A workflow document renamed as a proof is still a listing that shows nothing was executed.
        proof = self.root / 'renamed-proof.md'
        shutil.copyfile(ROOT / 'docs' / 'TOOLS.md', proof)
        refused = self.cli(*event, '--proof', proof)
        self.assertEqual(refused.returncode, 2)
        self.assertIn('workflow document', refused.stderr)
        self.assertEqual(self.cli(*event, '--proof', self.proof).returncode, 0)
        # A record that already holds such a registration (written before this rule, or by hand) cannot
        # use it: no event, no receipt, and the ledger reports the source as unusable.
        state = self.state()
        state['component_sources']['tdd'] = str(self.repo / 'app.txt')
        self.record.write_text(json.dumps(state))
        refused = self.cli(*event, '--proof', self.proof)
        self.assertEqual(refused.returncode, 2)
        self.assertIn('not named as the component', refused.stderr)
        receipt = ['stage-receipt', self.record, '--stage', 'implement', '--obligation', 'tdd', '--mode',
                   'read', '--verification', 'pass', '--adaptation', 'pc-0.3', '--source', self.repo / 'app.txt',
                   '--artifact', self.proof, '--out', self.root / 'implement-1.json']
        refused = self.cli(*receipt)
        self.assertEqual(refused.returncode, 2)
        self.assertIn('not named as the component', refused.stderr)
        self.assertIn('tdd 必需来源缺失', self.cli('next', self.record).stdout)

    def test_component_source_must_be_the_components_own_skill_document(self):
        # PR #15 M3: a SKILL.md stands for a component only when its directory carries the component's
        # name, and a document published with this tool is refused by content under any name.
        outside = self.root / 'outside'
        for folder in ('foo', 'tdd'):
            (outside / folder).mkdir(parents=True)
        (outside / 'foo' / 'SKILL.md').write_text('Synthetic unrelated skill source.\n')
        as_skill, as_flat = outside / 'tdd' / 'SKILL.md', outside / 'tdd.md'
        shutil.copyfile(ROOT / 'README.md', as_skill)
        shutil.copyfile(ROOT / 'docs' / 'SPEC.md', as_flat)
        cases = (('another directory', outside / 'foo' / 'SKILL.md', 'another directory'),
                 ('another component', self.root / 'code-review' / 'SKILL.md', 'another directory'),
                 ('README as SKILL.md', as_skill, 'workflow document'),
                 ('SPEC as a flat file', as_flat, 'workflow document'))
        for label, value, reason in cases:
            facts = self.facts_path()
            source = json.loads(facts.read_text())
            source['component_sources']['tdd'] = str(value)
            facts.write_text(json.dumps(source))
            refused = self.cli('plan', '--facts', facts, '--record', self.root / (label + '.json'))
            self.assertEqual(refused.returncode, 2, label)
            self.assertIn(reason, refused.stderr)
            self.assertFalse((self.root / (label + '.json')).exists())
            blocked = self.doctor(facts)
            self.assertEqual(blocked.returncode, 2, label + ': ' + blocked.stdout)
            self.assertIn('tdd required not_component', blocked.stdout)
        # Every document published with the tool is refused by content: top level, docs/ and below.
        for original in (ROOT / 'CHANGELOG.md', ROOT / 'docs' / 'BENCHMARK.md',
                         ROOT / 'docs' / 'COMPATIBILITY.md', ROOT / 'PROJECT.template.md',
                         ROOT / 'RELEASE.template.md', ROOT / 'TASK.template.md', ROOT / 'AGENTS.md',
                         ROOT / 'GLOSSARY.md', next((ROOT / 'docs' / 'adr').glob('*.md')),
                         next((ROOT / 'docs' / 'agents').glob('*.md'))):
            shutil.copyfile(original, as_skill)
            facts = self.facts_path()
            source = json.loads(facts.read_text())
            source['component_sources']['tdd'] = str(as_skill)
            facts.write_text(json.dumps(source))
            refused = self.cli('plan', '--facts', facts, '--record', self.root / 'published.json')
            self.assertEqual(refused.returncode, 2, original.name)
            self.assertIn('workflow document', refused.stderr)
        self.assertFalse((self.root / 'published.json').exists())
        # A record that already holds such a registration cannot use it either: no event, no receipt.
        self.assertEqual(self.plan().returncode, 0)
        other = self.root / 'code-review' / 'SKILL.md'
        state = self.state()
        state['component_sources']['tdd'] = str(other)
        self.record.write_text(json.dumps(state))
        refused = self.cli('component-event', self.record, '--stage', 'implement', '--obligation', 'tdd',
                           '--mode', 'read', '--status', 'success', '--source', other, '--proof', self.proof)
        self.assertEqual(refused.returncode, 2)
        self.assertIn('another directory', refused.stderr)
        refused = self.cli('stage-receipt', self.record, '--stage', 'implement', '--obligation', 'tdd', '--mode',
                           'read', '--verification', 'pass', '--adaptation', 'pc-0.3', '--source', other,
                           '--artifact', self.proof, '--out', self.root / 'implement-1.json')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('another directory', refused.stderr)
        self.assertFalse((self.root / 'implement-1.json').exists())
        self.assertIn('tdd 必需来源缺失', self.cli('next', self.record).stdout)
        # Positive: the canonical <skills-dir>/<name>/SKILL.md plans, passes doctor and carries an event
        # (test_registered_component_sources_must_be_component_documents); so does a flat <name>.md.
        flat = self.root / 'tdd.md'
        flat.write_text('Synthetic tdd source, flat.\n')
        facts = self.facts_path()
        source = json.loads(facts.read_text())
        source['component_sources']['tdd'] = str(flat)
        facts.write_text(json.dumps(source))
        flat_record = self.root / 'flat.json'
        planned = self.cli('plan', '--facts', facts, '--record', flat_record)
        self.assertEqual(planned.returncode, 0, planned.stderr)
        self.assertEqual(self.doctor(facts).returncode, 0)
        self.assertIn('tdd required available', self.doctor(facts).stdout)
        event = self.cli('component-event', flat_record, '--stage', 'implement', '--obligation', 'tdd',
                         '--mode', 'read', '--status', 'success', '--source', flat, '--proof', self.proof)
        self.assertEqual(event.returncode, 0, event.stderr)
        # A running copy that carries only scripts/ has no published documents to compare with: the
        # name rule still refuses a workflow document and the canonical source still plans.
        self.tool_copy('scripts-only')
        facts = self.facts_path()
        source = json.loads(facts.read_text())
        source['component_sources']['tdd'] = str(ROOT / 'WORKFLOW.md')
        facts.write_text(json.dumps(source))
        named = self.cli('plan', '--facts', facts, '--record', self.root / 'named.json')
        self.assertEqual(named.returncode, 2)
        self.assertIn('workflow document', named.stderr)
        copied = self.cli('plan', '--facts', self.facts_path(), '--record', self.root / 'copy.json')
        self.assertEqual(copied.returncode, 0, copied.stderr)

    def test_released_rules_record_keeps_its_registration_in_every_command(self):
        # Item 140 ruling of 2026-12-18: the registration rule constrains records of the current rules
        # only. A record of the released rules keeps the registration it was written with in doctor,
        # new events and new receipts as well as in verification, so no command contradicts another.
        self.legacy_record()
        source = self.root / 'skills' / 'code-review' / 'SKILL.md'
        state = self.state()
        state['component_sources']['tdd'] = str(source)
        self.record.write_text(json.dumps(state))
        seen = self.cli('next', self.record)
        self.assertEqual(seen.returncode, 0, seen.stderr)
        self.assertNotIn('tdd 必需来源缺失', seen.stdout)
        report = json.loads(self.cli('doctor', '--record', self.record, '--skills-dir', self.root / 'skills',
                                     '--cache-dir', self.root / 'cache', '--json').stdout)
        self.assertEqual((report['components']['tdd']['status'], report['blocked']), ('available', []))
        event = self.cli('component-event', self.record, '--stage', 'implement', '--obligation', 'tdd',
                         '--mode', 'read', '--status', 'success', '--source', source, '--proof', self.proof)
        self.assertEqual(event.returncode, 0, event.stderr)
        out = self.root / 'implement-1.json'
        receipt = self.cli('stage-receipt', self.record, '--stage', 'implement', '--obligation', 'tdd',
                           '--mode', 'read', '--verification', 'pass', '--adaptation', 'pc-0.3',
                           '--source', source, '--event', event.stdout.strip(), '--artifact', self.proof,
                           '--input', self.repo / 'app.txt', '--out', out)
        self.assertEqual(receipt.returncode, 0, receipt.stderr)
        done = self.complete('implement', out)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.stage('implement')['status'], 'passed')

    def test_rule_source_obligations_are_checked_before_any_stage_is_selected(self):
        scripts = self.tool_copy('rules')
        rules = json.loads((scripts / 'workflow_rules.json').read_text())
        gated = next(rule for rule in rules['stages'] if rule['id'] == 'interaction-verify')
        gated['obligations'] = []
        (scripts / 'workflow_rules.json').write_text(json.dumps(rules, ensure_ascii=False, indent=2) + '\n')
        facts = self.facts_path()
        # The fixture facts do not select this stage, and a question selects none: plan and doctor
        # still refuse the rule source, which other records are planned from.
        for intent in ('implement', 'question'):
            value = json.loads(facts.read_text())
            value['facts']['intent']['value'] = intent
            facts.write_text(json.dumps(value))
            refused = self.cli('plan', '--facts', facts, '--record', self.root / (intent + '.json'))
            self.assertEqual(refused.returncode, 2, intent)
            self.assertIn('obligations', refused.stderr)
            self.assertIn('interaction-verify', refused.stderr)
            blocked = self.cli('doctor', '--facts', facts, '--skills-dir', self.root,
                               '--cache-dir', self.root / 'cache')
            self.assertEqual(blocked.returncode, 2, intent)
            self.assertIn('obligations', blocked.stderr)
            self.assertFalse((self.root / (intent + '.json')).exists())
        # A rule that declares no obligations takes the mapping derived from its components.
        del gated['obligations']
        (scripts / 'workflow_rules.json').write_text(json.dumps(rules, ensure_ascii=False, indent=2) + '\n')
        planned = self.cli('plan', '--facts', self.facts_path(), '--record', self.record)
        self.assertEqual(planned.returncode, 0, planned.stderr)
        self.assertEqual(self.stage('implement')['obligations'], [
            {'id': 'tdd', 'type': 'component', 'required': True, 'source': 'component_sources.tdd'}])

    def test_v1_ledger_refuses_a_check_result_shaped_as_v2(self):
        # Both ledger versions read a check through the one verifier: a result carrying v2 fields is
        # never taken for an ordinary v1 command record, whose reading would ignore those fields.
        self.assertEqual(self.plan().returncode, 0)
        result = self.run_check('check-plain')
        forged = self.root / 'forged'
        forged.mkdir()
        shutil.copyfile(result.parent / 'output.log', forged / 'output.log')
        value = json.loads(result.read_text())
        value['steps'] = []
        (forged / 'result.json').write_text(json.dumps(value))
        out = self.root / 'preflight-1.json'
        created = self.receipt('preflight', out, '--input', self.repo / 'app.txt',
                               '--check', forged / 'result.json')
        self.assertEqual(created.returncode, 0, created.stderr)
        refused = self.complete('preflight', out)
        self.assertEqual(refused.returncode, 2)
        self.assertIn('v2-shaped', refused.stderr)

    def test_receipt_refile_verifies_new_checks_and_keeps_a_gated_stage_completable(self):
        self.assertEqual(self.plan().returncode, 0)
        plain = self.run_check('check-plain')
        out = self.root / 'preflight-1.json'
        created = self.receipt('preflight', out, '--input', self.repo / 'app.txt', '--check', plain)
        self.assertEqual(created.returncode, 0, created.stderr)
        refile = ['receipt-refile', self.record, '--receipt', out, '--stage', 'preflight',
                  '--reason', 'same inputs']
        refiled_path = self.root / 'refiled.json'
        # A new --check is verified on the current tree even when no input changed.
        forged = self.root / 'forged'
        forged.mkdir()
        shutil.copyfile(plain.parent / 'output.log', forged / 'output.log')
        value = json.loads(plain.read_text())
        value['tree_before'] = '0' * 40
        (forged / 'result.json').write_text(json.dumps(value))
        refused = self.cli(*refile, '--check', forged / 'result.json', '--out', refiled_path)
        self.assertEqual(refused.returncode, 2)
        self.assertIn('must pass on the current tree', refused.stderr)
        self.assertFalse(refiled_path.exists())
        # The verify stage binds the full tree: its receipts, which need a check, are never refiled.
        verify = self.root / 'verify-1.json'
        created = self.receipt('verify', verify, '--input', self.repo / 'app.txt', '--check', plain)
        self.assertEqual(created.returncode, 0, created.stderr)
        refused = self.cli('receipt-refile', self.record, '--receipt', verify, '--stage', 'verify',
                           '--reason', 'same inputs', '--out', self.root / 'verify-refiled.json')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('Only file-bound receipts can be refiled', refused.stderr)
        # A refiled receipt must stay one stage-complete can verify: a doctor-gated stage keeps its
        # doctor check, which a refile cannot add.
        tester = self.root / 'web-gui-tester' / 'SKILL.md'
        interaction = self.root / 'interaction.json'
        facts = self.facts_path({'behavior_change': True, 'interaction': True},
                                ('tdd', 'code-review', 'web-gui-tester'))
        planned = self.cli('plan', '--facts', facts, '--record', interaction)
        self.assertEqual(planned.returncode, 0, planned.stderr)
        doctor = self.run_check('check-doctor')
        event = self.cli('component-event', interaction, '--stage', 'interaction-verify',
                         '--obligation', 'web-gui-tester', '--mode', 'read', '--status', 'success',
                         '--source', tester, '--proof', self.proof)
        self.assertEqual(event.returncode, 0, event.stderr)
        gated = self.root / 'interaction-verify-1.json'
        created = self.cli('stage-receipt', interaction, '--stage', 'interaction-verify',
                           '--obligation', 'web-gui-tester', '--mode', 'read', '--verification', 'pass',
                           '--adaptation', 'pc-0.3', '--source', tester, '--event', event.stdout.strip(),
                           '--artifact', self.proof, '--input', self.repo / 'app.txt',
                           '--doctor-check', doctor, '--out', gated)
        self.assertEqual(created.returncode, 0, created.stderr)
        refile = ['receipt-refile', interaction, '--receipt', gated, '--stage', 'interaction-verify',
                  '--reason', 'same inputs']
        kept_path = self.root / 'gated-refiled.json'
        accepted = self.cli(*refile, '--out', kept_path)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertEqual([item['role'] for item in json.loads(kept_path.read_text())['checks']], ['doctor'])
        (doctor.parent / 'result.json').unlink()
        refused = self.cli(*refile, '--out', self.root / 'gated-refiled-2.json')
        self.assertEqual(refused.returncode, 2)
        self.assertIn('doctor check', refused.stderr)
        self.assertFalse((self.root / 'gated-refiled-2.json').exists())

    def test_doctor_blocks_a_required_component_found_but_not_registered(self):
        skills = self.root / 'skills'
        for component in ('tdd', 'code-review', 'interrogate'):
            (skills / component).mkdir(parents=True)
            (skills / component / 'SKILL.md').write_text('Synthetic ' + component + ' source.\n')
        facts = self.facts_path(sources=())
        blocked = self.doctor(facts, skills)
        self.assertEqual(blocked.returncode, 2, blocked.stdout)
        self.assertIn('BLOCKED', blocked.stdout)
        self.assertIn('tdd required unregistered', blocked.stdout)
        self.assertIn('register', blocked.stdout)
        # An optional component is reported the same way and never blocks.
        self.assertIn('interrogate optional unregistered', blocked.stdout)
        report = json.loads(self.doctor(facts, skills, '--json').stdout)
        self.assertEqual(report['blocked'], ['tdd'])
        # Registering the canonical path clears the block; the cache still hits on the next read.
        value = json.loads(facts.read_text())
        value['component_sources'] = {'tdd': str(skills / 'tdd' / 'SKILL.md')}
        facts.write_text(json.dumps(value))
        cleared = self.doctor(facts, skills)
        self.assertEqual(cleared.returncode, 0, cleared.stdout)
        self.assertIn('tdd required available', cleared.stdout)
        self.assertEqual(json.loads(self.doctor(facts, skills, '--json').stdout)['cache'], {
            'path': str(self.root / 'cache' / 'capabilities.json'), 'hit': 2, 'miss': 0})

    def test_receipt_refile_keeps_only_the_checks_that_pass_on_the_current_tree(self):
        self.assertEqual(self.plan().returncode, 0)
        out = self.root / 'preflight-1.json'
        old = self.run_check('check-old')
        self.assertEqual(self.receipt('preflight', out, '--input', self.repo / 'app.txt',
                                      '--check', old).returncode, 0)
        self.assertEqual(self.complete('preflight', out).returncode, 0)
        (self.repo / 'app.txt').write_text('reflowed fixture\n')
        self.assertEqual(self.cli('next', self.record).returncode, 0)
        new = self.run_check('check-new')
        refiled_path = self.root / 'refiled.json'
        refiled = self.cli('receipt-refile', self.record, '--receipt', out, '--stage', 'preflight',
                           '--reason', 'reflow re-verified', '--check', new, '--out', refiled_path)
        self.assertEqual(refiled.returncode, 0, refiled.stderr)
        value = json.loads(refiled_path.read_text())
        self.assertEqual([item['path'] for item in value['checks']], [str(Path(new).resolve())])
        self.assertEqual([item['path'] for item in value['refile']['dropped_checks']],
                         [str(Path(old).resolve())])
        self.assertIn('stale', value['refile']['dropped_checks'][0]['reason'])
        done = self.complete('preflight', refiled_path)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.stage('preflight')['status'], 'passed')

    def test_lightweight_check_verifies_v2_results_through_the_trusted_schema(self):
        (self.repo / 'trusted_executables.json').write_text(json.dumps({'trusted_executables': [sys.executable]}))
        self.git('add', '.')
        self.git('commit', '-qm', 'trusted executables')
        (self.repo / 'app.txt').write_text('fixture fixed\n')
        base = ['lightweight-check', '--repo', self.repo, '--base', 'HEAD']
        result = self.root / 'check-v2' / 'result.json'
        self.assertEqual(self.cli('run', '--version', '2', '--out', result.parent, '--',
                                  sys.executable, '-c', 'print("checked")').returncode, 0)
        eligible = self.cli(*base, '--out', self.root / 'v2-ok.json', '--check', result, *self.light_declares())
        self.assertEqual(eligible.returncode, 0, eligible.stderr)
        self.assertEqual(json.loads((self.root / 'v2-ok.json').read_text())['status'], 'lightweight_eligible')

        def forged(name, edit):
            directory = self.root / name
            shutil.copytree(result.parent, directory)
            value = json.loads((directory / 'result.json').read_text())
            edit(value)
            # The v1 digest of an output log is what the untrusted v1 reading looks at.
            (directory / 'output.log').write_text('forged\n')
            value['output_sha256'] = hashlib.sha256(b'forged\n').hexdigest()
            (directory / 'result.json').write_text(json.dumps(value))
            return self.cli(*base, '--out', self.root / (name + '.json'), '--check', directory / 'result.json',
                            *self.light_declares())

        # v2 fields plus the v1 digest, an argv outside the repository's trusted list, and the same
        # result with its version dropped: none of them is a check that ran under the trusted schema.
        untrusted = forged('forged-digest', lambda value: None)
        self.assertEqual(untrusted.returncode, 2, untrusted.stdout)
        self.assertNotIn('Traceback', untrusted.stderr)
        stranger = forged('forged-argv', lambda value: value['steps'][0].update(argv=['/bin/sh', '-c', 'true']))
        self.assertEqual(stranger.returncode, 2, stranger.stdout)
        unversioned = forged('forged-unversioned', lambda value: value.pop('version'))
        self.assertEqual(unversioned.returncode, 2, unversioned.stdout)
        self.assertFalse((self.root / 'forged-digest.json').exists())

    def test_malformed_facts_and_capability_cache_are_reported_not_raised(self):
        (self.repo / 'app.txt').write_text('fixture fixed\n')
        check = self.run_check('check-light')
        facts = self.root / 'malformed-facts.json'
        for text in ('{"facts": []}', '{"facts": {"formal_decision": true}}', '{"facts": 3}', '{}'):
            facts.write_text(text)
            result = self.cli('lightweight-check', '--repo', self.repo, '--base', 'HEAD',
                              '--facts', facts, '--check', check, '--out', self.root / 'judged.json',
                              *self.light_declares())
            self.assertEqual(result.returncode, 2, text)
            self.assertTrue(result.stderr.startswith('ERROR:'), text + ': ' + result.stderr)
        self.assertFalse((self.root / 'judged.json').exists())
        facts = self.facts_path()
        cache = self.root / 'cache'
        cache.mkdir()
        entries = {'skills_dirs': [str(self.root)], 'components': {'tdd': 'not-an-object'}}
        for text in ('[]', json.dumps(entries)):
            (cache / 'capabilities.json').write_text(text)
            result = self.cli('doctor', '--facts', facts, '--skills-dir', self.root, '--cache-dir', cache)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn('Traceback', result.stderr)
            self.assertIn('tdd required available', result.stdout)
        value = json.loads(facts.read_text())
        value['component_sources'] = []
        facts.write_text(json.dumps(value))
        refused = self.doctor(facts)
        self.assertEqual(refused.returncode, 2)
        self.assertTrue(refused.stderr.startswith('ERROR:'), refused.stderr)

    def test_failed_pinned_receipt_does_not_block_a_retry_at_the_same_path(self):
        self.assertEqual(self.plan().returncode, 0)
        early = self.root / 'early.md'
        early.write_text('pinned before the check\n')
        check = self.run_check('check-pin')
        late = self.root / 'late.md'
        late.write_text('pinned after the check\n')
        out = self.root / 'preflight-1.json'
        refused = self.receipt('preflight', out, '--pin-input', late, '--check', check)
        self.assertEqual(refused.returncode, 2)
        self.assertFalse(out.exists())
        self.assertFalse((self.root / 'preflight-1.inputs').exists())
        retried = self.receipt('preflight', out, '--pin-input', early, '--check', check)
        self.assertEqual(retried.returncode, 0, retried.stderr)
        self.assertEqual(self.complete('preflight', out).returncode, 0)

    def test_rule_source_obligations_must_agree_with_the_stage_components(self):
        scripts = self.tool_copy('rules')
        rules = json.loads((scripts / 'workflow_rules.json').read_text())
        verify = next(rule for rule in rules['stages'] if rule['id'] == 'verify')
        verify['obligations'] = [item for item in verify['obligations'] if item['id'] != 'interrogate']
        (scripts / 'workflow_rules.json').write_text(json.dumps(rules, ensure_ascii=False, indent=2) + '\n')
        refused = self.cli('plan', '--facts', self.facts_path(), '--record', self.record)
        self.assertEqual(refused.returncode, 2)
        self.assertIn('obligations', refused.stderr)
        self.assertIn('verify', refused.stderr)
        self.assertFalse(self.record.exists())

    def legacy_record(self, sourced=False):
        """The released tool's record restored into this fixture's paths; hashes are the real ones."""
        for component in ('tdd', 'code-review'):
            source = self.root / 'skills' / component / 'SKILL.md'
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text('Synthetic ' + component + ' source.\n')
        for name, text in (('task.json', BASE_RECORD), ('preflight-1.json', BASE_RECEIPT)):
            (self.root / name).write_text(text.replace('@ROOT@', str(self.root)))
        if sourced:
            # What stage-receipt --source wrote under the released rules: a real artifact of a
            # workflow document on an output receipt.
            document = self.root / 'WORKFLOW.md'
            shutil.copyfile(ROOT / 'WORKFLOW.md', document)
            receipt = json.loads((self.root / 'preflight-1.json').read_text())
            receipt['sources'] = [{'path': str(document), 'sha256': hashlib.sha256(document.read_bytes()).hexdigest()}]
            (self.root / 'preflight-1.json').write_text(json.dumps(receipt))

    def test_record_written_by_the_released_tool_is_read_and_closed_by_this_tool(self):
        self.legacy_record()
        seen = self.cli('next', self.record)
        self.assertEqual(seen.returncode, 0, seen.stderr)
        self.assertEqual(self.stage('preflight')['status'], 'passed')
        self.assertIn('verify=output(必需,执行产物)+interrogate(可选,组件)', seen.stdout)
        unfinished = self.cli('finish', self.record)
        self.assertEqual(unfinished.returncode, 2)
        for name in ('implement', 'verify', 'close'):
            self.assertIn(name, unfinished.stderr)
        source = self.root / 'skills' / 'tdd' / 'SKILL.md'
        event = self.cli('component-event', self.record, '--stage', 'implement', '--obligation', 'tdd',
                         '--mode', 'read', '--status', 'success', '--source', source, '--proof', self.proof)
        self.assertEqual(event.returncode, 0, event.stderr)
        out = self.root / 'implement-1.json'
        receipt = self.cli('stage-receipt', self.record, '--stage', 'implement', '--obligation', 'tdd',
                           '--mode', 'read', '--verification', 'pass', '--adaptation', 'pc-0.3',
                           '--source', source, '--artifact', self.proof, '--input', self.repo / 'app.txt',
                           '--out', out)
        self.assertEqual(receipt.returncode, 0, receipt.stderr)
        done = self.complete('implement', out)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.stage('implement')['status'], 'passed')
        revised = self.cli('plan', '--facts', self.facts_path(), '--record', self.record, '--reason', 'any change')
        self.assertEqual(revised.returncode, 2)
        self.assertIn('original', revised.stderr)

    def test_released_tool_ledger_with_a_sourced_receipt_closes_under_its_own_rules(self):
        # Item 140 ruling of 2026-12-18: a record bound to the released 0.7.2 rules is verified with
        # the semantics it was written under. Its output receipt may carry --source, as the real failed
        # ledger's did; the provenance rule binds records of the current rules only.
        self.legacy_record(sourced=True)
        seen = self.cli('next', self.record)
        self.assertEqual(seen.returncode, 0, seen.stderr)
        self.assertEqual(self.stage('preflight')['status'], 'passed')
        source = self.root / 'skills' / 'tdd' / 'SKILL.md'
        event = self.cli('component-event', self.record, '--stage', 'implement', '--obligation', 'tdd',
                         '--mode', 'read', '--status', 'success', '--source', source, '--proof', self.proof)
        self.assertEqual(event.returncode, 0, event.stderr)
        implement = self.root / 'implement-1.json'
        receipt = self.cli('stage-receipt', self.record, '--stage', 'implement', '--obligation', 'tdd',
                           '--mode', 'read', '--verification', 'pass', '--adaptation', 'pc-0.3',
                           '--source', source, '--event', event.stdout.strip(), '--artifact', self.proof,
                           '--input', self.repo / 'app.txt', '--out', implement)
        self.assertEqual(receipt.returncode, 0, receipt.stderr)
        self.assertEqual(self.complete('implement', implement).returncode, 0)
        verify = self.root / 'verify-1.json'
        self.assertEqual(self.receipt('verify', verify, '--input', self.repo / 'app.txt',
                                      '--check', self.run_check('check-verify')).returncode, 0)
        self.assertEqual(self.complete('verify', verify).returncode, 0)
        raw = self.root / 'observation.txt'
        raw.write_text('Observed fixture operation returns expected result locally.\n')
        report = self.root / 'acceptance-report.json'
        report.write_text(json.dumps([{'id': 'local', 'status': 'pass', 'behavior': 'Run fixture operation',
                                       'target': 'local fixture', 'observation': 'Returned expected fixture result',
                                       'evidence': [str(raw)]}]))
        self.assertEqual(self.cli('acceptance', self.record, '--report', report).returncode, 0)
        close = self.root / 'close-1.json'
        self.assertEqual(self.receipt('close', close, '--input', self.repo / 'app.txt').returncode, 0)
        self.assertEqual(self.complete('close', close).returncode, 0)
        finished = self.cli('finish', self.record)
        self.assertEqual(finished.returncode, 0, finished.stderr)
        self.assertEqual(self.state()['status'], 'VERIFIED')
        # The same receipt on a record of the current rules stays refused (see
        # test_canonical_component_receipt_passes_and_forged_output_receipt_fails_verification).

    def test_released_record_takes_new_receipts_as_the_released_tool_wrote_them(self):
        # PR #15 Low2 (item 140 ruling of 2026-12-18): the receipt rules added after the release bind
        # records of the current rules only. On a ledger the released 0.7.2 tool planned, stage-receipt
        # writes what that tool wrote: an output receipt that carries --source, and a pinned input fixed
        # after the verification check. Verification already reads both that way. On a record of the
        # current rules each stays refused (test_output_receipt_rejects_component_sources_at_creation,
        # test_pin_captured_after_the_verification_check_is_rejected).
        self.legacy_record()
        document = self.root / 'WORKFLOW.md'
        shutil.copyfile(ROOT / 'WORKFLOW.md', document)
        sourced = self.root / 'preflight-2.json'
        result = self.receipt('preflight', sourced, '--source', document, '--input', self.repo / 'app.txt')
        self.assertEqual(result.returncode, 0, result.stderr)
        # The tool stores the resolved path (evidence.py artifact), and a temp directory can sit behind a
        # symlink (macOS /var → /private/var): the expectation is resolved as well.
        self.assertEqual(json.loads(sourced.read_text())['sources'][0]['path'], str(document.resolve()))
        self.assertEqual(self.complete('preflight', sourced).returncode, 0)
        check = self.run_check('check-released')
        late = self.root / 'late.md'
        late.write_text('pinned after the check, as the released tool allowed\n')
        pinned = self.root / 'preflight-3.json'
        result = self.receipt('preflight', pinned, '--pin-input', late, '--check', check)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(late.resolve()), json.loads(pinned.read_text())['input_identity']['pinned'])
        self.assertEqual(self.complete('preflight', pinned).returncode, 0)
        seen = self.cli('next', self.record)
        self.assertEqual(seen.returncode, 0, seen.stderr)
        self.assertEqual(self.stage('preflight')['status'], 'passed')
        # A rules hash this tool does not know never takes that branch: refused, nothing written.
        state = self.state()
        state['rules_hash'] = 'f' * 64
        self.record.write_text(json.dumps(state))
        refused = self.root / 'preflight-4.json'
        for extra in (['--source', document], ['--pin-input', late, '--check', check]):
            denied = self.cli('stage-receipt', self.record, '--stage', 'preflight', '--obligation', 'output',
                              '--mode', 'read', '--verification', 'pass', '--adaptation', 'pc-0.3',
                              '--artifact', self.proof, '--input', self.repo / 'app.txt', '--out', refused,
                              *extra)
            self.assertEqual(denied.returncode, 2, ' '.join(map(str, extra)))
            self.assertIn('Unsupported or changed rules', denied.stderr)
            self.assertFalse(refused.exists())

    def test_completed_implementation_preflight_binds_its_dependencies(self):
        # Item 140 ruling of 2026-12-18: the rule source scopes preflight to its dependencies for every
        # ticket, so a completed implementation no longer widens it to the tree.
        features = {'behavior_change': True, 'existing_implementation': True, 'implementation_complete': True}
        self.assertEqual(self.plan(features=features).returncode, 0)
        rule = next(item for item in json.loads((SCRIPTS / 'workflow_rules.json').read_text())['stages']
                    if item['id'] == 'preflight')
        self.assertNotIn('implement', [stage['id'] for stage in self.state()['stages']])
        self.assertEqual((self.stage('preflight')['scope'], rule['scope']), ('dependencies', 'dependencies'))
        # Without an enumerable dependency the preflight fails closed on the whole tree.
        unenumerated = self.root / 'preflight-unenumerated.json'
        self.assertEqual(self.receipt('preflight', unenumerated).returncode, 0)
        self.assertIn('tree', json.loads(unenumerated.read_text())['input_identity'])
        contract = self.repo / 'AGENTS.md'
        contract.write_text('# fixture contract\n')
        out = self.root / 'preflight-1.json'
        self.assertEqual(self.receipt('preflight', out, '--input', contract).returncode, 0)
        self.assertEqual(self.complete('preflight', out).returncode, 0)
        self.assertNotIn('tree', json.loads(out.read_text())['input_identity'])
        # Dependencies unchanged: a pure implementation edit reuses the preflight.
        (self.repo / 'feature.py').write_text('print("pure implementation")\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'implement')
        self.assertEqual(self.cli('next', self.record).returncode, 0)
        self.assertEqual(self.stage('preflight')['status'], 'passed')
        # A dependency changed: the preflight runs again.
        contract.write_text('# fixture contract changed\n')
        self.assertEqual(self.cli('next', self.record).returncode, 0)
        self.assertEqual(self.stage('preflight')['status'], 'needs_verification')


if __name__ == '__main__':
    unittest.main()
