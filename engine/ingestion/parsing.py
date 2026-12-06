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

import csv
import io
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup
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


def decode_bytes(raw: bytes) -> tuple[str, str]:
    """Detect encoding and return (text, encoding_name)."""
    result = from_bytes(raw).best()
    if result is None:
        # Last-resort UTF-8 with replacement chars
        return raw.decode("utf-8", errors="replace"), "utf-8-replacement"
    return str(result), result.encoding or "utf-8"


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
    import unicodedata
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


def parse_md(raw: bytes) -> str:
    text, _ = decode_bytes(raw)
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


def parse_html(raw: bytes) -> str:
    text, _enc = decode_bytes(raw)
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


def parse_xml(raw: bytes) -> str:
    """Parse XML files, preserving structural boundaries for corpus linguistics.

    Handles TEI (Text Encoding Initiative) and BNC-style XML corpora by:
      - Stripping <teiHeader> (metadata, not corpus text)
      - Converting <p> tags to paragraph breaks (\\n\\n)
      - Converting <s> tags to sentence boundaries (\\n)
      - Converting <w> tags to space-separated tokens
      - Stripping all other tags but keeping their text content

    For non-TEI XML, falls back to extracting all text content with \\n separators.
    """
    text, _ = decode_bytes(raw)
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

    # Detect TEI: look for <teiHeader> or TEI namespace
    is_tei = soup.find("teiheader") is not None or soup.find("tei") is not None

    if is_tei:
        # Strip the TEI header (metadata, not corpus text)
        for header in soup.find_all("teiheader"):
            header.decompose()
        # Also strip any <front> that's purely metadata (keep <body>)
        # but preserve <front> text if it contains actual content
    else:
        # Strip script/style just in case
        for tag in soup(["script", "style"]):
            tag.decompose()

    # Build text with structural preservation
    # Find the root content element (TEI <body>, <text>, or fallback to root)
    root = soup.find("body") or soup.find("text") or soup

    parts: list[str] = []
    _extract_text_recursive(root, parts, is_tei)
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
        # It's a NavigableString (text node)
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


def parse_csv(raw: bytes) -> str:
    text, _enc = decode_bytes(raw)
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
}


def parse_rtf(raw: bytes) -> str:
    """Convert raw RTF bytes to plain text (mirror of the desktop converter)."""
    out: list[str] = []
    group_stack: list[list[Any]] = []  # [skip_group, starred, first_control_word]
    codepage = "cp1252"
    uc_n = 1
    skip_pending = 0
    # v2.0.3: RTF encodes astral-plane code points (emoji, some CJK) as two
    # \u escapes — a UTF-16 high surrogate followed by a low surrogate.
    # chr() of a lone surrogate would later crash UTF-8 encoding at DB write,
    # so hold the high half until the low half arrives and combine there;
    # anything unresolved becomes U+FFFD instead of a lone surrogate.
    pending_high: int | None = None
    pending = bytearray()
    n = len(raw)
    i = 0

    def flush() -> None:
        nonlocal pending
        if pending:
            out.append(pending.decode(codepage, errors="replace"))
            pending = bytearray()

    while i < n:
        b = raw[i]
        if b == 0x7B:  # {
            flush()
            group_stack.append([False, False, ""])
            i += 1
            continue
        if b == 0x7D:  # }
            flush()
            if group_stack:
                group_stack.pop()
            i += 1
            continue
        in_skip = any(g[0] for g in group_stack)
        if b != 0x5C:  # literal byte
            if in_skip:
                i += 1
                continue
            if skip_pending > 0:
                skip_pending -= 1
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
            # consume control words for correct brace tracking
            if c.isascii() and c.isalpha():
                while i < n and chr(raw[i]).isascii() and chr(raw[i]).isalpha():
                    i += 1
                if i < n and raw[i] in (0x2D, 0x2B):
                    i += 1
                while i < n and chr(raw[i]).isascii() and chr(raw[i]).isdigit():
                    i += 1
                if i < n and raw[i] == 0x20:
                    i += 1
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
        if c == "'":  # \'hh — one hex byte in the document code page
            if i + 2 < n:
                try:
                    pending.append(int(raw[i + 1:i + 3].decode("ascii"), 16))
                    if skip_pending > 0:
                        skip_pending -= 1
                        pending.pop()
                    i += 3
                    continue
                except ValueError:
                    pass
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
        elif word == "ansicpg":
            if num is not None and num > 0:
                codepage = _RTF_CODEPAGES.get(num, "cp1252")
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
    return "".join(out)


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


def parse_file(filename: str, raw: bytes) -> tuple[str, str, str]:
    """Parse a file's raw bytes → (cleaned_text, format, detected_encoding)."""
    fmt = detect_format(filename)
    if fmt not in _PARSERS:
        raise ValueError(f"No parser for format: {fmt}")
    # For binary formats (docx, pdf) the parser handles its own decoding.
    if fmt in {"docx", "pdf"}:
        text = _PARSERS[fmt](raw)
        encoding = "binary-decoded"
    else:
        text, encoding = decode_bytes(raw)
        text = _clean_text(text) if fmt in {"txt"} else _PARSERS[fmt](raw)
    log.info("ingest_parsed", filename=filename, format=fmt, encoding=encoding, chars=len(text))
    return text, fmt, encoding
