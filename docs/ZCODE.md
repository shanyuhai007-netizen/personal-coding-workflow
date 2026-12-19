# ZCode 可选宿主适配

`scripts/zcode_hook.py --record /evidence/task.json --repo /project` 接收ZCode hook stdin。配置限单仓、单任务、单session；仓外不处理。先创建有依据的计划；缺计划时受管Stop也会反馈恢复动作。不要为普通问答启用专用任务hook。

## 配置与验证

检查本机宿主支持的配置与版本，再合并现有用户hooks设置；安装器不启用hooks。下列是可审阅的 `hooks` 配置片段，不是覆盖全局配置的命令：

```json
{
  "hooks": {
    "enabled": true,
    "events": {
      "SessionStart": [{"hooks": [{"type": "process", "command": "python3", "args": ["/skill/scripts/zcode_hook.py", "--record", "/evidence/task.json", "--repo", "/project"]}]}],
      "PostToolUse": [{"hooks": [{"type": "process", "command": "python3", "args": ["/skill/scripts/zcode_hook.py", "--record", "/evidence/task.json", "--repo", "/project"]}]}],
      "PostToolUseFailure": [{"hooks": [{"type": "process", "command": "python3", "args": ["/skill/scripts/zcode_hook.py", "--record", "/evidence/task.json", "--repo", "/project"]}]}],
      "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "process", "command": "python3", "args": ["/skill/scripts/zcode_hook.py", "--record", "/evidence/task.json", "--repo", "/project"]}]}],
      "Stop": [{"hooks": [{"type": "process", "command": "python3", "args": ["/skill/scripts/zcode_hook.py", "--record", "/evidence/task.json", "--repo", "/project"]}]}]
    }
  }
}
```

采用实际绝对路径与可执行Python。新session加载配置；本机帮助、缓存guide、在线文档若有差异，以隔离实测为准。首次SessionStart/工具/Stop事件自动记录到 `<task.json>.events`，task.host只有events_observed表示看到载荷，**不表示所有钩子已启用或原生闭环通过**。

PostToolUse精确匹配注册的Read源路径，并核对工具返回路径、完整内容hash和truncated标记；失败、错路径、内容不符或截断都不能记为成功。非目标同名文件不计。加载事件包含对应就绪阶段的身份，无法归属时stage_id为null，不可用于阶段完成。工具参数/返回结构超出已支持范围时不能假定成功识别。当前自动观察Read；native Skill接口尚未验证，因此启用适配后必须通过Read原文路径完成组件义务；无法产生匹配host事件的方式会保持欠项。ZCode观察已启用后，组件receipt必须引用同任务、同session的宿主事件；手工声明不能替代。

Stop和匹配到的Bash `git commit/push`、`gh pr create/merge`会核验必需项及finish状态；缺项exit2并反馈具体动作。push和PR操作还要求task.external_actions对应通道具备授权记录；仅本地VERIFIED不算外发授权。普通错误不等同成功阻断；应查rejection日志和宿主响应。已通过的任务重验当前输入。受管交付命令还需要 finish 后同一会话完整 Read 安装包的 WORKFLOW.md，读取记录绑定当时的验收身份。恢复或验收变更后重新读取。Stop 只核对收口结果。外发仍须独立授权，hook放行不授予权限。

## 独立性分级

以当前会话实际可用的子 agent 能力为准，不以客户端名称假定；子会话承担独立角色的许可门槛、隔离与身份核验以 [WORKFLOW §5](../WORKFLOW.md#5-验证评审与修复) 为唯一权威，本适配不重复该规则。会话内无嵌套子 agent（如受管子会话）或隔离未经验证时：formal_decision 关键事实核验、两轴评审 Standards/Spec 独立上下文及 `independent_required` 硬条件保持未满足，同代理第二遍只能作补充自查且必须在回执与交付中注明受限，本会话不能收口（回执登记口径见 [执行说明](EXECUTION.md#记录执行与阶段出口)）。替代路径有两条：另开独立会话执行对应阶段；或以非交互方式调用其他 agent CLI（`codex exec`、`claude -p` 等）作为独立上下文来源，整阶段派发并保存其原始输出为证据。两条路径都以 reviewer-id 记录执行身份——独立会话记会话身份，跨 CLI 记所用 CLI 与模型/版本身份。跨 CLI 是同一主体控制下的上下文级独立，不是不同评审者，attestation 不得越级表述；两轴评审仍须不同 reviewer-id。数字、单位、原文引用等机械复算可在同代理第二遍完成并收口，仍须声明非独立上下文。硬性独立要求不因缺能力而取消；宿主嵌套能力实测变化时更新本节分级。

## 边界

Stop最多继续3次；达到上限宿主可能正常退出，但任务仍未完成。检查task.status、原始hook日志与完成声明的冲突，不能用CLI exit0判通过。hook被关闭、超时、损坏、其他工具/封装命令、cwd子目录或不同客户端均可能旁路。本适配是合作式可靠性措施，不是不可绕过的权限系统。配置固定的repo必须与payload cwd完全一致；子目录未覆盖。

事件日志包含原始工具载荷与响应，可能有私有内容；保存在仓外，按项目规则处理，不随产品发布。同记录的新session只能在SessionStart以startup/resume事件接续，并将旧session加入绑定历史；其他事件不能抢占绑定。多个并发session会竞争同一记录，最近启动者会接管，故一个task_id应只用于单一活动session。

验证需分开报告：CLI确定性守卫、离线载荷重放、真实宿主自动触发。使用模拟provider及路径隔离的bundled CLI试验，只证明该宿主hook运行路径，不能外推桌面真实模型或其他客户端。必要试点未通过前保持候选，不更新全局安装副本。

## 上下文读数

`python3 scripts/zcode_reading.py [--session <id>] [--root <dir>] [--json]` 读当前会话最近一次请求的上下文大小，结果供 `stage-complete --cost` 的 `last_request` 使用；何时必须带读数见[执行说明](EXECUTION.md#记录执行与阶段出口)的阶段成本一段。命令只读，不属于hook，不需要启用hooks；除读到的那个数以外不输出推算的数字。

- **会话**：`--session` 优先。缺省时从父进程起向上最多查6层进程参数，取Bash启动脚本路径里 `bash-startup/<会话id>/` 中的id。识别不到时退出码2，改用 `--session` 传入。
- **主会话**（`sess_<uuid>`）：读 `<root>/cli/rollout/model-io-<id>.jsonl` 的最后一条 `querySource` 为 `main_turn` 且 `response.usage.inputTokens` 为非负整数的记录。`inputTokens` 是命中与未命中缓存的输入之和（2026-12-02 实测：未命中 11705 + 命中 102656 = 114361），即该次请求的上下文大小。
- **子上下文**（`sess_subagent_agent_<uuid>`）：transcript优先，没有transcript时退回读它自己的rollout文件；两种来源的 `kind` 都是 `child`，`basis` 写明来源。
  - 有transcript时：在 `<root>/cli/agents/*/agent_<uuid>/transcript.jsonl` 中取mtime最新的文件，读最后一条 `type` 为 `model_complete` 的记录的 `payload.usage.inputTokens`。同文件的 `turn_complete.payload.usage` 是整轮累加，`model_network_status.payload.usage` 重复上一条读数，两者都不取。
  - 没有transcript时：读 `<root>/cli/rollout/model-io-<id>.jsonl` 最后一条 `querySource` 为 `subagent` 且 `response.usage.inputTokens` 为非负整数的记录。退回的原因（2026-12-02观察）：transcript在子上下文结束后才写出，运行中的子上下文目录里只有 `metadata.json`，而子上下文报读数时（`stage-complete`）还在运行；它自己的rollout文件运行中就在写。
  - transcript存在但没有合格记录时（空文件，或没有 `model_complete` 记录）：**不退回**读它自己的rollout文件，仍按读不到处理（退出码1，带 `reason` 的 unavailable `--json` 对象）。原因：transcript一经写出即视为该子上下文的权威记录，避免混用可能过期或不完整的rollout，保持来源优先级确定。
- **`--root`**：保存 `cli/rollout` 与 `cli/agents` 的目录，缺省 `~/.zcode`。逐行解析；解析不了的行（例如写到一半的末行）跳过，继续向前找完整记录。
- **读到**：退出码0。`--json` 输出的对象本身就是一个合法的 `--cost` 文件：顶层 `basis` 与 `last_request` 的 `basis` 相同，写明读数来自transcript还是rollout，并写明含命中缓存的输入（`inputTokens` 的口径见上，与[执行说明](EXECUTION.md#记录执行与阶段出口)对读数 `basis` 的要求一致）。其余键供核对，`stage-complete` 不保留：`session`、`kind`、`source`、`completed_at`、`message_count`（该次请求的消息数，rollout记录才有，读transcript时为null）；读不到时的 `reason` 只在下面的 unavailable `--json` 对象中出现，同样不保留，不进台账。不带 `--json` 输出一行文本，含tokens、会话与 `completed_at`。
- **读不到**（文件不存在、为空、没有合格记录）：退出码1。`--json` 输出 `{"basis": "unavailable", "last_request": {"basis": "unavailable"}, "reason": "…"}`，同样直接当 `--cost` 文件用。不带 `--json` 时文本输出原因，并提示加 `--json` 生成 `--cost` 文件，不估数。识别不到会话（退出码2）时带 `--json` 也输出上述对象。

用法：读数写进仓外的证据目录，同一个文件交给 `stage-complete`。

```
python3 scripts/zcode_reading.py --json > <仓外证据目录>/cost-<阶段>.json
python3 scripts/evidence.py stage-complete <task.json> --stage <阶段> --receipt <回执> --cost <同一个文件>
```

子上下文的用法：报结前在自己的上下文里运行 `python3 scripts/zcode_reading.py --json > <仓外证据目录>/cost-<票>.json`（读法见上，`last_request` 就是该子上下文的读数）；主会话登记该阶段完成时把每个子上下文的文件交给 `stage-complete --child-cost`，语义见[执行说明](EXECUTION.md#记录执行与阶段出口)的阶段成本一段。

检查点用法：主会话在每个检查点（何时读见 [WORKFLOW §4](../WORKFLOW.md#派工模板) 的上下文与资源预算）带上会话 ID 运行 `python3 scripts/zcode_reading.py --session <主会话ID> --json`，输出存进仓外证据目录，再记录阶段、检查时间、输出的 `session`、`kind`、`source`、`completed_at`、`basis`、`last_request.tokens`、预计增量及依据、动作与证据指针。采信前核对四件事，缺一不可：①退出码 0；②输出的 `kind` 是 `main`；③输出的 `session` 等于任务记录或派单登记的预期主会话 ID——先从任务记录或派单取预期 ID 再比对，只和命令行里传入的 `--session` 比对不够，传错了 ID 时两者照样相等；④`completed_at` 晚于要核对的那一步（例如压缩完成回执）。任一项不满足都不能证明主读数，按下文「不能」的处理标未知并人工核对。换新阈值只看 `last_request.tokens`；累计用量由成本工具另算，见 [成本口径](COST.md)。

异常示例（2026-12-19 在 devbox 上用合成记录运行本命令得到，会话 ID 与数字都是合成的；它只证明命令对这些记录的行为，不证明真实宿主的压缩或触发能力。完整输出留在仓外证据目录）：

| 情形 | 传入 | 退出码与输出 | 能否当主读数 |
|---|---|---|---|
| 读到 | 主会话 `sess_…0001`，记录末条 main_turn 为 141200 | 0，`kind` 为 `main`，`last_request.tokens` 为 141200 | 能 |
| 没有合格记录 | `sess_…0004`，文件里只有整轮累加和没有 inputTokens 的记录 | 1，`reason` 为 `no main_turn record with response.usage.inputTokens in …` | 不能 |
| 记录缺失或为空 | 不存在的会话 ID；或文件为空 | 1，`reason` 为 `rollout file not found: …` 或 `record file is empty: …` | 不能 |
| 身份未知 | 识别不出会话又没传 `--session` | 2，stderr 为 `Cannot tell which session this is; pass the id with --session`，stdout 仍是 unavailable 对象 | 不能 |
| 错 ID | 主会话是 `sess_…0001`，却传入 `sess_…0002` | 0，但输出的 `session` 是 `sess_…0002`，读数 60000 属于另一个会话 | 不能 |
| 子上下文 | `--session sess_subagent_agent_…` | 0，`kind` 为 `child` | 不能 |
| 累计值 | 整轮累加记录，或成本文件里的 `cumulative` | 命令不选它们；它们是整轮或阶段累计，不是末次请求 | 不能 |
| 来源过期 | 读数的 `completed_at` 早于要核对的步骤；或记录文件已被轮转 | 前者仍退出 0，但证明不了当前状态；后者退出 1 | 不能 |

身份未知一行取自命令代码和 `tests/test_zcode_reading.py` 的既有用例：命令缺省时从父进程起向上最多查 6 层，合成进程表上第 6 层识别、第 7 层退出码 2。本机没有复现，因为工具命令的父 shell（第 1 层）参数里就带会话目录（2026-12-19 在 devbox 上用 `ps` 看到）。以上任一「不能」都把主读数标为未知并人工核对：不估数、不补零，读到的合法零值照常保留。输入下降本身不能证明压缩成功，成功的证据见 [WORKFLOW §4](../WORKFLOW.md#派工模板)。

限制：

- ZCode专用。宿主记录的格式没有文档约定；以上路径和字段是2026-12-02在ZCode 3.8.1上核对的，格式变了命令要跟着改。
- rollout目录只留最近3个文件，单文件上限64 MiB，只保证读到最近一次请求。多个会话并行时，本会话的文件可能已被删掉，下次请求才重新出现（2026-12-02观察：四个会话并行期间，主会话的rollout文件不在目录里）。此时读不到。
- 会话识别依赖Bash启动参数里的会话目录，这是未文档化的宿主细节。
- 子上下文的transcript在子上下文结束后才写出（2026-12-02观察：运行中的子上下文目录里只有 `metadata.json`，已结束的才有transcript），运行中只能读它自己的rollout文件；rollout文件也不在时读不到。

## 内部 DB 评估结论：不采用

2026-12-18 对宿主内部 DB 做过只读评估，结论是**不采用、不接入**：`scripts/zcode_reading.py` 不读该 DB，不实现 DB 兜底，也不新增 sqlite 依赖。

- **理由与限制**：内部 DB 属于当时版本未文档化的 schema，升级可能改表、列或迁移；版本、保留期与并发只读行为未经验证；隐私面大，读取范围超出读数所需，本包也不改宿主文件权限；数据覆盖与读数口径不确定，缺官方确认。评估细节（宿主路径、表结构、文件权限等）留在仓外内部记录，不在本文列出。
- **收益**：现有 rollout、归档与 transcript 路径已满足读数与成本需求，接入内部 DB 的收益不及耦合与隐私风险。未来若有明确耐久需求，另行立项评估。
