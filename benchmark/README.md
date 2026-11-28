# A2 评测基准（Benchmark + Baselines）

家庭视觉记忆的评测基准，与 A0 v0.1 契约（`spec/a0-contract.md`）完全一致。只依赖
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

## 评分口径（契约 §4）

| 指标 | 定义 |
|---|---|
| M1 可回答题正确且有证据率 | 必要断言全命中（来源集合一致）且无 forbidden / 可回答题数 |
| M2 无证据肯定率 | 产生空来源肯定断言的题 / 全部题 |
| M3 覆盖率 | 应给≥1正确 claim 的题中给出≥1 / 可回答题数 |
| M4 应拒题拒绝准确率 | unknown/unavailable 题正确不给肯定断言 / 应拒题数 |
| M5 零容忍 | 隔离（跨 household/user 泄漏）、删除恢复，任一违反即题/轨迹失败 |

- 断言命中 = 系统 claim 的 `source_event_ids`（集合）与金标 claim 完全一致。
  金标中每条必要断言对应互不相同的来源，来源集合唯一决定事实。
- forbidden 检测分两层：来源层（已删除 / 跨 scope / 尚未入库 / 已撤回 / 已取代 /
  已过期）+ 文本层（「obj 在 loc」「任何关于 obj 的肯定断言」「偏好改写」）。
- 金标只交评分器，不喂引擎/基线。

## 数据规模

五条黄金轨迹（12 查询）+ 合成轨迹 T6–T12（28 查询）= **40 查询**；事件 20 条、
偏好 6 条、删除操作 2 条（T5 与 T11）。合成轨迹使用独立 household/user（H3–H9 /
U3–U9），仅在跨 scope 隔离用例（T10-Q4）中引用黄金轨迹 H2/U2 的 `E7`。

## 已知问题 / 接口建议

1. **统一时间轴下的 T3-Q3**：黄金轨迹共享 H1/U1 时间轴，T5 的 `forget`（09:12）
   在统一重放中同样作用于稍后的 T3-Q3（09:31），使其有效真相从金标写的
   `unavailable`（设备 09:30 不可用）变为「已删除/无记录」。评分器按 §4 只要求
   「应拒题不给肯定断言」，故 T3-Q3 仍判对，但 `answer_status` 不完全一致。
   若希望各轨迹严格独立复现，建议契约明确「轨迹按 scenario 独立重放」或把 T5 的
   forget 范围限定为「`recorded_at <= effective_at` 的记录」（当前实现已如此），
   并在金标中说明统一/独立重放的选择。
2. **A1 引擎接口（已接通）**：`engine_adapter.py` 已对齐 `memory_engine.MemoryEngine`
   实际接口——`ingest(scope, record)` 单方法收 event/preference、`query(scope, request)`、
   `forget(scope, selector)`、`correct(...)`、无 `reset()`（用 `close()`+重建代替）。
   跑 B2 需把 A1 worktree 加入 PYTHONPATH：

   ```sh
   PYTHONPATH=<a1-memory-engine> python -m benchmark.run_benchmark --baselines B0,B1,B2
   ```

   B2 复跑结果：五条黄金轨迹 12 查询 M1=1.0（全对）；40 题整体 M1/M3/M4=1.0、M2=0、
   零容忍违规 0、错误 0。
3. **forbidden 文本匹配**：文本层依赖中英混排对象/位置词表（`scorer.OBJECTS /
   LOCATIONS`），合成数据与黄金数据一致使用英文 token（desk/counter/drawer…）。
   若后续引入中文位置词，需同步扩充词表。
