"""Auxiliary requests of the host's daily log in the cost rollup and in its archive, and the duplicate count of an
archive over several batches, through the public CLI with synthetic host records under a temporary root."""
import json
import unittest

try:
    import tests.test_cost_archive as base
except ImportError:  # unittest discover -s tests imports the modules by their bare names.
    import test_cost_archive as base

ARCHIVE, ROLLUP = base.ARCHIVE, base.ROLLUP
AT, CHILD, HOST, MAIN, OTHER, SECRETS = base.AT, base.CHILD, base.HOST, base.MAIN, base.OTHER, base.SECRETS
entry, record, usage = base.entry, base.record, base.usage

EVENT = 'model.sdk.generate.completed'


def completion(session, request, at, tokens, source='project_memory_extract', **context):
    """One generateText completion of a daily log as the host writes it: the response body is the host's text."""
    return {'timestamp': at, 'level': 'info', 'module': 'adapters.model', 'sessionId': session, 'event': EVENT,
            'context': dict({'requestId': request, 'querySource': source, 'providerId': 'provider', 'modelId': 'model',
                             'finishReason': 'stop', 'attempt': 1, 'responseBody': {'text': SECRETS[1]},
                             'usage': usage(tokens)}, **context)}


class AuxiliaryTests(unittest.TestCase):
    # The helpers of the archive tests, bound to this class: the tests there are not run a second time here.
    setUp = base.ArchiveTests.setUp
    run_tool, call = base.ArchiveTests.run_tool, base.ArchiveTests.call
    archive, rolled, verified, live = (base.ArchiveTests.archive, base.ArchiveTests.rolled,
                                       base.ArchiveTests.verified, base.ArchiveTests.live)
    totals, rollout, append, seed = (base.ArchiveTests.totals, base.ArchiveTests.rollout, base.ArchiveTests.append,
                                     base.ArchiveTests.seed)
    transcript, files, batches, entries, manifest = (base.ArchiveTests.transcript, base.ArchiveTests.files,
                                                     base.ArchiveTests.batches, base.ArchiveTests.entries,
                                                     base.ArchiveTests.manifest)

    def daily(self, name, *records):
        """One daily log of the host under the root."""
        path = self.home / 'cli' / 'log' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(json.dumps(item) + '\n' for item in records))
        return path

    def live_with(self, *args):
        """cost_rollup.py over the live root with the selection of the caller."""
        result = self.run_tool(ROLLUP, '--root', self.home, '--host', HOST, *args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_auxiliary_requests_are_rolled_up_once_and_outlive_the_log(self):
        self.seed()
        log = self.daily('zcode-2026-12-17.jsonl', {'event': 'tool.call.started', 'sessionId': MAIN},
                         completion(MAIN, 'aux-1', AT[1], 700),
                         completion(OTHER, 'req-other', AT[0], 400, source='session_title'))  # Its model-io file holds it too.
        data = self.live()
        self.assertEqual((data['requests_count'], data['input_tokens']), (7, 1810))
        own = [item for item in data['by_query_source'] if item['scope'] == {'query_source': 'project_memory_extract'}]
        self.assertEqual((own[0]['requests_count'], own[0]['input_tokens']), (1, 700))
        self.assertFalse([item for item in data['by_query_source'] if item['scope'] == {'query_source': 'session_title'}])
        self.assertEqual({name: value for name, value in data['observations']['auxiliary'].items() if name != 'basis'},
                         {'requests_count': 1, 'by_source': {'project_memory_extract': 1}, 'usage_complete': 1,
                          'usage_complete_ratio': 1.0, 'records_also_recorded': 1, 'unattributed_records': 0})
        self.assertEqual((data['observations']['duplicate_records_dropped'], data['observations']['conflicting_duplicates']),
                         (1, 0))
        report = self.archive()
        self.assertEqual((report['entries_added'], len(self.batches())), (7, 1))
        logged = next(source for source in report['sources'] if source['path'] == str(log))
        self.assertEqual((logged['entries_added'], logged['records']), (1, 2))
        rolled = self.rolled('--all')
        self.assertEqual(self.totals(rolled), self.totals(data))
        seen = lambda report: {name: value for name, value in report['observations']['auxiliary'].items()
                               if name not in ('basis', 'unattributed_records')}
        self.assertEqual(seen(rolled), seen(data))
        self.assertIsNone(rolled['observations']['auxiliary']['unattributed_records'])  # No batch keeps it: unknown.
        self.assertEqual((rolled['observations']['duplicate_records_dropped'], rolled['archive']['entries']), (1, 7))
        merged = self.rolled('--all', '--root', self.home, '--host', HOST)['observations']['auxiliary']
        # The live log lines dropped for their own archived copies are not also recorded elsewhere.
        self.assertEqual(tuple(merged[name] for name in ('requests_count', 'records_also_recorded', 'unattributed_records')),
                         (1, 1, 0))
        log.unlink()  # The host keeps its logs for days only.
        after = self.rolled('--all')
        self.assertEqual(self.totals(after), self.totals(data))
        self.assertEqual(after['observations']['auxiliary']['requests_count'], 1)
        for name in self.files():
            self.assertFalse([secret for secret in SECRETS if secret in (self.store / name).read_text()], name)

    def test_auxiliary_requests_without_usage_are_unknown_and_never_zero(self):
        self.seed()
        self.daily('zcode-2026-12-17.jsonl', completion(MAIN, 'aux-1', AT[1], 700, usage=None),
                   completion(MAIN, 'aux-2', AT[2], 700, usage={'inputTokens': 300}),
                   completion(None, 'aux-3', AT[3], 900))  # Names no session: it cannot be placed, only counted.
        data = self.live()
        self.assertEqual((data['requests_count'], data['input_tokens']), (8, 1410))  # 1110 and the 300 that is known.
        self.assertEqual(data['unknown_fields'], sorted({'input_tokens', 'output_tokens', 'total_tokens', 'cache_read_tokens',
                                                        'cache_write_tokens'}))
        self.assertEqual((data['coverage']['usage_complete'], data['coverage']['usage_complete_ratio']), (6, 0.75))
        self.assertEqual(data['observations']['requests_without_usage'], 1)
        own = data['observations']['auxiliary']
        self.assertEqual((own['requests_count'], own['usage_complete'], own['usage_complete_ratio'],
                          own['unattributed_records']), (2, 0, 0.0, 1))
        self.archive()
        rolled = self.rolled('--all')
        self.assertEqual((rolled['requests_count'], rolled['input_tokens'], rolled['unknown_fields']),
                         (8, 1410, data['unknown_fields']))
        self.assertEqual(rolled['observations']['auxiliary']['usage_complete_ratio'], 0.0)
        self.assertIsNone(rolled['observations']['auxiliary']['unattributed_records'])  # No batch keeps it: unknown.
        merged = self.rolled('--all', '--root', self.home, '--host', HOST)
        self.assertEqual((merged['observations']['auxiliary']['unattributed_records'], merged['requests_count']), (1, 8))

    def test_a_request_the_log_and_a_record_file_hold_with_other_usage_is_named_not_averaged(self):
        self.seed()
        log = self.daily('zcode-2026-12-17.jsonl', completion(MAIN, 'req-0', AT[0], 1000))  # The model-io file says 100.
        data = self.live()
        seen = data['observations']
        self.assertEqual((seen['duplicate_records_dropped'], seen['conflicting_duplicates'], seen['conflicting_requests']),
                         (1, 1, [[HOST, MAIN, 'req-0']]))
        self.assertEqual(data['input_tokens'], 1110)  # The first complete record stands: neither 1000 nor a mean.
        self.archive()
        rolled = self.rolled('--all')
        self.assertEqual((rolled['observations']['conflicting_duplicates'], rolled['observations']['conflicting_requests'],
                          rolled['input_tokens']), (1, [[HOST, MAIN, 'req-0']], 1110))
        self.assertEqual(self.manifest(self.batches()[0])['duplicates'], [[HOST, MAIN, 'req-0', [str(log), 0], True]])

    def test_a_request_a_record_file_lacks_the_usage_of_is_not_left_to_the_log_alone(self):
        path = self.seed()[0]
        lines = path.read_text().splitlines()
        first = json.loads(lines[0])
        del first['response']['usage']
        path.write_text('\n'.join([json.dumps(first), *lines[1:]]) + '\n')
        # The same request as the file holds it, with the usage the file lacks.
        self.daily('zcode-2026-12-17.jsonl', completion(MAIN, 'req-0', AT[0], 1000, source='main_turn'))
        data = self.live()
        self.assertEqual(data['input_tokens'], 2010)  # The complete record, the log's, stands for the request.
        self.assertEqual([item['scope'] for item in data['by_query_source']],
                         [{'query_source': 'main_turn'}, {'query_source': 'subagent'}])  # The child's transcript.
        seen = data['observations']
        self.assertEqual({name: value for name, value in seen['auxiliary'].items() if name != 'basis'},
                         {'requests_count': 0, 'by_source': {}, 'usage_complete': 0, 'usage_complete_ratio': None,
                          'records_also_recorded': 1, 'unattributed_records': 0})
        self.assertEqual((seen['duplicate_records_dropped'], seen['conflicting_duplicates'], seen['conflicting_requests']),
                         (1, 1, [[HOST, MAIN, 'req-0']]))
        self.assertFalse([item for item in data['by_query_source'] if item['scope'] == {'query_source': 'project_memory_extract'}])
        self.archive()
        # The record passed over is the file's, the one whose usage was not summed.
        self.assertEqual(self.manifest(self.batches()[0])['duplicates'], [[HOST, MAIN, 'req-0', [str(path), 0], True]])
        seen = lambda report: {name: value for name, value in report['observations']['auxiliary'].items()
                               if name not in ('basis', 'unattributed_records')}
        for rolled in (self.rolled('--all'), self.rolled('--all', '--root', self.home, '--host', HOST)):
            self.assertEqual((seen(rolled), rolled['input_tokens'], rolled['observations']['conflicting_requests']),
                             (seen(data), 2010, [[HOST, MAIN, 'req-0']]))

    def test_a_log_named_without_a_date_counts_as_a_log(self):
        # Every file read under cli/log is a daily log, whatever its name: what is read and what is counted agree.
        self.seed()
        self.daily('zcode-main.jsonl', completion(MAIN, 'aux-1', AT[1], 700))
        data = self.live()
        self.assertEqual((data['requests_count'], data['observations']['auxiliary']['requests_count']), (7, 1))
        self.archive()
        self.assertEqual(self.rolled('--all')['observations']['auxiliary']['requests_count'], 1)

    def test_two_batches_that_saw_the_same_duplicate_count_it_once(self):
        _, transcript, _ = self.seed()
        self.append(transcript, dict(entry(MAIN, AT[0], 77), requestId='req-0'))  # The same request, other usage.
        first = self.archive()
        self.append(self.home / 'cli' / 'rollout' / ('model-io-' + MAIN + '.jsonl'), record(MAIN, 'req-3', AT[3], 500))
        second = self.archive()
        for report in (first, second):  # Each manifest keeps what its own run saw.
            self.assertEqual((report['counts']['duplicate_records_dropped'], report['counts']['conflicting_duplicates']), (1, 1))
        self.assertEqual(len(self.batches()), 2)
        seen = self.rolled('--all')['observations']
        self.assertEqual((seen['duplicate_records_dropped'], seen['conflicting_duplicates'], seen['conflicting_requests']),
                         (1, 1, [[HOST, MAIN, 'req-0']]))
        # Over the live root every live record whose request the archive holds is dropped as well, each once; the
        # record two batches saw is still one of them. Adding the manifests up would say ten.
        merged = self.rolled('--all', '--root', self.home, '--host', HOST)['observations']
        self.assertEqual((merged['duplicate_records_dropped'], merged['conflicting_duplicates']), (8, 1))
        self.assertEqual(self.live()['observations']['duplicate_records_dropped'], 1)

    def test_only_the_named_sessions_bring_their_auxiliary_requests(self):
        self.seed()
        self.daily('zcode-2026-12-17.jsonl', completion(MAIN, 'aux-1', AT[1], 700), completion(OTHER, 'aux-2', AT[2], 800),
                   completion(CHILD, 'aux-3', AT[3], 900))
        data = self.live_with('--session', MAIN)  # A main session brings its child.
        self.assertEqual((data['requests_count'], data['input_tokens']), (7, 2310))
        self.assertEqual(data['observations']['auxiliary']['requests_count'], 2)
        self.archive()
        self.assertEqual(self.rolled('--session', MAIN)['observations']['auxiliary']['requests_count'], 2)
        self.assertEqual(self.rolled('--session', OTHER)['input_tokens'], 1200)

    def rewrite(self, path, order, item):
        """One line of a record file replaced by another record."""
        lines = path.read_text().splitlines()
        lines[order] = json.dumps(item)
        path.write_text('\n'.join(lines) + '\n')

    def test_conflicts_of_records_without_an_id_and_with_one_are_listed_together(self):
        # The child has a model-io file of its own beside its transcript: a request is recorded with an id there and
        # without one here. Over the archive and the live root a conflict is keyed by the request id, a string, or by
        # the place of the record, a tuple; the two cannot be compared as they are.
        _, transcript, _ = self.seed()
        model_io = self.rollout(CHILD, [record(CHILD, 'req-child-a', AT[2], 80), record(CHILD, 'req-child-b', AT[3], 90)])
        self.archive()
        # The live records of the child now say other usage: both requests with an id, and the entry without one.
        self.rewrite(model_io, 0, record(CHILD, 'req-child-a', AT[2], 800))
        self.rewrite(model_io, 1, record(CHILD, 'req-child-b', AT[3], 900))
        opening = json.loads(transcript.read_text().splitlines()[0])
        self.rewrite(transcript, 0, dict(opening, payload=dict(opening['payload'], usage=usage(500))))
        result = self.run_tool(ARCHIVE, 'rollup', '--archive', self.store, '--all', '--root', self.home, '--host', HOST)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stderr)  # The JSON is printed, not a traceback.
        merged = json.loads(result.stdout)
        seen = merged['observations']
        self.assertEqual((seen['duplicate_records_dropped'], seen['conflicting_duplicates']), (8, 3))
        # The archived records stand, and each conflicting request is named: the entry without an id by its place.
        self.assertEqual(seen['conflicting_requests'],
                         [[HOST, CHILD, [str(transcript), 0]], [HOST, CHILD, 'req-child-a'], [HOST, CHILD, 'req-child-b']])
        self.assertEqual(merged['input_tokens'], 1280)

    def test_a_root_in_a_directory_named_like_a_log_makes_no_record_file_a_log(self):
        # Whether a record was read from a daily log is judged by the name of the file alone: this root is
        # zcode-test, so every model-io file and transcript under it has a name like a log's on the way.
        self.home = self.base / 'zcode-test'
        self.seed()
        self.daily('zcode-2026-12-17.jsonl', completion(MAIN, 'aux-1', AT[1], 700))
        data = self.live()
        self.assertEqual((data['requests_count'], data['input_tokens']), (7, 1810))
        seen = data['observations']['auxiliary']
        self.assertEqual((seen['requests_count'], seen['by_source'], seen['records_also_recorded']), (1, {'project_memory_extract': 1}, 0))
        self.assertEqual([item['scope'] for item in data['by_query_source']],
                         [{'query_source': 'main_turn'}, {'query_source': 'project_memory_extract'}, {'query_source': 'subagent'}])
        self.archive()
        for rolled in (self.rolled('--all'), self.rolled('--all', '--root', self.home, '--host', HOST)):
            seen = rolled['observations']['auxiliary']
            self.assertEqual((seen['requests_count'], seen['by_source']), (1, {'project_memory_extract': 1}))
            self.assertEqual(rolled['input_tokens'], 1810)

    def test_a_manifest_of_the_first_shape_is_refused(self):
        self.seed()
        self.archive()
        path = self.store / self.batches()[0].replace('.entries.jsonl', '.manifest.json')
        manifest = json.loads(path.read_text())
        del manifest['duplicates']  # Written before the duplicates were kept: its duplicates cannot be told apart.
        manifest['schema'] = 'personal-coding/cost-archive-manifest/1'
        path.write_text(json.dumps(manifest))
        self.assertFalse(self.verified(code=1)['ok'])
        result = self.run_tool(ARCHIVE, 'rollup', '--archive', self.store, '--all')
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('does not verify', json.loads(result.stdout)['reason'])


if __name__ == '__main__':
    unittest.main()
