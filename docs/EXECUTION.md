# 生成清单与推进阶段

这是合作式执行工具：规则负责从已查证事实合成义务，Agent负责提取事实、执行方法和判断内容。CLI通过不证明自然语言选路或执行质量。任务状态留在仓外，安装副本与源码采用同一组规则。

## 建立计划

首次读取 [规则源](../scripts/workflow_rules.json)，将相关事实及依据写入 facts.json。规则源各阶段声明的 `obligations` 必须与其 `components` 推导出的映射一致：`plan` 与 `doctor` 先对规则源的全部阶段校验（含本次事实未选中的阶段与 question intent），再按事实选阶段，遇到不一致的规则源直接拒绝；未声明 `obligations` 的阶段取推导出的映射。台账面向 WORKFLOW.md 全路径任务；满足其小改硬判据的轻量任务不建 facts、计划与回执，保留检查日志和验证性本地提交即可，判据失守再进入本节流程。没有提供的可选布尔事实按 false 处理，所以 Agent 必须复核遗漏；goal 是原请求的具体目标。 推翻、替换或实质改写既有 ADR 或设计契约时填 `formal_decision=true`，即使任务入口是 bug 修复。以旧 ADR 和复现证据为依据，在写新 ADR 或实现前完成计划生成的 `fact-review`。修补 ADR 错字、链接或忠实执行已批准决定沿用原事实。实施中才发现设计反转时先 replan，再继续该阶段。component_sources 是实际可读的规范组件路径，只接受组件文档（[来源登记](COMPONENTS.md#来源登记)）：`SKILL.md` 须在与组件同名的目录下，平铺的 `<name>.md` 可用，不能指向另一目录的 `SKILL.md` 或本工具的发布文档及其改名副本。实际文件存在不表示宿主有原生调用能力。接续已有完整实现时明确填 `existing_implementation` 与 `implementation_complete`，计划跳过implement，只补缺失的验收/评审，preflight 与其他票一样按依赖绑定（未给依赖文件则回退绑定完整树）；事实本身仍需在preflight核验。台账各子命令的参数语义（取值含义、何时必填）以 `python3 scripts/evidence.py <命令> --help` 为准，本文不逐项重复。

```json
{
  "task_id": "cli-empty-input",
  "goal": "空输入返回约定错误而不抛异常",
  "conditions": [
    {"id": "empty-input", "source": "/project/docs/SPEC.md", "locator": "CLI / 空输入",
     "requirement": "空输入返回约定错误而不抛异常", "target": "local CLI fixture"}
  ],
  "facts": {
    "intent": {"value": "implement", "evidence": "用户请求"},
    "bug": {"value": true, "evidence": "已运行的复现日志"},
    "behavior_change": {"value": true, "evidence": "空输入契约"},
    "nontrivial": {"value": true, "evidence": "影响CLI错误行为"}
  },
  "component_sources": {"tdd": "/skills/tdd/SKILL.md", "diagnosing-bugs": "/skills/diagnosing-bugs/SKILL.md", "code-review": "/skills/code-review/SKILL.md"},
  "max_attempts": 3
}
```

```sh
python3 scripts/evidence.py plan --repo /project --facts /evidence/facts.json --record /evidence/task.json
python3 scripts/evidence.py next /evidence/task.json
python3 scripts/evidence.py next /evidence/task.json --json
```

显示目标、修订号、阶段、所需组件、出口和状态；详细身份留JSON。next选择依赖齐备的首项；必要业务澄清不阻塞独立research。多单元的真实票依赖图留spec，工具不调度独立票组。已有实现仍先核验，适用时用reuse满足对应阶段，不能重新施工。预算耗尽保持受阻，继续其他已就绪项。修复根因并保留证明后，可用 `stage-resume --stage <id> --reason <具体修复> --proof <复验依据>` 开启唯一一次新的有限重试周期；旧失败次数保留在attempt_history。再次耗尽后需新任务及重新审查范围，不可继续清零重试。

多票批量（一次会话收尾多张独立票，如「做完当前 open issues」）不按票各建台账，用单份 facts 承载整批：goal 写明批次范围，conditions 按票前缀分组（如 `56-1`、`47-2`），source 各指向对应原票条件的本地快照；异构票（修复 / 调查 / 功能混批）facts 取并集并在 evidence 注明混合依据，观测逐条件归位，finish 按全部条件收口。票按装进一个新窗口定大小（[按票换新](CONTEXT.md#按票换新)）。计划落成即进入 [按票换新](CONTEXT.md#按票换新)：每张票一个新的实施子上下文、各自 worktree 隔离，共享 seam 的票按依赖串行。会话以 handoff 文件接手多票收尾时入口相同：按 handoff 内票清单生成上述单份批次 facts，plan 后走同一条按票换新；handoff 是接续载体不是免账凭证，缺的事实先补查再入账。批量入口缺这一形状时，会话容易整体绕开台账另做手工收口（2026-11-22 实测：4 票收尾会话未建账，证据散落无状态机）；不要因票多而弃账，形状不合适就修订 facts 而不是绕开。

台账与证据目录放在仓外的持久位置：系统临时目录（/tmp、$TMPDIR 等）会被定期清理，`plan` 与 `finish` 拒绝此类路径；项目同级 `.personal-coding-evidence/` 或 `~/.local/state/personal-coding/<repo>/<task>/` 是可用约定。合成测试以 `PERSONAL_CODING_ALLOW_VOLATILE_RECORD=1` 显式豁免。

## 记录执行与阶段出口

阶段就绪时先读取完整组件原文或从宿主原生调用，立即保留加载记录。执行阶段后保存实际产物并登记回执。组件事件采用JSON：`task_id, stage_id, component, source, mode, status`；status只能成功事件才用success。宿主观察器生成的事件还保存session/tool身份、原始载荷指针。手工整理的read事件必须注明其声明性质，不能称宿主自动观察。native/read事件检查任务、阶段、组件、模式及规范源路径；这些字段仍不是防伪签名。

```sh
python3 scripts/evidence.py component-event /evidence/task.json --stage implement --obligation tdd --mode read --source /skills/tdd/SKILL.md --proof /evidence/red-green.md --status success
python3 scripts/evidence.py stage-receipt /evidence/task.json --stage implement --obligation tdd --mode read --verification pass --source /skills/tdd/SKILL.md --input /project/cli.py --event /evidence/tdd-event.json --artifact /evidence/red-green.md --adaptation pc-0.3 --out /evidence/implement-1.json
python3 scripts/evidence.py stage-complete /evidence/task.json --stage implement --receipt /evidence/implement-1.json --cost /evidence/implement-1-cost.json
```

上面的命令是逐条的示例，不是从一份新计划连着跑完的脚本：`component-event` 把事件写到 `<台账>.events/manual-<序号>.json` 并打印这个路径，`stage-receipt` 的 `--event` 指的是另存的一份副本（可省略，见下文）；`stage-receipt` 靠 `--input`（或 `--pin-input`）绑定与本阶段有关的文件，缺了退出 2（`Stage needs relevant input files`）；`stage-complete` 只在该阶段的前置阶段都完成后登记，前面的 preflight、diagnose 还没完成时退出 2（`Dependencies unmet`）。

每项所需组件先登记事件，再提交一份receipt；无专业组件用 obligation `output`，此时不需要事件文件，也不带 `--source`（读 WORKFLOW 等流程文档不是组件回执）；组件回执创建时即核对登记的规范源路径；登记的源必须是组件文档（[来源登记](COMPONENTS.md#来源登记)），plan 登记与修订、doctor、component-event、stage-receipt 和回执核验一律拒绝本工作流文档、其改名副本、工具安装目录内的文件和其他文件名。component-event 的 `--proof` 必须是实际执行证据（红绿日志、评审报告等），本工作流自身文档（含改名副本）与组件源文件副本会被拒绝。`--event` 可省略：省略时组件义务自动选用本任务最新登记的同阶段、同组件、同 mode 成功事件；显式传入时必须是 component-event 产出的 JSON。native只能来自宿主事件；read/reuse手工事件标为agent声明并关联执行核验文件。事件必须登记于当前任务且与任务、阶段、组件、模式、规范源路径/hash相符。ZCode开始观察后，手工事件不能替代宿主事件。证明文件和receipt仍是调用者声明，不能证明思考质量。输入选择与结论有关文件；最终 verify、两轴评审及close自动绑定完整Git树。实现阶段选有关文件，后续无关改动不会让历史事实永久失效。preflight 绑定基线提交（须留在当前历史中）、核验工具、规则与所读依赖文件（`--input`/`--pin-input`）：纯实现改树或新增提交不失效，基线被改写、工具升级、规则或依赖文件变化才重跑；核验工具按模块名比对当前运行工具的 hash，记录中的旧路径不再是依据——换用改动过的副本即失效，内容未变的副本或原工具照常通过；未给依赖文件则绑定完整树。`--pin-input` 必须在检查之前确定。命令输出直接重定向落盘（`>> 日志 2>&1`），退出码单独回显进日志，不经 tee 转手。

关键检查用 `run` 直接传 argv（不经 shell；不要把检查写成 `| tee`/`| tail`，完整输出由 `run` 写入 `output.log`）；v2 记录检查加 `--version 2`，步骤入口只能是 argv 字符串数组且每步 `argv[0]` 必须精确等于被检仓库根 `trusted_executables.json` 中 `trusted_executables` 列出的绝对路径；多步检查用 `--steps <json>`（`{"steps": [["/abs/exe", "arg"], ...]}`，每步独立 argv 列表），仓库配置的固定 argv 数组模板可用 `--template <name>`：

```sh
python3 scripts/evidence.py run --repo /project --out /evidence/check-1 -- python3 -m unittest discover -s tests -v
# v2 需先在 /project/trusted_executables.json 提交经代码审查的仓库配置，例如：
# {"trusted_executables": ["/usr/bin/python3"], "templates": {"unit-tests": ["/usr/bin/python3", "-m", "unittest", "discover", "-s", "tests", "-v"]}}
python3 scripts/evidence.py run --version 2 --repo /project --out /evidence/check-v2 -- /usr/bin/python3 -m unittest discover -s tests -v
python3 scripts/evidence.py run --version 2 --repo /project --out /evidence/check-v2-steps --steps /evidence/steps.json
```

v2 不对证据命令做 shell 解释、不组合管道；每步成败由直接 exec 退出码确定，不存在吞错路径；子程序内部管道属该程序责任，不在本闸门范围。该验收句限定于步骤入口（直接 argv、`--steps`、`--template`）；#12 首期 `--stages` 阶段计划是另一契约：runner 自己用直连管道连接单层管道的相邻段，不经 shell，见[受限阶段管道](TOOLS.md#受限阶段管道v2---stages12-首期)。v2 不接受 `command` 字符串，无管道、重定向、通配、变量展开或命令替换；每步 `argv[0]` 必须精确等于被检仓库根 `trusted_executables.json` 中 `trusted_executables` 的绝对路径（字符串精确匹配，不经 PATH、不做路径解析；裸名、相对路径、未列路径、`bash -o pipefail -c` 等 shell 模板全部拒绝并给改写/配置指引）。仓库配置 `trusted_executables.json` 随仓库提交并按代码审查，runner 不做沙箱也不把它当不可信输入；v2 无缺省白名单，缺失、空、格式错误、相对/非规范化路径、重复项或坏 `templates` 一律 fail-closed 拒绝。配置 schema 为 `{"trusted_executables": ["/abs/exe", ...], "templates": {"name": ["/abs/exe", "arg", ...]}}`；`templates` 可选、为固定 argv 数组（`argv[0]` 精确命中白名单、不进行变量展开）。执行采用直接 execv/execve（不经 shell、无 `shell=True`、无 `shutil.which` 或 PATH 解析）；runner 自行记录每步 stdout/stderr 与 returncode（`step-<n>.stdout.log`、`step-<n>.stderr.log` 与 `result.json` 的 `version: 2`/`steps`），某步退出码即该步成败，任何步骤非 0 则整个 run 失败并保留首个非 0 退出码；不存在 shell 管道吞错路径。子程序（如 python3）内部自行起 shell 或管道属该程序自身责任，其退出码即步骤退出码，不在本闸门责任范围；需要管控另立静态检查或后续票 `shanyuhai007-netizen/personal-coding-workflow` issue #12。v2 规则细节与拒绝/迁移说明见 [TOOLS §可靠检查](TOOLS.md#可靠检查) 与下文「评审轮与命令执行」；v1 默认 `run` 保持原行为不读取配置。

早期组件回执（diagnose/web/react 等）按当时相关文件绑定，预期修改不应设计成回折，两条低成本路径：

- **预定修改对象在回执落成时封存**：`stage-receipt --pin-input <path>` 把该输入的字节副本存入 `<回执名>.inputs/`，身份绑定快照而非活文件。任务随后按计划修改该文件不再使回执待验证；快照被改动即失效。tree 绑定阶段（verify、两轴评审、close 等）不接受 pin——最终证据仍须对应最终交付树。
- **语义未变仅 hash 变化时重录**：`receipt-refile --receipt <旧回执> --stage <id> --reason <语义未变的依据> --out <新回执>` 以当前 hash 重发。工具逐字复制其余字段、封存源回执 hash、记录变更路径，agent 只确认语义。仅 file 绑定回执可 refile；tree/条件绑定的失效必须重做对应工作。同一文件不能同时作为 `--input` 与 `--pin-input`。源回执自带的检查按当前树逐条复核：已过期、失败或缺失的移除并记入 `refile.dropped_checks`，仍通过者与新的 `--check` 一并保留；新 `--check` 无论输入是否有变化都在当前树上核验，不通过则拒绝（退出 2）且不写新回执。doctor 门控的阶段（interaction-verify）重录后必须仍带 doctor 检查，重录无法补加，缺失即拒绝，此时新建回执；verify 阶段绑定完整树，其回执不可 refile。

每次next/完成/finish重新核验输入、源、产物、事件hash和前置条件。变化使相关项及依赖返回待验证；仅因依赖回折的阶段在依赖恢复且回执仍可验证时自动回升通过（降级与回升均记入台账 `invalidation_history`/`revalidations`），计划修订显式要求的 preflight 重核（`recheck_required`）不被自动回升替代，需重新 stage-complete 才清除。旧回执保留。

verify receipt另外必须提供至少一个 `--check /evidence/check/result.json`，来自 [run工具](TOOLS.md#可靠检查)，当前树、原退出码及日志hash均核验。interaction-verify 回执另须 `--doctor-check <run result.json>` 提供捕获的 doctor 检查（消费项目契约 Doctor 字段，证明运行实例为当前工作区/代码/端口/隔离数据集），校验口径与 verify 检查相同；契约缺 Doctor 字段时按缺组件降级，交互条件保持未验。doctor 失败进入阶段预算与 stage-resume 单周期封顶，不无限重试。实际产品路径、服务环境和模型质量仍需对应产物，空泛pass声明不能替代它们。独立阶段加 `--independent --reviewer-id <独立上下文ID>`，Standards与Spec必须不同上下文；字段是声明，独立性还须回查原始执行记录。同代理的第二遍自查不是独立上下文：不加 `--independent`，只作补充并注明受限，不能满足独立阶段。取不到独立上下文时以 degraded 回执记录限制并提交，评审阶段不判通过，预算耗尽后任务收 `BLOCKED`；评审深度与披露见 [评审输入](../ADAPTERS.md#评审输入)。

reuse提供 `--reuse-check <当前适用性核验文件>`；所需组件仍须对应源。degraded、失败、unknown不能满足必需阶段。receipt输出路径不可重用，以便保留返工历史。

阶段成本：全路径阶段每次 `stage-complete` 都带 `--cost <json文件>`，其中的 `last_request` 是上下文读数：最近一次请求的上下文大小。读数只有两种形状：`{"tokens": 非负整数, "basis": "来源、会话或回合范围、是否含缓存输入"}`，或读不到时写 `{"basis": "unavailable"}`，不估数；台账原样保存。缺 `--cost`，或既没有 `last_request` 也没有 `cumulative` 的完成被拒绝。其余字段 `basis` 必填（说明计量来源），`tokens`/`duration_ms` 可选、取非负数。成本存入阶段 `costs`，与完成时间戳一起保留历史；回执落成另记 `at` 时间戳，下轮可按阶段分解墙钟与 token。声明不是工具观测，口径以 basis 自述为准，评审可核对。逐请求用量、`--stage-cost` 的阶段归属和用量留存归档的口径见[成本口径](COST.md)。

成本文件是一个完整的对象：顶层 `basis` 都要有，`last_request` 与 `cumulative` 至少一个（`cumulative` 是到阶段边界的累计用量，由 `cost_rollup.py --stage-cost` 产生，形状与校验见 [COST.md](COST.md#阶段成本)；`last_request` 只是末次请求的快照，不求和）；上面两种读数形状只是 `last_request` 这一个字段的值，单独拿它当整个文件会被拒绝。两种情形各一例，数字为合成值。读到的：

```json
{"basis": "宿主 rollout 记录里最近一次请求的上下文大小，含缓存输入",
 "last_request": {"tokens": 2000, "basis": "rollout 末次 main_turn 请求的 inputTokens，含缓存输入，会话 sess_11111111-1111-4111-8111-000000000001"}}
```

读不到的：

```json
{"basis": "宿主记录已被轮转，本次请求读不到",
 "last_request": {"basis": "unavailable"}}
```

ZCode 上由 `python3 scripts/zcode_reading.py --json` 直接生成这两种文件（读不到时顶层 `basis` 也是 `unavailable`），见 [上下文读数](ZCODE.md#上下文读数)。

上下文读数与成本分开记：`last_request` 是末次请求的快照，只用来判断接近、到线和压缩前后的变化；`cumulative`、`main_total`、`child_total` 是累计用量，属于成本，另列台账，不参与阈值判定；成本汇总里的 `compactions` 仍在 `unknown` 里，表示未知。检查点（何时读见 [WORKFLOW §4](../WORKFLOW.md#派工模板) 的上下文与资源预算）每次在任务记录里记一行，证据指针指向仓外证据目录。数字为合成值：

| 阶段 | 检查时间 | session | kind | source | completed_at | basis | last_request.tokens | 预计增量及依据 | 动作 | 证据 |
|---|---|---|---|---|---|---|---|---|---|---|
| thinking | 2026-12-19T10:05:00Z | sess_11111111-1111-4111-8111-000000000001 | main | `<root>/cli/rollout/model-io-<id>.jsonl` | 2026-12-19T10:01:00.000Z | main_turn 的 inputTokens，含缓存输入 | 141200 | 约 8k：下一步读三份文档的行数 | 未接近，继续 | reading-thinking-02.json |
| verify | 2026-12-19T10:40:00Z | sess_11111111-1111-4111-8111-000000000001 | main | `<root>/cli/rollout/model-io-<id>.jsonl` | 2026-12-19T10:38:00.000Z | main_turn 的 inputTokens，含缓存输入 | 149000 | 未知：测试输出量没有估算 | 读数未到线，增量未知，缩段复测 | reading-verify-01.json |
| verify | 2026-12-19T10:55:00Z | sess_11111111-1111-4111-8111-000000000001 | main | 无（记录文件不在） | unavailable | unavailable，`reason` 写读不到的原因 | unavailable | 未知 | 读数缺失，标未知并人工核对，不补零 | reading-verify-02.json |

读数缺失或串会话时这一行照记，`last_request.tokens` 写 unavailable，动作写人工核对；样例见 [验收样例](ACCEPTANCE.md#缺数或串会话)。

close 阶段在 `last_request` 之外另按来源记录可选的 `main_total`、`child_total`，形状相同，读不到同样写 unavailable：`last_request` 的末值反映末次请求大小，`main_total` 对任务覆盖的逐请求用量求和。子上下文返回时先保存该回合用量和原始记录指针，再发送继续消息，防止宿主覆盖 transcript。派出子上下文的全路径阶段，`stage-complete` 另带 `--child-cost <json文件>`（可重复），每个子上下文一份它自己的成本文件；台账取其中 `last_request` 读数的最大值，记为本阶段 `costs` 最新一条的 `child_peak`，形状同 `last_request`，全部读不到时写 unavailable，不估数。

## 修订、收口和副作用

范围变化后更新facts，重新plan并提供 `--reason`。阶段义务取并集，修订不能静默删除欠项；原始facts与理由保留。规则hash变化必须显式迁移记录；当前版本不支持自动规则迁移，使用原版本完成旧任务，或另建计划明确核验复用旧成果。绑定已发布规则版本（如 0.7.2）的旧台账由原写入者收口，旧证据不覆盖；读取与 `stage-complete`/`finish` 沿用其写入时的规则语义（output 回执携带 `--source`、固定输入与检查先后的旧写法照旧核验，新写回执照旧接受），回执来源、组件来源登记与固定输入规则只约束当前规则的记录，旧台账的 doctor、component-event、stage-receipt 与回执核验因此口径一致；修订须用原版本工具或另建计划。无法识别的规则 hash 一律拒绝（退出 2），不按新规则接受。`receipt-refile` 只在输入等价可证时重建引用：有变化的输入必须附在当前树上通过的 `--check` 结果，仅凭理由不能换哈希。轻量任务提交前用 [lightweight-check](TOOLS.md#只读预检与轻量判路) 按实际 diff 重判，失守转本节流程。

```sh
python3 scripts/evidence.py finish /evidence/task.json
```

仅所有必需阶段及下节原始条件的有效观测齐备时写VERIFIED。 交付前按 [WORKFLOW §5](../WORKFLOW.md#5-验证评审与修复) 重读并核对最终树。启用 ZCode 适配时，交付命令另核验 finish 后同会话对已安装 WORKFLOW.md 的完整读取。未运行finish时，已启用的 [ZCode适配](ZCODE.md) 会在Stop反馈缺项；其他端无此自动保障。外部授权单独记录，不由VERIFIED授予。原始兼容命令validate只校验v0.2记录，不具备义务覆盖或宿主约束，不能代替新计划收口。

## 原始条件与逐项观测

`conditions` 是项目既有验收入口的引用投影，每项必需：稳定 `id`、可读本地 `source`、原文位置 `locator`、条件原文 `requirement`、约定实例/环境 `target`。远端条件先保存允许本地留存的原文快照，注明 URL/版本。source 相对 facts.json 解析；工具保存其 hash，不解析自然语言。覆盖是否完整、投影是否忠实由 preflight 及独立评审核对，不能靠改 target 或用替身放宽原条件。纯问答不要求 conditions；旧实施计划需显式 replan 补齐。

实际验收后复用既有日志/产物，写 JSON 观测列表。`pass/fail` 需要实际触发的 `behavior`、与原条件一致的 `target`、具体 `observation` 及非空原始 `evidence` 文件路径列表；`fail/unknown` 另写具体 `next_action`。`unknown` 未执行时可只写下一动作，已尝试时保留观察及原始证据；报告中提供的这些字段也会保存和展示。证据路径相对报告文件解析。每次报告使用新文件保留旧原文。

```json
[
  {"id": "empty-input", "status": "pass", "behavior": "在 CLI 输入空字符串",
   "target": "local CLI fixture", "observation": "返回约定错误，进程未抛异常",
   "evidence": ["empty-input.log"],
   "numbers": [
     {"claim": 21, "kind": "exact", "source": "empty-input.log", "pattern": "\\bok\\b", "compute": "count"},
     {"claim": 95.2, "kind": "approx", "tolerance": 0.5, "source": "empty-input.log",
      "numerator": "\\bok\\b", "denominator": "\\b(ok|FAIL|ERROR)\\b", "compute": "ratio", "scale": 100}
   ]}
]
```

观测引用的关键数字（测试计数、比例、中位数等交付物会转述的量）用 `numbers` 声明做机械重算：每项绑定封存源文件（通常是 [run工具](TOOLS.md#可靠检查) 的 output.log；路径相对报告解析，保存 hash）、提取正则（Python `re`，有捕获组时取第一组）与重算方式——`count`/`sum`/`mean`/`median`/`min`/`max` 对提取值计算，`ratio` 用 `numerator`+`denominator` 两个计数模式相除（可选 `scale`，如百分比 ×100）。两级判据防误报：`exact`（默认）按声明位数四舍五入后必须与重算值一致；`approx` 必须给出非负 `tolerance` 且重算值落在容差内。重算失败的观测降级为 `unknown`（对应条件回到未验），不新增硬阶段；源文件事后变化由 hash 校验拦截。声明由调用者撰写，工具只保证「该数字可从该封存样本重算」，单位、分桶与口径仍是评审义务。evidence 与 numbers 的 source 只引稳定文件（回执、封存日志、事件文件）；不引用随后续登记重写的活文件（如台账本身），否则验收一登记就过期。

```sh
python3 scripts/evidence.py acceptance /evidence/task.json --report /evidence/observations-1.json
python3 scripts/evidence.py finish /evidence/task.json
```

acceptance 只登记观测及当前完整树，不授予完成；缺项可先登记，finish 逐项拒绝缺失、失败或未知条件。工具自动保存报告/证据 hash、原条件及树身份；原文、证据或代码变化使旧观测失效。修订条件必须 replan 并写具体 reason，历史保留前后投影；同标签改写也需重新核验。观测变化会让两轴评审和 close 待验证，最终报告在评审前固定，返工后更新并复审。

收口直接展示每项条件、行为、目标版本/实例/环境、观察、证据及剩余动作。 通过数从对应日志提取，归属以 `run` 的 `tree_before` / `tree_after` 为准。两者均与交付树一致时才列为终树检查。多票批量下每票的 run 检查以其自身 worktree 的 `tree_before` / `tree_after` 归属，评审树＝检查树＝该票提交树，票间无需 stash 互让。文件数从最终评审快照对应的 base→tree Git 差异重算，采用相同重命名口径。树身份只能证明对应的本地代码；部署版本、真实服务实例和样本范围由原始证据及 reviewer 核对。只要求本地修复时 target 使用约定本地实例；生产发布状态单列。原请求要求生产故障消失时保留该条件，未复验不能以本地测试替代。

评审材料按 [评审输入](../ADAPTERS.md#评审输入) 提供相关原始证据；两轴盲审默认两个独立新会话串行、隔离执行并在双方交卷后公开，隔离验证、留证与无效重做条件见 [WORKFLOW §5](../WORKFLOW.md#5-验证评审与修复)。登记各就绪评审轴的组件加载后，运行 `review-input <task.json> --stage standards|spec-review`，把返回的 JSON 连同实际验收报告、日志与快照交给 reviewer。派发即留痕：每次派发在该阶段的 `review_rounds` 里追加一条记录（评审身份与时间，结果先为空），stdout 仍只打印那个 JSON 对象，轮次信息打到 stderr。上一轮还没有结果时不发下一轮的输入：身份相同则照常打印对象并提示在等结果，身份不同则拒绝，先登记上一轮的结果或作废它。每个评审轮三种结果：`stage-complete` 成功登记为 `passed`；报告绑定当前输入、`reviewer_id` 一致而 verdict 为 fail 的完成登记为 `failed`；`review-input --void-reason <理由>` 把没有结果的评审轮标为作废并记下理由和时间，再派发新的一轮。reviewer 报告的 `findings` 每条须有已知严重度：v1 记录取 `blocking`（必要项）或 `suggestion`（建议项）；v2 记录取 `P0`/`P1`/`P2`/`P3`（兼容 `blocking`/`suggestion` 别名），分类与计数见 [v2 合并安全闸门](#v2-合并安全闸门显式选版)。条数随结果一起登记（v2 另记经独立确认非阻断的 P2 `conditional` 数）；verdict 为 pass 的报告不能有必要项，这一条由台账检查。必要项的判定标准在 [评审输入](../ADAPTERS.md#评审输入)。两轴评审的派发以登记在案且全部 pass 的验收为前提；交付树或验收登记变化会使已通过的评审回到待验证，复审绑定新树与最新验收。reviewer 输出 JSON，含原样的 `reviewed` 对象、该独立上下文的 `reviewer_id`、`verdict` 和非空 `assessment`，说明所核验的原始证据及结论。归档原始输出，`stage-receipt --review <reviewer.json>` 用其绑定当前验收、条件及树。相同代码树上的验收变化：只有交付树不变、仅验收文字更正时，原 reviewer 的上下文仍在，才由它核对增量并出新报告；其余情形按 [评审输入](../ADAPTERS.md#评审输入) 每轮用新上下文的规则，由新的子上下文走 `"scope": "full"` 加 `replacement_reason` 的路径重审——另请独立 reviewer 对完整材料重审，在报告中写明这个范围和具体的替代理由。原 reviewer 无法继续时走同一条路径。保留初评及增量原文。复审止于第一个干净轮，规则见 [评审输入](../ADAPTERS.md#评审输入)；必要项的修复由修复票完成，规则见 [分工](CONTEXT.md#分工)，修复必要项之后的复审保持全量，WORKFLOW §5.7 仍然适用。两轴评审阶段（`standards`、`spec-review`）的通过轮最多 3 轮，数字在 `scripts/workflow_rules.json` 的 `max_review_rounds`，台账按 `completions` 计通过轮；失败轮沿用 `max_attempts`。通过轮触顶（记满 `max_review_rounds`）后：

- **再完成**：阶段尚未通过时，阶段记 `blocked`、任务记 `BLOCKED`，阶段上另记 `blocked_by: review_round_cap`。阶段已经通过时：重放该阶段现有回执（本次提交的回执路径集合与阶段现有回执相同）任何时候都直接拒绝，不记轮、不改状态、不消耗 `attempts`，台账记录逐字节不变——重放同一回执不是新的评审轮；触顶后即使交新回执也只拒绝，阶段与任务的状态、`attempts`、回执和 `completions` 都不变。
- **恢复**：触顶受阻凭 owner 的指令用 `stage-resume`，`--reason` 引用该指令，`--proof` 放指令原文落盘的文件或指向它的指针。这是规则，台账只记录、不验证；两种恢复分开计数：因失败轮耗尽而受阻的恢复每个阶段只允许一次，触顶后的恢复不设次数、每次都要 owner 的指令。
- **恢复后的计数**：旧的通过轮记录从 `completions` 挪进 `completion_history`，与 `attempt_history` 里的旧失败记录一样留在台账上，通过轮从零计数。因失败轮耗尽而受阻的评审阶段按[建立计划](#建立计划)的 `stage-resume` 凭具体修复恢复，通过轮保持原计数；计数仍不少于 `max_review_rounds` 时，下一次完成照常触顶。

发版类任务的推荐顺序：版本记录主体（评审结果行留待补记）→ 重装本地副本 → 验收登记 → 两轴评审 → 干净轮后补记评审结果（属同版内容变化，按安装纪律递增版本并重装）→ 验收与评审在新树上复审收口。补记引起的复审是树级失效的后果，不是重开建议项循环。

事实核验（`fact-review`）的回执以被核验的文档为输入，输入改了才重跑；每轮由新的子上下文执行，规则见 [按票换新](CONTEXT.md#按票换新)。从早期版本接续时，缺独立报告绑定的两轴回执需补做复核。结构与 hash 校验不证明观察真实或结论足够，检查日志全绿也不能独自证明全部原始目标达成。

## 副作用对账

检查项目的 [发布授权表](../RELEASE.template.md) 与宿主权限。本地 commit 遵循已授权工作及仓库规则。Issue 的建、评、关各自沿用覆盖目标仓库和内容的现有授权，与 push 分开处理。push、部署与公开外发各自按适用的显式授权执行。远程删除、清理类操作（删远端分支、清理云资源 / 环境、撤销已发布物）同入显式授权档；执行中发现待清理资源先记为观察项，不未经授权顺手删除。授权缺失只挂起对应动作，其余动作按各自授权继续。授权依据留在动作记录，用户规则和发布限制优先。

对可能发生回执丢失的动作，执行前用 `operation task.json --stage close --operation-id <稳定操作身份> --result begin` 持久记录 unknown。查到实际产物后，提交 `--result applied|not_applied --proof <对账文件>`；unknown 阻止 finish，重复 begin 被拒。需要重试时先确认未应用和幂等性，再使用可追溯的新操作身份。已执行且没有 begin 记录的动作（如收口后的本地提交或后续会话已完成的跟踪动作），可凭提交对象、工单快照等持久证据用 `--result applied --late --proof <凭据>` 补录。补录保留登记时间和已有 VERIFIED，命令仅记账。

[ZCode 受管交付命令](ZCODE.md#配置与验证) 先完成 finish 与交付读取，再执行已授权动作。宿主已在执行前保存原始命令事件；确认实际结果后凭证补录。若结果不明，检查提交对象或远端实际状态，仍无法确认时登记 unknown 后暂停重试。该路径以宿主的执行前记录衔接事后对账，避免预先登记 unknown 触发同一个交付闸门。

收口时，把交付声明中延期的工作逐条交给 `finish --follow-ups <json>`。每项填 `id`、`summary`，追踪位置填实际工单 URL 或含项目身份的工单号 `ticket`，也可填已 applied 且凭据可核验的 `operation_id`。评审的建议项也经 `finish --follow-ups` 登记为后续事项，归档评审的路径写进 `summary`；`follow_ups` 只有 `id`、`summary`、`ticket`、`operation_id` 四个字段。建议项不触发复审，见 [评审输入](../ADAPTERS.md#评审输入)；登记建议项是文档规则，台账暂不强制。缺落点时 finish 单列未跟踪项，本地验收状态仍按原条件判定。超出授权时先留本地记录，外部动作按授权推进。

工具不保护恶意改写记录，也不证明所有自然语言技能要求。新增特殊义务需项目契约和适用规则共同复核，规则覆盖之外的硬条件仍保持未满足。

## v2 合并安全闸门（显式选版）

只有新票显式选择 `plan --version 2`（或 facts 顶层 `"version": 2`）才进入 v2 闸门；已有记录不能改版本，v1 记录继续按原流程使用并照旧可读，v2 写独立版本记录、只读引用旧的验收与证据。规则源仍是 [workflow_rules.json](../scripts/workflow_rules.json) 唯一维护；规则 hash 变化后旧记录无法重签，必须使用原版本收尾或另建新计划。v2 记录持久化 `schema`/`version`:2、`base`（计划时 HEAD）、`parent`（父需求，可选）与三类最小记录：`dispatches`（派发记录，初始为空列表）、`closeout`（收口记录，由 `finish` 写入；被 plan 修订替换的旧记录保留在 `closeout_history`）与 `retrospectives`（复盘记录）；发现状态持久化在 `findings`（含 `reports`、`first_seen`、`closure`、`closure_history`、`reviewer_ids`、`latest_reviewer_id`、`reopened_by` 等），两轴评审阶段另存 `round_keys`（已登记评审轮的树、提交、验收、条件与 reviewer，重复提交据此拒绝）。字段语义以本节与 `evidence.py <命令> --help` 的 v2 字段摘要为准；`closeout.project_docs` 记录项目文档摘要（project documentation digest：仓库 `.git` 外全部 Markdown 文件的路径、sha256 及总摘要）。计划修订替换的旧收口保存在 `closeout_history`；后续收口缺省沿用最近归档的 PR/CI 映射，过期映射显式拒绝而不是静默清空。

- **派发与资源互斥**：`dispatch` 关联父需求、票号、角色、主机、主子 session（主/子 session 均须非空）、归属区间和实验组；`started_at`/`ended_at` 为 ISO-8601 时间戳且 `ended_at` 不得早于 `started_at`。角色只接受已知编码类（implement/fix/worker 等实施变体）与非编码类（review/coordinator 等），未知或混合角色拒绝；编码 worker 受跨任务记录的主机锁与按主机持久化的编码区间登记表互斥（状态目录由 `PERSONAL_CODING_STATE_ROOT` 重定向），同记录或跨票已有活跃编码 worker 时拒绝第二个。`dispatch` 在同一临界区内持有主机锁直到 dispatch 行持久化完成，任一步失败都释放锁、回滚区间登记并清理本次锁数据；崩溃遗留但无对应持久化活跃行的锁记录在下次派发时被忽略并替换。`ended_at` 不得晚于当前时间（未来 ended_at 被拒绝，已持久化的未来 ended_at 仍视为活跃，不能伪装成已关闭而绕过主机锁）；同一主机上的编码派发区间跨记录校验且不得重叠，活跃区间与闭区间按任一登记顺序重叠都拒绝，判断与登记顺序无关；`--dispatch-id` 与 `--ended-at` 一起使用才能关闭区间并释放（缺 `--ended-at` 拒绝并保留活跃锁，关闭时同样校验与既有区间的重叠）。编码 worker 的互斥是对所有主机无条件生效的通用策略，主机容量配置由项目或运行环境决定，通用文档和错误消息不硬编码具体主机名或容量。六行派工模板及每轮技能自检、日志截短、同因重试限制见 [WORKFLOW §4](../WORKFLOW.md#派工模板)。
- **严重度与发现关闭**：reviewer 报告的 `findings` 必须显式给出列表；每条有稳定非空 `id` 和已知严重度 `P0`/`P1`/`P2`/`P3`（兼容旧标签 `blocking`/`suggestion`，均映射到 blocking/suggestion 计数）。P0/P1 以及安全、数据、违反验收的 P2 是必改；其他 P2 须在 finding 内含 `owner`、`disposition` 和 `non_blocking_confirmation`（内含 `reviewer_id` 与非空 `evidence`；该 `reviewer_id` 归一化后须不同于当前报告者，也不同于该 finding 此前累积的全部提出者与重开者（`reviewer_ids`、`reopened_by` 与历次 `reports`），多轮提出或重开过的身份不能为后续 P2 提供独立确认；不接受顶层 `evidence` 或其他字段回退）才可记为非阻断（`conditional`）；P3 仅建议。安全/数据/违反验收标记可用布尔字段 `security`、`data_risk`、`violates_acceptance`、`acceptance`（`security_risk`、`violating_acceptance` 为同义布尔），或 `category`；`category` 按大小写与空白/连字符/下划线归一为小写连字符：安全类 `security`/`data`/`data-risk`/`sensitive-data`/`sensitive`，违反验收类 `acceptance`/`acceptance-violation`/`violating-acceptance`/`violates-acceptance`/`acceptance-violating`，其他允许类别 `bug`/`correctness`/`style`/`performance`/`maintainability`/`documentation`/`docs`/`testing`/`tests`/`process`/`other`/`suggestion`；未知 category 直接拒绝报告，不能降级为 `conditional`。`reviewer_id` 在回执、报告、非阻断确认、发现关闭与两轴比较中按去首尾空白并折叠空白一致归一，空白变体不能绕过提出者/重开者排除、P2 独立确认或两轴分离。缺失列表、缺失或未知严重度、缺少稳定 ID、缺失判定或无评估均拒绝。发现 ID 是稳定非空 token，拒绝含空白/填充或仅大小写不同的变体（不能借此绕过累积提出者排除或重复检查）；发现按 ID 跨轮累积，新报告遗漏旧项不会清零；记录全部提出者（`reviewer_ids`、`latest_reviewer_id`）与最近重开者（`reopened_by`），重报已关闭项会重开计数；同一发现被后续报告重新分类时，顶层 `severity`/`kind` 更新为最新分类并保留历次 `reports`，已经判为 blocking 的发现不因后续降级清除阻断状态。`finding-close` 须提供发现首次报告 head（`first_seen.head`）的严格后代且改变代码树的修复提交（base、旧提交、被评审 HEAD 或空提交均拒绝，且须当前 HEAD 可达）、在当前树与当前提交上通过的 [run](TOOLS.md#可靠检查) 复测结果、非空独立关闭记录及不同于全部提出者/重开者的 `--reviewer-id`；新提交使旧关闭失效，可在新 HEAD 重跑复测再次 `finding-close` 刷新关闭（保留 `closure_history`），重开后禁止新提出者自行关闭。
- **验收与提交绑定**：v2 的验收记录绑定当前 HEAD 与树；代码身份变化后旧验收报告不得重签（须新报告与新观察）。`review-input`、评审回执、树范围阶段与检查都绑定 HEAD 和树，审后任何新提交（含空提交）撤销旧通过，需在新 HEAD 重跑检查并重签完整结论。验收文字更正仍需原 reviewer 核对或按 `scope: full` + `replacement_reason` 重审。
- **评审轮与命令执行**：同一阶段、树、提交、验收与 reviewer 已登记过的评审轮再次提交会在核验 receipt 前判重并被拒绝，不占用 `max_review_rounds` 轮次、不改 `attempts`/`round_keys`/发现重报计数。v2 的 `run --version 2` 与 v2 检查核验（`verify_check(... require_trusted=True)`）共用同一 fail-closed trusted-executables 约束：步骤 schema 为 argv 字符串数组（每步 `argv` 为 `list[str]`；不再接受 `command` 字符串；无管道、重定向、通配、变量展开或命令替换；多步 = 独立步骤列表，CLI 用 `--steps <json>` 传 `{"steps": [["/abs/exe", "arg"], ...]}`），每步 `argv[0]` 必须精确等于被检仓库根 `trusted_executables.json` 中 `trusted_executables` 的绝对路径（字符串精确匹配，不经 PATH、不做路径解析；裸名、相对路径、未列路径、`bash -o pipefail -c` 等 shell 模板全部拒绝并给改写/配置指引）；固定模板来自仓库配置的固定 argv 数组（`argv[0]` 精确命中白名单、无变量展开，`--template <name>`）。仓库配置位于被检仓库 top-level 根（子目录 `--repo` 明确拒绝并提示传仓库根）且必须是 committed regular file：符号链接（含指向仓外/目录/文件）、未跟踪/仅暂存、被 `.gitignore`/`.git/info/exclude` 忽略、工作树与 HEAD blob 不一致或被修改的配置均 fail-closed 拒绝；`run --version 2` 的 `result.json` 绑定 `repo_root`（规范化绝对路径）与 `trusted_config`（配置 `path`、HEAD `blob` 与内容 `sha256`），`verify_check`/`merge-gate` 从仓库根与 HEAD 重新计算并比对，不信任可编辑字段；`finish` 的 closeout 同样记录该绑定并在 `merge-gate` 复核。runner 不做沙箱也不把它当不可信输入；v2 无缺省白名单，缺失、空、非 UTF-8 或含 NUL、格式错误、相对/非规范化路径、重复项或坏 `templates` 一律 fail-closed 拒绝并给 trusted-config 指引；校验或执行前失败不会留下半成品输出目录或空步骤日志。执行采用直接 execv/execve（不经 PATH、不经 shell、无 `shell=True`、无 `shutil.which`/子进程 shell 解析），runner 自行逐步骤记录 stdout/stderr 与 returncode（`step-<n>.stdout.log`/`step-<n>.stderr.log` 与 `result.json` 的 `version: 2`/`steps`），某步退出码即该步成败，任何步骤非 0 则整个 run 失败并保留准确退出码；不存在 shell 管道吞错路径。旧 round1–6 的 shell/launcher/shebang/ENOEXEC 识别器（env -S/--split-string、find -exec/-execdir、xargs、timeout、busybox/rbash/script/strace/symlink/PATH 脚本、jobs -x 等）已全部删除；这些旧绕过样例现由 schema 或 argv[0] 白名单直接拒绝，不再做 shell 识别。步骤入口（直接 argv、`--steps`、`--template`）的 v2 检查核验还要求 `result.json` 为版本 2 步骤 schema（非空 `steps`、每步合法 argv 且命中白名单、`returncode` 为 0、每步 stdout/stderr 文件 hash 一致），缺失、空、`command` 字符串或畸形步骤均拒绝；`--stages` 结果（`steps: []` 与 `stages`/`plan`）按 [受限阶段管道](TOOLS.md#受限阶段管道v2---stages12-首期) 核验。默认 `run`（v1）保持原行为不启用该约束，也不读取配置。v2 不对证据命令做 shell 解释、不组合管道；每步成败由直接 exec 退出码确定，不存在吞错路径；子程序内部管道属该程序责任，不在本闸门范围（步骤入口；`--stages` 阶段计划见 [受限阶段管道](TOOLS.md#受限阶段管道v2---stages12-首期)）；审计只到 runner 自身行为，子程序（如 python3）内部自行起 shell/管道属该程序自身责任，其退出码即步骤退出码，需要管控另立静态检查或后续票。方案 A 的 owner 裁决归属：事项 70 e1222（山屿海转达），取代原方案 B 裁决（事项 70 e1154，山屿海转达）；完整 shell 支持另开仓库后续票 `shanyuhai007-netizen/personal-coding-workflow` issue #12，不在本 PR（非 crypto-research issue #12）；受支持范围外的合法 shell 写法被拒属于可用性收窄，不是安全绕过；旧 v2 记录（早期 shell/pipefail 步骤契约下产生）需迁移为 argv 步骤并提交仓库根 committed regular file `trusted_executables.json`；不可迁移或不支持的写法拒绝执行并给迁移/配置指引。
- **收口与放行**：v2 `finish` 要求交付树已完整进入当前提交（无未提交/非忽略新文件）、全部必改发现已有有效关闭记录，随后写入引用最终提交、验收摘要与修订、规则版本、评审身份与报告 verdict（读取归档 report，不再为空）、原始证据和发现关闭状态的 `closeout` 记录。PR 放行收口必须提供非空 `--pr`（PR 号、`#号`、`owner/repo#号` 或 PR URL）、`--base`（当前 HEAD 的真实祖先提交，缺省取任务计划 base 或已有映射）与 `--ci-sha`（真实提交），缺失或空值在 `finish` 拒绝；仅显式 `finish --local-only` 可写本地收口（记录 `local_only: true`、pr/ci 为空，不得与远端字段同用，也不能覆盖已有远端映射），`merge-gate` 拒绝本地收口。`ci_sha` 须等于当前 HEAD（若同时提供 `ci_parent`，它必须是当前 HEAD 的直接父提交），或为 CI 合并结果提交且其父提交同时包含 `ci_parent`（等于当前 HEAD）与记录的 `base`；伪造、过期、非父 base 或不一致映射在 `finish` 与 `merge-gate` 均被拒绝。重复 `finish` 未显式传入时保留已有 pr/base/ci 映射；计划修订把旧 closeout 移入 `closeout_history` 后，后续未显式传入的 `finish` 以最近归档的映射为回落（过期或不一致时显式拒绝，不静默清空）；显式更改 `ci_sha` 而未同时提供 `ci_parent` 时不沿用旧父映射。失败的 `finish` 不改写已有收口。`merge-gate` 在合并前重新比对当前 HEAD、树、验收、规则 hash、项目文档摘要（`closeout.project_docs`，变化即撤销旧放行）、仓库根与 committed `trusted_executables.json` 绑定（`closeout.repo_root`/`trusted_config`，从仓库根与 HEAD 重算；未审查、符号链接、未跟踪/被忽略/被修改或已变化的配置均拒绝）、发现关闭、评审记录与 verdict、closeout 证据 hash 与远端映射，并校验已记录的 `dispatches` 字段/角色/时间与 `retrospectives` 报告 hash，全部一致才退出 0 并打印 `MERGE_ALLOWED commit <sha> tree <tree>`；否则拒绝并在 stderr 列出差异。`retrospective` 追加指定 JSON 报告中的已修复发现、重开与人工介入列表。

前端事实提取必须显式核对 ui / visual_change / interaction。视觉专项组件来源、预算、复用和最终树证据按 [视觉适配](VISUAL.md)；未提供事实不代表已经检查不适用。

#12 首期受限版 A 的 v2 `run --stages` 阶段计划（顺序阶段、单层直连管道、首个非零汇总码、整计划预检、受限留存、限时收尾、计划摘要绑定）契约见 [受限阶段管道](TOOLS.md#受限阶段管道v2---stages12-首期)；v2 检查记录、`verify_check` 与 `merge-gate` 沿用同一核验路径，旧 v2 `steps` 结果和 v1 结果读取不变。结果文件是本地声明：`verify_check` 只拒绝与记录不一致的改写，自洽改写（含截断标记）不能仅凭结果文件检出，`merge-gate`、`lightweight-check` 不传计划文件（`validate` 只核对任务记录里声明的旧检查的退出码、前后树与 `output.log` hash，不调用 `verify_check`）；`--stages` 依赖 POSIX 进程组与信号，Windows 不支持。
