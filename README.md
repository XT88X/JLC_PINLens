#嘉立创EDA AI生态热身赛

# JLC_PINLens

> **当前状态：K1 离线最小闭环 + K2 本地只读采集适配器 + K4 模型网关离线骨架已实现。** 可以在无嘉立创客户端、无网络的环境里对 L2 合成快照执行 `pinlens review`，输出中文 Markdown 报告与「明确冲突 / 可疑连接 / 资料不足」三分类结论；K2 新增 `pinlens doctor` 与 `pinlens capture`，通过嘉立创 EDA 专业版 CLI 只读采集工程并输出符合 K1 契约的 L2 快照。**采集必须在用户本机 Windows 执行**：远端沙箱不运行客户端，仓库内不含真实工程、真实 API 基线或真实快照，K2 尚未在真实工程上验证；`pinlens explain` 可在 mock 模式下跑通，`--no-model` 与默认模式的结论集合完全一致。仍不能作为生产审查工具使用。

## 这是什么

JLC_PINLens 是一个基于嘉立创 EDA 专业版 CLI 与工程数据的**只读语义审查工具**。它在不改动设计文件的前提下，检查芯片引脚定义、引脚复用功能与外围接口连接是否自洽，并输出结构化审查结论。

工具把“采集 → 连接提取 → 规则判定 → 报告”拆成确定性管线：连接由程序提取，结论由规则引擎给出，模型只参与整理规则说明和报告措辞。

## 解决什么问题

- 网表只能表达“谁连了谁”，不能表达“这个引脚在当前复用配置下应不应该这样连”。
- 引脚复用导致同一网络在不同功能配置下语义不同，人工核对依赖手册版本与经验，容易漏检。
- 评审意见常以自然语言散落，缺少可复现的证据链与统一的结论分级。
- 通用大模型直接“看原理图判断电气”不可靠，也无法审计；让模型做最终判断会放大误报。

JLC_PINLens 的应对方式：确定性程序负责事实与判定，模型只负责把已判定的结论写成通顺、可读的文字。

## 三类结论

| 结论 | 含义 | 典型触发条件 |
|---|---|---|
| 明确冲突 | 现有证据足以证明连接或配置违反规则 | 规则命中，且型号、手册版本、引脚定义、对端定义等证据均已冻结 |
| 可疑连接 | 疑似问题，但存在合理例外或证据不完整 | 规则命中但前提未确认，或资料本身存在歧义 |
| 资料不足 | 无法判断，不得给出结论 | 缺少型号、手册版本、复用配置、对端定义等必要证据 |

结论等级由规则引擎给出。模型不得新增结论、删除结论或改写结论等级；违反时整份模型输出被丢弃（见 [模型网关与运行记录](docs/模型网关与运行记录.md)）。K1 未接入模型，报告全部由固定模板生成。

## 架构：Agent + 工具层

```text
Agent 层（编排与解释）
  ├─ 理解审查任务、选择运行模式
  ├─ 按顺序调用工具、汇总结果
  └─ 解释结论，不直接做电气判断
        │
工具层（确定性）
  ├─ collector   只读采集工程与器件资料
  ├─ netlist     连接提取，生成统一数据模型
  ├─ rules       规则引擎，输出结论与证据
  ├─ evidence    证据闸门 G-A / G-B（未实现）与 G-C（K4 已实现为 C1 / C2 / C3）
  ├─ report      生成结构化报告
  └─ gateway     模型网关，仅做措辞
```

- **Agent**：负责编排与解释。它决定“先查什么、再查什么”，但不替代规则做电气判断。
- **规则引擎**：负责结论。每条规则声明输入、判定条件、证据要求与结论等级。
- **模型**：只做措辞。输入是已冻结的结论与脱敏证据，输出是文字表达，不产生新事实。
- **证据闸门**：G-A 输入证据、G-B 连接证据、G-C 模型输出，任一道不通过则阻断并降级。

K1 实现了上图中的 `contracts`、`rules`、`report`、`cli` 的离线子集；K2 实现了本地只读 `collector`（`doctor` / `capture`）；K4 实现了 `gateway` 与 C1 / C2 / C3 三道模型输出闸门；netlist 与 G-A / G-B 证据闸门尚未实现。详细职责与边界见 [架构与边界](docs/架构与边界.md)。

## K1 已实现（事实）

- **数据契约**：`Project / Sheet / Component / Pin / Net / Rule / Verdict / Report`，含 `CHK`、`CLASS`、`EXIT_CODE` 枚举与 `schema_version`；每个对象携带 `Provenance` 与 `Completeness`。
- **快照校验**：只接受 `schema_version=1.0`、`level=L2` 的 JSON 快照；缺字段、重复位号、悬空端点、引脚与网络不一致都会被拒绝。
- **合成快照**：`fixtures/synthetic-min/snapshot.json`，自造通用 8 脚芯片与 4 脚接口，不含真实型号、公司或工程数据；内含一条型号属性不一致与一条 UART 资料不足链路。
- **规则引擎**：`CHK-MPN`（型号缺失 / 属性不一致 / 与冻结清单不一致）与 `CHK-UART-DIR`（缺失资料分支）。决策表显式覆盖输入缺失；没有已冻结出处时引擎拒绝输出「明确冲突」。
- **报告**：中文 Markdown 七节（任务与范围、结论摘要、明确冲突、可疑连接、资料不足、待确认问题、执行环境与边界），含证据表与资料不足清单，模板生成、可重放。
- **CLI**：`pinlens review --snapshot <PATH> [--fail-on ...] [--out-dir ...]`，同时输出供 `explain` 使用的 `verdicts.json`。
- **测试**：184 个 pytest 用例全部通过；其中 K1 36 个覆盖 SUSPECT、INSUFFICIENT、CONFLICT 门槛、schema 校验、报告七节与退出码，K4 48 个覆盖 C1 结构化令牌、C2 位号/网络名拦截、C3 独立闸门复核、`--from-record` 摘要校验、mock / degraded / blocked 与 `--no-model` 对照，K2 100 个覆盖信封双层校验、只读守卫、失败路径哈希闭环、编码生效、版本闸（session title 解析 / UNKNOWN_FLAG）、API 基线、采集归一化、脱敏与 `doctor` / `capture` 退出码。

## K4 已实现：模型网关离线骨架

模型只改写规则引擎已经判定好的结论措辞，不参与电气判断。请求只允许携带**结构化令牌**：结论编号、规则 ID、结论等级、决策行号、证据类型与缺失资料类别；`subject`、`summary`、规则原始 `decision` / `missing` 文本与任何具体位号、位号+引脚、网络名都留在本地。响应只允许 `{text, cited_verdict_ids}`，且 `cited_verdict_ids` 必须是输入 `verdict_id` 的子集。模型不能输出或修改 `class`、证据或规则，违反时整份输出被丢弃并回退模板措辞。

三道闸的 K4 口径：

| 闸 | 名称 | 实现 | 失败处理 |
|---|---|---|---|
| C1 | `C1_payload_whitelist` | [payload_builder.py](src/pinlens/model/payload_builder.py) 只构造结构化令牌字段，并复核令牌格式与内容；出现位号+引脚（如 `J1.1`）或网络名原文（如 `N_LINK_A`）即阻断 | 阻断，不发送请求，记录 `blocked` |
| C2 | `C2_outbound_filter` | [outbound_filter.py](src/pinlens/model/outbound_filter.py) 用正则拦截绝对路径、密钥模式、Bearer、邮箱、工程文件扩展名、位号/位号+引脚与 `N_` 网络名 | 请求侧命中：阻断不发送；响应侧命中：丢弃输出并回退模板 |
| C3 | `C3_audit_record` | [records.py](src/pinlens/model/records.py) 运行记录落盘后重新读盘独立复核，结果写入 `run-NNN.gate-results.jsonl`；写入侧固定记 `not_run`，不允许自证通过 | 复核失败即视为实现缺陷，`explain` 以输入错误终止 |

### 环境变量（只写变量名，不含任何 Key）

| 变量 | 必填 | 说明 |
|---|---|---|
| `PINLENS_MODEL_PROVIDER` | 否 | `mock`、`openai_compatible` 或 `none`；缺省时按配置自动选择 |
| `PINLENS_MODEL_BASE_URL` | `openai_compatible` 必填 | 兼容接口基础地址 |
| `PINLENS_MODEL_NAME` | `openai_compatible` 必填 | 模型名称 |
| `PINLENS_MODEL_API_KEY` | `openai_compatible` 必填 | 访问密钥，只从环境变量读取 |
| `PINLENS_MODEL_TIMEOUT` | 否 | 超时秒数，默认 30 |

未配置模型或缺少 Key 时，`explain` 自动降级为模板措辞并记录 `degraded`，审查结论不变。

### mock 与 --no-model

```bash
# mock 模式：离线、确定性，不联网；记录明确标注 mock
PINLENS_MODEL_PROVIDER=mock \
  .venv/bin/pinlens explain --snapshot fixtures/synthetic-min/snapshot.json \
  --record-dir records/model-runs --run-id run-001

# 纯模板：不调用模型，只用于对照结论集合
.venv/bin/pinlens explain --snapshot fixtures/synthetic-min/snapshot.json --no-model

# 重放 review 生成的结论记录
.venv/bin/pinlens explain --snapshot fixtures/synthetic-min/snapshot.json \
  --from-record out/reports/synthetic-min.verdicts.json
```

默认模式与 `--no-model` 共用同一份规则结论，`conclusions` 逐项一致；区别只在措辞来源（`model` / `template`）。

### 运行记录

`records/model-runs/` 保存三类脱敏记录与独立的闸门复核结果：

| 文件 | 状态 | 生成方式 |
|---|---|---|
| `run-001.jsonl` / `run-001.gate-results.jsonl` | `ok` | mock provider，C1 / C2 通过，C3 独立复核通过 |
| `run-002.jsonl` / `run-002.gate-results.jsonl` | `degraded` | `openai_compatible` 未配置 Key，回退模板措辞 |
| `run-003.jsonl` / `run-003.gate-results.jsonl` | `blocked` | C1 拦截未结构化决策，未发送模型请求 |

运行记录只含运行编号、provider、脱敏 endpoint、输入摘要、C1 / C2 结果、结论计数与输出摘要；`C3_audit_record` 在运行记录中固定为 `not_run`，最终三道闸结果写在独立的 `.gate-results.jsonl`，并带运行记录的 `record_digest`。两类文件都不含位号、网络名、型号原文、工程路径或密钥值。

**mock 记录不能替代真实厂商记录。** 仓库内的三类记录用于验证契约与闸门，其中 `run-001` 明确标注 `mock`；按参赛要求提交的真实厂商可复现记录需由用户在本机配置自己的 Key 后生成，不得把 Key 写入仓库、日志或运行记录。

## K2 已实现：本地只读采集适配器

`pinlens doctor` 与 `pinlens capture` 通过嘉立创 EDA 专业版 CLI 只读采集工程、图页、器件、引脚与网表，输出符合 K1 契约的 L2 快照。**采集必须在用户本机执行**：远端沙箱与 CI 不运行客户端，仓库内没有真实工程、真实 API 基线或真实快照。

接口事实以本机实测为准：客户端没有 `--version`，版本从 `session list` 的 `value[].title`（`V4.1.128`）解析；`invoke` 没有 `--script`，源码经临时 JS 文件由 `--code-file` 传入，`--code` 仅用于小片段；`session list` 没有 ONLINE 字段，`status=alive` 之外的模式一律标 `unverified` 并提示人工确认。`PINLENS_LCEDA_ENCODING` 默认 `utf-8` 并直接作用于子进程解码；采集失败（客户端错误、业务失败、写出失败）时仍写哈希闭环：记录 `before` / `after`，无法计算时记录 `unavailable` 原因，并追加 `capture_failed` 事件。

### 只读约束

| 约束 | 实现 |
|---|---|
| 写入类 API | 不注册、不执行；API 名称命中写入动词或脚本出现写入调用即 E-401（退出码 6） |
| `openProject` | 默认拒绝；必须显式 `--project <UUID>` 且加 `--allow-project-open`，否则 E-404 |
| 前后哈希 | 提供 `--project-file` 时对文件做 SHA-256 前后比对，不一致退出码 6（E-403） |
| 审计 | 每次 API 调用写一行 JSONL，只含命令、返回码、摘要值与状态，不含原始返回 |
| 接口来源 | 接口名从本机 `doc api` 实际返回解析，不凭记忆写死；解析不到报 E-303 |

### 环境要求

- Windows 10/11，PowerShell 5.1 或 7。
- 嘉立创 EDA 专业版 ≥ V4.1.60（本机实测 V4.1.128），客户端已启动并打开工程。
- `session list` **没有 ONLINE 字段**，`status=alive` 只表示会话可用；工具把模式标为 `unverified` 并提示人工确认，不猜测 ONLINE。
- `lceda-pro` 在 PATH 中，或用 `--lceda-exe` / 环境变量 `PINLENS_LCEDA_EXE` 指定完整路径。
- Python ≥ 3.11。

### 本地运行步骤（Windows PowerShell）

客户端**没有 `--version` 参数**（调用会返回 `UNKNOWN_FLAG`）。先取 sessionId 与版本：

```powershell
# 0. 取 sessionId 与版本：title 里的 V4.1.128
lceda-pro session list
# {"ok":true,"value":[{"sessionId":"<sessionId>","renderId":2,"status":"alive",
#   "headless":false,"origin":"user","path":null,
#   "title":"<工程名> | 嘉立创EDA(专业版) - V4.1.128"}],"logs":[],"durationMs":0}

py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

# 1. 环境检查：客户端、版本（取自 session title）、alive 会话
pinlens doctor

# 2. 记录本机 API 基线（只含接口名与摘要，不含工程数据）
pinlens doctor --record-baseline

# 3. 与基线比对；接口漂移报 E-301（退出码 8）
pinlens doctor --check-api

# 4. 先看命令骨架与接口候选，不执行任何客户端命令
pinlens capture --project <工程UUID> --dry-run

# 5. 只读采集；多个 alive 会话时必须显式 --session
pinlens capture --project <工程UUID> --session <sessionId> --sheet <图页token> `
  --out-dir out\capture --redaction L2 --project-file <本地工程文件>
```

说明：

- `--session` 取 `session list` 中 `status=alive` 的 `sessionId`；只有一个 alive 会话时自动使用，多个必须显式指定（E-104）。
- `invoke` 的真实参数面是 `--session`、`--code`、`--fn`、`--args`、`--ext-uuid`、`--timeout`、`--code-file`；本工具默认把源码写入临时 JS 文件并用 `--code-file` 传入，`--code` 仅在 `PINLENS_LCEDA_CODE_MODE=code` 且脚本 ≤4000 字符时使用。
- 传给客户端的 `--timeout` 单位为毫秒，默认 60000，可用 `PINLENS_LCEDA_INVOKE_TIMEOUT_MS` 调整。
- `--sheet` 可重复；省略时采集 `sheet.list` 返回的全部图页。
- `--project` 必须是显式 UUID，工具不做名称模糊匹配。
- 未提供 `--project-file` 时前后哈希不可比，审计记录 `hash_check=unavailable` 并写明原因，需要人工确认工程未被修改；采集失败时同样记录 `hash_check`（`unchanged` / `changed` / `unavailable`）与 `capture_failed`。
- `openProject` 可能丢失客户端未保存的变更：确需打开时先保存或改用工程副本。
- 仓库内**没有预置 API 基线**：`baselines/api/<version>.json` 只能由用户在本机生成，请勿手工编辑或伪造。
- `doc api` 的完整参数尚未取得：工具默认执行 `lceda-pro doc api`，额外参数用 `PINLENS_LCEDA_DOC_API_ARGS` 追加，不写死未知参数。

客户端相关的可选环境变量（只写变量名）：

| 变量 | 默认值 | 说明 |
|---|---|---|
| `PINLENS_LCEDA_EXE` | `lceda-pro` | 客户端可执行文件路径 |
| `PINLENS_LCEDA_CODE_MODE` | `file` | `file` 用 `--code-file`；`code` 用 `--code`（仅小片段） |
| `PINLENS_LCEDA_INVOKE_TIMEOUT_MS` | `60000` | invoke 的 `--timeout`（毫秒） |
| `PINLENS_LCEDA_DOC_API_ARGS` | 空 | 追加给 `doc api` 的参数，如 `--json` |
| `PINLENS_LCEDA_TIMEOUT` | `60` | 单条本地命令超时秒数 |
| `PINLENS_LCEDA_ENCODING` | `utf-8` | 子进程输出解码，默认 `utf-8` 并默认生效；Windows 控制台异常时可改 `gbk` |

### 输出与回传物

| 文件 | 内容 | 是否可回传 |
|---|---|---|
| `out/capture/<id>.snapshot.json` | L2 快照，可直接用于 `pinlens review` | 可（仅 L2） |
| `out/capture/<id>.capture.json` | 采集摘要：解析到的接口、状态、计数与缺口 | 可 |
| `out/capture/audit/<run-id>.jsonl` | API 调用审计（已脱敏） | 可 |
| `baselines/api/<version>.json` | 本机 API 清单（只含接口名与摘要） | 可 |
| `doctor` 控制台输出 | 客户端、版本、会话与基线结论 | 可（不含账号） |

禁止回传：`.eprj3`、网表导出、原理图截图、BOM、丝印、账号与密钥、绝对路径。`out/` 与 `private/` 已由 `.gitignore` 覆盖。

### 失败即终止（不静默降级）

| 情况 | 错误码 | 退出码 |
|---|---|---|
| 未安装 / 未启动客户端 | E-101、E-102 | 5 |
| 版本低于 4.1.60 或无法识别 | E-103 | 5 |
| 无会话、多会话未指定、非 ONLINE | E-104 | 5 |
| 输出非 JSON、`ok=false`、`value` 业务失败、空数组、结构不符 | E-201 ~ E-205 | 7 |
| 写入类调用、脱敏泄漏、工程哈希变化 | E-401 ~ E-403 | 6 |
| 未显式允许 `openProject` | E-404 | 6 |
| 无法解析接口名 | E-303 | 8 |
| API 基线缺失或与当前客户端不一致 | E-301、E-302 | 8 |
| 归一化结果不满足 K1 契约 | E-501 | 7 |


## 快速开始

```bash
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"

# 生成报告：out/reports/synthetic-min.md，--fail-on none 时退出码恒为 0
.venv/bin/pinlens review --snapshot fixtures/synthetic-min/snapshot.json --fail-on none

# 运行测试
.venv/bin/pytest -q
```

也可以使用等价的 `python -m pinlens ...`；只依赖标准库与 pytest，不需要网络、客户端或模型密钥。

## CLI 与退出码

`review` 参数：

| 参数 | 说明 |
|---|---|
| `--snapshot PATH` | 必填，L2 脱敏快照 JSON 路径 |
| `--fail-on {none,insufficient,suspect,conflict}` | 结论达到该等级时返回非零，默认 `insufficient` |
| `--out-dir DIR` | 输出根目录，报告写入 `<DIR>/reports/<fixture-id>.md` 与 `<fixture-id>.verdicts.json`，默认 `out/` |

`explain` 参数：

| 参数 | 说明 |
|---|---|
| `--snapshot PATH` | 必填，L2 脱敏快照 JSON 路径 |
| `--from-record PATH` | 可选，重放 `review` 生成的 `verdicts.json`，不重新判定 |
| `--no-model` | 不调用模型，直接使用模板措辞 |
| `--out-dir DIR` | 解释输出写入 `<DIR>/explain/<fixture-id>.json`，默认 `out/` |
| `--record-dir DIR` | 运行记录目录，默认 `records/model-runs/` |
| `--run-id ID` | 运行编号，如 `run-001`；缺省时自动递增 |

`review` 退出码取本次运行中**最高**的结论等级；`--fail-on none` 或未达到阈值时返回 0。`explain` 在 `ok` / `degraded` 时返回 0，输入错误或被 C1 / C2 阻断时返回 4。

`doctor` 参数（只检查环境，不读工程内容）：

| 参数 | 说明 |
|---|---|
| `--check-api` | 用当前 `doc api` 与实际基线比对，不一致报 E-301 |
| `--record-baseline` | 用本机 `doc api` 生成 `baselines/api/<version>.json` |
| `--baseline-dir DIR` | 基线目录，默认 `baselines/api` |
| `--lceda-exe PATH` | 客户端可执行文件路径 |
| `--timeout SECONDS` | 单条命令超时，默认 60 |

`capture` 参数（只读采集）：

| 参数 | 说明 |
|---|---|
| `--project UUID` | 必填，工程 UUID；不做名称模糊匹配 |
| `--sheet TOKEN` | 图页 token，可重复；省略时采集全部图页 |
| `--out-dir DIR` | 输出目录，默认 `out/capture` |
| `--redaction {L0,L1,L2}` | 脱敏级别，默认 `L2`；只有 L2 能通过 schema 并进入 review |
| `--dry-run` | 只打印命令骨架与采集计划，不执行任何客户端命令 |
| `--allow-project-open` | 允许 `openProject`；必须同时提供 `--project`，可能丢失未保存变更 |
| `--project-file PATH` | 本地工程文件，用于采集前后哈希比对 |
| `--session ID` | 指定 alive 会话的 sessionId；多个 alive 会话时必填 |
| `--audit-dir DIR` | 审计目录，默认 `<out-dir>/audit` |
| `--lceda-exe PATH` / `--timeout SECONDS` / `--run-id ID` | 客户端路径、超时与运行编号 |

| 退出码 | 含义 |
|---|---|
| 0 | 通过，或未达到 `--fail-on` 阈值；`explain`、`doctor`、`capture` 正常完成 |
| 1 | 存在明确冲突 |
| 2 | 最高等级为可疑连接 |
| 3 | 最高等级为资料不足 |
| 4 | 输入错误（文件不存在、JSON 非法、schema 校验失败等）或运行被阻断 |
| 5 | 采集环境不可用：客户端未安装/未启动、版本过低、无会话、多会话未指定、非 ONLINE |
| 6 | 只读守卫失败：写入类调用被拒、脱敏泄漏、工程哈希变化、未允许 `openProject` |
| 7 | 采集契约失败：非 JSON、`ok=false`、`value` 业务失败、空数组、结构不符、归一化不合契约 |
| 8 | API 基线失败：基线缺失或不一致、接口名无法解析 |

## K1 规则

| 规则 | 已实现分支 | 本版不输出 |
|---|---|---|
| CHK-MPN | 缺型号 → 资料不足；缺比对基准 → 资料不足；属性不一致且无冻结清单 → 可疑连接；与已冻结清单不一致 → 明确冲突 | 真实贴装清单与手册比对 |
| CHK-UART-DIR | 未连接、无对端、对端引脚功能缺失、对端未声明收发方向 → 资料不足 | 直连 / 交叉方向判定（需冻结对端定义与手册复用表） |

约束：`CHK-UART-DIR` 只声明 `INSUFFICIENT`；`CHK-MPN` 输出 `CONFLICT` 时必须有 `frozen=True` 的证据，否则引擎抛出规则契约错误。合成夹具中的属性一律不具权威性，因此不会产生「明确冲突」。

## 测试

```bash
.venv/bin/pytest -q
```

| 文件 | 覆盖内容 |
|---|---|
| `tests/test_contracts.py` | schema 校验、provenance / completeness、L0/L1 拒绝 |
| `tests/test_rules_mpn.py` | SUSPECT、INSUFFICIENT、CONFLICT 需冻结出处 |
| `tests/test_rules_uart.py` | 对端定义缺失、无对端、未连接、方向判定不外报 |
| `tests/test_report.py` | 七节顺序、证据表、资料不足清单、可重放 |
| `tests/test_cli.py` | 报告落盘、fail-on 与退出码、输入错误 |
| `tests/test_model_payload.py` | C1 白名单：合法字段通过，额外字段、未知等级、重复编号被拒 |
| `tests/test_model_gateway.py` | mock 正常、C1 / C2 拦截、degraded、响应契约与引用子集校验 |
| `tests/test_model_records.py` | C3 JSONL 字段、ok / degraded / blocked 记录、Key 不落盘 |
| `tests/test_explain_cli.py` | `verdicts.json` 输出、`--no-model` 对照、blocked 退出码 |
| `tests/test_capture_envelope.py` | 顶层 `ok=false`、`value` 业务失败、空数组、非 JSON、结构不符、日志混排 |
| `tests/test_capture_client.py` | 三条命令的 argv、可执行文件缺失、非零退出、超时、会话解析 |
| `tests/test_capture_guard.py` | 白名单、写入拒绝、`openProject`、前后哈希、审计脱敏 |
| `tests/test_capture_version.py` | 版本闸、`doc api` 形态、基线记录/加载/比对、E-301 / E-302 |
| `tests/test_capture_collect.py` | 接口解析、空数组、网表反推、归一化、L2 脱敏与泄漏自检、K1 契约 |
| `tests/test_capture_cli.py` | `doctor` / `capture` 成功与失败、`--dry-run`、退出码 5/6/7/8、输出物 |

测试只使用 L2 合成夹具与命令级 fake（`tests/fake_lceda.py`），不调用真实客户端、不读取真实工程、不访问外网。与 [目标验收表](docs/目标验收表.md) 中 T1、T2、T4、T5 对应的场景尚未实现，见 [tests/README.md](tests/README.md)。

## 尚未实现

- 在真实工程上验证 K2 采集：接口调用参数、`doc api` 返回结构与 `session list` 字段需用户在本机核对；仓库内没有真实基线。
- 连接提取与 G-A / G-B 证据闸门（G-C 已由 K4 的 C1 / C2 / C3 实现）。
- CHK-PIN-FUNC（U1 四个 UART 相关引脚）、CHK-CAN、CHK-PWR、CHK-RESET、CHK-NC。
- UART 直连 / 交叉的方向判定。
- 接入真实厂商并产出可复现运行记录：K4 只提供离线骨架与 mock / degraded / blocked 记录，真实记录需用户本地使用自己的 Key 生成。
- pre-commit 脱敏拦截与双人复核自动化。

计划范围以 [目标验收表](docs/目标验收表.md) 为准，未勾选即未完成。K2 的 G2「只读接入」验收条目仍需用户在本地执行两次采集，提交工程文件前后 SHA-256 与 mtime 对照表，并记录 `session list` 无 ONLINE 字段、`mode=unverified` 的人工确认结论后才能勾选。

## 目录结构

```text
.
├── README.md
├── LICENSE
├── pyproject.toml
├── .gitignore
├── docs/
│   ├── 目标验收表.md
│   ├── 架构与边界.md
│   ├── 审查缺陷类型目录.md
│   ├── 模型网关与运行记录.md
│   ├── 脱敏与合规.md
│   └── 演示视频脚本.md
├── fixtures/
│   └── synthetic-min/snapshot.json   # L2 合成快照
├── baselines/
│   └── api/                          # API 基线，仅用户本机生成，仓库内为空
├── src/pinlens/
│   ├── contracts/                    # 数据模型、枚举、schema 校验
│   ├── rules/                        # CHK-MPN、CHK-UART-DIR 与引擎
│   ├── report/                       # 七节中文 Markdown 模板
│   ├── model/                        # K4 网关、C1/C2/C3、mock 与兼容 provider
│   ├── capture/                      # K2 只读采集：客户端、信封、守卫、版本、采集、归一化、脱敏
│   ├── cli/                          # pinlens review / explain / doctor / capture
│   ├── review.py                     # 离线审查管线与退出码
│   ├── explain.py                    # explain 编排与 verdicts.json
│   └── __init__.py
├── records/model-runs/               # ok / degraded / blocked 脱敏运行记录
├── tests/                            # pytest 用例、fake 客户端与夹具说明
├── private/                          # 本地私有数据，不入库（预留）
└── out/                              # 运行产物，不入库（预留）
```

## 模型接入边界（K4 离线骨架）

- 首选 `openai_compatible` 协议，可替换为 DeepSeek 等兼容服务商；真实厂商记录需在本机配置 Key 后生成。
- API Key 只从环境变量读取，不写入仓库、配置、日志、`out/` 或运行记录。
- 请求只发送结构化令牌（规则 ID、等级、决策行号、证据类型、缺失资料类别），不发送位号、位号+引脚、网络名、型号原文或路径；模型输出需通过 C1 / C2 与响应契约校验，`cited_verdict_ids` 必须是输入 `verdict_id` 的子集。
- 运行记录与独立闸门结果分离：`run-NNN.jsonl` 只落 C1 / C2，`C3_audit_record` 固定 `not_run`；落盘后由 `verify_record` 重新读盘复核，结果写 `run-NNN.gate-results.jsonl`。
- `--from-record` 必须携带与快照一致的 `input_digest`，缺失或不一致直接失败。
- 运行状态分为 `ok`、`degraded`、`blocked`，格式与示例见 [模型网关与运行记录](docs/模型网关与运行记录.md)。
- 仓库内的三类记录与测试都不发起真实网络请求（mock / 缺 Key 降级 / C1 阻断）；mock 记录不能替代真实厂商记录。

## 脱敏与合规

- 数据分 L0 / L1 / L2 三级，**公开仓库与视频只允许 L2**。
- `.eprj3`、`.eprj2`、网表导出、截图、BOM、丝印与内部编号一律不入库。
- 夹具为独立构造的合成样例，schema 校验会拒绝非 L2 输入。
- 提交前执行双人复核与 pre-commit 拦截（计划实现）。
- 旧项目仓库与本仓库完全隔离，不复制其文档、历史或任何工程数据。
- 详见 [脱敏与合规](docs/脱敏与合规.md)。

## 许可

本项目使用 MIT License，见 [LICENSE](LICENSE)。

## 免责声明

当前版本只覆盖离线合成快照，不能替代人工评审，也不构成任何设计正确性的保证。使用任何未来版本前，请以器件手册与项目实际配置为准。
