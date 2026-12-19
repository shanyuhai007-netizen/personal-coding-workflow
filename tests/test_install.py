"""Distribution invariants: preserve edits, reject collisions, verify copies."""

import importlib.util
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import os
import shutil
import subprocess
import sys


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/install.py"
spec = importlib.util.spec_from_file_location("workflow_install", SCRIPT)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


def document_hashes(scripts):
    """The published documents the tool at `scripts` compares component sources with, by content."""
    code = ('import json, sys; sys.path.insert(0, sys.argv[1]); import workflow; '
            'print(json.dumps(sorted(workflow.workflow_document_hashes())))')
    result = subprocess.run([sys.executable, '-B', '-c', code, str(scripts)], capture_output=True,
                            text=True, check=False)
    return json.loads(result.stdout)


# What 0.8.0 is the first release to ship: the cost tools and the two documents issue #8 added.
FIRST_SHIPPED_IN_080 = ('scripts/cost_rollup.py', 'scripts/cost_archive.py', 'docs/ACCEPTANCE.md',
                        'docs/adr/0004-main-session-owns-compaction-rotate-as-recovery.md')


class WorkflowInstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # The installed-copy acceptance test plans records under this temp sandbox.
        os.environ['PERSONAL_CODING_ALLOW_VOLATILE_RECORD'] = '1'
        self.addCleanup(os.environ.pop, 'PERSONAL_CODING_ALLOW_VOLATILE_RECORD', None)
        self.root = Path(self.temp.name)
        # Upgrade backups must never land in the skill scan path; keep them in the sandbox too.
        os.environ['PERSONAL_CODING_STATE_ROOT'] = str(self.root / 'state')
        self.addCleanup(os.environ.pop, 'PERSONAL_CODING_STATE_ROOT', None)
        self.source, self.dest = self.root / "source", self.root / "installed"
        self.source.mkdir()
        for name in installer.FILES:
            (self.source / name).parent.mkdir(parents=True, exist_ok=True)
            (self.source / name).write_text("0.1.0\n" if name == "VERSION" else "original\n")

    def fixture_repo(self):
        repo = self.root / "repo"
        repo.mkdir()
        for args in (('init', '-q'), ('config', 'user.email', 'fixture@example.invalid'),
                     ('config', 'user.name', 'Fixture')):
            subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True)
        (repo / 'app.txt').write_text('synthetic fixture\n')
        subprocess.run(['git', '-C', str(repo), 'add', '.'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'fixture'],
                       check=True, capture_output=True)
        return repo

    def test_install_and_repeat_keep_the_same_files(self):
        installer.install(self.source, self.dest)
        before = {str(p.relative_to(self.dest)): p.read_bytes() for p in self.dest.rglob("*") if p.is_file()}
        installer.install(self.source, self.dest)
        self.assertEqual(before, {str(p.relative_to(self.dest)): p.read_bytes() for p in self.dest.rglob("*") if p.is_file()})
        self.assertTrue(installer.install(self.source, self.dest, check=True).startswith("CURRENT"))

    def test_check_does_not_create_missing_installation(self):
        with self.assertRaisesRegex(ValueError, "Not installed"):
            installer.install(self.source, self.dest, check=True)
        self.assertFalse(self.dest.exists())

    def test_new_version_updates_unmodified_managed_copy(self):
        installer.install(self.source, self.dest)
        (self.source / "VERSION").write_text("0.1.1\n")
        (self.source / "WORKFLOW.md").write_text("new behavior\n")
        with self.assertRaisesRegex(ValueError, "differs"):
            installer.install(self.source, self.dest, check=True)
        self.assertEqual((self.dest / "WORKFLOW.md").read_text(), "original\n")
        installer.install(self.source, self.dest)
        self.assertEqual((self.dest / "WORKFLOW.md").read_text(), "new behavior\n")

    def test_local_edits_survive_an_attempted_upgrade(self):
        installer.install(self.source, self.dest)
        (self.dest / "WORKFLOW.md").write_text("user edit\n")
        (self.source / "VERSION").write_text("0.1.1\n")
        with self.assertRaisesRegex(ValueError, "Local modification"):
            installer.install(self.source, self.dest)
        self.assertEqual((self.dest / "WORKFLOW.md").read_text(), "user edit\n")

    def test_unmanaged_directory_and_symlink_are_preserved(self):
        self.dest.mkdir()
        (self.dest / "SKILL.md").write_text("user skill\n")
        with self.assertRaisesRegex(ValueError, "not a managed"):
            installer.install(self.source, self.dest)
        link = self.root / "link"
        link.symlink_to(self.dest, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlink"):
            installer.install(self.source, link)
        self.assertEqual((self.dest / "SKILL.md").read_text(), "user skill\n")

    def test_same_version_drift_requires_a_version_bump(self):
        installer.install(self.source, self.dest)
        (self.source / "WORKFLOW.md").write_text("changed\n")
        with self.assertRaisesRegex(ValueError, "increment VERSION"):
            installer.install(self.source, self.dest)
        self.assertEqual((self.dest / "WORKFLOW.md").read_text(), "original\n")

    def test_upgrade_preserves_a_hardlinked_backup(self):
        installer.install(self.source, self.dest)
        backup = self.root / "backup.md"
        backup.hardlink_to(self.dest / "WORKFLOW.md")
        (self.source / "VERSION").write_text("0.1.1\n")
        (self.source / "WORKFLOW.md").write_text("new behavior\n")
        installer.install(self.source, self.dest)
        self.assertEqual((self.dest / "WORKFLOW.md").read_text(), "new behavior\n")
        self.assertEqual(backup.read_text(), "original\n")

    def test_upgrade_backups_stay_outside_the_skill_scan_path(self):
        installer.install(self.source, self.dest)
        (self.source / 'VERSION').write_text('0.1.1\n')
        (self.source / 'WORKFLOW.md').write_text('second\n')
        installer.install(self.source, self.dest)
        (self.source / 'VERSION').write_text('0.1.2\n')
        (self.source / 'WORKFLOW.md').write_text('third\n')
        installer.install(self.source, self.dest)
        strays = [p.name for p in self.dest.parent.iterdir() if p.name.startswith('.')]
        self.assertEqual(strays, [])
        retained = sorted(installer.backups_root(self.dest).iterdir())
        self.assertEqual([p.name for p in retained], ['0.1.1'])
        self.assertEqual((retained[0] / 'WORKFLOW.md').read_text(), 'second\n')

    def test_interrupted_switch_is_recoverable_without_mixing_files(self):
        installer.install(self.source, self.dest)
        (self.source / 'VERSION').write_text('0.2.0\n')
        (self.source / 'WORKFLOW.md').write_text('new\n')
        replace = os.replace

        def interrupt(source, target):
            if Path(source).is_dir() and Path(target) == self.dest:
                raise OSError('simulated interruption')
            return replace(source, target)

        with patch.object(os, 'replace', side_effect=interrupt):
            with self.assertRaises(OSError):
                installer.install(self.source, self.dest)
        installer.install(self.source, self.dest)
        self.assertEqual((self.dest / 'WORKFLOW.md').read_text(), 'new\n')
        self.assertTrue(installer.install(self.source, self.dest, check=True).startswith('CURRENT'))
        self.assertFalse(list(self.root.glob('.installed.previous-*')))
        backup = installer.backups_root(self.dest) / '0.1.0'
        self.assertEqual((backup / 'WORKFLOW.md').read_text(), 'original\n')

    def test_recovery_check_is_readonly_and_preserves_later_edits(self):
        installer.install(self.source, self.dest)
        (self.source / 'VERSION').write_text('0.2.0\n')
        replace = os.replace

        def interrupt(source, target):
            if Path(source).is_dir() and Path(target) == self.dest:
                raise OSError('interrupted')
            return replace(source, target)

        with patch.object(os, 'replace', side_effect=interrupt):
            with self.assertRaises(OSError):
                installer.install(self.source, self.dest)
        with self.assertRaisesRegex(ValueError, 'Pending transaction'):
            installer.install(self.source, self.dest, check=True)
        self.assertFalse(self.dest.exists())
        backup = installer.backups_root(self.dest) / '0.1.0'
        (backup / 'WORKFLOW.md').write_text('preserved user edit\n')
        with self.assertRaisesRegex(ValueError, 'Local modification'):
            installer.install(self.source, self.dest)
        self.assertEqual((self.dest / 'WORKFLOW.md').read_text(), 'preserved user edit\n')

    def test_installed_helper_is_runnable(self):
        source = SCRIPT.parents[1]
        installer.install(source, self.dest)
        result = subprocess.run([sys.executable, str(self.dest / 'scripts/evidence.py'), '--help'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('snapshot', result.stdout)
        self.assertIn('plan', result.stdout)

    def test_installed_acceptance_records_observations_and_refuses_incomplete_task(self):
        installer.install(SCRIPT.parents[1], self.dest)
        repo = self.root / 'repo'
        repo.mkdir()
        for args in (('init', '-q'), ('config', 'user.email', 'fixture@example.invalid'),
                     ('config', 'user.name', 'Fixture')):
            subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True)
        (repo / 'app.txt').write_text('synthetic fixture\n')
        subprocess.run(['git', '-C', str(repo), 'add', '.'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'fixture'],
                       check=True, capture_output=True)

        def cli(*args, expected=0):
            # Execute the installed entry from a different cwd, ignoring PYTHON* env.
            result = subprocess.run([sys.executable, '-E', str(self.dest / 'scripts/evidence.py'),
                                     *map(str, args)], cwd=repo, capture_output=True, text=True)
            self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
            return result

        contract = self.root / 'contract.md'
        contract.write_text('Check the fixture repository and replay a second operation.\n')
        facts = self.root / 'facts.json'
        facts.write_text(json.dumps({
            'task_id': 'installed-acceptance', 'goal': 'Exercise installed acceptance gates',
            'facts': {'intent': {'value': 'implement', 'evidence': str(contract)}},
            'conditions': [
                {'id': name, 'source': str(contract), 'locator': 'line 1',
                 'requirement': requirement, 'target': 'local synthetic repository'}
                for name, requirement in (('repository', 'Check the fixture repository'),
                                          ('replay', 'Replay a second operation'))]}))
        record = self.root / 'task.json'
        cli('plan', '--facts', facts, '--record', record)
        check = self.root / 'check'
        cli('run', '--out', check, '--', 'git', 'rev-parse', '--is-inside-work-tree')
        raw = check / 'output.log'
        self.assertEqual(raw.read_text().strip(), 'true')
        report = self.root / 'observations.json'
        report.write_text(json.dumps([{
            'id': 'repository', 'status': 'pass',
            'behavior': 'git rev-parse --is-inside-work-tree',
            'target': 'local synthetic repository', 'observation': raw.read_text().strip(),
            'evidence': [str(raw)]}]))
        cli('acceptance', record, '--report', report)
        state = json.loads(record.read_text())
        observation, = state['acceptance']['observations']
        self.assertEqual(observation['id'], 'repository')
        self.assertEqual(observation['status'], 'pass')
        self.assertEqual(observation['observation'], 'true')
        self.assertEqual(observation['evidence'][0]['sha256'],
                         hashlib.sha256(raw.read_bytes()).hexdigest())
        refused = cli('finish', record, expected=2)
        self.assertIn('preflight', refused.stderr)
        self.assertIn('replay: unverified', refused.stderr)
        self.assertNotEqual(json.loads(record.read_text())['status'], 'VERIFIED')

        # Complete synthetic stage declarations through the same installed CLI:
        # green stages must still leave the unobserved original condition unmet.
        proof = self.root / 'stage-proof.md'
        proof.write_text('Synthetic stage fixture; repository check is in check/output.log.\n')
        cost = self.root / 'stage-cost.json'
        cost.write_text(json.dumps({'basis': 'synthetic fixture measurement',
                                    'last_request': {'tokens': 200, 'basis': 'synthetic last request'}}))
        for stage in ('preflight', 'document', 'verify', 'close'):
            event = self.root / (stage + '-event.json')
            event.write_text(json.dumps({
                'task_id': 'installed-acceptance', 'stage_id': stage, 'component': 'output',
                'mode': 'read', 'status': 'success'}))
            receipt = self.root / (stage + '-receipt.json')
            args = ['stage-receipt', record, '--stage', stage, '--obligation', 'output',
                    '--mode', 'read', '--verification', 'pass', '--event', event,
                    '--artifact', proof, '--input', facts, '--adaptation', 'synthetic fixture',
                    '--out', receipt]
            if stage == 'verify':
                args += ['--check', check / 'result.json']
            cli(*args)
            cli('stage-complete', record, '--stage', stage, '--receipt', receipt, '--cost', cost)
        refused = cli('finish', record, expected=2)
        self.assertIn('replay: unverified', refused.stderr)
        self.assertNotIn('preflight:', refused.stderr)
        state = json.loads(record.read_text())
        self.assertNotEqual(state['status'], 'VERIFIED')
        self.assertEqual(state['acceptance']['observations'], [observation])


    def test_install_ships_glossary_and_check_matches_marker(self):
        self.assertIn('GLOSSARY.md', installer.FILES)
        self.assertEqual(len(installer.FILES), 39)
        source = SCRIPT.parents[1]
        installer.install(source, self.dest)
        self.assertTrue((self.dest / 'GLOSSARY.md').is_file())
        marker = json.loads((self.dest / installer.MARKER).read_text())
        self.assertIn('GLOSSARY.md', marker['files'])
        self.assertEqual(len(marker['files']), 39)
        self.assertEqual(marker['files']['GLOSSARY.md'],
                         hashlib.sha256((source / 'GLOSSARY.md').read_bytes()).hexdigest())
        self.assertTrue(installer.install(source, self.dest, check=True).startswith('CURRENT'))
        workflow = (self.dest / 'WORKFLOW.md').read_text(encoding='utf-8')
        context = (self.dest / 'docs/CONTEXT.md').read_text(encoding='utf-8')
        self.assertIn('GLOSSARY.md', workflow)
        self.assertIn('GLOSSARY.md', context)
        self.assertTrue((self.dest / 'GLOSSARY.md').is_file())
        env = dict(os.environ, HOME=str(self.root / 'cli-home'))
        installed = self.root / 'cli-home' / '.zcode/skills/personal-coding'
        install_result = subprocess.run([sys.executable, str(SCRIPT), '--target', 'zcode'],
                                        env=env, capture_output=True, text=True)
        self.assertEqual(install_result.returncode, 0, install_result.stderr)
        self.assertIn('INSTALLED 0.8.0', install_result.stdout)
        self.assertTrue((installed / 'GLOSSARY.md').is_file())
        marker = json.loads((installed / installer.MARKER).read_text())
        self.assertIn('GLOSSARY.md', marker['files'])
        self.assertEqual(len(marker['files']), 39)
        result = subprocess.run([sys.executable, str(SCRIPT), '--target', 'zcode', '--check'],
                                env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('CURRENT', result.stdout)

    def test_distribution_carries_every_markdown_document_the_tool_compares_by_content(self):
        # workflow.py refuses a component source that is a copy of a published Markdown document by
        # comparing it with the documents next to the running tool. A document left out of FILES is one
        # an installed copy cannot refuse (PR #15 M3-2), so the repository list and FILES must agree.
        source = SCRIPT.parents[1]
        published = sorted(str(p.relative_to(source)) for p in
                           [*source.glob('*.md'), *(source / 'docs').rglob('*.md')] if p.is_file())
        self.assertEqual(published, sorted(name for name in installer.FILES if name.endswith('.md')))
        # docs/COST.md reached main (PR #14) after the first list was written and is named too: a document
        # that arrives between two rounds of this PR is exactly the one the list above must catch.
        for name in ('AGENTS.md', 'docs/SPEC.md', 'docs/COST.md', 'README.md', 'CHANGELOG.md'):
            self.assertIn(name, installer.FILES)
        self.assertTrue(any(name.startswith('docs/adr/') for name in installer.FILES))
        self.assertTrue(any(name.startswith('docs/agents/') for name in installer.FILES))
        installer.install(source, self.dest)
        self.assertEqual(document_hashes(self.dest / 'scripts'), document_hashes(source / 'scripts'))

    # What an installed 0.7.2 copy holds: every managed file of 0.8.0 except what it ships first. An
    # upgrade starts from exactly this layout and marker.
    RELEASED_072_FILES = tuple(name for name in installer.FILES if name not in FIRST_SHIPPED_IN_080)

    # 0.7.2 shipped two layouts. Its first one, of 26 files, predates AGENTS.md and the documents
    # PR #15 added under docs/ (26 -> 35 managed files); installs of that release still hold it.
    RELEASED_072_FIRST_FILES = (
        'VERSION', 'SKILL.md', 'WORKFLOW.md', 'GLOSSARY.md', 'ADAPTERS.md', 'README.md',
        'PROJECT.template.md', 'TASK.template.md', 'RELEASE.template.md', 'ROUTING.md',
        'scripts/evidence.py', 'scripts/workflow.py', 'scripts/acceptance.py', 'scripts/workflow_rules.json',
        'scripts/zcode_hook.py', 'scripts/zcode_reading.py', 'docs/EXECUTION.md', 'docs/ZCODE.md',
        'docs/TOOLS.md', 'docs/COMPONENTS.md', 'docs/BENCHMARK.md', 'docs/COMPATIBILITY.md',
        'docs/VISUAL.md', 'docs/CONTEXT.md', 'LICENSE', 'CHANGELOG.md',
    )

    def install_released_072(self, files=None, destination=None):
        # Installed with a whitelist 0.7.2 shipped, at `destination`: the 35-file one unless given.
        files = self.RELEASED_072_FILES if files is None else files
        destination = self.dest if destination is None else destination
        source = self.root / "released-0.7.2"
        source.mkdir()
        for name in files:
            (source / name).parent.mkdir(parents=True, exist_ok=True)
            (source / name).write_text("0.7.2\n" if name == "VERSION" else "original\n")
        with patch.object(installer, 'FILES', files):
            installer.install(source, destination)
        return json.loads((destination / installer.MARKER).read_text())

    def listing(self, directory):
        return sorted(str(p.relative_to(directory)) for p in directory.rglob("*") if p.is_file())

    def strays(self):
        return [p.name for p in self.dest.parent.iterdir() if p.name.startswith('.')]

    def test_upgrade_from_072_adds_the_cost_tools_and_keeps_the_old_copy_as_backup(self):
        self.assertEqual(len(self.RELEASED_072_FILES), 35)
        old_marker = self.install_released_072()
        self.assertEqual((old_marker['version'], len(old_marker['files'])), ('0.7.2', 35))
        # A source that still says 0.7.2 but already ships what 0.8.0 adds (here the two cost tools) is
        # same-version drift, the trap this bump avoids.
        (self.source / "VERSION").write_text("0.7.2\n")
        with self.assertRaisesRegex(ValueError, "increment VERSION"):
            installer.install(self.source, self.dest)
        self.assertEqual(self.listing(self.dest), sorted([*self.RELEASED_072_FILES, installer.MARKER]))
        self.assertFalse(installer.backups_root(self.dest).exists())
        (self.source / "VERSION").write_text("0.8.0\n")
        with self.assertRaisesRegex(ValueError, "differs"):
            installer.install(self.source, self.dest, check=True)
        self.assertTrue(installer.install(self.source, self.dest).startswith("INSTALLED 0.8.0"))
        marker = json.loads((self.dest / installer.MARKER).read_text())
        self.assertEqual((marker['version'], len(marker['files'])), ('0.8.0', 39))
        self.assertEqual(sorted(marker['files']), sorted(installer.FILES))
        self.assertEqual(self.listing(self.dest), sorted([*installer.FILES, installer.MARKER]))
        self.assertTrue(installer.install(self.source, self.dest, check=True).startswith("CURRENT"))
        for name, expected in marker['files'].items():
            self.assertEqual(installer.digest((self.dest / name).read_bytes()), expected)
        backup = installer.backups_root(self.dest) / '0.7.2'
        self.assertEqual(json.loads((backup / installer.MARKER).read_text()), old_marker)
        self.assertEqual(self.listing(backup), sorted([*self.RELEASED_072_FILES, installer.MARKER]))
        for name, expected in old_marker['files'].items():
            self.assertEqual(installer.digest((backup / name).read_bytes()), expected)
        self.assertEqual([p.name for p in installer.backups_root(self.dest).iterdir()], ['0.7.2'])
        self.assertEqual(self.strays(), [])

    def test_upgrade_from_072_26_file_layout_keeps_the_old_copy_as_backup(self):
        # The install command run from the 0.8.0 checkout against the HOME holding the first 0.7.2
        # layout: its marker lists 26 files the 0.8.0 list still carries, so the copy upgrades.
        added = sorted(set(self.RELEASED_072_FILES) - set(self.RELEASED_072_FIRST_FILES))
        self.assertEqual((len(self.RELEASED_072_FIRST_FILES), len(added)), (26, 9))
        home = self.root / 'home'
        installed = home / '.zcode/skills/personal-coding'
        old_marker = self.install_released_072(self.RELEASED_072_FIRST_FILES, installed)
        self.assertEqual((old_marker['version'], len(old_marker['files'])), ('0.7.2', 26))
        self.assertEqual(self.listing(installed), sorted([*self.RELEASED_072_FIRST_FILES, installer.MARKER]))
        env = dict(os.environ, HOME=str(home))
        result = subprocess.run([sys.executable, str(SCRIPT), '--target', 'zcode'],
                                env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('INSTALLED 0.8.0', result.stdout)
        marker = json.loads((installed / installer.MARKER).read_text())
        self.assertEqual((marker['version'], len(marker['files'])), ('0.8.0', 39))
        self.assertEqual(sorted(marker['files']), sorted(installer.FILES))
        self.assertEqual(sorted(set(marker['files']) - set(old_marker['files'])),
                         sorted([*added, *FIRST_SHIPPED_IN_080]))
        self.assertEqual(self.listing(installed), sorted([*installer.FILES, installer.MARKER]))
        result = subprocess.run([sys.executable, str(SCRIPT), '--target', 'zcode', '--check'],
                                env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('CURRENT', result.stdout)
        backup = installer.backups_root(installed) / '0.7.2'
        self.assertEqual(json.loads((backup / installer.MARKER).read_text()), old_marker)
        self.assertEqual(self.listing(backup), sorted([*self.RELEASED_072_FIRST_FILES, installer.MARKER]))
        for name, expected in old_marker['files'].items():
            self.assertEqual(installer.digest((backup / name).read_bytes()), expected)
        self.assertEqual([p.name for p in installer.backups_root(installed).iterdir()], ['0.7.2'])
        self.assertEqual([p.name for p in installed.parent.iterdir()], ['personal-coding'])

    def test_installed_cost_tools_run_from_an_upgraded_copy(self):
        self.install_released_072()
        installer.install(SCRIPT.parents[1], self.dest)
        self.assertTrue(installer.install(SCRIPT.parents[1], self.dest, check=True).startswith("CURRENT"))
        for name in ('cost_rollup.py', 'cost_archive.py'):
            result = subprocess.run([sys.executable, '-B', str(self.dest / 'scripts' / name), '--help'],
                                    cwd=self.root, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('usage: ' + name, result.stdout)
        self.assertEqual(self.listing(self.dest), sorted([*installer.FILES, installer.MARKER]))

    def test_072_copy_with_edits_unmanaged_or_foreign_files_is_refused_and_kept(self):
        self.install_released_072()
        (self.source / "VERSION").write_text("0.8.0\n")
        (self.dest / "WORKFLOW.md").write_text("user edit\n")
        with self.assertRaisesRegex(ValueError, "Local modification"):
            installer.install(self.source, self.dest)
        self.assertEqual((self.dest / "WORKFLOW.md").read_text(), "user edit\n")
        (self.dest / "WORKFLOW.md").write_text("original\n")
        # A cost tool copied in by hand under 0.7.2 is not in the old marker, so it is unmanaged.
        (self.dest / "scripts" / "cost_rollup.py").write_text("hand copy\n")
        with self.assertRaisesRegex(ValueError, "Unmanaged files"):
            installer.install(self.source, self.dest)
        self.assertEqual((self.dest / "scripts" / "cost_rollup.py").read_text(), "hand copy\n")
        (self.dest / "scripts" / "cost_rollup.py").unlink()
        old = json.loads((self.dest / installer.MARKER).read_text())
        old['files']['scripts/retired.py'] = '0' * 64
        (self.dest / installer.MARKER).write_text(json.dumps(old))
        (self.dest / "scripts" / "retired.py").write_text("from another package\n")
        with self.assertRaisesRegex(ValueError, "other files"):
            installer.install(self.source, self.dest)
        self.assertEqual((self.dest / "scripts" / "retired.py").read_text(), "from another package\n")
        self.assertFalse((self.dest / "scripts" / "cost_rollup.py").exists())
        self.assertFalse((self.dest / "scripts" / "cost_archive.py").exists())
        self.assertEqual(json.loads((self.dest / installer.MARKER).read_text())['version'], '0.7.2')
        self.assertFalse(installer.backups_root(self.dest).exists())
        self.assertEqual(self.strays(), [])

    def test_installed_copy_refuses_published_documents_as_component_sources(self):
        # PR #15 M3-2: the refusal is by content of the documents next to the running tool, so it has
        # to hold for the installed entry as well, not only for the source checkout.
        home = self.root / 'home'
        env = dict(os.environ, HOME=str(home))
        result = subprocess.run([sys.executable, str(SCRIPT), '--target', 'zcode'],
                                env=env, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        installed = home / '.zcode/skills/personal-coding'
        repo = self.fixture_repo()
        skills, flat = self.root / 'skills', self.root / 'flat'
        (skills / 'code-review').mkdir(parents=True)
        (skills / 'code-review' / 'SKILL.md').write_text('Synthetic code-review source.\n')
        (skills / 'tdd').mkdir()
        flat.mkdir()
        as_skill, as_flat = skills / 'tdd' / 'SKILL.md', flat / 'tdd.md'
        contract = self.root / 'contract.md'
        contract.write_text('Local fixture behavior must be checked.\n')

        def cli(*args):
            return subprocess.run([sys.executable, '-E', str(installed / 'scripts/evidence.py'),
                                   *map(str, args)], cwd=repo, capture_output=True, text=True, check=False)

        def facts(tdd):
            number = len(list(self.root.glob('facts-*.json')))
            path = self.root / f'facts-{number}.json'
            path.write_text(json.dumps({
                'component_sources': {'tdd': str(tdd),
                                      'code-review': str(skills / 'code-review' / 'SKILL.md')},
                'task_id': 'installed-sources', 'goal': 'Exercise installed source registration',
                'facts': {'intent': {'value': 'implement', 'evidence': 'synthetic fixture request'},
                          'behavior_change': {'value': True, 'evidence': 'synthetic fixture contract'}},
                'conditions': [{'id': 'local', 'source': str(contract), 'locator': 'line 1',
                                'requirement': 'Local fixture behavior must be checked.',
                                'target': 'local fixture'}]}))
            return path

        def doctor(path, directory):
            return cli('doctor', '--facts', path, '--skills-dir', directory,
                       '--cache-dir', self.root / 'cache')

        # Every document that was missing from the distribution, plus the two root documents the
        # review named and docs/COST.md, which arrived from main (PR #14) after that list was written:
        # as a flat <name>.md and as <name>/SKILL.md.
        named = [installed / name for name in
                 ('docs/SPEC.md', 'docs/COST.md', 'AGENTS.md', 'README.md', 'CHANGELOG.md')]
        named += sorted((installed / 'docs/adr').glob('*.md')) + sorted((installed / 'docs/agents').glob('*.md'))
        for index, document in enumerate(named):
            self.assertTrue(document.is_file(), document)
            flat_facts = facts(as_flat)
            shutil.copyfile(document, as_flat)
            refused = cli('plan', '--facts', flat_facts, '--record', self.root / f'flat-{index}.json')
            self.assertEqual(refused.returncode, 2, document.name + ' as a flat file')
            self.assertIn('workflow document', refused.stderr)
            blocked = doctor(flat_facts, flat)
            self.assertEqual(blocked.returncode, 2, document.name + ': ' + blocked.stdout)
            self.assertIn('tdd required not_component', blocked.stdout)
            shutil.copyfile(document, as_skill)
            refused = cli('plan', '--facts', facts(as_skill), '--record', self.root / f'skill-{index}.json')
            self.assertEqual(refused.returncode, 2, document.name + ' as SKILL.md')
            self.assertIn('workflow document', refused.stderr)
            self.assertFalse(list(self.root.glob('flat-*.json')) + list(self.root.glob('skill-*.json')))
        # A genuine component still registers from the installed entry: the canonical SKILL.md and a
        # flat file named after the component.
        as_skill.write_text('Synthetic tdd source.\n')
        canonical = facts(as_skill)
        accepted = cli('plan', '--facts', canonical, '--record', self.root / 'canonical.json')
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        report = doctor(canonical, skills)
        self.assertEqual(report.returncode, 0, report.stdout)
        self.assertIn('tdd required available', report.stdout)
        as_flat.write_text('Synthetic tdd source, flat.\n')
        accepted = cli('plan', '--facts', facts(as_flat), '--record', self.root / 'flat.json')
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        report = doctor(facts(as_flat), flat)
        self.assertEqual(report.returncode, 0, report.stdout)
        self.assertIn('tdd required available', report.stdout)


if __name__ == "__main__":
    unittest.main()
