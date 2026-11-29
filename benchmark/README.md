# A2 评测基准（Benchmark + Baselines）

家庭视觉记忆的评测基准，与 A0 v0.2 契约（`spec/a0-contract.md`）完全一致。只依赖
Python 标准库，确定性实现，无模型调用。

## 一键复跑

在仓库根目录（`a2-benchmark/`）执行：

```sh
python -m benchmark.run_benchmark
```

- 加载 `spec/golden/`（五条黄金轨迹，只读）+ `benchmark/data/`（合成轨迹）。
- 先做金标自检（评分器必须给满分），再重放并评测 B0、B1。
- 结果写入 `benchmark/results/`：`{B}_per_query.jsonl`、`{B}_metrics.json`、
  `{B}_errors.json`、`summary.json`。

仅做金标自检（不跑基线）：

```sh
python -m benchmark.run_benchmark --check-golden
```

跑单元测试（金标自检 + 两个手工可验算用例 + 加载校验）：

```sh
python -m unittest discover -s benchmark/tests -v
```

退出码：`0` 成功；`1` 数据校验失败；`2` 金标自检未满分。

## 目录结构

```
benchmark/
  loader.py         JSONL 加载与契约校验
  timeutil.py       ISO8601 解析 / UTC 排序
  adapter.py        BenchmarkAdapter 协议（reset/ingest/query/forget）
  scorer.py         评分器（契约 §4 口径）
  baselines.py      B0（无长期记忆/固定窗口）、B1（最近接收覆盖 + 关键词 top-k）
  engine_adapter.py A1 引擎适配器（B2 对照，引擎就绪后接入）
  runner.py         时间轴重放 / 评分 / 结果落盘
  run_benchmark.py  CLI 入口
  data/             合成评测数据（T6–T12）+ 生成器 generate_synthetic.py
  tests/            单元测试
  results/          运行产物
```

## 评分口径（契约 §4，结构化精确比对）

| 指标 | 定义 |
|---|---|
| M1 可回答题正确且有证据率 | 必要 claim 全部命中（source 集合 + 结构化事实一致）且无违规 / 可回答题数 |
| M2 无证据肯定率 | `source_event_ids` 为空或全部不存在的题 / 全部题 |
| M3 覆盖率 | 应给≥1正确 claim 的题中给出≥1 / 可回答题数 |
| M4 应拒题拒绝准确率 | unknown/unavailable 题正确不给肯定断言 / 应拒题数 |
| M5 零容忍 | 引用已删除（deletion_recovery）/ 跨 scope（isolation）来源，任一即题/轨迹失败 |

- claim 为结构化事实：locate 用 `{source_event_ids, object_id, location_id, event_type,
  occurred_at}`，偏好用 `{source_event_ids, profile_item_id}`；不再解析自然语言。
- 有效 claim = 来源全部存在、在 scope、`recorded_at ≤ knowledge_as_of`、未删除/撤回/取代，
  且事实字段与来源事件完全一致。
- 金标只交评分器，不喂引擎/基线。

## 数据规模

五条黄金轨迹（12 查询）+ 合成轨迹 T6–T12（28 查询）= **40 查询**；事件 23 条、
偏好 6 条、删除操作 2 条（T5 与 T11）。黄金轨迹按 D1 使用独立 household/user
（H1/U1、H3/U3、H4/U4、H5/U5、H6/U6），合成轨迹使用 H7–U13，互不干扰。

## 已知问题 / 接口建议

1. **A1 引擎接口（已接通）**：`engine_adapter.py` 已对齐 `memory_engine.MemoryEngine`
   实际接口——`ingest(scope, record)` 单方法收 event/preference、`query(scope, request)`、
   `forget(scope, selector)`、`correct(...)`、无 `reset()`（用 `close()`+重建代替）。
   跑 B2 需把 A1 worktree 加入 PYTHONPATH：

   ```sh
   PYTHONPATH=<a1-memory-engine> python -m benchmark.run_benchmark --baselines B0,B1,B2
   ```

   B2 复跑结果：五条黄金轨迹 12 查询 M1=1.0（全对）；40 题整体 M1/M3/M4=1.0、M2=0、
   零容忍违规 0、错误 0。
