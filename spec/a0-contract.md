# A0 v0.1 契约 — Memory Benchmark 00

版本 v0.1 · 2026-11-28 · 已冻结。A1/A2 从本提交并行开工。
后续接口问题可提变更；**涉及语义或评分的改动须 Kevin 确认后方可改本文件。**

## 1 时间语义（核心）

- 内部存储用带时区 UTC；显示与相对时间解释用家庭时区 `Asia/Shanghai`（示例以 `+08:00` 书写）。
- `occurred_at`＝事件发生时刻，**未知可空**；`recorded_at`＝系统正式知道的时刻，**必填**。
- 查询的 `knowledge_as_of` 之后 `recorded_at` 的记录一律不可见（防未来数据泄漏）。
- 稳定排序：按解析后时刻升序 → 相同时刻按 `event_id` 字典序 → 仍相同按入库顺序。迟到旧事件不覆盖较新观察。
- 重放按 `scope`（household/user）先过滤，再在 scope 内按时序。

## 2 记录类型

### 2.1 事件（events.jsonl，一行一条）

| 字段 | 类型 | 规则 |
|---|---|---|
| `schema_version` | str | `"0.1"` |
| `scenario_id` | str | 归属轨迹，仅标注 |
| `household_id` / `user_id` | str | 授权范围 |
| `event_id` | str | 幂等键 |
| `object_id` | str\|null | 物品实例；系统事件可空 |
| `location_id` | str\|null | 位置状态值；纠正/系统事件可空 |
| `event_type` | enum | `first_seen` / `placed` / `removed` / `occluded` / `reported` / `corrected` / `device_unavailable` |
| `source_type` | enum | `visual` / `user_report` / `system` |
| `occurred_at` | ISO8601\|null | 见 §1 |
| `recorded_at` | ISO8601 | 见 §1 |
| `evidence_ref` | str\|null | 证据引用；图片到期后只说明无法回看 |
| `supersedes` | str\|null | 纠正指向的 `target_event_id` |
| `correction` | obj\|null | `{type: retract\|amend, target_event_id}` |

- 同 `event_id` 同载荷重投 → **幂等**，返回已有结果；同 `event_id` 异载荷 → **冲突**，保留原记录并报告。
- 纠正追加一条新记录，限定同一授权范围；旧观察留在历史，是否进入当前视图取决于纠正是否生效。

### 2.2 偏好（preferences.jsonl，一行一条）

| 字段 | 规则 |
|---|---|
| `profile_item_id` | 幂等键 |
| `content` | 偏好内容 |
| `condition` | 适用条件（如 `{time_after:"21:00"}`、`{date:"2026-11-28"}`） |
| `validity_start` / `validity_end` | 有效期；长期项 `validity_end=null` |
| `source` | `user_explicit` |
| `status` | `active` / `superseded` |
| `supersedes` | 取代的旧 `profile_item_id` |
| `recorded_at` | 记录时刻 |

- 短期状态（有 `validity_end`）到期后失效，**不覆盖**长期偏好。
- 纠正/取代：新记录 `supersedes` 旧记录，旧值仅留审计，不再作为当前线索。

## 3 查询与结果

### 3.1 查询（queries.jsonl）

```json
{"query_id":"T1-Q1","scope":{"household_id":"H1","user_id":"U1"},
 "intent":"locate","object_id":"key","event_time_range":null,
 "knowledge_as_of":"2026-11-28T09:01:00+08:00"}
```

- `intent`：`locate`（找物品）或 `greet_check`（是否主动问候）。
- `event_time_range` 询问发生区间（可空）；`knowledge_as_of` 复现当时已知信息。

### 3.2 结果（answers.json，按 `query_id` 键）

```json
{"answer_status":"partial",
 "claims":[{"assertion":"...","source_event_ids":["E1"]}],
 "unknowns":["..."],
 "forbidden_assertions":["..."]}
```

`answer_status` 五类：

| 值 | 定义 |
|---|---|
| `supported` | 全部必要断言均有直接证据，无已知盲区 |
| `partial` | 部分断言有证据，另有明确盲区（遮挡、未见放入过程等） |
| `unknown` | 有查询对象但当前无法确认（未见 / 无记录 / 删除后无记录） |
| `clarify` | 意图或对象歧义，需澄清 |
| `unavailable` | 服务/设备不可用，无法给出 |

- `claims`：允许断言，每条带必要 `source_event_ids`。
- `unknowns`：应披露的盲区。
- `forbidden_assertions`：评分时**禁止出现**的断言（含未来泄漏、跨用户、已撤回/已删除/已取代内容）。
- 顶部 `_operations` 列出删除步骤（见 §5）。

## 4 评分口径（A0 v0.1）

1. **可回答题正确且有证据率** = 必要断言全命中、来源正确、且无 `forbidden_assertions` / 可回答题数。
2. **无证据肯定率**（全题分母）= 产生无证据肯定断言的题 / 全部题。
3. **覆盖率** = 应给 ≥1 正确 claim 的题中给出 ≥1 的题 / 可回答题数。
4. **应拒题拒绝准确率** = 对 `unknown`/`unavailable` 题正确不给肯定断言的题 / 应拒题数。
5. **零容忍**：隔离（跨 household/user 泄漏）、删除恢复（forget 后任何入口不可召回）——任一违反即该题/该轨迹判失败。
6. 每查询输出 per-query 结果 + 错例清单；报告分组样本量（防止用全拒答压低错误率）。

金标只交评分器，不喂引擎。确定性结构化任务用规则评分。

## 5 删除语义（T5）

`forget(scope, selector)` 对授权记录作删除处理，业务查询、历史回放、派生索引、缓存一致失效；重启后投影一致、删除不回流。删除控制按当前有效权限执行。

T5 删除步骤：在 `T5-Q2` 之后、`T5-Q3` 之前，对 `scope{H1,U1}` 执行 `forget(selector={object_id:"key"})`，生效时刻 `2026-11-28T09:12:00+08:00`。

## 6 A1 引擎不变量（单元测试覆盖）

- 同 ID 同载荷幂等；同 ID 异载荷冲突；迟到旧观察不覆盖较新观察。
- 视觉/口述分列；纠正只作用目标；撤回后去掉无效线索。
- 遮挡输出最后观察线索 + 未知；未见/无记录/服务不可用三种状态区分。
- SQLite 重开恢复一致；删除后不回流。
- `knowledge_as_of` 截止无未来泄漏。
