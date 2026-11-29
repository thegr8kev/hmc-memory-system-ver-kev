# M1-U 找物问答调试页（模拟桩版）

本地单页找物问答调试界面，严格对齐 `spec/a0-contract.md`（A0 v0.2：`answer_status` / `claims` / `unknowns`），通过可替换的 `QueryClient` 取数。

## 本地启动方式

无需安装前端依赖，在仓库根目录执行：

```bash
python -m http.server 8765 --directory ui/debug
```

随后在浏览器打开：

```text
http://127.0.0.1:8765/
```

## 目录结构

- `ui/debug/index.html` — 调试页主结构（问句输入、快速场景、状态展示、服务不可用提示、证据列表、`unknowns`、原始 JSON、调试历史）
- `ui/debug/styles.css` — 页面样式与 5 种 `answer_status` 状态语义色
- `ui/debug/client.js` — 可替换查询客户端抽象（`StubQueryClient`、`HttpQueryClient`、`createQueryClientRegistry`、`normalizeA0Response`）
- `ui/debug/app.js` — 页面渲染与交互逻辑
- `ui/debug/screenshots/` — 本地渲染演示截图

## 契约与展示规则

1. **五态展示**：完整支持 `supported` / `partial` / `unknown` / `clarify` / `unavailable`。
2. **证据字段**：逐条展示位置（`location_id`）、观察时间（`occurred_at`，空值明确标记 `occurred_at: null`）、证据 ID（`source_event_ids`）及事件类型（`event_type`）。
3. **来源类型显式展示**：`source_type` 仅在响应中显式提供且为非空字符串时展示；未提供时不推断、不展示。
4. **服务不可用**：支持响应级 `answer_status: "unavailable"` 与传输级 503/断连异常（页面内置「模拟服务不可用 (503)」开关便于调试）。

## 替换真实查询客户端

### 方式一：页面右上角「客户端配置」
切换为 `HttpQueryClient` 并填入真实 `POST` 接口地址。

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
