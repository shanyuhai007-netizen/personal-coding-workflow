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

## Shell 语法执行边界

- v2 的 pipefail 守卫（`scripts/evidence.py`）是纯 Python 3.10+ 标准库白名单校验，不依赖宿主机 shell 版本或平台：只接受直接 argv（首选，不经 shell）或唯一 shell 形式 `bash -o pipefail -c` 的单层简单命令/管道。受支持子集内的管道由 bash 自身启用 `pipefail`，失败前段保留非 0 退出码并原样记录在 `result.json`。
- 其他 shell 语法一律 fail-closed 拒绝并给改写提示（优先改为直接 argv，或改写为受支持的 `bash -o pipefail -c` 单层简单命令/管道）：嵌套 shell、命令/进程替换（`$()`/`<>()`/反引号，含引号内）、heredoc、here-string/stdin 脚本、eval/source/exec/command/env 包装、函数定义、pipefail 重置（`set +o pipefail` 等）、sh/其他 shell、复合列表/控制流/扩展（重定向、`;`、`&&`、`||`、`&`、子 shell、括号组、变量赋值、glob/brace/tilde/参数/算术展开等），以及 shebang 或无 shebang 可执行文本脚本。受支持子集外的合法 shell 写法被拒属于可用性取舍（建议项），不是安全绕过；完整 shell 语法支持另开后续票（GitHub issue #12）。
- 默认 `run`（v1）保持原行为不启用守卫；v2 `run --version 2` 与 v2 检查核验（`verify_check(... require_pipefail=True)`）共用同一白名单并拒绝缺失、空或非字符串列表的 `result.json` argv。
- 方案 B 的 owner 裁决归属：事项 70 e1154（山屿海转达）；完整 shell 支持另开仓库后续票 `shanyuhai007-netizen/personal-coding-workflow` issue #12，不在本 PR（非 crypto-research issue #12）。
