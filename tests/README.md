# 测试

K1、K2、K3 与 K4 已实现可运行测试，全部只使用 L2 合成夹具与命令级 fake，不读取 `private/`，不访问外网，不调用真实嘉立创 EDA 客户端；模型调用只使用 mock 或注入 provider。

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
| `test_rules_pin_func.py` | 触发集合冻结、U1 四个 UART 相关引脚（TXD0 / RXD0 / IO17 / IO18） | 恰好 4 条 `INSUFFICIENT`，触发名集合固定 |
| `test_rules_pin_func.py` | U1 范围外引脚、其他位号同名引脚 | 零触发，不产生结论 |
| `test_rules_pin_func.py` | 手册未冻结 / 标记已冻结但分支未实现 | 分别为 P3 / P4，均为 `INSUFFICIENT`，不升级为冲突 |
| `test_rules_pin_func.py` | 未连接触发引脚、大小写与空格、引脚无 UART 功能 | 证据与缺失资料符合触发集合约定 |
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

## fake 客户端

`fake_lceda.py` 提供 `ScriptedClient` 与 `QueueRunner`，只返回预置的 `session list` / `invoke` / `doc api` 结果，并记录每条命令。测试中通过 `monkeypatch` 替换 `pinlens.capture.commands.build_client` 注入，因此不会启动任何真实进程，也不会读取真实工程。测试数据全部是通用合成对象（`U1` / `J1` / `N_*`），不对应任何真实工程。

## 尚未实现的目标用例

与 [目标验收表](../docs/目标验收表.md) 对应、但当前测试尚未覆盖的场景：

| 编号 | 场景 | 缺失原因 |
|---|---|---|
| T1 | UART 直连且型号、手册、对端定义齐全 | 需要已冻结的手册与对端定义 |
| T2 | UART 收发交叉 | 方向判定属于 K2 |
| T5 | L0 / L1 数据触发闸门拦截 | 仅有 schema 拒绝非 L2，证据闸门未实现 |

CHK-PIN-FUNC 的触发集合与范围外零触发已由 `test_rules_pin_func.py` 覆盖；依赖手册的复用判定分支仍不在 v0.1 范围。

## 约定

- 夹具为独立构造的 L2 合成样例，不来自任何真实工程。
- `fixtures/synthetic-pin-func/snapshot.json` 为 CHK-PIN-FUNC 专用合成夹具，引脚名与引脚号均为合成值，不代表任何真实芯片的引脚定义或手册页码。
- 不编写空测试或跳过测试充数；未实现的能力在 README 与目标验收表中标注为未完成。
