# 兼容与实测边界

依赖 Python 3.10+、Git 和可读写项目目录。核心流程无需特定框架或运行时；包含可选ZCode hook adapter和ZCode专用的只读[上下文读数命令](ZCODE.md#上下文读数)；安装器不会自动启用hooks，也不会修改用户配置。CLI支持已有HEAD的普通Git仓库；submodule另行验收。安装器仅支持单进程操作，恢复覆盖进程中断 / 文件系统调用失败，不承诺断电时的文件系统持久性。

| 环境 | 安装目标 | 证据边界 |
|---|---|---|
| Codex | `~/.agents/skills/personal-coding/` | 本地文件安装可校验；模型按 description 的自动选择由当前客户端决定 |
| Claude Code | `~/.claude/skills/personal-coding/` | 本地文件安装可校验；原生调用及完整任务须在对应版本另测 |
| ZCode | `~/.zcode/skills/personal-coding/` | 来自本机已观察目录；其他版本发现机制须实测 |
| 其他 Agent | 显式读取 WORKFLOW.md | 以会话工具、权限及实际产物证据为准 |

确定性测试使用合成Git / 文件案例；ZCode hook runner另有本机隔离试点证据，使用模拟provider与路径shim。它们不能替代真实模型的自然语言路由，也不能外推Claude/Codex桌面原生发现与执行。发布时的实际验证记录以CHANGELOG.md为准，未记录通过的层级保持未验证。

官方机制参考：[Claude Code skills](https://code.claude.com/docs/en/skills)、[Codex skills](https://learn.chatgpt.com/docs/build-skills)。接入时按已装版本核对；目录约定不保证未来版本一致。没有原生 Skill 工具时，按当前环境允许方式读取并执行，记录 `read`。

## v2 证据命令执行边界

- v2 不对证据命令做 shell 解释、不组合管道；每步成败由直接 exec 退出码确定，不存在吞错路径；子程序内部管道属该程序责任，不在本闸门范围。该验收句限定于步骤入口（直接 argv、`--steps`、`--template`）；#12 首期 `--stages` 阶段计划是另一契约：runner 自己用直连管道连接单层管道的相邻段，不经 shell，见[受限阶段管道](TOOLS.md#受限阶段管道v2---stages12-首期)。旧 v2 记录须迁移为 argv 步骤 + 仓库根 committed `trusted_executables.json`，不可迁移/不支持写法拒绝并给迁移/配置指引；v1 记录和默认 `run` 行为不变。
- 步骤 schema 为 argv 字符串数组（每步 `argv` 为 `list[str]`；不再接受 `command` 字符串；无管道、重定向、通配、变量展开、命令替换；多步 = 独立步骤列表，CLI 用 `--steps <json>` 传 `{"steps": [["/abs/exe", "arg"], ...]}`）；每步 `argv[0]` 必须精确等于被检仓库根 `trusted_executables.json` 中 `trusted_executables` 列出的绝对路径（字符串精确匹配，不经 PATH、不做路径解析；裸名、相对路径、未列路径、`bash -o pipefail -c` 等 shell 模板全部拒绝并给改写/配置指引）。
- 仓库配置位于被检仓库 top-level 根 `trusted_executables.json`（子目录 `--repo` 明确拒绝并提示传仓库根），schema 为 `{"trusted_executables": ["/abs/exe", ...], "templates": {"name": ["/abs/exe", "arg", ...]}}`；`templates` 可选、为固定 argv 数组（`argv[0]` 精确命中白名单、不进行变量展开，`--template <name>` 使用）。配置必须是 committed regular file：符号链接（含指向仓外/目录/文件）、untracked/仅暂存、被 `.gitignore`/`.git/info/exclude` 忽略、工作树与 HEAD blob 不一致或被修改的配置均 fail-closed 拒绝；runner 不做沙箱也不把它当不可信输入；v2 无缺省白名单，缺失、空、非 UTF-8 或含 NUL、格式错误、相对/非规范化路径、重复项或坏模板一律 fail-closed 拒绝并给 trusted-config 指引。`result.json` 绑定规范化 `repo_root` 与 `trusted_config`（HEAD blob 与内容 sha256）；`verify_check`、`finish`/`merge-gate` 从仓库根与 HEAD 重算比对，不信任可编辑字段。
- 执行采用直接 execv/execve（不经 PATH、不经 shell、无 `shell=True`、无 `shutil.which`/子进程 shell 解析）；runner 自行逐步骤记录 stdout/stderr 与 returncode（`step-<n>.stdout.log`/`step-<n>.stderr.log` 与 `result.json` 的 `version: 2`/`steps`），某步退出码即该步成败，任何步骤非 0 则整个 run 失败并保留准确退出码。旧 round1–6 的 shell/launcher/shebang/ENOEXEC 识别器（env -S/--split-string、find -exec/-execdir、xargs、timeout、busybox/rbash/script/strace、symlink/PATH 脚本、jobs -x 等）已全部删除；这些旧绕过样例现在由 schema 或 argv[0] 白名单直接拒绝，不再做 shell 识别。审计范围只到 runner 自身行为：python3 等子程序内部自行起 shell/管道属该程序自身责任，其退出码即步骤退出码；需要管控另立静态检查或后续票 `shanyuhai007-netizen/personal-coding-workflow` issue #12。
- 默认 `run`（v1）保持原行为，不读取 `trusted_executables.json`、不启用步骤约束；v2 `run --version 2` 与 v2 检查核验（`verify_check(... require_trusted=True)`）共用同一约束并拒绝缺失、空、`command` 字符串或畸形步骤的 `result.json`，同时复核每步 stdout/stderr hash 与 returncode=0。既有 v2 记录需迁移为直接 argv 加已提交的 `trusted_executables.json`；完整 shell 支持另开后续票（GitHub issue #12）。
- 方案 A 的 owner 裁决归属：事项 70 e1222（山屿海转达），取代原方案 B 裁决（事项 70 e1154，山屿海转达）；完整 shell 支持另开仓库后续票 `shanyuhai007-netizen/personal-coding-workflow` issue #12，不在本 PR（非 crypto-research issue #12）。受支持范围外的合法 shell 写法被拒属于可用性收窄，不是安全绕过。
- #12 首期 `--stages` 阶段管道边界：runner 用直连管道并发连接单层管道的相邻段（不经 shell），每段自成进程组（`start_new_session`），收尾依赖 POSIX 进程组与信号（`os.killpg`、SIGTERM/SIGKILL），Windows 不支持；清理探测或发信号失败按尽力而为处理并保留已收集的证据。`verify_check(stages_file=)` 的计划文件绑定只在库函数层提供，`merge-gate`、`lightweight-check` 不传计划文件（`validate` 不调用 `verify_check`，只核对任务记录里声明的旧检查）；结果文件与日志是本地声明，自洽改写不能仅凭结果文件检出。契约与拒绝名单的非完备性见 [受限阶段管道](TOOLS.md#受限阶段管道v2---stages12-首期)。
