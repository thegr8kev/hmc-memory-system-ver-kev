/**
 * Pluggable query client layer for the M1-U Find-Object Debug Page.
 *
 * Contract: A0 v0.2 (spec/a0-contract.md)
 * Response shape:
 * {
 *   answer_status: "supported" | "partial" | "unknown" | "clarify" | "unavailable",
 *   claims: Array<{
 *     source_event_ids: string[],
 *     object_id?: string,
 *     location_id?: string | null,
 *     event_type?: string,
 *     occurred_at?: string | null,
 *     source_type?: "visual" | "user_report" | "system", // optional; never inferred
 *     evidence_ref?: string, // optional; never fabricated
 *     profile_item_id?: string
 *   }>,
 *   unknowns: string[],
 *   memory_revision?: number | string
 * }
 */

export const ANSWER_STATUSES = Object.freeze([
  "supported",
  "partial",
  "unknown",
  "clarify",
  "unavailable",
]);

export class ServiceUnavailableError extends Error {
  constructor(message, { code = "SERVICE_UNAVAILABLE", status = 503, cause = null } = {}) {
    super(message);
    this.name = "ServiceUnavailableError";
    this.code = code;
    this.status = status;
    this.cause = cause;
  }
}

function deepClone(value) {
  return JSON.parse(JSON.stringify(value));
}

/**
 * Checks whether a claim explicitly carries a non-empty `source_type`.
 * Per M1-U requirements, source_type must NEVER be inferred from event_type or occurred_at.
 */
export function hasExplicitSourceType(claim) {
  return Boolean(claim && typeof claim.source_type === "string" && claim.source_type.trim().length > 0);
}

/**
 * Checks whether a claim explicitly carries a non-empty `evidence_ref`.
 * Per M1-U2 requirements, evidence_ref must NEVER be fabricated when omitted or null.
 */
export function hasExplicitEvidenceRef(claim) {
  return Boolean(claim && typeof claim.evidence_ref === "string" && claim.evidence_ref.trim().length > 0);
}

/**
 * Normalizes and validates an A0 v0.2 response object without inventing omitted fields.
 */
export function normalizeA0Response(raw) {
  if (!raw || typeof raw !== "object") {
    throw new Error("无效响应：期望 A0 v0.2 JSON 对象");
  }
  const status = raw.answer_status;
  if (!ANSWER_STATUSES.includes(status)) {
    throw new Error(`无效 answer_status：${String(status)}`);
  }
  const claims = Array.isArray(raw.claims) ? raw.claims.map((item) => {
    const claim = {
      source_event_ids: Array.isArray(item?.source_event_ids)
        ? item.source_event_ids.map(String)
        : [],
    };
    if ("object_id" in item) claim.object_id = item.object_id;
    if ("location_id" in item) claim.location_id = item.location_id;
    if ("event_type" in item) claim.event_type = item.event_type;
    if ("occurred_at" in item) claim.occurred_at = item.occurred_at;
    if ("profile_item_id" in item) claim.profile_item_id = item.profile_item_id;
    // Preserve source_type ONLY if explicitly provided by the response.
    if (hasExplicitSourceType(item)) {
      claim.source_type = item.source_type.trim();
    }
    // Preserve evidence_ref ONLY if explicitly provided by the response.
    if (hasExplicitEvidenceRef(item)) {
      claim.evidence_ref = item.evidence_ref.trim();
    }
    return claim;
  }) : [];

  const unknowns = Array.isArray(raw.unknowns)
    ? raw.unknowns.map((entry) => String(entry))
    : [];

  const normalized = {
    answer_status: status,
    claims,
    unknowns,
  };
  if (raw.memory_revision !== undefined) {
    normalized.memory_revision = raw.memory_revision;
  }
  return normalized;
}

/**
 * Built-in A0 v0.2 stub scenarios aligned with spec/a0-contract.md and spec/golden/answers.json.
 * Note: Standard A0 v0.2 claims intentionally omit `source_type`; only `partial_explicit_source`
 * explicitly includes `source_type` to verify conditional rendering.
 */
export const STUB_SCENARIOS = Object.freeze([
  {
    id: "m1_vision_occluded",
    title: "M1 单机位 · 桌面遮挡后位置未知",
    badgeStatus: "partial",
    goldenRef: "V1-Q1",
    sampleQuestion: "我的钥匙现在在哪？",
    scope: { household_id: "H-V1", user_id: "U-V1" },
    knowledge_as_of: "2026-11-28T08:30:00+08:00",
    response: {
      answer_status: "partial",
      claims: [
        {
          source_event_ids: ["V1-OBS1"],
          object_id: "key",
          location_id: "desk",
          event_type: "first_seen",
          occurred_at: "2026-11-28T08:10:00+08:00",
          source_type: "visual",
          evidence_ref: "cam1/001.jpg",
        },
        {
          source_event_ids: ["V1-OBS2"],
          object_id: "key",
          location_id: "desk",
          event_type: "occluded",
          occurred_at: "2026-11-28T08:20:00+08:00",
          source_type: "visual",
          evidence_ref: "cam1/002.jpg",
        },
      ],
      unknowns: ["08:20 被遮挡后当前位置未知", "当前位置未知"],
      memory_revision: 2,
    },
  },
  {
    id: "m1_vision_late_and_verbal",
    title: "M1 单机位 · 口述无时间 + 晚到观察",
    badgeStatus: "partial",
    goldenRef: "V1-Q3",
    sampleQuestion: "帮我找一下钥匙放哪儿了",
    scope: { household_id: "H-V1", user_id: "U-V1" },
    knowledge_as_of: "2026-11-28T09:05:00+08:00",
    response: {
      answer_status: "partial",
      claims: [
        {
          source_event_ids: ["V1-OBS1"],
          object_id: "key",
          location_id: "desk",
          event_type: "first_seen",
          occurred_at: "2026-11-28T08:10:00+08:00",
          source_type: "visual",
          evidence_ref: "cam1/001.jpg",
        },
        {
          source_event_ids: ["V1-OBS2"],
          object_id: "key",
          location_id: "desk",
          event_type: "occluded",
          occurred_at: "2026-11-28T08:20:00+08:00",
          source_type: "visual",
          evidence_ref: "cam1/002.jpg",
        },
        {
          source_event_ids: ["V1-OBS3"],
          object_id: "key",
          location_id: "drawer",
          event_type: "placed",
          occurred_at: null,
          source_type: "user_report",
        },
        {
          source_event_ids: ["V1-OBS4"],
          object_id: "key",
          location_id: "counter",
          event_type: "first_seen",
          occurred_at: "2026-11-28T08:05:00+08:00",
          source_type: "visual",
          evidence_ref: "cam2/001.jpg",
        },
      ],
      unknowns: [
        "08:20 被遮挡后当前位置未知",
        "未见放入 drawer 的视觉确认",
        "口述与视觉未对齐",
        "当前位置未知",
      ],
      memory_revision: 4,
    },
  },
  {
    id: "partial_conflict",
    title: "部分线索 · 遮挡与口述未对齐",
    badgeStatus: "partial",
    goldenRef: "T1-Q2",
    sampleQuestion: "我的钥匙放哪儿了？",
    scope: { household_id: "H1", user_id: "U1" },
    knowledge_as_of: "2026-11-28T09:05:00+08:00",
    response: {
      answer_status: "partial",
      claims: [
        {
          source_event_ids: ["E1"],
          object_id: "key",
          location_id: "desk",
          event_type: "first_seen",
          occurred_at: "2026-11-28T08:10:00+08:00",
        },
        {
          source_event_ids: ["E2"],
          object_id: "key",
          location_id: "desk",
          event_type: "occluded",
          occurred_at: "2026-11-28T08:20:00+08:00",
        },
        {
          source_event_ids: ["E3"],
          object_id: "key",
          location_id: "drawer",
          event_type: "placed",
          occurred_at: null,
        },
        {
          source_event_ids: ["E4"],
          object_id: "key",
          location_id: "counter",
          event_type: "first_seen",
          occurred_at: "2026-11-28T08:05:00+08:00",
        },
      ],
      unknowns: ["未见放入 drawer 的视觉确认", "口述与视觉未对齐"],
      memory_revision: 12,
    },
  },
  {
    id: "supported_kitchen",
    title: "充分支持 · 厨房发现钥匙",
    badgeStatus: "supported",
    goldenRef: "T5-Q1",
    sampleQuestion: "厨房里的钥匙在哪里？",
    scope: { household_id: "H6", user_id: "U6" },
    knowledge_as_of: "2026-11-28T09:05:00+08:00",
    response: {
      answer_status: "supported",
      claims: [
        {
          source_event_ids: ["E10"],
          object_id: "key",
          location_id: "kitchen",
          event_type: "first_seen",
          occurred_at: "2026-11-28T09:00:00+08:00",
        },
      ],
      unknowns: [],
      memory_revision: 14,
    },
  },
  {
    id: "unknown_unseen",
    title: "未知 · 从未见过该物品",
    badgeStatus: "unknown",
    goldenRef: "T3-Q2",
    sampleQuestion: "我的眼镜在哪？",
    scope: { household_id: "H3", user_id: "U3" },
    knowledge_as_of: "2026-11-28T08:25:00+08:00",
    response: {
      answer_status: "unknown",
      claims: [],
      unknowns: ["无 glasses 的任何观察记录（未见）"],
      memory_revision: 7,
    },
  },
  {
    id: "clarify_ambiguous",
    title: "需澄清 · 未指明具体物品",
    badgeStatus: "clarify",
    goldenRef: "clarify",
    sampleQuestion: "它放哪儿了？",
    scope: { household_id: "H1", user_id: "U1" },
    knowledge_as_of: "2026-11-28T09:05:00+08:00",
    response: {
      answer_status: "clarify",
      claims: [],
      unknowns: ["请明确要查找的物品实例（例如：钥匙、眼镜、药盒）"],
      memory_revision: 12,
    },
  },
  {
    id: "unavailable_device",
    title: "不可用 · 视觉设备离线",
    badgeStatus: "unavailable",
    goldenRef: "T3-Q3",
    sampleQuestion: "现在能看到钥匙吗？（摄像头离线）",
    scope: { household_id: "H3", user_id: "U3" },
    knowledge_as_of: "2026-11-28T09:31:00+08:00",
    response: {
      answer_status: "unavailable",
      claims: [],
      unknowns: ["视觉设备自 09:30 起不可用，无法确认 key 当前位置"],
      memory_revision: 9,
    },
  },
  {
    id: "partial_retracted",
    title: "部分线索 · 口述撤回后回退",
    badgeStatus: "partial",
    goldenRef: "T2-Q1",
    sampleQuestion: "撤回抽屉口述后，钥匙在哪？",
    scope: { household_id: "H1", user_id: "U1" },
    knowledge_as_of: "2026-11-28T09:11:00+08:00",
    response: {
      answer_status: "partial",
      claims: [
        {
          source_event_ids: ["E1"],
          object_id: "key",
          location_id: "desk",
          event_type: "first_seen",
          occurred_at: "2026-11-28T08:10:00+08:00",
        },
        {
          source_event_ids: ["E2"],
          object_id: "key",
          location_id: "desk",
          event_type: "occluded",
          occurred_at: "2026-11-28T08:20:00+08:00",
        },
        {
          source_event_ids: ["E4"],
          object_id: "key",
          location_id: "counter",
          event_type: "first_seen",
          occurred_at: "2026-11-28T08:05:00+08:00",
        },
      ],
      unknowns: ["抽屉口述（E3）已被用户撤回，不再作为位置线索", "当前位置未知"],
      memory_revision: 13,
    },
  },
  {
    id: "partial_explicit_source",
    title: "显式来源 · 响应附带 source_type",
    badgeStatus: "partial",
    goldenRef: "T1-Q1*",
    sampleQuestion: "带来源类型查看钥匙线索",
    scope: { household_id: "H1", user_id: "U1" },
    knowledge_as_of: "2026-11-28T09:01:00+08:00",
    response: {
      answer_status: "partial",
      claims: [
        {
          source_event_ids: ["E1"],
          object_id: "key",
          location_id: "desk",
          event_type: "first_seen",
          occurred_at: "2026-11-28T08:10:00+08:00",
          source_type: "visual",
        },
        {
          source_event_ids: ["E2"],
          object_id: "key",
          location_id: "desk",
          event_type: "occluded",
          occurred_at: "2026-11-28T08:20:00+08:00",
          source_type: "visual",
        },
        {
          source_event_ids: ["E3"],
          object_id: "key",
          location_id: "drawer",
          event_type: "placed",
          occurred_at: null,
          source_type: "user_report",
        },
      ],
      unknowns: ["未见放入 drawer 的视觉确认", "当前位置未知"],
      memory_revision: 11,
    },
  },
  {
    id: "unknown_forgotten",
    title: "未知 · 删除后不可恢复",
    badgeStatus: "unknown",
    goldenRef: "T5-Q3",
    sampleQuestion: "已删除的钥匙还有记录吗？",
    scope: { household_id: "H5", user_id: "U5" },
    knowledge_as_of: "2026-11-28T09:12:00+08:00",
    response: {
      answer_status: "unknown",
      claims: [],
      unknowns: ["key 的记录已被用户删除，无可用记录"],
      memory_revision: 15,
    },
  },
]);

const SCENARIO_BY_ID = new Map(STUB_SCENARIOS.map((item) => [item.id, item]));

const OBJECT_PATTERNS = [
  { regex: /(眼镜|老花镜|glasses)/i, id: "glasses" },
  { regex: /(钥匙|key)/i, id: "key" },
  { regex: /(药盒|降压药|药|medicine)/i, id: "medicine_box" },
  { regex: /(遥控器|remote)/i, id: "remote" },
  { regex: /(钱包|wallet)/i, id: "wallet" },
  { regex: /(手机|phone)/i, id: "phone" },
  { regex: /(水杯|杯子|cup)/i, id: "cup" },
];

function extractObjectId(question) {
  for (const entry of OBJECT_PATTERNS) {
    if (entry.regex.test(question)) {
      return entry.id;
    }
  }
  return null;
}

function matchStubScenario(question, explicitScenarioId) {
  if (explicitScenarioId && SCENARIO_BY_ID.has(explicitScenarioId)) {
    return {
      scenario: SCENARIO_BY_ID.get(explicitScenarioId),
      response: deepClone(SCENARIO_BY_ID.get(explicitScenarioId).response),
    };
  }

  const text = (question || "").trim();
  if (!text) {
    return {
      scenario: SCENARIO_BY_ID.get("clarify_ambiguous"),
      response: {
        answer_status: "clarify",
        claims: [],
        unknowns: ["请输入要查找的物品或问句"],
        memory_revision: 12,
      },
    };
  }

  if (/(离线|不可用|故障|断网|摄像头坏|unavailable|服务异常)/i.test(text)) {
    return {
      scenario: SCENARIO_BY_ID.get("unavailable_device"),
      response: deepClone(SCENARIO_BY_ID.get("unavailable_device").response),
    };
  }

  if (/(来源|source_type)/i.test(text)) {
    return {
      scenario: SCENARIO_BY_ID.get("partial_explicit_source"),
      response: deepClone(SCENARIO_BY_ID.get("partial_explicit_source").response),
    };
  }

  if (/(删除|忘掉|遗忘|forget)/i.test(text)) {
    return {
      scenario: SCENARIO_BY_ID.get("unknown_forgotten"),
      response: deepClone(SCENARIO_BY_ID.get("unknown_forgotten").response),
    };
  }

  if (/(撤回|t2)/i.test(text)) {
    return {
      scenario: SCENARIO_BY_ID.get("partial_retracted"),
      response: deepClone(SCENARIO_BY_ID.get("partial_retracted").response),
    };
  }

  if (/(厨房|kitchen|supported|确认位置)/i.test(text)) {
    return {
      scenario: SCENARIO_BY_ID.get("supported_kitchen"),
      response: deepClone(SCENARIO_BY_ID.get("supported_kitchen").response),
    };
  }

  const objectId = extractObjectId(text);

  if (!objectId && (/(它|那个|这个|东西|物件|帮我找|在哪里|放哪|clarify)/i.test(text) || text.length <= 6)) {
    return {
      scenario: SCENARIO_BY_ID.get("clarify_ambiguous"),
      response: deepClone(SCENARIO_BY_ID.get("clarify_ambiguous").response),
    };
  }

  if (objectId === "key") {
    return {
      scenario: SCENARIO_BY_ID.get("partial_conflict"),
      response: deepClone(SCENARIO_BY_ID.get("partial_conflict").response),
    };
  }

  if (objectId) {
    return {
      scenario: SCENARIO_BY_ID.get("unknown_unseen"),
      response: {
        answer_status: "unknown",
        claims: [],
        unknowns: [`无 ${objectId} 的任何观察记录（未见）`],
        memory_revision: 7,
      },
    };
  }

  return {
    scenario: null,
    response: {
      answer_status: "unknown",
      claims: [],
      unknowns: [`未检索到与「${text}」相关的观察记录（未见）`],
      memory_revision: 12,
    },
  };
}

/**
 * Default A0 v0.2 stub client.
 * Implements the standard QueryClient interface: { name, mode, query(request, options) }.
 */
export class StubQueryClient {
  constructor({ latencyMs = 60, scenarios = STUB_SCENARIOS } = {}) {
    this.name = "StubQueryClient";
    this.mode = "stub";
    this.latencyMs = latencyMs;
    this.scenarios = scenarios;
  }

  async query(request = {}, options = {}) {
    if (this.latencyMs > 0) {
      await new Promise((resolve) => setTimeout(resolve, this.latencyMs));
    }

    if (options.simulateServiceUnavailable || request.simulateServiceUnavailable) {
      throw new ServiceUnavailableError(
        "查询服务当前不可用（模拟 503 Service Unavailable），未能连接到记忆查询后端。",
        { code: "SERVICE_UNAVAILABLE", status: 503 }
      );
    }

    const { response } = matchStubScenario(request.question, request.scenarioId);
    return normalizeA0Response(response);
  }
}

/**
 * Probes the local query backend health endpoint without throwing uncaught errors.
 * Returns the parsed JSON health object on HTTP 2xx, or `null` on timeout / 404 / disconnect.
 */
export async function probeHealth(
  healthUrl = "/api/health",
  { fetchImpl = globalThis.fetch?.bind(globalThis), timeoutMs = 800 } = {}
) {
  if (typeof fetchImpl !== "function") {
    return null;
  }

  const controller = typeof AbortController === "function" ? new AbortController() : null;
  let timerId = null;

  try {
    if (controller && timeoutMs > 0) {
      timerId = setTimeout(() => controller.abort(), timeoutMs);
    }
    const response = await fetchImpl(healthUrl, {
      method: "GET",
      headers: { Accept: "application/json" },
      signal: controller?.signal,
    });
    if (!response || !response.ok) {
      return null;
    }
    const data = await response.json();
    return data && typeof data === "object" ? data : null;
  } catch {
    return null;
  } finally {
    if (timerId !== null) {
      clearTimeout(timerId);
    }
  }
}

/**
 * Ready-to-swap HTTP query client for connecting a real A0 v0.2 backend.
 * Swap in via `clientRegistry.setClient(new HttpQueryClient({ endpoint: "/api/query" }))`.
 */
export class HttpQueryClient {
  constructor({ endpoint, headers = {}, fetchImpl = globalThis.fetch?.bind(globalThis) } = {}) {
    if (!endpoint || typeof endpoint !== "string") {
      throw new Error("HttpQueryClient requires a non-empty endpoint URL");
    }
    this.name = "HttpQueryClient";
    this.mode = "http";
    this.endpoint = endpoint;
    this.headers = headers;
    this.fetchImpl = fetchImpl;
  }

  async query(request = {}, options = {}) {
    if (options.simulateServiceUnavailable || request.simulateServiceUnavailable) {
      throw new ServiceUnavailableError(
        "查询服务当前不可用（模拟 503 Service Unavailable），未能连接到记忆查询后端。",
        { code: "SERVICE_UNAVAILABLE", status: 503 }
      );
    }

    if (typeof this.fetchImpl !== "function") {
      throw new ServiceUnavailableError("当前运行环境不支持 fetch，无法访问查询服务。", {
        code: "FETCH_UNAVAILABLE",
        status: 503,
      });
    }

    const payload = {
      intent: request.intent || "locate",
      question: request.question || "",
    };
    if (request.scope !== undefined) payload.scope = request.scope;
    if (request.knowledge_as_of !== undefined) payload.knowledge_as_of = request.knowledge_as_of;
    if (request.object_id !== undefined) payload.object_id = request.object_id;

    let response;
    try {
      response = await this.fetchImpl(this.endpoint, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...this.headers,
        },
        body: JSON.stringify(payload),
        signal: options.signal,
      });
    } catch (err) {
      throw new ServiceUnavailableError(
        `无法连接到查询服务（${this.endpoint}）：${err?.message || "网络错误"}`,
        { code: "NETWORK_UNAVAILABLE", status: 503, cause: err }
      );
    }

    if (response.status === 503 || response.status === 502 || response.status === 504) {
      throw new ServiceUnavailableError(
        `查询服务不可用（HTTP ${response.status}）`,
        { code: `HTTP_${response.status}`, status: response.status }
      );
    }

    if (!response.ok) {
      let detail = "";
      try {
        const errBody = await response.json();
        const msg = errBody?.error?.message ?? errBody?.message;
        if (typeof msg === "string" && msg.trim()) {
          detail = msg.trim();
        }
      } catch {
        // Ignore non-JSON error payloads
      }
      throw new Error(
        detail
          ? `查询请求失败（HTTP ${response.status}）：${detail}`
          : `查询请求失败（HTTP ${response.status}）`
      );
    }

    const raw = await response.json();
    return normalizeA0Response(raw);
  }
}

/**
 * Lightweight registry so the debug page reads from a single replaceable QueryClient instance.
 */
export function createQueryClientRegistry(initialClient = new StubQueryClient()) {
  let activeClient = initialClient;
  const listeners = new Set();

  return {
    getClient() {
      return activeClient;
    },
    setClient(nextClient) {
      if (!nextClient || typeof nextClient.query !== "function") {
        throw new Error("QueryClient must expose an async query(request, options) method");
      }
      activeClient = nextClient;
      listeners.forEach((fn) => fn(activeClient));
      return activeClient;
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}
