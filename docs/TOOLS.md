# 本地证据工具

新的任务闭环使用 [计划/阶段/收口](EXECUTION.md)；可选自动观察见 [ZCode适配](ZCODE.md)。逐请求用量、[阶段成本](COST.md#阶段成本)读数和[用量留存归档](COST.md#用量留存归档)的命令与口径见[成本口径](COST.md)。下文validate保留旧记录兼容，只检查声明，不校验任务预期义务集合。

## 台账命令

全路径任务通过下面 15 个台账子命令推进：

- `plan`：把带依据的事实编译成累积义务，生成或修订任务台账；新票可用 `--version 2` 显式选择 v2 合并闸门；记录绑定规则 hash，已发布规则版本（如 0.7.2）的旧台账可读取并按其原规则语义 `stage-complete`/`finish`，修订须用原版本工具或另建计划（见 [执行说明](EXECUTION.md)）
- `next`：显示目标、阶段、所需组件与出口，选中首个依赖齐备的阶段
- `component-event`：登记一条声明的 read/reuse 组件事件；native 需宿主适配器
- `stage-receipt`：为单个义务写回执，绑定输入、源、检查与组件事件；output 回执不带 `--source`，组件回执创建时即核对 `component_sources` 登记的规范源路径（登记的源必须是组件文档，规则见 [来源登记](COMPONENTS.md#来源登记)；已发布规则版本的旧台账沿用其写入时的写法：登记、output `--source` 与固定输入顺序），被拒的回执不留 `.inputs` 快照目录，同一 `--out` 可直接重试，`--pin-input` 必须在检查之前确定
- `stage-complete`：核验并登记阶段完成，绑定回执与上下文读数；可加 `--adaptation` 与全部回执的适配标识交叉核对并记入完成记录。交叉核对不匹配或显式传入空值时拒绝（退出 2），不计 attempt、不改台账；省略该选项表示未声明适配。交叉核对只读回执，先于评审轮触顶与依赖检查判定：不匹配时不会把阶段记为触顶受阻，也不会因依赖未满足而保存台账；声明省略或一致时，触顶与依赖仍按各自规则处理
- `stage-resume`：具体修复或 owner 指令之后，为受阻阶段开启新的有限重试周期
- `operation`：授权副作用之前持久化未知结果，重试前先对账
- `review-input`：打印当前交付树与验收身份，供独立评审者领取；`--stage` 只接受评审轴（`standards`、`spec-review`），计划内但非评审轴的阶段被拒绝
- `receipt-refile`：把文件绑定回执重绑到当前 hash；有变化的输入必须附在当前树上通过的 `--check` 结果作为等价证明，否则新建回执；源回执自带的检查逐条按当前树复核，已过期、失败或缺失的移除并记入 `refile.dropped_checks`，仍通过者与新 `--check` 一并保留；新 `--check` 无论输入是否有变化都在当前树上核验，不通过则拒绝（退出 2）且不写新回执；doctor 门控的阶段重录后必须仍带 doctor 检查，重录无法补加，缺失即拒绝，此时新建回执
- `acceptance`：对照原始条件记录观察，不授予完成
- `finish`：验收与全部阶段义务通过后收口台账；v2 记录同时核验关闭记录并写入收口记录，PR 放行须提供非空 `--pr`/`--base`/`--ci-sha`（CI 合并结果另给 `--ci-parent`），本地收口须显式 `--local-only`
- `dispatch`：v2 派发记录，关联父需求、票号、角色、主机、主子 session、归属区间和实验组；编码角色受跨记录主机锁与按主机持久化区间登记表互斥（主机锁持有到 dispatch 行持久化完成，失败回滚并清理），未知角色、空 child session、倒置时间、未来 ended_at 与同主机编码区间重叠被拒（跨记录、活跃/闭区间与登记顺序无关）；关闭区间必须用 `--dispatch-id` 加 `--ended-at` 并复核重叠
- `finding-close`：v2 发现关闭记录，绑定首次报告 head 之后且改变树的修复提交、当前提交的复测检查和独立关闭记录；`reviewer_id` 归一化后必须不同于全部提出者/重开者；发现 ID 拒绝空白/填充与仅大小写不同的变体；可在新 HEAD 重跑复测刷新关闭
- `retrospective`：v2 复盘记录，补记已确认并修复的发现、重开与人工介入
- `merge-gate`：v2 合并安全闸门，核验当前提交与收口记录、独立证据及规则版本后再放行

凡带 `--stage` 的台账子命令（`stage-complete`、`stage-receipt`、`stage-resume`、`component-event`、`operation`、`review-input`、`receipt-refile`）遇到计划外的阶段名一律报 `Unknown stage: <阶段名>` 并以退出 2 拒绝，不写台账、不写新回执；`receipt-refile` 先查阶段再读回执，`review-input` 不由参数解析器报选项错误。

v2 记录的选版、三类最小记录、严重度与关闭规则见 [执行说明](EXECUTION.md#v2-合并安全闸门显式选版)；P2 独立确认排除该发现此前累积的全部提出者/重开者，发现 ID 拒绝空白/大小写变体，顶层发现状态取最新分类（已 blocking 保持阻断），`closeout.project_docs` 记录并在合并闸门复核项目文档摘要；v1 记录继续按原流程使用，v1 的 `reviewer_id` 比较保持原字节行为不走 v2 归一化。

各命令的参数语义（取值含义、何时必填）以 `python3 scripts/evidence.py <命令> --help` 为准，正文不重复。

## 只读预检与轻量判路

`doctor` 在派发前只读核对命中组件：按待办阶段（`--record`）或 facts 编译出的阶段（`--facts`）选出组件义务，登记路径不存在时按 `--skills-dir`（默认 `~/.zcode/skills` 与 `~/.agents/skills`）查 `<name>/SKILL.md`，报告路径与 sha256；能力清单按主机与工具版本指纹缓存在 personal-coding 状态目录（`--cache-dir` 可改）；每次读取都对组件文件现算 sha256，路径、大小、修改时间与缓存一致且现算结果等于缓存摘要才算命中，其余（含同长度改写并还原修改时间、缓存摘要缺失或无效）重算并更新缓存。必需来源缺失退出 2 并打印 `BLOCKED`，可选来源未装标 `unavailable`，verify 阶段保留 output 回执即可。规范路径上有副本但未登记标 `unregistered`：必需组件同样阻塞并提示登记规范路径，可选组件只报告。登记的源不是组件文档（流程文档、其改名副本、任意文件）标 `not_component` 并阻塞，与 `next`、component-event、stage-receipt 需要登记的口径一致。缓存文件不是本工具写出的结构时视为全部未命中并重建。所有命令都不在工具目录写字节码，安装副本运行 doctor 后 `install --check` 照常通过。来源存在不表示宿主有原生调用能力。

`lightweight-check` 在提交前按实际 diff 重判 [WORKFLOW 小改硬判据](../WORKFLOW.md#1-进入任务)：相对 `--base` 只改一个文件、四项声明齐全（`--declare`）、`--facts` 无触发事实、`--check` 的 run 结果在当前树上通过。`--facts` 须是含 `facts` 对象的 JSON 对象，否则退出 2。v1 结果按当前树核验；v2 结果（`run --version 2`）按受信 schema 核验并绑定当前 HEAD，带 v2 字段却未按受信路径核验的结果一律拒绝。不满足时退出 2 并提示转全路径（已完成的检查可复用）；满足时也只在短记录里写明不产生合并权。

```sh
python3 scripts/evidence.py doctor --facts /evidence/facts.json
python3 scripts/evidence.py doctor --record /evidence/task.json
python3 scripts/evidence.py lightweight-check --repo /project --base HEAD --check /evidence/check-1/result.json --declare no-formal-decision --declare no-nontrivial-design --declare no-risk-trigger --declare single-work-unit --out /evidence/lightweight-1.json
```

从源仓库或已安装 skill 目录运行 `python3 scripts/evidence.py --help`。仅依赖 Python 3.10+ / Git；目标项目需已有 HEAD。工具产生的记录与日志留本地，不自动发布。

## 完整工作树评审

```sh
python3 scripts/evidence.py snapshot --repo /path/to/project --base HEAD --out /path/to/evidence/review-1
```

base 是任务起点或明确集成基线；不总是 HEAD。输出目录必须在目标仓外且尚不存在，避免把证据本身递归加入快照。输出 `review.patch` 和 `snapshot.json`（base、head、tree、patch hash、精确 diff 命令）。快照使用备用 index，保留真实 HEAD / index；包含 staged、unstaged、删除、非忽略 untracked 以及强制暂存的忽略文件。

交给 reviewer `snapshot.json` 中的 `git diff BASE TREE`，不能替换成 `base...HEAD`。读取 patch 前核对 hash；在证据仍需 Git tree 对象时保留仓库，重要 diff 也有持久 patch 副本。暂停并行写入后固定快照，Git filter / submodule / 特殊 index 标记需额外核查。

## 可靠检查

```sh
python3 scripts/evidence.py run --repo /path/to/project --out /path/to/evidence/check-1 -- python3 -m unittest discover -s tests -v
```

输出 `output.log`（完整 stdout / stderr 合并）与 `result.json`（原始 argv、cwd、HEAD、前后树、exit_code、持续时间、日志 hash）。包装器返回原命令状态；信号以 128+信号号返回，原负值保留在 JSON。命令无法启动时记录 127。输出写文件，不在终端实时回显；查看完整日志判断实际通过数。

默认不经 shell，保持 v1 行为；检查命令优先直接 argv（如上例），不要把检查写成 `| tee`/`| tail`，完整输出由 `run` 写入 `output.log`。v2 记录创建检查时用 `run --version 2`（与 `plan --version 2` 对应），与 v2 检查核验共用同一 trusted-executables 约束：步骤入口只能是 argv 字符串数组（每步 `argv` 为 `list[str]`；不再接受 `command` 字符串；无管道、重定向、通配、变量展开或命令替换；多步为独立步骤列表；#12 首期 `--stages` 阶段计划是另一契约，见[受限阶段管道](#受限阶段管道v2---stages12-首期)），且每步 `argv[0]` 必须精确等于被检仓库根 `trusted_executables.json` 中 `trusted_executables` 列出的绝对路径（字符串精确匹配，不经 PATH、不做路径解析；裸名、相对路径、未列路径、`bash -o pipefail -c` 等 shell 模板全部拒绝）。仓库配置位于被检仓库 top-level 根 `trusted_executables.json`（子目录 `--repo` 明确拒绝并提示传仓库根），schema 为 `{"trusted_executables": ["/abs/exe", ...], "templates": {"name": ["/abs/exe", "arg", ...]}}`，且必须是 committed regular file：符号链接（含指向仓外/目录/文件）、untracked/未跟踪/仅暂存、被 `.gitignore` 或 `.git/info/exclude` 忽略、工作树与 HEAD blob 不一致或被修改的配置一律 fail-closed 拒绝，已提交配置在索引中另有暂存修改、暂存删除、mode 变更或未解决冲突（仅索引变化、工作树仍等于 HEAD blob）同样拒绝；runner 不做沙箱也不把它当不可信输入；v2 无缺省白名单，缺失、空、非 UTF-8 或含 NUL、格式错误、非绝对/非规范化路径、重复项或坏 `templates` 一律 fail-closed 拒绝并给改写/配置指引。`result.json` 另记录 `repo_root`（规范化绝对路径）与 `trusted_config`（`path`、HEAD `blob`、内容 `sha256`），`verify_check` 与 `merge-gate` 每次从仓库根与 HEAD 重算并比对，不信任可编辑字段；v2 `verify_check` 未传预期提交时与仓库当前 HEAD 比对（其后即使空提交也判陈旧），显式传入或 v1 行为不变；含 NUL 的模板/步骤参数与失败调用在创建输出目录前拒绝或清理，不留下半成品目录。`--steps <json>` 接收 `{"steps": [["/abs/exe", "arg"], ...]}` 执行多步；`--template <name>` 执行配置中固定的 argv 数组模板（`argv[0]` 精确命中白名单、不进行任何变量展开、不能与 argv/`--steps` 同用）。执行采用直接 execv/execve（不经 shell、无 `shell=True`、无 `shutil.which` 或 PATH 解析）；runner 自行记录每步 stdout/stderr 与 returncode（`step-<n>.stdout.log`、`step-<n>.stderr.log` 与 `result.json` 的 `version: 2`/`steps`），某步退出码即该步成败，任何步骤非 0 则整个 run 失败并保留首个非 0 退出码；不存在 shell 管道吞错路径。子程序（如 python3）内部自行起 shell 或管道属该程序自身责任，其退出码即步骤退出码，不在本闸门责任范围；需要管控另立静态检查或后续票 `shanyuhai007-netizen/personal-coding-workflow` issue #12。步骤入口（直接 argv、`--steps`、`--template`）的 v2 检查核验同时要求 `result.json` 使用版本 2 步骤 schema（`steps` 为非空 argv 步骤列表、每步 `returncode` 为 0、每步 stdout/stderr 文件 hash 一致），缺失、`command` 字符串或畸形步骤均拒绝；`--stages` 结果记录 `steps: []` 与 `stages`/`plan`，按[受限阶段管道](#受限阶段管道v2---stages12-首期)核验。v2 不对证据命令做 shell 解释、不组合管道；每步成败由直接 exec 退出码确定，不存在吞错路径；子程序内部管道属该程序责任，不在本闸门范围。该验收句限定于步骤入口（直接 argv、`--steps`、`--template`）；#12 首期 `--stages` 阶段计划是另一契约：runner 自己用直连管道连接单层管道的相邻段，不经 shell，见[受限阶段管道](#受限阶段管道v2---stages12-首期)。方案 A 的 owner 裁决归属：事项 70 e1222（山屿海转达），取代原方案 B 裁决（事项 70 e1154，山屿海转达）；完整 shell 支持另开仓库后续票 `shanyuhai007-netizen/personal-coding-workflow` issue #12，不在本 PR（非 crypto-research issue #12）。包装器无法挽回子程序内部自行丢掉的状态或输出。命令修改代码树时前后 hash 不同，需完成修改后重跑；构建产物按项目约定忽略。被硬杀 / 机器崩溃导致没有 result.json 时，该次检查保持未完成。受支持范围外的合法 shell 写法被拒属于可用性收窄，不是安全绕过。迁移说明：旧 v2 记录（早期 shell/pipefail 契约下产生）须迁移为 argv 步骤并把绝对路径提交进仓库根 committed regular file `trusted_executables.json`；不可迁移或不支持的写法拒绝并给迁移/配置指引，旧 v1 记录保持原行为。

### 受限阶段管道（v2 `--stages`，#12 首期）

`run --version 2 --stages <file> [--timeout 秒] [--retain-bytes N]` 执行结构化阶段计划，不与直接 argv、`--steps`、`--template` 并用。文件为 `{"stages": [...]}`，每个阶段二选一：直接 argv 列表（单条命令，直接 exec），或 `{"pipe": [[argv], [argv], ...]}`（单层管道，至少 2 段，不接受嵌套）。阶段按声明顺序执行，前序阶段全部退出 0 才启动下一阶段，否则后续阶段记 `skipped`（不启动、无日志）。管道内各段由 runner 用直连管道并发连接，不经 shell：相邻段 stdin/stdout 直连，首段 stdin 为 `/dev/null`，只有末段 stdout 和各段 stderr 被捕获（`stage-<n>.seg-<i>.*.log`）。普通非零不触发强杀，收齐全部段状态后才判定；任一段非零或被信号终止即该阶段失败，阶段码与整体码都取声明顺序的首个非零（信号记 128+信号号），区别于 Bash pipefail 取最右非零；`yes | head -c 10` 这类在 Bash 下通过的写法在这里失败。

预检在启动任何一段、创建输出目录之前校验整个计划。每段 `argv[0]` 仍须精确命中仓库根 committed `trusted_executables.json`，且白名单不能绕过阶段规则。程序名按 Unicode 大小写折叠（`casefold`，不只是转小写）并去掉末尾版本号后的完整 basename 判定（argv[0] 自身与符号链接真实路径名，真实路径名解析整条符号链接链），不按前缀：`Rscript`、`python3.13t` 与 `python` 同样算解释器，`python-config`、`perldoc` 不算；`#!` 行的解释器按同一规则判定，所以 `#!/bin/BASH`（macOS 文件系统不分大小写）与 `#!/repo/bashlink`（`bashlink -> /bin/bash`）同样是 shell，折叠按 Unicode 等价进行（长 s `ſ`，U+017F，在 macOS 上就是 `s`），`#!/bin/BAſH`、argv[0] `/bin/ſh` 与 `/usr/bin/ſed` 同样被拒，不带选项的允许解释器（如 `#!/usr/bin/python3`，含其符号链接）照常通过。shell（sh/bash/dash/zsh 等，含 `#!` 行）、启动器与构建驱动（env/xargs/find/timeout/nice/nohup/setsid/sudo/make/cmake/ninja/npm/cargo/pip 等）、以参数为程序文本的工具（awk/sed/vim 等）拒绝；受限解释器（python/perl/ruby/node/php/lua/tclsh/wish/expect/Rscript 等）只接受 `解释器 /abs/脚本 [参数…]`：脚本操作数必须是绝对规范化路径（相对路径、含 `.`/`..`/`//` 的写法拒绝），任何解释器选项（`-c`/`-m`/`-e`/`--eval` 及 `-Ic` 这类簇合）和从 stdin/fd 读脚本都拒绝。stdin/fd 脚本按规范化后的路径判定，比较不分大小写（macOS 的 devfs 不分大小写）：`-`、`/dev/stdin`、`/dev/fd/N`、`/proc/<任何>/fd/N`（含 `/proc/self`、`/proc/thread-self`、`/proc/<pid>/task/<tid>`）的任何拼写（`/dev/./stdin`、`/dev//fd/0`、`/proc/self/./fd/0`、`/DEV/stdin`、`/Dev/fd/0`、`/DEV/fd/1`）以及指向它们的符号链接、符号链接链和符号链接目录（含 `-> /DEV` 这类大小写变体目标）一律拒绝；以恰好两个斜杠开头的写法（`//DEV/stdin`；POSIX 把它留给实现定义，路径规范化不会去掉这对斜杠）在该判定中按单个斜杠读取，同样是 fd 路径，其余带 `//` 的操作数（`//tmp/x.py`）按非规范化路径拒绝，预检对任何写法都在有限步内结束；`#!` 行带选项（`#!/usr/bin/env -S …`、`#!/usr/bin/python3 -u`）拒绝；命令字符串阶段拒绝。脚本参数里的字面 `|`、`$(...)`、反引号以及脚本之后的 `-c`/`/dev/stdin` 保持为普通数据。拒绝信息带原因码（`stage-shell-interpreter`、`stage-launcher`、`stage-launcher-shebang`、`stage-shebang-option`、`stage-inline-program`、`stage-interpreter-option`、`stage-stdin-script`、`stage-script-path`、`stage-command-string`）和改写提示。这些名单是已知名单而非完备证明：只基于 argv[0] 的 basename、真实路径名与 `#!` 行，未列入的能起子进程的程序（git、ssh、less、jq 等）、硬链接或复制改名的 shell/解释器不在首期范围，属白名单 owner 责任。

证据留存：每个被捕获的流由排空线程持续读取，记录原始字节数、保留字节数、截断标记、全量 raw sha256 与留存日志 sha256；留存上限 `--retain-bytes`（默认 65536，每流，任何正整数）取首尾各半（奇数时首段多一字节，上限 1 时只留首字节、不留尾段），中间写入可见标记；`_retained_bytes` 是保留的原始字节数，不含标记，留存日志因此略大于它，日志大小始终有界。管段之间照常完整传输，不受留存限制。截断不改变退出码，但 `verify_check` 对记录为截断（`_truncated: true`）的流一律不通过（完整输出无法验证）；需要完整输出的检查请调高上限。`--timeout` 是整个计划的总时限（正的有限秒数），从计划开始运行时计：时限已过后不再启动任何新的段或阶段：未启动的段记 `returncode: 127`、`pid: null`，未启动的阶段记 `skipped`；时限若在阶段级检查之后、该阶段首段启动前的检查才读到，该阶段已进入执行，记 `aborted` 而非 `skipped`，其未启动的段同样记 `returncode: 127`、`pid: null`，整体仍为 124。时限只保证这一点，不追溯改判已回收的阶段：回收后全部段已退出的阶段按各段真实状态记为完成或失败，即使时限在上一轮之后已过、退出在本轮回收才被观察到（现有接口分不出段退出与时限的毫秒先后）；此时单阶段计划或末阶段整体 `completed`/0，`verify_check` 照常接受，取消信号落在同一窗口时记录同样保持完成、runner 仍以该信号退出。回收后仍有段在运行且时限已过才中止（124；取消按信号），判定后不再二次回收改判。非末阶段落在该时限窗口时该阶段记完成、后续阶段 `skipped`、整体 124；取消信号落在非末阶段的同一窗口时该阶段同样记完成，但紧接其后的下一阶段在启动任何段之前读到取消，记 `aborted`、未启动的段记 `returncode: 127`、`pid: null`（即下文异常收尾一段中止后未启动的段的记法），无新进程启动，再后的阶段因中止已成立记 `skipped`（`exit_code: null`、`segments: []`），整体 `aborted`、以该信号退出，`verify_check` 不通过；前序阶段已失败或计划已中止时，时限不改判，整体保持其失败或中止与退出码，其后的阶段 `skipped`。边界：阶段级时限检查先于取消判断；若总时限与取消信号同时到期/到达且此前没有失败阶段、计划也尚未中止，下一阶段记 `skipped`（`exit_code: null`、`segments: []`），plan 以 124 中止、`abort.reason` 记超时；前序阶段已失败或计划已中止时，其失败或中止与退出码保持（下一阶段仍记 `skipped`）；runner 写出结果后仍以该取消信号退出。

异常收尾：某段启动失败（整体 127）、超时（124）或 SIGINT/SIGTERM/SIGHUP 取消时，runner 先向各受管进程组发 SIGTERM，最多等 2 秒，再 SIGKILL 并回收直接子进程；某段正常退出后遗留的同组后台子进程同样被限时终止，下游因此得到 EOF；下游提前关闭时写段得到 EPIPE/SIGPIPE。`result.json` 保留 `plan.status: aborted`、`abort.reason` 与已启动各段的真实状态，`verify_check` 对 aborted 结果不通过；以 125 runner error 结束的阶段是例外形态：`plan.status: aborted`、该阶段 `status: aborted`、`exit_code: null`、`segments: []`，已启动段不列在 result，`abort.reason` 以 `runner error in stage N: ...` 开头，清理问题与 join 后仍存活的排空线程原因以 `; ` 并入；取消时 runner 以同一信号退出，不返回看似完成的退出码。等待循环每轮先读总时限与取消信号，再回收已退出段的状态，然后判定：回收后仍有段在运行、且时限已过或取消信号已到才中止（超时 124，取消按信号）；回收后全部段已退出的阶段按各段真实状态记为完成或失败、不记为中止，时限或信号先于本轮回收读到而退出在本轮回收才被观察到时同样如此；时限已过时后续阶段不再启动。判定成立的那一轮只回收状态、不逐段等待进程组结束，已退出段遗留的进程组与仍在运行的段由同一次收尾在共用的宽限期内终止。取消信号在段启动窗口与清理期间只被记录，不会打断有界的 SIGKILL 回收，`result.json` 写出后 runner 才以该信号退出；全部段结束后才到达的信号同样在写出后以该信号退出，记录保持已完成。清理是尽力而为：探测或发信号失败（如 macOS 回收队首进程期间的 EPERM）不会让运行失败或删除已收集的证据，进程组接收过 SIGTERM 之后 SIGKILL 被拒也按已结束处理（macOS 对只剩已退出待回收成员的进程组回 EPERM 而非 ESRCH）；只有 SIGTERM 与 SIGKILL 都被拒的进程组才算确实无法终止，使整体以 125 中止并保留 `result.json`，全部段结束后仍有捕获流未关闭（典型为程序自行 setsid）同样以 125 中止，排空线程残留至 runner 退出。清理问题不因触发中止的原因而被丢弃：超时或取消之后才发现清理问题时，`abort.reason` 先记超时或取消、再记清理问题；启动失败记在清理问题之后（它在收尾时才记入）；只要有清理问题，整体码取 125（超时与启动失败单独出现时才分别是 124 与 127；取消仍以该信号退出）。125 runner error 路径同样保留清理问题：`_run_stage` 在外层异常清理中保存 `_shutdown` 返回的 problems，并在 join 后检查排空线程是否仍存活，将其原因以 `; ` 追加在 `runner error in stage N: ...` 之后，整体码保持 125。启动失败或中止后未启动的段记 `returncode: 127`、`pid: null`，已启动但 SIGKILL 后仍未回收的段同样记 `returncode: 127` 并保留其 `pid`，其 stderr 日志只有 runner 的一行说明（`could not start` 或 `never started` 及原因）；aborted 计划的 `plan.failed_stages` 为空，只有跑到非零结束的阶段计入。`--stages` 依赖 POSIX 进程组与信号（`start_new_session`、`os.killpg`、SIGTERM/SIGKILL），Windows 不支持。主动脱离进程组（setsid）的程序不在首期保证内；任意程序内部是否再起 shell 不做保证，属白名单 owner 责任。

结果绑定：`result.json` 记录 `plan`（`sha256`、`stage_count`、`status`、`failed_stages`、`exit_code`）、`retain_bytes` 和 `stages`（每阶段 `index`、`argv` 或 `pipe`、`status`、`exit_code`，逐段 `argv`/`returncode`/`signal`/`pid` 与流记录）。`verify_check(..., stages_file=)` 与 `run --stages` 共用同一加载与校验，按记录的阶段、顺序、参数和段状态重算整份计划，拒绝与记录不一致的改写：删阶段或删段、换序、与段状态不一致的阶段码或顶层码、缺状态、依赖阶段在失败后运行、混入 `steps`、aborted 结果。`result.json` 与日志是本地可编辑的声明，自洽的改写不能仅凭结果文件检出：把失败结果的段 `returncode` 连同阶段状态、计划状态和顶层码一起改成成功，或把截断标记连同字节数与 raw sha256 一起改成完整，传不传 `stages_file` 都通过；截断判定依赖如实记录的 `_truncated`。`plan.sha256` 只覆盖阶段 argv 结构；传入 `stages_file` 时再逐项比对 argv，阶段与段 argv 自洽的改写只能靠计划文件检出，对非 `--stages` 的 steps 结果传入 `stages_file` 一律拒绝。`merge-gate`、`lightweight-check` 调用 `verify_check` 时不传计划文件，仓库也没有 CLI 级 verify-check 子命令（`validate` 只核对非平凡任务记录里声明的旧检查的退出码、前后树与 `output.log` hash，不调用 `verify_check`），`stages_file` 绑定只在库函数层提供；真正防伪需要结果目录之外的签名或绑定（如收口或合并记录里的计划与结果全量摘要），不在首期。HEAD、`repo_root`、`trusted_config` 绑定沿用 v2 既有规则，旧 v2 `steps` 结果与 v1 结果读取不变。

兼容入口单列：直接 argv、`--steps`、`--template` 行为不变，`python3 -c "… | …"` 这类子程序内部的 shell 管道仍记为该步退出码（v1 的 `bash -c 'exit 7 | cat'` 记录为 0 仅作对照），这些入口不带阶段规则的保证。

## 组件执行记录

先实际加载组件原文、按 ADAPTERS.md 执行并保存调用 trace / 决策 / 测试 / 评审结果，再封存：

```sh
python3 scripts/evidence.py component --name tdd --mode read --skill /path/to/tdd/SKILL.md --file /path/to/tdd/tests.md --proof /path/to/execution.md --adaptation pc-0.3 --out /path/to/evidence/tdd-1
```

`native`、`read`、`reuse`、`degraded` 定义见 ROUTING.md。degraded 可省 skill，但必须加 `--reason` 写观察到的缺失 / 限制。proof 必须是非空的真实执行证据或复用核查，不能只有文件名清单。输出 `component.json`、源文件副本及执行证据副本；记录原始路径与 hash，便于跨客户端定位同名差异。

这些文件是调用方声明，工具只捕获字节和字段，不证明加载、原生调用成功或执行质量。审阅实际 trace / 输出才能判断；遗漏触发组件也无法仅靠脚本发现。

## 持久归档

```sh
python3 scripts/evidence.py archive --file /path/to/driver.py --file /path/to/samples.tsv --file /path/to/environment.md --out /path/to/durable/benchmark-1
python3 scripts/evidence.py verify-archive /path/to/durable/benchmark-1
```

逐个选脱敏文件，名称须唯一。输出 manifest.json 和副本；先验证副本与任务指针，再清理临时源。archive 不自动脱敏、不递归搬整个会话；目录类型自行选文件。改变归档内容后 hash 校验失败。证据是否适合入 git 由项目数据约束决定。这里归档的是证据文件；用量读数的留存归档是另一组命令，见[用量留存归档](COST.md#用量留存归档)。

## 非平凡任务的完成记录校验

小改可继续使用简短 Markdown，不必填全套 JSON。非平凡任务在外部证据目录写 `task.json`，相对路径以该文件目录为基准：

```json
{
  "tree": "填 snapshot.json 的最终 tree",
  "independent_required": true,
  "conditions": [
    {"id": "observable-behavior", "required": true, "status": "pass",
     "evidence": {"path": "behavior.md", "sha256": "填实际 hash"}}
  ],
  "checks": ["check-1/result.json"],
  "components": ["tdd-1/component.json"],
  "reviews": [
    {"axis": "standards", "tree": "同一最终 tree", "status": "pass", "independent": true,
     "evidence": {"path": "standards.md", "sha256": "填实际 hash"}},
    {"axis": "spec", "tree": "同一最终 tree", "status": "pass", "independent": true,
     "evidence": {"path": "spec.md", "sha256": "填实际 hash"}}
  ]
}
```

```sh
python3 scripts/evidence.py validate /path/to/evidence/task.json --repo /path/to/project
```

校验当前树、必需条件通过及证据 hash、检查状态 / 前后树 / 日志 hash、组件模式 / 源副本 / 执行证据、两轴评审与独立性。缺失、过期、失败或格式错误返回非零。输出 `RECORD_VALID` 只表示声明的记录符合结构与一致性要求；条件是否完整、证据是否真实、语义与品味仍需 Agent 判断。

`independent_required` 默认 true；项目允许受限自查时须填写非空 `independence_reason` 后显式设 false，交付仍注明受限。硬性独立要求不因缺能力而取消。外部服务、忽略配置或模型版本变化不会自动反映在 Git tree，需人工记录环境身份并使受影响证据失效。JSON 记录迁移位置时更新路径并重验。

## 安装恢复

`install.py` 只在源仓库运行，按 `scripts/install.py` 中的 `FILES` 白名单分发工作流规则、CLI、可选ZCode adapter、ZCode专用的只读[上下文读数命令](ZCODE.md#上下文读数)、只读的[成本聚合与归档脚本](COST.md#命令)（`cost_rollup.py`、`cost_archive.py`，0.8.0 起随包分发，共 39 个受管文件）和文档（含根目录 `GLOSSARY.md` 术语权威，以及仓库发布的全部 Markdown 文档——根目录与 `docs/` 下：组件来源的内容比对读取运行中工具旁的这些文档，见 [来源登记](COMPONENTS.md#来源登记)，`tests/test_install.py` 核对仓库清单与 `FILES` 一致）；不自动安装专业组件或启用hooks。升级采用完整staging、事务日志和目录切换；被替换旧版备份到客户端技能扫描路径之外的状态目录 `~/.local/state/personal-coding/backups/<宿主>/<技能名>/<版本>/`（可用 `PERSONAL_CODING_STATE_ROOT` 重定向），每目录仅保留最近一份，更旧版本从 git 历史找回。两个rename之间可能短暂没有目标目录，客户端应在升级结束后重新加载。

安装中断后直接重跑原安装命令，先恢复旧目录或采用已经切换好的完整目录，再验证本地改动。`--check` 始终只读，遇未完成事务报错。恢复后的用户改动仍拒绝覆盖；先备份、比较并显式迁移。stage 残留供检查与回退，工具不自动删掉用户资料；恢复逻辑同时接受旧版日志中的同级 `.previous-` 备份名与新版状态目录绝对路径。回退时用已知旧版本源重新安装，被替换目录正常转入状态目录备份。并发安装不支持；不要在客户端同时写安装目录时升级。恢复面向进程中断，不保证断电场景。
