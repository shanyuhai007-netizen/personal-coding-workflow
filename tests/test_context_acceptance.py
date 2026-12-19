"""Document-contract tests for the compaction-executor decision (ADR-0004, issue #8): doc-only clauses."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADR = 'docs/adr/0004-main-session-owns-compaction-rotate-as-recovery.md'
SCENARIOS = ('检查与记录', '接近与到线', '趋势提醒', '思考压缩', '无压缩能力', '拆票及实施', '缺数或串会话',
             '探查回传', 'Home v2 回归')
UNMEASURED = ('接近与到线', '思考压缩', '无压缩能力', '拆票及实施', 'Home v2 回归')
BULLETS = ('检查点', '接近与到线', '趋势提醒', '思考阶段压缩', '无压缩能力', '拆票及实施', '缺数或串会话')


def flat(relative):
    return re.sub(r'\s+', ' ', (ROOT / relative).read_text(encoding='utf-8'))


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

    def test_acceptance_lists_nine_scenarios_and_marks_unmeasured_ones(self):
        text = (ROOT / 'docs/ACCEPTANCE.md').read_text(encoding='utf-8')
        headings = re.findall(r'^### (.*)$', text, re.M)
        self.assertEqual(headings, list(SCENARIOS))
        bodies = re.split(r'^### .*$', text, flags=re.M)[1:]
        for name, body in zip(headings, bodies):
            verdict = body[body.index('判定：'):]
            with self.subTest(scenario=name):
                for label in ('输入：', '预期：', '实际：', '证据：', '判定：'):
                    self.assertIn(label, body)
                self.assertIn('待验' if name in UNMEASURED else '通过', verdict)

    def test_links_in_adr_acceptance_and_entry_documents_resolve(self):
        pattern = re.compile(r'\[[^\]]+\]\(([^)]+)\)')
        documents = sorted((ROOT / 'docs/adr').glob('*.md')) + [ROOT / 'docs/ACCEPTANCE.md', ROOT / 'AGENTS.md']
        for path in documents:
            for target in pattern.findall(path.read_text(encoding='utf-8')):
                if target.startswith(('http://', 'https://', 'mailto:')):
                    continue
                file_part = target.partition('#')[0]
                with self.subTest(path=str(path.relative_to(ROOT)), target=target):
                    self.assertTrue((path.parent / file_part).resolve().exists(), target)


if __name__ == '__main__':
    unittest.main()
