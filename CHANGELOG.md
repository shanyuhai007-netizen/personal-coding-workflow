# 版本记录

## 0.8.2 — 2026-12-20

本条补记 `0.8.1` 发布说明（PR #26，发布提交 `3383dc4`，合并 `9ea205c1`）之后合入 main 的变更（PR #25、PR #27、PR #28），只记已合并的代码与文档事实。`0.8.1` 已收集的证据以 `3383dc4` 为冻结基线；`0.8.2` 的安装与验收结果尚未产生，待安装完成后另行补记。

- 受限阶段管道（PR #25；pcfw #12 首期受限 A）：v2 `run` 新增 `--stages <file>` 结构化阶段/管道，阶段为直接 argv 或单层管道 `{"pipe": [[argv], ...]}`，runner 不经 shell 包装直接并发 exec 各段，按声明顺序收齐逐段退出状态，汇总码取首个非零（信号终止记 128+signum）；任一段非零或被信号终止即该阶段失败，依赖它的后续阶段记 `skipped` 不执行。fail-closed 预检在创建输出目录、启动任何段之前校验完整计划（白名单可执行程序与参数模式；fd 脚本路径与 shebang 解释器在链接链每一级按 casefold 归一后判定），中段 `/bin/bash` 整条拒绝且首段无副作用。捕获流持续排空并留存首尾（默认每流 65536 字节，`--retain-bytes` 可调），记录字节数、截断标记与 raw sha256，`verify_check` 对截断流一律不通过；收尾按 SIGTERM→最多 2 秒→SIGKILL 终止受管进程组，启动失败 127、超时 124，清理失败原因保留在 `abort.reason`。`result.json` 记 `plan{sha256, stage_count, status, failed_stages, exit_code}` 与 `stages[...]`，`verify_check(..., stages_file=)` 重算整份计划，只拒绝与记录不一致的改写；`V2_RESULT_FIELDS` 扩展，旧 v2 结果兼容读取，默认行为（直接 argv / `--steps` / `--template`）与记录格式未改。`docs/SPEC.md`、`docs/EXECUTION.md`、`docs/TOOLS.md`、`docs/COMPATIBILITY.md`、`WORKFLOW.md`、`README.md` 同步，`tests/test_v2_stages.py` 新增 35 项，`tests/test_v2_docs.py` 新增 2 项（受限阶段文档契约、README 测试计数对照 unittest 实际发现数）；合并后测试由 371 项增至 408 项。
- 阶段等待、时限与取消的竞态修复（PR #27；pcfw #25；合并 `6ab5fee6`，提交 `c92b220`、`b63c09d`、`6005bf3`、`c1e7b16`）：等待循环改为每轮先读总时限与取消信号、再回收已退出段的状态然后判定，段在时限或取消之前已退出但尚未被回收时不再误记 `aborted`；`--timeout` 统一为整个阶段计划的总时限，到期后不再启动新段或新阶段；段间因时限或取消中止时，关闭父进程为未启动段保留的管道读端。`tests/test_v2_stages.py` 由 35 项增至 51 项。完整语义与边界记法见下方 `0.8.1` 条目内的「阶段计划的总时限」一条（该条由本 PR 写入，本条不重复展开）。
- 阶段计划总时限的评审 follow-up（PR #28；pcfw #25 两轴 R2 复评的 Low A/B/D 与 Note；合并 `27d47d4c`，提交 `cf3ba7e`）：只改文档、docstring/注释与测试，实现与已发布行为不变。取消落在非末阶段回收窗口、时限落在阶段级检查之后首段启动之前这两个窄窗口的记法写入 `docs/TOOLS.md` 与下方 `0.8.1` 条目内的 follow-up 一条，并各补一项确定性用例；新增取消段间、启动失败段间两项 fd 回归。`tests/test_v2_stages.py` 由 51 项增至 55 项。
- 打包与升级路径：VERSION 递增至 `0.8.2`。当前受管文件白名单仍为 39 个，测试 428 项（`tests/` 下测试函数数，与 README 一致；`0.8.1` 版本号递增的验证时点为 371 项）；`scripts/install.py` 与 `scripts/workflow_rules.json` 在上述各 PR 中未改。`0.8.2` 的全新安装、由旧版本升级与两机共享安装的实际结果尚未验证，待安装完成后补记。
- 验证记录（devbox，Python 3.14，2026-12-20）：定向运行 `tests.test_v2_docs`、`tests.test_v11_docs`、`tests.test_install`、`tests.test_cli_help`、`tests.test_pr1_tools` 共 83 项，全部通过，耗时约 34 秒（`0.8.1` 验证时点的 81 项加上 PR #25 在 `tests/test_v2_docs.py` 新增的 2 项）。VERSION 递增后的第一遍运行有 2 项失败（`test_install_ships_glossary_and_check_matches_marker`、`test_upgrade_from_072_26_file_layout_keeps_the_old_copy_as_backup`），原因是断言写死了 `INSTALLED 0.8.1`，而检出现在报 `INSTALLED 0.8.2`；本提交把 `tests/test_install.py` 里对当前检出断言的 3 处版本号（连同 2 行注释）同步为 `0.8.2` 后通过，未增减测试函数。全量 428 项未在本机重跑，由 CI 给出。`0.8.2` 的全新安装、由旧版本升级与两机共享安装的实际安装结果仍待安装后补记（见上一条）。

## 0.8.1 — 2026-12-19

本条补记 `0.8.0` 发布说明定稿之后合入 main 的变更（PR #20–#24、PR #27 及其评审 follow-up），只记已合并的代码与文档事实。`0.8.1` 的安装与验收结果尚未产生，待安装完成后另行补记。

- 工作流校验与登记（PR #20；pcfw #7 B）：`scripts/workflow.py` 把需要绑定原始条件与验收的阶段改为由评审轴推导的 `ACCEPTANCE_STAGES`（两轴评审与 close），不再在各处手写同一份列表；`stage-complete --cost` 要求 `basis` 为非空字符串、用量为有限非负数（NaN 与无穷不再通过），读不到时的提示改为说明各部分的写法；失败登记收口为 `register_failure`，一次写入阶段状态、错误、阻塞原因与 attempt 历史。`tests/test_workflow.py` 补对应用例。
- 证据工具（PR #21；pcfw #13 SPEC-1/2/3）：`scripts/evidence.py` 的 v2 检查除已提交的 HEAD 配置外，还要求 `trusted_executables.json` 在索引与工作树中与 HEAD 一致，仅暂存（staged-only）的修改、删除或冲突一律 fail-closed 拒绝并给出恢复命令；`verify_check` 对未给出预期提交的 v2 结果改为绑定仓库当前 HEAD，早于后来提交的记录视为过期；finish 的来源记录（provenance）补测试。`docs/TOOLS.md` 同步一句，`tests/test_merge_gate.py`、`tests/test_v2_trusted_steps.py` 补用例。
- 子上下文命名与文案（PR #22；pcfw #7、#13）：`scripts/zcode_reading.py` 把子上下文相关的常量与函数改为 child 命名（`CHILD_SESSION_PREFIX`、`child_request`、`child_turn`；会话前缀 `sess_subagent_agent_` 的取值不变），`--json` 输出里子上下文的 `kind` 由 `subagent` 改为 `child`；`scripts/cost_rollup.py`、`scripts/cost_archive.py` 同步改用新常量名，取值与聚合口径不变。读数口径、退出码与其余输出键不变；面向使用者的变更说明与边界用例见下方 `0.8.0` 条目内的两条补记（PR #23 写入）。`docs/ZCODE.md` 同步，`tests/test_zcode_reading.py`、`tests/test_workflow.py` 收紧断言。
- 评审 follow-up（PR #23；pcfw #7 Low1–Low4：Low1 是下面 `0.8.0` 条目内「子上下文读数文案变更」的补记，Low2–Low4 是其下一条「评审 follow-up（PR #23）」补记的文档、测试与 README 改动）：README 同步测试计数，`docs/ZCODE.md` 的 DB 评估一节只留结论，`tests/test_zcode_reading.py` 新增 2 项子上下文 transcript 边界用例；本文件在 `0.8.0` 条目内补记上面两条。
- 压缩执行者与换新等效恢复（PR #24；pcfw #8 首期）：新增 [ADR-0004](docs/adr/0004-main-session-owns-compaction-rotate-as-recovery.md)，决定压缩由主会话里的 Agent 发起与复核、宿主执行，换新作为获批的恢复路径；新增[验收样例](docs/ACCEPTANCE.md)。`WORKFLOW.md`、`docs/CONTEXT.md`、`docs/EXECUTION.md`、`docs/TOOLS.md`、`docs/ZCODE.md`、`GLOSSARY.md` 与 ADR-0001、ADR-0003 同步，`scripts/install.py` 的 `FILES` 登记上述两份新文档（37 → 39 个受管文件），`tests/test_context_acceptance.py` 新增验收用例，README 与文档契约测试同步计数。
- 阶段计划的总时限（PR #27；pcfw #25）：`scripts/evidence.py` 的 `--stages` 等待循环每轮先读总时限与取消信号、再回收已退出段的状态，然后判定。回收后全部段已退出的阶段按各段真实状态记为完成或失败：时限在上一轮之后已过、退出在本轮回收才被观察到的窗口同样如此，此时单阶段或末阶段整体 `completed`/0（`verify_check` 照常接受），取消信号落在同一窗口时记录保持完成、runner 仍以该信号退出；非末阶段落在该时限窗口时该阶段记完成、后续阶段 `skipped`、整体 124；取消信号落在非末阶段的同一窗口时该阶段同样记完成，其后的阶段在启动任何段之前读到取消，记 `aborted` 并带 `returncode: 127`、`pid: null` 的未启动段（不是 `skipped`），整体以该信号退出而不是 124。回收后仍有段在运行且时限已过或取消信号已到才中止（124，取消按信号），判定后不再二次回收改判。时限只保证不再启动新的段与阶段（未启动的段记 `returncode: 127`、`pid: null`，未启动的阶段记 `skipped`；时限在阶段级检查之后、首段启动前的检查才读到时，该阶段记 `aborted` 并带同样的 127 占位段而不是 `skipped`，整体仍为 124）；前序阶段已失败时时限不改判，失败码优先于 124，整体保持 `failed` 与前序退出码。判定成立的那一轮只回收状态，进程组交给收尾共用的一次宽限期；时限或信号在段间中止阶段时，父进程为未启动段保留的管道读端一并关闭（原先每次进程内运行泄漏 1 个描述符）。`docs/TOOLS.md` 同步总时限口径；`tests/test_v2_stages.py` 相对 main 由 35 项增至 51 项（`c92b220` +4、`6005bf3` +6、本轮修订 +6：回收前退出窗口的单阶段、末阶段、非末阶段与取消四项，失败码优先一项，描述符不泄漏一项），原有「仍在运行则中止」用例改用长 sleeper 与启动即注入的夹具，不再依赖 0.3 秒自然退出的先后，一次宽限期用例只对阶段计划计时并把上限定为 4 秒；`tests/` 下测试函数 408 → 424，README 同步。
- 阶段计划总时限的评审 follow-up（PR #27 两轴复评的 Low 与 Note；pcfw #25；只改文档、注释与测试，实现与已发布行为不变）：上一条与 `docs/TOOLS.md` 补两点记法。取消信号落在非末阶段的回收窗口时，该阶段同样记完成，其后的阶段在启动任何段之前读到取消，记 `aborted` 并带 `returncode: 127`、`pid: null` 的未启动段，整体以该信号退出（不是 `skipped` 与 124）；时限在阶段级检查之后、首段启动前的检查才读到时，该阶段记 `aborted` 并带 127 占位段（不是 `skipped`），整体仍为 124。`scripts/evidence.py` 的 `_run_stage` docstring 拆成两句（回收发现段已退出的阶段按其状态记录；回收后仍有段运行才中止，该段在清理前自行退出也不改判），`_shutdown` 的注释写明按进程组发信号（`os.killpg`，pgid 即 leader pid）；代码未改。`tests/test_v2_stages.py` 由 51 项增至 55 项：取消落在前一阶段回收窗口时后续阶段的记录、时限落在首段启动前窄窗口的阶段记录，以及取消与启动失败在管道段间中止时描述符不泄漏两项（原有的时限段间一项保留）；`patch_exit_before_reap` 的 docstring 注明只用于自行结束的段。起始循环内 `os.pipe()` 中途失败与排空线程启动失败两条资源异常路径的描述符与进程残留不在本条，另行跟进。`tests/` 下测试函数 424 → 428，README 同步。
- 打包与升级路径：VERSION 递增至 `0.8.1`。当前受管文件白名单共 39 个，测试 428 项（`tests/` 下测试函数数，与 README 一致；`0.8.1` 版本号递增的验证时点为 371 项）；`scripts/workflow_rules.json` 在上述各 PR（PR #20–#24、PR #27 及其评审 follow-up）中未改。从版本号同为 `0.7.2` 的安装副本（26 个或 35 个受管文件）升级到 `0.8.1` 走与 `0.8.0` 相同的路径，重跑 `python3 scripts/install.py --target zcode`：旧 marker 的文件是新清单的子集，直接升级，旧目录备份到状态目录的 `0.7.2/`。`0.8.1` 的全新安装、由 `0.7.2` 升级与两机共享安装的实际结果尚未验证，待安装完成后补记。
- 验证记录（devbox，Python 3.14，2026-12-19）：定向运行 `tests.test_v2_docs`、`tests.test_v11_docs`、`tests.test_install`、`tests.test_cli_help`、`tests.test_pr1_tools` 共 81 项，全部通过，耗时约 30 秒。VERSION 递增后的第一遍运行有 2 项失败（`test_install_ships_glossary_and_check_matches_marker`、`test_upgrade_from_072_26_file_layout_keeps_the_old_copy_as_backup`），原因是断言写死了 `INSTALLED 0.8.0` 与 marker 版本 `0.8.0`，而检出现在报 `INSTALLED 0.8.1`；本提交把 `tests/test_install.py` 里对当前检出断言的 3 处版本号（连同 2 行注释）同步为 `0.8.1` 后通过，未增减测试函数。该验证时点测试按 `tests/` 下测试函数计 371 项（旧验证时点的计数，此后合入的 PR 又新增了用例，不再与当前 README 一致；当前计数见上面「打包与升级路径」一条）；全量 371 项未在该时点本机重跑，由 CI 给出。`0.8.1` 的全新安装、由 `0.7.2` 升级与两机共享安装的实际安装结果仍待安装后补记（见上一条）。

## 0.8.0 — 2026-12-18

- 成本工具（PR #14、PR #16；事项 163）：`scripts/cost_rollup.py` 只读聚合 ZCode 逐请求记录为一份稳定 JSON，主会话与辅助请求分列，辅助请求在 model-io 记录里缺失时合计是下界；`--stage-cost` 产生阶段边界的累计用量，供 `stage-complete --cost` 的 `cumulative` 字段使用。`scripts/cost_archive.py` 把逐请求读数留存到状态目录（`archive`、`verify`、`cleanup` 与带 `--root`/`--host` 的 `rollup`），宿主删掉记录文件后仍可复算；归档条目与活记录按请求键合并，一条记录只计一次，合计跨宿主。口径以 [成本口径](docs/COST.md) 为唯一契约；两个脚本只读宿主记录，不改 `scripts/evidence.py`、`scripts/workflow.py` 的行为。
- 执行闭环（PR #15；事项 140 阶段 1）：规则表为每个阶段给出带类型的义务（类型、是否必需、来源）。preflight 绑定基线提交、核验工具、规则与所读的依赖文件，枚举不了依赖时才绑定完整树，纯实现改动不使已有 preflight 失效；钉选须在检查前确定，回执重登记要求当前字节上有通过的检查；`stage-complete --adaptation` 与回执交叉核对，output 回执拒绝组件来源，`component-event` 拒绝把流程文档或来源清单当执行证明；新增只读的 `doctor` 能力预检与 `lightweight-check`。按发布版 `0.7.2` 规则写下的记录仍按当时的语义核验与收口。组件来源改为与运行中工具旁的文档做内容比对，安装白名单因此加入 `AGENTS.md` 与 `docs/` 下全部已发布文档（26 → 35 个受管文件）。
- 打包与入口（PR-2）：VERSION 递增至 `0.8.0`，`scripts/install.py` 的 `FILES` 加入 `scripts/cost_rollup.py`、`scripts/cost_archive.py`，共 37 个受管文件。版本号同为 `0.7.2` 的安装副本（26 个或 35 个受管文件）重跑同一条安装命令即可升级：旧 marker 的文件是新清单的子集，旧目录备份到状态目录的 `0.7.2/`，升级后 `--check` 报 `CURRENT`；同版本漂移、本地修改和未托管文件照旧拒绝并保留原目录。README、`docs/TOOLS.md`、`docs/EXECUTION.md` 增加指向[成本口径](docs/COST.md)的入口链接，`docs/COST.md` 改为说明两个脚本随包安装。规则源 `scripts/workflow_rules.json` 未动，规则 hash 不变；`scripts/workflow.py`、`scripts/evidence.py` 未改。
- F1（PR-2）：`docs/EXECUTION.md` 记录执行示例里的 implement `stage-receipt` 命令在 base 上已带 `--input /project/cli.py`，命令本身未改；补一段说明这是逐条的示例而不是连着跑完的脚本：`component-event` 把事件写到 `<台账>.events/manual-<序号>.json` 并打印该路径，示例的 `--event` 是它另存的一份副本；`stage-receipt` 靠 `--input`（或 `--pin-input`）绑定与本阶段有关的文件，缺了退出 2（`Stage needs relevant input files`）；`stage-complete` 在前置阶段未完成时退出 2（`Dependencies unmet`）。
- 验证记录（devbox，Python 3.14，2026-12-18）：定向运行 `tests.test_install`、`tests.test_v2_docs`、`tests.test_v11_docs`、`tests.test_cli_help`、`tests.test_pr1_tools` 共 79 项通过；全量测试（装载 351 项）未在本机重跑，由 CI 给出。临时 HOME 下的隔离安装：全新安装报 `INSTALLED 0.8.0`、`--check` 报 `CURRENT`，marker 列 37 个文件；由 `0.7.2` 的 26 文件和 35 文件两种安装副本升级均成功，备份里的 marker 与升级前一致，共享安装副本未被触碰。在安装副本上逐字运行 `docs/EXECUTION.md` 的示例命令（取自安装副本里的文档）：`stage-receipt` 退出 0，`stage-complete` 退出 2，与上面的说明一致。macOS 侧（15.8.3，Python 3.13.2，2026-12-18，协调者在临时 HOME 下另行运行）：全新安装报 `INSTALLED 0.8.0`、`--check` 报 `CURRENT`，marker 列 37 个文件（含 `cost_rollup.py`、`cost_archive.py`）；由 `0.7.2` 的 35 文件安装副本升级到 `0.8.0` 成功，`--check` 报 `CURRENT`，备份保留 `0.7.2` 的 35 个文件。macOS 侧未运行 26 文件副本的升级、拒绝路径和 F1 示例复跑（F1 已在 devbox 运行），也未在该机运行测试，测试结果以 CI 为准；完整日志在本机状态目录 `~/.local/state/personal-coding/personal-coding-workflow/pcw-pr2/fix-r1/mac-iso-44907b1.log`，不随仓库分发。
- 子上下文读数文案变更（PR #22，pcfw #7；本条是评审 follow-up 的补记，代码未改）：`scripts/zcode_reading.py` 对子上下文（`sess_subagent_agent_<uuid>`）的 `--json` 输出里，`kind` 由 `subagent` 改为 `child`，`basis` 文案中的 `subagent` 同步改为 `child`（transcript 来源为 `ZCode child transcript last model_complete payload.usage.inputTokens…`，rollout 来源为 `ZCode model-io last child response.usage.inputTokens…`），读不到时 unavailable 对象的 `reason` 同样改用 `child`（如 `no child record …`）；[ZCode适配](docs/ZCODE.md) 已同步。仓外若按旧文案匹配这些字段（脚本、检查或台账比对），请按新文案核对。除此之外输出不变：读数口径（`inputTokens` 含命中缓存的输入）、退出码、`--json` 其余键与主会话文案照旧。
- 评审 follow-up（PR #23；pcfw #7 Low2–Low4，即上一条 Low1 补记之外的文档、测试与 README 改动；PR #22 合并后，只改文档与测试）：[ZCode适配](docs/ZCODE.md) 的内部 DB 评估一节只留结论（不采用、不接入、不读 DB、不新增依赖），删去宿主路径、表结构与文件权限等细节，评估细节留在仓外内部记录；`tests/test_zcode_reading.py` 新增 2 项子上下文 transcript 边界用例（`model_complete` 但 `inputTokens` 非法；只有写了一半的行），断言与文档一致：不合格的记录跳过后向前找，没有合格记录就读不到，均不退回 rollout 文件；README 的当前测试计数改为最终树的实际数（351 → 361）。

## 0.7.2 — 2026-12-16

- 方案 A（设计顾问最小契约）：按主人拍板重写 v2 evidence 命令执行面与验收口径（事项 70 e1222，山屿海转达；取代原方案 B 裁决，保留事项 70 e1154 沿革；规则源 `scripts/workflow_rules.json` 未动，规则 hash 不变；v1 默认 `run` 与旧记录行为不变，不引入外部依赖）。`scripts/evidence.py` 删除全部旧 shell/launcher 识别器（`SHELLS`/`SHELL_WRAPPERS`/`LAUNCHER_WRAPPERS`/`SHELL_RESERVED`/`SHELL_STATE_BUILTINS`/`FIND_EXEC_OPTIONS`/`ASSIGNMENT`、env `-S`/`--split-string` 展开、shebang/ENOEXEC、`_scan_simple_pipeline`、`_command_word_problem`、`_argument_exec_problem`、`shell_pipeline_problem`、`bash -o pipefail -c` 模板白名单等），改为最小可信执行契约：v2 步骤必须是 argv 字符串数组（每步 `argv` 为 `list[str]`；不再接受 `command` 字符串；无管道、重定向、通配、变量展开或命令替换；多步 = 独立步骤列表，`--steps <json>` 传 `{"steps": [["/abs/exe", "arg"], ...]}`），每步 `argv[0]` 必须精确等于被检仓库根 `trusted_executables.json` 的 `trusted_executables` 列表中的绝对路径（字符串精确匹配，不经 PATH、不做路径解析；裸名、相对路径、未列路径、shell 模板一律拒绝并给改写/配置指引）；仓库配置随仓库提交并按代码审查，runner 不做沙箱也不把它当不可信输入，缺失、空、格式错误、相对/非规范化路径、重复项或坏模板 fail-closed 拒绝；可选 `templates` 为固定 argv 数组（`argv[0]` 精确命中白名单、无变量展开，`--template <name>` 使用）。执行改为直接 execv/execve（`shell=False`、绝对路径、无 `shutil.which`/PATH 解析），runner 逐步骤自行记录 stdout/stderr 与 returncode（`step-<n>.stdout.log`/`step-<n>.stderr.log` 与 `result.json` 的 `version: 2`/`steps`），某步退出码即该步成败，任何步骤非 0 则整个 run 失败并保留首个非 0 退出码，不存在 shell 管道吞错路径；子程序（如 python3）内部自行起 shell/管道属该程序责任，其退出码即步骤退出码，不在闸门范围（另立静态检查或后续票 `shanyuhai007-netizen/personal-coding-workflow` issue #12）。`verify_check(... require_trusted=True)` 与 v2 `run --version 2` 共用该约束，校验 `result.json` 的 `version: 2` 步骤 schema、白名单、每步 `returncode` 为 0 及 stdout/stderr 文件 hash，拒绝缺失/空/`command` 字符串/畸形步骤，`scripts/workflow.py` 相关调用同步。旧 round1–6 shell/launcher/shebang/ENOEXEC/重定向/函数 shadow/pipefail 重置等绕过样例全部转为直接拒绝负例（schema 或 argv[0] 白名单拒绝，不再做 shell 识别）；验收措辞改为「v2 不对证据命令做 shell 解释、不组合管道；每步成败由直接 exec 退出码确定，不存在吞错路径；子程序内部管道属该程序责任，不在本闸门范围。」`docs/SPEC.md` 第 10 条、`docs/EXECUTION.md`、`docs/TOOLS.md`、`WORKFLOW.md`、`docs/COMPATIBILITY.md` 同步配置位置/schema、缺省与缺配置 fail-closed、绝对路径精确匹配、argv/多步/模板、直接 exec 语义、可信边界/子程序责任、issue #12 后续票、可用性收窄、迁移说明与 owner attribution（事项 70 e1222/山屿海转达，保留 e1154 沿革）；`tests/test_v2_trusted_steps.py` 重写为 argv/模板正例、多步/失败退出码保真、配置缺失/空/畸形 fail-closed、command 字符串/相对路径/未列可执行/shell 模板/旧绕过直接拒绝、伪造结果校验、子程序边界、旧识别器行为/错误面断言与 v1 不变矩阵；`tests/test_merge_gate.py` 与 `tests/test_v2_docs.py` 同步；VERSION 递增至 `0.7.2`，`tests/test_install.py` 安装期望同步并刷新隔离安装 marker 摘要。

- round8 小修复（事项 70/实施 74，PR #11；VERSION 保持 `0.7.2`，规则源未动；按 round7 双轴裁决范围，不改已验证的 Plan A 核心契约、v1 行为或解析器范围）。**配置 provenance**（STD-2 P2 correctness blocking 与 SPEC-1 P1 security blocking 同根因）：`scripts/evidence.py` 的 `trusted_executables.json` 改为从被检仓库 top-level 根解析，`--repo` 非仓库根（子目录）明确拒绝并提示传仓库根；配置必须是仓库根 committed regular file：lstat 拒绝符号链接（含指向仓外、目录或文件）、非普通文件，git 与工作树校验拒绝 untracked/仅暂存、被 `.gitignore`/`.git/info/exclude` 忽略、工作树与 HEAD blob 不一致或被修改的配置；通过 `git ls-tree`/`cat-file` 读取 HEAD blob 并与工作树字节比对，缺失、越界、坏 JSON、非 UTF-8、含 NUL 均 fail-closed 并给出 trusted-config 指引。v2 `result.json` 绑定规范化 `repo_root` 与 `trusted_config`（`path`/HEAD `blob`/内容 `sha256`）；`verify_check` 从仓库根与 HEAD 重算并比对且不信任可编辑字段；`scripts/workflow.py` 的 `closeout` 记录同一绑定，`merge-gate` 从仓库根与 HEAD 重算并在配置未审查、被修改、符号链接、未跟踪/被忽略或 HEAD 变化时拒绝。新增子目录 `--repo`、untracked、staged-only、`.gitignore`/`.git/info/exclude` ignored、文件/目录/仓外/已提交 symlink、modified/staged-modified、缺失、目录配置、非仓库路径、越界、干净树未审查配置与 `verify_check`/`merge-gate` 绑定拒绝测试。**文档迁移与 README**（STD-1 P2 documentation blocking 与 SPEC-2/3 P3）：`docs/SPEC.md` 第 10 条与 `WORKFLOW.md` §4/§5 补旧 v2 记录迁移要求——早期契约产生的 v2 记录须迁移为 argv 步骤 + 仓库根 committed regular file `trusted_executables.json`，不可迁移或不支持的写法拒绝并给迁移/配置指引；`docs/EXECUTION.md`、`docs/TOOLS.md`、`docs/COMPATIBILITY.md` 同步配置 provenance、绑定字段、非 UTF-8/NUL 与清理语义；`README.md` 随当前 head 更新（`0.6.3`→`0.7.2` 实际变更、Plan A 配置/迁移/可信边界、`issue #12`、测试计数与 8 项 CI），修正原条目对配置随仓库提交与迁移说明已覆盖的不实声称；`tests/test_v2_docs.py` 补文档契约断言。**P3**：非 UTF-8/NUL 配置、steps JSON 与含 NUL 的模板/步骤参数返回 trusted-config 引导错误而非原始异常；校验/执行失败清理或不创建输出目录，不留下带空 step 日志的半成品目录；`tests/test_pipefail_matrix.py` 更名为 `tests/test_v2_trusted_steps.py` 并同步 README/CHANGELOG 引用；`tests/test_merge_gate.py` 收敛重复的 trusted-steps bypass 表与重复安全/v1 表，白盒内部 helper/源码断言（review identity helper、dead helper、旧识别器源码扫描）改为可观察 CLI/文件行为断言；全量 224 项测试通过（新增 6 项配置 provenance/P3 与 1 项 merge-gate 绑定测试，收敛重复用例后净增 6 项），README/CHANGELOG/测试计数同步。


## 0.7.1 — 2026-12-16

- 方案 B：收窄 v2 pipefail 守卫与验收口径（事项 70/实施 74，主人拍板；规则源 `scripts/workflow_rules.json` 未动，规则 hash 不变；v1 记录、默认 `run` 行为与 v1.1 其他合并闸门安全强度不变）。`scripts/evidence.py` 删除复杂静态 shell 词法/语法解析器，改为 fail-closed 白名单：v2 `run --version 2` 与 v2 检查核验只接受①直接 argv（首选，不经 shell）；②唯一 shell 形式 `bash -o pipefail -c` 的单层简单命令/管道（单 `|` 多段、引号/转义/注释按 shell 语义处理，不支持重定向；受支持管道由 bash 启用 pipefail，失败前段保留非 0 退出码并记录）。嵌套 shell、命令/进程替换（`$()`/`<>()`/反引号，含引号内）、heredoc/here-string、stdin 或脚本执行（含 shebang 与无 shebang 可执行文本回退）、eval/source/点源/exec/command/env 包装、函数定义、pipefail 重置（`set +o pipefail` 等）、sh/其他 shell、复合列表/控制流/扩展（`;`、`&&`、`||`、`&`、子 shell、括号组、变量赋值、glob/brace/tilde/参数/算术展开等）以及无法解析的语法一律拒绝并给改写提示（优先直接 argv，或改写为受支持的 `bash -o pipefail -c` 单层简单命令/管道）。已知 round1–4 绕过样例（env -S、quoted heredoc、case 引号/可达性、循环 break/continue/break N、子 shell 终结、重定向失败、函数 shadow set/true/false 等）全部拒绝；受支持子集外的合法 shell 写法被拒按可用性建议处理，不再列为 blocking；完整 shell 支持另开 GitHub issue #12。`docs/SPEC.md` 第 10 条改为短契约，`docs/EXECUTION.md`/`WORKFLOW.md` 补 direct argv `run` 示例（不写 `| tee`/`| tail`），`docs/TOOLS.md`/`docs/COMPATIBILITY.md` 同步支持范围与拒绝改写提示；`tests/test_v2_trusted_steps.py` 缩为子集正反例、已知绕过均拒与 v1 不变矩阵，`tests/test_merge_gate.py` 守卫用例同步；VERSION 0.7.1，同步安装期望与隔离安装 marker 摘要。

- 方案 B 跟进修复（事项 70/实施 74，round5 双轴复核 P1/P3 小修复；VERSION 保持 0.7.1；规则源 `scripts/workflow_rules.json` 未动，规则 hash 不变；不扩大支持范围、不改验收口径）：`scripts/evidence.py` 收紧现有白名单实现漏洞并 fail-closed 拒绝——①直接 argv 与 `bash -o pipefail -c` body 中经 `env -S`/`--split-string` shebang 形式的 shell 脚本（含选项附着、选项簇与 split-string 内赋值前缀）以及 `#!/bin/sh` 等 shebang shell/无 shebang 可执行文本脚本；②参数位置嵌套 shell 调用与 launcher 包装（`find -exec/-execdir/-ok/-okdir`、`xargs`、`timeout`、`nice`、`nohup` 等）以及 body 内同类写法；③bash assignment-prefix 绕过（`A+=1` 前置赋值后运行 nested shell/eval/env/command/set 等，含引号拆分与管道后段）；全部带改写提示（优先直接 argv，或改写为受支持的 `bash -o pipefail -c` 单层简单命令/管道）。受支持子集正例（直接 argv 非 shell 命令、`bash -o pipefail -c 'exit 7 | cat'`/`false | true` 失败码保真）与 round1–4 已知绕过行为、v1 `run` 行为保持不变。`scripts/workflow.py` 删除未使用的 `release_host_dispatch_lock` 死代码，close-dispatch 继续内联释放主机锁，行为不变。五份冻结文档（`docs/SPEC.md`、`docs/EXECUTION.md`、`docs/TOOLS.md`、`WORKFLOW.md`、`docs/COMPATIBILITY.md`）补齐 owner ruling attribution（事项 70 e1154，山屿海转达）与仓库后续票记录 `shanyuhai007-netizen/personal-coding-workflow` issue #12（完整 shell 支持，不在本 PR，区别于 crypto-research issue #12）。新增守卫/文档归属/死代码回归测试，全量测试由 213 增至 218 项。

## 0.7.0 — 2026-12-15

- PR #11 合规双轴 round3 复审修复（保持 0.7.0；规则源 `scripts/workflow_rules.json` 未动，规则 hash 不变；v1 行为保留）。STD-1/STD-2/STD-3/STD-4/STD-5/SPEC-1/SPEC-5/STD-10：`scripts/evidence.py` 的 pipefail 守卫系统化收敛为单一 fail-closed 词法/语法分析器：共享 env/command/exec/builtin 前缀解析并解析 env 短选项簇、带参数选项、`-S`/`--split-string` 与 `--` 后赋值（未知或动态选项拒绝），here-doc 分隔符做 shell quote removal 与 ANSI-C 解码并按引号决定正文展开，保留 case 模式引号/转义元数据（带引号 `*` 为字面量），按可达路径建模 `if`/`elif`/`case`/循环与 `break`/`continue`/`return`/`exit` 控制流（不可达分支不误拒、转移后的 `set` 不生效），命令替换边界按语法扫描 `$(case ...)`，extglob/无法解析语法、进程替换嵌套脚本、动态/不可读脚本或点源路径与 stdin shell 调用拒绝，`verify_check` 拒绝缺失/空/非字符串列表 `argv`；删除重复的 `_unwrap_shell_command`。STD-6/SPEC-2：finding id 拒绝空白/填充与仅大小写不同的变体，防累积提出者/重开者排除绕过。STD-7/SPEC-3：已 blocking 发现重分类时顶层 severity/kind 更新为最新分类并保留 blocking。SPEC-4：按主机持久化编码派发区间登记表（主机锁内校验、失败回滚），跨记录活跃/闭区间任意登记顺序重叠均拒绝。STD-8：reviewer_id 归一化限定在 v2，v1 回执与比较保持原始字节行为。STD-9：换新阈值术语定义留在 `GLOSSARY.md`，到线处理规则只由 `WORKFLOW.md` §4 承载并互链，`docs/CONTEXT.md` 同步。STD-11：`REVIEW_IDENTITY_KEYS` 统一五字段身份元组。新增 `tests/test_v2_trusted_steps.py` 正反例矩阵及回归/文档测试；SPEC-6 PR 描述由指挥官更新。
- PR #11 合规双轴 round2 复审修复（保持 0.7.0；规则源 `scripts/workflow_rules.json` 未动，规则 hash 不变；v1 默认行为保留）。STD-1/STD-2/SPEC-1/SPEC-4：`run --version 2` 与 v2 检查核验的 pipefail 守卫修复数组赋值截断、`command`/`builtin` 包装的 `set`/`eval`/点源、未展开 `$`/反引号的 `eval`/嵌套 shell 体、依赖 stdin/here-string 的 shell、算术/参数展开内命令替换，并让全可达分支 `if`/`else`、可确定匹配的 `case` 与至少执行一次的字面列表 `for` 中生效的 `set -o pipefail` 放行；here-doc 正文按数据跳过。STD-4/STD-5：删除被遮蔽的第一份 `_shell_parse`，`_extract_group`/`_extract_brace`/`_extract_arithmetic` 共用引号感知扫描器。SPEC-2/SPEC-5：`dispatch` 拒绝未来 `ended_at`（持久化未来值仍视为活跃），同主机编码区间重叠按时间判断且与登记顺序无关，关闭区间必须同时给 `--dispatch-id` 与 `--ended-at`，帮助与文档同步。SPEC-3：P2 独立确认排除该发现此前累积的全部提出者/重开者。STD-3：`install.py` 发运白名单加入 `GLOSSARY.md`（26 个发运文件），同步安装测试、marker 与文档。STD-6：`WORKFLOW.md` 与 `workflow.py` 错误消息去掉具体主机名/8GB 硬编码，改为通用主机容量策略提示。STD-8：`GLOSSARY.md` 补 `会话` 词条。STD-9：`plan`/`finish`/`stage-complete`/`dispatch` 等命令 `--help` 补 v2 持久化字段摘要，`docs/EXECUTION.md` 指针同步。SPEC-6：累积发现顶层 `severity`/`kind` 更新为最新报告分类（已 blocking 不回退）。SPEC-7：`closeout.project_docs` 记录仓库 `.git` 外全部 Markdown 项目文档的路径/sha256 摘要，`merge-gate` 重新核对并在文档指纹变化时撤销旧放行。SPEC-8 PR 描述由指挥官另行更新；STD-7 模块拆分继续不做，理由同下条（安装白名单、跨模块导入与稳定面风险高于 P3 收益）。新增并更新正反例与文档契约测试。
- A 合并安全闸门落地为显式选版的 v2 记录（`plan --version 2` 或 facts `"version": 2`）；旧 v1 记录继续按原流程使用且不改写。v2 只新增三类最小记录：`dispatch` 派发记录（父需求、票号、角色、主机、主子 session、归属区间、实验组，并强制同一主机一个活跃编码 worker）、`finish` 自动写入的 `closeout` 收口记录（最终提交、验收摘要与修订、规则版本、评审身份、原始证据、发现关闭状态）、`retrospective` 复盘记录（已确认并修复的发现、重开、人工介入）。`merge-gate` 重新比对当前 HEAD、树、验收、规则 hash、发现关闭与证据 hash，全部一致才 `MERGE_ALLOWED`。
- 评审与验收负例补齐。reviewer 报告的 `findings` 必须显式给出列表，每条发现需稳定 ID 与已知严重度 `P0`/`P1`/`P2`/`P3`（兼容旧 `blocking`/`suggestion`）；缺失列表、缺失/未知严重度、缺 ID、无判定或无评估均拒绝。P0/P1 与安全、数据、违反验收的 P2 为必改；其他 P2 需 owner、disposition 和独立确认才可非阻断；P3 仅建议。发现按 ID 跨轮累积，新报告遗漏旧项不能清零；`finding-close` 要求修复提交在当前 HEAD 内、当前树与提交上通过的复测检查、非空独立关闭记录和不同于提出者的 reviewer（后续评审修复改为首次报告 head 之后且改变树的提交，见下条）。验收记录在 v2 绑定 HEAD 与树，旧验收报告不能对变更后的树/提交重签；review、树范围阶段与检查绑定 HEAD，审后任何新提交（含空提交）撤销旧通过；重复评审轮不占用 `max_review_rounds`；未启用 `pipefail` 的 shell 管道被 v2 `run --version 2` 与 v2 检查核验拒绝（默认 v1 `run` 行为不变，见下条）；规则 hash 变化后旧记录无法重签。
- 文档：`WORKFLOW.md` §4 增加六行派工模板与每轮技能自检、日志截短、同因重试限制、资源互斥；`docs/EXECUTION.md` 增加 v2 合并安全闸门一节；`docs/TOOLS.md` 补 4 个新子命令（共 15 个）；`docs/SPEC.md`、`docs/CONTEXT.md` 同步。规则源 `scripts/workflow_rules.json` 未动，规则 hash 不变。
- 测试：新增 `tests/test_merge_gate.py` 11 项覆盖 A1 放行与正例记录、六类负例与严重度/规则行为；原有 147 项回归通过。
- decision v1.1 §5/§6.2 对齐（PR #11 分支补丁，保持 VERSION 0.7.0；规则源未动，规则 hash 不变）。`WORKFLOW.md`：§4 六行派工模板补齐父需求/票号/角色/实验组/工作区/基线、版本库内项目入口相对路径、适用目录、项目文档与契约版本或摘要；新增派发前/评审前/最终 head 入口检查（缺失、过期、不可核实、待复核未清等阻断普通票，仅允许只读探查或受限文档修复票），续派同一父票只补差异且派发键含父需求/票/角色/评审修复轮/输入摘要；每轮技能自检改为注入、首次真实调用或允许的原文读取、有效沿用、产物核验四项，规定新会话记录路径/摘要/角色/项目文档版本与续修引用上次成功加载、变化时重载/降级/阻断；§5 评审默认两个独立新会话串行隔离盲审、双方交卷后公开、留证与无效重做条件，去掉宿主支持即可直接用子会话的表述（须先证实权限、隔离、身份与费用可追溯），修复轮按根因与验收条件归并、一轮一个修复包、保留两轴原发现 ID 与出处并写触发/预期/实际/严重度/复验，两轴复核新 head，预算耗尽标 BLOCKED；预算移除固定请求数与单次输入阈值预警，改为回合起止与关键阶段读数、连续采样近 5 次中位对比前 5 次增长 ≥50% 且净增 ≥32k 在下一边界提醒一次，150k 在最近安全边界封存票/树/验收/证据，实施未完拆剩余换新、思考阶段定向压缩后仍超换新、已完成只收口，未知计量标 unknown 按阶段人工核对。同步 `docs/CONTEXT.md`、`ADAPTERS.md`、`docs/ZCODE.md`、`docs/EXECUTION.md`、`GLOSSARY.md`；新增 `tests/test_v11_docs.py` 8 项文档契约与内部链接/命令测试（五处为流程文档条款，另有既有 v2 代码覆盖派发/发现/head 绑定，规则源 `scripts/workflow_rules.json` 未含对应字段故未改）；全量 166 项测试通过。

- PR #11 双轴与补充评审发现修复（保持 0.7.0，规则源未动，规则 hash 不变）。F1/补充必改：`finding-close` 与 `closure_problems` 要求修复提交是发现 `first_seen.head` 的严格后代且改变代码树（base/旧提交/被评审 HEAD/空提交拒绝）；F2/SPEC-1：已关闭发现可在新 HEAD 重跑复测再次 `finding-close` 刷新关闭并保留 `closure_history`，多发现分次修复可逐项刷新；F3/STD-1/SPEC-2：管道守卫改为引号/注释感知，支持 shell 选项簇（`-ec`/`-lc`/`-euo pipefail`）、env/command/exec 包装与脚本文件内管道，正确放行合法 `pipefail` 与引号内 `|`，并限定在 `run --version 2` 与 v2 检查核验（默认 v1 `run` 行为不变）；F4/SPEC-4：`dispatch` 增加跨记录主机锁、角色分类未知或混合拒绝、worker 必填非空 child_session、时间先后校验；F5/STD-2/SPEC-3：`closeout.reviews[].verdict` 改为读取归档 report，`finish`/`merge-gate` 校验 pr/base/ci_sha/ci_parent 真实提交与父映射并保留已有映射，merge-gate 另校验 closeout 评审/发现记录以及已记录 dispatch/retrospective 的结构与报告 hash；F6：评审轮 `round_key` 判重前移至 receipt 核验之前，重复失败或 pass+blocking 报告不改 attempts/round_keys/发现重报；F7：记录全部提出者与最近重开者，重开者不可自行关闭；STD-3/F8：P2 非阻断确认只接受 `non_blocking_confirmation` 内不同报告者的 `reviewer_id` 与非空 `evidence`（取消 finding 顶层 evidence 回退），统一 `acceptance.py` 与 `workflow.py` 的 v2 schema 判定，并对齐 `docs/EXECUTION.md`、`docs/SPEC.md`、`docs/TOOLS.md` 的严重度、持久化字段、P2 确认与 merge-gate 检查范围口径。测试覆盖各项正反例与回归。

- PR #11 合规双轴复审修复（保持 0.7.0；规则源 `scripts/workflow_rules.json` 未动，规则 hash 不变；v1 默认行为保留）。STD-1/STD-2/SPEC-1：`run --version 2` 与 v2 检查核验的 pipefail 守卫重写，拒绝带参数 shell 长选项（`--rcfile`/`--init-file` 等）、`-c` 后选项与 `--`、选项参数、嵌套 shell/eval/点源脚本体，以及短路、子 shell、条件/循环分支中未生效的 `set -o pipefail`；放行 `case` 模式 `|`、算术位或、`[[ =~ ]]` 正则、重定向 `>|`、引号/注释与复合命令中生效的 `set -o pipefail`。STD-3：跨记录主机锁在 dispatch 行持久化完成前保持持有，持久化失败清理锁数据，崩溃残留锁记录被忽略；补并发/失败/残留锁负例。STD-4/SPEC-2/SPEC-3：`finish`/`merge-gate` 默认要求非空 PR/CI 实测提交与合法 base，拒绝 `ci_sha==HEAD` 的不一致 `ci_parent`、CI 合并结果提交缺失 `base`/`head` 父关系等错误映射；仅显式 `--local-only` 可写本地收口且不能通过 `merge-gate`；计划修订归档旧 closeout 后，后续未显式传参的 `finish` 沿用最近归档映射，过期时显式拒绝而非静默清空；显式更换 `ci_sha` 不沿用旧 `ci_parent`。SPEC-4：`reviewer_id` 在回执、报告、非阻断确认、关闭与两轴比较中一致归一化，空白变体不能绕过提出者/重开者排除、P2 独立确认或两轴分离。SPEC-5：`category`/布尔标记规范化并写入 `docs/EXECUTION.md`，支持 `data_risk`、`violating-acceptance` 等自然写法，未知 category 拒绝报告而不降级为 conditional。STD-5：术语以 `GLOSSARY.md`、评审隔离规则以 `WORKFLOW §5`、预算规则以 `WORKFLOW §4` 为单一权威，`ADAPTERS.md`/`docs/CONTEXT.md`/`docs/ZCODE.md` 改为链接与适配说明，文档契约测试同步。STD-6：移除未文档化 `workflow_version`/`parent_requirement` 别名、未用 `security_or_data` 返回字段与测试未用选项。STD-7 模块拆分本轮不做：`workflow.py`/`evidence.py` 拆分涉及安装白名单、跨模块导入与 v2 A 闸门稳定面，风险高于本轮 P3 收益，留待下次该面变更时评估。新增并更新 `tests/test_merge_gate.py` 正反例及文档契约测试。

## 0.6.3 — 2026-12-13

- 技能触发描述改进（B 方案：先试软触发，不碰硬钩子）。agent-team-workbench 的 #83/#84 两张工单全程 0 次触发本技能；核实结论是 ZCode 的 skill 触发只靠模型读 frontmatter 的 name、description（截约 250 字）、when_to_use 后自行调用 Skill 工具，没有自动注入，而原 description 只覆盖「用户直说帮我修 / 加一个 / 接着做」，没有覆盖「协调者或系统派发的工单、PR 回修」这个真实场景，且缺 when_to_use 字段。本版只改 `SKILL.md` frontmatter：重写 `description`，触发点扩到「无论用户直说，还是协调者或系统派发的工单、PR 回修」；新增 `when_to_use` 字段列出改代码类任务与来源。正文（WORKFLOW.md 等链接与全部段落）和其它 frontmatter 字段未动，不格式化整文件。无行为变化，触发率是否提高待 #83/#84 类场景实测。
- 规则文件 `scripts/workflow_rules.json` 未动，规则 hash 不变（前 12 位仍是 `a0f9a2f40e4d`），在途台账不受影响。测试 147 项全绿。安装副本内容变化（本机 zcode / codex / claude 三份，另加 tencent-vm 的 zcode 一份），按安装纪律递增补丁版重装。

## 0.6.2 — 2026-12-06

- 纯文档变化（0.6.1 发布后 retro 的三个指针，另加一条证据日志免管道的正向表述），`docs/EXECUTION.md` 四处：①「原始条件与逐项观测」节的 numbers 段加一句——evidence 与 numbers 的 source 只引稳定文件（回执、封存日志、事件文件），不引用随后续登记重写的活文件（如台账本身），否则验收一登记就过期；②评审段的派发处加一句——两轴评审的派发以登记在案且全部 pass 的验收为前提，交付树或验收登记变化会使已通过的评审回到待验证，复审绑定新树与最新验收；③评审段通过轮触顶三条之后加一小段——发版类任务的推荐顺序：版本记录主体（评审结果行留待补记）→ 重装本地副本 → 验收登记 → 两轴评审 → 干净轮后补记评审结果（属同版内容变化，按安装纪律递增版本并重装）→ 验收与评审在新树上复审收口，补记引起的复审是树级失效的后果，不是重开建议项循环；④「记录执行与阶段出口」节加一句正向表述——命令输出直接重定向落盘（`>> 日志 2>&1`），退出码单独回显进日志，不经 tee 转手。无行为变化。
- 规则文件 `scripts/workflow_rules.json` 未动，规则 hash 不变（前 12 位仍是 `a0f9a2f40e4d`），在途台账不受影响。测试 147 项全绿。安装副本内容变化，按安装纪律递增补丁版重装三份（重装由主会话执行）。

## 0.6.1 — 2026-12-06

- 评审后的修复、评审轮的派发留痕和评测口径按 ADR-0003（`docs/adr/0003`）落地。起因是 iteration-6 在 0.5.2 上重跑 A 的记录：收口 VERIFIED、盲评 8/8，用量 3.14 亿 token、是参考线 1 亿的 3.1 倍，过线占比 83%；按票换新在实施段成立（26 个子上下文里 25 个的读数峰值在 15 万以内，只占总量 7%），其余用量落在规则没有覆盖的地方——两轴评审实际跑了 5 轮、只有第 5 轮登记，第 2 轮两轴已 pass 且必要项为零，Spec 轴当轮的建议项里有评审者实跑出的库首写竞态（负载下 60 次失败 9 次）；评审后的修复和文档成文留在主会话，主会话在评审段的读数 41 万到 75 万，151 次请求花掉 8,910 万。证据在本地评测工作区，不入库。决定：一轮评审的修复是一张修复票，由一个新的子上下文执行，主会话只决定采纳哪些发现并写进票；评审者保留做实验的深度，机械复算改抽查；评审轮在派发时留痕，结果只有登记通过、登记失败、写明理由的作废三种；必要项的判定标准写进评审输入——让交付物的陈述为假、规定步骤照做会失败或丢数据、让验收报告失真的发现归必要项，即使它不直接违反原始条件，verdict 为 pass 的报告里不能有必要项；事实核验按轮换新，交付树不变、只有验收文字更正时才由原 reviewer 核对增量；评测按上下文使用判定，每次记每个会话的读数峰值、过线占比、总 token 三个数，通过分数线等下一次带上这些改动的评测有数再定，此前 A 1 亿、B 0.6 亿只作参考线；ADR-0001 的目标句（成本目标与 A 1 亿、B 0.6 亿两句）加注修订：目标是合理使用上下文，token 总量是它的观测值，该文的决定本身不变。
- 规则文本与 ADR 同步（纯文档票）。`docs/CONTEXT.md`：分工段加修复票（决定留在主会话，修复出去）；按票换新段加「评审与事实核验同样按轮换新」和验收文字更正的例外；小交接段加子上下文报结前自取读数、交给 `stage-complete` 的 `--child-cost`；换新阈值的偏离处置改为记完偏离就把读评审原文、评审后的修复、长文档成文三类工作派给子上下文。`ADAPTERS.md`：implement / implement-spec 适配行加修复票规则；「评审输入」段改写——评审者保留实验深度、机械复算改抽查（评审者自己写代码从原始样本复算几项，不重跑执行方的检查脚本）、必要项判定标准、派发即留痕。`WORKFLOW.md` §5.5 同步抽查口径。`GLOSSARY.md` 新增「修复票」「派发」「合理使用上下文」「过线」「过线占比」「参考线」六个词条，改写「成本上限」（分数线未定之前只有参考线）。
- issue #5、#6 的修复（0.5.1 后续事项 F1、F2 立项）。#5：已通过的两轴评审阶段重放它的现有回执（本次提交的回执路径集合与阶段现有回执相同）任何时候都直接拒绝，不记轮、不改状态、不消耗 attempt、台账逐字节不变；原先未触顶时重放同一回执会把 `completions` 每次 +1，使之后的真实复审提前触顶；拒绝发生在触顶检查之前且不落盘。#6：触顶后的两种恢复分开——因失败轮耗尽受阻的恢复每个阶段只允许一次（`resume_cycles` 只计这一种），触顶后的恢复不设次数、每次都要 owner 的指令（issue #6 留给 owner 的一处，按本地优化清单的建议定为不设上限）；原先再触顶的报错写恢复凭 owner 指令，而 `stage-resume` 已被单次周期拒绝，指令无法登记。`docs/EXECUTION.md` 两条同步。
- 评审轮的派发留痕与条数登记。`review-input` 每次派发在记录锁内于该阶段的 `review_rounds` 追加一条（评审身份与时间，结果先为空），stdout 仍只打印返回的 JSON 对象、轮次信息打到 stderr；上一轮还没有结果时不发下一轮的输入——身份相同则照常打印对象并提示在等结果，身份不同则拒绝，先登记上一轮的结果或作废它。每个评审轮三种结果：`stage-complete` 成功登记为 passed；报告绑定当前输入、reviewer_id 一致而 verdict 为 fail 的完成登记为 failed；`review-input --void-reason <理由>` 作废并记下理由与时间。reviewer 报告的 findings 每条 severity 取 blocking（必要项）或 suggestion（建议项），两种条数随结果一起登记；verdict 为 pass 而带必要项的完成被拒绝。`next` 视图补每阶段的轮次计数与干净轮一行。实施判断项两条，主会话核验通过：触顶拒绝会留下没有结果的悬空轮，恢复后的首次派发须先作废它（两个既有触顶恢复测试补 `--void-reason` 步骤，原断言不变）；干净轮判定把「通过但无 findings 列表」按必要项为零处理（pass verdict 本身主张无未清必要项）。
- `stage-complete --child-cost`。派出子上下文的全路径阶段另带 `--child-cost <json文件>`（可重复），每个子上下文一份它自己的成本文件；台账取其中 `last_request` 读数的最大值，记为本阶段 `costs` 最新一条的 `child_peak`，形状与校验同 `last_request`、basis 记来源，全部读不到时写 unavailable、不估数。子上下文侧用法（报结前自取读数、落仓外证据目录）落 `docs/ZCODE.md`「上下文读数」一节。
- 台账 help 补全并有守卫测试。台账 CLI（经 `scripts/evidence.py` 入口实跑清点）的 5 个子命令、54 个业务选项全部有说明（单清点 `scripts/evidence.py` 自身为 6 个子命令、16 个业务选项；stage-receipt 的 17 个选项为实数），参数语义以 help 为准，`docs/TOOLS.md` 同步；删除 main 级 `--help` 的通用 fallback（保留它会继续显示本次要修的通用文案），无命令行为变化；新增 `tests/test_cli_help.py` 两项守卫测试，遍历 argparse 对象锁住缺口。
- 规则文件 `scripts/workflow_rules.json` 未动，规则 hash 不变（前 12 位仍是 `a0f9a2f40e4d`），在途台账不受影响。台账多了一类记录（评审轮的派发记录）和一个可选成本键（`child_peak`）；旧台账没有派发记录，照旧可以完成评审阶段。
- 基线与测试：基线是 0.5.2 的 124 项，本版之后 147 项，全绿（新增 23 项：#5/#6 修复 7、派发留痕与条数 9、`--child-cost` 5、help 守卫 2）。代码票走 TDD 先红后绿；`--child-cost` 的五项测试中首测先红（参数原本不存在）、其余四项实现后首跑即绿，偏离已记录；规则文本票纯文档。
- 本次实施走台账：从 preflight 起按全路径推进，阶段、回执与读数记在本地工作区的证据目录，不入库。
- 两轴评审（第 1 轮）绑定交付树 `42fee52` 与验收 observations-2。Standards 轴：verdict pass，必要项（blocking）0，建议项（suggestion）3——①ADR-0003 新写句指称 1 亿的数时用了「参考线」词条的 Avoid 词，应与该词条口径一致；②ADR-0003 末行对本地优化清单的称呼用了「后续事项」词条的 Avoid 词；③`--child-cost` 的五项测试只有首测先红，其余四项缺先红记录。Spec 轴：verdict pass，必要项 0，建议项 2——①「5 个子命令、54 个业务选项」的口径：整个台账 CLI 经 evidence.py 入口实测恰为 5 + 54，`scripts/evidence.py` 自身清点为 6 + 16，本版已按它更正前文写法；②评审结果行待补，即本条。两轴在同一棵交付树 `42fee52` 上必要项均为零，按 ADR-0002（`docs/adr/0002`）是登记在案的干净轮；建议项里本版未处理的逐条列进后面的后续事项。补记之后的最终树复审记在台账与本地证据目录。
- 后续事项（本版未做）：iteration-6 复盘报告留下的候选 5、7、8、9；issue #7、#8；本轮 Standards 轴评审的 3 条建议项——①ADR-0003 新写句指称 1 亿的数时改用「参考线」口径；②ADR-0003 末行对本地优化清单的称呼避开「后续事项」词条的 Avoid 词；③`--child-cost` 五项测试中其余四项补先红记录。安装：发运文件数不变（25 个）。本版先以 0.6.0 在本地重装三份；之后两轴评审结果的补记属于同版内容变化，按安装纪律（同版本内容变化须递增版本）改为 0.6.1 重装；0.6.0 未发布。

## 0.5.2 — 2026-12-03

- 首次推送前的检查发现历史里有两个真实的 session id：读数命令的首个提交在测试夹具里用了本机一个主会话和一个子上下文的 id（`f16c148`），评审修复时已换成合成 id（`e58a0e6`），最终树是干净的。推送前重写历史：把首个提交里的两处 id 换成后来使用的同一组合成 id，之后的 15 个提交原样重放；重写后的最终树与重写前逐字节相同，提交标题、作者和作者日期不变，只有提交 hash 变了。本条同时把 0.5.0、0.5.1 两节里引用的三个 hash 更新为重写后的值：`45757ee` → `8647500`，`b50c4a5` → `cb7c10c`，`fcae90a` → `371c5e8`；三个旧 hash 只存在于重写前的本地历史。纯版本记录变化，无行为变化，无规则 hash 变化；124 项测试全绿。安装副本内容变化，递增补丁版重装三份。

## 0.5.1 — 2026-12-03

- 更正 0.5.0 条目的两处陈述，0.5.0 条目原文不动。两处的事实由主会话一手核实，本条写前重跑了核对命令，计数相同。①0.5.0 写「项目同级没有 `.personal-coding-evidence/` 目录」，不实。`~/Documents/doc/project/.personal-coding-evidence/` 存在，里面有 3 个条目（`2026-11-18`、`2026-11-21-execution-line`、`2026-11-22-issue-closeout`），其中 1 份带 `rules_hash` 的台账：`2026-11-21-execution-line/task.json`，状态 VERIFIED，规则 hash 前缀 `7b6f05f8d3bd`，早于 0.4.28（`82bb1f7` 引入，到 0.4.28 的 `ce1a979` 才换成 `bbeb945ba0be`）。另两个条目没有这样的台账：`2026-11-18/task.json` 是没有 `rules_hash` 的旧形状，`2026-11-22-issue-closeout` 没有 task.json。0.5.0「真实台账没有在途」的结论不变，多出来的这一份是 VERIFIED。②0.5.0 写「`complete()` 的默认夹具覆盖 75 处，直接调用 27 处逐一补」，口径不完整。0.4.28（`fb0627a`）的测试里 `stage-complete` 共 104 处调用：75 处经 `complete()`（`tests/test_workflow.py` 72 处，`tests/test_zcode_hook.py` 3 处，后者以别名复用同一个 helper），29 处直接调用（`tests/test_workflow.py` 27、`tests/test_zcode_hook.py` 1、`tests/test_install.py` 1）。改后：`complete()` 里那一行 `stage-complete` 带默认夹具 `self.cost`，覆盖前 75 处；直接调用里 27 处补带 `--cost`（25、1、1），另 2 处原本就带（都在 `test_stage_complete_records_declared_costs_and_rejects_malformed_ones` 里）。既有调用改后全部带 `--cost`，这一点不变。
- 第二轮两轴评审。第一轮绑在 `8647500`，之后又进了 11 个提交（8 个文件，+289/−108），不在它的覆盖内，所以在最终树 `371c5e8` 上全量复审（`fb0627a...fcae90a`），Standards 轴与 Spec 轴各一个新的子上下文。两轴的结论都是 `verdict: pass`，必要项为零；按 ADR-0002（`docs/adr/0002`）这是第一个干净轮，评审到此为止。建议项共 13 条（Standards 轴 8 条、Spec 轴 5 条）：Spec 轴的 F3 在下一条披露，F4 就是上面的更正②，其余 11 条记入后面的后续事项。本次实施不走台账，两轮评审都没有登记回执。
- 披露 0.5.0 条目没有写出来的两处文档改动，都是第二轮 Spec 轴评审 (b) 指出的。①close 阶段的 `main_total`、`child_total`：0.4.28 写「close 阶段按来源分别记录 `last_request`、`main_total`、`child_total`」，0.5.0 改成「在 `last_request` 之外另按来源记录可选的 `main_total`、`child_total`」（`docs/EXECUTION.md` 阶段成本一段，提交 `9342fa1`）。交接文件第 4 项对成本一节只要求「全路径阶段 `stage-complete` 必须带 `last_request`，读不到写 unavailable」，没有要求放宽这两个字段。判断（Spec 轴）：与代码一致，成本校验只强制 `last_request`，这两个字段出现时才校验形状；属未要求的放宽。②`docs/EXECUTION.md` 评审一段：0.4.28 只在「原 reviewer 无法继续」时要求另请独立 reviewer 对完整材料重审，并写 `scope: full` 与 `replacement_reason`；0.5.0 加上「按评审输入每轮用新上下文的规则由新的子上下文重审时」走同一路径（提交 `cb7c10c`）。交接文件第 3 项只写了补「每轮用新上下文」。判断（Spec 轴）：这是「每轮用新上下文」的连带改写，成立，但 0.5.0 条目未披露。
- 后续事项（本版未做）：按 ADR-0002，建议项不在收到它的任务里修，留到后续任务修复，因此不触发复审。第二轮评审的 13 条建议项里，本版没有处理的 11 条如下，按评审员口径，行号以 `371c5e8` 为准：先是通过轮上限的两条，再是 Standards 轴的 8 条，最后是 F5。
  - F1 `scripts/workflow.py:531-534`、`docs/EXECUTION.md:125`「重放同一回执不是新的评审轮」。事实：只在触顶时成立。未触顶时重放同一回执，`completions` 每次 +1（评审员实跑 1 轮记成 3），之后的真实复审提前触顶。判断：违背 GLOSSARY「评审轮：对一个固定的交付树完成一次独立评审并登记回执」。
  - F2 `scripts/workflow.py:536`、`docs/EXECUTION.md:127`。事实：凭修复恢复过的阶段再触顶，报错仍写 resume only on the owner instruction，而 `stage-resume` 已被单次周期拒绝（评审员实跑）；ADR-0002 第 14 行「恢复要有 owner 的指令，台账记下理由」在这个顺序下无法登记。判断：符合「只恢复一次」，提示与文档应点明。
  - Standards 1 GLOSSARY：改名止于测试。`scripts/zcode_reading.py` 的 `SUBAGENT`、`SUBAGENT_TURN`、`subagent_request`、`kind='subagent'` 与 basis 文案仍是避免用词，`docs/ZCODE.md` 照引；同一概念成了三个名字（子上下文 / `child` / `subagent`）。宿主字面量须保留，本仓自取的名字可改为 `child`。
  - Standards 2 Duplicated Code：`scripts/workflow.py:535-541` 与 `:567-576` 同形（status、last_error、attempt_history、任务状态、save、raise），差异只是不增 `attempts`、多一个 `blocked_by`。
  - Standards 3 Mysterious Name：`scripts/zcode_reading.py` 的 `Source.record`（`:40`）是描述而非记录；`selected`（`:119`）实为解析后选取；`MAIN_TURN`、`SUBAGENT_TURN`（`:99-100`）两个 callable 用了常量名。
  - Standards 4 位置元组加 `None` 占位只剩两处：`main()`（`scripts/zcode_reading.py:199-222`）和测试表（`tests/test_zcode_reading.py:145-150,277-280`）。
  - Standards 5 Repeated Switches：`scripts/workflow.py:419` 仍写字面量 `('standards', 'spec-review')`，与 `:245,558` 新用的 `REVIEW_AXES` 并存。
  - Standards 6 断言偏弱：`tests/test_workflow.py:1066` 的 `assertIn('3', …)` 近乎恒真；`:1193` 靠拆 argparse help 文本取值，脆。
  - Standards 7 合成夹具：id 已合成，数字仍是本机实测拆分（`tests/test_zcode_reading.py:357-359` 的 11705/102656，即 `docs/ZCODE.md:47` 公布的那次读数）。不泄露身份，不构成 session evidence，建议取整。
  - Standards 8 既有边角：`scripts/workflow.py:483` 顶层 `basis` 经 `str()` 放行 `null`，而 `:470-472` 要求 str；可与 0.5.0 后续事项②（顶层 `tokens: NaN`）并记。
  - F5 `docs/ZCODE.md:52-53`「`stage-complete` 不保留：`session`、`kind`…」漏了读不到时的 `reason`（实跑确认被丢弃）。
- 本版只改 `CHANGELOG.md` 与 `VERSION`，无行为变化，不动 `workflow_rules.json`、无规则 hash 变化、无新测试；124 项既有测试全绿。安装副本内容变化，递增补丁版重装三份。

## 0.5.0 — 2026-12-03

- 会话结构按 ADR-0001（`docs/adr/0001`）落地。起因是 iteration-5 的用量记录：两个全路径任务各花掉 1.92 亿和 1.65 亿 token，主会话在第 24 到 29 次请求越过 15 万，此后花掉 98% 以上的输入；证据在本地评测工作区，不入库。`docs/CONTEXT.md` 按新结构重写（分工、按票换新、小交接、换新阈值、上下文读数、压缩、落盘与回传），改掉三处旧口径：「继续：零成本零损失」改为主会话常驻、只留决定和指针，做事的上下文按票换新；「不得主动触发压缩」改为压缩只在两处兜底（思考阶段的主会话接近换新阈值；宿主没有新 agent 可用）；「委派不省总 token」连同「委派的成本」一节删去。配套：`WORKFLOW.md` §7 去掉与 CONTEXT.md 重复的括号，只留链接；`docs/EXECUTION.md` 拆票段加「票按装进一个新窗口定大小」，成本段改为全路径阶段 `stage-complete` 必带 `last_request` 并补完整的成本文件示例。判断项：`ADAPTERS.md` implement / implement-spec 行的「已批票多于一张」门槛与「阈值待成本记录校准」不在交接文件的清单里，但与 ADR-0001「改代码走实施子上下文」直接矛盾，一并对齐。ADR-0001 的成本目标（降到原来的两到四成）是建模值，本版未实测。
- 评审循环按 ADR-0002（`docs/adr/0002`）落地。起因在同一批记录里：A 的两轴评审各跑 5 轮，10 份结论里只有 Spec 第 1 轮有 1 条必要项，第 2 轮及以后花掉 A 的 39%；证据同上，不入库。`ADAPTERS.md`「评审输入」：余量充足时复审止于第一个干净轮（两轴都 pass 且必要项为零），取代原「多轮评审至无必要发现」；每轮用新上下文；建议项记为后续事项、留到后续任务修复，因此不触发复审。`docs/EXECUTION.md`：评审段写通过轮上限、触顶后的恢复规则和 `completion_history`；事实核验的回执以被核验的文档为输入，输入改了才重跑；后续事项段写建议项经 `finish --follow-ups` 登记的方式。修复必要项之后的复审保持全量，WORKFLOW §5.7 不变。
- 台账（`scripts/workflow.py`）三处行为。①`stage-complete` 必带 `--cost`，其中的 `last_request` 是上下文读数，形状只有两种：`{"tokens": 非负整数, "basis": 非空字符串}`，或读不到时写 `{"basis": "unavailable"}`（不带 `tokens`）；`last_request`、`main_total`、`child_total` 共用，顶层 `basis` 仍必填。缺 `--cost` 或缺 `last_request` 的完成在检查回执之前被拒绝，不消耗 attempt。②两轴评审阶段（`standards`、`spec-review`）的通过轮最多 3 轮，数字在 `scripts/workflow_rules.json` 的顶层键 `max_review_rounds`，台账按 `completions` 计；失败轮沿用 `max_attempts`。记满后再完成：阶段未通过时阶段记 `blocked`、任务记 `BLOCKED`，留 `blocked_by: review_round_cap`；阶段已通过时只拒绝，状态、`attempts`、回执和 `completions` 都不变（重放同一回执不算新的评审轮）。③触顶后凭 owner 的指令用 `stage-resume` 恢复：`--reason` 引用该指令，`--proof` 放指令原文的落盘文件或指针；台账只记录、不验证；每个阶段只恢复一次。只有带 `blocked_by: review_round_cap` 的恢复把旧通过轮从 `completions` 挪进 `completion_history`、从零计数，因失败轮受阻的恢复保持原计数。②③各有一处是两轴评审后的收窄：已通过的阶段原先会被重放的完成翻成 blocked；任何恢复原先都会清零计数，能绕过 owner 指令。判断项三条：上限的数字放规则源的顶层键而不是 facts.json 或代码常量（ADR-0002 把它定为规则）；上限只作用于两轴评审阶段，ADR-0002 第 14 行写的「每个评审阶段」落地偏窄——`visual-review` 的修复轮另按 VISUAL.md，事实核验的重复由文档规则处理；该行末句「这是规则，不是技术拦截」指代不明，按「上限由台账检查，引用 owner 指令只记录不验证」落地。
- 新增读数命令 `scripts/zcode_reading.py`（只读、仅标准库、ZCode 专用），读当前会话最近一次请求的上下文大小，供 `stage-complete --cost` 的 `last_request` 使用。会话识别：`--session` 优先；缺省时从本进程向上查 Bash 启动参数里 `bash-startup/<会话id>/` 的 id，识别不到时退出码 2；主会话与子上下文上都实测通过（2026-12-02）。读取顺序：主会话读 `~/.zcode/cli/rollout/model-io-<id>.jsonl` 最后一条 `querySource` 为 `main_turn` 的 `response.usage.inputTokens`，它是未命中缓存与命中缓存的输入之和；子上下文先读 transcript 最后一条 `model_complete` 的 `payload.usage.inputTokens`（`turn_complete` 的整轮累加不取），没有 transcript 时退回读它自己的 model-io 记录。加退回的原因：交接文件写的是「子上下文读 transcript」，而 transcript 在子上下文结束后才写出，运行中的子上下文目录里只有 `metadata.json`，报读数时它还在运行。`--json` 输出的对象本身就是合法的 `--cost` 文件，读到与读不到两种都是；读不到时不估数。宿主记录的格式没有文档约定，以上路径和字段是 2026-12-02 在 ZCode 3.8.1 上核对的；真实文件复核（只读，只比数字）三组一致：运行中的子上下文退回 model-io，命令 115008 = 手工解析 115008；已结束的子上下文读 transcript，命令 146606 = 手工解析 146606，另一份 87716 = 87716。限制：rollout 目录只留最近 3 个文件、单文件 64 MiB，多个会话并行时本会话的文件可能已被轮转删掉，这时读不到。判断项：不按「最新文件」猜当前会话——交接文件写的两个来源在并发下都读不到自己，改为自动识别会话并加退回。文档落在 `docs/ZCODE.md` 新增的「上下文读数」一节，`docs/COMPATIBILITY.md`、`docs/TOOLS.md` 各补一句。
- 规则 hash 变化（`workflow_rules.json` 增顶层键 `max_review_rounds`）：前 12 位 `bbeb945ba0be` → `a0f9a2f40e4d`。台账核查（2026-12-02 22:40；2026-12-03 复核，在途数不变）：状态目录 `~/.local/state/personal-coding/` 与 `~/.zcode/pc-evidence/` 下的真实台账全部 VERIFIED，没有在途，项目同级没有 `.personal-coding-evidence/` 目录；评测工作区 `~/.zcode/skills/personal-coding-workspace/` 里，带 0.4.28 规则 hash 的在途台账 2 份（iteration-4），带更早规则 hash 的在途 10 份。台账不自动迁移：在途的用 ≤0.4.28 收尾，或另建计划。
- 基线、实施与测试。基线：`main`（`fb0627a`）上 91 项测试挂 1 项，`tests/test_components_manifest.py::test_slash_invocations_in_docs_are_registered`，原因是 `docs/adr/0001` 第 31 行写了带反引号的 /compact、/clear——清单测试拒绝 `*.md` 里带反引号、又不在 `docs/COMPONENTS.md` 里的斜杠命令；交接文件写的是现有 91 项保持全过。修法只去掉反引号（`8abc031`），ADR 的决定内容未动。实施按 ADR-0001 的做法：会话结构文档、评审循环文档、台账代码、读数命令四张票并行，各由一个新的子上下文在各自的 worktree 里做；读数命令补口（运行中的子上下文、输出即成本文件）、评审修复和本条的版本记录各再用一个新的子上下文。两轴评审在 `8647500` 上做，Standards 轴与 Spec 轴各一个新子上下文：Standards 轴硬性 2 条（测试名用了词表的避免用词、夹具里是真实 session id），另有判断项；Spec 轴无缺失，3 条疑点（已通过的阶段被重放翻成 blocked、任何恢复都清零计数、`basis` 没写是否含缓存输入）。全部在评审修复里处理；「`workflow.py` 两处登记失败的代码形状合并」一条判断项未采纳，两处语义不同。最终 124 项全绿：91 项基线 + 台账 12 项（实施时 9 项、评审修复后 3 项）+ 读数命令 21 项（实施与补口时 19 项、评审后 2 项跨脚本测试：读数命令的 `--json` 输出直接当 `stage-complete` 的 `--cost` 文件）。既有测试的 `stage-complete` 调用补带 `--cost`（`complete()` 的默认夹具覆盖 75 处，直接调用 27 处逐一补），测试数不变。票面与笔记归档在 `~/.local/state/personal-coding/personal-coding-workflow/release-0.5.0/`，不入库。
- 后续事项（本版未做）：①ADR-0002 第 14 行两处措辞与落地不一致（「每个评审阶段」；「超了阶段记 BLOCKED」未区分已通过与未通过），是否修订 ADR 由 owner 定；②顶层 `tokens: NaN` 能过成本校验，是既有边角；③缺 `--cost` 的报错只给出读数的 unavailable 形状，容易被当成整个文件，文档已给完整示例；④建议项的登记通常没有 `ticket` 或 `operation_id`，`finish` 会把它列为 untracked，是既有行为、ADR-0002 已知；⑤更耐久的读数来源候选是 `~/.zcode/cli/db/db.sqlite` 的 `model_usage` 表，逐请求记录用量、不受 3 个文件的限制（2026-12-02 只读核实，未使用）；⑥子上下文的 transcript 存在但没有合格记录时，不退回 model-io。交接文件列为不做的四项未动，owner 已定重跑后再议：清理历史规则、hook 硬拦截、「运行中的 token 预算」、台账强制登记建议项。安装：`scripts/install.py` 的 `FILES` 增 `scripts/zcode_reading.py`，发运 25 个文件（0.4.28 为 24 个）；安装副本内容变化，版本升到次版本 0.5.0，重装三份。

## 0.4.28 — 2026-11-24

- 时点规则进阶段表（规则 hash 变化）：构建阶段 implement / document / visual-build 的通过依据补「首版最小可收口快照已落盘（报告骨架、已有证据指针、未验项声明）」；两轴评审阶段 standards / spec-review 补「深度随通道余量定并披露，取不到独立上下文不得判通过」；同为独立阶段的 fact-review / visual-review 补同一句独立性判据。缺口事实：SKILL.md 第一步读 WORKFLOW.md，此后没有重读步骤；每个阶段固定可见的只有 `plan` / `next` / `stage-complete` 打出的阶段表和当前组件原文。0.4.26 把三条时点规则写进 WORKFLOW §5.4/§5.5，而全文件唯一的重读时点（finish 后、交付前）晚于三者起作用的时点（构建阶段通过、评审开始、finish 决定）。实测（合成 fixture、CLI 层，证据在本地评测工作区 iteration-4/evidence/）：0.4.27 与本版跑同一命令序列，`stage-complete --stage document` 的输出里本版带出上述判据、0.4.27 没有；新增 4 项回归测试锁定七行判据，91 项全绿。这只证明判据出现在表里，agent 是否据此行动由真实会话另测。规则 hash 变化：在途台账须用旧版收尾或另建计划（2026-11-24 核查状态目录下 3 份真实台账均 VERIFIED，无在途受影响；iteration-3 留有补审移交包的三个评测 run 需用 ≤0.4.27 收尾）。
- WORKFLOW §5.4/§5.5 按执行时点归位：§5.5 长度较 0.4.26 减少约四成，通道分档只留指针；分档规则（余量充足时多轮至无必要发现 / 通道紧张时每轴一轮独立评审加关键数字机械重算并在收口披露减深 / 取不到独立上下文即停止消耗、落快照、不判通过）移入 ADAPTERS「评审输入」。§5.4 长度基本不变，内容改两处：去掉日期证据括注（证据在版本记录里），时序写明为构建阶段 `stage-complete` 之前落快照，与规则里「快照已落盘是通过依据」一致（两轴评审指出原先「一完成就落」与通过依据时序相反）。
- 修正 0.4.26 降级收口规则的歧义（复核 iteration-3 台账发现）：0.4.26 写「未闭合维度可由机械证据独立闭合的，允许带降级披露收 VERIFIED」，可读成检查全绿即可替代独立评审，与 SPEC 第 3 条（required independent review remains unmet if unavailable）和 ZCODE 独立性分级冲突。实证：B-with-3 的「降级披露 VERIFIED」是给同代理第二遍自查登记了 `independent: True`（reviewer_id 即 `self-second-pass-standards` / `self-second-pass-spec`，其报告自述「独立性声明不是验证」）；同版本的 A-with-3、B-with-2 面对同样情况未这样登记，停在未完成。本版写明口径（EXECUTION 回执段，ADAPTERS 评审输入与 ZCODE 独立性分级指向它）：同代理第二遍自查不是独立上下文，不加 `--independent`，只作补充并注明受限；取不到独立上下文时以 degraded 回执记录限制并提交，评审阶段不判通过，预算耗尽后任务收 BLOCKED——任务置 BLOCKED 只有这一条路径（stage-complete 失败达 max_attempts），不会自动发生。工具层未加拦截：`independent` 仍是声明字段，校验查标志、reviewer_id 非空、两轴 reviewer_id 不同及评审报告与回执身份一致，不判断 reviewer 是否另一上下文，误登记只能靠回查原始执行记录发现。
- 无脚本逻辑变化；安装副本内容变化，递增补丁版重装三份。

## 0.4.27 — 2026-11-23

- 修正 0.4.26 条目④节号误标：轻量路径提交前复判锚落在 WORKFLOW §1 轻量判据段（原 :34），非 §5.1——两轴独立评审中 Standards 轴对照实际 diff 抓出（0.4.26 交付后 code-review）。纯 CHANGELOG 修正，无行为变化，87 项既有测试全绿。安装副本内容变化，递增补丁版重装三份。

## 0.4.26 — 2026-11-23

- 评审驱动四处文档改进（证据：2026-11-22/23 iteration-3 执行评测 12 run + 12 盲评 grader，详见本地评测工作区 REPORT-iteration-3，两轮 ask-matt 把关 + codex 提案对账后收敛；codex 提案中「收口成本三字段」撤销——EXECUTION 阶段成本节已逐字存在，再写即重复立规）：①WORKFLOW §5.5 补评审通道按余量分档——独立评审依赖的外部 CLI / 子上下文额度，足够→全深度多轮、紧张→单轮评审+机械重算兜底、枯竭→立即落最小可收口快照并按 BLOCKED 收口（实测 with 臂 6 个评审 run 中 5 个遇通道配额故障，「烧尽后截断」变「分档降级」）；②§5.5 补降级收口条件规则——未闭合维度可由机械证据独立闭合（确定性检查全绿、关键数字可重算、行为可直接观测）才允许带降级披露收 VERIFIED，未闭合维度正是独立评审覆盖的语义/设计/跨文件判断时保持 BLOCKED（同版本实测相反 finish 决定：0.4.25 降级披露 VERIFIED vs 阻塞并存、0.4.10 拒授 vs 放行并存，裁量收窄成任务风险面 × 证据形态）；③§5.4 快照硬触发点前移——implement 类阶段完成即落首版快照，不再等到最后一个高成本门前（B-with-1 唯一零留痕失效死于 implement 后、interaction-verify 前，原锚点覆盖不到）；④WORKFLOW §1 轻量路径补提交前复判锚——本地提交前以实际 diff 固定复核四条硬判据，失守在提交前升级。
- 执行说明三处补口（同一 iteration-3 + 2026-11-22 多票会话复盘证据）：⑤EXECUTION 建立计划节补 handoff→多票批次 facts 入口——handoff 接手多票收尾时按票清单生成单份批次 facts 再进 CONTEXT.md 默认编排，handoff 不是免账凭证（grep 证实此前无入口路径，4 票实测会话整体绕开台账）；⑥终树归属补多票一句——每票 run 检查以其自身 worktree 的 tree_before/after 归属，评审树＝检查树＝该票提交树，票间无需 stash（窄口径，不另立新规）；⑦副作用对账节补远程删除/清理类操作入显式授权档——发现待清理资源记观察不顺手删，授权缺失只挂起对应动作其余继续。
- BENCHMARK 补一句：采样后修改验收阈值须留修订记录并触发同协议正式复测，不得以既有样本事后追认新阈值。
- 纯文档，不动 workflow_rules.json、无规则 hash 变化、无新测试；87 项既有测试全绿。安装副本内容变化，递增补丁版重装三份。

## 0.4.25 — 2026-11-22

- 两轴评审报告绑定终树、验收和原始条件，相同代码树上的验收增量由原评审员复核。
- 受管 ZCode 交付核对 finish 后的完整工作流读取。计划说明覆盖既有设计反转的独立事实核验。
- 记录延期事项、支持凭证补录已执行操作，并分开统计末次请求、主会话累计和子上下文成本。

## 0.4.24 — 2026-11-22

- 评审驱动两处文档改进（缺口事实：2026-11-22 agent-team-workbench issue-closeout 会话复盘——4 票（#56/#57/#47/#12）108 分钟 292 调用仅 2 条人类输入全程自主；产出合格（8 提交三道门全绿、devbox 部署 + 真模型探针验证、收口报告数字与封存日志一致、push/关票正确停批），但 evidence.py 零调用、组件路由整层跳过、两轴评审未发生且未记受限。逐层定位：①WORKFLOW §5.5 义务文本在会话约 1/8 进程处即随宿主压缩离开请求上下文（关键词扫描：call 37 后全消失），评审到期时点在进程末尾，义务已不在场，292 调用零提及——写在被读过的文件里不保证到执行时点仍在上下文；②会话 33 次 Read 含 WORKFLOW/ROUTING/EXECUTION/TOOLS 而不含 CONTEXT.md，0.4.22 落地的多票默认编排从未被加载，4 票全程主线程单窗 Riding 至 26 万+ token（含次晨续跑实测读数）——批量入口无 facts 形状示例，agent 无形状可循即整体绕开台账。把关修订两则：初判「台账零采用」错误——11-18 与 11-21 各有 task.json，11-21 单任务 23 conditions 14 阶段 VERIFIED，台账在单票场景已可用，缺口只在批量形状；初判「多票编排待决策」错误——CONTEXT.md 策略 4 已是默认，缺的是入口指路而非规则本体。旁证：次晨同会话按既有义务补两轴评审，两独立子上下文（transcript 在案）各抓 1 个被采纳缺陷，一轴一条，验证评审义务价值与两轴分离形态）：①WORKFLOW §5.5 末补交付前重读锚——全路径任务最终树固定后、首个提交或对外交付动作前重读本条再执行，防止宿主压缩使义务在到期时点离场；②EXECUTION 建立计划节补多票批量形状——单份 facts 承载整批（goal 写批次范围、conditions 按票前缀分组、异构票 facts 取并集并注混合依据、finish 按全部条件收口），并显式指向 CONTEXT.md 多票默认编排，使批量入口自带编排指路。纯文档，不动 workflow_rules.json、无规则 hash 变化、无新测试；83 项既有测试全绿。安装副本内容变化，递增补丁版重装三份。

## 0.4.23 — 2026-11-21

- 修正 0.4.22 初版成本口径表述（2026-11-21 ask-matt 把关发现）：初版写「主会话读数向用户索取——agent 无工具可读」不符合事实，agent 可自读宿主留存的当前会话逐调用 usage 末值（如 ZCode model-io 记录，本仓 2026-11-21 评审实测即以此还原会话大小），「问用户」应是从回而非主路径。改为：主会话读数优先 agent 自读（basis 如「ZCode model-io 末值」，会话身份取 host.session_id 或最新文件），无留存、路径失效或口径不明时向用户索取界面读数（basis「用户会话读数」）——与子上下文 transcript 汇总同源。安装器同版本内容变更拦截（Same-version content changed）按设计生效，递增补丁版重装三份。纯文档，83 项既有测试全绿。

## 0.4.22 — 2026-11-21

- 评审驱动三处纯文档改进（缺口事实：2026-11-21 agent-team-workbench execution-line #48–#55 单会话复盘——主线程直做 7 票 + 两轮评审修复 + 两轮视觉修复，主会话上下文 365K→773K 触发宿主强制压缩（773K→387K 有损）后回涨至 506K 终值；14 阶段零成本声明，token 去向需事后解析 38MB model-io 日志才能还原；对照上游 implement-spec 原文核实其任务图/frontier/实施子上下文形态——本仓 ADAPTERS 适配行已登记该 skill 但无多票触发规则，且 12 个探查/评审/视觉子上下文本身派得对、回传克制（约 7KB/次），问题不在委派量在实施未出主线程）：①EXECUTION 阶段成本节补 finish 双口径总会账——主会话读数优先 agent 自读宿主留存记录的当前会话逐调用 usage 末值（如 ZCode model-io，basis 注明来源口径），无留存、路径失效或口径不明时向用户索取界面读数（basis「用户会话读数」）；子上下文消耗由 agent 汇总各子上下文 transcript 逐调用 usage（basis 注明来源口径，会话身份取 host.session_id 或最新文件）；都读不到记 unavailable 不估数；成本为记账纪律非完成条件，finish 不因缺成本拒绝但收口报告注明缺项。②CONTEXT 阶段边界补「每张已批票/切片完成点同为边界」与决策记录义务——实施阶段边界过稀是本次事故根因，未记录的续航即未决策。③CONTEXT 委派节与 ADAPTERS implement/implement-spec 行补多票编排触发——已批票多于一张（阈值待成本记录校准，不写死未测参数）且阻塞关系拆票时显式声明，默认实施子上下文逐票 + worktree 隔离 + merger 合并，主会话不积累整票实施上下文；阻塞未声明先补声明，共享 seam 的票串行（把关修订：曾提议的「文件足迹判并行」撤回——修的不是观察到的失败，上游以 worktree + 合并纪律结构性解决）。纯文档，不动 workflow_rules.json、无规则 hash 变化、无新测试；83 项既有测试全绿。安装副本内容变化，递增补丁版重装三份。

## 0.4.21 — 2026-11-21

- 修复 0.4.20 遗漏：docs/CONTEXT.md 未登记进 install.py FILES 清单，导致「重装三份」实际未分发该文件（2026-11-21 ask-matt 把关实测发现——安装副本 docs/ 目录无 CONTEXT.md；test_install 按 installer.FILES 迭代，不锁清单内容，故测试全绿未拦截）。FILES 增补 'docs/CONTEXT.md'，重装三份并核实文件在位。清单为安装分发的权威列表，新增 docs 文件必须同步登记。

## 0.4.20 — 2026-11-21

- 新增会话上下文决策表 docs/CONTEXT.md，WORKFLOW §7 挂链接（缺口事实：全仓 grep clear/compact/压缩/清空零命中——上游 PHASE-BOUNDARIES.md 的五选项决策树（含 mid-phase 纪律与 primary→secondary 损失模型）在本仓无对应物，context 去留规则散落且无决策顺序；2026-11-20 对照上游原文三轮把关复核后落地）。内容五节：①阶段边界——去留决策只在 §7 自然边界做，阶段内继续或拆「已可独立执行」的剩余工作，接续当前推理线的部分不委派（把关修正：mid-phase 上游允许拆剩余工作，不能一刀切禁委派）；②四项主动策略按序排除（继续/新会话/按落盘完整性/handoff/subagent 委派）；③压缩降为宿主兜底非策略入口——断点出口写成条件规则：未落盘决策为零→新会话，落盘不完整或无法判断→压缩后继续（把关修正：与上游「compact 后继续」的分歧只在落盘纪律执行时成立）；④落盘纪律与回传约束——断会话前未落盘决策先进任务记录，子上下文回传限结论+指针+限字数（对照上游 400 词纪律，收口回传体量与落盘两条遗留待办）；⑤委派成本——不省总 token，引 iteration-2 6.5M 实测，口径按 EXECUTION 阶段成本。宿主能力标注：ZCode 自动摘要为 2026-11-20 会话观察，其余宿主未实测以会话实际行为为准。纯文档，不动 workflow_rules.json，83 项既有测试全绿。安装副本内容变化，递增补丁版重装三份。

## 0.4.19 — 2026-11-20

- 修正 0.4.18 探查委派适配行的用词错位：无只读子上下文能力时「记独立性受限」改为「记能力受限」——「独立性受限」在本仓词表中专指评审独立语境（WORKFLOW §5.5、ZCODE.md），探查委派的收益是 context 减压而非独立性，借用该词会误读为存在未满足的独立性义务（2026-11-20 ask-matt 把关发现）。纯用词修正，无行为变化，83 项既有测试全绿。安装副本内容变化，递增补丁版重装三份。

## 0.4.18 — 2026-11-20

- 适配 exploration subagent 委派（缺口事实：上游 implement-spec SKILL.md 步骤 2 的 exploration subagent——探查笔记存仓库外共享目录、让实施子上下文专注实现——此前未被 ADAPTERS implement/implement-spec 适配行覆盖，WORKFLOW §1「查事实/探查现状」默认主线程执行，大范围代码库扫读的压力全落在主上下文；2026-11-20 对照 ask-matt/PHASE-BOUNDARIES.md 及上游 implement-spec、code-review 原文复核确认）：ADAPTERS implement/implement-spec 适配行上游步骤补「探查」，执行侧补三条——代码库内探查委派只读子上下文（宿主映射：ZCode 内置 Explore agent、Claude Code Explore 子代理，以会话实际能力为准）；探查笔记存仓库外共享目录供后续子上下文复用、主线程只收结论与指针，笔记归档按 WORKFLOW §5.6 记 hash 指针；无只读子上下文能力时主线程串行探查并记独立性受限。纯文档适配，不改 workflow_rules.json、无规则 hash 变化、无新测试；83 项既有测试全绿。安装副本内容变化，递增补丁版重装三份。

## 0.4.17 — 2026-11-20

- 登记 interrogate 并接 verify 可选义务（缺口事实：两轴评审放行后、由独立核验才抓到实质问题的案例已两例，共同模式是评审把交付者自述当事实放行、未对声明本身做对抗验证——按既定决策规则「第二实例出现即立项」；且阶段组件此前全必需，workflow.py 四处严格相等锁定，把对抗评审接成必需义务会令每次 nontrivial 任务强制多轴对抗，实测成本不可接受；证据存本地评测工作区，不入库）：引擎（a96b200）先行放宽四处严格相等——stage-complete、回执复核、receipt-refile、component-event 统一接受「必需集精确覆盖 ∪ 额外回执 ⊆ optional_components、无重复、degraded 不满足任何义务」的合法集，未配置 optional_components 的规则字节不变、行为不变。本批登记 interrogate（[pstack](https://github.com/cursor/plugins/tree/main/pstack) `skills/interrogate/SKILL.md`，上游 `disable-model-invocation: true`；许可随上游——pstack 子目录自带 MIT LICENSE、上游仓库 license 字段为 null，2026-11-20 实测核实；只登记引用，不捆绑任何第三方内容）并接线 verify `optional_components: ["interrogate"]`：执行则回执与必需同校验（身份、mode、adaptation、verification=pass），不执行不产生义务缺口；上游 disable-model-invocation 语义保持——计划路径不自动触发，接线只给用户显式调用的执行一个阶段回执挂载点。COMPONENTS 新增登记行并在双模式定性段写明接线与 frontmatter 定性的关系；ADAPTERS 新增 pc-0.3 适配行（对手 = cross-CLI reviewers，保存原始输出与 CLI/版本身份；每对手独立 worktree、repro 留在对手 worktree；对抗 brief 核心纪律逐字保留上游原文——"Prove each finding with a run against the real code… Leave out anything you did not run… No findings is a valid result."；verify 口径逐条重跑命令、同根因合并、记 dropped 计数；只报告不修复，发现进 WORKFLOW §5 修复循环）；ROUTING 补可选义务组件路由句；manifest 词表测试同步。规则 hash 变化，在途任务按 EXECUTION 迁移限制处理（旧规则完成或显式 replan）。新增 1 项回归测试（生产规则 verify 可选槽在 plan/next 存在、无 interrogate 回执不阻塞），默认规则集测试更新为仅 verify 可选、其余阶段保持全必需；#3 finish 层兼容验证零代码改动，5 项测试锁定（登记路径义务无关、degraded 双口径、finish 拒绝条件回归），合计 83 项全绿。安装副本内容变化，递增补丁版重装三份。

## 0.4.16 — 2026-11-20

对照三方方法论（Matt 27 skills、poteto verification-skill-example、ECC 6 skills、pstack 58 skills + 22 playbooks 全量逐个阅读，三轮调研 + 两轮把关复核）的准确性批次，全部 P0：

- 双模式定性（缺口事实：COMPONENTS 登记行「引用位置」列对 16 个 Matt skill 声明了 plan 路径接线，workflow_rules 阶段 components 实际只覆盖 5 个——回执义务按阶段 components 严格相等代码级锁定，登记列过度声明了接线；10 个上游带 `disable-model-invocation: true`，设计上就仅限用户显式调用）：COMPONENTS 按 frontmatter 事实（2026-11-20 逐个核对本机 1.3.1 原文）拆三行登记——5 个已接线阶段组件、10 个仅用户显式调用且计划路径不产生组件义务、domain-modeling 可模型调用而未接线——并加定性段：登记在清单与接线进规则是两件事，登记不产生义务。ADAPTERS 适配节加对应段落，用户显式调用与计划路径共用同一适配表。domain-modeling 本批只声明不接线（行为不变，最小改动），接线留给实际需要 glossary 义务的后续版本。
- 适配版本号对齐：COMPONENTS 登记行与 EXECUTION/TOOLS 示例命令滞留 pc-0.2，统一到现行 pc-0.3（ADAPTERS 已是 pc-0.3）；评审发现的 test_evidence 合成 fixture 同步对齐，全仓不再残留 pc-0.2。只改登记、示例与 fixture，历史回执不动。
- feature map 术语锚定（缺口事实：全仓仅 WORKFLOW §4 一处使用该词、无定义锚点，PROJECT.template 对应资产叫「首批 3–5 个 feature 入口」）：以 pstack create-verification-skill 的 feature-map-example（本地克隆逐字核实）升级 PROJECT.template 验证资产节——README 索引（基线前置、驱动约定、证据与跳过申报、feature 清单，清单顺序即 sweep 顺序、覆盖以遍历完清单为准）+ 每特性一个文件固定四 H2（`Sub-features` / `How to get to it (user POV)` / `Driving it with <harness>` / `Gotchas`），只写用户路径与可观察证据、不写实现细节；WORKFLOW §4 该术语改为链接锚定到模板定义，设计参考致谢补 pstack 结构来源并修正其残缺链接。
- doctor 从契约字段升级为阶段前置不变量（缺口事实：PROJECT.template「运行与驱动」节 Doctor 字段早已存在，workflow_rules / EXECUTION / VISUAL / ROUTING 四处 grep 零消费；interaction-verify 树绑定证明代码身份、不证明运行实例身份，0.4.15 接线后浏览器驱动可对过期实例产出截图与报告）：interaction-verify 阶段加 `doctor_check` 门，回执须 `--doctor-check` 附 run 捕获的 doctor 检查，校验与 verify 检查同口径（exit 0、前后树=当前树、日志 hash）；三条全程不变量——意外（驱动失败 / drift / 新会话）后重跑 doctor、已捕获证据在 cleanup 后原位核验、失败残留必清——与「doctor 因 drift 失败修一次重试一次（stage-resume 单周期封顶）、仍败按阶段预算判 blocked」落 VISUAL 与 ADAPTERS web-gui-tester 适配行，EXECUTION 补 `--doctor-check` 语义，PROJECT.template Doctor 字段补消费指针；契约缺 Doctor 字段的项目按缺组件降级，交互条件保持未验。规则 hash 变化，在途任务按 EXECUTION 迁移限制处理（旧规则完成或显式 replan）。新增 3 项回归测试（doctor 前置生效含失败检查拒绝、降级保持未满足且 finish 拒绝、预算耗尽 blocked + 单次 resume 封顶），合计 69 项全绿。安装副本内容变化，递增补丁版重装三份。

## 0.4.15 — 2026-11-20

- UI 运行交互验证接入规则（缺口事实：VISUAL「纯静态截图盲区交给运行交互验证，不以豁免替代」与 verify done_when「交互路径有实际观察」两条义务早已存在，但 workflow_rules 无任何阶段消费 `interaction` 事实——该事实自声明起即为死钩子、全仓零消费；且回执校验按阶段 components 严格相等、拒绝未列义务名，散文点名永远进不了回执机制）：新增 `interaction-verify` 阶段（intents=implement + all[interaction]，components=[web-gui-tester]，after implement/visual-build），并接线进 verify 与 visual-review 的 after——后者补齐 DAG 缺口：critic 消费的截图正是 interaction-verify 的产物，浏览器操作主 agent 专用（control-browser 子 agent 禁用）决定截图只能产自主 agent 阶段。web-gui-tester 为方法论层（原文自声明「用会话实际提供的任何浏览器工具运行、工具规则优先」），工具层按宿主登记（2026-11-20 实测）：ZCode browser-use 插件原生、Claude Code 本机 browser CDP 脚本包（playwright-mcp 未配置、可选另装）、Codex 未配置须实测；无可用工具记 degraded、交互条件保持未验并保留手动复验步骤。`interaction` 定义落 VISUAL（涉及可运行页面实际交互为 true，纯静态微调 false），EXECUTION 前端事实核对句同步加 interaction；ADAPTERS 新增适配行（测试/修复分离 vs WORKFLOW §5 修复循环——受阻路径跳过沿用、缺陷进修复循环不必等 P0-P3 走完；P3 布局/样式发现移交视觉流程不重复评审；环境准备操作报告中申报、真实服务写入前按授权停）并升 pc-0.3；COMPONENTS 登记 web-gui-tester 外部 skill 行与宿主工具层行，manifest 词表测试同步。新增 2 项回归测试（interaction 门控 + verify/visual-review 依赖接线 + 缺回执拒 finish；无事实不激活），既有 UI 用例断言扩展 web-gui-tester，合计 66 项全绿。安装副本内容变化，递增补丁版重装三份。

## 0.4.14 — 2026-11-20

- 回折成本两招（iteration-2 报告 §四.2：回折/失效在 6/6 with run 普遍发生，B 型＝早期回执绑定了任务预定修改的文件——B-w-1 三阶段失效原因均为 index.html 变化，整批机械重录实测 <1min；A 型＝依赖级联——A-w-3 连锁 3 阶段）：① `stage-receipt --pin-input` 在回执落成时把预定修改对象的字节副本封存进 `<回执名>.inputs/`，身份绑定快照而非活文件——预期修改不再使早期回执待验证，快照被改动即失效；tree 绑定阶段（verify、两轴评审、close）不接受 pin，同一文件不得同时 live 与 pin。② 新子命令 `receipt-refile`：file 绑定回执在语义未变仅 hash 变化时以当前 hash 重发，其余字段逐字复制、封存源回执 hash 并记录变更路径，agent 只确认语义；tree/条件绑定的失效必须重做对应工作。③ 依赖级联回升：仅因依赖回折的阶段在依赖恢复且回执仍可验证时自动回升通过（降级与回升均记入 `invalidation_history`/`revalidations`，替代原「整批机械重放 stage-complete」的手工恢复）；计划修订显式要求的 preflight 重核以 `recheck_required` 标记，不被自动回升替代，重新 stage-complete 才清除。
- 阶段级成本记录（iteration-2 报告：subagent_tokens 仅单点总量，6.5M 差值无法按「流程编排 vs 更深验证」分解）：回执落成记 `at` 时间戳；`stage-complete --cost <json>` 接受调用者声明的阶段成本（`tokens`/`duration_ms` 非负数、`basis` 必填自述计量来源），存入阶段 `costs` 并保留 `completions` 完成时刻历史——声明制与全库口径一致，非工具观测。EXECUTION.md 回折成本段按新机制改写（原「预期重开一次、约 15 分钟/次」口径作废），WORKFLOW §5.7 补链接。新增 6 项回归测试，合计 64 项全绿。安装副本内容变化，递增补丁版重装三份。

## 0.4.13 — 2026-11-20

- 把关复核修正（回到一手证据重验 0.4.11/0.4.12 交付声明）：0.4.11 的证据表述补纯度注记——「7 个 grader 一致指出」改为 iteration-2 报告 §三.2 修正版口径（A 侧 6 个 grader 的评分提示含独立重算要求，缺口因此被显著化，判断成立但非纯独立发现），聊天交付摘要中同措辞一并作废。其余声明逐项核验通过：旧套件在 1f2ca77 实跑 54 项、新增 4 项、58/58 属实；commit 时间戳（11-19 23:57/23:59）与条目日期一致，非日期错误；远端 main = 1f2ca77，0.4.8–0.4.10 确已 push、本次两 commit 未 push；三副本 0.4.12 新内容在位，备份每宿主仅留 0.4.10 一份（修剪机制生效）。安装副本内容变化，递增补丁版重装三份。

## 0.4.12 — 2026-11-19

- 独立性替代路径显性化（iteration-2 A-with-3 实证：claude 403 后改用 `codex exec` 造 9 个独立上下文完成两轴评审，stderr 一手痕迹齐备，显著优于「同代理第二遍」）：ZCODE.md 独立性分级把「唯一替代是另开独立会话」扩为两条路径——另开独立会话，或以非交互方式调用其他 agent CLI（codex/claude 等）作为独立上下文来源并保存原始输出；两路径均以 reviewer-id 记录执行身份，跨 CLI 记所用 CLI 与模型/版本身份，并显式声明其边界——同一主体控制下的上下文级独立而非不同评审者，attestation 不得越级，两轴评审仍须不同 reviewer-id。安装副本内容变化，递增补丁版重装三份。

## 0.4.11 — 2026-11-19

- 最小可收口快照（iteration-2 B-with-1 唯一不收敛 run 的根因：visual-review 门在剩余预算 <2min 时进场、90 秒即终止，无 report 无收口声明、3 阶段 pending，而 21:12 回执齐备时刻距合法 BLOCKED 仅一步）：WORKFLOW §5 落规则——进入最后一个高成本门（独立评审、视觉验收等验收类阶段）前先落快照（报告骨架 + 已有证据指针 + 未验项声明），此后每深化一步同步，使 `VERIFIED` / `BLOCKED` 在任意时刻一步可达，预算触顶按快照收口、不追加验证深度。
- 验收数字机械重算（7 个 grader（A 任务全部 6 个 + B-with-2）指出数字可编造、无一致性断言——A 侧评分提示含独立重算要求，缺口因此被显著化，判断成立但非纯独立发现：A-without-1 基线 76.4% 实为 75.6% 且自称「逐一核对」；现有断言编造数字 + 可跑命令即可通过，真实性全靠 grader 手工重算兜底）：acceptance 观测加可选 `numbers` 声明，绑定封存源文件（hash 校验）+ 提取正则 + 重算方式（`count`/`sum`/`mean`/`median`/`min`/`max`/`ratio`，覆盖 B 类「13/13、21/21」计数与 A 类中位数/比例）；两级判据防误报——`exact` 按声明位数四舍五入后一致、`approx` 须落在非负容差内；重算失败的观测降级 `unknown`（对应条件回到未验），不新增硬阶段，源文件事后变化由 hash 拦截。schema 与判据见 EXECUTION.md「原始条件与逐项观测」。新增 4 项回归测试，合计 58 项全绿。安装副本内容变化，递增补丁版重装三份。

## 0.4.10 — 2026-11-19

- description 改为祈使句触发语（iteration-1 实测 recall 0.2：新功能、重构、UI 小改、性能、正式裁决、接手仓库等 8 类查询 0% 触发，模型多直接文本作答）：显式覆盖全部失败意图类别，加入「用户没提工作流、只说帮我修/加/接着做时同样启用」，保留非编码请求排除项。按 skill-creator 优化原则撰写（意图导向、泛化类别、≤1024 字符）；本侧 Claude 端 trigger 复测因代理账户额度不足暂缓（剩余 $1.29 < opus 单次预扣 $1.96），复测命令与 train/test 资产已备好。仅优化 Claude 侧触发语义，ZCode/GLM 侧无 harness 未测。安装副本内容变化，递增补丁版重装三份。

## 0.4.9 — 2026-11-19

- 入口小改分流（iteration-1 成本发现：两个小任务都走全量 evidence 台账，12.9× token / 4.3× 时长）：WORKFLOW.md 落地小改硬判据（既有检查入口可验证 + 单文件 + 单工作单元 + 无正式决策，须全满足），轻量路径最低保留 `run` 检查日志、引用验证结果的本地提交与简短记录，判据失守立即转全路径补台账；SKILL.md 入口与 EXECUTION.md 建立计划节同步引导，消除「入口只通向台账」的结构偏差。
- ZCODE.md 新增独立性分级：无嵌套子 agent 的会话中，硬性独立阶段（formal_decision 事实核验、两轴评审独立上下文、`independent_required`）保持未满足且本会话不可收口，唯一替代是另开独立会话并以 reviewer-id 记录；机械复算可同代理第二遍收口但须声明非独立（iteration-1 评测环境实测无子 agent，此前仅靠回执自觉声明）。
- 安装副本内容变化；与下一版本（触发语优化）合并重装三份。

## 0.4.8 — 2026-11-19

- 安装器备份根治：被替换旧版不再落到技能扫描路径内的同级点前缀目录（该机制每宿主每次重装累积一份，实测已积累 21 份并被 Claude 会话列为陈旧技能副本，为 trigger 欠触发贡献因素），改存 `~/.local/state/personal-coding/backups/<宿主>/<技能名>/<版本>/`（`PERSONAL_CODING_STATE_ROOT` 可重定向，沿用 0.4.1 豁免变量先例），每目录仅保留最近一份、提交后自动修剪，更旧版本从 git 历史找回。恢复逻辑兼容新旧两种事务日志备份路径；新增回归测试断言升级后扫描路径内零点前缀残留且备份仅留一份。安装副本内容变化，递增补丁版重装三份。

## 0.4.7 — 2026-11-19

- 清单校验测试加双向相等断言：解析 COMPONENTS.md 外部 skill 行的名字集合，与测试词表强制相等——登记与词表漏改任一侧即红，消除 0.4.6 引入的双处人工同步点。测试变更本身不涉及安装内容，按惯例递增补丁版保持三副本与源一致。

## 0.4.6 — 2026-11-19

- COMPONENTS.md 补登记 docs/agents/ 配置引用的 5 个 Matt Pocock skill（triage、wayfinder、domain-modeling、grill-with-docs、improve-codebase-architecture），登记范围与 tracked 文档引用范围对齐，消除清单「全部组件逐项登记」承诺下的事实缺口。新增 tests/test_components_manifest.py 机械校验（外部 skill 词表与反引号 slash 调用均须 ⊆ 清单），防止引用漂移再漏登记。安装副本内容变化，递增补丁版重装三份。

## 0.4.5 — 2026-11-19

- COMPONENTS.md 两组件补证完成：modern-web-guidance 为 Google Chrome 团队 npm 包（Apache-2.0，源码仓 GoogleChrome/modern-web-guidance-src），原「Vercel 技能家族」推测不成立已纠正；emil-design-eng 打包者为 Emil Kowalski 作者官方仓 emilkowalski/skills（MIT），本机副本为早期快照已注明。「来源待核实」标记全部清除，登记脚注改为补证口径（npm registry 元数据 + GitHub license，2026-11-19）。安装副本内容变化，递增补丁版重装三份。

## 0.4.4 — 2026-11-19

- 仓库规整审计：无孤儿文件与结构冗余（引用图连通、3649 行全部有职责）；按两处权威规则清除滞留散文版本声明（WORKFLOW 标题、README 两处、COMPATIBILITY 两处），README 版本口径改为指向 VERSION 与 CHANGELOG。.gitignore 补 .DS_Store。本地杂物（.DS_Store、__pycache__）已清理。安装副本内容变化触发版本漂移保护，按 0.2.1 先例递增补丁版重装。

## 0.4.3 — 2026-11-19

- fact-review 改为内部程序：`independent-fact-review` 组件槽位移除——该名称不存在任何上游 skill，原规则下 formal_decision 任务的必需阶段永远无法满足。独立事实核验沿用 WORKFLOW「完成条件先于实施」与 EXECUTION 独立回执（`--independent`），走 output 义务。规则 hash 变化，在途任务需新计划显式复用。
- COMPONENTS.md 升级为全量组件清单：17 个外部组件逐项登记性质、来源、适配与引用位置，modern-web-guidance、emil-design-eng 标记来源待核实（本机副本无作者元数据，不以推测填登记）。ROUTING 与 SKILL 入口补清单指针，缺组件先查清单再查已装技能；README 对应行更新。

## 0.4.2 — 2026-11-19

- 修正 README 与 COMPATIBILITY 中滞留的 0.3.0 散文版本号；版本声明只保留 VERSION 与 CHANGELOG 两处权威，散文一律随发版刷新。

## 0.4.1 — 2026-11-19

- `plan` 与 `finish` 拒绝系统临时目录（/tmp、$TMPDIR 等）作为台账位置；EXECUTION.md 写明持久目录约定，合成测试用 `PERSONAL_CODING_ALLOW_VOLATILE_RECORD=1` 豁免。来自真实会话评审：VERIFIED 任务的证据链曾整体落在待清理的 /tmp。
- `stage-receipt` 的 `--event` 改为可选：组件义务省略时自动匹配本任务最新登记的同阶段/组件/mode 成功事件；`output` 义务（无专业组件，如 close/verify）不再需要事件文件。修复收口必须手写事件 JSON 的断点，并消除挑错事件文件烧 attempts 的簿记失误（实测两台账 13 次 attempt 失败全部属此类）。
- 回灌 0.4.0 安装副本的 drifted 补丁：早期组件回执回折成本的说明、显式 `--event` 的 JSON 校验；三份安装副本统一为 0.4.1。
- 新增 3 项回归测试覆盖上述行为，合计 50 项在 Python 3.10+/本机通过。

## 0.4.0 — 本地候选

- 新增 visual_change、方向/纯视觉实现/最终视觉评审阶段，支持已有实现补验。
- pc-visual-1 规定方向复用、有限修复、缺陷清零或裁决、减法后复验和原始截图证据；不以分数证明品味。
- 不捆绑上游 skill；真实 UI 效果待试点。规则 hash 变化须新计划明确复用，不能直接迁移旧任务。

## 此前未发布

- `plan` 引用项目原始完成条件；`acceptance` 保存逐项观察、目标环境、原始证据和代码树。`finish` 拒绝必要验收缺项/未知/失败及陈旧证据；观测变化使两轴评审与收口待验证。
- 既有两轴评审按相关行为取得原始材料，核对声明范围及外部动作授权；不新增通用事实复核阶段。旧实施计划需显式补齐条件，本地与生产范围沿用原始约定。
- 工具减负仅在仓外小试点，不增加产品命令或删除既有保障；源码仍为0.3.0实验候选，不升级安装副本。
- 修复复合 Bash 命令只校验一种外部动作授权的问题；push、PR创建和合并的匹配动作现逐项校验。
- 新增复合命令授权回归测试；35项合成测试在Python 3.12通过。0.3.0保持实验候选，真实Agent行为与基线对照验收待完成。

## 0.3.0 — 2026-11-18

- 从统一规则生成有依赖的阶段清单；组件义务累计，已有完整实现可跳过重复施工。
- 新增任务身份、来源与事件绑定、输入树失效、独立评审、有限恢复周期和未知副作用对账守卫。
- 增加可选 ZCode Stop/PreToolUse/Read 观察器；仅匹配完整读取和当前绑定session，安装器不改配置、不启用hook。
- 34项合成测试在Python 3.12通过。ZCode.app 3.8.1 bundled CLI 0.16.3 隔离试点使用路径shim与脚本provider，验证缺项反馈、恢复收口和未授权push拒绝。
- 试点不验证真实模型的路由/恢复质量，不代表桌面UI或Claude/Codex原生执行；23条候选评测仍未完整执行。见本地交付记录，不作为公开发布成绩。

## 0.2.1 — 2026-11-18

- 独立评审豁免理由必须为非空字符串，拒绝 null / false / 数组 / 对象；本地试装后遵守版本漂移保护递增补丁版。

## 0.2.0 — 2026-11-18

- 单独开源仓库成为唯一产品源码；保留通用 v0.1 基准历史。
- 加强按阶段加载 / 执行与真实产出记录；明确已有决定、授权及上游人工步骤适配。
- 固定真实工作树的评审输入；独立两轴复核、设计事实及指标语义核验。
- 增加完整命令日志 / 原退出码、组件源 hash / 执行证据、持久归档和记录一致性校验。
- 安装完整 staging 与目录恢复，保留旧版本；修正实例化模板路径约定。
- 16 项合成案例自动化测试本地通过，独立两轴评审发现的 null 独立性开关 / 空执行证明缺口已补回归。
- 新上下文在隔离 CLI 项目完成实际修复、8 项测试及本地提交，无用户提问；这仅证明该任务的显式读取路径。
- GitHub Actions 配置已提供；客户端原生自动选择及三端完整任务仍待单独实测。

## 0.1.0

可移植 Markdown 工作流、专业组件路由、项目 / 任务 / 授权模板与基础本地安装器。作为本仓库最初基准保留。
