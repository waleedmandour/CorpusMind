"""Tests for the v2.0.3 RTF parser (ingestion/parsing.parse_rtf).

The frontend has always advertised .rtf in its accept lists; without this
parser every RTF upload failed with "Unsupported file format: .rtf". The
same fixtures exist as Rust unit tests in desktop/src-tauri/src/lib.rs so
the engine parser and the desktop "Convert to TXT" feature stay in lockstep.
"""

from ingestion.parsing import detect_format, parse_file, parse_rtf


class TestRtfParsing:
    def test_plain_ascii_text_flows_through(self) -> None:
        rtf = b"{\\rtf1\\ansi Hello world, this is a corpus text.}"
        assert parse_rtf(rtf) == "Hello world, this is a corpus text."

    def test_font_table_and_stylesheet_are_dropped(self) -> None:
        rtf = (
            b"{\\rtf1\\ansi{\\fonttbl{\\f0 Times New Roman;}{\\f1 Arial;}}"
            b"{\\colortbl;\\red0\\green0\\blue0;}{\\stylesheet{\\s1 Next;}}Body text here.}"
        )
        assert parse_rtf(rtf) == "Body text here."

    def test_header_footer_pict_info_groups_are_dropped(self) -> None:
        rtf = (
            b"{\\rtf1{\\info{\\title Hidden Title}{\\author Hidden Author}}"
            b"{\\header Head text}{\\*\\generator Riched20}Visible body}"
        )
        out = parse_rtf(rtf)
        assert out == "Visible body"
        assert "Hidden" not in out
        assert "Head text" not in out
        assert "Riched20" not in out

    def test_par_makes_paragraph_breaks(self) -> None:
        rtf = b"{\\rtf1 First paragraph.\\par Second paragraph.\\par Third.}"
        assert parse_rtf(rtf) == "First paragraph.\n\nSecond paragraph.\n\nThird."

    def test_unicode_escapes_produce_arabic_and_skip_fallback(self) -> None:
        # \\u1575 = ARABIC LETTER ALEF, each followed by a 1-char fallback
        rtf = b"{\\rtf1\\ansi\\ansicpg1256 \\u1575?\\u1604?\\u1593?"
        assert parse_rtf(rtf) == "\u0627\u0644\u0639"

    def test_hex_escapes_decode_with_ansicpg1256_arabic(self) -> None:
        # "ال" (alef + lam) in Windows-1256 is 0xC7 0xE1
        rtf = b"{\\rtf1\\ansi\\ansicpg1256 \\'c7\\'e1}"
        assert parse_rtf(rtf) == "\u0627\u0644"

    def test_hex_escapes_default_to_cp1252(self) -> None:
        # 0xE9 in cp1252 = é
        rtf = b"{\\rtf1\\ansi caf\\'e9}"
        assert parse_rtf(rtf) == "caf\u00e9"

    def test_uc0_means_no_fallback_to_skip(self) -> None:
        rtf = b"{\\rtf1\\uc0\\u1575 \\u1604 }"
        assert parse_rtf(rtf) == "\u0627\u0644"

    def test_starred_unknown_destination_group_is_skipped(self) -> None:
        rtf = b"{\\rtf1{\\*\\unknownProp should not appear}Real text}"
        assert parse_rtf(rtf) == "Real text"

    def test_escaped_braces_and_backslash_are_literal(self) -> None:
        rtf = rb"{\rtf1 a\{b\}c\\d}"
        assert parse_rtf(rtf) == "a{b}c\\d"

    def test_tab_line_and_symbols_map(self) -> None:
        rtf = rb"{\rtf1 a\tab b\line c\endash d\emdash e}"
        assert parse_rtf(rtf) == "a\tb\nc\u2013d\u2014e"

    def test_nested_text_groups_keep_text(self) -> None:
        rtf = rb"{\rtf1{\b bold }{\i italic } plain}"
        assert parse_rtf(rtf) == "bold italic  plain"

    def test_field_results_are_kept_fldinst_dropped(self) -> None:
        rtf = b"{\\rtf1{\\field{\\*\\fldinst{PAGE }}{\\fldrslt 7}} done}"
        out = parse_rtf(rtf)
        assert "7" in out
        assert "PAGE" not in out

    def test_realistic_word_arabic_output(self) -> None:
        rtf = (
            b"{\\rtf1\\ansi\\ansicpg1256\\deff0{\\fonttbl{\\f0\\fcharset0 Times;}}"
            b"\\viewkind4\\uc1\\pard\\lang1025\\fs20 "
            b"\\u1575?\\u1604?\\u1591?\\u1604?\\u1576?\\u1577? \\u1601?\\u1610? "
            b"\\u1575?\\u1604?\\u1605?\\u1603?\\u1578?\\u1576?\\u1577?"
            b"\\par Word \\u1583?\\u1585?\\u1587?\\par }"
        )
        out = parse_rtf(rtf)
        assert "المكتبة" in out
        assert "درس" in out
        assert "Word" in out

    def test_hex_encoded_arabic_words(self) -> None:
        rtf = (
            b"{\\rtf1\\ansi\\ansicpg1256\\deff0{\\fonttbl{\\f0\\fcharset0 Arial;}}"
            b"\\pard\\plain\\f0\\fs20 \\'c7\\'e1\\'d8\\'c7\\'c8\\'c6 \\'c7\\'e1\\'e3\\'cf\\'c7\\'d1\\'d3 "
            b"\\'ed\\'cf\\'d1\\'d3\\'e6\\'e4\\par}"
        )
        out = parse_rtf(rtf)
        assert out.startswith("الطابئ المدارس يدرسون")

    def test_detect_format_accepts_rtf(self) -> None:
        assert detect_format("corpus.rtf") == "rtf"
        assert detect_format("CORPUS.RTF") == "rtf"

    def test_parse_file_routes_rtf(self) -> None:
        text, fmt, _enc = parse_file("doc.rtf", b"{\\rtf1\\ansi Hello \\b corpus\\b0 .}")
        assert fmt == "rtf"
        assert "Hello" in text
        assert "corpus" in text
        # control words are gone
        assert "\\b0" not in text
