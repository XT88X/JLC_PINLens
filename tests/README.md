# 测试

K1 与 K4 已实现可运行测试，全部只使用 L2 合成夹具，不读取 `private/`，不访问外网；模型调用只使用 mock 或注入 provider。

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

## 尚未实现的目标用例

与 [目标验收表](../docs/目标验收表.md) 对应、但 K1 尚未覆盖的场景：

| 编号 | 场景 | 缺失原因 |
|---|---|---|
| T1 | UART 直连且型号、手册、对端定义齐全 | 需要已冻结的手册与对端定义 |
| T2 | UART 收发交叉 | 方向判定属于 K2 |
| T4 | 非目标引脚触发 CHK-PIN-FUNC | 该规则未实现 |
| T5 | L0 / L1 数据触发闸门拦截 | 仅有 schema 拒绝非 L2，证据闸门未实现 |

## 约定

- 夹具为独立构造的 L2 合成样例，不来自任何真实工程。
- 不编写空测试或跳过测试充数；未实现的能力在 README 与目标验收表中标注为未完成。
