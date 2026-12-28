"""Export endpoints: multi-format export for all analysis types.

Supported formats:
  - xlsx  (Excel, openpyxl) — styled, multi-row, good for spreadsheets
  - csv   (comma-separated) — universal, opens in any tool
  - tsv   (tab-separated) — good for copy-paste into Excel/Sheets
  - txt   (plain text, fixed-width) — for quick inspection / emails
  - json  (structured) — for programmatic use / re-import

Also provides:
  - POST /corpora/{cid}/export/collocations.network.svg — collocation
    network diagram as an SVG (vector, scales to any size)
  - POST /corpora/{cid}/export/collocations.network.png — same diagram
    as a PNG raster

The Methods PDF endpoint (GET /corpora/{cid}/methods.pdf) is unchanged.

== Issue 5 additions (export queue) ==

The original endpoints above are *synchronous* — the request blocks until
the file is ready. That's fine for small exports but breaks for large
ones (>10K rows of xlsx), where the HTTP timeout fires before the file is
ready. The new ``/export/jobs`` family of endpoints fixes this:

  - POST /export/jobs                      — enqueue, returns job ID
  - GET  /export/jobs                      — list all jobs
  - GET  /export/jobs/{id}                 — poll status
  - GET  /export/jobs/{id}/download        — stream the finished bytes
  - POST /export/jobs/{id}/cancel          — cancel an in-flight job
  - DELETE /export/jobs/{id}               — drop a finished job from history

The original synchronous endpoints are kept untouched for backwards
compatibility and for callers that prefer a single-request workflow.
"""
from __future__ import annotations

import csv
import io
import json
import re
import urllib.parse
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession

from api.corpora import resolve_subcorpus_document_ids
from app.logging import get_logger
from stats.cql import (
    CqlDeadlineExceededError,
    CqlSyntaxError,
    CqlTooExpensiveError,
    search_concordance_cql,
)
from stats.service import (
    compute_collocations,
    compute_frequency,
    compute_keyness,
    search_concordance,
)
from storage.models import Corpus
from storage.session import get_session

log = get_logger(__name__)
router = APIRouter()


# --------------------------------------------------------------------------- #
# Request models
# --------------------------------------------------------------------------- #


class ExportConcordanceRequest(BaseModel):
    query: str
    level: str = "word"
    case_sensitive: bool = False
    window: int = 5
    limit: int = 1000


class ExportCqlConcordanceRequest(BaseModel):
    """v1.2.13-2: server-side CQL export.

    The engine RE-RUNS the CQL query under the same matcher guards
    (budget/deadline/thread-offloading) with an export-sized limit, so the
    file contains the full match set — not just the 200 lines the client had
    on screen (the v1.2.13-1 client-side export exported only the fetched
    page). All five simple-export formats are offered.
    """

    query: str
    window: int = 5
    limit: int = Field(10000, ge=1, le=50000)
    subcorpus_id: str | None = None
    normalize: bool | None = None
    normalize_arabic: bool = False
    zwnj: Literal["keep", "space", "strip"] = "keep"
    cqp_compat: bool = False


class ExportFrequencyRequest(BaseModel):
    unit: str = "word"
    min_freq: int = 1
    limit: int = 1000
    # v2.0.8 (A4): the export must match the screen — the same optional
    # filter fields the analysis request carries, all defaulting to the
    # previous behaviour (no stopwords, no normalization, whole corpus).
    include_punct: bool = False
    subcorpus_id: str | None = None
    stopword_list_id: str | None = None
    normalize_arabic: bool = False
    normalize: bool | None = None
    zwnj: Literal["keep", "space", "strip"] = "keep"


class ExportCollocationRequest(BaseModel):
    node: str
    level: str = "word"
    window: int = 5
    min_freq: int = 3
    measures: list[str] | None = None
    limit: int = 500
    # v1.2.14-9 (r9): exports must be computed under the SAME normalization
    # switches as the on-screen table — an exported Arabic collocation file
    # previously ignored the unification switch and disagreed with the UI.
    normalize_arabic: bool = False
    normalize: bool | None = None
    zwnj: Literal["keep", "space", "strip"] = "keep"


class ExportKeynessRequest(BaseModel):
    reference_corpus_id: str
    min_freq: int = 5
    limit: int = 500
    # v1.2.14-9 (r9): same export-fidelity parity as the collocation
    # exports — the keyness table honors these switches, the file did not.
    normalize_arabic: bool = False
    normalize: bool | None = None
    zwnj: Literal["keep", "space", "strip"] = "keep"


ExportFormat = str  # "xlsx" | "csv" | "tsv" | "txt" | "json"


# --------------------------------------------------------------------------- #
# Format serializers
# --------------------------------------------------------------------------- #


def _xlsx_bytes(sheet_name: str, headers: list[str], rows: list[list]) -> bytes:
    """Styled Excel workbook as bytes."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name[:31]
    ws.append(headers)
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="0B6E4F", end_color="0B6E4F", fill_type="solid")
    for cell in ws[1]:
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="left", vertical="center")
    for r in rows:
        ws.append(r)
    for i, h in enumerate(headers, start=1):
        max_len = max([len(str(h))] + [len(str(r[i - 1])) for r in rows[:100] if i - 1 < len(r)])
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = min(max_len + 2, 60)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _csv_bytes(headers: list[str], rows: list[list], delimiter: str = ",") -> bytes:
    """CSV or TSV as bytes.

    v1.2.11: UTF-8 BOM prepended so Excel/Sheets detect the encoding on
    double-click. Without it, Arabic/Urdu/Persian/Hindi columns in exported
    rows render as mojibake in Excel's default codepage. The client-side
    exports already did this (chartExport.ts prepends \uFEFF); the engine
    side now matches. Round-trip pinned by a test.
    """
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=delimiter, quoting=csv.QUOTE_MINIMAL)
    writer.writerow(headers)
    for r in rows:
        writer.writerow(r)
    return b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")


def _txt_bytes(headers: list[str], rows: list[list]) -> bytes:
    """Fixed-width plain text table."""
    # Compute column widths
    widths = [len(str(h)) for h in headers]
    for r in rows:
        for i, cell in enumerate(r):
            if i < len(widths):
                widths[i] = max(widths[i], len(str(cell)))
    widths = [min(w + 2, 50) for w in widths]  # cap at 50

    lines: list[str] = []
    # Header
    lines.append("".join(str(h).ljust(widths[i]) for i, h in enumerate(headers)))
    # Separator
    lines.append("-" * sum(widths))
    # Rows
    for r in rows:
        lines.append("".join(str(r[i]).ljust(widths[i]) if i < len(r) else "".ljust(widths[i]) for i in range(len(headers))))
    return "\n".join(lines).encode("utf-8")


def _json_bytes(headers: list[str], rows: list[list]) -> bytes:
    """Array of objects (each row → {header: value})."""
    out = []
    for r in rows:
        obj = {}
        for i, h in enumerate(headers):
            obj[h] = r[i] if i < len(r) else None
        out.append(obj)
    return json.dumps(out, indent=2, ensure_ascii=False, default=str).encode("utf-8")


def _serialize(format: ExportFormat, sheet_name: str, headers: list[str], rows: list[list]) -> tuple[bytes, str, str]:
    """Return (data, media_type, extension) for the requested format."""
    if format == "xlsx":
        return _xlsx_bytes(sheet_name, headers, rows), \
               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"
    if format == "csv":
        return _csv_bytes(headers, rows, ","), "text/csv; charset=utf-8", "csv"
    if format == "tsv":
        return _csv_bytes(headers, rows, "\t"), "text/tab-separated-values; charset=utf-8", "tsv"
    if format == "txt":
        return _txt_bytes(headers, rows), "text/plain; charset=utf-8", "txt"
    if format == "json":
        return _json_bytes(headers, rows), "application/json; charset=utf-8", "json"
    raise HTTPException(400, f"Unsupported format: {format}. Use one of: xlsx, csv, tsv, txt, json.")


def _make_response(data: bytes, media_type: str, filename: str) -> StreamingResponse:
    """Build a StreamingResponse with a safe Content-Disposition header."""
    # RFC 5987 encoding for non-ASCII filenames
    safe_fname = filename.encode("ascii", "replace").decode("ascii")
    encoded_fname = urllib.parse.quote(filename)
    return StreamingResponse(
        io.BytesIO(data),
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename=\"{safe_fname}\"; filename*=UTF-8''{encoded_fname}",
        },
    )


# --------------------------------------------------------------------------- #
# Backwards-compatible xlsx endpoints (kept so old URLs don't break)
# v1.2.10: NO frontend consumer — intentional public surface for older
# clients/scripts (the web app uses the multi-format ?fmt= routes).
# See docs/ARCHITECTURE.md "API surface notes" before flagging as dead code.
# --------------------------------------------------------------------------- #


@router.post("/corpora/{cid}/export/concordance.xlsx")
async def export_concordance_xlsx(cid: str, body: ExportConcordanceRequest, session: AsyncSession = Depends(get_session)) -> StreamingResponse:
    return await _export_concordance(cid, body, "xlsx", session)


@router.post("/corpora/{cid}/export/frequency.xlsx")
async def export_frequency_xlsx(cid: str, body: ExportFrequencyRequest, session: AsyncSession = Depends(get_session)) -> StreamingResponse:
    return await _export_frequency(cid, body, "xlsx", session)


@router.post("/corpora/{cid}/export/collocations.xlsx")
async def export_collocations_xlsx(cid: str, body: ExportCollocationRequest, session: AsyncSession = Depends(get_session)) -> StreamingResponse:
    return await _export_collocations(cid, body, "xlsx", session)


@router.post("/corpora/{cid}/export/keyness.xlsx")
async def export_keyness_xlsx(cid: str, body: ExportKeynessRequest, session: AsyncSession = Depends(get_session)) -> StreamingResponse:
    return await _export_keyness(cid, body, "xlsx", session)


# --------------------------------------------------------------------------- #
# Multi-format endpoints (the new, clean API)
# --------------------------------------------------------------------------- #


async def _export_concordance(cid: str, body: ExportConcordanceRequest, fmt: ExportFormat, session: AsyncSession) -> StreamingResponse:
    if not await session.get(Corpus, cid):
        raise HTTPException(404, "Corpus not found")
    r = await search_concordance(
        session, cid, body.query, level=body.level,
        case_sensitive=body.case_sensitive, window=body.window, limit=body.limit,
    )
    headers = ["Line ID", "Document", "Sentence", "Token Idx", "Left Context", "Node", "Right Context", "POS", "Lemma"]
    rows = [[l.line_id, l.document_filename, l.sentence_idx, l.token_idx, l.left, l.node, l.right, l.pos, l.lemma] for l in r.lines]
    data, media, ext = _serialize(fmt, "Concordance", headers, rows)
    fname = f"concordance_{cid}_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.{ext}"
    return _make_response(data, media, fname)


async def _export_frequency(cid: str, body: ExportFrequencyRequest, fmt: ExportFormat, session: AsyncSession) -> StreamingResponse:
    if not await session.get(Corpus, cid):
        raise HTTPException(404, "Corpus not found")
    # v2.0.8 (A4): resolve the same filters the analysis endpoint resolves,
    # so the exported list matches what the Frequency panel shows.
    from api.wordlists import resolve_stopword_set

    document_ids = (
        await resolve_subcorpus_document_ids(session, body.subcorpus_id)
        if body.subcorpus_id
        else None
    )
    stopword_set = await resolve_stopword_set(session, body.stopword_list_id)
    r = await compute_frequency(
        session, cid,
        unit=body.unit, min_freq=body.min_freq, limit=body.limit,
        include_punct=body.include_punct,
        document_ids=document_ids,
        stopword_set=stopword_set,
        normalize_arabic=body.normalize_arabic,
        normalize=body.normalize,
        zwnj=body.zwnj,
    )
    headers = [body.unit.capitalize(), "Frequency", "Per Million", "Percent"]
    rows = [[row["item"], row["freq"], row["per_million"], row["percent"]] for row in r.rows]
    data, media, ext = _serialize(fmt, f"Frequency ({body.unit})", headers, rows)
    fname = f"frequency_{cid}_{body.unit}_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.{ext}"
    return _make_response(data, media, fname)


async def _export_collocations(cid: str, body: ExportCollocationRequest, fmt: ExportFormat, session: AsyncSession) -> StreamingResponse:
    if not await session.get(Corpus, cid):
        raise HTTPException(404, "Corpus not found")
    r = await compute_collocations(
        session, cid, body.node, level=body.level, window=body.window,
        min_freq=body.min_freq, measures=body.measures, limit=body.limit,
        normalize_arabic=body.normalize_arabic,
        normalize=body.normalize, zwnj=body.zwnj,
    )
    headers = ["Collocate", "O", "f(node)", "f(collocate)", "N"]
    if r.rows:
        extra_keys = [k for k in r.rows[0].keys() if k not in {"collocate", "O", "fx", "fy", "N"}]
        headers.extend(extra_keys)
    rows = []
    for row in r.rows:
        rows.append([row.get("collocate"), row.get("O"), row.get("fx"), row.get("fy"), row.get("N")] +
                    [row.get(k) for k in headers[5:]])
    data, media, ext = _serialize(fmt, f"Collocations ({body.node})", headers, rows)
    fname = f"collocations_{cid}_{body.node}_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.{ext}"
    return _make_response(data, media, fname)


async def _export_keyness(cid: str, body: ExportKeynessRequest, fmt: ExportFormat, session: AsyncSession) -> StreamingResponse:
    if not await session.get(Corpus, cid):
        raise HTTPException(404, "Target corpus not found")
    try:
        r = await compute_keyness(
            session, cid, body.reference_corpus_id, min_freq=body.min_freq, limit=body.limit,
            normalize_arabic=body.normalize_arabic,
            normalize=body.normalize, zwnj=body.zwnj,
        )
    except ValueError as e:
        # Issue 1: surface "no ingested version" as 422 — same as the analysis endpoint.
        raise HTTPException(status_code=422, detail=str(e)) from e
    headers = ["Term", "f1 (target)", "f2 (ref)", "LL", "Chi-Square", "Log Ratio", "%DIFF", "Simple Maths", "Odds Ratio", "Direction"]
    rows = []
    for row in r.positive_keywords[:body.limit]:
        rows.append([row["term"], row["f1"], row["f2"],
                     row.get("log_likelihood"), row.get("chi_square"),
                     row.get("log_ratio"), row.get("pct_diff"),
                     row.get("simple_maths"), row.get("odds_ratio"), "positive"])
    for row in r.negative_keywords[:body.limit]:
        rows.append([row["term"], row["f1"], row["f2"],
                     row.get("log_likelihood"), row.get("chi_square"),
                     row.get("log_ratio"), row.get("pct_diff"),
                     row.get("simple_maths"), row.get("odds_ratio"), "negative"])
    data, media, ext = _serialize(fmt, "Keyness", headers, rows)
    fname = f"keyness_{cid}_vs_{body.reference_corpus_id}_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.{ext}"
    return _make_response(data, media, fname)


@router.post("/corpora/{cid}/export/concordance")
async def export_concordance_multi(
    cid: str,
    body: ExportConcordanceRequest,
    fmt: ExportFormat = Query("xlsx", pattern="^(xlsx|csv|tsv|txt|json)$"),
    session: AsyncSession = Depends(get_session),
) -> StreamingResponse:
    """Export concordance results in the requested format."""
    return await _export_concordance(cid, body, fmt, session)


async def _export_cql_concordance(
    cid: str, body: ExportCqlConcordanceRequest, fmt: ExportFormat, session: AsyncSession
) -> StreamingResponse:
    """v1.2.13-2: server-side CQL export (full match set, all 5 formats)."""
    if not await session.get(Corpus, cid):
        raise HTTPException(404, "Corpus not found")
    document_ids = (
        await resolve_subcorpus_document_ids(session, body.subcorpus_id)
        if body.subcorpus_id
        else None
    )
    try:
        r = await search_concordance_cql(
            session, cid, body.query,
            window=body.window, limit=body.limit,
            document_ids=document_ids,
            normalize=body.normalize, normalize_arabic=body.normalize_arabic,
            zwnj=body.zwnj, cqp_compat=body.cqp_compat,
        )
    except CqlSyntaxError as exc:
        raise HTTPException(422, detail=f"Invalid CQL query: {exc}") from exc
    except CqlTooExpensiveError as exc:
        raise HTTPException(422, detail=f"CQL query too expensive: {exc}") from exc
    except CqlDeadlineExceededError as exc:
        raise HTTPException(504, detail=f"CQL query timed out: {exc}") from exc
    headers = ["Line ID", "Document", "Sentence", "Token Idx", "Left Context", "Node", "Right Context", "POS", "Lemma"]
    rows = [[l.line_id, l.document_filename, l.sentence_idx, l.token_idx, l.left, l.node, l.right, l.pos, l.lemma] for l in r.lines]
    data, media, ext = _serialize(fmt, "Concordance (CQL)", headers, rows)
    fname = f"cql_concordance_{cid}_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.{ext}"
    return _make_response(data, media, fname)


@router.post("/corpora/{cid}/export/concordance/cql")
async def export_cql_concordance_multi(
    cid: str,
    body: ExportCqlConcordanceRequest,
    fmt: ExportFormat = Query("xlsx", pattern="^(xlsx|csv|tsv|txt|json)$"),
    session: AsyncSession = Depends(get_session),
) -> StreamingResponse:
    """Export CQL concordance results (engine re-runs the query server-side)."""
    return await _export_cql_concordance(cid, body, fmt, session)


@router.post("/corpora/{cid}/export/frequency")
async def export_frequency_multi(
    cid: str,
    body: ExportFrequencyRequest,
    fmt: ExportFormat = Query("xlsx", pattern="^(xlsx|csv|tsv|txt|json)$"),
    session: AsyncSession = Depends(get_session),
) -> StreamingResponse:
    """Export frequency results in the requested format."""
    return await _export_frequency(cid, body, fmt, session)


@router.post("/corpora/{cid}/export/collocations")
async def export_collocations_multi(
    cid: str,
    body: ExportCollocationRequest,
    fmt: ExportFormat = Query("xlsx", pattern="^(xlsx|csv|tsv|txt|json)$"),
    session: AsyncSession = Depends(get_session),
) -> StreamingResponse:
    """Export collocation results in the requested format."""
    return await _export_collocations(cid, body, fmt, session)


@router.post("/corpora/{cid}/export/keyness")
async def export_keyness_multi(
    cid: str,
    body: ExportKeynessRequest,
    fmt: ExportFormat = Query("xlsx", pattern="^(xlsx|csv|tsv|txt|json)$"),
    session: AsyncSession = Depends(get_session),
) -> StreamingResponse:
    """Export keyness results in the requested format."""
    return await _export_keyness(cid, body, fmt, session)


# --------------------------------------------------------------------------- #
# Collocation network diagram (SVG + PNG)
# --------------------------------------------------------------------------- #


def _build_collocation_network_svg(node: str, rows: list[dict], max_nodes: int = 20) -> str:
    """Build an SVG collocation network diagram.

    The node word sits in the center; each collocate is placed in a circle
    around it. Edge thickness is proportional to the association strength
    (using the first available measure — usually MI or log-likelihood).
    Node radius is proportional to the collocate's raw frequency (O).
    """
    if not rows:
        return '<svg xmlns="http://www.w3.org/2000/svg" width="600" height="200"><text x="300" y="100" text-anchor="middle" fill="#888">No collocates to display.</text></svg>'

    # Take top N collocates by the first measure
    top = rows[:max_nodes]
    # Find the measure column (first non-structural key)
    measure_keys = [k for k in top[0].keys() if k not in {"collocate", "O", "fx", "fy", "N"}]
    measure_key = measure_keys[0] if measure_keys else "O"

    # Scale values
    max_measure = max(abs(float(r.get(measure_key, 0) or 0)) for r in top) or 1
    max_freq = max(float(r.get("O", 0) or 0) for r in top) or 1

    # Layout: center node + circular placement
    width, height = 800, 600
    cx, cy = width // 2, height // 2
    center_radius = 40
    radius = min(width, height) // 2 - 80

    import math
    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        # v1.2.11: Arabic-script + Devanagari faces in the fallback chain so
        # ur/hi/fa labels export without tofu boxes.
        f'viewBox="0 0 {width} {height}" font-family="Inter, Segoe UI, Noto Sans Arabic, Noto Sans Devanagari, sans-serif">',
        '<rect width="100%" height="100%" fill="white"/>',
        # Title
        f'<text x="{width//2}" y="30" text-anchor="middle" font-size="16" font-weight="bold" fill="#1c1f1d">'
        f'Collocation network: "{node}" (top {len(top)} by {measure_key})'
        f'</text>',
    ]

    # Edges (drawn first so nodes sit on top)
    for i, r in enumerate(top):
        angle = 2 * math.pi * i / len(top) - math.pi / 2
        x = cx + radius * math.cos(angle)
        y = cy + radius * math.sin(angle)
        measure_val = float(r.get(measure_key, 0) or 0)
        edge_width = max(0.5, 4 * abs(measure_val) / abs(max_measure))
        parts.append(
            f'<line x1="{cx}" y1="{cy}" x2="{x:.1f}" y2="{y:.1f}" '
            f'stroke="#0b6e4f" stroke-width="{edge_width:.2f}" stroke-opacity="0.5"/>'
        )

    # Collocate nodes
    for i, r in enumerate(top):
        angle = 2 * math.pi * i / len(top) - math.pi / 2
        x = cx + radius * math.cos(angle)
        y = cy + radius * math.sin(angle)
        freq = float(r.get("O", 0) or 0)
        node_r = 12 + 18 * (freq / max_freq)
        collocate = str(r.get("collocate", "?"))
        # Escape XML
        collocate_esc = collocate.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
        parts.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{node_r:.1f}" fill="#2a9070" stroke="#0b6e4f" stroke-width="1.5"/>'
        )
        parts.append(
            f'<text x="{x:.1f}" y="{y + node_r + 14:.1f}" text-anchor="middle" font-size="11" fill="#1c1f1d">{collocate_esc}</text>'
        )

    # Center node (the node word)
    node_esc = node.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    parts.append(f'<circle cx="{cx}" cy="{cy}" r="{center_radius}" fill="#0b6e4f" stroke="#095c41" stroke-width="2"/>')
    parts.append(
        f'<text x="{cx}" y="{cy + 5}" text-anchor="middle" font-size="14" font-weight="bold" fill="white">{node_esc}</text>'
    )

    # Footer with parameters
    parts.append(
        f'<text x="20" y="{height - 20}" font-size="10" fill="#888">'
        f'Edge thickness = |{measure_key}|; node size = raw frequency (O). '
        f'Generated by CorpusMind.'
        f'</text>'
    )
    parts.append("</svg>")
    return "\n".join(parts)


def _svg_to_png(svg: str, width: int = 1600, height: int = 1200) -> bytes:
    """Rasterize an SVG to PNG using cairosvg (pure-Python, no system deps).

    Falls back to a clear error message if cairosvg isn't installed.
    """
    try:
        import cairosvg  # type: ignore[import-untyped]
    except ImportError as e:
        raise HTTPException(
            500,
            "PNG export requires the 'cairosvg' package. Install it with: pip install cairosvg"
        ) from e
    return cairosvg.svg2png(bytestring=svg.encode("utf-8"), output_width=width, output_height=height)


@router.post("/corpora/{cid}/export/collocations.network.svg")
async def export_collocation_network_svg(
    cid: str,
    body: ExportCollocationRequest,
    session: AsyncSession = Depends(get_session),
) -> StreamingResponse:
    """Export the collocation network as an SVG vector diagram.

    The SVG scales to any size without quality loss — good for papers,
    posters, and slides. Open it in a browser, Inkscape, or Adobe Illustrator.
    """
    if not await session.get(Corpus, cid):
        raise HTTPException(404, "Corpus not found")
    r = await compute_collocations(
        session, cid, body.node, level=body.level, window=body.window,
        min_freq=body.min_freq, measures=body.measures, limit=body.limit,
        normalize_arabic=body.normalize_arabic,
        normalize=body.normalize, zwnj=body.zwnj,
    )
    svg = _build_collocation_network_svg(body.node, r.rows)
    fname = f"collocation_network_{cid}_{body.node}_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.svg"
    return _make_response(svg.encode("utf-8"), "image/svg+xml; charset=utf-8", fname)


@router.post("/corpora/{cid}/export/collocations.network.png")
async def export_collocation_network_png(
    cid: str,
    body: ExportCollocationRequest,
    session: AsyncSession = Depends(get_session),
) -> StreamingResponse:
    """Export the collocation network as a PNG raster (1600x1200).

    PNG is good for embedding in Word documents, slides, or social media
    where SVG isn't supported. Requires cairosvg (install: pip install cairosvg).
    """
    if not await session.get(Corpus, cid):
        raise HTTPException(404, "Corpus not found")
    r = await compute_collocations(
        session, cid, body.node, level=body.level, window=body.window,
        min_freq=body.min_freq, measures=body.measures, limit=body.limit,
        normalize_arabic=body.normalize_arabic,
        normalize=body.normalize, zwnj=body.zwnj,
    )
    svg = _build_collocation_network_svg(body.node, r.rows)
    png = _svg_to_png(svg)
    fname = f"collocation_network_{cid}_{body.node}_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.png"
    return _make_response(png, "image/png", fname)


# --------------------------------------------------------------------------- #
# PDF (reportlab) — methods section auto-draft (§8.23)
# --------------------------------------------------------------------------- #


@router.get("/corpora/{cid}/methods.pdf")
async def export_methods_pdf(cid: str, session: AsyncSession = Depends(get_session)) -> StreamingResponse:
    """Auto-draft a methodology paragraph (§8.23) for the corpus's pipeline recipe."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    c = await session.get(Corpus, cid)
    if not c:
        raise HTTPException(404, "Corpus not found")

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=2*cm, rightMargin=2*cm, topMargin=2*cm, bottomMargin=2*cm)
    styles = getSampleStyleSheet()
    h1 = ParagraphStyle("H1", parent=styles["Heading1"], textColor=colors.HexColor("#0B6E4F"))
    body = ParagraphStyle("Body", parent=styles["BodyText"], alignment=TA_LEFT, leading=15)
    recipe = c.pipeline_recipe or {}
    stats = c.stats or {}

    flow = [
        Paragraph("Methods Section (auto-drafted)", h1),
        Spacer(1, 12),
        Paragraph(
            f"The analysis was conducted using <b>CorpusMind</b> v0.1.16. "
            f"The corpus &ldquo;{c.name}&rdquo; ({c.language}) contained "
            f"{stats.get('document_count', 0)} documents, "
            f"{stats.get('token_count', 0)} tokens, and "
            f"{stats.get('type_count', 0)} types. "
            f"Texts were tokenized and annotated using "
            f"<b>{recipe.get('backend', 'spacy')}</b> with the "
            f"<b>{recipe.get('model_name', 'en_core_web_sm')}</b> model "
            f"(version {recipe.get('model_version', 'unknown')}; "
            f"spaCy {recipe.get('spacy_version', 'unknown')}). "
            f"Annotation versions are pinned per corpus for reproducibility.",
            body,
        ),
        Spacer(1, 18),
        Paragraph("Statistical measures", h1),
        Spacer(1, 6),
        Paragraph(
            "Collocation strength was computed using Mutual Information (Church &amp; Hanks, 1990), "
            "T-score, log-likelihood (Dunning, 1993), Dice, LogDice (Rychlý, 2008), chi-square, "
            "and Delta P (Gries, 2013; Ellis, 2007). Keyness was computed using log-likelihood "
            "and chi-square as significance tests, with Log Ratio (Hardie, 2014), %DIFF "
            "(Gabrielatos &amp; Marchi, 2012), Simple Maths (Kilgarriff, 2009), and Odds Ratio "
            "as effect-size measures. Dispersion was computed using Juilland's D and Gries' DP "
            "(Gries, 2008). Standardized type-token ratio (STTR) was computed over 1000-token "
            "chunks. All formulas are documented in <i>docs/METHODOLOGY.md</i>.",
            body,
        ),
        Spacer(1, 18),
        Paragraph("Reproducibility", h1),
        Spacer(1, 6),
        Paragraph(
            "Every analysis result is traceable to the exact annotation version, model, and "
            "formula version that produced it. The pipeline recipe recorded for this corpus is: "
            f"{recipe}.",
            body,
        ),
        Spacer(1, 18),
        Paragraph("AI Usage Disclosure", h1),
        Spacer(1, 6),
        Paragraph(
            "AI assistance was available via the CorpusMind AI Assistant during this analysis. "
            "All statistical results (frequency, collocation, keyness, dispersion, etc.) were "
            "computed by deterministic, pure mathematical functions - the AI model never "
            "computed a statistic. The AI Assistant's role was limited to interpreting "
            "pre-computed results and answering questions about the corpus using a grounded, "
            "citation-enforced protocol. Every AI claim is either backed by a cited tool call "
            "with a stable evidence ID (grounded) or visibly flagged as ungrounded. "
            "AI interpretations are stochastic; re-running the same query may produce different "
            "text. The specific provider, model, and number of AI turns should be reported "
            "in your manuscript's Methods section. The full AI usage audit trail is available "
            "in the engine's conversation persistence layer and can be exported via the "
            "AI Usage Disclosure endpoint.",
            body,
        ),
        Spacer(1, 18),
        Paragraph("Human Verification", h1),
        Spacer(1, 6),
        Paragraph(
            "AI-generated interpretations can be verified, rejected, or edited by the human "
            "researcher. The verification state is recorded in the audit trail alongside each "
            "AI turn. Only interpretations marked as &ldquo;accepted&rdquo; should be cited in "
            "published work.",
            body,
        ),
    ]
    doc.build(flow)
    data = buf.getvalue()
    fname = f"methods_{cid}_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.pdf"
    return _make_response(data, "application/pdf", fname)


# --------------------------------------------------------------------------- #
# Issue 5: Asynchronous export queue
# --------------------------------------------------------------------------- #
# The endpoints below wrap the export_queue subsystem. They coexist with
# the synchronous endpoints above; the frontend can switch to them for
# large exports without breaking any existing callers.


import uuid as _uuid  # noqa: E402

from pydantic import Field as _Field  # noqa: E402

from export_queue import (  # noqa: E402
    get_queue,
)


class EnqueueExportRequest(BaseModel):
    """Request body for ``POST /export/jobs``.

    ``producer`` selects which analysis to run; the rest of the fields are
    passed as keyword args to that producer. The shape mirrors the existing
    synchronous endpoints so the frontend can swap with minimal changes.
    """
    producer: str = _Field(..., description="One of: concordance, frequency, collocations, keyness, keyness_with_reference, ngrams, pos_analysis, dispersion, vocab_profile, readability, document_stats, group_frequency")
    fmt: ExportFormat = _Field("xlsx", pattern="^(xlsx|csv|tsv|txt|json)$")
    sheet_name: str = _Field("Sheet1", max_length=31)
    excel_compatible: bool = True
    # Producer-specific args — validated by the producer, not by Pydantic,
    # because each producer has a different signature.
    args: dict = _Field(default_factory=dict)
    name: str = _Field("export", max_length=120, description="Filename stem")


# v1.2.10: async export queue — NO frontend consumer yet; kept as the API
# contract for the planned export-queue UI (build-or-cut decision deferred).
# See docs/ARCHITECTURE.md "API surface notes" before flagging as dead code.
@router.post("/export/jobs")
async def enqueue_export(body: EnqueueExportRequest) -> dict:
    """Enqueue an export job. Returns immediately with the job ID.

    The client should poll ``GET /export/jobs/{id}`` until ``status`` is
    ``done``, ``failed``, or ``cancelled``, then either:
      - fetch the result inline (if ``inline_download`` is true), or
      - stream it via ``GET /export/jobs/{id}/download``.
    """
    queue = get_queue()
    job_id = f"exp_{_uuid.uuid4().hex[:12]}"
    job = await queue.enqueue(
        job_id=job_id,
        name=body.name,
        fmt=body.fmt,
        sheet_name=body.sheet_name,
        producer_id=body.producer,
        producer_args=body.args,
        excel_compatible=body.excel_compatible,
    )
    return job.to_dict()


@router.get("/export/jobs")
async def list_export_jobs() -> dict:
    """List all export jobs (running + recent history)."""
    return {"jobs": get_queue().list_jobs()}


@router.get("/export/jobs/{job_id}")
async def get_export_job(job_id: str) -> dict:
    """Poll the status of a single export job."""
    job = get_queue().get_job(job_id)
    if job is None:
        raise HTTPException(404, f"Export job '{job_id}' not found")
    return job.to_dict()


@router.get("/export/jobs/{job_id}/download")
async def download_export_job(job_id: str) -> StreamingResponse:
    """Stream the finished bytes of a completed export job.

    Returns 409 if the job is not yet done, 404 if the job ID is unknown.
    """
    job = get_queue().get_job(job_id)
    if job is None:
        raise HTTPException(404, f"Export job '{job_id}' not found")
    if job.status.value != "done":
        raise HTTPException(
            409,
            f"Job '{job_id}' is not done (status: {job.status.value}). "
            f"Wait for status=done before downloading.",
        )
    if job.result_bytes is None:
        raise HTTPException(500, "Job marked done but result_bytes is None")
    return _make_response(job.result_bytes, _media_for_fmt(job.fmt), job.filename)


@router.post("/export/jobs/{job_id}/cancel")
async def cancel_export_job(job_id: str) -> dict:
    """Cancel an in-flight export job. Idempotent."""
    ok = get_queue().cancel(job_id)
    if not ok:
        raise HTTPException(404, f"Export job '{job_id}' not found or already finished")
    return {"job_id": job_id, "cancelled": True}


@router.delete("/export/jobs/{job_id}")
async def delete_export_job(job_id: str) -> dict:
    """Drop a finished job from history (frees memory)."""
    queue = get_queue()
    job = queue.get_job(job_id)
    if job is None:
        raise HTTPException(404, f"Export job '{job_id}' not found")
    if job.status.value not in ("done", "failed", "cancelled"):
        raise HTTPException(409, "Cannot delete an in-flight job - cancel it first")
    # Manually drop it from the queue's internal map.
    queue._jobs.pop(job_id, None)
    if job_id in queue._order:
        queue._order.remove(job_id)
    return {"job_id": job_id, "deleted": True}


def _media_for_fmt(fmt: str) -> str:
    """Map a format extension to its MIME media type."""
    return {
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "csv": "text/csv; charset=utf-8",
        "tsv": "text/tab-separated-values; charset=utf-8",
        "txt": "text/plain; charset=utf-8",
        "json": "application/json; charset=utf-8",
    }.get(fmt, "application/octet-stream")


# --------------------------------------------------------------------------- #
# v2.0.13-rc1 (Workstream C): metadata OUT — sheet export + subcorpus
# membership export. TEI round-trip is deliberately NOT implemented in rc1
# (see docs/METADATA_TEI_ROUNDTRIP_TODO.md) — a half-correct TEI writer would
# be worse than none.
# --------------------------------------------------------------------------- #


async def _metadata_rows(
    session: AsyncSession, cid: str
) -> tuple[list[str], list[list], list[str]]:
    """Build the metadata sheet: document_id, filename, format, encoding,
    tokens, detected_language + every schema field in schema order + custom
    fields sorted. Missing = empty cell (never the string "None").
    ``personal_data`` fields are excluded (D5) unless include_personal."""
    from sqlalchemy import select as _select

    from stats.service import _latest_version_id
    from storage.metadata import ensure_default_schema, personal_data_keys
    from storage.models import Document, Project, Token

    corpus = await session.get(Corpus, cid)
    if corpus is None:
        raise HTTPException(404, "Corpus not found")
    project = (
        await session.get(Project, corpus.project_id)
        if corpus.project_id
        else None
    )
    schema = ensure_default_schema(project) if project is not None else {"version": 1, "fields": []}
    personal = personal_data_keys(schema)

    docs = (
        (await session.execute(_select(Document).where(Document.corpus_id == cid)))
        .scalars()
        .all()
    )
    vid = await _latest_version_id(session, cid)
    tokens_by_doc: dict[str, int] = {}
    if vid:
        rows = (
            await session.execute(
                _select(Token.document_id, func.count(Token.id))
                .where(Token.version_id == vid)
                .group_by(Token.document_id)
            )
        ).all()
        tokens_by_doc = {doc_id: n for doc_id, n in rows}

    schema_fields = [f["key"] for f in schema.get("fields", []) if f["key"] not in personal]
    schema_keys = {f["key"] for f in schema.get("fields", [])}
    custom_keys: set[str] = set()
    for d in docs:
        for k in (d.meta or {}).keys():
            if k not in schema_keys:
                custom_keys.add(k)
    custom_sorted = sorted(custom_keys - set(personal))

    headers = ["document_id", "filename", "format", "encoding", "tokens",
               "detected_language", *schema_fields, *custom_sorted]
    out: list[list] = []
    for d in docs:
        meta = dict(d.meta or {})
        row: list = [
            d.id,
            d.filename,
            d.format,
            d.encoding,
            tokens_by_doc.get(d.id, 0),
            d.detected_language or "",
        ]
        for key in (*schema_fields, *custom_sorted):
            value = meta.get(key)
            row.append("" if value in (None, "") else value)
        out.append(row)
    return headers, out, [f["key"] for f in schema.get("fields", []) if f["key"] in personal]


@router.post("/corpora/{cid}/export/metadata.xlsx")
async def export_metadata_sheet_xlsx(
    cid: str, session: AsyncSession = Depends(get_session)
) -> StreamingResponse:
    """Document metadata sheet, Excel format (v2.0.13-rc1 C1)."""
    return await _metadata_response(cid, "xlsx", session)


@router.post("/corpora/{cid}/export/metadata.csv")
async def export_metadata_sheet_csv(
    cid: str, session: AsyncSession = Depends(get_session)
) -> StreamingResponse:
    """Document metadata sheet, CSV format (v2.0.13-rc1 C1)."""
    return await _metadata_response(cid, "csv", session)


@router.post("/corpora/{cid}/export/metadata.json")
async def export_metadata_sheet_json(
    cid: str, session: AsyncSession = Depends(get_session)
) -> StreamingResponse:
    """Document metadata sheet, JSON format (v2.0.13-rc1 C1)."""
    return await _metadata_response(cid, "json", session)


async def _metadata_response(cid: str, fmt: str, session: AsyncSession) -> StreamingResponse:
    """Shared builder for the metadata sheet routes (C1)."""
    headers, rows, excluded = await _metadata_rows(session, cid)
    data, media_type, ext = _serialize(fmt, "metadata", headers, rows)
    response = _make_response(
        data, media_type, f"metadata-{datetime.now(UTC):%Y%m%d}.{ext}"
    )
    if excluded:
        response.headers["X-Excluded-Personal-Fields"] = ",".join(excluded)
    return response


@router.post("/corpora/{cid}/export/metadata")
async def export_metadata_sheet_fmt(
    cid: str, fmt: Literal["xlsx", "csv", "json"] = Query("xlsx"),
    session: AsyncSession = Depends(get_session),
) -> StreamingResponse:
    """Document metadata sheet with an explicit ``?fmt=`` parameter — the
    same rows as the dotted routes, following the repo's ?fmt= convention."""
    headers, rows, excluded = await _metadata_rows(session, cid)
    data, media_type, ext = _serialize(fmt, "metadata", headers, rows)
    response = _make_response(
        data, media_type, f"metadata-{datetime.now(UTC):%Y%m%d}.{ext}"
    )
    if excluded:
        response.headers["X-Excluded-Personal-Fields"] = ",".join(excluded)
    return response


@router.get("/corpora/{cid}/metadata/datacite")
async def get_metadata_datacite(
    cid: str, session: AsyncSession = Depends(get_session)
) -> dict:
    """DataCite 4.x metadata for the corpus (v2.0.13-rc1 C4).

    Emits the DataCite mandatory properties (creators, titles, publisher,
    publicationYear, resourceType, subjects) derived from live document
    metadata so the existing Zenodo DOI flow (docs/ZENODO_DOI_GUIDE.md) can
    consume the payload. The DOI identifier uses the standard ``:tbd``
    placeholder until Zenodo mints the real one. ``personal_data`` schema
    fields never feed the payload (D5) — authors only become creators when
    the project schema does not mark the ``author`` field as personal.

    Allowlisted read (metadata READ stays on the student allowlist, rule 10).
    """
    from sqlalchemy import select as _select

    from storage.metadata import ensure_default_schema, personal_data_keys
    from storage.models import Document, Project

    corpus = await session.get(Corpus, cid)
    if corpus is None:
        raise HTTPException(404, "Corpus not found")
    project = (
        await session.get(Project, corpus.project_id) if corpus.project_id else None
    )
    schema = (
        ensure_default_schema(project) if project is not None else {"version": 1, "fields": []}
    )
    personal = personal_data_keys(schema)

    metas = (
        (await session.execute(
            _select(Document.meta).where(Document.corpus_id == cid)
        ))
        .scalars()
        .all()
    )

    def _clean(value: object) -> str:
        return str(value).strip() if value is not None else ""

    # creators — distinct author values in document order (skipped when the
    # project schema marks author as personal data, D5).
    authors: list[str] = []
    if "author" not in personal:
        for meta in metas:
            name = _clean((meta or {}).get("author"))
            if name and name not in authors:
                authors.append(name)
    creators = [{"name": a} for a in authors]

    # publicationYear — minimum year found in meta: the integer ``year``
    # field or the leading year of an ISO ``date`` value.
    years: list[int] = []
    for meta in metas:
        meta = meta or {}
        raw_year = meta.get("year")
        if isinstance(raw_year, int) and 1400 <= raw_year <= 2100:
            years.append(raw_year)
        elif isinstance(raw_year, str) and raw_year.strip().isdigit():
            y = int(raw_year.strip())
            if 1400 <= y <= 2100:
                years.append(y)
        date_val = _clean(meta.get("date"))
        m = re.match(r"^(\d{4})", date_val)
        if m and 1400 <= int(m.group(1)) <= 2100:
            years.append(int(m.group(1)))
    publication_year = min(years) if years else None

    # subjects — distinct genre/register values (corpus-level columns plus
    # per-document metadata, excluding personal-data fields).
    subject_values: list[str] = []
    for value in (corpus.genre, _clean(getattr(corpus, "register", None) or "")):
        v = _clean(value)
        if v and v not in subject_values:
            subject_values.append(v)
    for meta in metas:
        for key in ("genre", "register"):
            if key in personal:
                continue
            v = _clean((meta or {}).get(key))
            if v and v not in subject_values:
                subject_values.append(v)
    subjects = [{"subject": v} for v in subject_values]

    datacite: dict = {
        "identifier": {"identifier": ":tbd", "identifierType": "DOI"},
        "creators": creators,
        "titles": [{"title": corpus.name}],
        "publisher": project.name if project is not None else "CorpusMind",
        "publicationYear": publication_year,
        "resourceType": {"resourceTypeGeneral": "Dataset", "resourceType": "Corpus"},
        "subjects": subjects,
    }
    if corpus.language:
        datacite["language"] = corpus.language
    log.info(
        "metadata_datacite_export",
        corpus_id=cid,
        creators=len(creators),
        subjects=len(subjects),
        publication_year=publication_year,
    )
    return {"corpus_id": cid, "datacite": datacite}


@router.post("/corpora/{cid}/export/subcorpus-membership.xlsx")
async def export_subcorpus_membership(
    cid: str, session: AsyncSession = Depends(get_session)
) -> StreamingResponse:
    """One sheet per saved subcorpus listing its documents (C2) — researchers
    need this to document their sampling frames (S1). Sheets carry the
    filter criteria verbatim so membership is reproducible."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from sqlalchemy import select as _select

    from storage.models import Document, Subcorpus

    corpus = await session.get(Corpus, cid)
    if corpus is None:
        raise HTTPException(404, "Corpus not found")
    subs = (
        (await session.execute(
            _select(Subcorpus).where(Subcorpus.corpus_id == cid).order_by(Subcorpus.created_at)
        ))
        .scalars()
        .all()
    )
    docs = (
        (await session.execute(
            _select(Document).where(Document.corpus_id == cid).order_by(Document.filename)
        ))
        .scalars()
        .all()
    )

    wb = Workbook()
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="0B6E4F", end_color="0B6E4F", fill_type="solid")

    def _fill_sheet(ws, headers: list[str], rows: list[list]) -> None:
        ws.append(headers)
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="left", vertical="center")
        for r in rows:
            ws.append(r)

    if not subs:
        ws = wb.active
        ws.title = "subcorpora"
        _fill_sheet(ws, ["message"], [["This corpus has no saved subcorpora."]])
    else:
        used_names: set[str] = set()
        for sc in subs:
            base = re.sub(r"[^\w-]+", "-", sc.name)[:28].strip("-") or "subcorpus"
            name = base
            i = 2
            while name in used_names:
                name = f"{base[:26]}-{i}"
                i += 1
            used_names.add(name)
            ws = wb.create_sheet(title=name)
            criteria = json.dumps(sc.filter_criteria or {}, ensure_ascii=False)
            _fill_sheet(
                ws,
                ["subcorpus_id", "name", "filter_criteria", "document_id", "filename"],
                [
                    [sc.id, sc.name, criteria, d.id, d.filename]
                    for d in _matching_documents(sc, docs)
                ],
            )
        # Summary sheet first.
        ws0 = wb.create_sheet(title="summary", index=0)
        _fill_sheet(
            ws0,
            ["subcorpus", "criteria", "documents"],
            [
                [sc.name, json.dumps(sc.filter_criteria or {}, ensure_ascii=False),
                 sum(1 for _ in _matching_documents(sc, docs))]
                for sc in subs
            ],
        )
    buf = io.BytesIO()
    wb.save(buf)
    return _make_response(
        buf.getvalue(),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "subcorpus-membership.xlsx",
    )


def _matching_documents(sc, docs) -> list:
    """Resolve one subcorpus's criteria against the pre-fetched documents
    (pure-Python mirror of resolve_subcorpus_document_ids' meta matching)."""
    criteria = sc.filter_criteria or {}
    if criteria.get("kind") == "cql":
        return []  # CQL membership is token-level; re-resolve via the API.
    out = []
    for d in docs:
        meta = d.meta or {}
        ok = True
        for key, value in criteria.items():
            if key == "year_min":
                ok = ok and str(meta.get("year", "")) >= str(value)
            elif key == "year_max":
                ok = ok and str(meta.get("year", "")) <= str(value)
            elif key.endswith("_in"):
                base = key[: -len("_in")]
                values = value if isinstance(value, list) else [value]
                ok = ok and str(meta.get(base)) in [str(v) for v in values]
            elif key.endswith("_exists"):
                base = key[: -len("_exists")]
                present = base in meta and meta.get(base) is not None
                ok = ok and (present if value else not present)
            else:
                ok = ok and str(meta.get(key)) == str(value)
            if not ok:
                break
        if ok:
            out.append(d)
    return out
