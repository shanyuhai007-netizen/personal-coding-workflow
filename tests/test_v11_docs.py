"""Document-contract tests for the decision v1.1 workflow alignment (doc-only clauses)."""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / 'WORKFLOW.md').read_text(encoding='utf-8')
CONTEXT = (ROOT / 'docs/CONTEXT.md').read_text(encoding='utf-8')
ADAPTERS = (ROOT / 'ADAPTERS.md').read_text(encoding='utf-8')
ZCODE = (ROOT / 'docs/ZCODE.md').read_text(encoding='utf-8')
EXECUTION = (ROOT / 'docs/EXECUTION.md').read_text(encoding='utf-8')
GLOSSARY_PATH = ROOT / 'GLOSSARY.md'
GLOSSARY = GLOSSARY_PATH.read_text(encoding='utf-8') if GLOSSARY_PATH.is_file() else ''


def flat(text):
    return re.sub(r'\s+', ' ', text)


def heading_slug(heading):
    text = heading.strip().lower()
    text = re.sub(r'[^\w\s-]', '', text, flags=re.UNICODE)
    return re.sub(r'\s+', '-', text)


class V11DocContractTests(unittest.TestCase):
    def test_dispatch_template_has_six_lines_and_v11_fields(self):
        start = WORKFLOW.index('### 派工模板')
        end = WORKFLOW.index('## 5.', start)
        lines = [line for line in WORKFLOW[start:end].splitlines() if line.startswith('> ')]
        self.assertEqual(len(lines), 6, lines)
        expected = (
            ('/skill personal-coding',),
            ('父需求', '票号', '角色', '实验组', '工作区', '基线', '项目入口相对路径',
             '适用目录', '项目文档与契约版本或摘要'),
            ('用户能观察到的行为', '非目标', '权限边界'),
            ('A1 正常结果', 'A2 一个失败反例', 'A3 受影响回归', '验证入口'),
            ('风险路径', '必须遵守的契约', '上轮证据指针', '未决发现 ID'),
            ('回传最终提交', '条件对照', '原始证据', '未验项', '下一步', '开 PR 者负责跟进至可合并'),
        )
        for line, terms in zip(lines, expected):
            for term in terms:
                with self.subTest(line=line, term=term):
                    self.assertIn(term, line)

    def test_project_entry_check_blocks_normal_tickets_without_evidence(self):
        section = flat(WORKFLOW[WORKFLOW.index('**项目文档入口与派发前检查**'):
                                WORKFLOW.index('**每轮技能自检**')])
        for phrase in ('项目入口', '适用目录', '适用目录与作用域', '待复核', '缺失', '过期', '不可核实',
                       '禁止派普通编码票', '只读探查', '受限文档修复票', '已批准的安全检查',
                       '不自动执行文档中的任意命令', '无影响', '独立复核', '绑定最终树',
                       '标 BLOCKED', '在途票按原版本完成', '首次 v2 新票前补齐'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, section)
        self.assertIn('派发前、评审前、最终 head 变更后检查', section)

    def test_skill_self_check_has_four_items_and_reuse_rules(self):
        section = flat(WORKFLOW[WORKFLOW.index('**每轮技能自检**'):WORKFLOW.index('**日志与重试**')])
        for phrase in ('注入', '首次真实调用或允许的原文读取', '有效沿用', '产物核验',
                       '路径/摘要', '角色', '项目文档版本', '同一会话上次成功加载记录',
                       '关键约束仍可恢复', '重新加载受影响内容', '降级或阻断',
                       '沿用不能伪装成新调用', '不要求重复调用率 100%'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, section)

    def test_continuation_fix_round_and_dual_axis_recheck_rules(self):
        work = flat(WORKFLOW)
        for phrase in ('续派同一父票只补差异', '派发键由父需求、票、角色、评审/修复轮、输入摘要组成',
                       '按根因与验收条件合并重复发现', '保留两轴原始发现 ID 与出处',
                       '一轮只发一个修复包', '触发输入、预期、实际、严重度（等级）、复验条件',
                       '两轴复核新提交', '新 head', '标 BLOCKED', '不以拆票重置',
                       '原版失败、修后通过的同一用例证明修错'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, work)

    def test_blind_review_isolation_and_subagent_gate(self):
        work = flat(WORKFLOW)
        adapters = flat(ADAPTERS)
        for phrase in ('两个独立新会话串行、隔离', '双方对共同的必改清单也必须独立判断',
                       '互不可见对方结论、任务评论或前一份报告', '输出位置隔离',
                       '双方交卷后才公开', '串行也须隔离', '权限、隔离、身份与费用可追溯',
                       '未验证隔离不得许可子会话', '不同会话只证明上下文隔离',
                       'reviewer_id', '实际 session', '执行身份', '输入摘要', '报告提交时间',
                       '不同署名同一会话', '任一轴缺席', '盲审提前泄露判无效',
                       '保留成本后重做受影响轮', '单会话双轴不得作为合格样本'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, work)
        self.assertIn('[WORKFLOW §5](WORKFLOW.md#5-验证评审与修复)', ADAPTERS)
        self.assertIn('本节不重复', adapters)
        self.assertNotIn('双方交卷后才公开', adapters)
        self.assertIn('[WORKFLOW §5](../WORKFLOW.md#5-验证评审与修复)', ZCODE)
        self.assertNotIn('未验证隔离不得许可子会话', flat(ZCODE))
        banned = ('支持子 Agent' + ' 时两轴分开使用新上下文', '支持子 Agent ' + '与 worktree 时',
                  '宿主' + '支持子 Agent', '顶层会话可派子 agent' + ' 时独立阶段按通用规则用新上下文执行')
        for path in sorted(ROOT.rglob('*.md')):
            if '.git' in path.parts or '__pycache__' in path.parts:
                continue
            text = path.read_text(encoding='utf-8')
            for phrase in banned:
                with self.subTest(path=str(path.relative_to(ROOT)), banned=phrase):
                    self.assertNotIn(phrase, text)

    def test_budget_replaces_fixed_request_and_single_input_alerts(self):
        work = flat(WORKFLOW)
        for phrase in ('每回合起止、实现转验证、提交评审、接收返修时读取最近一次有效主请求输入',
                       '最近 5 次中位数对比前 5 次', '≥50%', '≥32k', '在下一边界提醒一次',
                       '相同阶段不重复报警', '达 150k 后在最近安全边界保存票、当前树、验收状态与证据指针',
                       '实施未完则拆剩余行为并换新', '定向压缩，压后仍达线即换新',
                       '已有完整交付只做收口，不再开空票', '无遥测标 unknown，按阶段人工核对',
                       '不能声称硬截断或实时强制'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, work)
        self.assertIn('[WORKFLOW §4](../WORKFLOW.md#派工模板)', CONTEXT)
        self.assertIn('本节不重复', flat(CONTEXT))
        self.assertNotIn('最近 5 次中位数对比前 5 次', flat(CONTEXT))
        self.assertNotIn('按阶段人工核对', flat(CONTEXT))
        old_terms = ('100' + ' 请求', '120' + 'k', '单次输入' + ' 120')
        for path in sorted(ROOT.rglob('*.md')):
            if '.git' in path.parts or '__pycache__' in path.parts:
                continue
            text = path.read_text(encoding='utf-8')
            with self.subTest(path=str(path.relative_to(ROOT))):
                for term in old_terms:
                    self.assertNotIn(term, text)

    def test_rule_source_matches_max_three_review_rounds(self):
        rules = json.loads((ROOT / 'scripts/workflow_rules.json').read_text())
        self.assertEqual(rules['max_review_rounds'], 3)
        self.assertIn('沿用现有每轴最多三轮', flat(WORKFLOW))

    def test_rules_have_single_authoritative_location(self):
        self.assertIn('以仓库根目录 `GLOSSARY.md` 为唯一权威', flat(WORKFLOW))
        self.assertNotIn('父需求是有独立用户验收的交付目标', flat(WORKFLOW))
        if GLOSSARY_PATH.is_file():
            self.assertIn('有独立用户验收的交付目标', flat(GLOSSARY))
        self.assertIn('术语定义以仓库根目录 [GLOSSARY.md](../GLOSSARY.md) 为唯一权威', flat(CONTEXT))
        self.assertIn('到线处理规则以 [WORKFLOW §4](../WORKFLOW.md#派工模板) 为唯一权威', flat(CONTEXT))
        if GLOSSARY_PATH.is_file():
            self.assertIn('到线处理规则以 [WORKFLOW §4](WORKFLOW.md#派工模板) 的上下文与资源预算为唯一权威',
                          flat(GLOSSARY))
            self.assertNotIn('到线在最近安全边界封存票', flat(GLOSSARY))

    def test_internal_links_and_referenced_scripts_resolve(self):
        # README, TOOLS and COST joined with the 0.8.0 entry links to the cost tools; the scripts the
        # documents name must exist, whichever document names them.
        documents = [path for path in (ROOT / 'WORKFLOW.md', ROOT / 'ADAPTERS.md', GLOSSARY_PATH,
                                       ROOT / 'docs/CONTEXT.md', ROOT / 'docs/EXECUTION.md',
                                       ROOT / 'docs/ZCODE.md', ROOT / 'README.md', ROOT / 'docs/TOOLS.md',
                                       ROOT / 'docs/COST.md') if path.is_file()]
        link_pattern = re.compile(r'\[[^\]]+\]\(([^)]+)\)')
        command_pattern = re.compile(r'scripts/[A-Za-z0-9_./-]+\.(?:py|json)')
        for path in documents:
            text = path.read_text(encoding='utf-8')
            for target in link_pattern.findall(text):
                if target.startswith(('http://', 'https://', 'mailto:')):
                    continue
                file_part, _, anchor = target.partition('#')
                resolved = (path.parent / file_part).resolve() if file_part else path
                with self.subTest(path=str(path.relative_to(ROOT)), target=target):
                    self.assertTrue(resolved.exists(), target)
                    if anchor and resolved.is_file() and resolved.suffix == '.md':
                        headings = re.findall(r'^#{1,6}\s+(.*)$', resolved.read_text(encoding='utf-8'), re.M)
                        self.assertIn(anchor, {heading_slug(item) for item in headings}, target)
            for script in command_pattern.findall(text):
                with self.subTest(path=str(path.relative_to(ROOT)), script=script):
                    self.assertTrue((ROOT / script).exists(), script)


if __name__ == '__main__':
    unittest.main()
