"""v2.0.6 Arabic/Unicode encoding robustness tests.

Field report that motivated this suite: an Arabic corpus converted from RTF
came out of v2.0.5 with deformed Arabic. The fixes span both parsers (the
Rust mirror in desktop/src-tauri/src/lib.rs carries the SAME fixtures in its
rtf_tests module — keep the two files in lockstep) and the engine decode
layer:

  F1  raw high bytes ≥ 0x80 go through the codepage run (were chr(b) Latin-1)
  F2  strict UTF-8 sniff on byte runs with a ≥2 multi-byte-char threshold
      (a naive sniff mis-decodes real cp1256 "letter+punct" pairs — measured)
  F3  \\fcharsetN font-table codepage resolution (\\ansicpg only as fallback)
  F4  Arabic presentation forms folded to base letters (restricted NFKC)
  F5  \\ansicpg is group-scoped
  F6  honest conversion warnings (never silently "converted" into garbage)
  F7  engine decode: BOM/strict-UTF-8 exact paths + declared-language prior
"""



from charset_normalizer import from_bytes

from ingestion.parsing import (
    _RTF_CHARSET_CODEPAGES,
    _clean_text,
    _fold_arabic_presentation,
    decode_bytes,
    parse_file,
    parse_rtf,
    parse_rtf_with_diagnostics,
)


def _hh(*byte_vals: int) -> str:
    """Render bytes as \\'hh escapes."""
    return "".join(f"\\'{b:02x}" for b in byte_vals)


class TestRtfFontCharsetResolution:
    """F3 — the fix the user's real 41 MB newspaper RTF needed."""

    def test_fcharset178_without_ansicpg_decodes_arabic(self) -> None:
        # Word writes the byte encoding per FONT: an Arabic document can
        # carry \fcharset178 and no \ansicpg at all. v2.0.5 fell back to
        # cp1252 and shredded every letter.
        rtf = (
            "{\\rtf1\\ansi{\\fonttbl{\\f0\\fswiss\\fcharset178 Arabic Font;}}"
            "\\f0\\fs24 " + _hh(0xC7, 0xE1, 0xCC, 0xE3, 0xC7, 0xE4) + "}"
        ).encode()
        assert parse_rtf(rtf) == "\u0627\u0644\u062c\u0645\u0627\u0646"  # الجمان

    def test_fcharset178_wins_over_cp1252_default_per_font(self) -> None:
        # Two fonts: Latin font 0 (charset 0 → document codepage) and Arabic
        # font 1 (\fcharset178). Each run decodes under its own font.
        rtf = (
            "{\\rtf1\\ansi{\\fonttbl{\\f0\\fcharset0 Times New Roman;}"
            "{\\f1\\fcharset178 Arabic;}}"
            "\\f0 \\'e9 \\f1 " + _hh(0xC7, 0xE1) + "}"
        ).encode("latin-1")
        assert parse_rtf(rtf) == "\u00e9 \u0627\u0644"

    def test_ansicpg_still_used_when_font_charset_is_ansi(self) -> None:
        # \fcharset0 = ANSI = the document codepage per the spec.
        rtf = (
            "{\\rtf1\\ansi\\ansicpg1256{\\fonttbl{\\f0\\fcharset0 Arial;}}"
            "\\f0 " + _hh(0xC7, 0xE1) + "}"
        ).encode()
        assert parse_rtf(rtf) == "\u0627\u0644"

    def test_font_table_itself_never_leaks_into_output(self) -> None:
        rtf = (
            b"{\\rtf1\\ansi{\\fonttbl{\\f0\\fswiss\\fcharset178 Arabic Font;}}"
            b"\\f0 text}"
        )
        out = parse_rtf(rtf)
        assert "Arabic Font" not in out
        assert "fcharset" not in out

    def test_unknown_charset_falls_back_to_document_codepage(self) -> None:
        # charset 130 (Johab) and 255 (OEM) have no cross-runtime codec —
        # both parsers deliberately fall back to the document codepage.
        assert 130 not in _RTF_CHARSET_CODEPAGES
        assert 255 not in _RTF_CHARSET_CODEPAGES
        rtf = (
            "{\\rtf1\\ansi\\ansicpg1256{\\fonttbl{\\f0\\fcharset130 Weird;}}"
            "\\f0 " + _hh(0xC7, 0xE1) + "}"
        ).encode()
        assert parse_rtf(rtf) == "\u0627\u0644"


class TestRtfRawHighBytes:
    """F1 — bare codepage bytes in the body are bytes, not Latin-1."""

    def test_raw_cp1256_body_bytes_decode(self) -> None:
        body = "سلام".encode("cp1256")
        rtf = b"{\\rtf1\\ansi\\ansicpg1256 " + body + b"}"
        assert parse_rtf(rtf) == "\u0633\u0644\u0627\u0645"

    def test_raw_bytes_blend_with_hex_escapes_in_order(self) -> None:
        # mixing \'hh and raw bytes inside one run keeps document order
        rtf = (
            "{\\rtf1\\ansi\\ansicpg1256 "
            + _hh(0xD3) + " \xe1 " + _hh(0xC7, 0xE3) + "}"
        ).encode("latin-1")
        assert parse_rtf(rtf) == "\u0633 \u0644 \u0627\u0645"  # س ل ا م

    def test_ascii_fast_path_unchanged(self) -> None:
        rtf = b"{\\rtf1\\ansi Hello \\b world\\b0 .}"
        assert parse_rtf(rtf) == "Hello world."


class TestRtfUtf8Sniff:
    """F2 — rescue producers that write UTF-8 into \\'hh under a legacy
    codepage declaration, WITHOUT mis-firing on real cp1256 text."""

    def test_utf8_word_in_hex_escapes_is_sniffed(self) -> None:
        utf8 = "سلام".encode()
        rtf = ("{\\rtf1\\ansi\\ansicpg1256 " + _hh(*utf8) + "}").encode()
        text, diag = parse_rtf_with_diagnostics(rtf)
        assert text == "\u0633\u0644\u0627\u0645"
        assert diag["utf8_sniffed_runs"] == 1
        assert any("UTF-8" in w for w in diag["warnings"])

    def test_single_utf8_char_pair_does_not_sniff(self) -> None:
        # 'Ã©' pattern: ONE multi-byte char — stays on the declared codepage.
        # The evidence-based threshold: a real cp1256 file contains hundreds
        # of accidental valid-UTF-8 letter+punct PAIRS (60 in the user's file).
        utf8 = "é".encode()  # c3 a9
        rtf = ("{\\rtf1\\ansi\\ansicpg1256 " + _hh(*utf8) + "}").encode()
        text, diag = parse_rtf_with_diagnostics(rtf)
        assert text == "أ©"  # cp1256 decode, NOT é (bytes: c3 → أ, a9 → ©)
        assert diag["utf8_sniffed_runs"] == 0

    def test_cp1256_letter_punct_pair_never_sniffs(self) -> None:
        # THE measured false positive: ا، (c7 a1) is valid UTF-8 — a naive
        # sniff turned 60 of these into Latin-ext gibberish on the real file.
        rtf = b"{\\rtf1\\ansi\\ansicpg1256 \\'c7\\'a1}"
        text, diag = parse_rtf_with_diagnostics(rtf)
        assert text == "\u0627\u060c"  # ا،
        assert diag["utf8_sniffed_runs"] == 0

    def test_ansicpg65001_decodes_utf8_directly(self) -> None:
        utf8 = "السلام عليكم".encode()
        rtf = ("{\\rtf1\\ansi\\ansicpg65001 " + _hh(*utf8) + "}").encode()
        text, diag = parse_rtf_with_diagnostics(rtf)
        assert text == "\u0627\u0644\u0633\u0644\u0627\u0645 \u0639\u0644\u064a\u0643\u0645"
        # declared UTF-8 needs no sniffing
        assert diag["utf8_sniffed_runs"] == 0


class TestRtfPresentationFold:
    """F4 — shaped glyphs and ligatures fold to base letters."""

    def test_lam_alef_ligature_folds(self) -> None:
        # U+FEFB = لـا ligature (isolated lam-alef) → لا
        rtf = b"{\\rtf1\\ansi \\u65275?}"  # 0xFEFB
        text, diag = parse_rtf_with_diagnostics(rtf)
        assert text == "\u0644\u0627"
        assert diag["folded_presentation_forms"] == 1

    def test_shaped_letters_fold(self) -> None:
        # U+FEDD/FEDE/FEDF/FEE0 = ل in its four presentation shapes
        shapes = [0xFEDD, 0xFEDE, 0xFEDF, 0xFEE0]
        rtf = ("{\\rtf1\\ansi " + "".join(f"\\u{c}?" for c in shapes) + "}").encode()
        text, diag = parse_rtf_with_diagnostics(rtf)
        assert text == "\u0644" * 4
        assert diag["folded_presentation_forms"] == 4

    def test_fold_is_restricted_to_arabic_blocks(self) -> None:
        # ﬁ and ① are compatibility mappings too but MUST NOT fold —
        # blanket NFKC is a linguistic change far beyond Arabic script.
        folded, n = _fold_arabic_presentation("\ufb01 \u2460 \u0644")
        assert "\ufb01" in folded and "\u2460" in folded and "\u0644" in folded
        assert n == 0

    def test_regular_arabic_untouched(self) -> None:
        rtf = ("{\\rtf1\\ansi\\ansicpg1256 " + _hh(*"سلام".encode("cp1256")) + "}").encode()
        text, diag = parse_rtf_with_diagnostics(rtf)
        assert text == "\u0633\u0644\u0627\u0645"
        assert diag["folded_presentation_forms"] == 0


class TestRtfGroupScopeAndHardening:
    """F5 + parser hardening."""

    def test_ansicpg_is_group_scoped(self) -> None:
        rtf = b"{\\rtf1\\ansi{\\ansicpg1256 \\'c7\\'e1}\\par \\'e9}"
        assert parse_rtf(rtf) == "\u0627\u0644\n\n\u00e9"

    def test_malformed_hex_after_backslash_quote_does_not_crash(self) -> None:
        # two non-ASCII bytes after \' used to raise UnicodeDecodeError
        rtf = "{\\rtf1\\ansi \\'\xd8\xa7 tail}".encode("latin-1")
        out = parse_rtf(rtf)
        assert "tail" in out

    def test_font_switch_flushes_byte_run(self) -> None:
        # bytes under font 1 (cp1256) must not blend into font 0's run
        rtf = (
            "{\\rtf1\\ansi{\\fonttbl{\\f0\\fcharset0 Times;}"
            "{\\f1\\fcharset178 Arabic;}}"
            "\\f1 " + _hh(0xC7, 0xE1) + "\\f0 x}"
        ).encode()
        assert parse_rtf(rtf) == "\u0627\u0644x"

    def test_plain_resets_font(self) -> None:
        rtf = (
            "{\\rtf1\\ansi{\\fonttbl{\\f0\\fcharset0 Times;}"
            "{\\f1\\fcharset178 Arabic;}}"
            "\\f1 x\\plain " + _hh(0xE9) + "}"
        ).encode("latin-1")
        assert parse_rtf(rtf) == "x\u00e9"


class TestRtfDiagnostics:
    """F6 — converted never silently means deformed."""

    def test_no_codepage_declaration_warns_cp1252(self) -> None:
        rtf = b"{\\rtf1\\ansi \\'c7\\'e1}"
        text, diag = parse_rtf_with_diagnostics(rtf)
        assert text == "\u00c7\u00e1"  # spec-correct cp1252 decode
        assert diag["declared_codepage"] is None
        assert any("Windows-1252" in w for w in diag["warnings"])

    def test_replacement_chars_reported(self) -> None:
        # cp1252 has undefined slots (0x81, 0x8D, 0x8F, 0x90, 0x9D)
        rtf = b"{\\rtf1\\ansi\\ansicpg1252 \\'81\\'8d\\'8f}"
        text, diag = parse_rtf_with_diagnostics(rtf)
        assert text.count("\ufffd") == 3
        assert diag["replacement_chars"] == 3
        assert any("U+FFFD" in w for w in diag["warnings"])

    def test_clean_file_has_no_warnings(self) -> None:
        rtf = ("{\\rtf1\\ansi\\ansicpg1256 " + _hh(*"سلام".encode("cp1256")) + "}").encode()
        _text, diag = parse_rtf_with_diagnostics(rtf)
        assert diag["warnings"] == []
        assert diag["declared_codepage"] == "1256"


class TestEngineDecodeLayer:
    """F7 — decode_bytes exact paths + declared-language prior."""

    def test_bom_encodings_are_exact(self) -> None:
        assert decode_bytes("النص".encode("utf-16"))[1] == "utf-16"
        assert decode_bytes(b"\xef\xbb\xbftext")[1] == "utf-8-sig"
        assert decode_bytes(b"ascii text")[0] == "ascii text"

    def test_strict_utf8_wins_without_guessing(self) -> None:
        t, e = decode_bytes("سلام عليكم".encode())
        assert e == "utf-8" and t == "سلام عليكم"

    def test_language_prior_rescues_short_arabic(self) -> None:
        # measured: charset_normalizer alone detects this as cp932
        raw = "الصحف القطرية".encode("cp1256")
        t, e = decode_bytes(raw, language="ar")
        assert (t, e) == ("الصحف القطرية", "cp1256")

    def test_language_prior_rescues_hebrew(self) -> None:
        # measured: charset_normalizer alone detects this as cp1251
        raw = "ברוך הבא לקורפוס".encode("cp1255")
        t, e = decode_bytes(raw, language="he")
        assert (t, e) == ("ברוך הבא לקורפוס", "cp1255")

    def test_language_prior_never_hijacks_other_scripts(self) -> None:
        # measured counter-case: cp1256-decoding a Russian file yields ~2/3
        # "Arabic" letters — the override must NOT fire
        raw = "Съдържание документа".encode("cp1251")
        t, e = decode_bytes(raw, language="ar")
        assert e == "cp1251" and "Съдържание" in t

    def test_no_language_declaration_no_override(self) -> None:
        # No declared language → no override, by construction: the returned
        # pair must be exactly the charset_normalizer verdict. The
        # statistical winner for these bytes is charset_normalizer-version-
        # dependent (measured: cp932 on one 3.4.x build, cp1256 on another),
        # so the assertion compares against charset_normalizer directly
        # instead of hard-coding a single version's pick.
        raw = "الصحف القطرية".encode("cp1256")
        cn = from_bytes(raw).best()
        assert cn is not None
        assert decode_bytes(raw) == (str(cn), cn.encoding or "utf-8")

    def test_utf8_file_in_arabic_corpus_untouched(self) -> None:
        raw = b"The quick brown fox"
        _t, e = decode_bytes(raw, language="ar")
        assert e == "utf-8"


class TestCleanTextAndParseFile:
    """F4 at engine level — every ingest path folds presentation forms."""

    def test_clean_text_folds_presentation_forms(self) -> None:
        assert _clean_text("\ufefb") == "\u0644\u0627"  # lam-alef ligature
        assert _clean_text("\ufedf") == "\u0644"        # lam initial shape

    def test_clean_text_composes_nfd(self) -> None:
        # أ as alef + combining hamza above (NFD) composes to the precomposed
        # letter — NFD sequences must not split one spelling in two.
        assert _clean_text("\u0627\u0654") == "\u0623"

    def test_parse_file_applies_cleaning_to_rtf(self) -> None:
        # v2.0.6: engine-side RTF output goes through the same _clean_text
        # as every other format (NFC + BOM + presentation folding).
        rtf = b"{\\rtf1\\ansi \\u65275?}"  # lam-alef ligature
        text, fmt, _enc = parse_file("doc.rtf", rtf)
        assert fmt == "rtf"
        assert text == "\u0644\u0627"

    def test_parse_file_decodes_txt_once(self, monkeypatch) -> None:
        import ingestion.parsing as p
        calls = []
        real = p.decode_bytes

        def counting(raw, language=None):
            calls.append(1)
            return real(raw, language=language)

        monkeypatch.setattr(p, "decode_bytes", counting)
        p.parse_file("notes.txt", b"plain text")
        p.parse_file("notes.md", b"# heading")
        p.parse_file("t.csv", b"a,b\n1,2")
        assert sum(calls) == 3, "each text format must decode exactly once"

    def test_parse_file_language_reaches_decoder(self) -> None:
        raw = "الصحف القطرية".encode("cp1256")
        text, _fmt, enc = parse_file("note.txt", raw, language="ar")
        assert text == "الصحف القطرية"
        assert enc == "cp1256"
