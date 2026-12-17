# 成本聚合口径

[成本聚合命令](#命令)把 ZCode 逐请求记录汇总成一份稳定 JSON，本文件是这份 JSON 的唯一契约。它回答的是「这张票实际用了多少 token」；[上下文读数](ZCODE.md#上下文读数)的 `last_request` 只是最近一次请求的上下文快照，不求和、不跨阶段累加，不能当账单。工具只读，不写宿主记录，不改 `scripts/evidence.py`、`scripts/workflow.py`；`stage-complete --cost` 接入本 JSON 由后续变更完成。

## 口径

- **唯一键**：宿主 + 会话 + `requestId`。同一请求被记了多次（子会话的 transcript 与它自己的 model-io 文件各有一份、同一根目录重复给出）只计一次，保留第一条字段齐全的记录，其余计入 `observations.duplicate_records_dropped`；被丢弃记录的用量与保留的不同时另计 `conflicting_duplicates`。没有请求标识的记录各自单列成一个请求，并计入 `records_without_request_id`，此时去重没有保证。子会话 transcript 的 `model_complete` 条目就是这样的记录：实测（2026-12-17 独立评审，767 条无一例外）它不带 `requestId`，`traceId` 在整个会话里是同一个值、`sequenceNumber` 恒为 0，都不能当请求标识。所以子会话同时留有自己的 model-io 文件和 transcript 时，同一个请求会从两份文件各算一次；`records_without_request_id` 大于 0 就表示合计里有去重不了的记录，读数方要自行核对，不能把合计当实际用量的下界。
- **输入含缓存**：`input_tokens` 是宿主 `inputTokens`，已含缓存输入；`cache_read_tokens`、`cache_write_tokens` 是它的组成部分，只报告、不再相加。`output_tokens` 另计。
- **total**：`total_tokens` 是宿主 `totalTokens` 原值之和，不重算、不推导。实测（devbox，ZCode 3.8.1，2026-12-17）`totalTokens` 等于 `inputTokens + outputTokens`；不相等或缓存之和大于输入的请求分别计入 `observations.total_mismatch_requests`、`cache_exceeds_input_requests`，由读数方判断口径是否仍成立。
- **缺数据不填零**：请求缺少某个用量字段时，该字段仍给出已知请求之和，并在该分组的 `unknown_fields` 列出，此时这个和是已知下界。`coverage.usage_complete_ratio` 是五个字段齐全的请求占比。没有任何记录的子会话列入 `coverage.children_without_records`，不显示成 0：`--all` 和选中父会话时都会把 `cli/agents/*/agent_*/` 下没有请求记录的子会话列进来；这个列表按会话 id 跨宿主合并，同名子会话在多个宿主上只列一次。
- **父子不重加**：主会话条目的 `with_children` 是父自身加全部子请求，每个请求只出现一次；子会话在 `children` 中单列，`requests_count` 等于父自身。子会话的父取自 `cli/agents/<父会话>/agent_<id>/` 目录，目录给不出时取映射文件的 `parent`；映射的 `parent` 只对子会话（`sess_subagent_agent_<uuid>`）生效，直接用 `--session` 选中子会话或用 `--all` 时同样生效。
- **阶段归属**：请求落在哪个窗口就归哪个阶段；不在任何窗口的请求标 `unknown`，计入 `unmapped_requests`，`coverage.stage_coverage_ratio` 是已归属占比。窗口取自映射文件：显式 `stages` 优先，其后是台账每个阶段第一次完成时刻（`stages[].costs[0].at`），窗口左闭右开。台账不记会话标识，会话与台账的对应只能由映射文件给出，且默认两者同主机时钟。台账窗口的第一个从负无穷开始：最早那次阶段完成之前的全部请求（包括这张票开始之前的）都归到它；两个阶段完成时刻相同则按台账里的先后排列，后一个窗口为空、分不到请求；显式窗口彼此重叠时归先列出的那个。窗口只作用于映射里给出它的那个会话，不继承给它的子会话，子会话的请求要归属阶段须在映射里单独给出。按完成时刻开的窗只在 `stage-complete` 紧跟实际工作时才可信：完成时刻是事后补记时窗口会短到几秒甚至为空，请求被归到别的阶段（实测出现过 0.4 秒的 implement 窗口）；拿得到真实起止时刻时优先用显式 `stages`。
- **可观察才计数**：失败（`finishReason` 为 `error`，或记录、响应、transcript 负载里带非空的 `error`；`error` 为 `null` 或空不算）、中止（`finishReason` 为 abort/cancel 类）、重试（`attempt` 大于 1）按记录计数；没有留下记录的尝试不可见。transcript 条目的结束原因取 `payload.stopReason`；它不记 `attempt` 和模型，所以其中的重试不可见，这些请求在 `by_model` 里是 `unknown`。压缩与空转在 model-io 记录里没有标记，`observations.compactions`、`observations.idle` 为 `null`，表示未知而非 0。

## 命令

```sh
python3 scripts/cost_rollup.py --root ~/.zcode --host devbox --session sess_<uuid>
python3 scripts/cost_rollup.py --root ~/.zcode --all
python3 scripts/cost_rollup.py --root ~/.zcode --session sess_<uuid> --map /evidence/stages.json
```

`--root` 可重复，每个根是一个宿主，默认 `~/.zcode`；`--host` 给单个根指定宿主标签，不能为空，默认用根路径。被 `--session` 点名的会话必须在每个根下都有记录，任何一个根缺失即退出 1，原因里带该根的路径。同一路径给出两次时，带 `requestId` 的记录和没有标识的记录都按重复去重，合计不变；同一目录以两种写法给出则算两个宿主，全部请求各计一次。`--session` 可重复，主会话会带上它的子会话；`--all` 取根下所有有记录的会话和所有子会话目录，二者必须且只能给一个。每次运行在 stdout 打印一个 JSON 对象：成功退出 0；读不到时打印 `{"basis": "unavailable", "reason": …}` 并把原因写到 stderr，选择或映射有误退出 2，记录缺失、为空或不可读退出 1。

映射文件是 `{"sessions": {<会话>: {"ledger": "<task.json 路径>", "parent": "<父会话>", "stages": [{"stage": …, "from": …, "until": …}]}}}`，三个键都可省略，也可为 `null`；`from`、`until` 为 ISO-8601 时刻。整个文件在读入时检查形状：条目必须是对象，`parent`、`ledger` 必须是字符串，`stages` 必须是对象数组。任何一条不符即退出 2，原因里带会话、文件和出错的部分，没被选中的会话和没有记录的会话也算在内。同一会话出现在多个映射文件里时以后一个为准。

## JSON

顶层是全部所选请求的合计，键固定：

| 键 | 含义 |
|---|---|
| `schema` | `personal-coding/cost-rollup/1` |
| `basis`、`input_tokens_basis` | 上面口径的文字说明 |
| `scope` | `hosts`、`sessions`（有记录的会话）、`parents`、`children` |
| `requests_count` | 去重后的请求数 |
| `input_tokens`、`output_tokens`、`total_tokens`、`cache_read_tokens`、`cache_write_tokens` | 各字段已知请求之和 |
| `unknown_fields` | 至少一个请求缺失的字段；非空时各和是下界 |
| `unmapped_requests`、`coverage` | 阶段未归属的请求数；`requests_total`、`usage_complete`、`usage_complete_ratio`、`stage_mapped`、`stage_unmapped`、`stage_coverage_ratio`、`children_without_records` |
| `by_session` | 每会话一条：`scope`（`host`、`session`、`kind`、`parent`）、合计键、`children`、`with_children` |
| `by_model`、`by_query_source`、`by_stage` | 每个取值一条：`scope` 加合计键 |
| `observations` | 失败、重试、中止、坏行、其他记录类型、空文件与一致性计数；`records_without_request_id` 是去重后没有请求标识的请求数；`compactions`、`idle` 为 `null` |
| `source_paths` | 读过的记录文件 |

合计键指 `requests_count`、五个用量字段、`unknown_fields`、`unmapped_requests`。JSON 不含生成时间，同一输入重复运行的输出逐字节相同。

## 限制

- 记录布局未经 ZCode 公开文档确认，按 3.8.1 实测；宿主改字段名时表现为 `unknown_fields` 变多或 `other_record_types` 出现新类型，而不是报错。
- 只有写入 model-io 文件或子会话 transcript 的请求才被汇总。宿主日志里出现过的辅助请求（2026-12-17 在 devbox 见到 `project_memory_extract`）不在这些文件里，它们的用量未知，所以合计是实际用量的下界。
- 宿主会删除已结束会话的 model-io 文件（2026-12-17 在 devbox 实测，一个已结束会话的文件在约十五分钟内消失，宿主日志未写明原因）；记录不在磁盘上时只能报缺口，用完应及时聚合或另行留存。
- 同一主机的台账与 rollout 才能按时刻对齐；跨主机合并需分别运行并各自给 `--host`。
- devbox 实测（2026-12-18）：主会话的 model-io 记录每条带 `requestId`，`traceId` 在一个会话里是常量，不能当请求键；记录里没有 `error` 键。失败、非空 `error` 字段和 transcript 的 `stopReason` 取值只在合成测试里覆盖过，devbox 上没有留下任何 transcript。
- 本命令不在 `scripts/install.py` 的分发白名单里，只在源仓库可用；从其他文档链到本文件的入口和安装白名单由后续变更接入。
