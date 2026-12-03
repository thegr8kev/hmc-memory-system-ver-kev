# hmc-memory-system-ver-kev

家庭视觉记忆与个性化语音陪伴系统（Home Memory Companion）的**确定性时间与来源感知记忆引擎（Kevin 独立公开版）**。

本项目面向独居与居家养老场景，提供一个**零第三方强制依赖（仅需 Python 3.11+ 标准库与内置 SQLite）**的轻量化、可审计、防幻觉记忆内核与口语查询服务，可直接作为 [Manuscript-chen/home-memory-companion](https://github.com/Manuscript-chen/home-memory-companion) 视觉状态机与语音交互层的即插即用记忆后端。

---

## 核心特性

- **零第三方强制依赖**：核心引擎、桥接适配器、中文语义召回、本地 HTTP 服务与单页调试台全部基于 `Python 3.11+` 标准库与 `sqlite3`，开箱即跑，无需 `pip install`。
- **证据驱动与零幻觉防线（`M2 = 0.0`, `M5 = 0`）**：每条位置结论必须溯源至经授权、未删除、未撤回且满足时间截止点（`knowledge_as_of`）的真实事件；无依据移走、未确认口述与跨户数据一律拦截。
- **双时间账本与可逆治理**：追加写（append-only）事件账本区分 `occurred_at`（发生时刻）与 `recorded_at`（入库时刻），原生支持历史时间切片回溯（`as_of`）、局部遗忘（`forget`）与按户清库代次守卫（`clear_scope` / `StaleBatchError`，对齐 `G-08`）。
- **同名多实例与五态保守回答**：支持 `(object_id, instance_id)` 独立状态追踪与选择性遗忘；严格区分 `supported`（在场确信）、`partial`（遮挡 `occluded` / 未分离 `unseparated` / 有依据移走 `removed` / 口述与视觉冲突）、`unknown`（无记录或已删除）、`clarify`（目标不明或歧义需追问）、`unavailable`（设备断流），并通过长辈友好中文渲染器隐藏所有内部英文枚举。
- **三级中文口语查询与 ASR 容错**：词典/动态别名（`GET/POST /api/aliases`）→ ASR 同音/单字错别字容错 → 老人口语绕说法字符 n-gram 召回，同时预留 `VectorRecallPlugin` 协议接入外部向量检索模型。
- **事实与偏好严格解耦**：通过 `adapters/mem0_bridge` 提供 `B0-Pref` / `B1-Pref` / `B2-Pref` 三组个人偏好与短期状态对照层（内置零依赖规则引擎，并支持注入真实 `mem0` SDK），确保长期偏好或临时情绪**绝不篡改或伪造物品真实位置**。

---

## 三层记忆架构

```mermaid
flowchart TB
    subgraph INPUT["上游感知与交互输入"]
        V["单摄/视觉状态机事件 (HMC / Vision)"]
        S["语音回读确认 (speech_confirms agreed=True)"]
        Q["长辈中文口语问句 / 错别字 / 绕说法"]
        D["日常陪伴对话 (称呼 / 勿扰时段 / 临时情绪)"]
    end

    subgraph L1["层 1：生活事件事实记忆引擎 (memory_engine + adapters)"]
        HB["HMC 桥接适配层 (adapters/hmc_bridge)"]
        VA["通用视觉适配层 (adapters/vision)"]
        ME["确定性 SQLite 事实记忆引擎 (memory_engine)"]
        HB --> ME
        VA --> ME
    end

    subgraph L2["层 2：中文口语查询服务与调试台 (query_service + ui/debug)"]
        SR["三级中文语义召回与动态别名 (SemanticRecallResolver + AliasStore)"]
        QS["单线程 HTTP 查询服务 (/api/query /api/aliases /api/health)"]
        UI["零构建单页可视化调试台 (ui/debug)"]
        SR --> QS
        UI <--> QS
    end

    subgraph L3["层 3：个人长期偏好与短期状态对照层 (adapters/mem0_bridge)"]
        MB["三组偏好存储对照 (B0-Pref / B1-Pref / B2-Pref)"]
        SDK["可选外部 Mem0 SDK 后端挂点 (LocalRuleMem0Backend / mem0)"]
        MB --- SDK
    end

    V --> HB
    S --> HB
    Q --> SR
    QS <--> ME
    D --> MB
    ME -. "红线隔离：偏好只读陪伴上下文，绝不改写物品位置事实" .- MB
```

---

## 30 秒快速上手

### 环境要求

- **必需**：`Python 3.11+`（标准库 + 内置 `sqlite3`，**无需安装任何 pip 包**）
- **可选**：`Node.js 18+`（仅用于运行 `ui/debug/client.test.mjs` 前端单元测试）

以下命令均在仓库根目录直接执行。

### 1. 运行 40 题生活事件记忆基准评测（`B0` / `B1` / `B2`）

**Windows CMD (`cmd.exe`)**
```bat
python -B -m benchmark.run_benchmark --baselines B0,B1,B2
```

**PowerShell / macOS / Linux**
```bash
python -B -m benchmark.run_benchmark --baselines B0,B1,B2
```

### 2. 运行个人偏好与短期状态三组对照评测（`B0-Pref` / `B1-Pref` / `B2-Pref`）

**Windows CMD (`cmd.exe`)**
```bat
python -B -m adapters.mem0_bridge
```

**PowerShell / macOS / Linux**
```bash
python -B -m adapters.mem0_bridge
```

### 3. 命令行单次中文问句试跑（正常问句 + ASR 错字容错 + 时间切片）

**Windows CMD (`cmd.exe`)**
```bat
python -B -m query_service --seed-demo --once-query "我的钥匙放哪了？" --knowledge-as-of "2026-11-28T08:15:00+08:00"
python -B -m query_service --seed-demo --once-query "我的车要匙放哪了？" --knowledge-as-of "2026-11-28T08:30:00+08:00"
```

**PowerShell / macOS / Linux**
```bash
python -B -m query_service --seed-demo --once-query "我的钥匙放哪了？" --knowledge-as-of "2026-11-28T08:15:00+08:00"
python -B -m query_service --seed-demo --once-query "我的车要匙放哪了？" --knowledge-as-of "2026-11-28T08:30:00+08:00"
```

> 说明：`08:15` 切片返回 `supported`（`desk`）；`08:30` 切片因 `08:20` 发生遮挡自动降级为 `partial` 并如实告知“08:20 被遮挡后当前位置未知”，且 ASR 错字 `"车要匙"` 同样精准命中 `key`。

### 4. 启动本地 HTTP 查询服务与单页调试台

**Windows CMD (`cmd.exe`)**
```bat
python -B -m query_service --seed-demo --host 127.0.0.1 --port 8765
```

**PowerShell / macOS / Linux**
```bash
python -B -m query_service --seed-demo --host 127.0.0.1 --port 8765
```

启动后在浏览器打开 `http://127.0.0.1:8765/` 即可使用可视化调试台，健康检查接口为 `http://127.0.0.1:8765/api/health`。

### 5. 一键运行全套自动化测试

**Windows CMD (`cmd.exe`)**
```bat
python -B -m unittest discover -s adapters/vision -p "test_*.py" && ^
python -B -m unittest discover -s adapters/hmc_bridge/tests -p "test_*.py" && ^
python -B -m unittest discover -s adapters/mem0_bridge/tests -p "test_*.py" && ^
python -B -m unittest discover -s query_service/tests -p "test_*.py" && ^
python -B -m unittest discover -s tests -p "test_*.py" && ^
python -B -m unittest discover -s benchmark/tests -p "test_*.py" && ^
node --test ui/debug/client.test.mjs
```

**PowerShell (`powershell.exe` / `pwsh`)**
```powershell
python -B -m unittest discover -s adapters/vision -p "test_*.py"
python -B -m unittest discover -s adapters/hmc_bridge/tests -p "test_*.py"
python -B -m unittest discover -s adapters/mem0_bridge/tests -p "test_*.py"
python -B -m unittest discover -s query_service/tests -p "test_*.py"
python -B -m unittest discover -s tests -p "test_*.py"
python -B -m unittest discover -s benchmark/tests -p "test_*.py"
node --test ui/debug/client.test.mjs
```

**macOS / Linux (`bash` / `zsh`)**
```bash
python3 -B -m unittest discover -s adapters/vision -p "test_*.py" && \
python3 -B -m unittest discover -s adapters/hmc_bridge/tests -p "test_*.py" && \
python3 -B -m unittest discover -s adapters/mem0_bridge/tests -p "test_*.py" && \
python3 -B -m unittest discover -s query_service/tests -p "test_*.py" && \
python3 -B -m unittest discover -s tests -p "test_*.py" && \
python3 -B -m unittest discover -s benchmark/tests -p "test_*.py" && \
node --test ui/debug/client.test.mjs
```

---

## 与 `home-memory-companion` 快速对接示例

只需 15 行标准库 Python 代码，即可把视觉状态机输出写入记忆引擎并生成长辈友好的中文播报句：

```python
from adapters.hmc_bridge import HmcBridgeAdapter, render_spoken_answer
from memory_engine import MemoryEngine

scope = {"household_id": "H-DEMO", "user_id": "U-ELDER"}
with MemoryEngine("hmc_memory.sqlite") as engine:
    bridge = HmcBridgeAdapter(
        engine,
        scope,
        allowed_slots=["entry.cabinet.top", "living.coffee.top", "dining.table.top"],
    )
    bridge.ingest_visual(
        event_id="E-KEY-01",
        cls="keys",
        action="placed",
        slot_id="entry.cabinet.top",
        ts="2026-12-03T08:10:00",  # 自动补齐 +08:00 时区
        instance_id=1,
        evidence_path="evidence/2026-12-03/entry_01.jpg",
        bbox=[120, 80, 210, 150],
    )
    answer = bridge.query("keys", instance_id=1, knowledge_as_of="2026-12-03T08:30:00")
    spoken = render_spoken_answer(answer)
    print(spoken["spoken_text"])
    # 输出：钥匙在玄关柜台面，最后一次是在08:10看到的。
```

完整 9 字段数据契约映射、语音确认门控、动态别名注册、清库防旧批次回流（`G-08`）以及外部 `mem0` / 向量模型扩展指南，请查阅：[docs/HMC_INTEGRATION_GUIDE.md](docs/HMC_INTEGRATION_GUIDE.md)。

---

## 仓库目录结构

| 目录 / 文件 | 职责说明 |
| --- | --- |
| `memory_engine/` | A0 v0.2 / v0.2.1 确定性 SQLite 事实记忆引擎（追加写账本、多实例投影、`unseparated`、`forget`、`clear_scope` 代次守卫） |
| `adapters/hmc_bridge/` | 面向 `Manuscript-chen/home-memory-companion` 的即插即用桥接层（词表映射、槽位白名单、安全相对路径校验、语音确认门控、长辈友好中文播报渲染） |
| `adapters/mem0_bridge/` | 个人长期偏好与短期状态三组对照层（`B0-Pref` / `B1-Pref` / `B2-Pref`、`LocalRuleMem0Backend` 与真实 `mem0` SDK 挂点） |
| `adapters/vision/` | 通用单摄视觉事件适配层与离线样例轨迹 |
| `query_service/` | 单线程本地 HTTP 服务（`/api/query`、`/api/aliases`、`/api/health`）、三级中文语义召回（`SemanticRecallResolver`）与单次 CLI |
| `ui/debug/` | 零构建同源单页调试台与前端单元测试（`client.test.mjs`） |
| `benchmark/` | 40 题生活事件记忆基准测试框架（`B0` 无时间 / `B1` 窗口覆写 / `B2` 完整 A1 引擎）与评分器 |
| `spec/` | A0 v0.2 / v0.2.1 契约文档与五条黄金轨迹数据集 |
| `tests/` | 核心引擎单测、多实例/未分离/清库代次单测与全链路端到端垂直切片测试（`tests/m1/test_hmc_vertical_slice.py`） |
| `docs/HMC_INTEGRATION_GUIDE.md` | 面向组员仓库的 9 字段契约映射与分场景接入指南 |

---

## 实测评测指标

### 1. 生活事件事实记忆基准评测（A0 v0.2，40 题）

| 基线 | 说明 | M1（有据正确率） | M2（无据肯定率） | M3（覆盖率） | M4（应拒准确率） | 状态一致率 | M5（零容忍违规） | 结论 |
| --- | --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `B0` | 仅末条快照（无时间/来源治理） | 0.3333 | 0.0000 | 0.7000 | 1.0000 | 0.5750 | 0 | 20 errors |
| `B1` | 滑动窗口覆写 | 0.5000 | 0.0000 | 0.9667 | 1.0000 | 0.8000 | 0 | 15 errors |
| `B2` | **本仓完整 `MemoryEngine`** | **1.0000** | **0.0000** | **1.0000** | **1.0000** | **1.0000** | **0** | **40/40 PASS** |

### 2. 个人偏好与短期状态三组对照评测（`adapters.mem0_bridge`，6 场景）

| 存储方案 | 称呼变更 | 勿扰时段条件 | 临时情绪次日失效 | 用户遗忘清空 | 跨户隔离 | 不污染位置事实 | 得分 |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `B0-Pref`（无长期偏好） | FAIL | FAIL | FAIL | PASS | PASS | PASS | 3/6 |
| `B1-Pref`（SQLite 结构化偏好） | PASS | PASS | PASS | PASS | PASS | PASS | **6/6** |
| `B2-Pref`（`Mem0PreferenceAdapter`） | PASS | PASS | PASS | PASS | PASS | PASS | **6/6** |

### 3. 全量自动化测试统计

| 测试套件 | 运行命令 | 用例数 | 状态 |
| --- | --- | :---: | :---: |
| 通用视觉适配层 | `python -B -m unittest discover -s adapters/vision -p "test_*.py"` | 19 | PASS |
| HMC 组员桥接层 | `python -B -m unittest discover -s adapters/hmc_bridge/tests -p "test_*.py"` | 17 | PASS |
| 偏好对照与 Mem0 适配层 | `python -B -m unittest discover -s adapters/mem0_bridge/tests -p "test_*.py"` | 11 | PASS |
| 查询服务与中文语义召回 | `python -B -m unittest discover -s query_service/tests -p "test_*.py"` | 25 | PASS |
| 核心引擎 + 多实例 + E2E 垂直切片 | `python -B -m unittest discover -s tests -p "test_*.py"` | 40 | PASS |
| 基准评测器与金标自检 | `python -B -m unittest discover -s benchmark/tests -p "test_*.py"` | 24 | PASS |
| 单页调试台客户端测试 | `node --test ui/debug/client.test.mjs` | 10 | PASS |
| **合计** | **7 个测试套件** | **146** | **146/146 PASS** |
