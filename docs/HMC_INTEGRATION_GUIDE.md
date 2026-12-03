# Home Memory Companion 对接集成指南

本文档面向 [Manuscript-chen/home-memory-companion](https://github.com/Manuscript-chen/home-memory-companion) 团队成员，说明如何将 `hmc-memory-system-ver-kev` 作为零依赖记忆后端，无冲突接入现有视觉状态机、语音回读确认与前端调试流程。

---

## 1. 对接背景与零冲突包结构说明

`home-memory-companion` 通过 `common/nodepath.py` 挂载各功能节点目录。为确保引入本仓时不产生任何模块名冲突或依赖污染，本仓所有代码严格封装在独立的顶层命名空间包内：

- `memory_engine`：确定性时间与来源感知 SQLite 事实记忆引擎
- `adapters.hmc_bridge`：面向 HMC 状态机与语音确认的即插即用桥接层
- `adapters.mem0_bridge`：个人偏好与短期状态存储层（与事实引擎红线隔离）
- `query_service`：中文口语解析（三级语义召回 + 动态别名）与本地 HTTP 服务
- `benchmark`：40 题生活事件记忆基准评测工具

以上包名与 `home-memory-companion` 现有节点目录无重名，且**零第三方强制 pip 依赖**（仅需 `Python 3.11+` 标准库）。支持三种集成方式：

1. **Git Submodule**：在主仓添加子模块后将子模块目录加入 `sys.path` 或 `PYTHONPATH`；
2. **目录直拷**：直接复制 `memory_engine/`、`adapters/hmc_bridge/`、`query_service/`（按需含 `adapters/mem0_bridge/`）到主仓子目录；
3. **独立本地微服务**：通过 `python -B -m query_service --db hmc.sqlite --no-seed` 以 HTTP JSON 方式对接（`/api/query`、`/api/aliases`、`/api/health`）。

> **线程模型提醒**：`MemoryEngine` 内部持有单个 `sqlite3.Connection`，请在同一线程内操作同一实例（或在多线程架构下通过队列串行化写入、由 `QueryHTTPServer` 独立服务线程读取同一 SQLite 文件）。

---

## 2. 9 字段数据契约完整映射表

下表列出 `home-memory-companion` 常见字段/约束、`adapters.hmc_bridge` 的校验与转换逻辑，以及落入 `memory_engine` 的规范字段：

| # | `home-memory-companion` 字段 / 约定 | `adapters.hmc_bridge` 转换与安全门控 | `memory_engine` 内部契约（A0 v0.2.1） |
| :-: | --- | --- | --- |
| 1 | `cls`（如 `keys`、`glasses_case`、`medicine_box`、`house_key`） | `AliasRegistry` 优先解析动态别名，再由 `to_canonical_object_id` 映射标准 ID（`keys`/`house_key` → `key`，`glasses_case` → `glasses`，`remote_control` → `remote`，`mug` → `cup`；未知自定义物品名原样透传） | `object_id`（非空字符串，仅 `device_unavailable` 可为空） |
| 2 | `slot_id`（如 `entry.cabinet.top`、`living.coffee.top`、`living.sofa.left`、`dining.table.top`） | `SlotValidator(allowed_slots)` 白名单校验，阻止上游模型编造不存在的家庭槽位；`first_seen`/`placed`/`reported` 必填，`removed`/`occluded`/`unseparated`/`device_unavailable` 可空 | `location_id`（字符串或 `None`） |
| 3 | `ts` / `recorded_at`（`Asia/Shanghai` 本地墙钟字符串，如 `2026-12-03T08:10:00` 或 `2026-12-03T09:00`） | `normalize_hmc_timestamp` 自动补全秒数并附加 `+08:00` 时区偏移；已带时区（`+08:00` / `Z`）原样保留；`None` 保持 `None`，**绝不伪造发生时间** | `occurred_at`（可空 UTC 归一化 ISO-8601）、`recorded_at`（必填 UTC 归一化 ISO-8601） |
| 4 | `action`（`first_seen` / `placed` / `removed` / `occluded` / `unseparated` / `device_unavailable`） | `removed` 强制门控：必须提供白名单 `removal_basis`（`departure_track` / `hand_interaction` / `action_verified` / `confirmed_transfer`）且必须携带合法 `evidence_path`，拒绝 `missed_detection`；`unseparated` 原生透传给引擎；`device_unavailable` 自动映射 `source_type="system"` | `event_type` + `source_type`（`visual` / `user_report` / `system`）；`unseparated` 置 `visibility="unseparated"` 并返回 `partial` |
| 5 | `instance_id`（同名多实例编号，正整数 `>= 1`） | 传入显式正整数 `instance_id` 时写入事件与侧车元数据；省略时保持向后兼容（引擎归入逻辑实例 `1`）；支持 `bridge.query(..., instance_id=k)` 与 `bridge.forget(..., instance_id=k)` | 按 `(object_id, instance_id)` 独立投影与查询；未指定 `instance_id` 时按升序返回全部实例候选 |
| 6 | `evidence_path`（相对路径，如 `evidence/2026-12-03/entry_01.jpg`） | `validate_evidence_path` 严格拦截绝对路径（`C:\...`、`/etc/...`）、UNC 路径（`\\server\...`）、`..` 路径穿越及越出 `repo_root` / `allowed_evidence_roots` 的路径；开启 `check_evidence_exists=True` 时核验磁盘存在性 | `evidence_ref`（POSIX 规范化相对路径或 `None`）；播报渲染若发现磁盘缺图自动隐藏“看照片”提示 |
| 7 | `bbox` / `score` / `track_id` / `removal_basis` | 保存在 `bridge.evidence_metadata[event_id]` 侧车字典中，不污染 A0 核心事件载荷（保证严格契约校验与幂等指纹稳定） | 不写入核心 `records.payload`，保持 A0 v0.2 评分逐字节兼容 |
| 8 | `speech_confirms`（`agreed`、`raw_utterance`、`is_medication_intake`、`self_report`） | `ingest_confirmed_speech` 强制要求 `agreed is True`（否则拒写并记录到 `rejected_speech_log`）；服药相关事件额外要求 `self_report is True`；仅允许 `event_type` 为 `reported` 或 `placed` | `source_type="user_report"`；未获视觉佐证的口述保守返回 `partial`，绝不越权升级为 `supported` |
| 9 | `clear_epoch` / `expected_epoch`（清库防异步旧批次回流，`G-08`） | `bridge.get_clear_epoch()` 查询当前代次；`bridge.clear_scope()` 清空该户记录/投影/侧车并自增代次；`ingest_visual` / `ingest_confirmed_speech` 支持透传 `expected_epoch` | `scope_epochs` 表维护单调递增 `clear_epoch`；若 `expected_epoch != current_epoch` 抛出 `StaleBatchError` 且写入 0 行 |

---

## 3. 五种分场景接入代码范例

以下所有范例均使用本仓真实类名与函数签名，可直接在仓库根目录运行。

### 场景 A：状态机视觉事件写入（多实例、`bbox`、`unseparated`、有依据 `removed`）

```python
from adapters.hmc_bridge import HmcBridgeAdapter, HmcBridgeError
from memory_engine import MemoryEngine

scope = {"household_id": "H-HMC", "user_id": "U-ELDER"}
allowed_slots = [
    "entry.cabinet.top",
    "living.coffee.top",
    "living.sofa.left",
    "dining.table.top",
]

with MemoryEngine("hmc_memory.sqlite") as engine:
    bridge = HmcBridgeAdapter(engine, scope, allowed_slots=allowed_slots)

    # 1. 同名多实例：主钥匙 (instance_id=1) 与备用钥匙 (instance_id=2) 互不覆盖
    bridge.ingest_visual(
        event_id="E-KEY-1",
        cls="keys",
        action="placed",
        slot_id="entry.cabinet.top",
        ts="2026-12-03T08:10:00",
        instance_id=1,
        evidence_path="evidence/2026-12-03/entry_01.jpg",
        bbox=[100, 60, 185, 130],
        score=0.95,
        track_id="trk-1",
    )
    bridge.ingest_visual(
        event_id="E-KEY-2",
        cls="keys",
        action="placed",
        slot_id="living.coffee.top",
        ts="2026-12-03T08:15:00",
        instance_id=2,
        evidence_path="evidence/2026-12-03/living_02.jpg",
        bbox=[320, 140, 405, 200],
        score=0.91,
        track_id="trk-2",
    )

    # 2. 原生 unseparated 状态（未与载体/同类分离）
    bridge.ingest_visual(
        event_id="E-GLASSES-UNSEP",
        cls="glasses_case",
        action="unseparated",
        slot_id="living.sofa.left",
        ts="2026-12-03T08:25:00",
    )

    # 3. 有依据 removed（仅允许合法 removal_basis + 安全相对 evidence_path）
    bridge.ingest_visual(
        event_id="E-MED-1",
        cls="medicine_box",
        action="first_seen",
        slot_id="living.coffee.top",
        ts="2026-12-03T08:00:00",
    )
    bridge.ingest_visual(
        event_id="E-MED-REM",
        cls="medicine_box",
        action="removed",
        slot_id=None,
        ts="2026-12-03T08:20:00",
        evidence_path="evidence/2026-12-03/med_rem.jpg",
        removal_basis="hand_interaction",
    )
```

### 场景 B：语音确认写入（`speech_confirms` `agreed=True` 门控与服药自述约束）

```python
from adapters.hmc_bridge import HmcBridgeAdapter
from memory_engine import MemoryEngine

scope = {"household_id": "H-HMC", "user_id": "U-ELDER"}
with MemoryEngine(":memory:") as engine:
    bridge = HmcBridgeAdapter(engine, scope, allowed_slots=["dining.table.top"])

    # 未经长辈明确回读确认（agreed=False）-> 拒绝入库
    rejected = bridge.ingest_confirmed_speech(
        event_id="E-SP-NO",
        cls="medicine_box",
        slot_id="dining.table.top",
        agreed=False,
        recorded_at="2026-12-03T08:16:00",
        raw_utterance="我好像放在餐桌上了",
    )
    assert rejected == {"ingested": False, "reason": "not_confirmed"}

    # 服药记录但非本人自述（self_report=False）-> 拒绝入库
    med_rejected = bridge.ingest_confirmed_speech(
        event_id="E-MED-NO",
        cls="medicine_box",
        slot_id="dining.table.top",
        agreed=True,
        recorded_at="2026-12-03T08:17:00",
        is_medication_intake=True,
        self_report=False,
    )
    assert med_rejected["reason"] == "medication_requires_self_report"

    # 明确回读确认（agreed=True）-> 安全写入 user_report
    accepted = bridge.ingest_confirmed_speech(
        event_id="E-SP-YES",
        cls="medicine_box",
        slot_id="dining.table.top",
        agreed=True,
        recorded_at="2026-12-03T08:18:00",
        occurred_at=None,  # 不伪造发生时刻
        raw_utterance="对，放餐桌上了",
    )
    assert accepted["ingested"] is True
```

### 场景 C：中文口语查询 + ASR 容错 + 长辈友好语音播报文本生成

```python
from adapters.hmc_bridge import HmcBridgeAdapter, render_spoken_answer
from memory_engine import MemoryEngine
from query_service import QueryService

scope = {"household_id": "H-HMC", "user_id": "U-ELDER"}
with MemoryEngine(":memory:") as engine:
    bridge = HmcBridgeAdapter(engine, scope, allowed_slots=["entry.cabinet.top"])
    bridge.ingest_visual(
        event_id="E-KEY-1",
        cls="keys",
        action="placed",
        slot_id="entry.cabinet.top",
        ts="2026-12-03T08:10:00",
        evidence_path="evidence/2026-12-03/entry_01.jpg",
    )

    service = QueryService(engine, default_scope=scope)
    # 即使 ASR 将“车钥匙”误识别为“车要匙”，也能通过 Tier-2 容错准确解析
    answer = service.handle_query(
        {
            "scope": scope,
            "question": "我的车要匙放哪了？",
            "knowledge_as_of": "2026-12-03T08:30:00+08:00",
            "include_resolution_meta": True,
        }
    )
    spoken = render_spoken_answer(answer)
    print(answer["resolution"])   # {'matched_object_id': 'key', 'match_mode': 'typo_fuzzy'}
    print(spoken["spoken_text"])  # 钥匙在玄关柜台面，最后一次是在08:10看到的，您可以看留存照片确认一下。
```

### 场景 D：动态注册家庭专属物品别名（Python API 与 HTTP 接口）

**方式 1：Python API**

```python
from memory_engine import MemoryEngine
from query_service import QueryService

scope = {"household_id": "H-HMC", "user_id": "U-ELDER"}
with MemoryEngine(":memory:") as engine:
    service = QueryService(engine, default_scope=scope)
    service.add_alias(scope, "红绳那串备用门钥", "house_key")  # 自动归一化为 canonical "key"
    print(service.list_aliases(scope))
    # 查询时指定 instance_id=2 即可直达备用钥匙实例
    ans = service.handle_query(
        {"scope": scope, "question": "红绳那串备用门钥在哪？", "instance_id": 2}
    )
    service.withdraw_alias(scope, "红绳那串备用门钥")
```

**方式 2：HTTP 接口（`POST /api/aliases` 与 `GET /api/aliases`）**

```bash
# 注册家庭专属别名
curl -X POST http://127.0.0.1:8765/api/aliases \
  -H "Content-Type: application/json" \
  -d '{"action":"add","scope":{"household_id":"H-V1","user_id":"U-V1"},"alias":"红绳那串备用门钥","object_id":"house_key"}'

# 查看当前户生效别名
curl "http://127.0.0.1:8765/api/aliases?household_id=H-V1&user_id=U-V1"

# 使用专属别名 + instance_id 发起查询
curl -X POST http://127.0.0.1:8765/api/query \
  -H "Content-Type: application/json" \
  -d '{"scope":{"household_id":"H-V1","user_id":"U-V1"},"question":"红绳那串备用门钥在哪？","instance_id":1}'
```

### 场景 E：前端/管理端清库与 `expected_epoch` 防旧批次回流（`G-08`）

```python
from adapters.hmc_bridge import HmcBridgeAdapter
from memory_engine import MemoryEngine, StaleBatchError

scope = {"household_id": "H-HMC", "user_id": "U-ELDER"}
with MemoryEngine(":memory:") as engine:
    bridge = HmcBridgeAdapter(engine, scope, allowed_slots=["entry.cabinet.top"])

    # 视觉管线在启动推理批次前抓取当前 clear_epoch
    batch_epoch = bridge.get_clear_epoch()  # 0

    # 用户在前端点击“清空本户记忆”，代次自增为 1
    clear_result = bridge.clear_scope()
    assert clear_result["clear_epoch"] == 1

    # 清库前发出的异步旧批次晚到时携带旧 batch_epoch=0 -> 必然拦截并写入 0 行
    try:
        bridge.ingest_visual(
            event_id="E-STALE-01",
            cls="keys",
            action="placed",
            slot_id="entry.cabinet.top",
            ts="2026-12-03T08:10:00",
            expected_epoch=batch_epoch,
        )
    except StaleBatchError:
        print("已拦截清库前的旧视觉批次，防止脏数据回流")
```

---

## 4. 后续联调演进挂点

### 4.1 接入真实 `mem0` SDK 后端

`adapters/mem0_bridge` 默认使用零依赖的 `LocalRuleMem0Backend` 实现 `B2-Pref`（开箱通过 6/6 场景）。若后续环境安装了官方 `mem0ai` 包，可按如下方式注入真实客户端，同时继续享有本仓的跨户命名空间隔离、临时情绪自动过期与“不污染物品事实”红线守卫：

```python
from adapters.mem0_bridge import Mem0PreferenceAdapter

# 传入真实 mem0.Memory() 客户端（需提供 add / search / get_all / delete_all 方法）
# from mem0 import Memory
# adapter = Mem0PreferenceAdapter(mem0_client=Memory())

# 默认零依赖模式直接实例化即可：
adapter = Mem0PreferenceAdapter()
adapter.add_dialogue_turn(
    {"household_id": "H-HMC", "user_id": "U-ELDER"},
    "以后叫我张叔，中午12点半到2点半我午休别打扰。",
    recorded_at="2026-12-03T08:00:00+08:00",
)
```

### 4.2 接入外部中文向量检索（`VectorRecallPlugin`）

`query_service/semantic_recall.py` 的 Tier-3 默认采用零依赖字符 1/2-gram 余弦相似度。若需要接入 `bge-small-zh-v1.5` + `sqlite-vec` 等外部向量召回，只需实现 `VectorRecallPlugin` 协议（`recall(self, question: str, *, top_k: int = 3) -> Sequence[tuple[str, float]]`）或传入 `external_vector_fn`：

```python
from memory_engine import MemoryEngine
from query_service import QueryService
from query_service.semantic_recall import SemanticRecallResolver

class MyEmbeddingPlugin:
    def recall(self, question: str, *, top_k: int = 3):
        # 返回 [(object_id_or_alias, cosine_score), ...]
        return [("glasses_case", 0.86), ("cup", 0.14)]

resolver = SemanticRecallResolver(
    vector_plugin=MyEmbeddingPlugin(),
    paraphrase_min_score=0.35,
    paraphrase_min_margin=0.12,
)
with MemoryEngine(":memory:") as engine:
    service = QueryService(engine, recall_resolver=resolver)
```

> 即使启用外部向量插件，防乱猜门控（最低置信阈值 `paraphrase_min_score` + 第一/第二名最小分差 `paraphrase_min_margin` + 双目标冲突检测）仍然强制生效，宁可 `clarify` 绝不瞎猜。

### 4.3 多摄像头跨视角扩展建议

当前架构已天然支持多摄像头接入：
- 在 `slot_id` 命名空间中使用房间/家具层级前缀（如 `entry.cabinet.top`、`living.coffee.top`、`bedroom.nightstand.top`），跨摄像头观测自动统一到同一家庭槽位坐标系；
- 借助 `occurred_at`（摄像头校准后的真实发生时间）与 `recorded_at`（边缘端网络到达时间）分离机制，多摄乱序上报不会导致旧帧覆写新状态；
- 若单路摄像头离线，仅需对受影响范围上报 `action="device_unavailable"`，引擎即会保守给出 `unavailable` 而非使用过时快照误导长辈。
