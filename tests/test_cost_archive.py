"""Usage archive of the cost rollup through the public CLI, with synthetic host records under a temporary root."""
import calendar
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
ARCHIVE, ROLLUP = SCRIPTS / 'cost_archive.py', SCRIPTS / 'cost_rollup.py'
HOST = 'devbox'
# Fixed synthetic session ids in the host's formats: sess_<uuid> and sess_subagent_agent_<uuid>.
MAIN = 'sess_11111111-1111-4111-8111-000000000001'
CHILD = 'sess_subagent_agent_22222222-2222-4222-8222-000000000002'
AGENT = CHILD[len('sess_subagent_agent_'):]
OTHER = 'sess_44444444-4444-4444-8444-000000000004'
ABSENT = 'sess_55555555-5555-4555-8555-000000000005'
AT = ['2026-12-02T10:%02d:00Z' % minute for minute in range(0, 30, 5)]  # Six moments five minutes apart.
TOTALS = ('requests_count', 'input_tokens', 'output_tokens', 'total_tokens', 'cache_read_tokens', 'cache_write_tokens',
          'unknown_fields', 'unmapped_requests')
# What must never reach the archive: the text of a prompt, a response, a tool call, an error and a header.
SECRETS = ('PROMPT-MARKER-9c1d', 'RESPONSE-MARKER-9c1d', 'COMMAND-MARKER-9c1d', 'ERROR-MARKER-9c1d',
           'CREDENTIAL-MARKER-9c1d')
WHITELIST = {'host', 'session', 'parent', 'request', 'when', 'model', 'query', 'attempt', 'finish', 'failed', 'usage',
             'place', 'record_sha256'}
FIELDS = {'input_tokens', 'output_tokens', 'total_tokens', 'cache_read_tokens', 'cache_write_tokens'}


def usage(tokens):
    return {'inputTokens': tokens, 'outputTokens': tokens // 10, 'totalTokens': tokens + tokens // 10,
            'cacheReadTokens': tokens // 2, 'cacheWriteTokens': 0}


def record(session, request, at, tokens, **extra):
    """One model-io record, carrying text in every place the archive must not copy."""
    return dict({'type': 'model_io', 'sessionId': session, 'requestId': request, 'completedAt': at, 'attempt': 1,
                 'querySource': 'main_turn', 'model': {'providerId': 'provider', 'modelId': 'model'},
                 'request': {'messages': [{'role': 'user', 'content': SECRETS[0]}]},
                 'response': {'finishReason': 'stop', 'text': SECRETS[1], 'headers': {'authorization': SECRETS[4]},
                              'usage': usage(tokens), 'toolCalls': [{'function': {'arguments': SECRETS[2]}}]}},
                **extra)


def failed(session, request, at, tokens):
    """One model-io record of a request that failed: the error text is the host's, not the archive's."""
    return dict(record(session, request, at, tokens), error=SECRETS[3], attempt=2, querySource='compaction')


def entry(session, at, tokens):
    """One model_complete entry of a child's transcript: the host writes no requestId into it."""
    return {'type': 'model_complete', 'sessionId': session, 'timestamp': at,
            'payload': {'stopReason': 'stop', 'model': {'providerId': 'provider', 'modelId': 'model'},
                        'text': SECRETS[1], 'usage': usage(tokens)},
            'messages': [{'content': SECRETS[0]}]}


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # Resolved: the tools resolve --root, and the temporary directory may be reached through a link, as it is
        # on macOS (/var/folders to /private/var/folders).
        self.base = Path(self.temp.name).resolve()
        self.home, self.store = self.base / 'zcode', self.base / 'archive'  # A source root and an archive of our own.

    def run_tool(self, script, *args):
        return subprocess.run([sys.executable, str(script), *map(str, args)], cwd=self.temp.name,
                              capture_output=True, text=True)

    def call(self, command, *args, code=0):
        result = self.run_tool(ARCHIVE, command, '--archive', self.store, *args)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def archive(self, *args, **options):
        return self.call('archive', '--root', self.home, '--host', HOST, *args, **options)

    def rolled(self, *args, **options):
        return self.call('rollup', *args, **options)

    def verified(self, *args, **options):
        return self.call('verify', *args, **options)

    def cleaned(self, *args, **options):
        return self.call('cleanup', *args, **options)

    def assert_unavailable(self, result, code, *reason_parts):
        """The run exited with code and its stdout is the unavailable object, whose reason names each part."""
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        reading = json.loads(result.stdout)
        self.assertEqual(reading, {'basis': 'unavailable', 'reason': reading['reason']})
        for part in reason_parts:
            self.assertIn(part, reading['reason'])

    def live(self):
        """cost_rollup.py over the live root: the numbers the archive has to reproduce."""
        result = self.run_tool(ROLLUP, '--root', self.home, '--host', HOST, '--all')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def totals(self, data):
        return {name: data[name] for name in TOTALS}

    def rollout(self, session, records):
        path = self.home / 'cli' / 'rollout' / ('model-io-' + session + '.jsonl')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(json.dumps(item) + '\n' for item in records))
        return path

    def transcript(self, parent, agent, records):
        path = self.home / 'cli' / 'agents' / parent / ('agent_' + agent) / 'transcript.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(json.dumps(item) + '\n' for item in records))
        return path

    def append(self, path, *records):
        with path.open('a') as stream:
            stream.write(''.join(json.dumps(item) + '\n' for item in records))

    def seed(self, main=(100, 200, 300), child=(50, 60), other=(400,)):
        """Three requests of a main session, two entries of its child's transcript and one request of another
        session: six requests, 1110 input tokens, two of them without a request id."""
        paths = [self.rollout(MAIN, [record(MAIN, 'req-%d' % index, AT[index], tokens)
                                     for index, tokens in enumerate(main)]),
                 self.transcript(MAIN, AGENT, [entry(CHILD, AT[index], tokens) for index, tokens in enumerate(child)]),
                 self.rollout(OTHER, [record(OTHER, 'req-other', AT[0], tokens) for tokens in other])]
        return paths

    def files(self):
        return sorted(str(path.relative_to(self.store)) for path in self.store.rglob('*') if path.is_file())

    def batches(self):
        return [name for name in self.files() if name.endswith('.entries.jsonl')]

    def entries(self, name):
        return [json.loads(line) for line in (self.store / name).read_text().splitlines()]

    def manifest(self, name):
        return json.loads((self.store / name.replace('.entries.jsonl', '.manifest.json')).read_text())

    def expire(self, name):
        """Move the creation moment of a batch into the past: every batch is kept at least thirty days, so
        time, not a shorter retention, is what makes it expire."""
        path = self.store / name.replace('.entries.jsonl', '.manifest.json')
        manifest = json.loads(path.read_text())
        manifest['created_at'] = '2026-01-01T00:00:00Z'
        path.write_text(json.dumps(manifest))

    def snapshot(self):
        """Every file under the source root with its digest: what the archive must leave as it found it."""
        return {str(path.relative_to(self.home)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in self.home.rglob('*') if path.is_file()}

    def test_archive_keeps_the_whitelist_only_in_private_directories(self):
        paths = self.seed()
        before = self.snapshot()
        report = self.archive()
        self.assertEqual((report['entries_added'], report['entries_already_archived'], report['retention_days']),
                         (6, 0, 30))
        self.assertEqual(self.snapshot(), before)  # The source root is read, never written.
        [batch] = self.batches()
        self.assertEqual(batch, HOST + '/batches/' + report['batch'] + '.entries.jsonl')
        for folder in (self.store, self.store / HOST, self.store / HOST / 'batches'):
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        for name in self.files():
            self.assertEqual(stat.S_IMODE((self.store / name).stat().st_mode), 0o600, name)
            text = (self.store / name).read_text()
            for secret in SECRETS:
                self.assertNotIn(secret, text, name)
        entries = self.entries(batch)
        self.assertEqual(len(entries), 6)
        for taken in entries:
            self.assertEqual(set(taken), WHITELIST)
            self.assertEqual(set(taken['usage']), FIELDS)
        self.assertEqual(sorted(taken['session'] for taken in entries), sorted([MAIN] * 3 + [CHILD] * 2 + [OTHER]))
        self.assertEqual({taken['parent'] for taken in entries if taken['session'] == CHILD}, {MAIN})
        self.assertEqual({taken['parent'] for taken in entries if taken['session'] != CHILD}, {None})
        manifest = self.manifest(batch)
        self.assertEqual((manifest['fields'], manifest['host'], manifest['entries_count'], manifest['schema']),
                         ('personal-coding/cost-archive-fields/1', HOST, 6, 'personal-coding/cost-archive-manifest/2'))
        self.assertEqual(manifest['entries_sha256'], hashlib.sha256((self.store / batch).read_bytes()).hexdigest())
        by_path = {source['path']: source for source in manifest['sources']}
        for path in paths:
            source = by_path[str(path)]
            self.assertEqual((source['size'], source['sha256']),
                             (path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest()))
            self.assertEqual((source['bad_lines'], source['other_record_types'], source['records_not_taken']),
                             (0, {}, 0))
        # The digest of an entry is the digest of its record line, so a source still at hand can be checked on it.
        first = next(taken for taken in entries if taken['request'] == 'req-0')
        line = paths[0].read_bytes().splitlines(keepends=True)[first['place'][1]]
        self.assertEqual(first['record_sha256'], hashlib.sha256(line.rstrip(b'\r\n')).hexdigest())
        self.assertEqual((first['session'], first['model'], first['query'], first['attempt'], first['finish'],
                          first['failed'], first['when']),
                         (MAIN, 'provider/model', 'main_turn', 1, 'stop', False, float(calendar.timegm((2026, 12, 2, 10, 0, 0)))))
        self.assertEqual(first['place'], [str(paths[0]), 0])

    def test_a_failed_request_keeps_its_flag_and_not_its_error_text(self):
        path = self.rollout(MAIN, [failed(MAIN, 'req-0', AT[0], 100)])
        self.archive()
        [taken] = self.entries(self.batches()[0])
        self.assertEqual((taken['failed'], taken['attempt'], taken['query'], taken['finish']), (True, 2, 'compaction', 'stop'))
        archived = ''.join((self.store / name).read_text() for name in self.files())
        for secret in SECRETS:
            self.assertNotIn(secret, archived)
        self.assertIn(SECRETS[3], path.read_text())  # The text is in the host's record, which stays as it is.

    def test_rollup_survives_the_host_deleting_its_record_files(self):
        paths = self.seed()
        before = self.live()
        self.archive()
        for path in paths:  # The host deletes the record files of ended sessions.
            path.unlink()
        self.assert_unavailable(self.run_tool(ROLLUP, '--root', self.home, '--all'), 1, 'no request records')
        after = self.rolled('--all')
        for name in (*TOTALS, 'coverage', 'by_model', 'by_query_source', 'scope'):
            self.assertEqual(after[name], before[name], name)
        self.assertEqual(self.totals(after), {'requests_count': 6, 'input_tokens': 1110, 'output_tokens': 111,
                                              'total_tokens': 1221, 'cache_read_tokens': 555, 'cache_write_tokens': 0,
                                              'unknown_fields': [], 'unmapped_requests': 6})
        self.assertEqual(after['observations']['records_without_request_id'], 2)
        self.assertEqual(after['source_paths'], [str(self.store / self.batches()[0])])
        # Without a live root to compare with, whether the sources are still there is unknown, not 0.
        self.assertEqual((after['archive']['sources_still_live'], after['archive']['sources_rotated']), (None, None))
        merged = self.rolled('--all', '--root', self.home, '--host', HOST)
        self.assertEqual(self.totals(merged), self.totals(before))
        self.assertEqual((merged['archive']['sources_archived'], merged['archive']['sources_still_live'],
                          merged['archive']['sources_rotated']), (3, 0, 3))

    def test_archiving_the_same_sources_again_adds_nothing(self):
        self.seed()
        self.archive()
        again = self.archive()
        self.assertEqual((again['entries_added'], again['entries_already_archived'], again['batch']), (0, 6, None))
        self.assertEqual(len(self.batches()), 1)
        self.assertEqual(self.totals(self.rolled('--all')), self.totals(self.live()))

    def test_a_source_that_grew_is_archived_by_its_new_requests_only(self):
        path = self.seed()[0]
        self.archive()
        self.append(path, record(MAIN, 'req-3', AT[3], 500), record(MAIN, 'req-4', AT[4], 600))
        report = self.archive()
        self.assertEqual((report['entries_added'], report['entries_already_archived']), (2, 6))
        self.assertEqual(len(self.batches()), 2)
        self.assertEqual({taken['request'] for taken in self.entries(HOST + '/batches/' + report['batch']
                                                                         + '.entries.jsonl')}, {'req-3', 'req-4'})
        self.assertEqual(self.totals(self.rolled('--all')), self.totals(self.live()))

    def test_a_half_written_source_line_is_counted_and_taken_once_it_is_whole(self):
        path = self.seed()[0]
        with path.open('a') as stream:
            stream.write(json.dumps(record(MAIN, 'req-3', AT[3], 500))[:40])  # The host is still writing it.
        report = self.archive()
        self.assertEqual(next(source for source in report['sources'] if source['path'] == str(path))['bad_lines'], 1)
        with path.open('a') as stream:
            stream.write(json.dumps(record(MAIN, 'req-3', AT[3], 500))[40:] + '\n')
        self.assertEqual(self.archive()['entries_added'], 1)
        self.assertEqual(self.totals(self.rolled('--all')), self.totals(self.live()))

    def test_a_request_archived_with_other_values_is_rejected_and_nothing_is_written(self):
        path = self.seed()[0]
        self.archive()
        before = self.files()
        lines = path.read_text().splitlines()
        path.write_text('\n'.join([json.dumps(record(MAIN, 'req-0', AT[0], 101)), *lines[1:]]) + '\n')
        result = self.run_tool(ARCHIVE, 'archive', '--archive', self.store, '--root', self.home, '--host', HOST)
        self.assert_unavailable(result, 3, 'other values', MAIN + '/req-0')
        self.assertEqual(self.files(), before)
        self.assertEqual(self.rolled('--all')['input_tokens'], 1110)  # The value archived first stands.

    def test_a_request_recorded_twice_under_the_root_is_archived_once_and_the_conflict_counted(self):
        _, transcript, _ = self.seed()
        self.append(transcript, dict(entry(MAIN, AT[0], 77), requestId='req-0'))
        report = self.archive()
        self.assertEqual((report['entries_added'], report['counts']['duplicate_records_dropped'],
                          report['counts']['conflicting_duplicates']), (6, 1, 1))
        self.assertEqual(self.rolled('--all')['observations']['conflicting_duplicates'],
                         self.live()['observations']['conflicting_duplicates'])

    def test_verify_fails_closed_on_a_changed_entries_file(self):
        self.seed()
        self.archive()
        batch = self.batches()[0]
        path = self.store / batch
        path.write_text(path.read_text().replace('provider/model', 'provider/modeL', 1))
        report = self.verified(code=1)
        self.assertFalse(report['ok'])
        self.assertTrue(any('sha256' in problem and batch in problem for problem in report['problems']), report['problems'])
        self.assert_unavailable(self.run_tool(ARCHIVE, 'rollup', '--archive', self.store, '--all'), 1,
                                'does not verify')

    def test_verify_fails_closed_on_an_entries_file_missing_or_orphaned(self):
        self.seed()
        self.archive()
        [batch] = self.batches()
        entries, manifest = self.store / batch, self.store / batch.replace('.entries.jsonl', '.manifest.json')
        entries.unlink()
        report = self.verified(code=1)
        self.assertEqual([item['state'] for item in report['batches']], ['missing'])
        self.assertTrue(any('entries file missing' in problem for problem in report['problems']), report['problems'])
        self.assert_unavailable(self.run_tool(ARCHIVE, 'rollup', '--archive', self.store, '--all'), 1,
                                'does not verify')
        # Recovery by hand: the entries are gone and the sources are still there, so the manifest of the empty
        # batch goes and the next run archives the requests again.
        self.assert_unavailable(self.run_tool(ARCHIVE, 'archive', '--archive', self.store, '--root', self.home,
                                             '--host', HOST), 1, 'does not verify')
        manifest.unlink()
        self.assertEqual(self.archive()['entries_added'], 6)
        self.assertEqual(self.verified()['ok'], True)
        [rebuilt] = self.batches()
        orphan = self.store / rebuilt.replace(rebuilt.rsplit('/', 1)[1], 'other.entries.jsonl')
        shutil.copy(self.store / rebuilt, orphan)
        report = self.verified(code=1)
        self.assertTrue(any('without a manifest' in problem and 'other.entries.jsonl' in problem
                            for problem in report['problems']), report['problems'])
        orphan.unlink()
        (self.store / rebuilt.replace('.entries.jsonl', '.manifest.json')).unlink()
        report = self.verified(code=1)
        self.assertTrue(any('without a manifest' in problem for problem in report['problems']), report['problems'])
        self.assertEqual(report['batches'], [])

    def test_verify_rejects_content_outside_the_whitelist_even_with_a_matching_digest(self):
        self.seed()
        self.archive()
        batch = self.batches()[0]
        entries = self.entries(batch)

        def store_edited():
            path = self.store / batch
            path.write_text(''.join(json.dumps(taken, sort_keys=True) + '\n' for taken in entries))
            manifest = self.manifest(batch)
            manifest['entries_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
            (self.store / batch.replace('.entries.jsonl', '.manifest.json')).write_text(json.dumps(manifest))

        entries[0]['text'] = SECRETS[1]
        store_edited()
        problems = self.verified(code=1)['problems']
        self.assertTrue(any('text' in problem for problem in problems), problems)
        del entries[0]['text']
        entries[1]['model'] = 'x' * 201
        store_edited()
        problems = self.verified(code=1)['problems']
        self.assertTrue(any('model' in problem for problem in problems), problems)
        entries[1]['model'] = 'provider/model'
        entries[2]['usage']['input_tokens'] = -5
        store_edited()
        problems = self.verified(code=1)['problems']
        self.assertTrue(any('usage' in problem for problem in problems), problems)

    def test_cleanup_removes_only_the_expired_entries_and_keeps_their_manifest_and_a_log(self):
        path = self.seed()[0]
        old = self.archive()
        old_name = HOST + '/batches/' + old['batch'] + '.entries.jsonl'
        self.expire(old_name)
        self.append(path, record(MAIN, 'req-3', AT[3], 500))
        new = self.archive()
        new_name = HOST + '/batches/' + new['batch'] + '.entries.jsonl'
        report = self.cleaned()
        self.assertEqual([removed['batch'] for removed in report['removed']], [old['batch']])
        self.assertFalse((self.store / old_name).exists())
        self.assertTrue((self.store / new_name).is_file())
        manifest = self.manifest(old_name)
        self.assertEqual(manifest['entries_count'], 6)  # What the removed batch held stays on record.
        [line] = (self.store / 'cleanup.jsonl').read_text().splitlines()
        logged = json.loads(line)
        self.assertEqual({name: logged[name] for name in ('host', 'batch', 'entries_sha256', 'entries_count', 'retention_days')},
                         {'host': HOST, 'batch': old['batch'], 'entries_sha256': manifest['entries_sha256'],
                          'entries_count': 6, 'retention_days': 30})
        self.assertEqual({(item['batch'], item['state']) for item in self.verified()['batches']},
                         {(old['batch'], 'cleaned'), (new['batch'], 'present')})
        self.assertEqual(self.totals(self.rolled('--all')), {'requests_count': 1, 'input_tokens': 500, 'output_tokens': 50,
                                                             'total_tokens': 550, 'cache_read_tokens': 250,
                                                             'cache_write_tokens': 0, 'unknown_fields': [],
                                                             'unmapped_requests': 1})
        self.assertEqual(self.cleaned()['removed'], [])
        self.assertEqual(len((self.store / 'cleanup.jsonl').read_text().splitlines()), 1)
        self.assertTrue(path.is_file())  # The host's records are not the archive's to delete.

    def test_cleanup_dry_run_removes_nothing_and_hosts_can_be_picked(self):
        path = self.seed()[0]
        old = self.archive()
        name = HOST + '/batches/' + old['batch'] + '.entries.jsonl'
        self.expire(name)
        self.append(path, record(MAIN, 'req-3', AT[3], 500))
        self.archive()
        report = self.cleaned('--dry-run')
        self.assertEqual([batch for batch in report['expired']], [old['batch']])
        self.assertTrue((self.store / name).is_file())
        self.assertFalse((self.store / 'cleanup.jsonl').exists())
        self.assertEqual(self.cleaned('--host', 'elsewhere')['removed'], [])
        self.assertTrue((self.store / name).is_file())
        self.cleaned()
        self.assertEqual(self.verified()['ok'], True)

    def test_cleanup_and_archive_refuse_an_archive_that_does_not_verify(self):
        self.seed()
        self.archive()
        name = self.batches()[0]
        (self.store / name).write_text('{"not": "an entry"}\n')
        result = self.run_tool(ARCHIVE, 'cleanup', '--archive', self.store)
        self.assert_unavailable(result, 1, 'does not verify')
        self.assertFalse((self.store / 'cleanup.jsonl').exists())
        result = self.run_tool(ARCHIVE, 'archive', '--archive', self.store, '--root', self.home, '--host', HOST)
        self.assert_unavailable(result, 1, 'does not verify')
        self.assertEqual(len(self.batches()), 1)

    def test_a_cleaned_batch_is_restored_from_a_copy_made_before_the_cleanup(self):
        self.seed()
        self.archive()
        name = self.batches()[0]
        self.expire(name)
        copy = self.base / 'copy'
        shutil.copytree(self.store, copy)
        self.cleaned()
        self.assertEqual(self.verified()['batches'][0]['state'], 'cleaned')
        shutil.copy2(copy / name, self.store / name)  # Rollback: put the entries back where the manifest looks.
        self.assertEqual(self.verified()['batches'][0]['state'], 'present')
        self.assertEqual(self.totals(self.rolled('--all')), self.totals(self.live()))

    def test_live_records_and_the_archive_are_merged_by_request_key(self):
        path = self.seed()[0]
        self.archive()
        self.append(path, record(MAIN, 'req-3', AT[3], 700))
        merged = self.rolled('--all', '--root', self.home, '--host', HOST)
        self.assertEqual(self.totals(merged), self.totals(self.live()))
        self.assertEqual((merged['archive']['sources_still_live'], merged['archive']['sources_rotated']), (3, 0))
        self.assertEqual(len(merged['source_paths']), 4)

    def test_the_sources_compared_with_the_live_root_are_those_of_its_own_host(self):
        here = self.seed()
        self.archive()
        self.home = self.base / 'laptop'
        there = self.seed()  # The same session ids under another root: a request is one per host.
        self.call('archive', '--root', self.home, '--host', 'laptop')
        root, host = self.base / 'zcode', HOST
        merged = self.call('rollup', '--all', '--root', root, '--host', host)['archive']
        self.assertEqual((merged['hosts'], merged['batches'], merged['entries']), (sorted([host, 'laptop']), 2, 12))
        # Every host is summed: --host does not filter the archive. The sources are counted for its host alone, and
        # the files of the other host, on this machine as they are, say nothing about what is still under --root.
        self.assertEqual((merged['sources_archived'], merged['sources_still_live'], merged['sources_rotated']), (3, 3, 0))
        for path in here:  # The host rotated its record files; the other host did not.
            path.unlink()
        rotated = self.call('rollup', '--all', '--root', root, '--host', host)['archive']
        self.assertEqual((rotated['sources_archived'], rotated['sources_still_live'], rotated['sources_rotated']), (3, 0, 3))
        self.assertEqual((rotated['hosts'], rotated['batches'], rotated['entries']), (sorted([host, 'laptop']), 2, 12))
        # Without --root nothing is compared; the sources counted are the host's where it is named, else every batch's.
        self.assertEqual((self.rolled('--all', '--host', host)['archive']['sources_archived'],
                          self.rolled('--all')['archive']['sources_archived']), (3, 6))
        self.assertEqual(self.rolled('--all')['archive']['sources_still_live'], None)

    def test_stage_windows_and_a_named_session_work_on_archived_requests(self):
        paths = self.seed()
        self.archive()
        for path in paths:
            path.unlink()
        mapping = Path(self.temp.name) / 'map.json'
        mapping.write_text(json.dumps({'sessions': {MAIN: {'stages': [
            {'stage': 'implement', 'from': '2026-12-02T09:59:00Z', 'until': '2026-12-02T10:06:00Z'},
            {'stage': 'verify', 'from': '2026-12-02T10:06:00Z', 'until': '2026-12-02T10:20:00Z'}]}}}))
        data = self.rolled('--session', MAIN, '--map', mapping)
        self.assertEqual({stage['scope']['stage']: stage['requests_count'] for stage in data['by_stage']},
                         {'implement': 2, 'unknown': 2, 'verify': 1})  # The child comes along, unmapped.
        self.assertEqual(data['scope']['children'], [CHILD])
        self.assert_unavailable(self.run_tool(ARCHIVE, 'rollup', '--archive', self.store, '--session', ABSENT), 1,
                                'no request records for session ' + ABSENT)

    def test_usage_errors_exit_2(self):
        self.seed()
        for args in (('archive', '--root', self.home),  # No host label.
                     ('archive', '--root', self.home, '--host', 'a/b'),  # Not a label.
                     ('archive', '--root', self.home, '--host', HOST, '--retention-days', 29),  # Under the floor.
                     ('rollup', '--session', MAIN, '--all'),  # Both.
                     ('rollup',),  # Neither.
                     ('rollup', '--all', '--root', self.home),  # A live root without its label.
                     ('rollup', '--session', 'nope')):
            result = self.run_tool(ARCHIVE, '--archive', self.store, *args)
            self.assertEqual(result.returncode, 2, ' '.join(map(str, args)) + result.stdout + result.stderr)

    def test_nothing_to_read_is_unavailable_and_creates_nothing(self):
        self.seed()
        self.assert_unavailable(self.run_tool(ARCHIVE, 'archive', '--archive', self.store, '--root',
                                              self.base / 'elsewhere', '--host', HOST), 1,
                                'rollout directory not found')
        report = self.verified(code=1)  # verify reports what it found, also when there is nothing to check.
        self.assertEqual((report['ok'], report['batches']), (False, []))
        self.assertTrue(any('archive not found' in problem for problem in report['problems']), report['problems'])
        self.assert_unavailable(self.run_tool(ARCHIVE, 'rollup', '--archive', self.store, '--all'), 1,
                                'archive not found')
        self.assertFalse(self.store.exists())

    def test_an_open_archive_directory_is_reported(self):
        self.seed()
        self.archive()
        (self.store / HOST).chmod(0o755)
        report = self.verified(code=1)
        self.assertTrue(any('group or others' in problem for problem in report['problems']), report['problems'])
        self.archive()
        self.assertEqual(stat.S_IMODE((self.store / HOST).stat().st_mode), 0o700)  # Closed again by the next run.
        self.assertEqual(self.verified()['ok'], True)

    def test_help_names_every_command(self):
        result = self.run_tool(ARCHIVE, '--help')
        self.assertEqual(result.returncode, 0, result.stderr)
        for command in ('archive', 'verify', 'cleanup', 'rollup'):
            helped = self.run_tool(ARCHIVE, command, '--help')
            self.assertEqual(helped.returncode, 0, helped.stderr)
            self.assertIn('usage: cost_archive.py %s ' % command, helped.stdout)
            self.assertIn(command, result.stdout)

    def test_without_options_the_archive_is_under_the_state_directory_of_the_home(self):
        """Run without --archive and --root under a home of our own: the default places are the documented
        ones, and the real home is never touched."""
        self.home = self.base / '.zcode'
        self.seed()
        result = subprocess.run([sys.executable, str(ARCHIVE), 'archive', '--host', HOST], cwd=self.base,
                                capture_output=True, text=True, env=dict(os.environ, HOME=str(self.base)))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        store = self.base / '.local' / 'state' / 'personal-coding' / 'cost-archive'
        self.assertEqual(json.loads(result.stdout)['archive'], str(store))
        self.assertEqual([path.relative_to(store).parts[0] for path in store.rglob('*.entries.jsonl')], [HOST])
        for folder in (store, store / HOST, store / HOST / 'batches'):
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700, folder)

    def test_a_retention_under_thirty_days_is_refused_on_both_sides(self):
        self.seed()
        self.archive()
        name = self.batches()[0]
        self.assertEqual(self.manifest(name)['retention_days'], 30)
        path = self.store / name.replace('.entries.jsonl', '.manifest.json')
        path.write_text(path.read_text().replace('"retention_days": 30', '"retention_days": 0'))
        report = self.verified(code=1)
        self.assertTrue(any('less than 30 days' in problem for problem in report['problems']), report['problems'])
        self.assert_unavailable(self.run_tool(ARCHIVE, 'cleanup', '--archive', self.store), 1, 'does not verify')
        self.assertTrue((self.store / name).is_file())
    def rewrite(self, name, change):
        """The manifest of one batch as change leaves it, written back where it was."""
        path = self.store / name.replace('.entries.jsonl', '.manifest.json')
        manifest = json.loads(path.read_text())
        change(manifest)
        path.write_text(json.dumps(manifest))

    def test_a_log_completion_that_names_no_session_id_is_counted_where_it_is_read_and_never_archived(self):
        self.seed()
        log = self.home / 'cli' / 'log' / 'zcode-2026-12-17.jsonl'
        log.parent.mkdir(parents=True)
        log.write_text(json.dumps({'timestamp': AT[1], 'sessionId': 'main', 'event': 'model.sdk.generate.completed',
                                   'context': {'requestId': 'aux-1', 'querySource': 'session_title', 'finishReason': 'stop',
                                               'usage': usage(700)}}) + '\n')
        data = self.live()
        self.assertEqual((data['requests_count'], data['observations']['auxiliary']['requests_count'],
                          data['observations']['auxiliary']['unattributed_records']), (6, 0, 1))
        self.assertEqual(self.archive()['entries_added'], 6)
        self.assertEqual(self.verified()['ok'], True)  # A session that is no session id is never an entry.
        self.assertEqual({taken['session'] for taken in self.entries(self.batches()[0])}, {MAIN, CHILD, OTHER})
        self.assertEqual(self.totals(self.rolled('--all')), self.totals(data))
        self.assertEqual(self.archive()['entries_already_archived'], 6)  # The next run is not refused either.

    def test_a_record_whose_session_id_is_damaged_is_filed_under_the_session_of_its_file(self):
        path, transcript, _ = self.seed()
        self.append(path, dict(record(MAIN, 'req-9', AT[3], 500), sessionId='not-a-session'))
        self.append(transcript, dict(entry(CHILD, AT[3], 70), sessionId='not-a-session'))
        data = self.live()
        self.assertEqual((data['requests_count'], data['input_tokens'], data['scope']['sessions']),
                         (8, 1680, sorted([MAIN, CHILD, OTHER])))
        self.archive()
        self.assertEqual(self.verified()['ok'], True)
        entries = self.entries(self.batches()[0])
        self.assertEqual(next(taken['session'] for taken in entries if taken['request'] == 'req-9'), MAIN)
        late = next(taken for taken in entries if taken['place'] == [str(transcript), 2])
        self.assertEqual((late['session'], late['parent']), (CHILD, MAIN))
        self.assertEqual(self.totals(self.rolled('--all')), self.totals(data))

    def test_nothing_reaches_a_batch_that_verify_would_refuse(self):
        """The whitelist check before a batch is written. No reader of cost_rollup hands over such a hit, so one is
        planted where the readers hand theirs over."""
        self.seed()
        sys.path.insert(0, str(SCRIPTS))
        self.addCleanup(sys.path.remove, str(SCRIPTS))
        import cost_archive
        harvest = cost_archive.harvest

        def with_a_parent_that_is_no_session(root, host, named, everything, links, notes):
            hits, sources, parents = harvest(root, host, named, everything, links, notes)
            parents[(host, MAIN)] = 'not-a-session'
            return hits, sources, parents

        argv = ['cost_archive.py', 'archive', '--archive', str(self.store), '--root', str(self.home), '--host', HOST]
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, 'argv', argv), mock.patch.object(cost_archive, 'harvest', with_a_parent_that_is_no_session), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cost_archive.main()
        self.assertEqual(code, 1, out.getvalue() + err.getvalue())
        self.assertIn('not whitelisted requests, nothing is added', json.loads(out.getvalue())['reason'])
        self.assertIn('parent is neither a session id nor null', json.loads(out.getvalue())['reason'])
        self.assertEqual(self.files(), [])

    def test_verify_fails_closed_on_manifest_values_the_writer_never_records(self):
        self.seed()
        self.archive()
        name = self.batches()[0]
        path = self.store / name.replace('.entries.jsonl', '.manifest.json')
        written = path.read_text()
        batch = name.rsplit('/', 1)[1][:-len('.entries.jsonl')]  # What a problem names the batch by.

        def source(manifest, key, value):
            manifest['sources'][0][key] = value

        def count(manifest, key, value):
            manifest['counts'][key] = value

        for label, change in (('root', lambda manifest: manifest.update(root=5)),
                              ('size', lambda manifest: source(manifest, 'size', -1)),
                              ('sha256', lambda manifest: source(manifest, 'sha256', 'abc')),
                              ('modified_at', lambda manifest: source(manifest, 'modified_at', 'today')),
                              ('records', lambda manifest: source(manifest, 'records', 0)),  # Fewer than it gave.
                              ('other_record_types', lambda manifest: source(manifest, 'other_record_types', {'x': 'many'})),
                              ('empty_files', lambda manifest: count(manifest, 'empty_files', 'none')),
                              ('children_without_records', lambda manifest: count(manifest, 'children_without_records', None)),
                              ('a child without its parent', lambda manifest: count(manifest, 'children_without_records', [[HOST, CHILD]])),
                              ('a child of another host', lambda manifest: count(manifest, 'children_without_records', [['elsewhere', CHILD, None]])),
                              ('records_without_request_id', lambda manifest: count(manifest, 'records_without_request_id', 'two')),
                              ('conflicting_duplicates', lambda manifest: count(manifest, 'conflicting_duplicates', 5))):
            with self.subTest(label):
                path.write_text(written)
                self.rewrite(name, change)
                report = self.verified(code=1)
                self.assertTrue(any('manifest of batch ' + batch + ' of host ' + HOST in problem
                                    for problem in report['problems']), report['problems'])
                for args in (('archive', '--root', self.home, '--host', HOST), ('rollup', '--all'), ('cleanup',)):
                    result = self.run_tool(ARCHIVE, *args, '--archive', self.store)
                    self.assert_unavailable(result, 1, 'does not verify')
                    self.assertNotIn('Traceback', result.stderr)
                self.assertEqual(self.batches(), [name])

    def test_verify_reports_a_manifest_that_is_open_to_group_or_others(self):
        self.seed()
        self.archive()
        path = self.store / self.batches()[0].replace('.entries.jsonl', '.manifest.json')
        path.chmod(0o644)
        report = self.verified(code=1)
        self.assertTrue(any('group or others' in problem and path.name in problem for problem in report['problems']),
                        report['problems'])
        self.assert_unavailable(self.run_tool(ARCHIVE, 'rollup', '--archive', self.store, '--all'), 1, 'does not verify')
        path.chmod(0o600)
        self.assertEqual(self.verified()['ok'], True)


if __name__ == '__main__':
    unittest.main()
