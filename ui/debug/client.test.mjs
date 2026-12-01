import { describe, it } from "node:test";
import assert from "node:assert/strict";

import {
  HttpQueryClient,
  STUB_SCENARIOS,
  ServiceUnavailableError,
  StubQueryClient,
  createQueryClientRegistry,
  hasExplicitEvidenceRef,
  hasExplicitSourceType,
  normalizeA0Response,
  probeHealth,
} from "./client.js";

describe("normalizeA0Response", () => {
  it("preserves explicit source_type and evidence_ref with trimming, without fabricating omitted fields", () => {
    const raw = {
      answer_status: "partial",
      claims: [
        {
          source_event_ids: ["V1-OBS1"],
          object_id: "key",
          location_id: "desk",
          event_type: "first_seen",
          occurred_at: "2026-11-28T08:10:00+08:00",
          source_type: " visual ",
          evidence_ref: " cam1/001.jpg ",
        },
        {
          source_event_ids: ["V1-OBS3"],
          object_id: "key",
          location_id: "drawer",
          event_type: "placed",
          occurred_at: null,
          source_type: "user_report",
          evidence_ref: null,
        },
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
          source_type: "   ",
          evidence_ref: "   ",
        },
      ],
      unknowns: ["当前位置未知"],
      memory_revision: 4,
    };

    const normalized = normalizeA0Response(raw);
    assert.equal(normalized.answer_status, "partial");
    assert.equal(normalized.memory_revision, 4);
    assert.equal(normalized.claims.length, 4);

    // Explicit non-empty fields are preserved and trimmed
    assert.equal(normalized.claims[0].source_type, "visual");
    assert.equal(normalized.claims[0].evidence_ref, "cam1/001.jpg");
    assert.equal(hasExplicitSourceType(normalized.claims[0]), true);
    assert.equal(hasExplicitEvidenceRef(normalized.claims[0]), true);

    // null evidence_ref is NOT fabricated
    assert.equal(normalized.claims[1].source_type, "user_report");
    assert.equal("evidence_ref" in normalized.claims[1], false);
    assert.equal(hasExplicitEvidenceRef(normalized.claims[1]), false);

    // Omitted source_type and evidence_ref are NEVER inferred
    assert.equal("source_type" in normalized.claims[2], false);
    assert.equal("evidence_ref" in normalized.claims[2], false);
    assert.equal(hasExplicitSourceType(normalized.claims[2]), false);
    assert.equal(hasExplicitEvidenceRef(normalized.claims[2]), false);

    // Whitespace-only values are stripped/omitted
    assert.equal("source_type" in normalized.claims[3], false);
    assert.equal("evidence_ref" in normalized.claims[3], false);
  });

  it("rejects invalid payloads and invalid answer_status", () => {
    assert.throws(() => normalizeA0Response(null), /无效响应/);
    assert.throws(
      () => normalizeA0Response({ answer_status: "invalid_status", claims: [], unknowns: [] }),
      /无效 answer_status/
    );
  });
});

describe("HttpQueryClient", () => {
  it("constructs POST /api/query request without scenarioId and normalizes 200 OK response", async () => {
    const calls = [];
    const mockFetch = async (url, init) => {
      calls.push({ url, init });
      return {
        ok: true,
        status: 200,
        async json() {
          return {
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
            ],
            unknowns: ["key 在 desk 被遮挡，当前位置未知"],
            memory_revision: "rev-2",
          };
        },
      };
    };

    const client = new HttpQueryClient({ endpoint: "/api/query", fetchImpl: mockFetch });
    const res = await client.query({
      intent: "locate",
      question: "我的钥匙现在在哪？",
      scenarioId: "m1_vision_occluded",
      scope: { household_id: "H-V1", user_id: "U-V1" },
      knowledge_as_of: "2026-11-28T08:30:00+08:00",
    });

    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, "/api/query");
    assert.equal(calls[0].init.method, "POST");
    assert.equal(calls[0].init.headers["Content-Type"], "application/json");

    const sentBody = JSON.parse(calls[0].init.body);
    assert.deepEqual(sentBody, {
      intent: "locate",
      question: "我的钥匙现在在哪？",
      scope: { household_id: "H-V1", user_id: "U-V1" },
      knowledge_as_of: "2026-11-28T08:30:00+08:00",
    });
    assert.equal("scenarioId" in sentBody, false);

    assert.equal(res.answer_status, "partial");
    assert.equal(res.claims.length, 1);
    assert.equal(res.claims[0].evidence_ref, "cam1/001.jpg");
    assert.equal(res.claims[0].source_type, "visual");
    assert.equal(res.memory_revision, "rev-2");
  });

  it("converts HTTP 503 and network errors into ServiceUnavailableError", async () => {
    const client503 = new HttpQueryClient({
      endpoint: "/api/query",
      fetchImpl: async () => ({ ok: false, status: 503 }),
    });

    await assert.rejects(
      () => client503.query({ question: "我的钥匙在哪？" }),
      (err) => err instanceof ServiceUnavailableError && err.status === 503 && err.code === "HTTP_503"
    );

    const clientNetErr = new HttpQueryClient({
      endpoint: "/api/query",
      fetchImpl: async () => {
        throw new TypeError("fetch failed");
      },
    });

    await assert.rejects(
      () => clientNetErr.query({ question: "我的钥匙在哪？" }),
      (err) => err instanceof ServiceUnavailableError && err.code === "NETWORK_UNAVAILABLE"
    );
  });

  it("supports simulateServiceUnavailable toggle without calling fetch", async () => {
    let fetchCalled = false;
    const client = new HttpQueryClient({
      endpoint: "/api/query",
      fetchImpl: async () => {
        fetchCalled = true;
        return { ok: true, status: 200, async json() { return {}; } };
      },
    });

    await assert.rejects(
      () => client.query({ question: "我的钥匙在哪？" }, { simulateServiceUnavailable: true }),
      (err) => err instanceof ServiceUnavailableError && err.status === 503
    );
    await assert.rejects(
      () => client.query({ question: "我的钥匙在哪？", simulateServiceUnavailable: true }),
      (err) => err instanceof ServiceUnavailableError && err.status === 503
    );
    assert.equal(fetchCalled, false);
  });

  it("extracts error.message from HTTP 400 JSON error responses", async () => {
    const client400 = new HttpQueryClient({
      endpoint: "/api/query",
      fetchImpl: async () => ({
        ok: false,
        status: 400,
        async json() {
          return {
            error: {
              code: "BAD_REQUEST",
              message: "knowledge_as_of must be ISO-8601 timestamp",
            },
          };
        },
      }),
    });

    await assert.rejects(
      () => client400.query({ question: "钥匙在哪？", knowledge_as_of: "not-a-time" }),
      (err) =>
        !(err instanceof ServiceUnavailableError) &&
        err.message.includes("HTTP 400") &&
        err.message.includes("knowledge_as_of must be ISO-8601 timestamp")
    );
  });
});

describe("probeHealth", () => {
  it("returns health object when endpoint responds 200 OK", async () => {
    const payload = {
      ok: true,
      service: "devlab-m1-query",
      contract_version: "a0-v0.2",
      default_scope: { household_id: "H-V1", user_id: "U-V1" },
      seeded: true,
    };

    const result = await probeHealth("/api/health", {
      fetchImpl: async () => ({
        ok: true,
        status: 200,
        async json() {
          return payload;
        },
      }),
    });

    assert.deepEqual(result, payload);
  });

  it("returns null on 404, network error, or timeout without throwing", async () => {
    const res404 = await probeHealth("/api/health", {
      fetchImpl: async () => ({ ok: false, status: 404 }),
    });
    assert.equal(res404, null);

    const resNetErr = await probeHealth("/api/health", {
      fetchImpl: async () => {
        throw new Error("ECONNREFUSED");
      },
    });
    assert.equal(resNetErr, null);

    const resTimeout = await probeHealth("/api/health", {
      timeoutMs: 25,
      fetchImpl: (_url, { signal }) =>
        new Promise((_resolve, reject) => {
          signal.addEventListener("abort", () => {
            reject(new DOMException("Aborted", "AbortError"));
          });
        }),
    });
    assert.equal(resTimeout, null);
  });
});

describe("StubQueryClient presets", () => {
  const stub = new StubQueryClient({ latencyMs: 0 });

  it("places the two M1 single-camera presets first with expected evidence_ref and scope", async () => {
    assert.equal(STUB_SCENARIOS[0].id, "m1_vision_occluded");
    assert.equal(STUB_SCENARIOS[0].goldenRef, "V1-Q1");
    assert.deepEqual(STUB_SCENARIOS[0].scope, { household_id: "H-V1", user_id: "U-V1" });
    assert.equal(STUB_SCENARIOS[0].knowledge_as_of, "2026-11-28T08:30:00+08:00");

    assert.equal(STUB_SCENARIOS[1].id, "m1_vision_late_and_verbal");
    assert.equal(STUB_SCENARIOS[1].goldenRef, "V1-Q3");
    assert.deepEqual(STUB_SCENARIOS[1].scope, { household_id: "H-V1", user_id: "U-V1" });
    assert.equal(STUB_SCENARIOS[1].knowledge_as_of, "2026-11-28T09:05:00+08:00");

    const r1 = await stub.query({
      question: STUB_SCENARIOS[0].sampleQuestion,
      scenarioId: "m1_vision_occluded",
    });
    assert.equal(r1.answer_status, "partial");
    assert.equal(r1.claims.length, 2);
    assert.equal(r1.claims[0].evidence_ref, "cam1/001.jpg");
    assert.equal(r1.claims[1].event_type, "occluded");
    assert.equal(r1.claims[1].evidence_ref, "cam1/002.jpg");
    assert.deepEqual(r1.unknowns, ["08:20 被遮挡后当前位置未知", "当前位置未知"]);

    const r2 = await stub.query({
      question: STUB_SCENARIOS[1].sampleQuestion,
      scenarioId: "m1_vision_late_and_verbal",
    });
    assert.equal(r2.answer_status, "partial");
    assert.equal(r2.claims.length, 4);
    assert.equal(r2.claims[2].source_event_ids[0], "V1-OBS3");
    assert.equal(r2.claims[2].location_id, "drawer");
    assert.equal(r2.claims[2].occurred_at, null);
    assert.equal("evidence_ref" in r2.claims[2], false);
    assert.equal(r2.claims[3].source_event_ids[0], "V1-OBS4");
    assert.equal(r2.claims[3].location_id, "counter");
    assert.equal(r2.claims[3].evidence_ref, "cam2/001.jpg");
  });

  it("retains all original golden presets without regressions", async () => {
    const expectedIds = [
      "partial_conflict",
      "supported_kitchen",
      "unknown_unseen",
      "clarify_ambiguous",
      "unavailable_device",
      "partial_retracted",
      "partial_explicit_source",
      "unknown_forgotten",
    ];

    const availableIds = new Set(STUB_SCENARIOS.map((s) => s.id));
    for (const id of expectedIds) {
      assert.equal(availableIds.has(id), true, `missing golden preset: ${id}`);
      const res = await stub.query({ question: "test", scenarioId: id });
      assert.ok(res.answer_status);
      assert.ok(Array.isArray(res.claims));
      assert.ok(Array.isArray(res.unknowns));
    }

    // Standard golden preset must still omit source_type and evidence_ref
    const standard = await stub.query({ question: "我的钥匙放哪儿了？", scenarioId: "partial_conflict" });
    assert.equal("source_type" in standard.claims[0], false);
    assert.equal("evidence_ref" in standard.claims[0], false);

    // Registry swaps cleanly between stub and http clients
    const registry = createQueryClientRegistry(stub);
    assert.equal(registry.getClient().mode, "stub");
    const httpClient = new HttpQueryClient({ endpoint: "/api/query", fetchImpl: async () => ({}) });
    registry.setClient(httpClient);
    assert.equal(registry.getClient().mode, "http");
  });
});
