/**
 * metadata-import-transport.test.ts — v2.0.14-rc2 sidecar import transport fix.
 *
 * api.importMetadata sends a FormData body through jsonFetch. jsonFetchAttempt
 * used to force "Content-Type: application/json" onto EVERY request, which
 * overrode the runtime-generated multipart Content-Type (boundary included) —
 * the engine's UploadFile parser saw no multipart part at all and answered
 * 422 {"detail":[{"type":"missing","loc":["body","file"],"msg":"Field
 * required"}]} for every sidecar metadata file, however well formed.
 *
 * Pins, at the TRANSPORT level (globalThis.fetch is mocked — never
 * api.importMetadata or jsonFetch):
 *   1. the FormData body reaches the transport unchanged, with NO
 *      application/json Content-Type on the request (the runtime must set
 *      the multipart boundary itself), and
 *   2. JSON-body calls still carry the application/json Content-Type (the
 *      fix must not overcorrect).
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api";

const REAL_FETCH = globalThis.fetch;

interface CapturedCall {
  url: string;
  init: RequestInit;
}

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
    json: async () => body,
  } as unknown as Response;
}

const IMPORT_REPORT = {
  rows_total: 1,
  matched: 1,
  updated: 0,
  skipped: 0,
  unmatched: 0,
  errors: [],
  schema_warnings: [],
  dry_run: true,
};

afterEach(() => {
  globalThis.fetch = REAL_FETCH;
  vi.restoreAllMocks();
});

describe("v2.0.14-rc2 sidecar import transport", () => {
  it("sends importMetadata's FormData body with no application/json Content-Type", async () => {
    const calls: CapturedCall[] = [];
    (globalThis as any).fetch = vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, init: init ?? {} });
      if (url.includes("/api/v1/health")) return jsonResponse({ status: "ok" });
      return jsonResponse(IMPORT_REPORT);
    });

    const file = new File(["filename,genre\na.txt,news\n"], "meta.csv", { type: "text/csv" });
    const report = await api.importMetadata("cid-1", file, { dryRun: true });

    expect(report.rows_total).toBe(1);

    const call = calls.find((c) => c.url.includes("/import-metadata"));
    expect(call).toBeDefined();

    // The body must reach the transport AS a FormData — not stringified JSON.
    expect(call!.init.body instanceof FormData).toBe(true);
    const fd = call!.init.body as FormData;
    const sent = fd.get("file");
    expect(sent instanceof File).toBe(true);
    expect((sent as File).name).toBe("meta.csv");
    expect(fd.get("dry_run")).toBe("true");

    // No forced Content-Type: the runtime sets the multipart boundary.
    const headers = (call!.init.headers ?? {}) as Record<string, string>;
    expect(headers["Content-Type"]).toBeUndefined();
  });

  it("JSON-body calls still carry the application/json Content-Type", async () => {
    const calls: CapturedCall[] = [];
    (globalThis as any).fetch = vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, init: init ?? {} });
      if (url.includes("/api/v1/health")) return jsonResponse({ status: "ok" });
      return jsonResponse({ id: "p1", name: "P", language: "en", description: "",
        visibility: "private", created_at: "2026-01-01", corpus_count: 0 });
    });

    await api.createProject("P");

    const call = calls.find((c) => c.url.includes("/api/v1/projects"));
    expect(call).toBeDefined();
    const headers = (call!.init.headers ?? {}) as Record<string, string>;
    expect(headers["Content-Type"]).toBe("application/json");
    expect(typeof call!.init.body).toBe("string");
  });
});
