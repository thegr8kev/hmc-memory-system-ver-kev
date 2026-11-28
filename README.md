# DevLab Research — 家庭视觉记忆与语音陪伴系统

科研仓库（Memory Benchmark 00）。与 V4 验收仓 `devlab-benchmark` 分离，本仓只承载科研实现。

- `spec/a0-contract.md` — A0 v0.1 契约：事件/偏好/查询/结果/评分/时间/纠错/删除语义
- `spec/golden/events.jsonl` — 五条黄金轨迹的生活事件（按 `recorded_at` 序）
- `spec/golden/preferences.jsonl` — T4 偏好记录
- `spec/golden/queries.jsonl` — 全部查询（含 `knowledge_as_of`、`scope`、`intent`）
- `spec/golden/answers.json` — 每查询的期望输出（金标，含 `_operations` 删除步骤）

A1（事实记忆，Codex）与 A2（评测基线，DeepSeek Pro）从 A0 提交（本 `main` HEAD）并行分叉。

写入域约定：A1 → `memory_engine/` + 专属测试；A2 → `benchmark/` + 专属测试；X1 → `adapters/xiaozhi/`；A3 → `baselines/grok_lexical/`。`spec/` 为冻结契约，实现者只读。
