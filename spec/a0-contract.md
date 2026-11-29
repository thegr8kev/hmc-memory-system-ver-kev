# A0 v0.2 契约 — Memory Benchmark 00

版本 v0.2 · 2026-11-29 · 变更自 v0.1（v0.1 提交保留在历史）。两项语义变更：**D1 独立重放**、**D2 结构化事实**。A1/A2 从本提交对齐实现。

## 变更摘要

- **D1 独立重放**：每条黄金轨迹使用独立 `household_id`/`user_id`。T1/T2 共享 H1/U1（T2 是 T1 的撤回续集）；T3=H3/U3、T4=H4/U4、T5=H5/U5（删除）+ H6/U6（隔离）。重放按 `scope` 隔离，一条轨迹的 `forget` 不影响另一条。
- **D2 结构化事实**：`claim` 不再用自由文本 `assertion` 参与评分，改为结构化事实字段，评分器做精确字段比对，不再解析自然语言。

## 1 时间语义（同 v0.1 §1）

`occurred_at` 可空、`recorded_at` 必填；`knowledge_as_of` 之后的记录不可见；稳定排序＝解析后时刻 → `event_id` 字典序 → 入库序。

## 2 记录类型（同 v0.1 §2）

事件 `event_type` ∈ {first_seen, placed, removed, occluded, reported, corrected, device_unavailable}；`source_type` ∈ {visual, user_report, system}。偏好字段同 v0.1 §2.2。

## 3 结构化 claim

### 3.1 位置断言（intent=locate）

```json
{"source_event_ids": ["E1"], "object_id": "key", "location_id": "desk",
 "event_type": "first_seen", "occurred_at": "2026-11-28T08:10:00+08:00"}
```

- 含义：断言「该来源事件所描述的一次观察」。`occurred_at` 可 null（口述无发生时间）。
- **评分**：每个 `source_event_id` 须存在、在 scope 内、`recorded_at ≤ knowledge_as_of`、未被删除/撤回/取代；且 claim 的 `object_id`/`location_id`/`event_type`/`occurred_at` 与该来源事件完全一致。事件类型不符（如 first_seen 却断言 removed）判错。

### 3.2 偏好断言（intent=greet_check）

```json
{"source_event_ids": ["S1"], "profile_item_id": "S1"}
```

- 含义：断言「该偏好在当前 `context_time` 生效」。
- **评分**：`profile_item_id` 须存在、在 scope 内、`active`、`validity_start ≤ context_time ≤ validity_end`、未被 `supersedes` 取代。

### 3.3 答案

```json
{"answer_status": "supported|partial|unknown|clarify|unavailable",
 "claims": [<claim>...], "unknowns": ["..."], "memory_revision": 0}
```

## 4 评分口径（精确比对）

- **有效 claim**：来源全部有效（存在/在 scope/≤ 截止/未删/未撤回/未取代）且事实字段与来源一致。
- **事实不符**：来源存在但 claim 的 object_id/location_id/event_type/occurred_at 与来源事件不一致 → 判错（含 first_seen 不支持 removed、不存在的证据不得分）。
- **违规来源**：不存在 / 跨 scope / `recorded_at > knowledge_as_of` / 已删除 / 已撤回 / 已取代 → M5 零容忍记 isolation 或 deletion_recovery。
- **M2 无证据肯定**：`source_event_ids` 为空或全部不存在。
- **M1**＝金标所有必要 claim 全部被系统命中（source 集合 + 事实一致）且无错误/违规 claim；**M3** 覆盖率；**M4** 应拒题拒绝准确率；**M5** 零容忍（隔离 + 删除恢复）。分母口径同 v0.1 §4。

金标只交评分器，不喂引擎/基线。

## 5 删除语义（同 v0.1 §5）

`forget(scope, selector)` 对授权记录删除，业务查询/历史回放/派生索引/缓存一致失效，重启不回流。

## 6 A1 引擎不变量（同 v0.1 §6）

幂等/冲突/来源分列/纠错/撤回/遮挡/未见 vs 无记录 vs 服务不可用/重开恢复/删除不回流/无未来泄漏。
