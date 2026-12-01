# M1-U 找物问答调试页

本地单页找物问答调试界面，严格对齐 `spec/a0-contract.md`（A0 v0.2：`answer_status` / `claims` / `unknowns`），支持「同源/本地真实 HTTP 查询优先 + 离线模拟桩随时切换」。

## 本地启动方式

### 方式一：一键联调真实后端（推荐）

在仓库根目录启动内置本地查询服务（同源托管 `ui/debug/` 并预置 M1 单机位与黄金样例数据）：

```bash
python -B -m query_service --seed-demo --port 8765
```

在浏览器打开：

```text
http://127.0.0.1:8765/
```

页面启动时会自动探测 `GET /api/health`：检测到 `ok: true` 后自动切换为 `HttpQueryClient`（指向同源 `/api/query`），右上角徽标与「客户端配置」面板同步更新，并立即使用真实后端发起首屏查询。

### 方式二：纯静态离线模拟桩

无需启动后端或安装前端依赖，在仓库根目录执行：

```bash
python -m http.server 8765 --directory ui/debug
```

打开 `http://127.0.0.1:8765/` 后，`/api/health` 不可达时页面将平滑回退到 `StubQueryClient`（离线 A0 v0.2 模拟桩），不会弹出报错横幅。

### URL 模式覆盖参数

- 强制离线模拟桩：`http://127.0.0.1:8765/?mode=stub`
- 指定真实后端地址：`http://127.0.0.1:8765/?mode=http&endpoint=http://127.0.0.1:8765/api/query`

## 目录结构

- `ui/debug/index.html` — 调试页主结构（问句输入、快速场景、状态展示、服务不可用提示、证据列表、`unknowns`、原始 JSON、调试历史）
- `ui/debug/styles.css` — 页面样式与 5 种 `answer_status` 状态语义色
- `ui/debug/client.js` — 可替换查询客户端抽象（`StubQueryClient`、`HttpQueryClient`、`probeHealth`、`createQueryClientRegistry`、`normalizeA0Response`）
- `ui/debug/app.js` — 页面渲染、自动探测连接与交互逻辑
- `ui/debug/client.test.mjs` — Node 内置测试运行器单测（零外部依赖）
- `ui/debug/screenshots/` — 本地渲染演示截图

## 契约与展示规则

1. **五态展示**：完整支持 `supported` / `partial` / `unknown` / `clarify` / `unavailable`。
2. **证据字段**：逐条展示位置（`location_id`）、观察时间（`occurred_at`，空值明确标记 `occurred_at: null`）、证据 ID（`source_event_ids`）及事件类型（`event_type`）。
3. **显式元数据不臆造**：`source_type` 与 `evidence_ref` 仅在响应中显式提供且为非空字符串时展示；未提供或为 `null` 时绝不推断、不伪造。
4. **服务不可用**：支持响应级 `answer_status: "unavailable"` 与传输级 503/断连异常；页面内置「模拟服务不可用 (503)」开关，在 `HttpQueryClient` 与 `StubQueryClient` 模式下均可一键演示 503 故障横幅。
5. **快捷预设双模式兼容**：包含 M1 单机位视觉场景（`V1-Q1`、`V1-Q3`）及原有全部黄金样例预设；点击预设会填入对应 `question`、`household_id`、`user_id`、`knowledge_as_of`，真实 HTTP 模式不传 `scenarioId`，完全交由后端引擎实时查询。

## 替换真实查询客户端

### 方式一：页面右上角「客户端配置」
随时在 `HttpQueryClient`（支持 `/api/query` 相对路径或完整 URL）与 `StubQueryClient` 之间切换。

### 方式二：代码中替换或通过全局钩子注入
任何实现 `async query(request, options)` 并返回 A0 v0.2 结果对象的客户端均可替换：

```js
window.__M1U_DEBUG__.setClient({
  name: "RealMemoryClient",
  mode: "http",
  async query(request) {
    const res = await fetch("/api/query", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    });
    return res.json();
  },
});
```

## 自动化测试

使用 Node 内置测试运行器（无需 `npm install`）：

```bash
node --check ui/debug/client.js
node --check ui/debug/app.js
node --test ui/debug/client.test.mjs
```
