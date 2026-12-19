"""Document-contract tests for the compaction-executor decision (ADR-0004, issue #8): doc-only clauses,
plus the reading checklist of docs/ZCODE.md applied to the real command's output on synthetic records."""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_v11_docs import heading_slug  # Sibling test module; unittest discover puts tests/ on sys.path.

ROOT = Path(__file__).resolve().parents[1]
READING = ROOT / 'scripts' / 'zcode_reading.py'
ADR = 'docs/adr/0004-main-session-owns-compaction-rotate-as-recovery.md'
ADR1 = 'docs/adr/0001-rotate-per-ticket-keep-thinking-in-main-session.md'
SCENARIOS = ('检查与记录', '接近与到线', '趋势提醒', '思考压缩', '无压缩能力', '拆票及实施', '缺数或串会话',
             '探查回传', 'Home v2 回归')
UNMEASURED = ('接近与到线', '思考压缩', '无压缩能力', '拆票及实施', 'Home v2 回归')
# Verdict category per scenario; a scenario not listed here is 待验. 实测通过: every claim was measured.
# 部分通过: some claims were measured and the rest are 待验. A category and its key words exclude each other.
PARTIAL = ('检查与记录', '趋势提醒', '缺数或串会话', '探查回传')
BULLETS = ('检查点', '接近与到线', '趋势提醒', '思考阶段压缩', '无压缩能力', '拆票及实施', '缺数或串会话')
ENTRY_DOCUMENTS = ('WORKFLOW.md', 'GLOSSARY.md', 'docs/CONTEXT.md', 'docs/ZCODE.md', 'docs/EXECUTION.md')
# Links the rule text depends on: the target file and the #anchor must both exist.
KEY_LINKS = (
    ('WORKFLOW.md', '[ADR-0004](docs/adr/0004-main-session-owns-compaction-rotate-as-recovery.md)'),
    ('WORKFLOW.md', '[宿主适配](docs/ZCODE.md#上下文读数)'),
    ('WORKFLOW.md', '[会话结构](docs/CONTEXT.md#交接模板)'),
    ('GLOSSARY.md', '[WORKFLOW §4](WORKFLOW.md#派工模板)'),
    ('docs/CONTEXT.md', '[WORKFLOW §4](../WORKFLOW.md#派工模板)'),
    ('docs/CONTEXT.md', '[GLOSSARY.md](../GLOSSARY.md)'),
    ('docs/ZCODE.md', '[WORKFLOW §4](../WORKFLOW.md#派工模板)'),
    ('docs/EXECUTION.md', '[WORKFLOW §4](../WORKFLOW.md#派工模板)'),
    ('docs/EXECUTION.md', '[验收样例](ACCEPTANCE.md#缺数或串会话)'),
    ('docs/ACCEPTANCE.md', '[WORKFLOW §4](../WORKFLOW.md#派工模板)'),
    ('docs/ACCEPTANCE.md', '[ZCODE 适配](ZCODE.md#上下文读数)'),
    ('docs/ACCEPTANCE.md', '[会话结构](CONTEXT.md#交接模板)'),
    ('docs/ACCEPTANCE.md', '[会话结构](CONTEXT.md#探查回传)'),
    ('docs/ACCEPTANCE.md', '[ADR-0004](adr/0004-main-session-owns-compaction-rotate-as-recovery.md)'),
    (ADR, '[验收样例](../ACCEPTANCE.md)'),
    (ADR, '[GLOSSARY.md](../../GLOSSARY.md)'),
    (ADR1, '[ADR-0004](0004-main-session-owns-compaction-rotate-as-recovery.md)'),
)
# Synthetic session ids in the host's formats; the step a reading has to be later than.
MAIN = 'sess_11111111-1111-4111-8111-000000000001'
OTHER = 'sess_22222222-2222-4222-8222-000000000002'
CHILD = 'sess_subagent_agent_33333333-3333-4333-8333-000000000003'
STEP = '2026-12-19T10:30:00.000Z'


def flat(relative):
    return re.sub(r'\s+', ' ', (ROOT / relative).read_text(encoding='utf-8'))


def model_io(session, query, tokens, completed):
    """One model-io record in the shape scripts/zcode_reading.py reads; ids and numbers are synthetic."""
    return {'completedAt': completed, 'querySource': query, 'request': {'messageCount': 14},
            'response': {'usage': {'inputTokens': tokens}}, 'sessionId': session, 'type': 'model_io'}


def checklist_problems(result, expected_session, not_before):
    """The four checks of docs/ZCODE.md「检查点用法」applied to one run of the reading command."""
    problems = []
    if result.returncode != 0:
        problems.append('退出码 %d' % result.returncode)
    reading = json.loads(result.stdout)
    if reading.get('kind') != 'main':
        problems.append('kind 是 %s' % reading.get('kind'))
    if reading.get('session') != expected_session:
        problems.append('session 是 %s' % reading.get('session'))
    if not reading.get('completed_at') or reading['completed_at'] <= not_before:
        problems.append('completed_at 不晚于 %s' % not_before)
    return problems


class CompactionExecutorDocTests(unittest.TestCase):
    def test_budget_bullets_carry_the_single_rule(self):
        work = flat('WORKFLOW.md')
        start = work.index('**上下文与资源预算**')
        budget = work[start:work.index('## 5.', start)]
        for name in BULLETS:
            with self.subTest(bullet=name):
                self.assertIn('- **' + name + '**：', budget)
        for phrase in ('python3 scripts/zcode_reading.py --session <主会话ID> --json', '140000+9999 未接近',
                       '140000+10000 接近', '没有估算标未知，缩段复测', '149999 未到线', '实测 ≥150000 无条件执行到线动作',
                       '估算不覆盖实测', '64000→96000 提醒', '64000→95999 不提醒', '样本不足不推趋势', '同一阶段只提醒一次',
                       '合并成一条提示，到线动作照常执行',
                       '先保存摘要、票与当前树、决定和约束、验收状态、阻塞、下一动作和证据指针',
                       '宿主完成回执、同会话新鲜读数下降且低于线、约束复核齐全', '三者齐备才记为恢复',
                       '读数未降或结果不明不报成功', '旧会话与新会话 ID 不同且可关联', '单列记为「换新等效恢复」',
                       '借例外不能消除偏离', '当场记下时间、读数和原因，重拆剩余工作，每票换新，重活派出',
                       '实施中到线先保存状态再拆余项', '禁止补零', '输入下降本身不能证明压缩成功'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, budget)

    def test_glossary_names_the_terms_without_a_second_copy_of_the_rule(self):
        glossary = flat('GLOSSARY.md')
        for term in ('接近', '到线', '压缩', '换新等效恢复', '偏离'):
            with self.subTest(term=term):
                self.assertIn('**' + term + '**:', glossary)
        self.assertIn('到线处理规则以 [WORKFLOW §4](WORKFLOW.md#派工模板) 的上下文与资源预算为唯一权威', glossary)
        for relative in ('GLOSSARY.md', 'docs/CONTEXT.md', 'docs/EXECUTION.md', 'docs/ZCODE.md', ADR):
            with self.subTest(path=relative):
                for number in ('140000', '149999', '95999'):
                    self.assertNotIn(number, flat(relative))

    def test_adr_records_executor_exception_evidence_and_stop_paths(self):
        adr = flat(ADR)
        for phrase in ('status: accepted', '主会话里的 Agent 发起与复核，宿主执行', '事项 224', '换新等效恢复',
                       '宿主完成回执、同会话的新鲜读数下降且低于线、约束复核齐全', '停步核对，不报成功',
                       '借例外不能消除已经发生的偏离', '成本 schema 不变', '](../ACCEPTANCE.md)'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, adr)
        link = '[ADR-0004](0004-main-session-owns-compaction-rotate-as-recovery.md)'
        for earlier in ('0001-rotate-per-ticket-keep-thinking-in-main-session.md',
                        '0003-fix-rounds-in-fresh-subcontexts-judge-context-use.md'):
            with self.subTest(earlier=earlier):
                self.assertIn(link, flat('docs/adr/' + earlier))

    def test_second_use_stop_paths_and_single_authority_are_pinned(self):
        work = flat('WORKFLOW.md')
        start = work.index('**上下文与资源预算**')
        budget = work[start:work.index('## 5.', start)]
        for phrase in ('压缩只用在思考阶段兜底', '已需压缩指思考阶段的实测主读数已到线（≥150000）',
                       '预估或接近都不算；接近不触发「无压缩能力」的例外',
                       'Agent 自己记下的「已请求压缩」不算回执',
                       '约束复核的载体是任务记录或交接文件里逐项列出约束与出处的清单',
                       '压后仍达线按原规则换新', '确认无能力要有当时保存的核对记录', '按未确认处理',
                       '既无压缩能力又换新不了（例如宿主没有新 agent 可用）时停步核对并记偏离，不把压缩扩到第二用途',
                       '宿主能力未确认、超时、回执不明或交接不全时停步核对；借例外不能消除偏离'):
            with self.subTest(workflow=phrase):
                self.assertIn(phrase, budget)
        self.assertNotIn('压后仍超线', work)
        context = flat('docs/CONTEXT.md')
        for phrase in ('压缩是兜底手段，只用在思考阶段兜底', '压后仍达线即换新', '无压缩能力时到线后保存再换新（换新等效恢复）',
                       '既无压缩能力又换新不了', '不把压缩扩到第二用途（第二用途已由事项 242 裁定废止）', '| 压缩回执（仅压缩） |',
                       '| 压缩后读数（仅压缩） |', '| 约束复核（压缩或换新等效恢复） |', '| 停步（停步核对时） |'):
            with self.subTest(context=phrase):
                self.assertIn(phrase, context)
        for phrase in ('用在两处', '换新做不了', '压后仍超线'):
            with self.subTest(context_removed=phrase):
                self.assertNotIn(phrase, context)
        glossary = flat('GLOSSARY.md')
        for phrase in ('只在思考阶段兜底', '实测主读数已到线，接近不算', '按票换新时指子上下文', '不是台账回执', '没有第二用途（事项 242 裁定）'):
            with self.subTest(glossary=phrase):
                self.assertIn(phrase, glossary)
        self.assertNotIn('由新的子上下文接续', glossary)
        adr = flat(ADR)
        for phrase in ('上下文与资源预算一段为唯一权威', '本文只记录决定与理由', '以下是决定的摘要，执行细则以上述唯一权威为准',
                       '由本文废止（事项 242 裁定）', '评论 e4004/e4006', 'issue #8 的第一项选择', 'issue #8 的第二项选择',
                       '既无压缩能力又换新不了', '与台账里的「回执」'):
            with self.subTest(adr=phrase):
                self.assertIn(phrase, adr)
        adr1 = flat(ADR1)
        for phrase in ('- 压缩只在思考阶段、没有新 agent 可用时兜底。', '后半句由 ADR-0004 废止（事项 242 裁定，2026-12-19）',
                       '执行细则的唯一权威由 [ADR-0004](0004-main-session-owns-compaction-rotate-as-recovery.md)'
                       '（2026-12-19）对齐', '本文的决定本身不变', '事项 242 裁定'):
            with self.subTest(adr1=phrase):
                self.assertIn(phrase, adr1)
        # The ruling is final: no provisional wording is left in either ADR or the acceptance.
        for phrase in ('最终裁定为准', '若裁定为另一口径', '暂按'):
            with self.subTest(provisional=phrase):
                self.assertNotIn(phrase, adr + adr1)
        self.assertIn('③另记偏离，不把压缩扩到第二用途（事项 242 裁定废止）。', flat('docs/ACCEPTANCE.md'))
        # ADR-0004 names one authority; no other document puts a second one next to it.
        for relative in ('GLOSSARY.md', 'docs/CONTEXT.md', 'docs/EXECUTION.md', 'docs/ZCODE.md', ADR):
            with self.subTest(path=relative):
                self.assertNotIn('规则的权威文本在', flat(relative))

    def category(self, name):
        return '部分通过' if name in PARTIAL else '待验'

    def verdict_line(self, name, body):
        """The 判定 line of one scenario; a missing one fails with the scenario's name and its labels."""
        found = re.search(r'^- 判定：(.*)$', body, re.M)
        if found is None:
            labels = re.findall(r'^- ([^：]+)：', body, re.M)
            self.fail('场景「%s」缺「- 判定：」行；已有的标签：%s' % (name, labels or '无'))
        return found.group(1).strip()

    def test_acceptance_lists_nine_scenarios_with_one_verdict_category_each(self):
        text = (ROOT / 'docs/ACCEPTANCE.md').read_text(encoding='utf-8')
        headings = re.findall(r'^### (.*)$', text, re.M)
        self.assertEqual(headings, list(SCENARIOS))
        self.assertEqual({name for name in SCENARIOS if self.category(name) == '待验'}, set(UNMEASURED))
        bodies = re.split(r'^### .*$', text, flags=re.M)[1:]
        for name, body in zip(headings, bodies):
            with self.subTest(scenario=name):
                for label in ('输入：', '预期：', '实际：', '证据：', '判定：'):
                    self.assertIn(label, body)
                verdict = self.verdict_line(name, body)
                found = re.match(r'(实测通过|部分通过|待验)[。：]', verdict)
                self.assertIsNotNone(found, '判定要以类别加句号开头：' + verdict)
                category = found.group(1)
                self.assertEqual(category, self.category(name))
                if category == '待验':
                    self.assertNotIn('通过', verdict)
                elif category == '部分通过':
                    self.assertIn('实测通过', verdict)
                    self.assertIn('待验', verdict)
                else:
                    self.assertIn('实测通过', verdict)
                    self.assertNotIn('待验', verdict)

    def assert_link_resolves(self, path, target):
        file_part, _, anchor = target.partition('#')
        resolved = (path.parent / file_part).resolve() if file_part else path
        self.assertTrue(resolved.exists(), target)
        if anchor and resolved.is_file() and resolved.suffix == '.md':
            headings = re.findall(r'^#{1,6}\s+(.*)$', resolved.read_text(encoding='utf-8'), re.M)
            self.assertIn(anchor, {heading_slug(item) for item in headings}, target)

    def test_key_links_and_anchors_stay(self):
        for relative, link in KEY_LINKS:
            with self.subTest(document=relative, link=link):
                self.assertIn(link, flat(relative))
                self.assert_link_resolves(ROOT / relative, re.search(r'\]\(([^)]+)\)', link).group(1))

    def test_links_in_adr_acceptance_and_entry_documents_resolve(self):
        pattern = re.compile(r'\[[^\]]+\]\(([^)]+)\)')
        documents = (sorted((ROOT / 'docs/adr').glob('*.md')) + [ROOT / 'docs/ACCEPTANCE.md', ROOT / 'AGENTS.md']
                     + [ROOT / relative for relative in ENTRY_DOCUMENTS])
        for path in documents:
            for target in pattern.findall(path.read_text(encoding='utf-8')):
                if target.startswith(('http://', 'https://', 'mailto:')):
                    continue
                with self.subTest(path=str(path.relative_to(ROOT)), target=target):
                    self.assert_link_resolves(path, target)

    def test_zcode_checklist_pins_the_four_checks_and_the_six_process_levels(self):
        zcode = flat('docs/ZCODE.md')
        for phrase in ('采信前核对四件事，缺一不可', '①退出码 0', '②输出的 `kind` 是 `main`',
                       '③输出的 `session` 等于任务记录或派单登记的预期主会话 ID',
                       '只和命令行里传入的 `--session` 比对不够', '④`completed_at` 晚于要核对的那一步', '向上最多查6层'):
            with self.subTest(zcode=phrase):
                self.assertIn(phrase, zcode)
        for relative in ('docs/ZCODE.md', 'docs/ACCEPTANCE.md'):
            with self.subTest(path=relative):
                self.assertIn('第 6 层识别、第 7 层退出码 2', flat(relative))
                self.assertNotIn('七层', flat(relative))
        self.assertIn('LEVELS = 6', (ROOT / 'scripts/zcode_reading.py').read_text(encoding='utf-8'))
        execution = flat('docs/EXECUTION.md')
        for phrase in ('| source | completed_at | basis | last_request.tokens |', 'main_turn 的 inputTokens，含缓存输入',
                       '| 无（记录文件不在） | unavailable | unavailable，`reason` 写读不到的原因 | unavailable |',
                       '[验收样例](ACCEPTANCE.md#缺数或串会话)'):
            with self.subTest(execution=phrase):
                self.assertIn(phrase, execution)

    def test_checklist_rejects_readings_that_cannot_prove_the_main_reading(self):
        # (case, session passed to the command, its records, the checks that must reject the reading)
        cases = (
            ('主会话，读数晚于核对步骤', MAIN, [(MAIN, 'main_turn', 141200, '2026-12-19T10:38:00.000Z')], ()),
            ('错 ID：传入的是另一个主会话', OTHER, [(OTHER, 'main_turn', 60000, '2026-12-19T10:38:00.000Z')],
             ('session 是 ' + OTHER,)),
            ('子上下文', CHILD, [(CHILD, 'subagent', 8765, '2026-12-19T10:38:00.000Z')], ('kind 是 child',)),
            ('读数早于要核对的步骤', MAIN, [(MAIN, 'main_turn', 141200, '2026-12-19T10:01:00.000Z')],
             ('completed_at 不晚于',)),
            ('读不到', MAIN, [], ('退出码 1',)),
        )
        for name, passed, records, rejected in cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / 'cli' / 'rollout' / ('model-io-' + passed + '.jsonl')
                path.parent.mkdir(parents=True)
                path.write_text(''.join(json.dumps(model_io(*record)) + '\n' for record in records))
                result = subprocess.run([sys.executable, str(READING), '--root', temp, '--session', passed, '--json'],
                                        capture_output=True, text=True, cwd=temp)
                problems = checklist_problems(result, MAIN, STEP)
            self.assertEqual(not problems, not rejected, problems)
            for phrase in rejected:
                self.assertIn(phrase, ' '.join(problems))
            if not rejected:
                self.assertEqual(json.loads(result.stdout)['last_request']['tokens'], 141200)
            if rejected and rejected[0].startswith('session'):
                # Comparing with the argument would pass here: the command echoes the id it was given.
                self.assertEqual(json.loads(result.stdout)['session'], passed)


if __name__ == '__main__':
    unittest.main()
