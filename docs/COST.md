# 成本聚合口径

[成本聚合命令](#命令)把 ZCode 逐请求记录汇总成一份稳定 JSON，本文件是这份 JSON 的唯一契约。它回答的是「这张票实际用了多少 token」；[上下文读数](ZCODE.md#上下文读数)的 `last_request` 只是最近一次请求的上下文快照，不求和、不跨阶段累加，不能当账单。聚合与归档脚本（`cost_rollup.py`、`cost_archive.py`）只读，不写宿主记录，也不改 `scripts/evidence.py`、`scripts/workflow.py`；两者自 0.8.0 起在 `scripts/install.py` 的分发白名单里，随包安装，下文命令在源仓库和安装副本里路径相同（[安装](../README.md#安装)）；`scripts/workflow.py` 的 `stage-complete --cost` 通过 [`--stage-cost` 的累计读数](#阶段成本)接入本 JSON。

## 口径

- **唯一键**：宿主 + 会话 + `requestId`。同一请求被记了多次（子会话的 transcript 与它自己的 model-io 文件各有一份、同一根目录重复给出）只计一次，保留第一条字段齐全的记录，其余计入 `observations.duplicate_records_dropped`；被丢弃记录的用量与保留的不同时另计 `conflicting_duplicates`，并在 `observations.conflicting_requests` 列出这些请求的键，键是 `[宿主, 会话, 请求标识]`，没有请求标识的记录是 `[宿主, 会话, [记录文件, 行号]]`，同一宿主和会话下先列没有标识的；合计取第一条字段齐全的记录，不取平均；先读到的记录缺用量字段、后读到的记录齐全时取后读到的那条，被略过的是先前那条。没有请求标识的记录各自单列成一个请求，并计入 `records_without_request_id`，此时去重没有保证。子会话 transcript 的 `model_complete` 条目就是这样的记录：实测（2026-12-17 独立评审，767 条无一例外）它不带 `requestId`，`traceId` 在整个会话里是同一个值、`sequenceNumber` 恒为 0，都不能当请求标识。所以子会话同时留有自己的 model-io 文件和 transcript 时，同一个请求会从两份文件各算一次；`records_without_request_id` 大于 0 就表示合计里有去重不了的记录，读数方要自行核对，不能把合计当实际用量的下界。
- **输入含缓存**：`input_tokens` 是宿主 `inputTokens`，已含缓存输入；`cache_read_tokens`、`cache_write_tokens` 是它的组成部分，只报告、不再相加。`output_tokens` 另计。
- **total**：`total_tokens` 是宿主 `totalTokens` 原值之和，不重算、不推导。实测（devbox，ZCode 3.8.1，2026-12-17）`totalTokens` 等于 `inputTokens + outputTokens`；不相等或缓存之和大于输入的请求分别计入 `observations.total_mismatch_requests`、`cache_exceeds_input_requests`，由读数方判断口径是否仍成立。
- **缺数据不填零**：请求缺少某个用量字段时，该字段仍给出已知请求之和，并在该分组的 `unknown_fields` 列出，此时这个和是已知下界。`coverage.usage_complete_ratio` 是五个字段齐全的请求占比。没有任何记录的子会话列入 `coverage.children_without_records`，不显示成 0：`--all` 和选中父会话时都会把 `cli/agents/*/agent_*/` 下没有请求记录的子会话列进来；这个列表按会话 id 跨宿主合并，同名子会话在多个宿主上只列一次。
- **辅助请求**：宿主以自己名义发的请求（2026-12-17 在 devbox 见到 `project_memory_extract`、`session_title`）只记在每日日志的 `model.sdk.generate.completed` 事件里，每日日志按文件名 `cli/log/zcode-*.jsonl` 识别（实测命名为 `zcode-<日期>.jsonl`；只看文件名本身，路径上的目录叫 `zcode-*`，比如根目录叫 `zcode-test`，不会让 model-io 文件或 transcript 被当成日志），读的文件和算作日志的文件是同一批，一般不进 model-io 文件。两种选择都读根下的每日日志，事件按同一请求键并入去重：`--all` 取全部，`--session` 只取所选会话及其子会话的；记录文件里也有的请求只计一次，这些日志记录计入 `observations.auxiliary.records_also_recorded`；记录文件里的那份缺用量、合计取了日志里齐全的一份时，这个请求仍不算辅助请求。`observations.auxiliary` 给出这部分请求的数量、按 `querySource` 的分布和用量齐全占比，缺用量的请求照上条处理；事件里的响应正文不读。事件不带 `sessionId`、或它不是会话 id 的形状（`sess_<uuid>`、`sess_subagent_agent_<uuid>`）时无法归属，只在读到时计入 `auxiliary.unattributed_records`，不进合计也不归档；不带 `--root` 的归档 `rollup` 里它是 `null`，表示未知。
- **父子不重加**：主会话条目的 `with_children` 是父自身加全部子请求，每个请求只出现一次；子会话在 `children` 中单列，`requests_count` 等于父自身。子会话的父取自 `cli/agents/<父会话>/agent_<id>/` 目录，目录给不出时取映射文件的 `parent`；映射的 `parent` 只对子会话（`sess_subagent_agent_<uuid>`）生效，直接用 `--session` 选中子会话或用 `--all` 时同样生效。
- **阶段归属**：请求落在哪个窗口就归哪个阶段；不在任何窗口的请求标 `unknown`，计入 `unmapped_requests`，`coverage.stage_coverage_ratio` 是已归属占比。窗口取自映射文件：显式 `stages` 优先，其后是台账每个阶段第一次完成的时刻（`stages[].costs[0].cumulative.window.until`；没有累计读数、或读数整个是 `{"basis": "unavailable"}` 时是 `costs[0].at`；记了累计读数却读不出 `window.until` 的台账退出 2，不退回完成时刻），窗口左闭右开。台账不记会话标识，会话与台账的对应只能由映射文件给出，且默认两者同主机时钟。台账窗口的第一个从负无穷开始：最早那次阶段完成之前的全部请求（包括这张票开始之前的）都归到它；两个阶段完成时刻相同则按台账里的先后排列，后一个窗口为空、分不到请求；显式窗口彼此重叠时归先列出的那个。窗口只作用于映射里给出它的那个会话，不继承给它的子会话，子会话的请求要归属阶段须在映射里单独给出。按完成时刻开的窗只在 `stage-complete` 紧跟实际工作时才可信：完成时刻是事后补记时窗口会短到几秒甚至为空，请求被归到别的阶段（实测出现过 0.4 秒的 implement 窗口）；拿得到真实起止时刻时优先用显式 `stages`；拿不到时用[阶段成本](#阶段成本)读数，它的 `window.until` 是阶段工作结束、读数取出的时刻，`stage-complete` 事后补记也不移动它。
- **可观察才计数**：失败（`finishReason` 为 `error`，或记录、响应、transcript 负载里带非空的 `error`；`error` 为 `null` 或空不算）、中止（`finishReason` 为 abort/cancel 类）、重试（`attempt` 大于 1）按记录计数；没有留下记录的尝试不可见。transcript 条目的结束原因取 `payload.stopReason`；它不记 `attempt` 和模型，所以其中的重试不可见，这些请求在 `by_model` 里是 `unknown`。压缩与空转在 model-io 记录里没有标记，`observations.compactions`、`observations.idle` 为 `null`，表示未知而非 0。

## 命令

```sh
python3 scripts/cost_rollup.py --root ~/.zcode --host devbox --session sess_<uuid>
python3 scripts/cost_rollup.py --root ~/.zcode --all
python3 scripts/cost_rollup.py --root ~/.zcode --session sess_<uuid> --map /evidence/stages.json
```

`--root` 可重复，每个根是一个宿主，默认 `~/.zcode`；`--host` 给单个根指定宿主标签，不能为空，默认用根路径。被 `--session` 点名的会话必须在每个根下都有记录，任何一个根缺失即退出 1，原因里带该根的路径。同一路径给出两次时，带 `requestId` 的记录和没有标识的记录都按重复去重，合计不变；同一目录以两种写法给出则算两个宿主，全部请求各计一次。`--session` 可重复，主会话会带上它的子会话；`--all` 取根下所有有记录的会话和所有子会话目录，二者必须且只能给一个。两种选择都读根下的每日日志，其中的辅助请求按[口径](#口径)并入。每次运行在 stdout 打印一个 JSON 对象：成功退出 0；读不到时打印 `{"basis": "unavailable", "reason": …}` 并把原因写到 stderr，选择或映射有误退出 2，记录缺失、为空或不可读退出 1。

映射文件是 `{"sessions": {<会话>: {"ledger": "<task.json 路径>", "parent": "<父会话>", "stages": [{"stage": …, "from": …, "until": …}]}}}`，三个键都可省略，也可为 `null`；`from`、`until` 为 ISO-8601 时刻。整个文件在读入时检查形状：条目必须是对象，`parent`、`ledger` 必须是字符串，`stages` 必须是对象数组。任何一条不符即退出 2，原因里带会话、文件和出错的部分，没被选中的会话和没有记录的会话也算在内。同一会话出现在多个映射文件里时以后一个为准。

### 阶段成本

```sh
python3 scripts/cost_rollup.py --root ~/.zcode --session sess_<uuid> --map /evidence/stages.json --stage-cost implement
```

`--stage-cost <阶段>` 代替聚合，打印 `stage-complete --cost` 所需的文件 `{"basis": …, "cumulative": …}`：按上面的阶段归属把请求归到该阶段后求和，一个请求只计一次。必须且只能用一个 `--session` 点名一个主会话，子会话或 `--all` 退出 2。台账里还没有任何阶段完成时，这个阶段从负无穷开到读数时刻；显式 `stages` 里有它时窗口照映射；映射到同一台账文件的会话共用这个窗口，其余子会话的请求不归属。会话没有该阶段的窗口时退出 2、打印 `{"basis": "unavailable", "reason": …}`，不打印 0。

`cumulative`（`personal-coding/cost-stage/1`）：

| 键 | 含义 |
|---|---|
| `schema`、`basis`、`stage`、`session` | 读数为哪个阶段、哪个主会话而取 |
| `window` | `from`（负无穷时 `null`）、`until`（ISO-8601）、`basis`（`explicit` 或 `ledger`）；台账以后以它划定该阶段的边界 |
| `main_total`、`child_total`、`total` | 主会话自己的请求、子会话的请求、两者之和；各带合计键（`unmapped_requests` 除外）和 `failed_requests`、`aborted_requests`、`retried_requests`、`requests_without_usage` |
| `coverage` | 所选全部请求的 `requests_total`、`usage_complete`、`usage_complete_ratio`；归到该阶段的 `stage_mapped`、不在任何窗口的 `stage_unmapped`、`stage_coverage_ratio`；`children_without_records`。别的阶段的请求既不算已归属也不算未归属 |
| `unknown`、`lower_bound`、`compactions` | 未知项、读数是否只是下界、压缩次数（记录里没有标记，恒为 `null`） |

`lower_bound` 为真恰好是：有请求缺用量字段（`unknown` 含 `usage`）、有请求不在任何窗口（`unmapped_requests`）、或有子会话没有留下记录（`children_without_records`）；`compactions` 恒在 `unknown` 里。没有任何读数被填成 0。台账只接收 `schema` 为 `personal-coding/cost-stage/1` 且自洽的读数（`window.until` 是可解析的 ISO-8601 时刻，`window.from` 是可解析的时刻或 `null` 且不晚于 `until`，`session` 非空；`total` 等于 `main_total` 加 `child_total`、覆盖率与计数一致、`lower_bound` 与未知项一致，读不到的部分写 `{"basis": "unavailable"}` 且不配计数），或整个 `cumulative` 为 `{"basis": "unavailable"}`；`stage-complete` 另要求 `cumulative.stage` 等于正在完成的阶段，不符即拒绝这次完成。

`--cost` 文件是 `{basis, cumulative?, last_request?, main_total?, child_total?, tokens?, duration_ms?}`，`cumulative` 与 `last_request` 至少给一个。`last_request` 是[上下文读数](ZCODE.md#上下文读数)的快照，只说明最近一次请求的上下文大小，不与累计读数相加，也不从中扣除；只带它的旧文件照旧接收，`child_peak` 仍取各子上下文 `last_request` 的最高值。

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
| `observations` | 失败、重试、中止、坏行、其他记录类型、空文件与一致性计数；`records_without_request_id` 是去重后没有请求标识的请求数；`conflicting_requests` 是记录之间用量不一致的请求键；`auxiliary` 是辅助请求一节（`requests_count`、`by_source`、`usage_complete`、`usage_complete_ratio`、`records_also_recorded`、`unattributed_records`）；`compactions`、`idle` 为 `null` |
| `source_paths` | 读过的记录文件和每日日志 |

合计键指 `requests_count`、五个用量字段、`unknown_fields`、`unmapped_requests`。JSON 不含生成时间，同一输入重复运行的输出逐字节相同。

## 用量留存归档

[归档命令](#归档命令)把上面口径的逐请求读数留在自己的目录里，宿主删除记录文件之后仍能按同一口径复算。它只读 `--root` 下的宿主记录，只写字段白名单里的内容；这是应用层的另行留存，不改宿主配置，也不改宿主删除记录的行为。

- **目录与权限**：归档在 `~/.local/state/personal-coding/cost-archive/<宿主标签>/batches/`（`--archive` 可改），目录 0700、文件 0600。已经存在而权限偏宽的目录在下一次 `archive` 时收回 0700；`verify` 对仍偏宽的目录或文件报问题。
- **字段白名单**（`personal-coding/cost-archive-fields/1`）：每条归档项只有 `host`、`session`、`parent`、`request`、`when`、`model`、`query`、`attempt`、`finish`、`failed`、`usage`（五个用量字段）、`place`（记录文件的路径和行号）和 `record_sha256`（该记录行的 sha256）。提示词、响应、工具调用、错误文本和请求头一律不写。五个文本字段（`session`、`request`、`model`、`query`、`finish`）里有一个超过 200 字符的记录当作内容处理，不归档，只计入 manifest 的 `records_not_taken`。记录自带的 `sessionId` 不是会话 id 的形状时，记录文件里的记录归到它所在文件的会话；每日日志里的这类完成和不带会话的完成一样只计数，不归档。写批次之前每条归档项再过一遍 `verify` 用的白名单检查，有不过的整次退出 1、不写批次，所以归档不会写出让自己 `verify` 失败的批次。
- **manifest**：每个批次两个文件，`<批次>.entries.jsonl` 是条目，`<批次>.manifest.json` 认领它们；批次名是写入时刻加条目文件 sha256 的前 12 位。manifest 记 `entries_sha256`、`entries_count`、`created_at`、`retention_days`、`host`、`root`，每个来源文件的路径、大小、sha256、修改时刻、取到的记录数、坏行数和其他记录类型（`sources`），当次看到的无请求标识、重复、冲突、空文件和没有记录的子会话（`counts`），以及当次作为重复略过的每条记录（`duplicates`：宿主、会话、请求、记录位置、用量是否与采用的记录冲突；让位给后读到齐全记录的那条记在这里）。每日日志也是一个来源，它的 `other_record_types` 把其余日志行都记在 `unknown` 下，那是行数，不是记录类型。manifest 形状是 `personal-coding/cost-archive-manifest/2`；第一版形状没有 `duplicates`，分辨不出跨批的重复，按坏档处理。条目先落盘，manifest 最后写：中途崩溃只会留下没有 manifest 认领的条目文件，`verify` 会报出来。
- **保留期**：每批至少 30 天，默认 30；`--retention-days` 低于 30 退出 2，manifest 里的保留期低于 30 按坏档处理。
- **幂等与冲突**：请求键同上。再次 `archive` 只追加归档里没有的请求，已有的计入 `entries_already_archived`，没有新请求就不写批次。同一请求键在归档里已有、而 `when`、`model`、`query`、`attempt`、`finish`、`failed`、`usage` 里任何一项不同时，整次运行退出 3，不写任何批次，先归档的值保留。
- **单写者**：`archive` 不加锁，按同一归档目录同一时刻只有一个 `archive` 在跑使用。两个 `archive` 交错运行时都会把同一批新请求当作未归档（合成探针，2026-12-18）：写入时刻不同就各写一个批次，条目重复，`verify` 通过，`rollup` 按请求键合并后合计不变，`duplicate_records_dropped` 和 `archive.entries` 变大；写入时刻与条目摘要都相同时两个批次同名，后写的在写 manifest 时因文件已存在退出 1，条目文件被内容相同的那个覆盖。需要并发时由调用方加锁或串行调度。`cleanup`、`verify`、`rollup` 与 `archive` 交错运行的组合没有测过。
- **坏档**：`verify` 逐批核对 manifest 的形状和各项取值（`sources`、`counts`、`root`、`duplicates`、创建时刻和保留期，取值不是写入器会写的样子即算）、条目文件的 sha256 和条数、每条的字段白名单（`session` 和 `parent` 须是会话 id）、文件权限（条目、manifest 和清理日志须 0600，目录 0700）、缺件（有条目没有 manifest，或有 manifest 没有条目也没有清理记录）、多余文件和清理日志，任何一项不符即退出 1。`archive`、`cleanup`、`rollup` 在归档不通过 `verify` 时拒绝执行，不会跳过坏的批次继续算。
- **清理**：`cleanup` 只删超过保留期的批次的条目文件，manifest 和 `cleanup.jsonl` 保留。每删一批先向 `cleanup.jsonl` 追加一条记录（宿主、批次、条目 sha256、条数、批次创建时刻、保留期），删了条目的批次在 `verify` 里是 `cleaned`，复算时不再计入。
- **回滚**：清理之前留一份归档目录的副本。把副本里的 `<批次>.entries.jsonl` 放回原位，`verify` 见 sha256 与 manifest 一致就重新认作 `present`，`rollup` 随即把它算回来，清理日志不用改。要撤销一次归档，把该批次的条目文件和 manifest 一起移走（只移条目会报缺件），来源文件还在时之后的 `archive` 会把这些请求重新归档。

### 归档命令

```sh
python3 scripts/cost_archive.py archive --host devbox
python3 scripts/cost_archive.py archive --root ~/.zcode --host devbox --retention-days 60
python3 scripts/cost_archive.py verify
python3 scripts/cost_archive.py cleanup --dry-run
python3 scripts/cost_archive.py cleanup --host devbox
python3 scripts/cost_archive.py rollup --all
python3 scripts/cost_archive.py rollup --all --root ~/.zcode --host devbox
python3 scripts/cost_archive.py rollup --session sess_<uuid> --map /evidence/stages.json
```

`archive` 读 `--root`（默认 `~/.zcode`），`--host` 是必填的宿主标签（字母、数字、点、下划线、连字符），它的批次放在这个标签之下，标签也是请求键的一部分。`cleanup --dry-run` 只列出会删的批次，`cleanup --host` 只处理一个宿主。`rollup` 的 `--session`（可重复）与 `--all` 必须且只能给一个，含义同聚合命令；带 `--root` 时只能给一个根，并且必须用 `--host` 说明它的归档写在哪个标签下，归档与活记录按请求键合并，两处都有的请求只计一次。

每次运行在 stdout 打印一个 JSON 对象：成功退出 0，选择有误退出 2，冲突退出 3，读不到、没有记录或归档不通过 `verify` 退出 1。读不到时打印 `{"basis": "unavailable", "reason": …}` 并把原因写到 stderr；`verify` 例外，它总是打印自己的报告（`ok`、`problems`、每个批次的 `state`），结果由退出码表示。`rollup` 打印[JSON](#json)一节的全部键，另加一节 `archive`：`root`、`hosts`、`batches`、`entries`、`sources_archived`、`sources_still_live`、`sources_rotated`、`records_not_taken`。合计跨宿主，`--host` 不过滤归档：`hosts`、`batches`、`entries`、`records_not_taken` 说的是读到的全部批次，不论宿主。`sources_archived`、`sources_still_live`、`sources_rotated` 只数 `--host` 的批次（没给 `--host` 时数读到的全部批次）：别的宿主的来源路径是另一台机器上的文件，同一路径在本机存在与否不说明 `--root` 下还剩什么。没有 `--root` 时 `sources_still_live`、`sources_rotated` 为 `null`。归档里的 `duplicate_records_dropped` 和 `conflicting_duplicates` 把读到的各批 manifest 的 `duplicates` 与活记录合在一起，按记录位置去重：一条记录无论几个批次都见过只计一次；各批 manifest 的 `counts` 仍是它当次所见。带 `--root` 时活记录与归档条目按请求键合并，每个活记录都对上一条归档条目，所以这两个数会接近活记录数。坏行数和其他记录类型不进 `observations`，在 manifest `sources` 各来源的 `bad_lines` 和 `other_record_types` 里，`counts` 里没有它们。归档脚本与聚合命令一样在 `scripts/install.py` 的分发白名单里（0.8.0 起），安装副本的 `scripts/` 下同样可用。

## 限制

- 记录布局未经 ZCode 公开文档确认，按 3.8.1 实测；宿主改字段名时表现为 `unknown_fields` 变多或 `other_record_types` 出现新类型，而不是报错。
- 辅助请求只在每日日志里有记录，而日志不随宿主一直保留：早于现存日志的这类请求不可见，所以合计仍是实际用量的下界。日志事件的名称与字段未经 ZCode 公开文档确认，按 3.8.1 实测；宿主改字段名时表现为 `auxiliary.requests_count` 变小或为 0，而不是报错。
- 归档 manifest 不保留无会话的日志记录数：不带 `--root` 的归档 `rollup` 里 `auxiliary.unattributed_records` 为 `null`，带 `--root` 时只数现存日志里的。
- 宿主会删除已结束会话的 model-io 文件（2026-12-17 在 devbox 实测，一个已结束会话的文件在约十五分钟内消失，宿主日志未写明原因）；记录不在磁盘上时只能报缺口，用完应及时聚合或另行留存。
- 同一主机的台账与 rollout 才能按时刻对齐；跨主机合并需分别运行并各自给 `--host`。
- devbox 实测（2026-12-18）：主会话的 model-io 记录每条带 `requestId`，`traceId` 在一个会话里是常量，不能当请求键；记录里没有 `error` 键。失败、非空 `error` 字段和 transcript 的 `stopReason` 取值只在合成测试里覆盖过，devbox 上没有留下任何 transcript。
- 真实样本的证据缺口：PR #16 描述引用的 devbox 只读样本（128 个请求 = main_turn 76 + project_memory_extract 35 + session_title 17，辅助请求 52 且用量齐全 52/52，`usage_complete` 126/128）只留在仓外证据目录的一段对比摘要里，原始 JSON 没有随变更留存，本机已无法按同一组记录复算，引用时按证据缺口对待。仓外留存的两次较晚读取是 162 个请求 = 110 + 35 + 17（辅助请求 51 且用量齐全 51/51，`usage_complete` 161/162）和 140 = 88 + 35 + 17（辅助请求 52 且用量齐全 52/52，`usage_complete` 140/140）：辅助部分与上面一致，主会话部分随会话进行而变化，两次都不是那组数字，也不能代替它。
- 两个脚本 0.8.0 才进入分发白名单：版本号为 0.7.2 的安装副本（26 个或 35 个受管文件）里没有它们，重跑安装命令升级后才有。
