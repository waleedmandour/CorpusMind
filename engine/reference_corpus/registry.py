"""Declarative catalogue of all bundled reference corpora.

Each entry describes one reference corpus that CorpusMind can download and
install on the user's machine. The catalogue is intentionally declarative —
the ``manager`` reads it at runtime and decides what to download based on
what the user requests.

Adding a new bundled reference:
  1. Append a ``ReferenceCorpusSpec`` to ``BUNDLED_REFERENCES``.
  2. Make sure the source URL supports HTTP Range requests (for resumable
     downloads). Most static-file HTTPS hosts do; S3 and GitHub Releases do.
  3. Compute the SHA-256 of the file you expect the user to receive and put
     it in ``sha256``. The manager will refuse to "install" a download whose
     hash does not match.
  4. Pick a ``format``:
       - ``tsv_freq``  — tab-separated ``word<TAB>freq`` (one row per type)
       - ``csv_freq``  — comma-separated, same shape
       - ``json_freq`` — ``[{"word": ..., "freq": ...}, ...]``
     The ``keyness_bridge`` knows how to load all three.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

ReferenceFormat = Literal["tsv_freq", "csv_freq", "json_freq", "full_corpus"]
# v1.2.11: ur/hi/fa join the registry (frequency-list references only;
# full-corpus references for these languages are fetch-on-demand by the
# user, never bundled).
ReferenceLanguage = Literal["en", "ar", "ur", "hi", "fa"]


@dataclass(frozen=True, slots=True)
class ReferenceCorpusSpec:
    """One downloadable reference corpus.

    The ``sha256`` field is the contract: if the bytes the user receives do
    not hash to this value, the download is rejected. This is what makes the
    system trustworthy — a MITM or a silently-corrupted mirror cannot inject
    a bogus reference corpus.
    """

    name: str
    """Short, stable identifier used in URLs and the manifest. Lowercase,
    ASCII, no spaces. Example: ``english-freq-top1000``."""

    display_name: str
    """Human-readable label shown in the UI. Example: ``BE06 - British
    English Written (top 1000)``."""

    language: ReferenceLanguage
    """BCP-47 short tag. Used to auto-select the reference when the target
    corpus is in the same language."""

    description: str
    """One-paragraph academic description, including the source corpus,
    approximate size, and what it's good for (keyness, register comparison,
    etc.)."""

    source_url: str
    """HTTPS URL the manager downloads from. Must support Range requests."""

    sha256: str
    """Lowercase hex SHA-256 of the canonical file. 64 chars."""

    format: ReferenceFormat
    """How the file is structured on disk. The ``keyness_bridge`` parses
    each format differently."""

    size_hint: str
    """Human-readable approximate size for UI display (e.g. ``~5 KB``)."""

    license: str
    """SPDX identifier or short license name. Surfaced in the UI so the
    user can cite it in their Methods section."""

    citation: str
    """APA/author-date citation string. Surfaced in the UI for the same
    reason as ``license``."""

    source_urls: tuple[str, ...] = field(default_factory=tuple)
    """Ordered download sources (v1.2.0), tried first-to-last by the
    full-corpus pipeline, each with retries + HTTP Range resume. Empty
    tuple → fall back to ``source_url`` alone. List a fast, dependable
    mirror BEFORE the canonical (but sometimes flaky) source URL."""

    genre: str = "mixed"
    """Register/genre tag (academic, news, spoken, fiction, blog, legal,
    medical, mixed). Used for register-aware keyness warnings."""

    min_corpus_tokens: int = 1_000
    """Soft minimum target-corpus size below which this reference is not
    recommended. The UI shows a warning, not a hard block."""

    max_files: int = 500
    """v1.2.0: maximum number of documents ingested from a full-corpus
    archive (was a hardcoded 500 in the API layer). Keeps install time and
    DB size predictable for very large archives."""

    tags: tuple[str, ...] = field(default_factory=tuple)
    """Free-form tags for filtering (e.g. ``("written", "british")``)."""

    reference_tokens: int | None = None
    """v2.0.9: approximate token total of the SOURCE corpus behind a
    frequency-list reference — the value keyness should use as N2.

    The bridge previously used ``sum(listed_counts)`` as N2, which for any
    top-N list is far below the real source corpus and systematically
    inflates reference relative frequencies (pushing keyness negative).
    When this field is set, ``keyness_bridge`` uses it as N2 directly.
    Ground truth per entry:
      - wordfreq-derived lists (en/ur/hi/fa): 1,000,000 — the lists are
        per-million normalized, so the implied reference is 1M tokens.
      - corpus-derived lists: the exact source total recovered from the
        file's per_million column (freq / per_million × 1e6), which matches
        the size stated in the description (e.g. pd-persuasive 301,055).
    ``None`` (size unknown) → the bridge falls back to the list total and
    emits an explicit warning that N2 is the list total, not a corpus size.
    """


# --------------------------------------------------------------------------- #
# Catalogue
# --------------------------------------------------------------------------- #
# The catalogue is intentionally short — each entry must have a real,
# verified SHA-256. Bundling a fictional URL+hash would create a worse UX
# than not listing the reference at all (download would always fail).
#
# v2.0.9 provenance fix: the English entry was previously a 46-row file
# mislabelled as a BE06 top-1000 list (Baker 2009, CC-BY-4.0) — none of
# that held up under verification (see the entry's description). It is
# replaced by an honest wordfreq 3.1.1 baseline with the same
# provenance/licence pattern as the ur/hi/fa entries. The remaining
# entries are placeholders for follow-up PRs that should add real
# open-access references (BNC Baby sample, arTenTen subset, etc.) — they
# are marked ``available=False`` in the API response so the UI can grey
# them out.

BUNDLED_REFERENCES: list[ReferenceCorpusSpec] = [
    ReferenceCorpusSpec(
        name="english-freq-top1000",
        display_name="English word frequency (top 1000)",
        language="en",
        description=(
            "Top-1000 English word-frequency list derived from wordfreq 3.1.1 "
            "(blended Wikipedia / subtitles / news sources), per-million "
            "normalized. An openly licensed keyness baseline for "
            "small-to-medium English corpora - NOT a designed reference "
            "corpus; report it as such in Methods. Replaces the file "
            "mislabelled 'be06-freq-top1000.tsv' (46 rows) whose BE06/"
            "Baker-2009/CC-BY-4.0 provenance did not survive verification "
            "(v2.0.9 audit): the file omitted ultra-common written-English "
            "words and its counts matched per-million-style open frequency "
            "data, not a BE06-derived list. For publishable keyness against "
            "a designed British English corpus, install BNC Baby or BAWE "
            "(full-corpus entries below) instead."
        ),
        source_url=(
            "https://raw.githubusercontent.com/waleedmandour/CorpusMind/main/"
            "reference-data/reference-corpora/en/english-freq-top1000.tsv"
        ),
        # SHA-256 of the committed file at path
        # reference-data/reference-corpora/en/english-freq-top1000.tsv.
        # Computed once and pinned; any tampering or truncation will fail
        # verification and the manager will refuse to install the file.
        # Update this value if and only if the source file is intentionally
        # refreshed — and bump the catalogue ``version`` at the same time.
        # Regenerate the file with wordfreq 3.1.1 and the hash must match.
        sha256="cc33cb48bd452d141a0a153a172c5466539c296fe09f5b82b5794ced03670f98",
        format="tsv_freq",
        size_hint="~25 KB",
        license="CC-BY-SA-4.0 (data via wordfreq)",
        citation=(
            "Speer, R., Chin, J., & Lin, A. (2018-2024). wordfreq "
            "(version 3.1.1) [frequency data]. "
            "https://github.com/rspeer/wordfreq - data CC BY-SA 4.0."
        ),
        genre="mixed",
        min_corpus_tokens=1_000,
        tags=("english", "frequency", "keyness-baseline"),
        reference_tokens=1_000_000,
    ),
    # Task 2: Removed duplicate "bnc-baby-sample" entry — it was a placeholder
    # with empty source_url. The real BNC Baby is the "bnc-baby" full_corpus
    # entry added in v0.1.20 below.
    # v0.1.17: New freely-licensed reference corpora
    ReferenceCorpusSpec(
        name="leipzig-english-news",
        display_name="Leipzig English News - top 100",
        language="en",
        description=(
            "Frequency list from the Leipzig Corpora Collection (English "
            "news), cited as a top-100 list but shipping 105 rows (the "
            "source export includes tied-frequency entries beyond rank "
            "100). v2.0.9 provenance caveat: the source corpus size is NOT "
            "recoverable from this file and its derivation is unverified, "
            "so no reference_tokens is published — keyness against this "
            "list falls back to the sum of the listed counts for N2, which "
            "is biased low (it treats only the listed types as reference "
            "tokens); the engine logs an explicit warning whenever that "
            "fallback is used. Fine for quick comparisons; prefer "
            "english-freq-top1000 for published keyness numbers. Based on "
            "the Leipzig Wortschatz project."
        ),
        source_url=(
            "https://raw.githubusercontent.com/waleedmandour/CorpusMind/main/"
            "reference-data/reference-corpora/en/leipzig-english-news-top100.tsv"
        ),
        sha256="607f814be77d159fa4a86bfd3cbd1d3fc12c395903d56dd8e116109257ccc70e",
        format="tsv_freq",
        size_hint="~2 KB",
        license="CC-BY-4.0",
        citation=(
            "Goldhahn, D., Eckart, T., & Quasthoff, U. (2012). Building Large "
            "Monolingual Corpora at the Leipzig Corpora Collection. LREC 2012."
        ),
        genre="news",
        min_corpus_tokens=500,
        tags=("english", "news", "leipzig"),
    ),
    ReferenceCorpusSpec(
        name="quranic-arabic",
        display_name="Quranic Arabic - word frequency",
        language="ar",
        description=(
            "Word-frequency list derived from the Quranic Arabic Corpus "
            "(corpus.quran.com). Suitable as a Classical/Quranic Arabic "
            "reference for keyness analysis of Quranic or classical Arabic "
            "target corpora. 85 most frequent word types."
        ),
        source_url=(
            "https://raw.githubusercontent.com/waleedmandour/CorpusMind/main/"
            "reference-data/reference-corpora/ar/quranic-arabic-freq.tsv"
        ),
        sha256="08419d575732e4181af3c0ab524f1912729bbf00cd5385f4c9ad6086d07a8129",
        format="tsv_freq",
        size_hint="~2 KB",
        license="GPL-3.0",
        citation=(
            "Dukes, K., Atwell, E., & Sharaf, A. (2010). The Quranic Arabic "
            "Dependency Treebank. LREC 2010."
        ),
        genre="classical",
        min_corpus_tokens=100,
        tags=("arabic", "quranic", "classical"),
    ),
    ReferenceCorpusSpec(
        name="camel-arabic",
        display_name="Arabic MSA Frequency List - top 1000",
        language="ar",
        description=(
            "Top-1000 Modern Standard Arabic word-frequency list derived "
            "from the Leipzig Corpora Collection 'ara_news_2022_10K' news "
            "corpus (v1.0.1 rebuild - the original committed file was a "
            "corrupted download). Tokens: Arabic script only, diacritics "
            "and tatweel removed, orthographic variants folded. Suitable "
            "as a broad MSA reference for keyness analysis."
        ),
        source_url=(
            "https://downloads.wortschatz-leipzig.de/corpora/ara_news_2022_10K.tar.gz"
        ),
        sha256="005e054a4978d8643637dbc412cce12bae53a2975e9b3d1daed8af115202de0b",
        format="tsv_freq",
        size_hint="~20 KB",
        license="CC-BY-4.0",
        citation=(
            "Goldhahn, D., Eckart, T., & Quasthoff, U. (2012). Building "
            "Large Monolingual Dictionaries at the Leipzig Corpora "
            "Collection: From 100 to 200 Languages. LREC 2012."
        ),
        genre="mixed",
        min_corpus_tokens=500,
        tags=("arabic", "msa", "camel"),
    ),
    # arTenTen removed — it requires a Sketch Engine subscription and
    # cannot be redistributed. Users who need it should use the Hub
    # search feature to find alternative Arabic web corpora.
    # v0.1.20: Full reference corpora (downloaded as ZIP/TAR, ingested through
    # the NLP pipeline, stored as proper Corpus rows with subcorpus support)
    ReferenceCorpusSpec(
        name="bnc-baby",
        display_name="BNC Baby - British National Corpus sample (4M words)",
        language="en",
        description=(
            "BNC Baby is a 4-million-word sample of the British National "
            "Corpus, containing four 1-million-word subcorpora: academic "
            "writing, fiction, newspapers, and spoken conversation. "
            "Downloaded as a ZIP from the Oxford Text Archive (22 MB) - a "
            "gateway that routinely 504s on large responses, so if the "
            "download fails, fetch the ZIP manually on the source page and "
            "install it via 'Import archive'. NOTE: the BNC User Licence "
            "does not permit redistribution, so no mirror is offered. "
            "After download, it is ingested through the full NLP pipeline "
            "(tokenize → tag → lemmatize → parse) and becomes a proper "
            "Corpus row with subcorpus support for register-matched keyness."
        ),
        source_url=(
            "https://ota.bodleian.ox.ac.uk/repository/xmlui/bitstream/"
            "handle/20.500.12024/2553/2553.zip?sequence=3&isAllowed=y"
        ),
        # SHA-256 will be verified after first download — leave empty to
        # skip checksum verification for full corpora (the file is a ZIP
        # that will be extracted and parsed; if it's corrupt, parsing fails)
        sha256="",
        format="full_corpus",
        size_hint="~22 MB",
        license="BNC User Licence (non-commercial research)",
        citation=(
            "The British National Corpus, version 3 (BNC XML Edition). 2007. "
            "Distributed by Oxford University Computing Services on behalf "
            "of the BNC Consortium."
        ),
        genre="mixed",
        min_corpus_tokens=10_000,
        tags=("english", "british", "balanced", "academic", "fiction", "news", "spoken"),
    ),
    ReferenceCorpusSpec(
        name="bawe",
        display_name="BAWE - British Academic Written English (6.5M words)",
        language="en",
        description=(
            "BAWE is a 6.5-million-word corpus of British academic written "
            "English, containing 2,761 student assignments across four "
            "disciplines (Arts/Humanities, Social Sciences, Physical "
            "Sciences, Life Sciences) and four levels (1st year through "
            "Masters). Installs a 500-assignment sample ingested through "
            "the full NLP pipeline with discipline and level metadata for "
            "subcorpus filtering. Download sources: a processed mirror ZIP "
            "hosted on this project's GitHub releases (tried first - CC-"
            "BY-NC-SA-3.0 permits redistribution with attribution), then "
            "the canonical Oxford Text Archive ZIP (108 MB), whose gateway "
            "routinely 504s on large responses. If both fail, download the "
            "archive manually in a browser and use 'Import archive'."
        ),
        source_url=(
            "https://ota.bodleian.ox.ac.uk/repository/xmlui/bitstream/"
            "handle/20.500.12024/2539/2539.zip?sequence=3&isAllowed=y"
        ),
        source_urls=(
            # v1.2.0: processed mirror (ZIP of 500 assignment texts) attached
            # to the project's GitHub releases — fast, resumable, and immune
            # to the OTA gateway's 504s. Built by scripts/build_bawe_mirror.py
            # from a manually downloaded BAWE ZIP; CC-BY-NC-SA-3.0 permits
            # redistribution with attribution (citation + license travel with
            # the installed corpus). Tried FIRST; the canonical OTA URL
            # (source_url, above) is the fallback.
            "https://github.com/waleedmandour/CorpusMind/releases/download/"
            "reference-mirrors-v1/bawe-sample-500.zip",
            # Canonical source (Oxford Text Archive) — routinely 504s on
            # large bitstream responses; kept as fallback with retries.
            "https://ota.bodleian.ox.ac.uk/repository/xmlui/bitstream/"
            "handle/20.500.12024/2539/2539.zip?sequence=3&isAllowed=y",
        ),
        sha256="",
        format="full_corpus",
        size_hint="~108 MB",
        license="CC-BY-NC-SA-3.0",
        citation=(
            "Nesi, H., Gardner, S., Thompson, P., & Wickens, P. (2004–2008). "
            "British Academic Written English Corpus. Oxford Text Archive."
        ),
        genre="academic",
        min_corpus_tokens=10_000,
        tags=("english", "british", "academic", "written"),
    ),
    ReferenceCorpusSpec(
        name="leipzig-english-news-10k",
        display_name="Leipzig English News - 10K sentences (full corpus)",
        language="en",
        description=(
            "10,000-sentence English news corpus from the Leipzig Corpora "
            "Collection (CC BY 4.0). Downloaded as a tar.gz, extracted, "
            "and ingested through the full NLP pipeline. Includes word "
            "frequency list and sentence-level source URLs. Suitable as "
            "a general English news reference for keyness analysis."
        ),
        source_url=("https://downloads.wortschatz-leipzig.de/corpora/eng_news_2023_10K.tar.gz"),
        sha256="",
        format="full_corpus",
        size_hint="~3 MB",
        license="CC-BY-4.0",
        citation=(
            "Goldhahn, D., Eckart, T., & Quasthoff, U. (2012). Building "
            "Large Monolingual Corpora at the Leipzig Corpora Collection. "
            "LREC 2012."
        ),
        genre="news",
        min_corpus_tokens=1_000,
        tags=("english", "news", "leipzig"),
    ),
    ReferenceCorpusSpec(
        name="leipzig-arabic-news-10k",
        display_name="Leipzig Arabic News - 10K sentences (full corpus)",
        language="ar",
        description=(
            "10,000-sentence Arabic news corpus from the Leipzig Corpora "
            "Collection (CC BY 4.0). Downloaded as a tar.gz, extracted, "
            "and ingested through the full NLP pipeline. Suitable as a "
            "Modern Standard Arabic news reference for keyness analysis."
        ),
        source_url=("https://downloads.wortschatz-leipzig.de/corpora/ara_news_2022_10K.tar.gz"),
        sha256="",
        format="full_corpus",
        size_hint="~4 MB",
        license="CC-BY-4.0",
        citation=(
            "Goldhahn, D., Eckart, T., & Quasthoff, U. (2012). Building "
            "Large Monolingual Corpora at the Leipzig Corpora Collection. "
            "LREC 2012."
        ),
        genre="news",
        min_corpus_tokens=1_000,
        tags=("arabic", "news", "leipzig"),
    ),
    # v1.2.7 (§5): three register-specialised references — dialectal Arabic,
    # persuasive genre, learner English. Each ships as a committed,
    # SHA-256-pinned top-1000 frequency list built from a real, open source
    # (scripts/build_v127_ref_freq_lists.py regenerates them); the
    # test_v127_reference_corpora.py suite re-hashes the committed files so
    # a stale or tampered list fails CI.
    ReferenceCorpusSpec(
        name="dialectal-arabic-tweets",
        display_name="Dialectal Arabic Tweets - multi-dialect (top 1000)",
        language="ar",
        description=(
            "Top-1000 word-frequency list built from ~148,000 "
            "dialect-labelled Arabic tweets (Hugging Face dataset "
            "amgadhasan/arabic_tweets_dialects, 5 dialect groups; "
            "mentions/URLs/hashtags stripped, diacritics and tatweel "
            "removed, ~1.96M tokens). A genuine colloquial/dialectal "
            "register reference - the register MSA news corpora lack - "
            "for dialect/register keyness against MSA or classical "
            "targets. Honest caveat: social-media register, so hashtag "
            "culture and short-form orthography apply."
        ),
        source_url=(
            "https://raw.githubusercontent.com/waleedmandour/CorpusMind/main/"
            "reference-data/reference-corpora/ar/dialectal-arabic-tweets-top1000.tsv"
        ),
        sha256="7a4571e336d8a592b148b86a633532c8521aa7de8a9e3b3ec17d600177d90cdf",
        format="tsv_freq",
        size_hint="~18 KB",
        license="MIT",
        citation=(
            "arabic_tweets_dialects dataset (Hugging Face, amgadhasan, "
            "2023), ~148k dialect-labelled Arabic tweets. MIT License."
        ),
        genre="dialectal",
        min_corpus_tokens=500,
        tags=("arabic", "dialectal", "colloquial", "tweets", "social-media"),
        reference_tokens=1_964_334,
    ),
    ReferenceCorpusSpec(
        name="pd-persuasive",
        display_name="Persuasive Essays & Oratory - public domain (top 1000)",
        language="en",
        description=(
            "Top-1000 word-frequency list built from ~301,000 tokens of "
            "public-domain persuasive writing via Project Gutenberg: The "
            "Federalist Papers (Hamilton, Madison & Jay, 1788), Common "
            "Sense (Paine, 1776) and A Vindication of the Rights of "
            "Woman (Wollstonecraft, 1792). A persuasive-GENRE comparable "
            "corpus: argumentation, exhortation and polemic - pairs with "
            "the persuasion_gong2026 lens for genre-aware interpretation "
            "of rhetorical-strategy scores."
        ),
        source_url=(
            "https://raw.githubusercontent.com/waleedmandour/CorpusMind/main/"
            "reference-data/reference-corpora/en/pd-persuasive-top1000.tsv"
        ),
        sha256="5dc6ae6f5309fcb06c7dad73c894c2607485b025e6ecb7293a9bcca7a9d07a73",
        format="tsv_freq",
        size_hint="~20 KB",
        license="Public domain",
        citation=(
            "Hamilton, A., Madison, J., & Jay, J. (1788). The Federalist "
            "Papers; Paine, T. (1776). Common Sense; Wollstonecraft, M. "
            "(1792). A Vindication of the Rights of Woman. Project "
            "Gutenberg texts, public domain."
        ),
        genre="persuasive",
        min_corpus_tokens=1_000,
        tags=("english", "persuasive", "essays", "oratory", "public-domain"),
        reference_tokens=301_055,
    ),
    ReferenceCorpusSpec(
        name="ellipse-learner",
        display_name="ELLIPSE - learner English essays (top 1000)",
        language="en",
        description=(
            "Top-1000 word-frequency list from the ELLIPSE corpus "
            "(Crossley et al. 2023): the training split, ~3,911 "
            "argumentative essays (~1.69M tokens) written by English "
            "language learners in US secondary standardized testing "
            "(grades 8-12). An open ICLE-STYLE learner-English reference "
            "for keyness against native/expert English target corpora - "
            "the closed ICLE itself is not redistributable. Note the "
            "non-commercial license before reuse."
        ),
        source_url=(
            "https://raw.githubusercontent.com/waleedmandour/CorpusMind/main/"
            "reference-data/reference-corpora/en/ellipse-learner-top1000.tsv"
        ),
        sha256="7aff609753e04aaa0c3ba1787593bbe4583f97fd5b10384c09988b8bedce6313",
        format="tsv_freq",
        size_hint="~19 KB",
        license="CC-BY-NC-SA-4.0",
        citation=(
            "Crossley, S. A., Tian, Y., Baffour, P., Franklin, A., Kim, "
            "Y., Morris, W., Benner, B., Picou, A., & Boser, U. (2023). "
            "Measuring second language proficiency using the English "
            "Language Learner Insight, Proficiency and Skills Evaluation "
            "(ELLIPSE) Corpus. International Journal of Learner Corpus "
            "Research, 9(2), 248-269."
        ),
        genre="learner",
        min_corpus_tokens=500,
        tags=("english", "learner", "essays", "l2"),
        reference_tokens=1_685_655,
    ),
    # ------------------------------------------------------------------ #
    # v1.2.11: Urdu / Hindi / Farsi reference frequency lists.
    # Derived from wordfreq 3.1.1 (Apache-2.0 package; its bundled
    # frequency data is redistributable under CC BY-SA 4.0 per the
    # wordfreq 3.1.1 documentation, retrieved 2026-10-07). Lists are
    # deterministic for the pinned wordfreq version: regenerate with the
    # same version and the SHA-256 must match. wordfreq's underlying
    # sources (Wikipedia, Leeds Internet Corpus, OPUS OpenSubtitles,
    # ParaCrawl) are CC-licensed; attribution is recorded in the file
    # header and THIRD_PARTY_LICENSES.md. These are KEYNESS baselines,
    # not gold-standard reference corpora - the coverage label says so.
    # ------------------------------------------------------------------ #
    ReferenceCorpusSpec(
        name="urdu-freq-top1000",
        display_name="Urdu word frequency (top 1000)",
        language="ur",
        description=(
            "Top-1000 Urdu word-frequency list derived from wordfreq 3.1.1 "
            "(blended Wikipedia / subtitles / news sources). An openly "
            "licensed keyness baseline for small-to-medium Urdu corpora - "
            "NOT a designed reference corpus; report it as such in Methods."
        ),
        source_url=(
            "https://raw.githubusercontent.com/waleedmandour/CorpusMind/main/"
            "reference-data/reference-corpora/ur/urdu-freq-top1000.tsv"
        ),
        sha256="ffa0a92e7ff70d33ccac58fba01bacbbc2d321b3e96cd1f914fc01d639dc089c",
        format="tsv_freq",
        size_hint="~22 KB",
        license="CC-BY-SA-4.0 (data via wordfreq)",
        citation=(
            "Speer, R., Chin, J., & Lin, A. (2018-2024). wordfreq "
            "(version 3.1.1) [frequency data]. "
            "https://github.com/rspeer/wordfreq - data CC BY-SA 4.0."
        ),
        genre="mixed",
        min_corpus_tokens=1_000,
        tags=("urdu", "frequency", "keyness-baseline"),
        reference_tokens=1_000_000,
    ),
    ReferenceCorpusSpec(
        name="hindi-freq-top1000",
        display_name="Hindi word frequency (top 1000)",
        language="hi",
        description=(
            "Top-1000 Hindi (Devanagari) word-frequency list derived from "
            "wordfreq 3.1.1 (blended Wikipedia / subtitles / news "
            "sources). An openly licensed keyness baseline for "
            "small-to-medium Hindi corpora - NOT a designed reference "
            "corpus; report it as such in Methods."
        ),
        source_url=(
            "https://raw.githubusercontent.com/waleedmandour/CorpusMind/main/"
            "reference-data/reference-corpora/hi/hindi-freq-top1000.tsv"
        ),
        sha256="5d9710dc7b4dcffd4063ea5bb5ab8929cb16de7c99d612f5117cec46c13a3eb9",
        format="tsv_freq",
        size_hint="~24 KB",
        license="CC-BY-SA-4.0 (data via wordfreq)",
        citation=(
            "Speer, R., Chin, J., & Lin, A. (2018-2024). wordfreq "
            "(version 3.1.1) [frequency data]. "
            "https://github.com/rspeer/wordfreq - data CC BY-SA 4.0."
        ),
        genre="mixed",
        min_corpus_tokens=1_000,
        tags=("hindi", "frequency", "keyness-baseline"),
        reference_tokens=1_000_000,
    ),
    ReferenceCorpusSpec(
        name="farsi-freq-top1000",
        display_name="Farsi (Persian) word frequency (top 1000)",
        language="fa",
        description=(
            "Top-1000 Persian word-frequency list derived from wordfreq "
            "3.1.1 (blended Wikipedia / subtitles / news sources). An "
            "openly licensed keyness baseline for small-to-medium Persian "
            "corpora - NOT a designed reference corpus; report it as such "
            "in Methods."
        ),
        source_url=(
            "https://raw.githubusercontent.com/waleedmandour/CorpusMind/main/"
            "reference-data/reference-corpora/fa/farsi-freq-top1000.tsv"
        ),
        sha256="263c05978a80268fe556fc9381e06a62e08428e49dadb268d3f5fba8cc90e67a",
        format="tsv_freq",
        size_hint="~22 KB",
        license="CC-BY-SA-4.0 (data via wordfreq)",
        citation=(
            "Speer, R., Chin, J., & Lin, A. (2018-2024). wordfreq "
            "(version 3.1.1) [frequency data]. "
            "https://github.com/rspeer/wordfreq - data CC BY-SA 4.0."
        ),
        genre="mixed",
        min_corpus_tokens=1_000,
        tags=("farsi", "persian", "frequency", "keyness-baseline"),
        reference_tokens=1_000_000,
    ),
]
