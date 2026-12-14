#嘉立创EDA AI生态热身赛

# JLC_PINLens

> **当前状态：K1 离线最小闭环已实现。** 可以在无嘉立创客户端、无网络的环境里对 L2 合成快照执行 `pinlens review`，输出中文 Markdown 报告与「明确冲突 / 可疑连接 / 资料不足」三分类结论，测试全绿。尚未接入真实工程数据、嘉立创 EDA 客户端或任何模型，仍不能作为生产审查工具使用。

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
  ├─ evidence    证据闸门 G-A / G-B / G-C
  ├─ report      生成结构化报告
  └─ gateway     模型网关，仅做措辞
```

- **Agent**：负责编排与解释。它决定“先查什么、再查什么”，但不替代规则做电气判断。
- **规则引擎**：负责结论。每条规则声明输入、判定条件、证据要求与结论等级。
- **模型**：只做措辞。输入是已冻结的结论与脱敏证据，输出是文字表达，不产生新事实。
- **证据闸门**：G-A 输入证据、G-B 连接证据、G-C 模型输出，任一道不通过则阻断并降级。

K1 只实现了上图中的 `contracts`、`rules`、`report`、`cli` 的离线子集；collector、netlist、evidence 闸门与 gateway 尚未实现。详细职责与边界见 [架构与边界](docs/架构与边界.md)。

## K1 已实现（事实）

- **数据契约**：`Project / Sheet / Component / Pin / Net / Rule / Verdict / Report`，含 `CHK`、`CLASS`、`EXIT_CODE` 枚举与 `schema_version`；每个对象携带 `Provenance` 与 `Completeness`。
- **快照校验**：只接受 `schema_version=1.0`、`level=L2` 的 JSON 快照；缺字段、重复位号、悬空端点、引脚与网络不一致都会被拒绝。
- **合成快照**：`fixtures/synthetic-min/snapshot.json`，自造通用 8 脚芯片与 4 脚接口，不含真实型号、公司或工程数据；内含一条型号属性不一致与一条 UART 资料不足链路。
- **规则引擎**：`CHK-MPN`（型号缺失 / 属性不一致 / 与冻结清单不一致）与 `CHK-UART-DIR`（缺失资料分支）。决策表显式覆盖输入缺失；没有已冻结出处时引擎拒绝输出「明确冲突」。
- **报告**：中文 Markdown 七节（任务与范围、结论摘要、明确冲突、可疑连接、资料不足、待确认问题、执行环境与边界），含证据表与资料不足清单，模板生成、可重放。
- **CLI**：`pinlens review --snapshot <PATH> [--fail-on ...] [--out-dir ...]`。
- **测试**：36 个 pytest 用例覆盖 SUSPECT、INSUFFICIENT、CONFLICT 门槛、schema 校验、报告七节与退出码，全部通过。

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

| 参数 | 说明 |
|---|---|
| `--snapshot PATH` | 必填，L2 脱敏快照 JSON 路径 |
| `--fail-on {none,insufficient,suspect,conflict}` | 结论达到该等级时返回非零，默认 `insufficient` |
| `--out-dir DIR` | 输出根目录，报告写入 `<DIR>/reports/<fixture-id>.md`，默认 `out/` |

退出码取本次运行中**最高**的结论等级；`--fail-on none` 或未达到阈值时返回 0。

| 退出码 | 含义 |
|---|---|
| 0 | 通过，或未达到 `--fail-on` 阈值 |
| 1 | 存在明确冲突 |
| 2 | 最高等级为可疑连接 |
| 3 | 最高等级为资料不足 |
| 4 | 输入错误（文件不存在、JSON 非法、schema 校验失败等） |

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

测试只使用 L2 合成夹具，模型调用不存在，不访问外网。与 [目标验收表](docs/目标验收表.md) 中 T1、T2、T4、T5 对应的场景尚未实现，见 [tests/README.md](tests/README.md)。

## 尚未实现

- 只读接入嘉立创 EDA 专业版，采集器件、引脚、网络与复用配置。
- 连接提取与 G-A / G-B / G-C 三道证据闸门。
- CHK-PIN-FUNC（U1 四个 UART 相关引脚）、CHK-CAN、CHK-PWR、CHK-RESET、CHK-NC。
- UART 直连 / 交叉的方向判定。
- 接入至少一家模型厂商并产出可复现运行记录。
- pre-commit 脱敏拦截与双人复核自动化。

计划范围以 [目标验收表](docs/目标验收表.md) 为准，未勾选即未完成。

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
├── src/pinlens/
│   ├── contracts/                    # 数据模型、枚举、schema 校验
│   ├── rules/                        # CHK-MPN、CHK-UART-DIR 与引擎
│   ├── report/                       # 七节中文 Markdown 模板
│   ├── cli/                          # pinlens review
│   ├── review.py                     # 离线管线与退出码
│   └── __init__.py
├── tests/                            # pytest 用例与夹具说明
├── private/                          # 本地私有数据，不入库（预留）
└── out/                              # 运行产物，不入库（预留）
```

## 模型接入说明（K1 未接入）

- 首选 `openai_compatible` 协议，建议使用 DeepSeek 等服务商；至少一家厂商需提供可复现运行记录。
- API Key 只从环境变量读取，不写入仓库、配置、日志或 `out/`。
- 请求只发送 L2 脱敏后的结构化结论；模型输出需通过 schema 校验、结论集合比对与证据引用校验。
- 运行状态分为 `ok`、`degraded`、`blocked`，格式与示例见 [模型网关与运行记录](docs/模型网关与运行记录.md)。

当前代码中没有任何网络请求或模型调用路径；报告措辞全部由模板产生。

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
