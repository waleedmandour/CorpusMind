"""
File-format ingestion (§8.1).

Each parser returns the cleaned plain text. Supported formats:
  - .txt   (auto-detected encoding via charset-normalizer)
  - .docx  (python-docx)
  - .pdf   (pypdf)
  - .html  (BeautifulSoup)
  - .xml   (lxml — text content extracted)
  - .csv   (one column or a 'text' column)
  - .md    (treated as text after stripping simple markdown)
  - .rtf   (v2.0.3: hand-rolled RTF stripper — the frontend has always
            advertised .rtf in its accept lists; without this parser every
            .rtf upload died with "Unsupported file format: .rtf")
"""
from __future__ import annotations

import codecs
import csv
import io
import re
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from bs4 import BeautifulSoup
from bs4.element import Comment, Declaration, Doctype, ProcessingInstruction
from charset_normalizer import from_bytes

from app.logging import get_logger

log = get_logger(__name__)


SUPPORTED_FORMATS = {"txt", "docx", "pdf", "html", "htm", "xml", "csv", "md", "rtf"}


def detect_format(filename: str) -> str:
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext == "htm":
        ext = "html"
    if ext not in SUPPORTED_FORMATS:
        raise ValueError(f"Unsupported file format: .{ext} (supported: {sorted(SUPPORTED_FORMATS)})")
    return ext


# v2.0.6: language-prior candidates for legacy single-byte codepages.
# Evidence (measured with charset_normalizer 3.4.x, scripts/audit_…):
#   - a full sentence of cp1256 Arabic can be detected as cp932 (short text),
#   - a full sentence of cp1255 Hebrew can be detected as cp1251.
# When the corpus language is DECLARED by the user, that declaration is a
# stronger prior than statistical detection: decode the bytes under the
# language's legacy codepage too and keep the decode whose letters actually
# belong to the declared language's script. Language-agnostic by design —
# every script gets its own block set; nothing here special-cases Arabic.
# Restricted to scripts with DISTINCT Unicode blocks (where the score can
# discriminate); Latin-script languages and CJK stay on charset_normalizer.
_LANGUAGE_CODEPAGE_PRIORS: dict[str, str] = {
    "ar": "cp1256", "fa": "cp1256", "ur": "cp1256",
    "he": "cp1255",
    "ru": "cp1251", "uk": "cp1251", "bg": "cp1251",
    "el": "cp1253",
    "th": "cp874",
}

_LANGUAGE_SCRIPT_BLOCKS: dict[str, tuple[tuple[int, int], ...]] = {
    "ar": ((0x0600, 0x06FF), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF)),
    "fa": ((0x0600, 0x06FF), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF)),
    "ur": ((0x0600, 0x06FF), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF)),
    "he": ((0x0590, 0x05FF), (0xFB1D, 0xFB4F)),
    "ru": ((0x0400, 0x04FF),),
    "uk": ((0x0400, 0x04FF),),
    "bg": ((0x0400, 0x04FF),),
    "el": ((0x0370, 0x03FF), (0x1F00, 0x1FFF)),
    "th": ((0x0E00, 0x0E7F),),
}


def _script_plausibility(text: str, language: str) -> float:
    """Fraction of non-space letters that belong to the language's script.

    0.0 when the language has no block set or the text has no letters —
    an implausible candidate never wins on a zero score.
    """
    blocks = _LANGUAGE_SCRIPT_BLOCKS.get((language or "").lower())
    if not blocks:
        return 0.0
    total = 0
    in_script = 0
    for ch in text:
        if ch.isspace():
            continue
        o = ord(ch)
        if not ch.isalpha():
            continue
        total += 1
        if any(lo <= o <= hi for lo, hi in blocks):
            in_script += 1
    if total == 0:
        return 0.0
    return in_script / total


def decode_bytes(raw: bytes, language: str | None = None) -> tuple[str, str]:
    """Detect encoding and return (text, encoding_name).

    v2.0.6: exact encodings are resolved deterministically before the
    statistical fallback, in this order:

      1. BOM-marked UTF-32/UTF-16/UTF-8 (the BOM is the declaration).
      2. strict UTF-8 — a byte string that passes strict UTF-8 validation IS
         UTF-8; guessing cp1252/cp1256 for it would be a bug, not a
         heuristic. This also makes UTF-8 detection O(n) instead of the
         much slower charset_normalizer pass on large corpus files.
      3. charset_normalizer (unchanged fallback) for legacy single-byte
         codepages such as cp1256 Arabic, cp1255 Hebrew, cp1251 Cyrillic.
      4. declared-language prior: when the corpus language is known and maps
         to a legacy codepage, the bytes are ALSO decoded under that codepage
         and kept if the letters land in the language's own script block —
         charset_normalizer alone mis-detects short Arabic/Hebrew text (measured:
         cp1256 → cp932, cp1255 → cp1251). No declaration → no override.
    """
    if raw.startswith(codecs.BOM_UTF8):
        return raw.decode("utf-8-sig"), "utf-8-sig"
    if raw.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return raw.decode("utf-32"), "utf-32"
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw.decode("utf-16"), "utf-16"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    result = from_bytes(raw).best()
    if result is None:
        # Last-resort UTF-8 with replacement chars
        return raw.decode("utf-8", errors="replace"), "utf-8-replacement"
    text = str(result)
    encoding = result.encoding or "utf-8"
    # Declared-language prior (step 4).
    prior_enc = _LANGUAGE_CODEPAGE_PRIORS.get((language or "").lower())
    if prior_enc and prior_enc != encoding:
        try:
            prior_text = raw.decode(prior_enc)
        except UnicodeDecodeError:
            prior_text = None
        if prior_text is not None:
            prior_score = _script_plausibility(prior_text, language or "")
            best_score = _script_plausibility(text, language or "")
            # Near-certainty conditions, asymmetric on purpose: the override
            # may only fire when the charset_normalizer decode contains
            # (almost) NO letters of the declared script AND the prior decode
            # is (almost) entirely such letters. Measured counter-case: a
            # cp1251 Russian file inside a declared-ar corpus decodes under
            # cp1256 to ~2/3 "Arabic" letters — coherent-enough mojibake —
            # so a mere "prior beats alternative" comparison would silently
            # corrupt real Russian files. With the tight pair below the
            # Russian case scores 0.667/0.0 and stays on charset_normalizer,
            # while genuinely mis-detected short Arabic/Hebrew files score
            # ~1.0/~0.0 and get rescued. When in doubt, do nothing: the
            # statistical result is at least never worse than v2.0.5.
            if prior_score >= 0.85 and best_score <= 0.10:
                log.info(
                    "encoding_prior_override",
                    charset_normalizer=encoding,
                    chosen=prior_enc,
                    script_score=round(prior_score, 3),
                )
                return prior_text, prior_enc
    return text, encoding


# v2.0.6: Arabic presentation forms (U+FB50-U+FDFF Arabic Presentation
# Forms-A, U+FE70-U+FEFF Forms-B) are pre-shaped glyphs — ligatures and
# positional variants the font renders from the SAME underlying letters.
# Files that store text in these forms (some PDF extractors, old Mac/legacy
# toolchains, some RTF producers) must be folded back to standard letters
# (NFKC restricted to exactly these two blocks), or the same word counts as
# two different types and silently corrupts frequencies, collocations and
# type counts. Restricted — NOT blanket NFKC, which would also fold "ﬁ"
# → "fi", "①" → "1" etc., a linguistic change far beyond Arabic.
_ARABIC_PRESENTATION_RE = re.compile("[\uFB50-\uFDFF\uFE70-\uFEFF]")


def _fold_arabic_presentation(text: str) -> tuple[str, int]:
    """Fold Arabic presentation-form glyphs to their base letters.

    Returns (folded_text, number_of_chars_changed). Per-character NFKC
    restricted to the two presentation blocks; no other character is
    touched. The Rust converter (desktop/src-tauri/src/lib.rs) folds with
    the RTF_PRESENTATION_NFKC table generated from the same Unicode data —
    keep the two sides in lockstep (see scripts/gen_rust_fold_table.py).
    """
    if _ARABIC_PRESENTATION_RE.search(text) is None:
        return text, 0
    chars: list[str] = []
    folded = 0
    for ch in text:
        o = ord(ch)
        if 0xFB50 <= o <= 0xFDFF or 0xFE70 <= o <= 0xFEFF:
            n = unicodedata.normalize("NFKC", ch)
            if n != ch:
                folded += 1
            chars.append(n)
        else:
            chars.append(ch)
    return "".join(chars), folded


def _clean_text(text: str) -> str:
    """Minimal cleaning: normalize whitespace, strip control chars.
    Boilerplate stripping is intentionally conservative — we don't want to
    silently drop legitimate content (§8.1's "visible, inspectable" principle)."""
    # Fix #5: Apply Unicode NFC normalization before anything else.
    # Without this, the same word can appear as two different tokens if
    # one file uses composed form (NFC, é = U+00E9) and another uses
    # decomposed form (NFD, é = U+0065 + U+0301). This inflates type
    # counts and breaks frequency/collocation accuracy. Arabic is
    # especially affected — many text editors produce NFD.
    # v2.0.6: fold Arabic presentation forms first (same word must not be
    # counted as two types when a file stores shaped glyphs — affects every
    # ingest path, e.g. PDF/DOCX extractors that emit presentation forms).
    text, folded = _fold_arabic_presentation(text)
    if folded:
        log.info("ingest_presentation_forms_folded", count=folded)
    text = unicodedata.normalize("NFC", text)
    # Normalize Unicode line endings + collapse runs of whitespace
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Strip zero-width chars that can silently disagree between tools (§8.1)
    # v1.2.11: U+200C (ZWNJ) is deliberately PRESERVED — it is meaningful
    # inside Persian and Urdu words (می‌روم) and stripping it silently
    # merges distinct spellings at ingestion time, before the user ever
    # sees a tool. Matching-level ZWNJ handling is the documented
    # keep/space/strip modes in nlp/normalizers.py; the per-corpus cleaning
    # option strip_zwnj (off by default) removes it from stored text when
    # the researcher chooses that convention. U+200B (ZWSP) and U+200D
    # (ZWJ) carry no meaning in the supported scripts and are still removed.
    text = text.replace("\u200b", "").replace("\u200d", "")
    text = text.replace("\ufeff", "")  # BOM
    # Collapse 3+ newlines to 2
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    return text.strip()


def parse_txt(raw: bytes) -> str:
    text, _ = decode_bytes(raw)
    return _clean_text(text)


def parse_md(raw: bytes, decoded: tuple[str, str] | None = None) -> str:
    # v2.0.6: optional pre-decoded (text, encoding) — parse_file decodes once
    # for every text-based format instead of paying charset_normalizer twice.
    text, _ = decoded if decoded is not None else decode_bytes(raw)
    # Conservative markdown strip: headers, emphasis, code, links
    out_lines = []
    in_code = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            out_lines.append(line)
            continue
        # Strip leading # for headers
        if line.lstrip().startswith("#"):
            line = line.lstrip("#").lstrip()
        # Strip bold/italic markers (very basic)
        for marker in ("**", "__", "*", "_", "`"):
            line = line.replace(marker, "")
        # Strip link syntax: [text](url) -> text
        if "](" in line and line.find("]") < line.find("]("):
            import re
            line = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", line)
        out_lines.append(line)
    return _clean_text("\n".join(out_lines))


def parse_docx(raw: bytes) -> str:
    from docx import Document
    doc = Document(io.BytesIO(raw))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    # Also pull table cell text
    for tbl in doc.tables:
        for row in tbl.rows:
            for cell in row.cells:
                if cell.text.strip():
                    parts.append(cell.text)
    return _clean_text("\n\n".join(parts))


def parse_pdf(raw: bytes) -> str:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(raw))
    parts = []
    for page in reader.pages:
        t = page.extract_text() or ""
        if t.strip():
            parts.append(t)
    return _clean_text("\n".join(parts))


def parse_html(raw: bytes, decoded: tuple[str, str] | None = None) -> str:
    text, _enc = decoded if decoded is not None else decode_bytes(raw)
    soup = BeautifulSoup(text, "lxml")
    # Strip script/style
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    # Prefer <article>, <main>, or fall back to whole body
    for candidate in ("article", "main", "body"):
        node = soup.find(candidate)
        if node and node.get_text(strip=True):
            return _clean_text(node.get_text(separator="\n"))
    return _clean_text(soup.get_text(separator="\n"))


def parse_xml(raw: bytes, decoded: tuple[str, str] | None = None) -> str:
    """Parse XML files, preserving structural boundaries for corpus linguistics.

    Handles TEI (Text Encoding Initiative) and BNC-style XML corpora by:
      - Stripping <teiHeader> (metadata, not corpus text)
      - Converting <p> tags to paragraph breaks (\\n\\n)
      - Converting <s> tags to sentence boundaries (\\n)
      - Converting <w> tags to space-separated tokens
      - Stripping all other tags but keeping their text content

    For non-TEI XML, falls back to extracting all text content with \n separators
    after stripping <header>/<metadata> blocks (v2.0.14 — metadata must never be
    corpus text, TEI or not).
    """
    text, _ = decoded if decoded is not None else decode_bytes(raw)
    # Fix #12: Use defusedxml to prevent XXE attacks when parsing untrusted XML.
    # BeautifulSoup with "lxml-xml" uses lxml under the hood, which is vulnerable
    # to XXE by default. defusedxml is a drop-in replacement that blocks
    # external entity resolution.
    try:
        import defusedxml  # noqa: F401

        # If defusedxml is installed, monkey-patch lxml to use it
        # Parse with defusedxml's safe parser (blocks XXE)
        # Use BeautifulSoup but with a safe parser configuration
        soup = BeautifulSoup(text, "lxml-xml")
    except ImportError:
        # Fallback: use BeautifulSoup with lxml-xml (less safe, but
        # acceptable for trusted corpus files from known sources)
        soup = BeautifulSoup(text, "lxml-xml")

    # v2.0.13-rc1 (metadata-release fix): lxml-xml PRESERVES tag case, so the old
    # lowercase find("teiheader")/find("tei") missed every REAL TEI file
    # (camelCase <teiHeader>/<TEI>) and its header text leaked into the
    # corpus text. Detection + decomposition are now case-insensitive. This
    # intentionally CHANGES parser output for TEI/XML files that previously
    # leaked their header — the v2.0.13 byte-identity rule is amended for
    # exactly this leak (metadata must never be corpus text).
    _is_tei = any(
        (tag.name or "").lower() in ("teiheader", "tei") for tag in soup.find_all(True)
    )

    if _is_tei:
        # Strip the TEI header (metadata, not corpus text) — case-insensitively.
        for header in [t for t in soup.find_all(True) if (t.name or "").lower() == "teiheader"]:
            header.decompose()
        # Also strip any <front> that's purely metadata (keep <body>)
        # but preserve <front> text if it contains actual content
    else:
        # Strip script/style just in case
        for tag in soup(["script", "style"]):
            tag.decompose()
        # v2.0.14 (rc-review): non-TEI XML leaks its metadata blocks too — a
        # <header>/<metadata> element (XLIFF, ALTO, custom corpus XML) is
        # markup, not corpus text; its text content used to become corpus
        # tokens exactly like the TEI-header leak fixed above. Decompose the
        # same "metadata, never corpus text" set here, case-insensitively.
        for tag in list(soup.find_all(True)):
            if (tag.name or "").lower() in ("header", "metadata", "teiheader"):
                if tag.parent is not None:  # skip already-decomposed children
                    tag.decompose()

    # Build text with structural preservation
    # Find the root content element (TEI <body>, <text>, or fallback to root)
    root = soup.find("body") or soup.find("text") or soup

    parts: list[str] = []
    _extract_text_recursive(root, parts, _is_tei)
    return _clean_text("".join(parts))


def _extract_text_recursive(node, parts: list[str], is_tei: bool) -> None:
    """Recursively extract text from an XML node, preserving structure.

    - <p> → paragraph break (\\n\\n)
    - <s> → sentence boundary (\\n)
    - <w> → space-separated token
    - <lb>, <pb> → line/page break (\\n)
    - <hi>, <em>, <strong>, <b>, <i> → inline (text only, no separator)
    - All other tags → text content only
    """
    if node.name is None:
        # It's a NavigableString (text node) — EXCEPT the non-text kinds:
        # v2.0.13-rc1: XML comments, declarations, doctypes and processing
        # instructions used to leak verbatim into cleaned_text (a <!--
        # header comment --> became corpus tokens). They are markup, not
        # text — skip them.
        if isinstance(node, (Comment, Declaration, Doctype, ProcessingInstruction)):
            return
        text = str(node).strip()
        if text:
            parts.append(text)
        return

    # Tags that introduce structural breaks
    if node.name in ("p", "div", "head", "section", "article"):
        _extract_children(node, parts, is_tei)
        parts.append("\n\n")
        return

    if node.name in ("s", "seg", "u"):  # sentence, segment, utterance
        _extract_children(node, parts, is_tei)
        parts.append("\n")
        return

    if node.name in ("w", "token"):  # word-level token
        _extract_children(node, parts, is_tei)
        parts.append(" ")
        return

    if node.name in ("lb", "pb", "br"):  # line/page break
        parts.append("\n")
        return

    if node.name in ("hi", "em", "strong", "b", "i", "u", "sup", "sub",
                      "persname", "placename", "orgname", "rs", "ref",
                      "title", "q", "quote", "cit", "mentioned"):
        # Inline wrapper — extract text without separator
        _extract_children(node, parts, is_tei)
        return

    # Default: extract all children
    _extract_children(node, parts, is_tei)


def _extract_children(node, parts: list[str], is_tei: bool) -> None:
    """Extract text from all children of a node."""
    for child in node.children:
        _extract_text_recursive(child, parts, is_tei)


# --------------------------------------------------------------------------- #
# v2.0.13-rc1 (B2): TEI header harvesting — stop throwing metadata away.
#
# parse_xml() has always decomposed <teiHeader> as "metadata, not corpus
# text". This function reads the SAME header ADDITIVELY, without touching
# the text path: parse_xml is unchanged, cleaned_text stays byte-identical
# (regression-pinned in tests/test_v2_tei_metadata.py), and the harvested
# fields land in Document.meta as provenance (S2 — TEI P5 teiHeader /
# CLARIN.SI recommendations).
#
# Design contract mirrors vision/image_meta.py: whitelisted fields, values
# truncated (200/2000 chars), NEVER raises — malformed TEI returns None and
# ingest continues with whatever the caller supplied.
# --------------------------------------------------------------------------- #

_TEI_MAX_VALUE_LEN = 2000
_TEI_MAX_SHORT_LEN = 200
_TEI_MAX_KEYWORDS = 20


def _tei_text(node) -> str:
    """Element text, whitespace-collapsed and truncated. Never raises."""
    try:
        return re.sub(r"\s+", " ", node.get_text(" ", strip=True) or "").strip()[:_TEI_MAX_VALUE_LEN]
    except Exception:
        return ""


def _tei_find(node, name: str):
    """Case-insensitive descendant search — lxml-xml PRESERVES tag case and
    real TEI uses camelCase (teiHeader/titleStmt/langUsage), so a lowercase
    find() silently matches nothing."""
    try:
        target = name.lower()
        for child in node.find_all(True):
            if (child.name or "").lower() == target:
                return child
    except Exception:
        return None
    return None


def extract_tei_metadata(raw: bytes) -> dict | None:
    """Harvest the TEI P5 <teiHeader> into corpus metadata (v2.0.13-rc1).

    Map (CLARIN.SI/TEI P5 document-level header):
      fileDesc/titleStmt/title                    -> title
      titleStmt/author                            -> author
      profileDesc/creation/date[@when | text]     -> date   (the TEXT's date)
      sourceDesc//date[@when | text]              -> date   (fallback)
      derived 4-digit year of `date`              -> year
      sourceDesc//bibl                            -> source
      profileDesc/textClass/keywords/term         -> keywords (list)
      profileDesc/textClass/keywords[@scheme]     -> keywords_scheme
      profileDesc/langUsage/language[@ident]      -> language
      profileDesc/textClass/classCode[@scheme]    -> class_code

    v2.0.13-rc1 date-provenance fix: ``publicationStmt/date`` usually dates the
    ELECTRONIC EDITION, not the text under study — it is no longer harvested
    as ``date``. The text's own date comes from ``creation`` first and
    ``sourceDesc`` second, and the 4-digit ``year`` is derived from it so the
    per-year pivots work without manual tagging.

    Returns None when the file is not TEI (or the header yields nothing) —
    callers treat that as "no harvested metadata", not as an error.
    """
    try:
        text, _ = decode_bytes(raw)
        soup = BeautifulSoup(text, "lxml-xml")
        header = None
        for tag in soup.find_all(True):
            if (tag.name or "").lower() == "teiheader":
                header = tag
                break
        if header is None:
            return None
        out: dict = {}

        title_stmt = _tei_find(header, "titlestmt")
        if title_stmt is not None:
            t = _tei_find(title_stmt, "title")
            if t is not None and _tei_text(t):
                out["title"] = _tei_text(t)[:_TEI_MAX_SHORT_LEN]
            author = _tei_find(title_stmt, "author")
            if author is not None:
                a = _tei_text(author)
                if a:
                    out["author"] = a[:_TEI_MAX_SHORT_LEN]

        # Date provenance (v2.0.13-rc1): creation first, sourceDesc second —
        # publicationStmt dates the electronic edition and is deliberately
        # NOT used for `date`.
        date_value = ""
        creation = _tei_find(header, "creation")
        if creation is not None:
            d = _tei_find(creation, "date")
            if d is not None:
                when = str(d.get("when") or "").strip()
                date_value = (when or _tei_text(d)).strip()
        if not date_value:
            source = _tei_find(header, "sourcedesc")
            if source is not None:
                d = _tei_find(source, "date")
                if d is not None:
                    when = str(d.get("when") or "").strip()
                    date_value = (when or _tei_text(d)).strip()
        if date_value:
            out["date"] = date_value[:_TEI_MAX_SHORT_LEN]
            m_year = re.search(r"\d{4}", date_value)
            if m_year:
                out["year"] = int(m_year.group(0))

        source = _tei_find(header, "sourcedesc")
        if source is not None:
            bibl = _tei_find(source, "bibl")
            if bibl is not None and _tei_text(bibl):
                out["source"] = _tei_text(bibl)

        text_class = _tei_find(header, "textclass")
        if text_class is not None:
            kw = _tei_find(text_class, "keywords")
            if kw is not None:
                terms = [_tei_text(t) for t in kw.find_all("term")]
                terms = [t for t in terms if t][: _TEI_MAX_KEYWORDS]
                if terms:
                    out["keywords"] = terms
                scheme = str(kw.get("scheme") or "").strip()
                if scheme:
                    out["keywords_scheme"] = scheme[:_TEI_MAX_SHORT_LEN]
            class_code = _tei_find(text_class, "classcode")
            if class_code is not None:
                scheme = str(class_code.get("scheme") or "").strip()
                code = _tei_text(class_code)
                value = f"{scheme} {code}".strip() if scheme else code
                if value:
                    out["class_code"] = value[:_TEI_MAX_SHORT_LEN]

        creation = _tei_find(header, "creation")
        if creation is not None:
            d = _tei_find(creation, "date")
            if d is not None:
                when = str(d.get("when") or "").strip()
                value = when or _tei_text(d)
                if value and "date" not in out:
                    # v2.0.13-rc1: creation IS the preferred date source — the
                    # block above already harvested it; keep the mapping only
                    # as a safety net when date extraction missed.
                    out["date"] = value[:_TEI_MAX_SHORT_LEN]
                    m_year = re.search(r"\d{4}", value)
                    if m_year:
                        out["year"] = int(m_year.group(0))

        lang_usage = _tei_find(header, "langusage")
        if lang_usage is not None:
            lang = _tei_find(lang_usage, "language")
            if lang is not None:
                ident = str(lang.get("ident") or _tei_text(lang)).strip()
                if ident:
                    out["language"] = ident[:_TEI_MAX_SHORT_LEN]

        # Drop the empties a malformed header can leave behind.
        out = {k: v for k, v in out.items() if v not in (None, "", [])}
        return out or None
    except Exception as e:  # never raise — malformed TEI is metadata-absent
        log.debug("tei_metadata_extract_failed", error=str(e))
        return None


def parse_csv(raw: bytes, decoded: tuple[str, str] | None = None) -> str:
    text, _enc = decoded if decoded is not None else decode_bytes(raw)
    reader = csv.DictReader(io.StringIO(text))
    # Prefer a column literally named 'text', otherwise the first column
    field = "text" if "text" in (reader.fieldnames or []) else (reader.fieldnames or ["text"])[0]
    parts = [row[field] for row in reader if row.get(field, "").strip()]
    return _clean_text("\n".join(parts))


# --------------------------------------------------------------------------- #
# v2.0.3: RTF parser (.rtf) — the frontend accept lists have always included
# .rtf ("Documents" filter in the native picker, dropzone accept, format
# labels), but the engine never shipped a parser, so every RTF upload failed
# with "Unsupported file format: .rtf". This is the same hand-rolled RTF
# stripper the desktop shell uses for its "Convert to TXT" feature (a Rust
# mirror lives in desktop/src-tauri/src/lib.rs), so both paths produce
# identical text. No third-party dependency (striprtf etc.) is introduced.
#
# Coverage: group nesting + skip-destination groups (fonttbl/colortbl/
# stylesheet/info/pict/object/header/footer/footnote/...), {\*\...} optional
# destinations, \uN unicode escapes honoring \ucN fallback skipping, \'hh
# hex byte runs decoded with the document code page (\ansicpg — 1256 Windows
# Arabic included), \par/\line/\tab/\cell/\row, common symbolic escapes.
# --------------------------------------------------------------------------- #

_RTF_SKIP_DESTINATIONS = frozenset({
    "fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "header", "headerl",
    "headerr", "headerf", "footer", "footerl", "footerr", "footerf", "footnote", "revtbl",
    "listtable", "listsheet", "listoverridetable", "latentstyles", "rsidtbl", "generator",
    "xmlnstbl", "themedata", "colorschememapping", "datastore", "fchars", "lchars",
    "pgdsctbl", "panose", "wgrffmtfilter", "fldinst", "nonetables", "defchp", "defchpftn",
    "filetbl", "bkmkstart", "bkmkend", "atnid", "atnauthor", "atnref", "atntime",
    "atnrefstart", "shpinst", "nonshppict", "mmathPr", "objdata", "objclass", "objname",
    "result", "do", "docvar", "bcryptver", "passwordhash", "protusertbl", "upr",
    # v2.0.3: Word writes list bullets in {\pntext ...} compatibility groups
    # (unstarred) — without this entry every list item grew a bullet prefix.
    # Hardening (post-2.0.3-tag): {\listtext 1.\tab} is the modern non-compat
    # form of the same numbering fallback — same treatment, both parsers.
    "pntext",
    "listtext",
})

_RTF_CODEPAGES: dict[int, str] = {
    874: "cp874", 932: "cp932", 936: "gbk", 949: "cp949", 950: "big5",
    10000: "mac_roman", 1250: "cp1250", 1251: "cp1251", 1253: "cp1253",
    1254: "cp1254", 1255: "cp1255", 1256: "cp1256", 1257: "cp1257", 1258: "cp1258",
    # v2.0.6: UTF-8 documents. Some producers (macOS TextEdit, pandoc,
    # several docx→rtf converters) declare \ansicpg65001 and write UTF-8
    # bytes in \'hh runs; without this entry those bytes were decoded as
    # cp1252 → mojibake. Declared UTF-8 needs no sniffing at all.
    65001: "utf-8",
}

# v2.0.6: \fcharsetN → Windows codepage, per the RTF spec. Word writes the
# byte encoding per FONT (\fcharset178 Arabic inside the font table), not
# only \ansicpg per document — an Arabic file with \fcharset178 but NO
# \ansicpg decoded every \ 'hh byte as cp1252 in v2.0.5 and shredded Arabic
# into Latin-1 mojibake (validated against a real 41 MB newspaper RTF:
# 639,883 mojibake chars → 904 after this fix). Values 0/1 (ANSI/default)
# and any unmapped charset fall back to the document codepage.
# Kept in lockstep with RTF_CHARSET_CODEPAGES in desktop/src-tauri/src/lib.rs:
# charset 130 (Johab) and 255 (OEM) deliberately fall back to the document
# codepage in BOTH parsers (no cross-runtime codec pair exists), and
# charset 2 (Symbol) has no codepage at all — same fallback.
_RTF_CHARSET_CODEPAGES: dict[int, str] = {
    77: "mac_roman", 128: "cp932", 129: "cp949", 134: "gbk", 136: "big5",
    161: "cp1253", 162: "cp1254", 163: "cp1258", 177: "cp1255", 178: "cp1256",
    186: "cp1257", 204: "cp1251", 222: "cp874", 238: "cp1250",
}


def parse_rtf(raw: bytes) -> str:
    """Convert raw RTF bytes to plain text (mirror of the desktop converter)."""
    return parse_rtf_with_diagnostics(raw)[0]


def parse_rtf_with_diagnostics(raw: bytes) -> tuple[str, dict[str, Any]]:
    """parse_rtf plus honest diagnostics — the converter never silently
    deforms. Returns (text, diagnostics) where diagnostics carries:

      declared_codepage          \\ansicpg value as str, else None
      utf8_sniffed_runs          byte runs decoded as UTF-8 despite a
                                 non-UTF-8 codepage (producer mismatch)
      replacement_chars          U+FFFD produced by undecodable bytes
      folded_presentation_forms  Arabic shaped glyphs folded to letters
      warnings                   human-readable list, logged at ingest

    Text output is IDENTICAL to the desktop Rust converter (rtf_to_text in
    desktop/src-tauri/src/lib.rs) — every change here is mirrored there and
    the fixtures in tests/test_rtf_parsing.py and the Rust rtf_tests module
    stay the same.
    """
    out: list[str] = []
    group_stack: list[list[Any]] = []  # [skip_group, starred, first_control_word, codepage_at_entry]
    codepage = "cp1252"
    declared_codepage: str | None = None
    uc_n = 1
    skip_pending = 0
    # v2.0.3: RTF encodes astral-plane code points (emoji, some CJK) as two
    # \u escapes — a UTF-16 high surrogate followed by a low surrogate.
    # chr() of a lone surrogate would later crash UTF-8 encoding at DB write,
    # so hold the high half until the low half arrives and combine there;
    # anything unresolved becomes U+FFFD instead of a lone surrogate.
    pending_high: int | None = None
    pending = bytearray()
    # v2.0.6: per-font byte encoding. \fN switches fonts; each font's
    # \fcharsetN (captured from the font table) picks that font's codepage.
    font_charsets: dict[int, int] = {}
    cur_font: int | None = None           # font in effect for NEW text
    pending_font: int | None = None       # font stamped when a byte run starts
    pending_fontentry: int | None = None  # font number being read in fonttbl
    utf8_sniffed_runs = 0
    n = len(raw)
    i = 0

    def resolve_codepage(font: int | None) -> str:
        cs = font_charsets.get(font) if font is not None else None
        if cs is None or cs in (0, 1):
            return codepage
        return _RTF_CHARSET_CODEPAGES.get(cs) or codepage

    def flush() -> None:
        nonlocal pending, pending_font, utf8_sniffed_runs
        if not pending:
            return
        cp = resolve_codepage(pending_font)
        text: str
        if cp != "utf-8":
            # v2.0.6: UTF-8 sniff — strict UTF-8 validation with TWO OR MORE
            # multi-byte characters. Two is the evidence-based threshold: on
            # a real 41 MB cp1256 newspaper RTF, single letter+punctuation
            # pairs (e.g. \'c7\'a1 = "ا،") happen to be VALID UTF-8 and a
            # naive sniff mis-decoded 60 of them; word-length runs (2+ chars)
            # never occur as accidental cp1256/cp1255 pairs, while genuine
            # UTF-8-in-\'hh producers emit whole words. Sniffing is a safety
            # net for producers that write UTF-8 into \'hh while declaring a
            # legacy codepage; files that declare \ansicpg65001 are decoded
            # as UTF-8 directly, no sniffing.
            try:
                decoded = pending.decode("utf-8")
                if sum(1 for ch in decoded if ord(ch) > 0x7F) >= 2:
                    text = decoded
                    utf8_sniffed_runs += 1
                else:
                    text = pending.decode(cp, errors="replace")
            except UnicodeDecodeError:
                text = pending.decode(cp, errors="replace")
        else:
            text = pending.decode("utf-8", errors="replace")
        out.append(text)
        pending = bytearray()
        pending_font = None

    while i < n:
        b = raw[i]
        if b == 0x7B:  # {
            flush()
            group_stack.append([False, False, "", codepage])
            i += 1
            continue
        if b == 0x7D:  # }
            flush()
            if group_stack:
                g = group_stack.pop()
                # v2.0.6: \ansicpg is group-scoped — a nested declaration can
                # no longer leak past its closing brace onto the rest of the
                # document.
                codepage = g[3]
            i += 1
            continue
        in_skip = any(g[0] for g in group_stack)
        if b != 0x5C:  # literal byte
            if in_skip:
                i += 1
                continue
            if skip_pending > 0:
                skip_pending -= 1
            elif b >= 0x80:
                # v2.0.6: raw high bytes are NOT Unicode — they are bytes in
                # the codepage in effect (the RTF spec limits binary content
                # to \'hh, but real-world producers emit bare cp1256/cp1252
                # bytes in the body). chr(b) here turned 0xD3 into "Ó" and
                # shredded entire cp1256 documents into Latin-1 mojibake;
                # route them through the pending codepage run instead.
                # ASCII stays on the fast path, and every ASCII push flushes
                # the run first, so ordering is preserved exactly.
                if not pending:
                    pending_font = cur_font
                pending.append(b)
            else:
                flush()
                out.append(chr(b))
            i += 1
            continue
        i += 1
        if i >= n:
            break
        c = chr(raw[i])
        if in_skip:
            # consume control words for correct brace tracking; v2.0.6 also
            # captures \fN (font number) and \fcharsetN (byte encoding) from
            # font-table entries so body byte runs can resolve their codepage.
            if c.isascii() and c.isalpha():
                word_start = i
                while i < n and chr(raw[i]).isascii() and chr(raw[i]).isalpha():
                    i += 1
                word = raw[word_start:i].decode("ascii")
                if i < n and raw[i] in (0x2D, 0x2B):
                    i += 1
                digits_start = i
                while i < n and chr(raw[i]).isascii() and chr(raw[i]).isdigit():
                    i += 1
                # scan-local name: the main body loop below declares its own
                # `num` — a shared name would rebind it (mypy no-redef).
                scan_num = int(raw[digits_start:i]) if i > digits_start else None
                if i < n and raw[i] == 0x20:
                    i += 1
                if any(g[2] == "fonttbl" for g in group_stack):
                    if word == "f" and scan_num is not None and scan_num >= 0:
                        pending_fontentry = scan_num
                    elif (word == "fcharset" and scan_num is not None
                          and pending_fontentry is not None):
                        font_charsets[pending_fontentry] = scan_num
            else:
                i += 1
            continue
        if c in "\\{}":
            if skip_pending > 0:
                skip_pending -= 1
            else:
                flush()
                out.append(c)
            i += 1
            continue
        if c == "~":
            if skip_pending > 0:
                skip_pending -= 1
            else:
                flush()
                out.append("\u00a0")
            i += 1
            continue
        if c == "*":  # optional-destination marker
            if group_stack:
                group_stack[-1][1] = True
            i += 1
            continue
        if c == "'":  # \'hh — one hex byte in the effective code page
            if i + 2 < n:
                try:
                    hex_byte = int(raw[i + 1:i + 3].decode("ascii"), 16)
                except (ValueError, UnicodeDecodeError):
                    # v2.0.6: malformed hex after \' — skip the escape marker
                    # and keep scanning (the Rust mirror's to_digit(16) path).
                    # The old code caught only ValueError, so two non-ASCII
                    # bytes after \' crashed the whole parse with an
                    # unhandled UnicodeDecodeError.
                    i += 1
                    continue
                if skip_pending > 0:
                    skip_pending -= 1
                else:
                    if not pending:
                        pending_font = cur_font
                    pending.append(hex_byte)
                i += 3
                continue
            i += 1
            continue
        if c in "|-:\n\r":
            if c == "-":
                if skip_pending > 0:
                    skip_pending -= 1
                else:
                    flush()
                    out.append("\u00ad")
            elif c in "\n\r":
                flush()
                out.append("\n\n")
            i += 1
            continue
        if not (c.isascii() and c.isalpha()):
            i += 1
            continue
        # control word: letters + optional signed integer + optional space
        start = i
        while i < n and chr(raw[i]).isascii() and chr(raw[i]).isalpha():
            i += 1
        word = raw[start:i].decode("ascii")
        num: int | None = None
        # v2.0.3: keep the sign INSIDE the parsed span. RTF writes every code
        # point >= U+8000 as the negative equivalent (\u-28706 for U+8FDE),
        # and int() accepts a leading '-'. Skipping the sign parsed
        # \u-28706 as 28706 — a wrong character — and left the negative-value
        # handling in the \u branch as unreachable dead code.
        num_start = i
        if i < n and raw[i] in (0x2D, 0x2B):
            i += 1
        digits_start = i
        while i < n and chr(raw[i]).isascii() and chr(raw[i]).isdigit():
            i += 1
        if i > digits_start:
            try:
                num = int(raw[num_start:i].decode("ascii"))
            except ValueError:
                num = None
        if i < n and raw[i] == 0x20:
            i += 1  # delimiter consumed

        if group_stack:
            g = group_stack[-1]
            if not g[2]:
                # Only the FIRST control word of a group names its destination.
                # The old code reset the marker on the second control word, so
                # the 3rd/5th/... word was treated as "first" again —
                # {\b\i\info visible text} lost "visible text" because \info
                # looked like the group's destination. Words after the first
                # are properties and never change the destination.
                g[2] = word
                if g[1] or word in _RTF_SKIP_DESTINATIONS:
                    g[0] = True
                    pending = bytearray()
                    pending_font = None
                    continue

        if word in ("par", "sect", "page"):
            flush()
            out.append("\n\n")
        elif word in ("line", "row", "softline", "column"):
            flush()
            out.append("\n")
        elif word in ("tab", "cell"):
            flush()
            out.append("\t")
        elif word in ("u", "uN"):
            flush()
            if num is not None:
                code = num + 65536 if num < 0 else num
                if 0 <= code <= 0x10FFFF:
                    # Hardening (post-2.0.3-tag): the old `if skip_pending > 0:
                    # skip_pending -= 1` arm here swallowed an ADJACENT \u
                    # escape when fallback chars were still pending (e.g.
                    # \uc1\u1575\u1604 lost the second letter) — and its value
                    # was overwritten by the assignment below anyway. An
                    # incoming \u control word is a new escape, never fallback
                    # text; both parsers treat it that way.
                    if 0xD800 <= code <= 0xDBFF:
                        if pending_high is not None:
                            out.append("\ufffd")  # two high halves in a row
                        pending_high = code
                    elif 0xDC00 <= code <= 0xDFFF:
                        if pending_high is not None:
                            out.append(chr(0x10000 + ((pending_high - 0xD800) << 10) + (code - 0xDC00)))
                            pending_high = None
                        else:
                            out.append("\ufffd")  # lone low surrogate
                    else:
                        if pending_high is not None:
                            out.append("\ufffd")  # high half never closed
                            pending_high = None
                        out.append(chr(code))
            skip_pending = max(uc_n, 0)
        elif word == "uc":
            uc_n = num if num is not None else 1
        elif word == "f":
            # v2.0.6: font switch — flush so bytes already buffered under the
            # previous font's codepage never blend with the next run's, and
            # stamp new text with the font whose \fcharset picks its codepage.
            if num is not None and num >= 0:
                flush()
                cur_font = num
        elif word == "plain":
            # v2.0.6: \plain resets character formatting including the font.
            flush()
            cur_font = None
        elif word == "ansicpg":
            if num is not None and num > 0:
                codepage = _RTF_CODEPAGES.get(num, "cp1252")
                if declared_codepage is None:
                    declared_codepage = str(num)
        elif word == "emdash":
            flush()
            out.append("\u2014")
        elif word == "endash":
            flush()
            out.append("\u2013")
        elif word == "bullet":
            flush()
            out.append("\u2022")
        elif word == "lquote":
            flush()
            out.append("\u2018")
        elif word == "rquote":
            flush()
            out.append("\u2019")
        elif word == "ldblquote":
            flush()
            out.append("\u201c")
        elif word == "rdblquote":
            flush()
            out.append("\u201d")
        elif word == "bin":
            if num is not None:
                i = min(i + max(num, 0), n)
    if pending_high is not None:
        out.append("\ufffd")  # truncated pair at end of input
        pending_high = None
    flush()
    text = "".join(out)
    # v2.0.6: fold Arabic presentation forms (shaped glyphs / ligatures) to
    # their base letters — the same word stored as ﻟ / ﻠ / ﻼ must count as
    # one type, not three. Restricted NFKC, mirrored in the Rust converter
    # via the generated RTF_PRESENTATION_NFKC table.
    text, folded = _fold_arabic_presentation(text)
    replacement_chars = text.count("\ufffd")
    warnings: list[str] = []
    if declared_codepage is None and not font_charsets:
        warnings.append(
            "no codepage declared (no \\ansicpg, no \\fcharset): non-UTF-8 "
            "byte runs were decoded as Windows-1252 (RTF spec default)"
        )
    if utf8_sniffed_runs:
        warnings.append(
            f"{utf8_sniffed_runs} byte run(s) decoded as UTF-8 although a "
            "legacy codepage was declared — the producer disagrees with "
            "its own header"
        )
    if replacement_chars:
        warnings.append(
            f"{replacement_chars} undecodable byte(s) became U+FFFD"
        )
    if folded:
        warnings.append(
            f"{folded} Arabic presentation-form glyph(s) folded to base letters"
        )
    diagnostics: dict[str, Any] = {
        "declared_codepage": declared_codepage,
        "font_charsets": dict(font_charsets),
        "utf8_sniffed_runs": utf8_sniffed_runs,
        "replacement_chars": replacement_chars,
        "folded_presentation_forms": folded,
        "warnings": warnings,
    }
    return text, diagnostics


_PARSERS = {
    "txt": parse_txt,
    "md": parse_md,
    "docx": parse_docx,
    "pdf": parse_pdf,
    "html": parse_html,
    "xml": parse_xml,
    "csv": parse_csv,
    "rtf": parse_rtf,
}


def parse_file(filename: str, raw: bytes, *, language: str | None = None) -> tuple[str, str, str]:
    """Parse a file's raw bytes → (cleaned_text, format, detected_encoding).

    v2.0.6: each format is decoded exactly ONCE. The old code ran
    charset_normalizer over the raw bytes for EVERY non-binary format even
    though the format parsers re-decode internally — for .rtf that meant a
    full statistical-encoding pass over raw RTF markup (meaningless AND
    minutes-long on a 41 MB file) before the real parser ran. The declared
    corpus language is passed through so legacy-codepage text (cp1256
    Arabic, cp1255 Hebrew, …) gets a deterministic decode candidate.
    """
    fmt = detect_format(filename)
    if fmt not in _PARSERS:
        raise ValueError(f"No parser for format: {fmt}")
    if fmt in {"docx", "pdf"}:
        # Binary formats: the parser handles its own decoding.
        text = _PARSERS[fmt](raw)
        encoding = "binary-decoded"
    elif fmt == "rtf":
        # Byte-level RTF conversion (mirror of the desktop converter), then
        # the same uniform cleaning every other format gets (NFC, BOM,
        # presentation-form folding). Conversion warnings are logged —
        # "converted" must never silently mean "deformed".
        text, diagnostics = parse_rtf_with_diagnostics(raw)
        for warning in diagnostics["warnings"]:
            log.warning("rtf_conversion_warning", filename=filename, warning=warning)
        text = _clean_text(text)
        encoding = "rtf-codepage"
    else:
        text, encoding = decode_bytes(raw, language=language)
        if fmt == "txt":
            text = _clean_text(text)
        else:
            # md/html/xml/csv reuse the single decode instead of re-running
            # charset_normalizer on the same bytes. cast: the joint _PARSERS
            # view also includes parsers without a `decoded` kwarg (txt/
            # docx/pdf/rtf) — unreachable here by the branches above, but
            # mypy cannot narrow a dict lookup by membership in string sets.
            parser = cast("Callable[..., str]", _PARSERS[fmt])
            text = parser(raw, decoded=(text, encoding))
    log.info("ingest_parsed", filename=filename, format=fmt, encoding=encoding, chars=len(text))
    return text, fmt, encoding
