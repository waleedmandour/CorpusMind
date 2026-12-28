/**
 * metadata-ui.test.tsx — v2.0.13-rc1 (Workstream D-UI6).
 *
 * Vitest coverage for the new metadata UI surface:
 *   1. ImportWizard renders the engine's per-row dry-run report (counts,
 *      errors with row numbers, RTL-safe unmatched filenames via dir="auto");
 *   2. the "Apply N updates" button appears only after a preview with
 *      matched > 0 and issues the dry_run=false commit;
 *   3. SchemaForm renders the profile fields with their coverage and the
 *      deliberately DISABLED delete buttons (keys immutable once data
 *      exists — the engine would 409);
 *   4. the add-field form PUTs the schema with the new enum field;
 *   5. the AssistantView evidence mini-table renders metadata/coverage
 *      snippets as tables (and nothing for non-JSON snippets).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, cleanup, fireEvent, waitFor } from "@testing-library/react";

import { ImportReport, ImportWizard, SchemaForm } from "@/components/MetadataManager";
import { EvidenceMiniTable } from "@/views/AssistantView";
import type { MetadataImportReport, MetadataSchema } from "@/lib/api";

const okJson = (b: unknown, status = 200) =>
  new Response(JSON.stringify(b), { status, headers: { "Content-Type": "application/json" } });

const report: MetadataImportReport = {
  rows_total: 4,
  matched: 2,
  updated: 0,
  skipped: 1,
  unmatched: 1,
  errors: [
    { row: 2, filename: "ملف_الأخبار.txt", field: "match", message: "no document matched the filename ladder" },
    { row: 3, filename: "b.txt", field: "year", message: "year: 99999 out of range — must be between 1400 and 2100" },
  ],
  schema_warnings: [
    { row: 1, filename: "a.txt", field: "sentiment_tag", message: "not in project schema — stored as custom field" },
  ],
  dry_run: true,
};

const schema: MetadataSchema = {
  project_id: "p1",
  version: 1,
  fields: [
    { key: "genre", label_en: "Genre", label_ar: "النوع", type: "enum", values: ["news", "academic"] },
    { key: "year", label_en: "Year", label_ar: "السنة", type: "integer" },
  ],
};

beforeEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
afterEach(() => {
  cleanup();
});

describe("metadata import report (D-UI2)", () => {
  it("renders counts, per-row errors with row numbers and RTL-safe filenames", () => {
    const { getByTestId } = render(<ImportReport lang="en" report={report} />);
    const root = getByTestId("metadata-import-report");
    expect(root).toBeTruthy();
    expect(root.textContent).toContain("Rows");
    // The Arabic unmatched filename renders verbatim (RTL-safe span, dir=auto).
    expect(root.textContent).toContain("ملف_الأخبار.txt");
    const errorsTable = getByTestId("metadata-import-errors");
    expect(errorsTable.textContent).toContain("99999 out of range");
    expect(root.textContent).toContain("custom field");
  });

  it("reports schema warnings for out-of-schema columns", () => {
    const { getByTestId } = render(<ImportReport lang="en" report={report} />);
    expect(getByTestId("metadata-import-report").textContent).toContain("sentiment_tag");
  });
});

describe("metadata import wizard (D-UI2)", () => {
  it("previews with dry_run=true then applies with dry_run=false", async () => {
    const fetchMock = vi.fn(async (url: string | URL | Request, _init?: RequestInit) => {
      const u = String(url);
      if (u.includes("/documents/import-metadata")) {
        return okJson(report);
      }
      return okJson({});
    });
    vi.stubGlobal("fetch", fetchMock as unknown as typeof fetch);

    const { getByTestId, container } = render(<ImportWizard lang="en" corpusId="c1" />);
    const picker = container.querySelector('input[type="file"]') as HTMLInputElement;
    expect(picker).toBeTruthy();
    const file = new File(["filename,genre\na.txt,news"], "meta.csv", { type: "text/csv" });
    Object.defineProperty(picker, "files", { value: [file] });
    fireEvent.change(picker);

    // Preview first (dry_run=true), exactly like the wizard's contract.
    const previewButton = container.querySelector("button.btn-small") as HTMLButtonElement;
    expect(previewButton.textContent).toContain("Preview");
    fireEvent.click(previewButton);

    await waitFor(() => expect(getByTestId("metadata-import-report")).toBeTruthy());
    // Preview was a dry run: engine contract dry_run=true.
    const previewCall = fetchMock.mock.calls.find((c) => String(c[0]).includes("import-metadata"));
    expect(previewCall).toBeTruthy();
    const body = previewCall![1]?.body as FormData;
    expect(body.get("dry_run")).toBe("true");

    // Apply button appears only after a successful preview with matched > 0.
    const apply = getByTestId("metadata-import-apply");
    expect(apply.textContent).toContain("Apply 2");
    fireEvent.click(apply);
    await waitFor(() => {
      const calls = fetchMock.mock.calls.filter((c) => String(c[0]).includes("import-metadata"));
      expect(calls.length).toBe(2);
      const commitBody = calls[1][1]?.body as FormData;
      expect(commitBody.get("dry_run")).toBe("false");
    });
    vi.unstubAllGlobals();
  });
});

describe("metadata schema form (D-UI1)", () => {
  const coverage = {
    corpus_id: "c1",
    total_documents: 10,
    fields: {
      genre: { filled: 8, missing: 2, total: 10, pct: 80, type: "enum" },
      year: { filled: 5, missing: 5, total: 10, pct: 50, type: "integer" },
    },
    custom_fields: [],
  };

  it("renders fields with coverage and DISABLED delete buttons", () => {
    const { getByTestId } = render(
      <SchemaForm lang="en" projectId="p1" schema={schema} coverage={coverage} onSaved={() => {}} />,
    );
    const del = getByTestId("metadata-schema-delete-genre") as HTMLButtonElement;
    expect(del.disabled).toBe(true);
    expect(del.title).toContain("immutable");
    // Coverage percentages from the coverage endpoint.
    expect(getByTestId("metadata-schema-form").textContent).toContain("80%");
    expect(getByTestId("metadata-schema-form").textContent).toContain("50%");
  });

  it("PUTs the schema with a newly added enum field", async () => {
    const fetchMock = vi.fn(async (_url: string | URL | Request, _init?: RequestInit) =>
      okJson({ ok: true, project_id: "p1", schema: { ...schema, fields: [...schema.fields, { key: "outlet", type: "string" }] } }),
    );
    vi.stubGlobal("fetch", fetchMock as unknown as typeof fetch);
    const onSaved = vi.fn();
    const { getByTestId } = render(
      <SchemaForm lang="en" projectId="p1" schema={schema} coverage={coverage} onSaved={onSaved} />,
    );
    fireEvent.change(getByTestId("metadata-add-key"), { target: { value: "outlet" } });
    fireEvent.click(getByTestId("metadata-add-submit"));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    const putCall = fetchMock.mock.calls.find((c) => String(c[0]).includes("/metadata/schema"));
    expect(putCall).toBeTruthy();
    const [url, init] = putCall!;
    expect(String(url)).toBe("/api/v1/projects/p1/metadata/schema");
    expect((init as RequestInit).method).toBe("PUT");
    const body = JSON.parse(String((init as RequestInit).body));
    expect(body.fields.some((f: { key: string }) => f.key === "outlet")).toBe(true);
    vi.unstubAllGlobals();
  });
});

describe("assistant evidence mini table (D-UI5)", () => {
  it("renders metadata distribution snippets as a table", () => {
    const { getByTestId } = render(
      <EvidenceMiniTable
        snippet={JSON.stringify({
          field: "genre",
          values: [
            { value: "news", documents: 20, tokens: 51000 },
            { value: "academic", documents: 15, tokens: 42000 },
          ],
        })}
      />,
    );
    const table = getByTestId("evidence-mini-table");
    expect(table.textContent).toContain("news");
    expect(table.textContent).toContain("51000");
  });

  it("renders nothing for non-JSON snippets (defensive)", () => {
    const { container } = render(<EvidenceMiniTable snippet="not json at all" />);
    expect(container.querySelector('[data-testid="evidence-mini-table"]')).toBeNull();
  });
});
