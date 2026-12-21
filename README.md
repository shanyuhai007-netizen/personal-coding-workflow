# personal-coding-workflow

让编码 Agent 接续任务、选用专业 skill、验证实际产物，并留下可复核证据的个人工作流。中文优先，跨 Codex / Claude Code / ZCode 使用普通 Markdown。本地实验候选；含可选任务阶段守卫、显式选版的 v2 合并安全闸门与 ZCode hook 适配。ZCode 隔离试点使用模拟 provider，不证明真实模型路由或恢复能力；hooks 需显式配置。当前版本 `0.8.2`（见 [VERSION](VERSION) 与 [CHANGELOG](CHANGELOG.md)）。

目标是让 Agent 连续完成已授权工作：查证技术事实、复用已有决定和权限，只在缺少必要业务事实、偏好、凭据或授权时请人参与。小改走短路径，跨会话任务才写 spec / 依赖图。

## 安装

需要 Python 3.10+ 和 Git。先克隆并审阅源码：

```sh
git clone https://github.com/shanyuhai007-netizen/personal-coding-workflow.git
cd personal-coding-workflow
python3 scripts/install.py --target codex
python3 scripts/install.py --target codex --check
```

目标可换为 `claude` 或 `zcode`，分别放到 `~/.agents/skills/`、`~/.claude/skills/`、`~/.zcode/skills/` 下的 `personal-coding/`。安装会分发 39 个受管文件（含根目录 `GLOSSARY.md`、全部发布的 Markdown 文档，以及成本聚合与归档脚本 `scripts/cost_rollup.py`、`scripts/cost_archive.py`）并写入 marker；只更新本包，不下载第三方 skill，不改全局入口、hooks 或权限。升级前修改、未托管文件和同版本漂移会被拒绝；升级会保留前一完整目录。从版本号同为 `0.7.2` 的安装副本（26 个或 35 个受管文件）升级只需重跑同一条安装命令：旧 marker 的文件是新清单的子集，直接升级，旧目录备份到状态目录下的 `0.7.2/`。中断后重跑，见 [恢复说明](docs/TOOLS.md#安装恢复)。

此 Git 仓库是唯一产品源码；安装目录是锁版本副本，旧文档包是历史基准。更新需审阅新版本、运行测试后重新安装。安装成功、客户端发现、模型实际选择、完整任务通过是四层不同证据。源码仍为实验候选；仓库 `0.7.2` 的隔离安装与全量测试结果、`0.8.0` 的升级路径与 devbox 隔离安装记录、`0.8.1` 与 `0.8.2` 的发布说明见 [版本记录](CHANGELOG.md)，共享安装副本需按上述纪律在审阅后更新。

## 使用

在支持 skill 的客户端显式选择 `personal-coding`，或直接说：

> 读取已安装 personal-coding 的 WORKFLOW.md，按它接续当前任务。沿用项目规则、已有决定和已授权范围，完成验证并记录结果。

首次接入读取 [ADAPTERS.md](ADAPTERS.md)，复用现有项目记录；需要时实例化项目 / 任务 / 发布模板并校对链接。仅用户可调用的外部 skill 按当前环境限制处理。[兼容性](docs/COMPATIBILITY.md) 明确已知边界；没有原生 Skill 工具时可显式读取原文并执行，记录 `read`。

## v2 合并安全闸门（显式选版）

只有新票显式选择 `plan --version 2`（或 facts 顶层 `"version": 2`）才进入 v2 规则；v1 记录、默认 `run` 与旧流程行为不变。自 `0.6.3` 到 `0.7.2` 的实际变更包括：可选 v2 合并闸门（发现 P0–P3 严重度与独立关闭、跨记录主机派发互斥、收口 `finish` / `merge-gate` 与项目文档摘要复核），以及方案 A 对 v2 evidence 命令执行面的最小可信契约重写。

- **argv 直接 exec**：v2 步骤入口只能是 argv 字符串数组（每步 `argv` 为 `list[str]`；多步用 `--steps <json>` 传 `{"steps": [["/abs/exe", "arg"], ...]}` 或 `--template <name>` 使用仓库固定模板；不接受 `command` 字符串、管道、重定向、通配、变量展开、命令替换或 shell 模板；#12 首期 `--stages` 阶段计划是另一契约，见下条「受限阶段管道」）。每步 `argv[0]` 必须精确等于被检仓库根 committed `trusted_executables.json` 中 `trusted_executables` 列出的绝对路径（字符串精确匹配，不经 PATH、不做路径解析）。执行采用直接 execv/execve（无 shell、`shell=False`、无 `shutil.which`/PATH 解析），runner 逐步骤记录 stdout/stderr 文件名、hash 与 returncode；任一步非 0 即整体失败并保真返回首个非 0 退出码。子程序（如 python3）内部自行起 shell/管道属该程序责任，不在本闸门范围；完整 shell 支持见仓库后续票 `shanyuhai007-netizen/personal-coding-workflow` issue #12，不在本 PR；受支持范围外的合法 shell 写法被拒属于可用性收窄。方案 A owner 裁决归属：事项 70 e1222（山屿海转达），取代原方案 B 裁决（事项 70 e1154，山屿海转达）。
- **配置来源与可信边界**：`trusted_executables.json` 位于被检仓库 top-level 根（`--repo` 必须是仓库根，子目录明确拒绝并提示传仓库根），schema 为 `{"trusted_executables": ["/abs/exe", ...], "templates": {"name": ["/abs/exe", "arg", ...]}}`，无缺省白名单，配置随仓库提交并按代码审查。配置必须是 committed regular file：拒绝符号链接（含指向仓外、目录或文件的符号链接）、untracked/未跟踪、仅暂存、被 `.gitignore` 或 `.git/info/exclude` 忽略、工作树与 HEAD blob 不一致或被修改的配置；缺失、空、非 UTF-8、含 NUL、格式错误、相对/非规范化路径、重复项或坏模板同样 fail-closed 并给 trusted-config/改写指引。runner 不做沙箱，也不把仓库配置当不可信输入。
- **绑定与复核**：v2 的 `result.json` 记录 `repo_root`（规范化绝对路径）与 `trusted_config`（`path`、HEAD `blob`、内容 `sha256`）；`verify_check`、`finish` 与 `merge-gate` 从仓库根与 HEAD 重新计算并比对，不信任可编辑字段，未审查、被篡改、被修改或已变化的配置和旧结果会被拒绝。失败调用不留下半成品输出目录或空步骤日志。
- **受限阶段管道（#12 首期）**：`run --version 2 --stages <file>` 执行顺序阶段计划，每个阶段是直接 argv 或一条由 runner 直连的单层管道（不经 shell），带整计划预检（shell、启动器、解释器选项、stdin/fd 脚本及其符号链接写法拒绝，大小写变体同样拒绝）、有界留存、限时回收与计划摘要绑定；依赖 POSIX 进程组，Windows 不支持；结果文件是本地声明，自洽改写不可检出。契约见 [受限阶段管道](docs/TOOLS.md#受限阶段管道v2---stages12-首期)。
- **旧 v2 记录迁移**：早期 shell/pipefail 契约下产生的 v2 记录需迁移为 argv 步骤并提交仓库根 committed regular file `trusted_executables.json`；不可迁移或不支持的写法拒绝执行并给迁移/配置指引（详见 [执行说明](docs/EXECUTION.md#v2-合并安全闸门显式选版)、[可靠检查](docs/TOOLS.md#可靠检查) 与 [SPEC](docs/SPEC.md) 第 10 条）。

## 工作内容

| 入口 | 用途 |
|---|---|
| [WORKFLOW.md](WORKFLOW.md) | 任务入口、最短路径、完成条件、验证和接续状态 |
| [ROUTING.md](ROUTING.md) | 按阶段加载专业组件，记录真实执行或具体降级理由 |
| [ADAPTERS.md](ADAPTERS.md) | 复用批准、人工步骤适配、真实树评审输入 |
| PROJECT.template.md / TASK.template.md / RELEASE.template.md | 项目契约、任务证据、分通道授权与发布状态 |
| [执行闭环](docs/EXECUTION.md) / [ZCode适配](docs/ZCODE.md) | 从事实生成累计义务，核验阶段推进、输入失效和收口；宿主适配单独启用 |
| [证据工具](docs/TOOLS.md) | WIP 快照、完整检查日志 / 原退出码、组件记录、归档和记录校验 |
| [成本口径](docs/COST.md) | 逐请求用量聚合、[阶段成本](docs/COST.md#阶段成本)读数与[用量留存归档](docs/COST.md#用量留存归档)；两个脚本随包安装，只读宿主记录 |
| [Benchmark 契约](docs/BENCHMARK.md) | 指标定义、可比环境 / 负载、原始样本与独立复算 |
| [组件清单](docs/COMPONENTS.md) | 全部引用组件的性质、来源与获取线索；设计参考致谢 |

非平凡改动采用覆盖最终树的 Standards / Spec 独立复核。检查日志、组件 hash、真实产物结果和重要样本留到持久位置；必要未验条件不能判完成。push、tracker、代码同步、部署分别记录授权及实际状态，已有明确授权持续沿用。

本包提供流程与辅助工具，不是 Agent runtime 或权限引擎。记录校验只能检查已声明证据的一致性，不能证明模型真实加载、正确思考或保证自动调用。

当前未发布改动将原始验收条件与逐项观测纳入 `finish`，并加入 #12 首期 `--stages` 受限阶段管道；旧实施计划需显式补齐条件，见 [原始条件与逐项观测](docs/EXECUTION.md#原始条件与逐项观测)。源码仍为实验候选；版本与验证记录以 [CHANGELOG](CHANGELOG.md) 为准。

## 开发与验证

```sh
python3 -m unittest discover -s tests -v
```

测试使用合成 Git / 文件案例，覆盖真实工作树评审、退出码 / 长日志、证据失效、v2 合并闸门（发现关闭、派发互斥、收口映射、文档摘要）、Plan A trusted-executables argv 步骤与配置 provenance、安装保护与中断恢复；`tests/test_v2_trusted_steps.py` 是 v2 步骤/配置矩阵，`tests/test_v2_docs.py` 覆盖文档契约，`tests/test_merge_gate.py` 覆盖 v2 端到端 CLI 行为。`tests/test_v2_stages.py` 覆盖 `--stages` 受限阶段管道（状态与依赖、有界留存、清理与取消、整计划预检、计划绑定及其声明的边界）；全套测试在 `0.7.2` 发布时为 224 项，当前为 433 项（`tests/test_v2_docs.py` 对照 unittest 实际发现数核对）；CI 在 Ubuntu / macOS 的 Python 3.10 / 3.13 上运行同一套测试，共 8 项 check-runs；运行结果以 GitHub Actions 为准。原生三客户端闭环尚需分别验证，见 [版本记录](CHANGELOG.md)。

自有代码与文档采用 [MIT](LICENSE)。第三方 skill 各自许可独立，未随本仓库分发。

## 视觉专项

ui-taste-loop 接入视觉生成/改版阶段：已有方向复用、纯样式独立实现、最终截图独立评审，具体协议见 [VISUAL](docs/VISUAL.md)。上游 skill 单独提供，本包不自动安装；缺必需能力不能报完成。合成路由测试不证明审美效果，首次真实 UI 票仍需验证。
