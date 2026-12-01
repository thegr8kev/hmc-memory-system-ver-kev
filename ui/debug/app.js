import {
  HttpQueryClient,
  STUB_SCENARIOS,
  ServiceUnavailableError,
  StubQueryClient,
  createQueryClientRegistry,
  hasExplicitEvidenceRef,
  hasExplicitSourceType,
  probeHealth,
} from "./client.js";

const STATUS_META = {
  supported: {
    label: "已确认（证据充分）",
    emptyClaimsText: "响应状态为 supported，但未返回位置条目。",
  },
  partial: {
    label: "部分线索（存在未确认项）",
    emptyClaimsText: "响应状态为 partial，当前无位置条目。",
  },
  unknown: {
    label: "未知（无可用位置记录）",
    emptyClaimsText: "无观察证据（claims 为空）。",
  },
  clarify: {
    label: "需澄清（请补充查找目标）",
    emptyClaimsText: "需要进一步明确查找物品，暂无位置证据。",
  },
  unavailable: {
    label: "服务不可用（无法获取当前状态）",
    emptyClaimsText: "设备离线或查询服务不可用，暂无位置证据。",
  },
};

const EVENT_TYPE_LABELS = {
  first_seen: "首次看到 (first_seen)",
  placed: "放置 (placed)",
  removed: "移走 (removed)",
  occluded: "被遮挡 (occluded)",
  reported: "口述报告 (reported)",
  corrected: "纠错 (corrected)",
  device_unavailable: "设备不可用 (device_unavailable)",
};

const SOURCE_TYPE_LABELS = {
  visual: "视觉观察 (visual)",
  user_report: "用户口述 (user_report)",
  system: "系统事件 (system)",
};

export function formatObservedTime(occurredAt) {
  if (occurredAt === null || occurredAt === undefined || occurredAt === "") {
    return {
      primary: "未提供观察时间",
      raw: "occurred_at: null",
      isMissing: true,
    };
  }
  const match = String(occurredAt).match(
    /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}(?::\d{2})?)(.*)$/
  );
  if (match) {
    return {
      primary: `${match[1]} ${match[2]}`,
      raw: String(occurredAt),
      isMissing: false,
    };
  }
  return {
    primary: String(occurredAt),
    raw: String(occurredAt),
    isMissing: false,
  };
}

export function initDebugApp() {
  const registry = createQueryClientRegistry(new StubQueryClient());

  const els = {
    activeClientBadge: document.getElementById("activeClientBadge"),
    activeClientText: document.getElementById("activeClientText"),
    toggleClientPanelBtn: document.getElementById("toggleClientPanelBtn"),
    clientConfigPanel: document.getElementById("clientConfigPanel"),
    clientModeSelect: document.getElementById("clientModeSelect"),
    httpEndpointGroup: document.getElementById("httpEndpointGroup"),
    httpEndpointInput: document.getElementById("httpEndpointInput"),
    applyClientBtn: document.getElementById("applyClientBtn"),

    queryForm: document.getElementById("queryForm"),
    questionInput: document.getElementById("questionInput"),
    householdInput: document.getElementById("householdInput"),
    userInput: document.getElementById("userInput"),
    cutoffInput: document.getElementById("cutoffInput"),
    simulateUnavailableToggle: document.getElementById("simulateUnavailableToggle"),
    submitBtn: document.getElementById("submitBtn"),
    presetList: document.getElementById("presetList"),

    unavailableBanner: document.getElementById("unavailableBanner"),
    unavailableTitle: document.getElementById("unavailableTitle"),
    unavailableCode: document.getElementById("unavailableCode"),
    unavailableMessage: document.getElementById("unavailableMessage"),

    statusPill: document.getElementById("statusPill"),
    statusLabel: document.getElementById("statusLabel"),
    echoQuestion: document.getElementById("echoQuestion"),
    claimCountChip: document.getElementById("claimCountChip"),
    unknownCountChip: document.getElementById("unknownCountChip"),
    revisionChip: document.getElementById("revisionChip"),
    latencyChip: document.getElementById("latencyChip"),
    sourcePolicyNote: document.getElementById("sourcePolicyNote"),

    claimsContainer: document.getElementById("claimsContainer"),
    unknownsContainer: document.getElementById("unknownsContainer"),
    rawJsonOutput: document.getElementById("rawJsonOutput"),

    historyList: document.getElementById("historyList"),
    clearHistoryBtn: document.getElementById("clearHistoryBtn"),
  };

  let activeScenarioId = STUB_SCENARIOS[0].id;
  const queryHistory = [];

  function updateClientBadge(client) {
    const isHttp = client.mode === "http";
    els.activeClientBadge.classList.toggle("mode-http", isHttp);
    els.activeClientText.textContent = isHttp
      ? `${client.name} · ${client.endpoint}`
      : `${client.name} · A0 v0.2 模拟桩`;
    els.clientModeSelect.value = isHttp ? "http" : "stub";
    if (isHttp && client.endpoint) {
      els.httpEndpointInput.value = client.endpoint;
    }
    syncClientConfigFields();
  }

  function syncClientConfigFields() {
    const isHttp = els.clientModeSelect.value === "http";
    els.httpEndpointGroup.style.opacity = isHttp ? "1" : "0.5";
    els.httpEndpointInput.disabled = !isHttp;
  }

  function renderPresets() {
    els.presetList.innerHTML = "";
    for (const scenario of STUB_SCENARIOS) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "preset-btn";
      btn.dataset.scenarioId = scenario.id;
      if (scenario.id === activeScenarioId) {
        btn.classList.add("active");
      }

      const tag = document.createElement("span");
      tag.className = "preset-tag";
      tag.dataset.status = scenario.badgeStatus;
      tag.textContent = scenario.badgeStatus;

      const text = document.createElement("span");
      text.textContent = `${scenario.title} (${scenario.goldenRef})`;

      btn.append(tag, text);
      btn.addEventListener("click", () => {
        activeScenarioId = scenario.id;
        els.questionInput.value = scenario.sampleQuestion;
        els.householdInput.value = scenario.scope.household_id;
        els.userInput.value = scenario.scope.user_id;
        els.cutoffInput.value = scenario.knowledge_as_of;
        els.simulateUnavailableToggle.checked = false;
        renderPresets();
        runQuery({ scenarioId: scenario.id });
      });
      els.presetList.append(btn);
    }
  }

  function renderClaims(response) {
    els.claimsContainer.innerHTML = "";
    const claims = response.claims || [];

    const explicitSourceCount = claims.filter(hasExplicitSourceType).length;
    const explicitEvidenceRefCount = claims.filter(hasExplicitEvidenceRef).length;
    if (claims.length === 0) {
      els.sourcePolicyNote.textContent = "仅当响应显式包含 source_type / evidence_ref 时展示";
      const empty = document.createElement("div");
      empty.className = "empty-box";
      empty.textContent =
        STATUS_META[response.answer_status]?.emptyClaimsText || "暂无位置证据。";
      els.claimsContainer.append(empty);
      return;
    }

    const policyParts = [];
    if (explicitSourceCount > 0) {
      policyParts.push(`source_type ${explicitSourceCount}/${claims.length}`);
    }
    if (explicitEvidenceRefCount > 0) {
      policyParts.push(`evidence_ref ${explicitEvidenceRefCount}/${claims.length}`);
    }
    els.sourcePolicyNote.textContent =
      policyParts.length > 0
        ? `当前响应显式提供：${policyParts.join(" · ")}`
        : "当前响应未提供 source_type / evidence_ref，已隐藏可选元数据";

    for (const claim of claims) {
      const card = document.createElement("article");
      card.className = "claim-card";

      const topRow = document.createElement("div");
      topRow.className = "claim-top-row";

      const locGroup = document.createElement("div");
      locGroup.className = "claim-location-group";

      const locBadge = document.createElement("span");
      locBadge.className = "claim-location-badge";
      if (claim.location_id) {
        locBadge.textContent = `位置：${claim.location_id}`;
      } else {
        locBadge.classList.add("is-empty");
        locBadge.textContent = "位置：未提供";
      }
      locGroup.append(locBadge);

      if (claim.object_id) {
        const objChip = document.createElement("span");
        objChip.className = "claim-object-chip";
        objChip.textContent = `object: ${claim.object_id}`;
        locGroup.append(objChip);
      }

      if (claim.event_type) {
        const evtChip = document.createElement("span");
        evtChip.className = "claim-event-chip";
        evtChip.dataset.event = claim.event_type;
        evtChip.textContent = EVENT_TYPE_LABELS[claim.event_type] || claim.event_type;
        locGroup.append(evtChip);
      }

      topRow.append(locGroup);

      // STRICT RULE: Render source_type ONLY when explicitly present in the response.
      if (hasExplicitSourceType(claim)) {
        const srcChip = document.createElement("span");
        srcChip.className = "claim-source-chip";
        srcChip.textContent = `来源：${SOURCE_TYPE_LABELS[claim.source_type] || claim.source_type}`;
        topRow.append(srcChip);
      }

      const fieldsGrid = document.createElement("div");
      fieldsGrid.className = "claim-fields-grid";

      // Field 1: Observed time (occurred_at)
      const timeField = document.createElement("div");
      timeField.className = "claim-field";
      const timeLabel = document.createElement("span");
      timeLabel.className = "claim-field-label";
      timeLabel.textContent = "观察时间 (occurred_at)";
      const formattedTime = formatObservedTime(claim.occurred_at);
      const timeValue = document.createElement("span");
      timeValue.className = "claim-field-value";
      timeValue.textContent = formattedTime.primary;
      const timeSub = document.createElement("span");
      timeSub.className = "claim-field-sub";
      timeSub.textContent = formattedTime.raw;
      timeField.append(timeLabel, timeValue, timeSub);

      // Field 2: Evidence IDs (source_event_ids)
      const evidenceField = document.createElement("div");
      evidenceField.className = "claim-field";
      const evidenceLabel = document.createElement("span");
      evidenceLabel.className = "claim-field-label";
      evidenceLabel.textContent = "证据 ID (source_event_ids)";
      const evidenceList = document.createElement("div");
      evidenceList.className = "evidence-id-list";
      if (claim.source_event_ids && claim.source_event_ids.length > 0) {
        for (const eid of claim.source_event_ids) {
          const chip = document.createElement("span");
          chip.className = "evidence-id-chip";
          chip.textContent = eid;
          evidenceList.append(chip);
        }
      } else {
        const missing = document.createElement("span");
        missing.className = "claim-field-sub";
        missing.textContent = "无证据 ID";
        evidenceList.append(missing);
      }
      evidenceField.append(evidenceLabel, evidenceList);

      fieldsGrid.append(timeField, evidenceField);

      // Optional Field 3: Evidence file reference ONLY when explicitly provided
      if (hasExplicitEvidenceRef(claim)) {
        const refField = document.createElement("div");
        refField.className = "claim-field";
        const refLabel = document.createElement("span");
        refLabel.className = "claim-field-label";
        refLabel.textContent = "证据画面/引用 (evidence_ref)";
        const refVal = document.createElement("span");
        refVal.className = "evidence-ref-chip";
        refVal.textContent = claim.evidence_ref;
        refField.append(refLabel, refVal);
        fieldsGrid.append(refField);
      }

      // Optional Field 4: Source type detail row ONLY when explicitly provided
      if (hasExplicitSourceType(claim)) {
        const srcField = document.createElement("div");
        srcField.className = "claim-field";
        const srcLabel = document.createElement("span");
        srcLabel.className = "claim-field-label";
        srcLabel.textContent = "来源类型 (source_type)";
        const srcVal = document.createElement("span");
        srcVal.className = "claim-field-value";
        srcVal.textContent = SOURCE_TYPE_LABELS[claim.source_type] || claim.source_type;
        srcField.append(srcLabel, srcVal);
        fieldsGrid.append(srcField);
      }

      card.append(topRow, fieldsGrid);
      els.claimsContainer.append(card);
    }
  }

  function renderUnknowns(response) {
    els.unknownsContainer.innerHTML = "";
    const unknowns = response.unknowns || [];
    if (unknowns.length === 0) {
      const empty = document.createElement("div");
      empty.className = "empty-box";
      empty.textContent = "无不确定原因（unknowns 为空）。";
      els.unknownsContainer.append(empty);
      return;
    }

    const list = document.createElement("ul");
    list.className = `unknowns-list is-${response.answer_status}`;
    for (const reason of unknowns) {
      const li = document.createElement("li");
      li.textContent = reason;
      list.append(li);
    }
    els.unknownsContainer.append(list);
  }

  function renderUnavailableBanner({ visible, title, code, message }) {
    els.unavailableBanner.classList.toggle("hidden", !visible);
    if (!visible) return;
    els.unavailableTitle.textContent = title || "服务不可用";
    els.unavailableCode.textContent = code || "unavailable";
    els.unavailableMessage.textContent = message || "当前无法完成查询，请稍后重试。";
  }

  function renderHistory() {
    els.historyList.innerHTML = "";
    if (queryHistory.length === 0) {
      const empty = document.createElement("div");
      empty.className = "empty-box";
      empty.textContent = "暂无查询记录。";
      els.historyList.append(empty);
      return;
    }

    for (const entry of queryHistory) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "history-item";

      const top = document.createElement("div");
      top.className = "history-item-top";

      const pill = document.createElement("span");
      pill.className = "preset-tag";
      pill.dataset.status = entry.response.answer_status;
      pill.textContent = entry.response.answer_status;

      const time = document.createElement("span");
      time.className = "history-time";
      time.textContent = entry.at;

      top.append(pill, time);

      const q = document.createElement("div");
      q.className = "history-question";
      q.textContent = entry.question || "（空问句）";

      btn.append(top, q);
      btn.addEventListener("click", () => {
        els.questionInput.value = entry.question;
        renderResult({
          question: entry.question,
          response: entry.response,
          latencyMs: entry.latencyMs,
          serviceError: entry.serviceError,
        });
      });

      els.historyList.append(btn);
    }
  }

  function renderResult({ question, response, latencyMs, serviceError = null }) {
    const status = response.answer_status;
    const meta = STATUS_META[status] || { label: status };

    els.statusPill.dataset.status = status;
    els.statusPill.textContent = status;
    els.statusLabel.textContent = meta.label;
    els.echoQuestion.textContent = `问句：${question || "（未输入）"}`;

    els.claimCountChip.textContent = `证据 ${(response.claims || []).length} 条`;
    els.unknownCountChip.textContent = `不确定 ${(response.unknowns || []).length} 条`;
    els.revisionChip.textContent =
      response.memory_revision !== undefined ? `rev: ${response.memory_revision}` : "rev: —";
    els.latencyChip.textContent = `${latencyMs} ms`;

    if (serviceError) {
      renderUnavailableBanner({
        visible: true,
        title: "查询服务不可用",
        code: `${serviceError.code || "SERVICE_UNAVAILABLE"} (${serviceError.status || 503})`,
        message: serviceError.message,
      });
    } else if (status === "unavailable") {
      renderUnavailableBanner({
        visible: true,
        title: "设备 / 服务不可用",
        code: "answer_status: unavailable",
        message:
          (response.unknowns && response.unknowns[0]) ||
          "视觉设备或查询服务当前不可用，无法确认物品位置。",
      });
    } else {
      renderUnavailableBanner({ visible: false });
    }

    renderClaims(response);
    renderUnknowns(response);
    els.rawJsonOutput.textContent = JSON.stringify(response, null, 2);
  }

  async function runQuery({ scenarioId = null } = {}) {
    const question = els.questionInput.value.trim();
    const request = {
      intent: "locate",
      question,
      scenarioId,
      scope: {
        household_id: els.householdInput.value.trim() || "H1",
        user_id: els.userInput.value.trim() || "U1",
      },
      knowledge_as_of: els.cutoffInput.value.trim() || undefined,
    };

    const simulateServiceUnavailable = els.simulateUnavailableToggle.checked;
    const started = performance.now();
    els.submitBtn.disabled = true;

    let response;
    let serviceError = null;
    try {
      response = await registry
        .getClient()
        .query(request, { simulateServiceUnavailable });
    } catch (err) {
      if (err instanceof ServiceUnavailableError) {
        serviceError = err;
        response = {
          answer_status: "unavailable",
          claims: [],
          unknowns: [err.message],
        };
      } else {
        serviceError = {
          code: "CLIENT_ERROR",
          status: "ERR",
          message: err?.message || "查询客户端执行异常",
        };
        response = {
          answer_status: "unavailable",
          claims: [],
          unknowns: [serviceError.message],
        };
      }
    } finally {
      els.submitBtn.disabled = false;
    }

    const latencyMs = Math.max(1, Math.round(performance.now() - started));
    renderResult({ question, response, latencyMs, serviceError });

    const now = new Date();
    const at = now.toTimeString().slice(0, 8);
    queryHistory.unshift({ question, response, latencyMs, serviceError, at });
    if (queryHistory.length > 12) {
      queryHistory.pop();
    }
    renderHistory();
  }

  // Wire up events
  registry.subscribe(updateClientBadge);
  updateClientBadge(registry.getClient());

  const initialScenario = STUB_SCENARIOS[0];
  if (initialScenario) {
    els.questionInput.value = initialScenario.sampleQuestion;
    els.householdInput.value = initialScenario.scope.household_id;
    els.userInput.value = initialScenario.scope.user_id;
    els.cutoffInput.value = initialScenario.knowledge_as_of;
  }
  renderPresets();

  els.toggleClientPanelBtn.addEventListener("click", () => {
    const expanded = els.clientConfigPanel.classList.toggle("hidden") === false;
    els.toggleClientPanelBtn.setAttribute("aria-expanded", String(expanded));
  });

  els.clientModeSelect.addEventListener("change", syncClientConfigFields);

  els.applyClientBtn.addEventListener("click", () => {
    if (els.clientModeSelect.value === "http") {
      const endpoint = els.httpEndpointInput.value.trim();
      if (!endpoint) return;
      registry.setClient(new HttpQueryClient({ endpoint }));
    } else {
      registry.setClient(new StubQueryClient());
    }
    els.clientConfigPanel.classList.add("hidden");
    els.toggleClientPanelBtn.setAttribute("aria-expanded", "false");
  });

  function clearActiveScenario() {
    if (activeScenarioId !== null) {
      activeScenarioId = null;
      renderPresets();
    }
  }

  els.questionInput.addEventListener("input", clearActiveScenario);
  els.householdInput.addEventListener("input", clearActiveScenario);
  els.userInput.addEventListener("input", clearActiveScenario);
  els.cutoffInput.addEventListener("input", clearActiveScenario);

  els.queryForm.addEventListener("submit", (event) => {
    event.preventDefault();
    runQuery({ scenarioId: activeScenarioId });
  });

  els.simulateUnavailableToggle.addEventListener("change", () => {
    runQuery({ scenarioId: activeScenarioId });
  });

  els.clearHistoryBtn.addEventListener("click", () => {
    queryHistory.length = 0;
    renderHistory();
  });

  // Expose client registry for programmatic integration / testing
  window.__M1U_DEBUG__ = {
    getClient: () => registry.getClient(),
    setClient: (client) => registry.setClient(client),
    runQuery,
    probeHealth,
    StubQueryClient,
    HttpQueryClient,
    ServiceUnavailableError,
  };

  async function bootstrapClientAndQuery() {
    const search = typeof window !== "undefined" && window.location ? window.location.search : "";
    const params = new URLSearchParams(search);
    const modeParam = (params.get("mode") || "").trim().toLowerCase();
    const endpointParam = (params.get("endpoint") || "").trim();

    if (modeParam === "stub") {
      registry.setClient(new StubQueryClient());
    } else if (modeParam === "http") {
      const endpoint = endpointParam || els.httpEndpointInput.value.trim() || "/api/query";
      registry.setClient(new HttpQueryClient({ endpoint }));
    } else {
      const health = await probeHealth("/api/health");
      if (health && health.ok === true) {
        registry.setClient(new HttpQueryClient({ endpoint: "/api/query" }));
      }
    }

    await runQuery({ scenarioId: activeScenarioId });
  }

  // Probe local backend (unless overridden by URL query params) and run initial default query
  bootstrapClientAndQuery();
}

if (typeof document !== "undefined") {
  initDebugApp();
}
