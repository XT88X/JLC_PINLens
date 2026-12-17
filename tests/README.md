# 测试

K1、K2、K4 与 K5 夹具已实现可运行测试，全部只使用 L2 合成夹具与命令级 fake，不读取 `private/`，不访问外网，不调用真实嘉立创 EDA 客户端；模型调用只使用 mock 或注入 provider。K5 的 `CHK-UART-DIR` 方向判定按 v0.1 范围冻结留到 v0.1 之后；K5-DEF-001 为 post-v0.1 跟踪项，不阻塞 v0.1。v0.1 的 K5 只要求直连零误报、缺对端 `INSUFFICIENT`、可重放。

## 运行方式

```bash
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/pytest -q
```

## 已实现用例

| 文件 | 场景 | 预期结果 |
|---|---|---|
| `test_contracts.py` | 快照加载、provenance / completeness、schema 版本 | 合法快照通过，字段可追溯 |
| `test_contracts.py` | 缺字段、悬空端点、未知网络、重复位号、未知器件类型、非 L2 输入 | 抛出 `SchemaError` 并指出路径 |
| `test_rules_mpn.py` | 型号属性不一致且无冻结清单 | `SUSPECT`，命中决策行 D5 |
| `test_rules_mpn.py` | 缺型号、缺比对基准 | `INSUFFICIENT`，列出缺失资料 |
| `test_rules_mpn.py` | 已冻结清单不一致 / 清单未冻结 | 分别为 `CONFLICT` / `SUSPECT` |
| `test_rules_mpn.py` | 型号一致、连接器不检查 | 不产生结论 |
| `test_rules_uart.py` | 对端引脚无功能定义 | `INSUFFICIENT`，不升级为冲突 |
| `test_rules_uart.py` | 未连接、网络无对端 | `INSUFFICIENT`，命中 U1 / U3 |
| `test_rules_uart.py` | 对端已声明收发方向 | 不产生结论（K1 不判定方向） |
| `test_k5_uart_fixtures.py` | 三个 K5 夹具的 L2 契约、来源说明与变量隔离 | 夹具均自解释；仅 `J1` 功能定义不同 |
| `test_k5_uart_fixtures.py` | UART 直连（正常） | 0 条 UART 结论，`--fail-on conflict` 退出码 0 |
| `test_k5_uart_fixtures.py` | UART 交叉（异常，post-v0.1） | 期望 2 条 `CONFLICT`；strict xfail 作为 post-v0.1 标记，不作为 v0.1 门槛 |
| `test_k5_uart_fixtures.py` | 对端定义缺失（资料不足） | 2 条 `INSUFFICIENT`，不升级，`--fail-on insufficient` 退出码 3 |
| `test_k5_uart_fixtures.py` | 三个夹具重复执行 | 结论序列一致 |
| `test_k5_expected.py` | 期望文件覆盖与脚本登记 | 三个夹具各一条 `k5_uart_cases`；direct / peer-undefined 为 v0.1，crossed 为 post-v0.1 |
| `test_k5_expected.py` | 期望结论与当前规则输出 | 夹具哈希、`input_digest`、结论、计数、退出码、规则执行均一致 |
| `test_k5_expected.py` | v0.1 门槛 | 直连零误报；缺对端仅 `INSUFFICIENT`；交叉不冒充实现且不误报 |
| `test_report.py` | 报告结构 | 七节齐全且顺序固定，含证据表与资料不足清单 |
| `test_report.py` | 重复渲染、空结论 | 输出逐字节一致；空报告明确说明未发现 |
| `test_cli.py` | `--fail-on none` / `suspect` / `conflict` | 退出码 0 / 2 / 0，报告落盘 |
| `test_cli.py` | 仅有资料不足 | 退出码 3 |
| `test_cli.py` | 存在明确冲突 | 退出码 1，证据标记权威冻结 |
| `test_cli.py` | 文件不存在、JSON 非法、缺子命令 | 退出码 4 |
| `test_model_payload.py` | C1 payload 白名单 | 合法字段通过；额外字段、未知等级、重复编号被拒 |
| `test_model_gateway.py` | mock 正常、C1 / C2 拦截、degraded | 阻断时不调用 provider；响应含额外字段或引用越界时降级 |
| `test_model_records.py` | C3 JSONL、ok / degraded / blocked | 字段完整；Key 不落盘；blocked 的 output_digest 为空 |
| `test_explain_cli.py` | `verdicts.json`、`--no-model` 对照、blocked | 结论集合一致；blocked 返回 4 且不生成解释输出 |
| `test_capture_envelope.py` | 顶层 `ok=false`、`value` 业务失败、空数组、非 JSON、日志混排 | 分别报 E-202 / E-203 / E-204 / E-201 / E-205 |
| `test_capture_client.py` | `session list`、`invoke`（`--session` / `--code-file` / `--args` / `--timeout`）、`doc api`、可执行文件缺失、非零退出、超时 | argv 只含真实参数面；失败报 E-101 / E-102 / E-104 / E-106 |
| `test_capture_guard.py` | 白名单、写入 API、写入脚本、`openProject`、前后哈希、审计 | 分别报 E-401 / E-404 / E-403 / E-105；审计不含路径、会话 id 与邮箱 |
| `test_capture_version.py` | session title 版本解析、UNKNOWN_FLAG 事实、`doc api` 形态、基线记录/加载/比对 | 4.1.59 报 E-103；漂移报 E-301；缺失报 E-302 |
| `test_capture_collect.py` | 接口解析、空数组、网表反推、归一化、L2 脱敏 | 解析不到报 E-303；L2 通过 K1 schema 且无原始标识 |
| `test_capture_cli.py` | `doctor` / `capture` 成功与失败、`--dry-run`、输出物 | 退出码 0/5/6/7/8 与文件清单符合预期 |

## K5 夹具（UART 三类结论）

目录 [fixtures/k5-uart](../fixtures/k5-uart/README.md) 提供三个由 `fixtures/synthetic-min/snapshot.json` 派生的 L2 夹具。三者的 `U1`、网络端点与 `J1` 引脚骨架完全一致，只有 `J1` 两个 UART 相关引脚的 `functions` 不同；`fixture.note` 内含来源说明、预期结论与对应用例。

| 文件 | 场景 | 预期结论 | 对应用例 |
|---|---|---|---|
| `uart-direct.json` | `U1.3 TX → J1.1 RX`、`U1.4 RX → J1.2 TX` | 正常：无 UART 结论（v0.1 门槛） | K5-UART-03 / 04 / 11 |
| `uart-crossed.json` | `U1.3 TX → J1.1 TX`、`U1.4 RX → J1.2 RX` | 异常：2 条明确冲突（post-v0.1，非 v0.1 门槛） | K5-UART-05 / 06（strict xfail） |
| `uart-peer-undefined.json` | `J1.1`、`J1.2` 未声明功能 | 资料不足：2 条 `INSUFFICIENT`，不升级（v0.1 门槛） | K5-UART-07 / 08 / 09 / 12 |

```bash
bash scripts/reproduce.sh
.venv/bin/pytest -q tests/test_k5_uart_fixtures.py tests/test_k5_expected.py
```

v0.1 的 K5 门槛为直连零误报、缺对端 `INSUFFICIENT`、可重放，均由通过的用例覆盖。`CHK-UART-DIR` 方向判定不在 v0.1 实现范围；K5-UART-06 的 2 条 `CONFLICT` 期望属于 post-v0.1（K3 全量规则），保留 `xfail(strict=True)` 作为 post-v0.1 标记，不作为 v0.1 验收门槛。规则实现后该用例会变为 XPASS 并让测试失败，提示移除标记并更新本文、夹具说明与目标验收表。`test_k5_expected.py` 同时守住夹具、`fixtures/synthetic-min/expected.json` 与 `scripts/reproduce.sh` 三者一致，防止 K5 产物分裂。完整计划见 [docs/K5-测试计划.md](../docs/K5-测试计划.md)。

## fake 客户端

`fake_lceda.py` 提供 `ScriptedClient` 与 `QueueRunner`，只返回预置的 `session list` / `invoke` / `doc api` 结果，并记录每条命令。测试中通过 `monkeypatch` 替换 `pinlens.capture.commands.build_client` 注入，因此不会启动任何真实进程，也不会读取真实工程。测试数据全部是通用合成对象（`U1` / `J1` / `N_*`），不对应任何真实工程。

## 尚未实现 / post-v0.1 的目标用例

与 [目标验收表](../docs/目标验收表.md) 对应、尚未完成或属于 post-v0.1 的场景：

| 编号 | 场景 | 缺失原因 |
|---|---|---|
| T1 | UART 直连且型号、手册、对端定义齐全 | v0.1 门槛：直连零误报已覆盖；方向判定不在 v0.1 范围 |
| T2 | UART 收发交叉 | post-v0.1（K3 全量规则）；strict xfail 保留为标记，不作为 v0.1 门槛 |
| T4 | 非目标引脚触发 CHK-PIN-FUNC | 该规则未实现 |
| T5 | L0 / L1 数据触发闸门拦截 | 仅有 schema 拒绝非 L2，证据闸门未实现 |

## 约定

- 夹具为独立构造的 L2 合成样例，不来自任何真实工程。
- 不编写空测试或跳过测试充数；未实现的能力在 README 与目标验收表中标注为未完成。
