"""Context reading through the public CLI, with synthetic host records under a temporary root."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import test_workflow as contract

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/zcode_reading.py'
sys.dont_write_bytecode = True  # Importing install.py must not leave files behind either.
spec = importlib.util.spec_from_file_location('zcode_reading_install', SCRIPT.with_name('install.py'))
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class ReadingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def cli(self, *args, env=None):
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], cwd=self.root,
                              capture_output=True, text=True, env=env)

    def rollout(self, session, records, tail=''):
        path = self.root / 'cli' / 'rollout' / ('model-io-' + session + '.jsonl')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(json.dumps(record) + '\n' for record in records) + tail)
        return path

    def process_table_env(self, *rows):
        """Environment whose ps answers from the given (pid, ppid, args) rows and nothing else."""
        table = self.root / 'ps-table'
        table.write_text(''.join('%s %s %s\n' % row for row in rows))
        bin_dir = self.root / 'bin'
        bin_dir.mkdir(exist_ok=True)
        (bin_dir / 'ps').write_text(FAKE_PS)
        (bin_dir / 'ps').chmod(0o755)
        return dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ.get('PATH', ''),
                    READING_TEST_PS_TABLE=str(table))

    def transcript(self, parent, records, tail=''):
        path = self.root / 'cli' / 'agents' / parent / ('agent_' + AGENT) / 'transcript.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(json.dumps(record) + '\n' for record in records) + tail)
        return path

    def assert_unavailable_cost_file(self, result, code, *reason_parts):
        """The run exited with code and its stdout is the unavailable --cost file, whose reason names each part."""
        self.assertEqual(result.returncode, code, result.stderr)
        reading = json.loads(result.stdout)
        self.assertEqual({key: reading[key] for key in ('basis', 'last_request')},
                         {'basis': 'unavailable', 'last_request': {'basis': 'unavailable'}})
        self.assertEqual(set(reading), {'basis', 'last_request', 'reason'})
        for part in reason_parts:
            self.assertIn(part, reading['reason'])
        return reading

    def test_help_states_read_only_and_zcode_only(self):
        result = self.cli('--help')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r'[Rr]ead-only')
        self.assertIn('ZCode', result.stdout)

    def test_main_session_takes_the_last_main_turn_and_skips_the_title_request(self):
        path = self.rollout(MAIN, [main_record(90000, '2026-12-02T10:00:00.000Z', messages=9),
                                   main_record(114361, '2026-12-02T10:05:00.000Z', messages=14),
                                   main_record(318, '2026-12-02T10:05:03.000Z', query='session_title', messages=1)])
        result = self.cli('--root', self.root, '--session', MAIN, '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        reading = json.loads(result.stdout)
        self.assertEqual(reading['last_request']['tokens'], 114361)
        self.assertEqual(reading['completed_at'], '2026-12-02T10:05:00.000Z')
        self.assertEqual(reading['message_count'], 14)
        self.assertEqual(reading['session'], MAIN)
        self.assertEqual(reading['kind'], 'main')
        self.assertEqual(reading['source'], str(path))
        # inputTokens adds the cached input; the basis says so, as the cost-file shape requires.
        basis = ('ZCode model-io last main_turn response.usage.inputTokens including cached input, session ' + MAIN
                 + ', completed 2026-12-02T10:05:00.000Z')
        self.assertEqual(reading['last_request']['basis'], basis)
        self.assertEqual(reading['basis'], basis)  # The object is a --cost file as is.

    def test_truncated_last_line_is_skipped_for_the_complete_record_before_it(self):
        cut = json.dumps(main_record(60000, '2026-12-02T10:09:00.000Z'))[:40]
        self.rollout(MAIN, [main_record(50000, '2026-12-02T10:01:00.000Z'),
                            main_record(77777, '2026-12-02T10:02:00.000Z')], tail=cut)
        result = self.cli('--root', self.root, '--session', MAIN, '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        reading = json.loads(result.stdout)
        self.assertEqual(reading['last_request']['tokens'], 77777)
        self.assertEqual(reading['completed_at'], '2026-12-02T10:02:00.000Z')

    def test_missing_rollout_file_reports_unavailable(self):
        (self.root / 'cli' / 'rollout').mkdir(parents=True)
        result = self.cli('--root', self.root, '--session', MAIN, '--json')
        reading = self.assert_unavailable_cost_file(result, 1, 'model-io-' + MAIN + '.jsonl', 'not found')
        self.assertEqual(result.stderr, '')
        self.assertEqual(reading['reason'],
                         'rollout file not found: ' + str(self.root / 'cli' / 'rollout' / ('model-io-' + MAIN + '.jsonl')))

    def test_unusable_rollout_content_reports_unavailable(self):
        title_only = [main_record(318, '2026-12-02T10:00:00.000Z', query='session_title', messages=1)]
        text_tokens = main_record(900, '2026-12-02T10:00:00.000Z')
        text_tokens['response']['usage']['inputTokens'] = '900'
        negative = main_record(-5, '2026-12-02T10:00:00.000Z')
        cases = (('empty file', [], '', 'empty'), ('blank lines only', [], '\n\n', 'main_turn'),
                 ('title request only', title_only, '', 'main_turn'), ('tokens are text', [text_tokens], '', 'main_turn'),
                 ('tokens are negative', [negative], '', 'main_turn'))
        for label, records, tail, reason in cases:
            with self.subTest(label):
                path = self.rollout(MAIN, records, tail=tail)
                result = self.cli('--root', self.root, '--session', MAIN, '--json')
                self.assert_unavailable_cost_file(result, 1, reason, path.name)

    def test_text_output_names_the_reading_or_the_unavailable_reason(self):
        self.rollout(MAIN, [main_record(114361, '2026-12-02T10:05:00.000Z')])
        result = self.cli('--root', self.root, '--session', MAIN)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assertEqual(len(result.stdout.splitlines()), 1, result.stdout)
        for part in ('114361', MAIN, '2026-12-02T10:05:00.000Z'):
            self.assertIn(part, result.stdout)

        result = self.cli('--root', self.root, '--session', MAIN + '0')
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertEqual(result.stdout, '')
        self.assertIn('not found', result.stderr)
        # The way to a --cost file is the --json output, not a hand-written object.
        self.assertIn('--json', result.stderr)
        self.assertIn('--cost', result.stderr)
        self.assertIn('do not estimate', result.stderr)

    def test_session_id_is_read_from_process_arguments(self):
        # The parent of the script is the first process asked; the stand-in ps lends it each argument line.
        parent = '/Users/u/.zcode/cli/exec/bash-startup/' + MAIN + '/'
        child = '/tmp/bash-startup/' + CHILD + '/'
        self.rollout(MAIN, [main_record(4321, '2026-12-02T10:05:00.000Z')])
        self.rollout(CHILD, [child_record(8765, '2026-12-02T10:05:00.000Z', 7)])
        cases = ({'args': "/bin/bash -c . '/x/snap.sh' . '" + parent + "embedded-search-startup-1.sh'",
                  'session': MAIN, 'tokens': 4321},
                 {'args': "bash " + child + "embedded-search-startup-2.sh", 'session': CHILD, 'tokens': 8765},
                 {'args': '/bin/bash -c python3 scripts/zcode_reading.py'},
                 {'args': 'bash-startup/sess_short/embedded-search-startup-1.sh'},
                 {'args': 'zcode-cli'})
        for case in cases:
            args = case['args']
            with self.subTest(args[:40]):
                result = self.cli('--root', self.root, '--json', env=self.process_table_env((os.getpid(), 1, args)))
                if 'session' not in case:
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertIn('--session', result.stderr)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    reading = json.loads(result.stdout)
                    self.assertEqual((reading['session'], reading['last_request']['tokens']),
                                     (case['session'], case['tokens']))

    def test_unidentified_session_exits_two_and_asks_for_the_session_argument(self):
        result = self.cli('--root', self.root, env=self.process_table_env())
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(result.stdout, '')
        self.assertIn('--session', result.stderr)

    def test_unidentified_session_with_json_prints_an_unavailable_cost_file(self):
        result = self.cli('--root', self.root, '--json', env=self.process_table_env())
        self.assert_unavailable_cost_file(result, 2, '--session')
        self.assertIn('--session', result.stderr)

    def test_session_is_found_by_walking_up_at_most_six_processes(self):
        startup = '/x/bash-startup/%s/embedded-search-startup-1.sh'
        pids = [os.getpid()] + list(range(700001, 700007))
        self.rollout(MAIN, [main_record(4321, '2026-12-02T11:00:00.000Z')])
        self.transcript(PARENT, [agent_record('model_complete', 8765, '2026-12-02T11:00:00.000Z')])
        cases = ({'level': 1, 'session': MAIN, 'tokens': 4321},
                 {'level': 6, 'session': CHILD, 'tokens': 8765},
                 {'level': 7})
        for case in cases:
            level = case['level']
            with self.subTest(level):
                # Level 1 is the parent of the script; every later level is the ppid of the one before.
                rows = [(pids[i - 1], pids[i] if i < 7 else 1, 'process %d' % i) for i in range(1, 8)]
                rows[level - 1] = (pids[level - 1], rows[level - 1][1],
                                   'bash ' + startup % case.get('session', 'not-a-session'))
                result = self.cli('--root', self.root, '--json', env=self.process_table_env(*rows))
                if 'session' not in case:
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertIn('--session', result.stderr)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    reading = json.loads(result.stdout)
                    self.assertEqual((reading['session'], reading['last_request']['tokens']),
                                     (case['session'], case['tokens']))

    def test_child_takes_the_last_model_complete_and_ignores_turn_and_network_totals(self):
        path = self.transcript(PARENT, [
            agent_record('model_complete', 23456, '2026-12-02T12:00:00.000Z'),
            agent_record('model_complete', 45678, '2026-12-02T12:01:00.000Z'),
            agent_record('model_network_status', 45678, '2026-12-02T12:01:05.000Z'),
            agent_record('turn_complete', 999999, '2026-12-02T12:01:06.000Z', modelRequestCount=7)])
        # Both records exist: the transcript is the source and the model-io file is not consulted.
        self.rollout(CHILD, [child_record(144620, '2026-12-02T12:01:00.000Z', 10)])
        result = self.cli('--root', self.root, '--session', CHILD, '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        reading = json.loads(result.stdout)
        self.assertEqual(reading['last_request']['tokens'], 45678)
        self.assertEqual(reading['completed_at'], '2026-12-02T12:01:00.000Z')
        self.assertIsNone(reading['message_count'])
        self.assertEqual(reading['kind'], 'child')
        self.assertEqual(reading['session'], CHILD)
        self.assertEqual(reading['source'], str(path))
        self.assertEqual(reading['last_request']['basis'],
                         'ZCode child transcript last model_complete payload.usage.inputTokens including cached input, agent agent_'
                         + AGENT + ', completed 2026-12-02T12:01:00.000Z')

    def test_child_transcript_is_searched_by_agent_id_and_the_newest_one_is_used(self):
        older = self.transcript('sess_11111111-1111-1111-1111-111111111111', [agent_record('model_complete', 111, '2026-12-02T12:00:00.000Z')])
        newer = self.transcript(PARENT, [agent_record('model_complete', 222, '2026-12-02T12:00:00.000Z')])
        os.utime(older, (1796000000, 1796000000))
        os.utime(newer, (1796000001, 1796000001))
        result = self.cli('--root', self.root, '--session', CHILD, '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        reading = json.loads(result.stdout)
        self.assertEqual(reading['last_request']['tokens'], 222)
        self.assertEqual(reading['source'], str(newer))

    def test_child_without_transcript_falls_back_to_its_own_rollout_file(self):
        # While it is running, a child's directory holds metadata.json only (ZCode 3.8.1, 2026-12-02).
        (self.root / 'cli' / 'agents' / PARENT / ('agent_' + AGENT)).mkdir(parents=True)
        (self.root / 'cli' / 'agents' / PARENT / ('agent_' + AGENT) / 'metadata.json').write_text('{}')
        path = self.rollout(CHILD, [child_record(16000, '2026-12-02T15:40:16.026Z', 7),
                                    child_record(144620, '2026-12-02T15:40:24.718Z', 10),
                                    main_record(318, '2026-12-02T15:40:25.000Z', query='session_title', messages=1)])
        result = self.cli('--root', self.root, '--session', CHILD, '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        reading = json.loads(result.stdout)
        self.assertEqual(reading['last_request']['tokens'], 144620)
        self.assertEqual(reading['completed_at'], '2026-12-02T15:40:24.718Z')
        self.assertEqual(reading['message_count'], 10)
        self.assertEqual(reading['session'], CHILD)
        self.assertEqual(reading['kind'], 'child')
        self.assertEqual(reading['source'], str(path))
        self.assertEqual(reading['basis'], 'ZCode model-io last child response.usage.inputTokens including cached input, session '
                         + CHILD + ', completed 2026-12-02T15:40:24.718Z')

    def test_child_transcript_without_a_qualified_record_does_not_fall_back_to_rollout(self):
        # A transcript that exists stays the source even when it holds no usable record: the rollout file
        # beside it is not consulted (docs/ZCODE.md, child contexts).
        rollout = self.rollout(CHILD, [child_record(144620, '2026-12-02T12:01:00.000Z', 10)])
        cases = ({'label': 'empty transcript', 'records': [], 'reason': 'record file is empty'},
                 {'label': 'transcript without model_complete',
                  'records': [agent_record('model_network_status', 45678, '2026-12-02T12:01:05.000Z'),
                              agent_record('turn_complete', 999999, '2026-12-02T12:01:06.000Z', modelRequestCount=7)],
                  'reason': 'no model_complete record'})
        for case in cases:
            with self.subTest(case['label']):
                path = self.transcript(PARENT, case['records'])
                result = self.cli('--root', self.root, '--session', CHILD, '--json')
                reading = self.assert_unavailable_cost_file(result, 1, case['reason'], str(path))
                self.assertNotIn('144620', result.stdout)
                self.assertNotIn(rollout.name, reading['reason'])

    def test_child_transcript_passes_over_model_complete_records_whose_tokens_are_not_a_count(self):
        # inputTokens that is not a non-negative integer leaves its model_complete record unqualified, like a
        # line that is not complete JSON: the search goes on to the record before it, and never to the rollout file.
        unusable = (('tokens are text', '900'), ('tokens are negative', -5), ('tokens are absent', None))
        rollout = self.rollout(CHILD, [child_record(144620, '2026-12-02T12:01:00.000Z', 10)])
        for label, value in unusable:
            bad = agent_record('model_complete', 45678, '2026-12-02T12:01:00.000Z')
            if value is None:
                del bad['payload']['usage']['inputTokens']
            else:
                bad['payload']['usage']['inputTokens'] = value
            cases = ({'where': 'after a qualified record',
                      'records': [agent_record('model_complete', 23456, '2026-12-02T12:00:00.000Z'), bad],
                      'tokens': 23456, 'completed': '2026-12-02T12:00:00.000Z'},
                     {'where': 'alone', 'records': [bad], 'tokens': None})
            for case in cases:
                with self.subTest(label + ', ' + case['where']):
                    path = self.transcript(PARENT, case['records'])
                    result = self.cli('--root', self.root, '--session', CHILD, '--json')
                    self.assertNotIn('144620', result.stdout)  # The rollout file beside the transcript is not read.
                    self.assertNotIn(rollout.name, result.stdout)
                    if case['tokens'] is None:
                        self.assert_unavailable_cost_file(result, 1, 'no model_complete record', str(path))
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        reading = json.loads(result.stdout)
                        self.assertEqual((reading['last_request']['tokens'], reading['completed_at'], reading['source']),
                                         (case['tokens'], case['completed'], str(path)))

    def test_child_transcript_with_a_half_written_line_reads_the_complete_record_before_it_or_nothing(self):
        # A line cut while being written is skipped like in every record file; when no complete qualified record
        # is left, the transcript still is the source and the rollout file is not consulted (docs/ZCODE.md).
        cut = json.dumps(agent_record('model_complete', 45678, '2026-12-02T12:01:00.000Z'))[:40]
        cases = ({'label': 'cut line only', 'records': [], 'tokens': None},
                 {'label': 'another record, then a cut line',
                  'records': [agent_record('model_network_status', 45678, '2026-12-02T12:01:05.000Z')], 'tokens': None},
                 {'label': 'complete record, then a cut line',
                  'records': [agent_record('model_complete', 23456, '2026-12-02T12:00:00.000Z')], 'tokens': 23456})
        rollout = self.rollout(CHILD, [child_record(144620, '2026-12-02T12:01:00.000Z', 10)])
        for case in cases:
            with self.subTest(case['label']):
                path = self.transcript(PARENT, case['records'], tail=cut)
                result = self.cli('--root', self.root, '--session', CHILD, '--json')
                self.assertNotIn('144620', result.stdout)
                self.assertNotIn(rollout.name, result.stdout)
                if case['tokens'] is None:
                    reading = self.assert_unavailable_cost_file(result, 1, 'no model_complete record', str(path))
                    self.assertNotIn('record file is empty', reading['reason'])
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    reading = json.loads(result.stdout)
                    self.assertEqual((reading['last_request']['tokens'], reading['source']), (case['tokens'], str(path)))

    def test_child_without_transcript_or_rollout_record_reports_unavailable(self):
        (self.root / 'cli' / 'agents' / PARENT / ('agent_' + AGENT)).mkdir(parents=True)
        title_only = [main_record(318, '2026-12-02T15:40:25.000Z', query='session_title', messages=1)]
        file = 'model-io-' + CHILD + '.jsonl'
        # Both files are named: the model-io file name alone already contains the agent id.
        cases = ({'label': 'no model-io file either', 'parts': ('transcript.jsonl', 'agent_' + AGENT, file)},
                 {'label': 'empty model-io file', 'records': [], 'parts': ('empty', file)},
                 {'label': 'no child request in it', 'records': title_only, 'parts': ('child record', file)})
        for case in cases:
            with self.subTest(case['label']):
                (self.root / 'cli' / 'rollout' / file).unlink(missing_ok=True)
                if 'records' in case:
                    self.rollout(CHILD, case['records'])
                result = self.cli('--root', self.root, '--session', CHILD, '--json')
                self.assert_unavailable_cost_file(result, 1, *case['parts'])
        result = self.cli('--root', self.root, '--session', CHILD)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, '')
        self.assertIn('--cost', result.stderr)

    def test_default_root_is_the_zcode_directory_under_home(self):
        (self.root / 'home' / '.zcode' / 'cli' / 'rollout').mkdir(parents=True)
        (self.root / 'home' / '.zcode' / 'cli' / 'rollout' / ('model-io-' + MAIN + '.jsonl')).write_text(
            json.dumps(main_record(114361, '2026-12-02T10:05:00.000Z')) + '\n')
        result = self.cli('--session', MAIN, '--json', env=dict(os.environ, HOME=str(self.root / 'home')))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['last_request']['tokens'], 114361)

    def test_long_records_are_read_across_block_edges_and_optional_fields_may_be_absent(self):
        padding = {'request': {'messages': ['x' * 1500000]}}
        big_title = {**main_record(318, '2026-12-02T10:06:00.000Z', query='session_title', messages=1), **padding}
        stripped = main_record(77777, '2026-12-02T10:02:00.000Z')
        del stripped['request']
        undated = main_record(77777, '2026-12-02T10:02:00.000Z')
        del undated['completedAt']
        cases = ({'label': 'last record crosses blocks',
                  'records': [main_record(50000, '2026-12-02T10:01:00.000Z'), {**stripped, **padding}],
                  'completed': '2026-12-02T10:02:00.000Z', 'messages': None},
                 {'label': 'first record only, then a long title request',
                  'records': [stripped, big_title],
                  'completed': '2026-12-02T10:02:00.000Z', 'messages': None},
                 {'label': 'record without a completion time',
                  'records': [undated], 'completed': None, 'messages': 14})
        for case in cases:
            with self.subTest(case['label']):
                self.rollout(MAIN, case['records'])
                result = self.cli('--root', self.root, '--session', MAIN, '--json')
                self.assertEqual(result.returncode, 0, result.stderr)
                reading = json.loads(result.stdout)
                self.assertEqual(reading['last_request']['tokens'], 77777)
                self.assertEqual(reading['completed_at'], case['completed'])
                self.assertEqual(reading['message_count'], case['messages'])
                self.assertTrue(reading['last_request']['basis'].endswith(
                    'completed ' + (case['completed'] or 'unknown')))

    def test_json_output_carries_the_documented_keys_and_no_derived_numbers(self):
        self.rollout(MAIN, [main_record(114361, '2026-12-02T10:05:00.000Z')])
        self.transcript(PARENT, [agent_record('model_complete', 45678, '2026-12-02T12:01:00.000Z')])
        for case in ({'session': MAIN, 'message_count': 14}, {'session': CHILD, 'message_count': None}):
            session = case['session']
            with self.subTest(session):
                result = self.cli('--root', self.root, '--session', session, '--json')
                self.assertEqual(result.returncode, 0, result.stderr)
                reading = json.loads(result.stdout)
                self.assertEqual(set(reading), {'basis', 'last_request', 'session', 'kind', 'source', 'completed_at',
                                               'message_count'})
                self.assertEqual(set(reading['last_request']), {'tokens', 'basis'})
                self.assertIs(type(reading['basis']), str)
                self.assertIs(type(reading['last_request']['tokens']), int)
                self.assertIs(type(reading['last_request']['basis']), str)
                self.assertEqual(reading['message_count'], case['message_count'])
                main_usage, child_usage = usage(114361), usage(45678)
                others = (main_usage['totalTokens'], child_usage['totalTokens'],
                          main_usage['cacheReadTokens'], child_usage['cacheReadTokens'],
                          main_usage['cacheWriteTokens'], child_usage['cacheWriteTokens'])
                for other in others:  # Totals and cache fields are not reported.
                    self.assertNotIn(str(other), result.stdout)

    def test_running_the_command_leaves_the_records_untouched(self):
        self.rollout(MAIN, [main_record(114361, '2026-12-02T10:05:00.000Z')])
        self.transcript(PARENT, [agent_record('model_complete', 45678, '2026-12-02T12:01:00.000Z')])
        (self.root / 'cli' / 'rollout' / ('model-io-' + MAIN + '0.jsonl')).write_text('')
        (self.root / 'cli' / 'agents' / PARENT / ('agent_' + AGENT) / 'transcript.jsonl.bak').write_text('x')
        env = self.process_table_env((os.getpid(), 1, '/bin/bash /x/bash-startup/' + MAIN + '/startup-1.sh'))
        before = snapshot(self.root / 'cli')
        runs = [self.cli('--root', self.root, '--session', session, '--json') for session in (MAIN, CHILD, MAIN + '0')]
        runs.append(self.cli('--root', self.root, '--json', env=env))
        runs.append(self.cli('--root', self.root, env=self.process_table_env()))
        self.assertEqual([run.returncode for run in runs], [0, 0, 1, 0, 2], [run.stderr for run in runs])
        self.assertEqual(snapshot(self.root / 'cli'), before)
        self.assertEqual(sorted(p.name for p in (self.root / 'cli').iterdir()), ['agents', 'rollout'])

    def test_installed_copy_reads_without_the_source_tree(self):
        dest = self.root / 'installed'
        installer.install(SCRIPT.parents[1], dest)
        self.rollout(MAIN, [main_record(114361, '2026-12-02T10:05:00.000Z')])
        command = [sys.executable, str(dest / 'scripts/zcode_reading.py')]
        helped = subprocess.run(command + ['--help'], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(helped.returncode, 0, helped.stderr)
        result = subprocess.run(command + ['--root', str(self.root), '--session', MAIN, '--json'],
                                cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['last_request']['tokens'], 114361)


FAKE_PS = """#!/bin/sh
# Stand-in for ps: "pid ppid args" lines, one per process, come from $READING_TEST_PS_TABLE.
[ "$1" = "-o" ] && [ "$3" = "-p" ] || exit 2
found=1
while read -r table_pid table_ppid table_args; do
  [ "$table_pid" = "$4" ] || continue
  found=0
  case "$2" in args=) printf '%s\\n' "$table_args" ;; ppid=) printf ' %s\\n' "$table_ppid" ;; esac
  break
done < "$READING_TEST_PS_TABLE"
exit $found
"""


def snapshot(directory):
    """Name, type, content and modification time of everything below a directory."""
    return {str(path.relative_to(directory)): ('dir' if path.is_dir() else path.read_bytes(), path.stat().st_mtime_ns)
            for path in directory.rglob('*')}


OUTPUT_TOKENS = 300


def usage(tokens):
    """Synthetic usage counts with rounded cache shares; inputTokens includes the cached input."""
    half = max(tokens, 0) // 2
    return {'inputTokens': tokens, 'outputTokens': OUTPUT_TOKENS, 'totalTokens': tokens + OUTPUT_TOKENS,
            'cacheReadTokens': half // 100 * 100, 'cacheWriteTokens': half // 1000 * 100}


def main_record(tokens, completed, query='main_turn', messages=14):
    return {'attempt': 0, 'completedAt': completed, 'durationMs': 1873,
            'model': {'role': 'main' if query == 'main_turn' else 'lite'}, 'querySource': query,
            'request': {'messageCount': messages}, 'requestId': 'req-1', 'response': {'usage': usage(tokens)},
            'sessionId': MAIN, 'startedAt': completed, 'traceId': 'trace-1', 'turnId': 'turn-1', 'type': 'model_io'}


def agent_record(kind, tokens, at, **usage_extra):
    return {'id': 'entry-1', 'payload': {'usage': dict(usage(tokens), **usage_extra)}, 'sequenceNumber': 0,
            'sessionId': CHILD, 'timestamp': at, 'traceId': 'trace-1', 'turnId': 'turn-1', 'type': kind}


def child_record(tokens, completed, messages):
    """One request of the child as its own model-io file holds it."""
    return {**main_record(tokens, completed, query='subagent', messages=messages), 'sessionId': CHILD}


# Fixed synthetic session ids in the host's formats: sess_<uuid> and sess_subagent_agent_<uuid>.
MAIN = 'sess_11111111-1111-4111-8111-000000000001'
CHILD = 'sess_subagent_agent_22222222-2222-4222-8222-000000000002'
AGENT = CHILD[len('sess_subagent_agent_'):]
PARENT = 'sess_33333333-3333-4333-8333-000000000003'


class ReadingCostFileTests(unittest.TestCase):
    """The --json output as the --cost file of a stage completion; the workflow helpers are the contract's."""
    setUp = contract.WorkflowTests.setUp
    git = contract.WorkflowTests.git
    cli = contract.WorkflowTests.cli
    plan = contract.WorkflowTests.plan
    state = contract.WorkflowTests.state
    stage = contract.WorkflowTests.stage
    complete = contract.WorkflowTests.complete
    make_receipt = contract.WorkflowTests.make_receipt
    rollout = ReadingTests.rollout

    def reading_output(self, name, session):
        """The --json output of one reading run redirected into a file, as the usage note writes it."""
        path = self.root / name
        with path.open('w') as out:
            result = subprocess.run([sys.executable, str(SCRIPT), '--root', str(self.root), '--session', session, '--json'],
                                    cwd=self.root, stdout=out, stderr=subprocess.PIPE, text=True)
        return path, result

    def test_reading_output_is_accepted_as_the_cost_file_as_is(self):
        self.rollout(MAIN, [main_record(2000, '2026-12-02T10:05:00.000Z', messages=9)])
        self.assertEqual(self.plan().returncode, 0)
        receipt = self.make_receipt('preflight')
        cost, result = self.reading_output('cost-reading.json', MAIN)
        self.assertEqual(result.returncode, 0, result.stderr)
        completed = self.cli('stage-complete', self.record, '--stage', 'preflight', '--receipt', receipt, '--cost', cost)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        # Stored as declared, with the reading's own basis; the keys that only serve a check are not kept.
        reading = json.loads(cost.read_text())
        recorded = self.stage('preflight')['costs'][-1]
        self.assertEqual(set(recorded), {'at', 'basis', 'last_request'})
        self.assertEqual((recorded['basis'], recorded['last_request']), (reading['basis'], reading['last_request']))
        self.assertEqual((recorded['last_request']['tokens'], recorded['basis']), (2000, reading['last_request']['basis']))
        self.assertEqual(self.stage('preflight')['status'], 'passed')

    def test_unavailable_output_is_accepted_as_the_cost_file_as_is(self):
        self.assertEqual(self.plan().returncode, 0)
        self.assertEqual(self.complete('preflight').returncode, 0)
        receipt = self.make_receipt('document')
        cost, result = self.reading_output('cost-unavailable.json', MAIN)  # No record under this root.
        self.assertEqual(result.returncode, 1, result.stderr)
        completed = self.cli('stage-complete', self.record, '--stage', 'document', '--receipt', receipt, '--cost', cost)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        # Both bases are unavailable and the reason stays out of the ledger.
        recorded = self.stage('document')['costs'][-1]
        self.assertEqual(set(recorded), {'at', 'basis', 'last_request'})
        self.assertEqual((recorded['basis'], recorded['last_request']), ('unavailable', {'basis': 'unavailable'}))
        self.assertEqual(self.stage('document')['status'], 'passed')


if __name__ == '__main__':
    unittest.main()
