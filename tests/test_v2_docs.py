"""Documentation contracts for the v2 merge-gate review fixes."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXECUTION = (ROOT / 'docs/EXECUTION.md').read_text(encoding='utf-8')
SPEC_PATH = ROOT / 'docs/SPEC.md'
SPEC = SPEC_PATH.read_text(encoding='utf-8') if SPEC_PATH.is_file() else ''
TOOLS = (ROOT / 'docs/TOOLS.md').read_text(encoding='utf-8')


def flat(text):
    return re.sub(r'\s+', ' ', text)


class V2DocContractTests(unittest.TestCase):
    def test_execution_lists_persisted_v2_fields_and_unified_severity(self):
        section = flat(EXECUTION[EXECUTION.index('## v2 合并安全闸门'):])
        for term in ('findings', 'round_keys', 'closeout_history', 'version', 'base', 'parent',
                     'P0', 'P1', 'P2', 'P3', 'blocking', 'suggestion', 'conditional',
                     'non_blocking_confirmation', '不接受顶层 `evidence` 或其他字段回退',
                     'security_risk', 'violating_acceptance', '未知 category', 'reviewer_id'):
            with self.subTest(term=term):
                self.assertIn(term, section)
        review_section = flat(EXECUTION[EXECUTION.index('每个评审轮三种结果'):EXECUTION.index('## v2 合并安全闸门')])
        self.assertIn('v1 记录取 `blocking`', review_section)
        self.assertIn('v2 记录取 `P0`', review_section)

    def test_execution_documents_finding_dispatch_pipeline_and_mapping_rules(self):
        section = flat(EXECUTION[EXECUTION.index('## v2 合并安全闸门'):])
        for term in ('first_seen.head', '严格后代', 'closure_history', '提出者', 'reopened_by',
                     '主机锁', '未知或混合角色拒绝', 'ended_at', 'run --version 2',
                     '默认 `run`（v1）保持原行为', 'ci_sha', 'ci_parent', '保留已有',
                     '评审记录与 verdict', 'dispatches', 'retrospectives', '--local-only',
                     'local_only', '非父 base', '持久化完成', '嵌套 shell', '点源'):
            with self.subTest(term=term):
                self.assertIn(term, section)

    def test_spec_item_ten_matches_the_implemented_merge_gate_scope(self):
        if not SPEC:
            self.skipTest('docs/SPEC.md is a source-repository document')
        item = flat(SPEC[SPEC.index('10. Opt-in v2 records'):])
        for term in ('P0', 'first-seen head', 'closure_history', 'round_keys', 'attempts',
                     'pipefail-guarded v2 checks', 'long options with arguments', 'nested shell/eval/dot-sourced',
                     'cross-record per-host', 'ci_sha', 'ci_parent', 'non-null review verdicts',
                     'documented category/flag schema', 'reviewer_id normalization',
                     'local-only', 'dispatch and retrospective', 'artifact hashes',
                     'v1 records and workflow behavior remain unchanged'):
            with self.subTest(term=term):
                self.assertIn(term, item)

    def test_tools_documents_v2_run_and_closeout_records(self):
        for term in ('run --version 2', '保持 v1 行为', '首次报告 head 之后且改变树',
                     '跨记录主机锁', '未知角色', '--local-only', '持久化完成', '嵌套 shell/eval/点源'):
            with self.subTest(term=term):
                self.assertIn(term, flat(TOOLS))


if __name__ == '__main__':
    unittest.main()
