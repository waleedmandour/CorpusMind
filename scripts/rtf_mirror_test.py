"""Python mirror of the Rust rtf_to_text single-pass implementation.
Runs the SAME fixtures as the Rust unit tests to validate the algorithm."""

SKIP = {
    "fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "header", "headerl",
    "headerr", "headerf", "footer", "footerl", "footerr", "footerf", "footnote", "revtbl",
    "listtable", "listsheet", "listoverridetable", "latentstyles", "rsidtbl", "generator",
    "xmlnstbl", "themedata", "colorschememapping", "datastore", "fchars", "lchars",
    "pgdsctbl", "panose", "wgrffmtfilter", "fldinst", "nonetables", "defchp", "defchpftn",
    "filetbl", "bkmkstart", "bkmkend", "atnid", "atnauthor", "atnref", "atntime", "atnrefstart",
    "shpinst", "nonshppict", "mmathPr", "objdata", "objclass", "objname", "result",
    "do", "docvar", "bcryptver", "passwordhash", "protusertbl", "upr",
}

def enc_for(cp):
    return {
        874: "cp874", 932: "cp932", 936: "gbk", 949: "cp949", 950: "big5",
        10000: "mac_roman", 1250: "cp1250", 1251: "cp1251", 1253: "cp1253",
        1254: "cp1254", 1255: "cp1255", 1256: "cp1256", 1257: "cp1257",
        1258: "cp1258",
    }.get(cp, "cp1252")

def rtf_to_text(raw: bytes) -> str:
    out = []
    depth = 0
    group_stack = []  # [skip, starred, word]
    codepage = 1252
    uc_n = 1
    skip_pending = 0
    pending = bytearray()
    n = len(raw)
    i = 0

    def flush():
        nonlocal pending
        if pending:
            out.append(bytes(pending).decode(enc_for(codepage), errors="replace"))
            pending = bytearray()

    while i < n:
        b = raw[i]
        if b == 0x7B:  # {
            flush()
            depth += 1
            group_stack.append([False, False, ""])
            i += 1
            continue
        if b == 0x7D:  # }
            flush()
            if depth > 0:
                depth -= 1
            if group_stack:
                group_stack.pop()
            i += 1
            continue
        in_skip = any(g[0] for g in group_stack)
        if b != 0x5C:  # not backslash
            if in_skip:
                i += 1
                continue
            ch = chr(b)
            if skip_pending > 0:
                skip_pending -= 1
            else:
                flush()
                out.append(ch)
            i += 1
            continue
        i += 1
        if i >= n:
            break
        c = chr(raw[i])
        if in_skip:
            if c.isalpha() and c.isascii():
                while i < n and chr(raw[i]).isalpha() and chr(raw[i]).isascii():
                    i += 1
                if i < n and raw[i] in (0x2D, 0x2B):
                    i += 1
                while i < n and chr(raw[i]).isdigit() and chr(raw[i]).isascii():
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
                out.append("\u00A0")
            i += 1
            continue
        if c == "*":
            if group_stack:
                group_stack[-1][1] = True
            i += 1
            continue
        if c == "'":
            if i + 2 < n:
                try:
                    h = int(chr(raw[i+1]), 16)
                    l = int(chr(raw[i+2]), 16)
                except ValueError:
                    h = l = None
                if h is not None and l is not None:
                    if skip_pending > 0:
                        skip_pending -= 1
                    else:
                        pending.append(h * 16 + l)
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
                    out.append("\u00AD")
            elif c in "\n\r":
                flush()
                out.append("\n\n")
            i += 1
            continue
        if not (c.isalpha() and c.isascii()):
            i += 1
            continue
        start = i
        while i < n and chr(raw[i]).isalpha() and chr(raw[i]).isascii():
            i += 1
        word = raw[start:i].decode()
        num = None
        num_start = i
        if i < n and raw[i] in (0x2D, 0x2B):
            num_start += 1
            i += 1
        digits_start = i
        while i < n and chr(raw[i]).isdigit() and chr(raw[i]).isascii():
            i += 1
        if i > digits_start:
            try:
                num = int(raw[num_start:i].decode())
            except ValueError:
                num = None
        if i < n and raw[i] == 0x20:
            i += 1

        if group_stack:
            g = group_stack[-1]
            if g[2]:
                g[2] = ""
            else:
                g[2] = word
                if g[1] or word in SKIP:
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
                    ch = chr(code)
                    if skip_pending > 0:
                        skip_pending -= 1
                    else:
                        out.append(ch)
            skip_pending = max(uc_n, 0)
        elif word == "uc":
            uc_n = num if num is not None else 1
        elif word == "ansicpg":
            if num is not None and num > 0:
                codepage = num
        elif word == "emdash":
            flush(); out.append("\u2014")
        elif word == "endash":
            flush(); out.append("\u2013")
        elif word == "bullet":
            flush(); out.append("\u2022")
        elif word == "lquote":
            flush(); out.append("\u2018")
        elif word == "rquote":
            flush(); out.append("\u2019")
        elif word == "ldblquote":
            flush(); out.append("\u201C")
        elif word == "rdblquote":
            flush(); out.append("\u201D")
        elif word == "bin":
            if num is not None:
                i = min(i + max(num, 0), n)
    flush()
    return "".join(out)


# ---- The same fixtures as the Rust unit tests ----

def t(name, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"\n  got : {got!r}\n  want: {want!r}"))
    return ok

results = []
results.append(t("plain_ascii", rtf_to_text(b"{\\rtf1\\ansi Hello world, this is a corpus text.}"),
                 "Hello world, this is a corpus text."))
results.append(t("fonttbl_colortbl_stylesheet_dropped",
                 rtf_to_text(b"{\\rtf1\\ansi{\\fonttbl{\\f0 Times New Roman;}{\\f1 Arial;}}{\\colortbl;\\red0\\green0\\blue0;}{\\stylesheet{\\s1 Next;}}Body text here.}"),
                 "Body text here."))
out = rtf_to_text(b"{\\rtf1{\\info{\\title Hidden Title}{\\author Hidden Author}}{\\header Head text}{\\*\\generator Riched20}Visible body}")
results.append(t("info_header_generator_dropped", out, "Visible body"))
results.append(t("par_breaks", rtf_to_text(b"{\\rtf1 First paragraph.\\par Second paragraph.\\par Third.}"),
                 "First paragraph.\n\nSecond paragraph.\n\nThird."))
results.append(t("unicode_arabic_skip_fallback",
                 rtf_to_text(b"{\\rtf1\\ansi\\ansicpg1256 \\u1575?\\u1604?\\u1593?"),
                 "\u0627\u0644\u0639"))
results.append(t("hex_cp1256_arabic", rtf_to_text(b"{\\rtf1\\ansi\\ansicpg1256 \\'c7\\'e1}"),
                 "\u0627\u0644"))
results.append(t("hex_default_cp1252", rtf_to_text(b"{\\rtf1\\ansi caf\\'e9}"), "caf\u00e9"))
results.append(t("uc0_no_fallback", rtf_to_text(b"{\\rtf1\\uc0\\u1575 \\u1604 }"), "\u0627\u0644"))
results.append(t("starred_unknown_skipped",
                 rtf_to_text(b"{\\rtf1{\\*\\unknownProp should not appear}Real text}"), "Real text"))
results.append(t("escaped_braces", rtf_to_text(br"{\rtf1 a\{b\}c\\d}"), "a{b}c\\d"))
results.append(t("tab_line_symbols", rtf_to_text(br"{\rtf1 a\tab b\line c\endash d\emdash e}"),
                 "a\tb\nc\u2013d\u2014e"))
results.append(t("nested_groups_keep_text", rtf_to_text(br"{\rtf1{\b bold }{\i italic } plain}"),
                 "bold italic  plain"))
out = rtf_to_text(b"{\\rtf1{\\field{\\*\\fldinst{PAGE }}{\\fldrslt 7}} done}")
results.append(t("field_fldrslt_kept", out, "7 done"))

# Word-style realistic Arabic RTF (mixed \uN + \'hh fallback shape)
realistic = (b"{\\rtf1\\ansi\\ansicpg1256\\deff0{\\fonttbl{\\f0\\fcharset0 Times;}}"
             b"\\viewkind4\\uc1\\pard\\lang1025\\fs20 "
             b"\\u1575?\\u1604?\\u1591?\\u1604?\\u1576?\\u1577? \\u1601?\\u1610? \\u1575?\\u1604?\\u1605?\\u1603?\\u1578?\\u1576?\\u1577?"
             b"\\par Word \\u1583?\\u1585?\\u1587?\\par }")
out = rtf_to_text(realistic)
print("realistic output:", repr(out))
results.append(t("realistic_word_arabic", "\u0627\u0644\u0645\u0643\u062a\u0628\u0629" in out and "\u062f\u0631\u0633" in out and "Word" in out, True))

# cp1256 hex-encoded Arabic (older Word/写字板 style, \'hh only, no \uN)
hex_ar = (b"{\\rtf1\\ansi\\ansicpg1256\\deff0{\\fonttbl{\\f0\\fcharset0 Arial;}}"
          b"\\pard\\plain\\f0\\fs20 \\'c7\\'e1\\'d8\\'c7\\'c8\\'c6 \\'c7\\'e1\\'e3\\'cf\\'c7\\'d1\\'d3 \\'ed\\'cf\\'d1\\'d3\\'e6\\'e4\\par}")
out = rtf_to_text(hex_ar)
print("hex arabic output:", repr(out))
results.append(t("hex_arabic_words", out.startswith("\u0627\u0644\u0637\u0627\u0628\u0639"), True))

print(f"\n{sum(results)}/{len(results)} passed")
