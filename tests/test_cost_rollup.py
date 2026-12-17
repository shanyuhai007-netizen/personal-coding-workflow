"""Read-only cost rollup through the public CLI, with synthetic host records under a temporary root."""
import calendar
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

sys.dont_write_bytecode = True

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/cost_rollup.py'
TOP = {'schema', 'basis', 'input_tokens_basis', 'scope', 'requests_count', 'input_tokens', 'output_tokens',
       'total_tokens', 'cache_read_tokens', 'cache_write_tokens', 'unknown_fields', 'unmapped_requests',
       'coverage', 'by_session', 'by_model', 'by_query_source', 'by_stage', 'observations', 'source_paths'}
TOTALS = {'requests_count', 'input_tokens', 'output_tokens', 'total_tokens', 'cache_read_tokens',
          'cache_write_tokens', 'unknown_fields', 'unmapped_requests'}
BUCKET = TOTALS | {'scope'}
# Fixed synthetic session ids in the host's formats: sess_<uuid> and sess_subagent_agent_<uuid>.
MAIN = 'sess_11111111-1111-4111-8111-000000000001'
CHILD = 'sess_subagent_agent_22222222-2222-4222-8222-000000000002'
PARENT = 'sess_33333333-3333-4333-8333-000000000003'
OTHER = 'sess_44444444-4444-4444-8444-000000000004'
AGENT = CHILD[len('sess_subagent_agent_'):]
SECOND_CHILD = 'sess_subagent_agent_55555555-5555-4555-8555-000000000005'
SECOND_AGENT = SECOND_CHILD[len('sess_subagent_agent_'):]
AT = ['2026-12-02T10:%02d:00Z' % minute for minute in range(0, 30, 5)]  # Six moments five minutes apart.


class RollupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], cwd=self.root,
                              capture_output=True, text=True)

    def rollup(self, *args):
        result = self.cli(*args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def assert_unavailable(self, result, code, *reason_parts):
        """The run exited with code and its stdout is the unavailable object, whose reason names each part."""
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        reading = json.loads(result.stdout)
        self.assertEqual(set(reading), {'basis', 'reason'})
        self.assertEqual(reading['basis'], 'unavailable')
        self.assertIn(reason_parts[0], result.stderr)
        for part in reason_parts:
            self.assertIn(part, reading['reason'])

    def rollout(self, session, records, tail='', home=None):
        path = (home or self.root) / 'cli' / 'rollout' / ('model-io-' + session + '.jsonl')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(json.dumps(record) + '\n' for record in records) + tail)
        return path

    def transcript(self, parent, agent, records):
        path = self.root / 'cli' / 'agents' / parent / ('agent_' + agent) / 'transcript.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(json.dumps(record) + '\n' for record in records))
        return path

    def agent_dir(self, parent, agent, home=None):
        """What a child that left no transcript leaves under its parent: a directory without records (ZCode 3.8.1)."""
        path = (home or self.root) / 'cli' / 'agents' / parent / ('agent_' + agent)
        path.mkdir(parents=True)
        (path / 'metadata.json').write_text('{}')
        return path

    def mapping(self, sessions):
        path = self.root / 'map.json'
        path.write_text(json.dumps({'sessions': sessions}))
        return path

    def ledger(self, *completions):
        """A task record whose stages completed at the given (stage id, moment) pairs."""
        path = self.root / 'task.json'
        path.write_text(json.dumps({'stages': [{'id': name, 'status': 'passed', 'costs': [{'at': epoch(moment)}]}
                                               for name, moment in completions]}))
        return path

    def entry(self, group, **scope):
        found = [item for item in group if item['scope'] == scope]
        self.assertEqual(len(found), 1, group)
        return found[0]

    def stages_of(self, rollup):
        return {item['scope']['stage']: item['requests_count'] for item in rollup['by_stage']}

    def test_help_states_read_only_and_zcode_only(self):
        result = self.cli('--help')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r'[Rr]ead-only')
        self.assertIn('ZCode', result.stdout)

    def test_usage_is_summed_per_unique_request_and_broken_down_by_model_and_query(self):
        path = self.rollout(MAIN, [record('r-1', AT[0], usage(1000, 40)),
                                   record('r-2', AT[1], usage(2000, 60, cached=1500)),
                                   record('r-3', AT[2], usage(300, 5), model=('plan', 'lite'), query='session_title')])
        rollup = self.rollup('--root', self.root, '--session', MAIN, '--host', 'devbox')
        self.assertEqual((rollup['requests_count'], rollup['input_tokens'], rollup['output_tokens']), (3, 3300, 105))
        self.assertEqual((rollup['total_tokens'], rollup['cache_read_tokens'], rollup['cache_write_tokens']), (3405, 1500, 0))
        self.assertEqual(rollup['unknown_fields'], [])
        self.assertEqual(rollup['scope'], {'hosts': ['devbox'], 'sessions': [MAIN], 'parents': [], 'children': []})
        self.assertEqual(set(self.entry(rollup['by_model'], model='plan/big')), BUCKET)
        self.assertEqual(self.entry(rollup['by_model'], model='plan/big')['input_tokens'], 3000)
        self.assertEqual(self.entry(rollup['by_model'], model='plan/lite')['input_tokens'], 300)
        self.assertEqual(self.entry(rollup['by_query_source'], query_source='session_title')['requests_count'], 1)
        self.assertEqual(rollup['source_paths'], [str(path)])

    def test_cached_input_is_not_added_again_and_output_stands_apart(self):
        self.rollout(MAIN, [record('r-1', AT[0], usage(1000, 40, cached=900, written=50))])
        rollup = self.rollup('--root', self.root, '--session', MAIN)
        self.assertEqual((rollup['input_tokens'], rollup['output_tokens'], rollup['total_tokens']), (1000, 40, 1040))
        self.assertEqual((rollup['cache_read_tokens'], rollup['cache_write_tokens']), (900, 50))
        self.assertIn('includes cached input', rollup['input_tokens_basis'])
        self.assertIn('never added', rollup['input_tokens_basis'])
        self.assertEqual(rollup['scope']['hosts'], [str(self.root)])  # A root without --host is named by its path.

    def test_a_request_recorded_twice_is_counted_once(self):
        self.rollout(MAIN, [record('r-1', AT[0], usage(1000, 40)), record('r-1', AT[0], usage(1000, 40)),
                            record('r-2', AT[1], usage(500, 10)), record('r-2', AT[1], usage(700, 10))])
        rollup = self.rollup('--root', self.root, '--session', MAIN)
        self.assertEqual((rollup['requests_count'], rollup['input_tokens']), (2, 1500))
        self.assertEqual((rollup['observations']['duplicate_records_dropped'], rollup['observations']['conflicting_duplicates']),
                         (2, 1))

    def test_parent_total_includes_each_child_request_once_and_lists_children_apart(self):
        # The child's two requests are in its own model-io file and once more in the transcript under the parent,
        # which here does carry their request ids.
        self.rollout(PARENT, [record('p-1', AT[0], usage(1000, 40), session=PARENT),
                              record('p-2', AT[1], usage(1100, 40), session=PARENT)])
        child_file = self.rollout(CHILD, [record('c-1', AT[2], usage(700, 20), session=CHILD, query='subagent'),
                                          record('c-2', AT[3], usage(800, 20), session=CHILD, query='subagent')])
        self.transcript(PARENT, AGENT, [agent_record(AT[2], usage(700, 20), request='c-1'),
                                        agent_record(AT[3], usage(800, 20), request='c-2'),
                                        {'type': 'turn_complete', 'payload': {'modelRequestCount': 2}}])
        rollup = self.rollup('--root', self.root, '--session', PARENT)
        self.assertEqual((rollup['requests_count'], rollup['input_tokens']), (4, 3600))  # Six records, four requests.
        parent = self.entry(rollup['by_session'], host=str(self.root), session=PARENT, kind='main', parent=None)
        self.assertEqual((parent['requests_count'], parent['input_tokens']), (2, 2100))
        self.assertEqual(parent['with_children']['requests_count'], 4)
        child = self.entry(parent['children'], host=str(self.root), session=CHILD, kind='child', parent=PARENT)
        self.assertEqual((child['requests_count'], child['input_tokens']), (2, 1500))
        self.assertEqual((rollup['scope']['parents'], rollup['scope']['children'], rollup['scope']['sessions']),
                         ([PARENT], [CHILD], [PARENT, CHILD]))  # Session ids come in key order.
        self.assertIn(str(child_file), rollup['source_paths'])
        # The child alone counts the same two requests, from the transcript when its model-io file is gone.
        child_file.unlink()
        alone = self.rollup('--root', self.root, '--session', CHILD)
        self.assertEqual((alone['requests_count'], alone['input_tokens']), (2, 1500))

    def test_child_without_records_is_listed_and_never_shown_as_zero_usage(self):
        self.rollout(PARENT, [record('p-1', AT[0], usage(1000, 40), session=PARENT)])
        self.agent_dir(PARENT, AGENT)
        rollup = self.rollup('--root', self.root, '--session', PARENT)
        self.assertEqual((rollup['requests_count'], rollup['input_tokens']), (1, 1000))
        self.assertEqual(rollup['coverage']['children_without_records'], [CHILD])
        self.assertEqual((rollup['scope']['children'], rollup['scope']['parents']), ([], []))
        parent = self.entry(rollup['by_session'], host=str(self.root), session=PARENT, kind='main', parent=None)
        self.assertEqual(parent['children'], [])

    def test_missing_usage_is_unknown_with_coverage_never_zero(self):
        broken = record('r-2', AT[1], usage(900, 30))
        del broken['response']['usage']
        self.rollout(MAIN, [record('r-1', AT[0], usage(1000, 40)), broken, record('r-3', AT[2], {'inputTokens': 500})])
        rollup = self.rollup('--root', self.root, '--session', MAIN)
        self.assertEqual((rollup['requests_count'], rollup['input_tokens'], rollup['output_tokens']), (3, 1500, 40))
        self.assertEqual(rollup['unknown_fields'], ['cache_read_tokens', 'cache_write_tokens', 'input_tokens',
                                                    'output_tokens', 'total_tokens'])
        self.assertEqual((rollup['coverage']['usage_complete'], rollup['coverage']['usage_complete_ratio']), (1, 1 / 3))
        self.assertIn('lower bound', rollup['basis'])

    def test_stage_comes_from_the_ledger_completion_times_and_the_rest_is_unknown(self):
        self.rollout(MAIN, [record('r-1', AT[0], usage(1000, 40)), record('r-2', AT[2], usage(1000, 40)),
                            record('r-3', AT[5], usage(1000, 40))])
        mapping = self.mapping({MAIN: {'ledger': str(self.ledger(('preflight', AT[1]), ('implement', AT[3])))}})
        rollup = self.rollup('--root', self.root, '--session', MAIN, '--map', mapping)
        self.assertEqual(self.stages_of(rollup), {'preflight': 1, 'implement': 1, 'unknown': 1})
        self.assertEqual((rollup['unmapped_requests'], rollup['coverage']['stage_mapped'], rollup['coverage']['stage_unmapped']),
                         (1, 2, 1))
        self.assertAlmostEqual(rollup['coverage']['stage_coverage_ratio'], 2 / 3)
        self.assertEqual(self.entry(rollup['by_stage'], stage='unknown')['input_tokens'], 1000)

    def test_explicit_windows_take_precedence_and_include_their_start_only(self):
        self.rollout(MAIN, [record('r-1', AT[0], usage(1000, 40)), record('r-2', AT[1], usage(1000, 40)),
                            record('r-3', AT[2], usage(1000, 40))])
        # The ledger would call the last request "implement"; the explicit window ends before it.
        mapping = self.mapping({MAIN: {'ledger': str(self.ledger(('implement', AT[3]))),
                                       'stages': [{'stage': 'review', 'from': AT[0], 'until': AT[2]}]}})
        rollup = self.rollup('--root', self.root, '--session', MAIN, '--map', mapping)
        self.assertEqual(self.stages_of(rollup), {'review': 2, 'implement': 1})

    def test_without_a_mapping_no_stage_is_claimed(self):
        self.rollout(MAIN, [record('r-1', AT[0], usage(1000, 40)), record('r-2', AT[1], usage(1000, 40))])
        rollup = self.rollup('--root', self.root, '--session', MAIN)
        self.assertEqual([item['scope'] for item in rollup['by_stage']], [{'stage': 'unknown'}])
        self.assertEqual((rollup['unmapped_requests'], rollup['coverage']['stage_coverage_ratio']), (2, 0.0))

    def test_rollup_is_the_sum_of_requests_not_the_last_context_reading(self):
        self.rollout(MAIN, [record('r-1', AT[0], usage(1000, 40)), record('r-2', AT[1], usage(2000, 60)),
                            record('r-3', AT[2], usage(3000, 80))])
        reading = subprocess.run([sys.executable, str(SCRIPT.with_name('zcode_reading.py')), '--root', str(self.root),
                                  '--session', MAIN, '--json'], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(reading.returncode, 0, reading.stderr)
        last = json.loads(reading.stdout)['last_request']['tokens']
        self.assertEqual(last, 3000)
        rollup = self.rollup('--root', self.root, '--session', MAIN)
        self.assertEqual(rollup['input_tokens'], 6000)
        self.assertNotIn(rollup['input_tokens'], (last, 3 * last))  # Neither the last reading nor that reading per stage.
        self.assertNotIn('last_request', json.dumps(rollup))

    def test_named_session_without_records_empty_files_and_bad_selectors_fail_explicitly(self):
        (self.root / 'cli' / 'rollout').mkdir(parents=True)
        self.assert_unavailable(self.cli('--root', self.root, '--session', MAIN), 1, 'model-io-' + MAIN + '.jsonl', 'not found')
        self.assert_unavailable(self.cli('--root', self.root, '--session', MAIN, '--session', 'sess_short'), 2, '--session', 'sess_short')
        self.assert_unavailable(self.cli('--root', self.root), 2, '--all')
        self.rollout(MAIN, [])
        self.assert_unavailable(self.cli('--root', self.root, '--session', MAIN), 1, 'model-io-' + MAIN + '.jsonl', 'empty')
        self.assert_unavailable(self.cli('--root', self.root, '--all'), 1, 'no request records')
        self.assert_unavailable(self.cli('--root', self.root / 'nowhere', '--all'), 1, 'rollout', 'not found')

    def test_bad_and_truncated_lines_are_counted_and_left_out_of_the_sums(self):
        cut = json.dumps(record('r-9', AT[3], usage(99999, 999)))[:40]
        self.rollout(MAIN, [record('r-1', AT[0], usage(1000, 40))], tail='not json\n\n{"type": "note"}\n' + cut)
        rollup = self.rollup('--root', self.root, '--session', MAIN)
        self.assertEqual((rollup['requests_count'], rollup['input_tokens']), (1, 1000))
        self.assertEqual((rollup['observations']['bad_lines'], rollup['observations']['other_record_types']), (2, {'note': 1}))

    def test_mapping_problems_are_reported_with_the_offending_file(self):
        self.rollout(MAIN, [record('r-1', AT[0], usage(1000, 40))])
        self.assert_unavailable(self.cli('--root', self.root, '--session', MAIN, '--map', self.root / 'absent.json'), 2, 'absent.json')
        (self.root / 'map.json').write_text('{')
        self.assert_unavailable(self.cli('--root', self.root, '--session', MAIN, '--map', self.root / 'map.json'), 2, 'map.json')
        mapping = self.mapping({MAIN: {'ledger': str(self.root / 'ledger.json')}})
        (self.root / 'ledger.json').write_text(json.dumps({'stages': [{'id': 'verify', 'costs': []}]}))
        self.assert_unavailable(self.cli('--root', self.root, '--session', MAIN, '--map', mapping), 2, 'ledger.json', 'no stage completion')
        (self.root / 'ledger.json').write_text(json.dumps({'stages': [{'id': 'verify', 'costs': [{'at': 'soon'}]}]}))
        self.assert_unavailable(self.cli('--root', self.root, '--session', MAIN, '--map', mapping), 2, 'ledger.json', 'soon')
        (self.root / 'ledger.json').write_text(json.dumps({'stages': [{'id': 'verify', 'costs': [{'at': 1796000000}]}]}))
        self.rollup('--root', self.root, '--session', MAIN, '--map', mapping)

    def test_failures_retries_and_aborts_are_counted_while_compaction_and_idle_stay_unknown(self):
        failed = record('r-1', AT[0], usage(0, 0), finish='error')
        del failed['response']['usage']
        self.rollout(MAIN, [failed, record('r-2', AT[1], usage(1000, 40), attempt=3),
                            record('r-3', AT[2], usage(500, 10), finish='aborted'), record('r-4', AT[3], usage(300, 5), finish='stop')])
        seen = self.rollup('--root', self.root, '--session', MAIN)['observations']
        self.assertEqual((seen['failed_requests'], seen['aborted_requests'], seen['retried_requests'],
                          seen['requests_without_usage']), (1, 1, 1, 1))
        self.assertEqual(seen['finish_reasons'], {'aborted': 1, 'error': 1, 'stop': 1, 'tool-calls': 1})
        self.assertIsNone(seen['compactions'])
        self.assertIsNone(seen['idle'])
        self.assertIn('unknown', seen['basis'])

    def test_fields_that_contradict_the_basis_are_flagged_not_silently_reconciled(self):
        self.rollout(MAIN, [record('r-1', AT[0], usage(1000, 40, cached=900, written=200)),  # Cache above the input.
                            record('r-2', AT[1], usage(1000, 40, total=9999))])                # Total apart from input + output.
        rollup = self.rollup('--root', self.root, '--session', MAIN)
        seen = rollup['observations']
        self.assertEqual((seen['cache_exceeds_input_requests'], seen['total_mismatch_requests']), (1, 1))
        self.assertEqual((rollup['input_tokens'], rollup['total_tokens']), (2000, 1000 + 40 + 9999))  # As recorded.

    def test_each_root_is_a_host_and_requests_are_keyed_within_it(self):
        other = self.root / 'other'
        self.rollout(MAIN, [record('r-1', AT[0], usage(1000, 40))])
        self.rollout(MAIN, [record('r-1', AT[0], usage(2000, 40))], home=other)
        both = self.rollup('--root', self.root, '--root', other, '--session', MAIN)
        self.assertEqual((both['requests_count'], both['input_tokens']), (2, 3000))
        self.assertEqual(both['scope']['hosts'], [str(self.root), str(other)])
        self.assert_unavailable(self.cli('--root', self.root, '--root', other, '--session', MAIN, '--host', 'one'), 2, '--host')

    def test_mapping_entries_of_a_wrong_shape_are_an_unavailable_run_not_a_traceback(self):
        self.rollout(MAIN, [record('r-1', AT[0], usage(1000, 40))])
        shapes = [{'stages': {'a': 1}}, {'stages': 'abc'}, {'stages': 5}, {'stages': [123]}, 'abc', {'parent': ['x']},
                  {'ledger': 7}]
        for shape in shapes:
            result = self.cli('--root', self.root, '--session', MAIN, '--map', self.mapping({MAIN: shape}))
            self.assert_unavailable(result, 2, 'mapping entry of session ' + MAIN, 'map.json')
            self.assertNotIn('Traceback', result.stderr)
        # The whole file is checked, not only the entries of the sessions that were named or have records.
        result = self.cli('--root', self.root, '--session', MAIN, '--map', self.mapping({OTHER: {'stages': 3}}))
        self.assert_unavailable(result, 2, 'mapping entry of session ' + OTHER)
        # An optional key that is absent or null is no problem.
        self.rollup('--root', self.root, '--session', MAIN, '--map', self.mapping({MAIN: {'parent': None, 'stages': None}}))

    def test_transcript_entries_without_a_request_id_are_each_counted_and_reported(self):
        # What ZCode writes: no requestId, one traceId for the whole session and sequenceNumber 0 on every entry.
        # Nothing but the place of an entry tells it from the others, so all three are requests of their own.
        self.transcript(PARENT, AGENT, [agent_record(AT[0], usage(700, 20)), agent_record(AT[1], usage(800, 30)),
                                        agent_record(AT[2], usage(900, 40))])
        rollup = self.rollup('--root', self.root, '--session', CHILD)
        self.assertEqual((rollup['requests_count'], rollup['input_tokens'], rollup['output_tokens']), (3, 2400, 90))
        seen = rollup['observations']
        self.assertEqual((seen['records_without_request_id'], seen['duplicate_records_dropped'],
                          seen['conflicting_duplicates']), (3, 0, 0))
        self.assertEqual(seen['finish_reasons'], {'tool-calls': 3})  # The stopReason of the entries.

    def test_a_request_with_an_id_in_the_rollout_and_without_one_in_the_transcript_is_counted_twice_and_reported(self):
        self.rollout(PARENT, [record('p-1', AT[0], usage(1000, 40), session=PARENT)])
        self.rollout(CHILD, [record('c-1', AT[2], usage(200, 20), session=CHILD, query='subagent')])
        self.transcript(PARENT, AGENT, [agent_record(AT[2], usage(200, 20)),
                                        {'type': 'turn_complete', 'payload': {'modelRequestCount': 1}}])
        rollup = self.rollup('--root', self.root, '--session', PARENT)
        parent = self.entry(rollup['by_session'], host=str(self.root), session=PARENT, kind='main', parent=None)
        self.assertEqual((parent['requests_count'], parent['with_children']['requests_count'],
                          parent['with_children']['input_tokens']), (1, 3, 1400))  # Not joined: nothing joins them.
        self.assertEqual(rollup['observations']['records_without_request_id'], 1)
        self.assertEqual(rollup['observations']['duplicate_records_dropped'], 0)
        self.assertIn('counted twice', rollup['basis'])

    def test_the_mapping_parent_of_a_child_applies_when_the_child_is_named_and_under_all(self):
        self.rollout(CHILD, [record('c-1', AT[0], usage(700, 20), session=CHILD, query='subagent')])
        mapping = self.mapping({CHILD: {'parent': PARENT}})  # No directory under the parent: only the mapping says it.
        for choice in (('--session', CHILD), ('--all',)):
            rollup = self.rollup('--root', self.root, '--map', mapping, *choice)
            child = self.entry(rollup['by_session'], host=str(self.root), session=CHILD, kind='child', parent=PARENT)
            self.assertEqual((rollup['scope']['parents'], rollup['scope']['children'], child['requests_count']),
                             ([PARENT], [CHILD], 1))
        # The mapping's parent is for child sessions: a main session has none, whatever its entry says.
        self.rollout(MAIN, [record('r-1', AT[0], usage(1000, 40))])
        rollup = self.rollup('--root', self.root, '--map', self.mapping({MAIN: {'parent': OTHER}}), '--all')
        self.assertEqual((rollup['scope']['parents'], [item['scope']['parent'] for item in rollup['by_session']]),
                         ([], [None, None]))

    def test_all_lists_every_child_directory_without_records_once_across_hosts(self):
        other = self.root / 'other'
        self.rollout(MAIN, [record('r-1', AT[0], usage(1000, 40))])
        (other / 'cli' / 'rollout').mkdir(parents=True)
        self.agent_dir(PARENT, AGENT)
        self.agent_dir(MAIN, SECOND_AGENT)
        self.agent_dir(PARENT, AGENT, home=other)  # The same child id on a second host.
        rollup = self.rollup('--root', self.root, '--root', other, '--all')
        self.assertEqual(rollup['coverage']['children_without_records'], [CHILD, SECOND_CHILD])
        self.assertEqual([item['scope']['session'] for item in rollup['by_session']], [MAIN])  # Never a zero bucket.
        self.assertEqual(rollup['scope']['children'], [])

    def test_ledger_windows_open_at_the_beginning_may_be_empty_and_stay_with_the_mapped_session(self):
        self.rollout(PARENT, [record('p-1', AT[0], usage(1000, 40), session=PARENT),
                              record('p-2', AT[3], usage(1000, 40), session=PARENT),
                              record('p-3', AT[5], usage(1000, 40), session=PARENT)])
        self.transcript(PARENT, AGENT, [agent_record(AT[0], usage(700, 20), request='c-1')])
        # preflight and implement completed at one moment, so the implement window is empty; everything before the
        # first completion, the task's own start included, is "preflight".
        ledger = self.ledger(('preflight', AT[2]), ('implement', AT[2]), ('verify', AT[4]))
        rollup = self.rollup('--root', self.root, '--session', PARENT, '--map', self.mapping({PARENT: {'ledger': str(ledger)}}))
        self.assertEqual(self.stages_of(rollup), {'preflight': 1, 'verify': 1, 'unknown': 2})
        self.assertEqual(self.entry(rollup['by_stage'], stage='unknown')['requests_count'], 2)  # p-3 and the child's.

    def test_only_a_non_empty_error_is_a_failure_and_a_transcript_ends_by_its_stop_reason(self):
        quiet, blank = record('r-1', AT[0], usage(1000, 40)), record('r-2', AT[1], usage(1000, 40))
        quiet['error'], blank['response']['error'] = None, ''  # The key is there, but nothing failed.
        broken = record('r-3', AT[2], usage(0, 0), finish='stop')
        broken['error'] = {'message': 'boom'}
        ended = agent_record(AT[3], usage(700, 20), stop='stop')
        ended['payload']['error'] = None
        self.rollout(MAIN, [quiet, blank, broken])
        self.transcript(PARENT, AGENT, [ended, agent_record(AT[4], usage(0, 0), stop='error'),
                                        dict(agent_record(AT[5], usage(700, 20)), error=None)])
        rollup = self.rollup('--root', self.root, '--session', MAIN, '--session', CHILD)
        seen = rollup['observations']
        self.assertEqual((seen['failed_requests'], seen['aborted_requests'], seen['retried_requests']), (2, 0, 0))
        self.assertEqual(seen['finish_reasons'], {'error': 1, 'stop': 2, 'tool-calls': 3})
        self.assertEqual(self.entry(rollup['by_model'], model='unknown')['requests_count'], 3)  # No model in a transcript.

    def test_an_empty_host_label_is_refused(self):
        self.rollout(MAIN, [record('r-1', AT[0], usage(1000, 40))])
        self.assert_unavailable(self.cli('--root', self.root, '--session', MAIN, '--host', ''), 2, '--host')
        self.assert_unavailable(self.cli('--root', self.root, '--session', MAIN, '--host', ' '), 2, '--host')

    def test_a_repeated_root_counts_each_record_once_and_a_named_session_must_have_records_in_every_root(self):
        self.rollout(CHILD, [record('c-1', AT[0], usage(700, 20), session=CHILD, query='subagent')])
        self.transcript(PARENT, AGENT, [agent_record(AT[1], usage(700, 20))])
        rollup = self.rollup('--root', self.root, '--root', self.root, '--session', CHILD)
        self.assertEqual((rollup['requests_count'], rollup['input_tokens']), (2, 1400))
        seen = rollup['observations']
        self.assertEqual((seen['records_without_request_id'], seen['duplicate_records_dropped']), (1, 2))
        other = self.root / 'other'
        (other / 'cli' / 'rollout').mkdir(parents=True)
        self.assert_unavailable(self.cli('--root', self.root, '--root', other, '--session', CHILD), 1, str(other), 'not found')

    def test_running_the_command_leaves_the_records_untouched(self):
        self.rollout(MAIN, [record('r-1', AT[0], usage(1000, 40))])
        empty = self.rollout(OTHER, [])
        (self.root / 'cli' / 'rollout' / 'model-io-not-a-session.jsonl').write_text('')
        (self.root / 'cli' / 'rollout' / 'notes.txt').write_text('x')
        before, scripts = snapshot(self.root), snapshot(SCRIPT.parent)
        named, every = self.cli('--root', self.root, '--session', MAIN), self.cli('--root', self.root, '--all')
        bad = self.cli('--root', self.root, '--session', 'sess_short')
        self.assertEqual([named.returncode, every.returncode, bad.returncode], [0, 0, 2], named.stderr + every.stderr)
        self.assertEqual(json.loads(every.stdout)['observations']['empty_files'], [str(empty)])
        self.assertEqual(json.loads(every.stdout)['requests_count'], 1)
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(snapshot(SCRIPT.parent), scripts)  # Not even a __pycache__ for the module the CLI imports.

    def test_output_is_stable_json_with_the_documented_keys(self):
        self.rollout(MAIN, [record('r-1', AT[0], usage(1000, 40))])
        first, second = self.cli('--root', self.root, '--session', MAIN), self.cli('--root', self.root, '--session', MAIN)
        self.assertEqual((first.returncode, second.returncode), (0, 0), first.stderr)
        self.assertEqual(first.stdout, second.stdout)
        rollup = json.loads(first.stdout)
        self.assertEqual(set(rollup), TOP)
        self.assertEqual(rollup['schema'], 'personal-coding/cost-rollup/1')
        self.assertTrue(TOTALS <= set(rollup))
        self.assertEqual(set(rollup['coverage']), {'requests_total', 'usage_complete', 'usage_complete_ratio', 'stage_mapped',
                                                   'stage_unmapped', 'stage_coverage_ratio', 'children_without_records'})
        for group in ('by_model', 'by_query_source', 'by_stage'):
            for item in rollup[group]:
                self.assertEqual(set(item), BUCKET, group)
        for item in rollup['by_session']:
            self.assertEqual(set(item), BUCKET | {'children', 'with_children'}, 'by_session')
            self.assertEqual(set(item['with_children']), TOTALS)


def snapshot(directory):
    """Name, type, content and modification time of everything below a directory."""
    return {str(path.relative_to(directory)): ('dir' if path.is_dir() else path.read_bytes(), path.stat().st_mtime_ns)
            for path in directory.rglob('*')}


def epoch(moment):
    return calendar.timegm(time.strptime(moment, '%Y-%m-%dT%H:%M:%SZ')) + 0.5


def usage(tokens, output=321, cached=0, written=0, total=None):
    """Usage of one response as the host writes it (ZCode 3.8.1, 2026-12-17): total is input plus output."""
    return {'inputTokens': tokens, 'outputTokens': output, 'totalTokens': tokens + output if total is None else total,
            'cacheReadTokens': cached, 'cacheWriteTokens': written}


def record(request, completed, usage, session=MAIN, query='main_turn', model=('plan', 'big'), attempt=1, finish='tool-calls'):
    return {'attempt': attempt, 'completedAt': completed, 'durationMs': 1873,
            'model': {'modelId': model[1], 'providerId': model[0]}, 'querySource': query,
            'request': {'messageCount': 14}, 'requestId': request, 'response': {'finishReason': finish, 'usage': usage},
            'sessionId': session, 'startedAt': completed, 'traceId': 'trace-1', 'turnId': 'turn-1', 'type': 'model_io'}


def agent_record(at, usage, stop='tool-calls', request=None):
    """One model_complete entry of a child's transcript as ZCode writes it (independent review, 2026-12-17, 767
    entries): no requestId, attempt, model or finishReason, a traceId reused across the session and sequenceNumber 0.
    A record that does carry the request id is the exception a test asks for with request."""
    payload = {'content': [], 'querySource': 'subagent', 'stopReason': stop, 'toolCallCount': 1, 'usage': usage}
    payload.update({'requestId': request} if request is not None else {})
    return {'id': 'entry-' + at, 'payload': payload, 'sequenceNumber': 0, 'sessionId': CHILD,
            'timestamp': at, 'traceId': 'trace-1', 'turnId': 'turn-1', 'type': 'model_complete'}


if __name__ == '__main__':
    unittest.main()
