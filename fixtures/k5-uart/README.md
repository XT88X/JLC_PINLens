# K5 UART 夹具

本目录只存放 K5（`CHK-UART-DIR` 直连 / 交叉）用的 L2 合成夹具。三个夹具都由 [synthetic-min](../synthetic-min/snapshot.json) 派生，不包含任何真实工程、公司、位号、型号、网络名或截图。

## 共同来源与构造方式

- 保留 `synthetic-min` 的合成器件 `U1`（8 脚）、`J1`（4 脚接口）、四条合成网络与 `S1` 图页。
- 三个夹具的 `U1`、网络端点与 `J1` 引脚编号 / 名称 / 连接关系完全一致，只有 `J1` 两个 UART 相关引脚的 `functions` 不同；因此结论差异只来自对端方向定义。
- 为避免 `CHK-MPN` 干扰 K5，三个夹具把合成型号属性 `mpn` 与 `mpn_mounted` 都设为 `SYNTH-8P-A`。
- `frozen_inputs.frozen = true` 只表示“夹具自身的合成定义是本夹具的权威基线”，用于驱动规则的三类结论分支，**不代表任何真实器件手册、对端设备或工程资料**。
- 夹具正文的 `fixture.note` 同时写入来源说明、预期结论与对应测试用例编号，便于单独打开文件时自解释。

## 夹具清单

| 文件 | 场景 | 关键差异 | 预期结论 | 对应用例 |
|---|---|---|---|---|
| [uart-direct.json](uart-direct.json) | UART 直连 | `U1.3 TX → J1.1 RX`、`U1.4 RX → J1.2 TX` | 正常：不产生 UART 结论 | K5-UART-03 / 04 / 11 |
| [uart-crossed.json](uart-crossed.json) | UART 交叉（反接） | `U1.3 TX → J1.1 TX`、`U1.4 RX → J1.2 RX` | 异常：2 条明确冲突（`U1.3`、`U1.4`） | K5-UART-05 / 06（strict xfail） |
| [uart-peer-undefined.json](uart-peer-undefined.json) | 对端定义缺失 | `J1.1`、`J1.2` 的 `functions` 均为空 | 资料不足：2 条 `INSUFFICIENT`，不得升级为明确冲突或可疑连接 | K5-UART-07 / 08 / 09 / 12 |

## 当前状态

- 直连与对端定义缺失两类夹具的预期结论可以由现有规则产出，构成 v0.1 的 K5 门槛：直连零误报、缺对端只出 `INSUFFICIENT`。
- 三个夹具的期望结论同时登记在 [fixtures/synthetic-min/expected.json](../synthetic-min/expected.json) 的 `k5_uart_cases`，并由 `scripts/reproduce.sh` 复算对照；`tests/test_k5_expected.py` 守住“夹具、期望文件、可复现脚本”三者一致，避免 K5 产物分裂。
- 交叉夹具的“异常”分支属于 post-v0.1（K3 全量规则），不作为 v0.1 验收门槛：`CHK-UART-DIR` 当前只声明 `INSUFFICIENT`，交叉样例不会产生任何结论。对应测试 `test_crossed_fixture_must_report_two_conflicts` 使用 `strict=True` 的 `xfail` 保留为 post-v0.1 标记 **K5-DEF-001**；规则实现后该用例会变为 XPASS 并使测试失败，提示移除标记、更新本文件、`expected.json` 的 `post_v0_1_expected` 与验收表。
- 详细测试计划见 [docs/K5-测试计划.md](../../docs/K5-测试计划.md)。

## 运行

```bash
bash scripts/reproduce.sh
.venv/bin/pytest -q tests/test_k5_uart_fixtures.py tests/test_k5_expected.py
```
