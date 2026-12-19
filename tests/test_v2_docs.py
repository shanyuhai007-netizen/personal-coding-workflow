"""Documentation contracts for the v2 merge-gate review fixes (Plan A trusted-executables steps)."""
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXECUTION = (ROOT / 'docs/EXECUTION.md').read_text(encoding='utf-8')
SPEC_PATH = ROOT / 'docs/SPEC.md'
SPEC = SPEC_PATH.read_text(encoding='utf-8') if SPEC_PATH.is_file() else ''
TOOLS = (ROOT / 'docs/TOOLS.md').read_text(encoding='utf-8')
WORKFLOW = (ROOT / 'WORKFLOW.md').read_text(encoding='utf-8')
COMPATIBILITY = (ROOT / 'docs/COMPATIBILITY.md').read_text(encoding='utf-8')
README = (ROOT / 'README.md').read_text(encoding='utf-8')
VERSION = (ROOT / 'VERSION').read_text(encoding='utf-8').strip()
GLOSSARY = (ROOT / 'GLOSSARY.md').read_text(encoding='utf-8') if (ROOT / 'GLOSSARY.md').is_file() else ''
ACCEPTANCE_SENTENCE = ('v2 不对证据命令做 shell 解释、不组合管道；每步成败由直接 exec 退出码确定，'
                       '不存在吞错路径；子程序内部管道属该程序责任，不在本闸门范围。')
# The frozen sentence holds for the step entries only; the #12 stage plan is a contract of its own.
SCOPE_SENTENCE = ('该验收句限定于步骤入口（直接 argv、`--steps`、`--template`）；#12 首期 `--stages` '
                  '阶段计划是另一契约：runner 自己用直连管道连接单层管道的相邻段，不经 shell，见')
STAGE_ANCHOR = '受限阶段管道v2---stages12-首期'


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

    def test_execution_documents_finding_dispatch_command_and_mapping_rules(self):
        section = flat(EXECUTION[EXECUTION.index('## v2 合并安全闸门'):])
        for term in ('first_seen.head', '严格后代', 'closure_history', '提出者', 'reopened_by',
                     '主机锁', '未知或混合角色拒绝', 'ended_at', 'run --version 2',
                     '默认 `run`（v1）保持原行为', 'ci_sha', 'ci_parent', '保留已有',
                     '评审记录与 verdict', 'dispatches', 'retrospectives', '--local-only',
                     'local_only', '非父 base', '持久化完成', 'trusted_executables',
                     'trusted_executables.json', '绝对路径', '精确匹配', 'fail-closed',
                     '直接 exec', 'argv', '--steps', '--template', 'stdout', 'stderr',
                     'returncode', '子程序', '改写', '区间登记表', '空白/填充',
                     '事项 70 e1222', '事项 70 e1154', 'repo_root', 'trusted_config',
                     '符号链接', '未跟踪', '忽略', 'HEAD blob', '子目录',
                     '旧 v2 记录', '迁移为 argv', '迁移/配置指引'):
            with self.subTest(term=term):
                self.assertIn(term, section)

    def test_spec_item_ten_matches_the_implemented_merge_gate_scope(self):
        if not SPEC:
            self.skipTest('docs/SPEC.md is a source-repository document')
        item = flat(SPEC[SPEC.index('10. Opt-in v2 records'):])
        for term in ('P0', 'first-seen head', 'closure_history', 'round_keys', 'attempts',
                     'trusted_executables', 'trusted_executables.json', 'argv string arrays',
                     'absolute path', 'exactly match', 'fail closed', 'execv/execve', 'no shell',
                     'stdout/stderr', 'returncode', 'subprogram-internal', 'issue #12',
                     'malformed result step schema', 'cross-record per-host', 'ci_sha',
                     'ci_parent', 'non-null review verdicts', 'documented category/flag schema',
                     'reviewer_id normalization', 'local-only', 'dispatch and retrospective',
                     'artifact hashes', 'v1 records and workflow behavior remain unchanged',
                     'persistent per-host interval registry', 'finding IDs rejecting whitespace',
                     '事项 70 e1222', '事项 70 e1154', '山屿海转达', 'repository top-level root',
                     'committed regular file', 'symbolic links', 'untracked', '.gitignore',
                     '.git/info/exclude', 'differs from the committed HEAD blob', 'repo_root',
                     'trusted_config', 'sha256', 'migrated to argv steps',
                     'unmigratable or unsupported forms'):
            with self.subTest(term=term):
                self.assertIn(term, item)

    def test_tools_documents_v2_run_and_closeout_records(self):
        for term in ('run --version 2', '保持 v1 行为', '首次报告 head 之后且改变树',
                     '跨记录主机锁', '未知角色', '--local-only', '持久化完成',
                     'trusted_executables', 'trusted_executables.json', '--steps',
                     '--template', '直接 exec', 'stdout', 'stderr', 'returncode', '子程序',
                     'repo_root', 'trusted_config', '符号链接', '未跟踪', '忽略', 'NUL',
                     '旧 v2 记录', '迁移为 argv'):
            with self.subTest(term=term):
                self.assertIn(term, flat(TOOLS))

    def test_execution_documents_dispatch_time_rules_p2_exclusion_latest_finding_and_docs_digest(self):
        section = flat(EXECUTION[EXECUTION.index('## v2 合并安全闸门'):])
        for term in ('未来 ended_at', '重叠', '--dispatch-id` 与 `--ended-at', '累积', '提出者',
                     '重开者', '最新分类', 'project documentation', '项目文档摘要'):
            with self.subTest(term=term):
                self.assertIn(term, section)
        for term in ('未来 ended_at', '重叠', '累积', '项目文档摘要'):
            with self.subTest(tools=term):
                self.assertIn(term, flat(TOOLS))

    def test_help_documents_persisted_v2_fields(self):
        for command in ('stage-complete', 'finish', 'dispatch'):
            with self.subTest(command=command):
                result = subprocess.run([sys.executable, str(ROOT / 'scripts/evidence.py'), command, '--help'],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                for term in ('round_keys', 'findings', 'first_seen', 'closure_history', 'P0', 'P2'):
                    with self.subTest(command=command, term=term):
                        self.assertIn(term, result.stdout)
        self.assertIn('--help', EXECUTION)
        run_help = subprocess.run([sys.executable, str(ROOT / 'scripts/evidence.py'), 'run', '--help'],
                                  capture_output=True, text=True)
        self.assertEqual(run_help.returncode, 0, run_help.stderr)
        for term in ('--version', '--steps', '--template', 'trusted_executables', 'argv'):
            with self.subTest(run_help=term):
                self.assertIn(term, run_help.stdout)

    def test_five_frozen_docs_attribute_owner_ruling_and_followup_issue(self):
        for relative in ('docs/SPEC.md', 'docs/EXECUTION.md', 'docs/TOOLS.md',
                         'WORKFLOW.md', 'docs/COMPATIBILITY.md'):
            path = ROOT / relative
            with self.subTest(path=relative):
                if not path.is_file():
                    self.skipTest('docs/SPEC.md is a source-repository document')
                text = flat(path.read_text(encoding='utf-8'))
                for term in ('事项 70 e1222', '事项 70 e1154', '山屿海转达', 'owner',
                             'shanyuhai007-netizen/personal-coding-workflow', 'issue #12',
                             '完整 shell 支持', '不在本 PR', ACCEPTANCE_SENTENCE):
                    self.assertIn(term, text)
                # Every frozen copy scopes the sentence to the step entries and links the stage contract.
                self.assertIn(ACCEPTANCE_SENTENCE + SCOPE_SENTENCE, text)
                self.assertIn('#' + STAGE_ANCHOR + ')', text)

    def test_restricted_stage_contract_is_documented_where_it_is_authoritative(self):
        for term in ('--stages', '--retain-bytes', '--timeout', 'stage-stdin-script', 'stage-script-path',
                     'stage-interpreter-option', '/proc/thread-self', '符号链接链', '已知名单而非完备证明',
                     '本地可编辑的声明', '不传计划文件', 'Windows 不支持', 'POSIX 进程组', '只能靠计划文件检出'):
            with self.subTest(tools=term):
                self.assertIn(term, flat(TOOLS))
        self.assertIn('### 受限阶段管道（v2 `--stages`，#12 首期）', TOOLS)
        for relative, document in (('docs/SPEC.md', SPEC), ('docs/EXECUTION.md', EXECUTION),
                                   ('docs/COMPATIBILITY.md', COMPATIBILITY), ('WORKFLOW.md', WORKFLOW)):
            if not document:
                self.skipTest('docs/SPEC.md is a source-repository document')
            with self.subTest(path=relative):
                self.assertIn('#' + STAGE_ANCHOR + ')', document)
        for term in ('--stages', 'Windows 不支持', '不传计划文件'):
            with self.subTest(compatibility=term):
                self.assertIn(term, COMPATIBILITY)
        for term in ('--stages', '受限阶段管道', 'test_v2_stages.py', 'Windows 不支持'):
            with self.subTest(readme=term):
                self.assertIn(term, README)

    def test_readme_test_count_matches_the_discovered_suite(self):
        # The README states what `python3 -m unittest discover -s tests` runs on the current tree.
        match = re.search(r'当前为 (\d+) 项', README)
        self.assertIsNotNone(match)
        discovered = unittest.defaultTestLoader.discover(str(ROOT / 'tests')).countTestCases()
        self.assertEqual(int(match.group(1)), discovered)

    def test_old_v2_migration_and_readme_current_head_contract(self):
        if SPEC:
            item = flat(SPEC[SPEC.index('10. Opt-in v2 records'):])
            for term in ('Existing v2 records created under earlier step contracts must be migrated',
                         'committed repository-root `trusted_executables.json`',
                         'unmigratable or unsupported forms are rejected with migration/config guidance',
                         'v1 records and workflow behavior remain unchanged'):
                with self.subTest(spec=term):
                    self.assertIn(term, item)
        work = flat(WORKFLOW)
        for term in ('旧 v2 记录', '迁移为 argv 步骤', '仓库根 committed', '不可迁移或不支持的写法拒绝',
                     '迁移/配置指引', '规范化绝对路径', 'repo_root', 'trusted_config',
                     '符号链接', '未跟踪', '忽略', 'HEAD blob', '子程序', 'issue #12'):
            with self.subTest(workflow=term):
                self.assertIn(term, work)
        readme = flat(README)
        for term in ('0.7.2', '0.6.3', 'Plan A', 'trusted_executables.json', 'argv',
                     'committed regular file', '符号链接', '未跟踪', '忽略', 'HEAD blob',
                     'repo_root', 'trusted_config', 'sha256', '迁移', 'issue #12',
                     'test_v2_trusted_steps.py', 'GitHub Actions', '8 项', '224 项', VERSION,
                     '39 个受管文件', 'cost_rollup.py', 'cost_archive.py'):
            with self.subTest(readme=term):
                self.assertIn(term, readme)
        changelog = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
        self.assertIn('## ' + VERSION, changelog)
        self.assertIn('224 项测试通过', changelog)

    def test_readme_test_count_matches_the_suite(self):
        # The suite has no generated tests, so its size is the number of test functions under tests/.
        count = sum(len(re.findall(r'^\s+def test_\w+', path.read_text(encoding='utf-8'), re.M))
                    for path in sorted((ROOT / 'tests').glob('test_*.py')))
        self.assertRegex(flat(README), r'当前为 %d 项' % count)

    def test_no_generic_product_docs_or_errors_hardcode_a_specific_host(self):
        for path in (ROOT / 'WORKFLOW.md', ROOT / 'docs/EXECUTION.md', ROOT / 'docs/TOOLS.md',
                     ROOT / 'scripts/workflow.py'):
            text = path.read_text(encoding='utf-8')
            with self.subTest(path=str(path.relative_to(ROOT))):
                self.assertNotIn('tencent-vm', text)
                self.assertNotIn('8GB', text)
        self.assertIn('**会话**', GLOSSARY)
        for term in ('父需求', '票', '派发', '会话', '修复轮'):
            with self.subTest(glossary=term):
                self.assertIn('**' + term + '**', GLOSSARY)


if __name__ == '__main__':
    unittest.main()
