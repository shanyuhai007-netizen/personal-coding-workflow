"""The stage cost of stage-complete, through the public CLIs: cost_rollup.py --stage-cost reads the requests up to a
stage boundary and its output is a cost file. Synthetic host records and ledgers under a temporary root; the real
~/.local/state and the real host records are never read or written."""
import datetime
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

sys.dont_write_bytecode = True

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
ROLLUP = SCRIPTS / 'cost_rollup.py'
# Fixed synthetic session ids in the host's formats: sess_<uuid> and sess_subagent_agent_<uuid>.
MAIN = 'sess_11111111-1111-4111-8111-000000000001'
CHILD = 'sess_subagent_agent_22222222-2222-4222-8222-000000000002'
AGENT = CHILD[len('sess_subagent_agent_'):]
TOTALS = ('requests_count', 'input_tokens', 'output_tokens', 'total_tokens', 'cache_read_tokens', 'cache_write_tokens')
FIELDS = TOTALS[1:]


def now():
    """The current moment as the host stamps a record, to the microsecond."""
    return datetime.datetime.fromtimestamp(time.time(), datetime.timezone.utc).isoformat().replace('+00:00', 'Z')


def usage(tokens, output=321, cached=0, written=0):
    """Usage of one response as the host writes it (ZCode 3.8.1, 2026-12-17): total is input plus output."""
    return {'inputTokens': tokens, 'outputTokens': output, 'totalTokens': tokens + output, 'cacheReadTokens': cached,
            'cacheWriteTokens': written}


def record(request, completed, usage, session=MAIN, attempt=1, finish='tool-calls'):
    return {'attempt': attempt, 'completedAt': completed, 'durationMs': 1873,
            'model': {'modelId': 'big', 'providerId': 'plan'}, 'querySource': 'main_turn',
            'request': {'messageCount': 14}, 'requestId': request, 'response': {'finishReason': finish, 'usage': usage},
            'sessionId': session, 'startedAt': completed, 'traceId': 'trace-1', 'turnId': 'turn-1', 'type': 'model_io'}


def agent_record(completed, usage):
    """One model_complete entry of a child's transcript as ZCode writes it: no requestId, attempt or finishReason."""
    return {'id': 'entry-' + completed, 'payload': {'content': [], 'querySource': 'subagent', 'stopReason': 'tool-calls',
                                                    'toolCallCount': 1, 'usage': usage},
            'sequenceNumber': 0, 'sessionId': CHILD, 'timestamp': completed, 'traceId': 'trace-1', 'turnId': 'turn-1',
            'type': 'model_complete'}


class StageCostTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()  # Reached through a link on macOS: the tools resolve --root.
        self.task = self.root / 'task.json'
        self.task.write_text(json.dumps({'stages': []}))
        self.records = []
        self.map_with({MAIN: {'ledger': str(self.task)}})

    def tool(self, *args):
        return subprocess.run([sys.executable, str(ROLLUP), *map(str, args)], cwd=self.root, capture_output=True, text=True)

    def selected(self, *args):
        result = self.tool('--root', self.root, '--session', MAIN, '--map', self.map_path, *args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def map_with(self, sessions):
        self.map_path = self.root / 'map.json'
        self.map_path.write_text(json.dumps({'sessions': sessions}))

    def add(self, *records):
        """Main-session requests that completed when they were written, as a session at work leaves them."""
        for item in records:
            item['completedAt'] = item.get('completedAt') or now()
        self.records.extend(records)
        path = self.root / 'cli' / 'rollout' / ('model-io-' + MAIN + '.jsonl')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(json.dumps(item) + '\n' for item in self.records))

    def add_child(self, *records):
        path = self.root / 'cli' / 'agents' / MAIN / ('agent_' + AGENT) / 'transcript.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'a', encoding='utf-8') as out:
            out.write(''.join(json.dumps(item) + '\n' for item in records))

    def complete(self, stage, reading, at=None):
        """What stage-complete leaves in the ledger for a completion: the cost file as declared, under its time."""
        task = json.loads(self.task.read_text())
        task['stages'].append({'id': stage, 'status': 'passed',
                               'costs': [{'at': time.time() if at is None else at, **reading}]})
        self.task.write_text(json.dumps(task))

    def stages_of(self, rollup):
        return {item['scope']['stage']: item['requests_count'] for item in rollup['by_stage']}

    def test_each_stage_counts_its_own_requests_so_two_stages_of_one_session_do_not_read_the_same(self):
        # The context snapshot of one session is the same whatever stage completes; the stage cost is not.
        self.add(record('r-1', None, usage(1000, 40)), record('r-2', None, usage(2000, 60, cached=1500)))
        first = self.selected('--stage-cost', 'preflight')
        self.complete('preflight', first)
        self.add(record('r-3', None, usage(3000, 70)), record('r-4', None, usage(400, 5), attempt=2))
        second = self.selected('--stage-cost', 'implement')
        self.complete('implement', second)
        preflight, implement = first['cumulative'], second['cumulative']
        self.assertEqual(set(first), {'basis', 'cumulative'})
        self.assertEqual({name: preflight['total'][name] for name in (*TOTALS, 'unknown_fields')},
                         {'requests_count': 2, 'input_tokens': 3000, 'output_tokens': 100, 'total_tokens': 3100,
                          'cache_read_tokens': 1500, 'cache_write_tokens': 0, 'unknown_fields': []})
        self.assertEqual({name: implement['total'][name] for name in (*TOTALS, 'unknown_fields')},
                         {'requests_count': 2, 'input_tokens': 3400, 'output_tokens': 75, 'total_tokens': 3475,
                          'cache_read_tokens': 0, 'cache_write_tokens': 0, 'unknown_fields': []})
        self.assertEqual(implement['total']['retried_requests'], 1)
        self.assertNotEqual(preflight['total'], implement['total'])
        # The two requests of the preflight stage belong to another stage: they are neither mapped here nor unmapped.
        self.assertEqual((implement['coverage']['stage_mapped'], implement['coverage']['stage_unmapped'],
                          implement['lower_bound'], implement['unknown']), (2, 0, False, ['compactions']))
        # The second stage opens where the first was read, not where either completion was recorded.
        self.assertEqual(preflight['window']['basis'], 'ledger')
        self.assertIsNone(preflight['window']['from'])
        self.assertEqual(implement['window']['from'], preflight['window']['until'])
        self.assertEqual((preflight['lower_bound'], preflight['unknown'], preflight['compactions']),
                         (False, ['compactions'], None))
        # The two stages add up to the whole session: the rollup counts the same four requests, once each.
        whole = self.selected()
        self.assertEqual({name: preflight['total'][name] + implement['total'][name] for name in TOTALS},
                         {name: whole[name] for name in TOTALS})
        self.assertEqual(self.stages_of(whole), {'preflight': 2, 'implement': 2})

    def test_a_completion_recorded_late_no_longer_shrinks_the_next_stage_window_to_a_fraction_of_a_second(self):
        # Each stage is read when its own work ends; stage-complete then runs for both an hour later, 0.4 s apart.
        self.add(record('r-1', None, usage(1000, 40)), record('r-2', None, usage(1000, 40)), record('r-3', None, usage(1000, 40)))
        first = self.selected('--stage-cost', 'preflight')
        self.add(record('r-4', None, usage(2000, 60)), record('r-5', None, usage(2000, 60)), record('r-6', None, usage(2000, 60)))
        second = self.selected('--stage-cost', 'implement')
        self.complete('preflight', first, at=time.time() + 3600)
        self.complete('implement', second, at=time.time() + 3600.4)
        self.assertEqual(self.stages_of(self.selected()), {'preflight': 3, 'implement': 3})
        # The same completions without a recorded boundary open the implement window 0.4 seconds wide, past all work.
        task = json.loads(self.task.read_text())
        for stage in task['stages']:
            stage['costs'][0].pop('cumulative')
        self.task.write_text(json.dumps(task))
        stages = self.stages_of(self.selected())
        self.assertEqual((stages.get('preflight', 0), stages.get('implement', 0)), (6, 0))

    def test_children_are_listed_apart_and_counted_once_in_a_total_that_matches_the_rollup(self):
        self.add(record('r-1', None, usage(1000, 40)), record('r-2', None, usage(1000, 40)))
        self.add_child(agent_record(now(), usage(700, 20)), agent_record(now(), usage(300, 10)))
        self.map_with({MAIN: {'ledger': str(self.task)}, CHILD: {'ledger': str(self.task), 'parent': MAIN}})
        reading = self.selected('--stage-cost', 'preflight')['cumulative']
        self.assertEqual((reading['main_total']['requests_count'], reading['main_total']['input_tokens']), (2, 2000))
        self.assertEqual((reading['child_total']['requests_count'], reading['child_total']['input_tokens']), (2, 1000))
        self.assertEqual({name: reading['total'][name] for name in (*TOTALS, 'unknown_fields')},
                         {'requests_count': 4, 'input_tokens': 3000, 'output_tokens': 110, 'total_tokens': 3110,
                          'cache_read_tokens': 0, 'cache_write_tokens': 0, 'unknown_fields': []})
        self.assertEqual(reading['lower_bound'], False)
        self.complete('preflight', reading)
        # The rollup attributes the same four requests to the stage: its bucket is the stage cost's total.
        whole = self.selected()
        stage = [item for item in whole['by_stage'] if item['scope']['stage'] == 'preflight'][0]
        self.assertEqual({name: stage[name] for name in (*TOTALS, 'unknown_fields')},
                         {name: reading['total'][name] for name in (*TOTALS, 'unknown_fields')})
        self.assertEqual(self.stages_of(whole), {'preflight': 4})

    def test_a_child_without_a_window_is_unmapped_and_never_shown_as_zero_usage(self):
        self.add(record('r-1', None, usage(1000, 40)))
        self.add_child(agent_record(now(), usage(700, 20)))
        reading = self.selected('--stage-cost', 'preflight')['cumulative']
        self.assertEqual(reading['main_total']['requests_count'], 1)
        # The child's request is in no window: it is counted as unmapped, and the reading says it is a lower bound.
        self.assertEqual((reading['coverage']['stage_mapped'], reading['coverage']['stage_unmapped']), (1, 1))
        self.assertEqual(reading['coverage']['stage_coverage_ratio'], 0.5)
        self.assertEqual(reading['lower_bound'], True)
        self.assertEqual(reading['unknown'], ['compactions', 'unmapped_requests'])
        self.assertEqual(reading['total']['input_tokens'], 1000)

    def test_a_request_without_usage_keeps_every_sum_a_lower_bound_instead_of_filling_in_zero(self):
        broken = record('r-1', None, usage(0, 0), finish='error')
        del broken['response']['usage']
        self.add(broken, record('r-2', None, usage(1000, 40), attempt=3), record('r-3', None, usage(500, 10), finish='aborted'),
                 record('r-4', None, usage(300, 5), finish='stop'))
        reading = self.selected('--stage-cost', 'preflight')['cumulative']
        total = reading['total']
        self.assertEqual(total['unknown_fields'], sorted(FIELDS))
        self.assertEqual((total['input_tokens'], total['requests_without_usage']), (1800, 1))
        self.assertEqual((total['failed_requests'], total['aborted_requests'], total['retried_requests']), (1, 1, 1))
        self.assertEqual((reading['coverage']['usage_complete'], reading['coverage']['usage_complete_ratio']), (3, 0.75))
        self.assertEqual((reading['lower_bound'], reading['unknown'], reading['compactions']),
                         (True, ['compactions', 'usage'], None))

    def test_an_explicit_window_is_read_as_it_was_mapped(self):
        self.add(record('r-1', '2026-12-02T10:00:00Z', usage(1000, 40)), record('r-2', '2026-12-02T10:05:00Z', usage(1000, 40)),
                 record('r-3', '2026-12-02T11:00:00Z', usage(2000, 60)))
        self.map_with({MAIN: {'stages': [{'stage': 'review', 'from': '2026-12-02T10:00:00Z', 'until': '2026-12-02T11:00:00Z'}]}})
        reading = self.selected('--stage-cost', 'review')['cumulative']
        self.assertEqual(reading['window'], {'from': '2026-12-02T10:00:00Z', 'until': '2026-12-02T11:00:00Z', 'basis': 'explicit'})
        self.assertEqual((reading['total']['requests_count'], reading['coverage']['stage_unmapped']), (2, 1))

    def test_without_a_window_for_the_stage_the_reading_is_unavailable_and_never_zero(self):
        self.add(record('r-1', None, usage(1000, 40)))
        self.map_with({})
        result = self.tool('--root', self.root, '--session', MAIN, '--map', self.map_path, '--stage-cost', 'preflight')
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(set(json.loads(result.stdout)), {'basis', 'reason'})
        self.assertEqual(json.loads(result.stdout)['basis'], 'unavailable')
        self.assertIn('has no window for stage preflight', json.loads(result.stdout)['reason'])
        for chosen in (['--all'], ['--session', CHILD], ['--session', MAIN, '--session', CHILD]):
            result = self.tool('--root', self.root, '--map', self.map_path, '--stage-cost', 'preflight', *chosen)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout)['basis'], 'unavailable')
            self.assertIn('one main session', json.loads(result.stdout)['reason'])

    def test_what_the_rollup_prints_is_a_cost_file_that_the_ledger_accepts(self):
        self.add(record('r-1', None, usage(1000, 40)))
        path = self.root / 'cost.json'
        path.write_text(json.dumps(self.selected('--stage-cost', 'preflight')))
        sys.path.insert(0, str(SCRIPTS))
        self.addCleanup(sys.path.remove, str(SCRIPTS))
        import workflow
        self.assertEqual(set(workflow.declared_cost(path)), {'basis', 'cumulative'})
        # An unavailable stage cost is a whole file too, alone or next to a context snapshot.
        for cost in ({'basis': 'unavailable', 'cumulative': {'basis': 'unavailable'}},
                     {'basis': 'fixture', 'last_request': {'basis': 'unavailable'}, 'cumulative': {'basis': 'unavailable'}}):
            path.write_text(json.dumps(cost))
            self.assertEqual(workflow.declared_cost(path), cost)

    def test_the_ledger_still_takes_a_context_snapshot_alone_and_refuses_a_stage_cost_that_does_not_add_up(self):
        sys.path.insert(0, str(SCRIPTS))
        self.addCleanup(sys.path.remove, str(SCRIPTS))
        import workflow
        path = self.root / 'cost.json'
        # The shape recorded before the stage cost existed: a context snapshot alone is still a cost file.
        old = {'basis': 'fixture', 'last_request': {'tokens': 12000, 'basis': 'fixture'}, 'tokens': 12000}
        path.write_text(json.dumps(old))
        self.assertEqual(workflow.declared_cost(path), old)
        self.add(record('r-1', None, usage(1000, 40)))
        reading = self.selected('--stage-cost', 'preflight')

        def counted_twice(cost):
            cost['total'].update(requests_count=5)

        def child_left_out(cost):
            cost['coverage']['children_without_records'] = ['sess_subagent_agent_33333333-3333-4333-8333-000000000003']

        def zeros_for_unknown(cost):
            cost.update(main_total={'basis': 'unavailable'}, child_total={'basis': 'unavailable'},
                        total={'basis': 'unavailable'}, lower_bound=True)
            cost['coverage'].update(requests_total=0, usage_complete=0, stage_mapped=0, stage_unmapped=0,
                                    usage_complete_ratio=0, stage_coverage_ratio=0)

        def no_moment(cost):
            cost['window']['until'] = 'yesterday'

        def closed_before_it_opens(cost):
            cost['window'].update(**{'from': '2027-01-01T00:00:00Z'})

        for refused, change in (('total must count', counted_twice), ('lower_bound must be true', child_left_out),
                                ('never 0', zeros_for_unknown),
                                ('needs schema', lambda cost: cost.update(schema='personal-coding/cost-stage/2')),
                                ('window needs', no_moment),
                                ('window needs', lambda cost: cost['window'].pop('until')),
                                ('window needs', lambda cost: cost['window'].update(**{'from': 5})),
                                ('window needs', lambda cost: cost.pop('window')),
                                ('opens after it closes', closed_before_it_opens),
                                ('and the session it was read of', lambda cost: cost.pop('session')),
                                ('and the session it was read of', lambda cost: cost.update(session=' '))):
            with self.subTest(refused):
                cost = json.loads(json.dumps(reading))
                change(cost['cumulative'])
                path.write_text(json.dumps(cost))
                with self.assertRaisesRegex(ValueError, refused):
                    workflow.declared_cost(path)
        path.write_text(json.dumps(reading))
        self.assertEqual(workflow.declared_cost(path), reading)

    def test_a_ledger_stage_cost_without_a_readable_window_is_refused_not_passed_over(self):
        self.add(record('r-1', None, usage(1000, 40)), record('r-2', None, usage(1000, 40)))
        first = self.selected('--stage-cost', 'preflight')
        self.add(record('r-3', None, usage(2000, 60)))
        for broken in (lambda cost: cost['cumulative']['window'].update(until='yesterday'),
                       lambda cost: cost['cumulative'].pop('window'),
                       lambda cost: cost.update(cumulative={'basis': 'fixture', 'window': {'until': None}}),
                       lambda cost: cost.update(cumulative=['read'])):
            with self.subTest(cumulative=broken):
                self.task.write_text(json.dumps({'stages': []}))
                cost = json.loads(json.dumps(first))
                broken(cost)
                self.complete('preflight', cost, at=time.time() + 3600)
                result = self.tool('--root', self.root, '--session', MAIN, '--map', self.map_path)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertNotIn('Traceback', result.stderr)
                # Passed over, the completion an hour late would put all three requests in the stage.
                self.assertIn('without a readable window until', json.loads(result.stdout)['reason'])
                self.assertIn('preflight of ledger ' + str(self.task), json.loads(result.stdout)['reason'])

    def test_a_completion_whose_stage_cost_could_not_be_read_ends_its_stage_at_the_completion_time(self):
        self.add(record('r-1', None, usage(1000, 40)), record('r-2', None, usage(1000, 40)))
        self.add(record('r-3', None, usage(2000, 60)))
        # Nothing was read: no boundary is claimed, so the time of the completion is the only one there is.
        self.complete('preflight', {'basis': 'fixture', 'cumulative': {'basis': 'unavailable'}}, at=time.time() + 3600)
        self.assertEqual(self.stages_of(self.selected()), {'preflight': 3})


if __name__ == '__main__':
    unittest.main()
