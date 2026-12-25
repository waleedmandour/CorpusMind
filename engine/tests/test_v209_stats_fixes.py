"""v2.0.9 statistical-validity regression tests.

Every test here guards one finding from the v2.0.9 release audit:

1. Keyness N1/N2 were summed AFTER the min_freq filter, so they excluded
   rare words and stopwords (a 3,000-token corpus reported N1≈2,094).
2. A word seen 3 times in the reference was reported with f2=0 (the
   per-corpus SQL filter zeroed it), inflating Log Ratio.
3. Keyness against a bundled reference list used sum(listed_counts) as N2.
4. Collocation MI / t-score / Dice / logDice / ΔP used the raw window-slot
   count while the displayed O, log-likelihood, χ² and Fisher used the
   capped count — one row could contradict itself.
5. Juilland's D used raw part counts, collapsing to spurious lows on
   unequal parts (1,000 vs 100 tokens with identical relative frequency
   scored D≈0.18 instead of 1.0).
6. A non-ASCII Authorization header raised TypeError inside
   secrets.compare_digest and turned a 401 into a 500.
7. The bundled "BE06 top-1000" reference file had unverifiable provenance
   (46 rows, missing ultra-common words); it is replaced by an honest
   wordfreq 3.1.1 list whose registry SHA-256 must match the committed
   file, with the source corpus size carried as ``reference_tokens``.
"""
from __future__ import annotations

import hashlib
import math
from collections import Counter
from collections.abc import MutableMapping
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from stats.measures import juillands_d, log_ratio, mutual_information
from stats.service import compute_keyness
from storage.models import AnnotationVersion, Base, Corpus, Document, Project, Token

REF_DATA = Path(__file__).resolve().parents[2] / "reference-data" / "reference-corpora"


# --------------------------------------------------------------------------- #
# DB helpers
# --------------------------------------------------------------------------- #


async def _seed_tokens(
    engine: AsyncEngine, corpora: dict[str, list[str]],
) -> tuple[async_sessionmaker[AsyncSession], dict[str, str]]:
    """Create Project/Corpus/Document/AnnotationVersion/Token rows.

    Each entry of ``corpora`` is one corpus keyed by a short name. Tokens
    are seeded exactly as ingestion stores them for word tokens
    (is_punct=False, pos!='SPACE') so ``_is_real_token()`` sees them all.
    """
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        proj = Project(name="v209")
        s.add(proj)
        await s.flush()
        ids: dict[str, str] = {}
        for name, words in corpora.items():
            c = Corpus(project_id=proj.id, name=name, language="en")
            s.add(c)
            await s.flush()
            d = Document(corpus_id=c.id, filename=f"{name}.txt", cleaned_text=" ".join(words))
            s.add(d)
            await s.flush()
            v = AnnotationVersion(corpus_id=c.id, model_name="manual")
            s.add(v)
            await s.flush()
            for i, w in enumerate(words):
                s.add(Token(version_id=v.id, document_id=d.id, sentence_idx=0,
                            token_idx=i, text=w, pos="NOUN", is_punct=False))
            ids[name] = c.id
        await s.commit()
    return maker, ids


# --------------------------------------------------------------------------- #
# 1 + 2 — keyness corpus sizes and rare reference counts
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_keyness_N_is_true_corpus_size_not_min_freq_filtered() -> None:
    """N1/N2 must count every real token, including words below min_freq.

    Reproduction of the v2.0.9 finding: a 3,000-token target and a
    60,000-token reference with many rare words reported N1=400 / N2=7,600
    (only the min_freq survivors). The N values must be the true sizes;
    min_freq only gates which words get rows.
    """
    # 3000 tokens: 2 frequent words + 512 rare words (3 < min_freq=5)
    # + filler.
    target = (["alpha"] * 20 + ["beta"] * 20
              + [f"raret{i}" for i in range(512) for _ in range(3)]
              + ["fillerword"] * 1424)
    assert len(target) == 3000
    # 60000 tokens: 2 frequent words + 800 rare words + filler.
    ref = (["alpha"] * 6000 + ["beta"] * 3000
           + [f"rarer{i}" for i in range(800) for _ in range(55)]
           + ["fillerword"] * 7000)
    assert len(ref) == 60000

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    maker, ids = await _seed_tokens(engine, {"t": target, "r": ref})
    async with maker() as s:
        res = await compute_keyness(s, ids["t"], ids["r"], min_freq=5)
        assert res.N1 == 3000, f"N1 must be the true token count, got {res.N1}"
        assert res.N2 == 60000, f"N2 must be the true token count, got {res.N2}"
        # Rare words on BOTH sides still exist in the N totals even though
        # they get no keyword row.
        terms = {kw["term"] for kw in res.positive_keywords + res.negative_keywords}
        assert "raret0" not in terms  # below min_freq in target AND ref
        assert "fillerword" in terms  # above min_freq in both


@pytest.mark.asyncio
async def test_keyness_keeps_rare_reference_count_f2() -> None:
    """A reference word below min_freq must keep its TRUE count (f2=3), not
    be zeroed — the old per-corpus filter reported f2=0 and inflated Log
    Ratio (10.24 instead of 7.64 in the audit's corpus)."""
    target = ["zebra"] * 300 + ["horse"] * 300 + ["common"] * 2400
    ref = (["zebra"] * 3 + ["horse"] * 12000 + ["common"] * 12000
           + [f"refonly{i}" for i in range(600) for _ in range(20)])

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    maker, ids = await _seed_tokens(engine, {"t": target, "r": ref})
    async with maker() as s:
        res = await compute_keyness(s, ids["t"], ids["r"], min_freq=5)
        assert res.N1 == 3000
        assert res.N2 == len(ref)  # 36,003 — every reference token counted — every reference token counted
        hit = [kw for kw in res.positive_keywords if kw["term"] == "zebra"]
        assert hit, "zebra (f1=300) must be tested even though f2=3 < min_freq"
        row = hit[0]
        assert row["f2"] == 3, f"rare reference count must survive, got f2={row['f2']}"
        # The row's Log Ratio must equal the formula evaluated on the true
        # counts — not the smoothed f2=0 value the old filter produced.
        assert math.isclose(
            row["log_ratio"], log_ratio(300, 3, 3000, len(ref)), rel_tol=1e-9
        )
        buggy = log_ratio(300, 0, 3000, len(ref))
        assert row["log_ratio"] < buggy, (
            "preserving the true f2 must LOWER Log Ratio vs the zeroed value"
        )


# --------------------------------------------------------------------------- #
# 3 — reference-list bridge N2 basis
# --------------------------------------------------------------------------- #


class _FakeSpec:
    def __init__(self, reference_tokens: int | None = None) -> None:
        self.reference_tokens = reference_tokens


class _FakeManager:
    def __init__(self, reference_tokens: int | None = None) -> None:
        self._tok = reference_tokens

    def spec(self, name: str) -> _FakeSpec:
        return _FakeSpec(self._tok)


class _FakeResult:
    def __init__(self, rows: list[tuple[str, ...]]) -> None:
        self._rows = rows

    def all(self) -> list[tuple[str, ...]]:
        return self._rows


class _FakeSession:
    def __init__(self, rows: list[tuple[str, ...]]) -> None:
        self._rows = rows

    async def execute(self, stmt: object) -> _FakeResult:
        return _FakeResult(self._rows)


@pytest.mark.asyncio
async def test_bridge_N2_uses_reference_tokens_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    """With reference_tokens metadata the bridge must use it as N2 — not the
    sum of the listed counts (the audit's finding: 397,094 vs the 1M corpus
    the old entry advertised)."""
    from reference_corpus import keyness_bridge

    async def _fake_latest(*a: object) -> str:
        return "vid"

    async def _fake_size(*a: object) -> int:
        return 1000

    monkeypatch.setattr(keyness_bridge, "_latest_version_id", _fake_latest)
    monkeypatch.setattr(keyness_bridge, "_corpus_size", _fake_size)
    monkeypatch.setattr(keyness_bridge, "get_manager", lambda: _FakeManager(1_000_000))
    # Target: 100×word (per-occurrence rows); list carries word=500.
    monkeypatch.setattr(
        keyness_bridge, "load_frequency_list", lambda name: {"word": 500}
    )

    res = await keyness_bridge.compute_keyness_with_reference_list(
        cast(AsyncSession, _FakeSession([("word",)] * 100)),
        "corpus-x", "english-freq-top1000",
    )
    assert res.N2 == 1_000_000
    assert any("reference_tokens" in w for w in res.warnings)


@pytest.mark.asyncio
async def test_bridge_N2_fallback_warns_when_size_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without metadata the bridge falls back to the list total and MUST say
    so in warnings (the old behaviour was silent)."""
    from reference_corpus import keyness_bridge

    async def _fake_latest(*a: object) -> str:
        return "vid"

    async def _fake_size(*a: object) -> int:
        return 1000

    monkeypatch.setattr(keyness_bridge, "_latest_version_id", _fake_latest)
    monkeypatch.setattr(keyness_bridge, "_corpus_size", _fake_size)
    monkeypatch.setattr(keyness_bridge, "get_manager", lambda: _FakeManager(None))
    monkeypatch.setattr(
        keyness_bridge, "load_frequency_list", lambda name: {"word": 500}
    )

    res = await keyness_bridge.compute_keyness_with_reference_list(
        cast(AsyncSession, _FakeSession([("word",)] * 100)),
        "corpus-x", "leipzig-english-news",
    )
    assert res.N2 == 500
    assert any("sum of the listed counts" in w for w in res.warnings)


# --------------------------------------------------------------------------- #
# 4 — collocation measure consistency
# --------------------------------------------------------------------------- #


def test_collocation_measures_use_the_displayed_observed_count() -> None:
    """Every measure in a row must be computable from the row's own O.

    The audit's reproduction: a collocate whose window-slot count exceeded
    the node's corpus frequency passed min_freq on the RAW count while the
    row displayed O=min(o, fx, fy) and MI was computed from the raw count —
    one row contradicting itself. Fixture: node fx=3, collocate fy=3, raw
    window-slot count o=4 → displayed (capped) O=3.
    """
    from stats.measures import delta_p, dice_coefficient, t_score
    from stats.service import _colloc_scan_core

    # Sentence: node c node c node x — node windows (±2) see c four times
    # in total (o=4), while node occurs 3× and c occurs 3× in the corpus.
    rows_raw = [
        (0, 0, 0, "node", False, "NOUN"),
        (0, 0, 1, "c", False, "NOUN"),
        (0, 0, 2, "node", False, "NOUN"),
        (0, 0, 3, "c", False, "NOUN"),
        (0, 0, 4, "node", False, "NOUN"),
        (0, 0, 5, "x", False, "NOUN"),
    ]
    folded_counts = Counter({"node": 3, "c": 3, "x": 1})

    def scan(min_freq: int, measures: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
        return _colloc_scan_core(
            rows_raw,
            node_folded="node",
            fold=str.lower,
            sl=2,
            sr=2,
            fx=3,
            folded_counts=folded_counts,
            N=100_000,
            min_freq=min_freq,
            measures=measures,
            stopword_set=None,
            stop_norm=None,
            inc=[],
            exc=[],
        )

    candidates, _ = scan(3, ["mi", "t_score", "dice", "log_dice",
                             "log_likelihood", "chi_square", "fisher", "delta_p"])
    # The node's self-pairs also co-occur (node–node, same capped O=3);
    # the contract is about the c-collocate row specifically.
    rows_c = [r for r in candidates if r["collocate"] == "c"]
    assert len(rows_c) == 1, "pair with capped O=3 must pass min_freq=3"
    row = rows_c[0]
    assert row["O"] == 3  # capped: min(o=4, fx=3, fy=3)

    fx, fy, N, a, o = 3, 3, 100_000, 3, 4
    # The regression contract: MI/t/Dice/ΔP computed from the DISPLAYED O.
    assert row["mi"] == round(mutual_information(O=a, R=fx, C=fy, N=N), 4)
    assert row["mi"] != round(mutual_information(O=o, R=fx, C=fy, N=N), 4), (
        "MI must NOT use the raw window-slot count any more"
    )
    assert row["t_score"] == round(t_score(O=a, R=fx, C=fy, N=N), 4)
    assert row["dice"] == round(dice_coefficient(joint=a, fx=fx, fy=fy), 4)
    assert row["delta_p_y_given_x"] == round(
        delta_p(joint=a, fx=fx, fy=fy, N=N)[0], 4
    )

    # The min_freq gate runs on the capped count too: a=3 excludes the pair
    # at min_freq=4 even though the raw slot count (4) would have passed.
    candidates2, _ = scan(4, ["mi"])
    assert all(r["collocate"] != "c" for r in candidates2), (
        "c (capped O=3) must be gated out at min_freq=4 even though the raw "
        "window-slot count (4) would have passed the old gate"
    )

    # Capped O and the 2x2-table measures stay mutually consistent.
    b = fx - a
    c = fy - a
    d = N - fx - fy + a
    from stats.measures import log_likelihood_2x2
    assert row["log_likelihood"] == round(log_likelihood_2x2(a, b, c, d), 4)


# --------------------------------------------------------------------------- #
# 4b — CQL collocations: the same consistency rule (third call site)
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_cql_collocations_measures_use_the_displayed_observed_count() -> None:
    """compute_cql_collocations must obey the same rule as _colloc_scan_core.

    The word-collocation fix (finding 4) missed the CQL path: it kept
    gating min_freq on the raw window-slot count o and feeding o into
    MI / t-score / Dice / logDice / ΔP while the row displayed the capped
    O — one row contradicting itself. Fixture: stream "data zebra data" —
    the two node spans make the raw slot count for zebra o=2 while its
    corpus frequency fy=1 caps the joint at a=1.
    """
    from stats.cql_stats import compute_cql_collocations
    from stats.measures import delta_p, dice_coefficient, log_dice, t_score

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    maker, ids = await _seed_tokens(engine, {"cql": ["data", "zebra", "data"]})
    cid = ids["cql"]

    # The capped count drives the min_freq gate: zebra's a=min(2,2,1)=1
    # must be gated out at min_freq=2 even though its raw slot count (2)
    # would have passed the old gate.
    async with maker() as session:
        r = await compute_cql_collocations(session, cid, '[word="data"]',
                                           window=2, min_freq=2)
    assert all(row["collocate"] != "zebra" for row in r["rows"]), (
        "zebra (capped O=1) must be gated out at min_freq=2 even though the "
        f"raw window-slot count (2) would have passed: {r['rows']}")

    # At min_freq=1 the row stays, and every measure must be recomputable
    # from the row's own displayed O.
    async with maker() as session:
        r1 = await compute_cql_collocations(
            session, cid, '[word="data"]', window=2, min_freq=1,
            measures=["mi", "t_score", "dice", "log_dice", "delta_p"])
    await engine.dispose()
    zebra = next(row for row in r1["rows"] if row["collocate"] == "zebra")
    assert zebra["O"] == 1 and zebra["fx"] == 2 and zebra["fy"] == 1
    assert zebra["N"] == 3
    a, fx, fy, N = zebra["O"], zebra["fx"], zebra["fy"], zebra["N"]
    assert math.isclose(zebra["mi"], mutual_information(O=a, R=fx, C=fy, N=N),
                        abs_tol=1e-4), zebra
    assert math.isclose(zebra["t_score"], t_score(O=a, R=fx, C=fy, N=N),
                        abs_tol=1e-4), zebra
    assert math.isclose(zebra["dice"], dice_coefficient(joint=a, fx=fx, fy=fy),
                        abs_tol=1e-4), zebra
    assert math.isclose(zebra["log_dice"], log_dice(joint=a, fx=fx, fy=fy),
                        abs_tol=1e-4), zebra
    dp_yx, dp_xy = delta_p(joint=a, fx=fx, fy=fy, N=N)
    assert math.isclose(zebra["delta_p_y_given_x"], dp_yx, abs_tol=1e-4), zebra
    assert math.isclose(zebra["delta_p_x_given_y"], dp_xy, abs_tol=1e-4), zebra


# 5 — Juilland's D normalization
# --------------------------------------------------------------------------- #


def test_juillands_d_uses_relative_frequencies_with_sizes() -> None:
    """Identical relative frequency over 1,000 and 100 tokens → D = 1.0.

    Raw counts gave D≈0.18 (the audit's reproduction); DP over the same
    parts already gave 0.0. Equal-sized parts must keep the old value
    (CV is scale-invariant), so the change only bites on unequal parts.
    """
    # 100 tokens and 10 tokens, term split 50/50 → same relative frequency.
    d = juillands_d([50, 5], sizes=[100, 10])
    assert math.isclose(d, 1.0, abs_tol=1e-9)

    # Unequal distribution across unequal parts is still penalised.
    d2 = juillands_d([100, 1], sizes=[1000, 100])
    assert 0.0 <= d2 < 0.7

    # Backwards compatibility: no sizes → raw counts (equal-parts assumption).
    assert juillands_d([10, 10, 10, 10]) == 1.0
    assert juillands_d([10, 0, 0, 0]) < 1.0
    # Equal sizes ≡ raw counts (scale invariance of CV).
    assert math.isclose(
        juillands_d([10, 0, 0, 0], sizes=[10, 10, 10, 10]),
        juillands_d([10, 0, 0, 0]),
        rel_tol=1e-12,
    )


def test_juillands_d_warns_on_degenerate_sizes() -> None:
    """A length-mismatched or non-positive ``sizes`` must not fall back to
    raw counts silently — the caller has to be able to see that the
    documented normalization was skipped."""
    from structlog.testing import capture_logs

    with capture_logs() as logs:
        d = juillands_d([50, 5], sizes=[100, 0])
    assert any(e.get("event") == "juillands_d_sizes_degenerate_fallback"
               for e in logs), logs
    # Behaviour is unchanged: the raw-count fallback still answers.
    assert 0.0 <= d <= 1.0

    with capture_logs() as logs:
        juillands_d([50, 5], sizes=[100])
    assert any(e.get("event") == "juillands_d_sizes_degenerate_fallback"
               for e in logs), logs

    # No sizes → documented backwards-compat path, no warning.
    with capture_logs() as logs:
        juillands_d([50, 5])
    assert not logs, logs


# --------------------------------------------------------------------------- #
# 6 — non-ASCII Authorization header → 401, never 500
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_non_ascii_authorization_header_returns_401(monkeypatch: pytest.MonkeyPatch) -> None:
    """`compare_digest` raised TypeError on non-ASCII header values — the
    server returned 500. It must return 401 for any header bytes.

    Real servers (uvicorn/h11) deliver header values as raw bytes, so the
    request goes through the raw ASGI interface with the header latin-1
    encoded — exactly what `Authorization: Bearer café` looks like on the
    wire. (httpx refuses to SEND such headers itself, which is why the
    original crash was only reachable with a hand-rolled client.) The
    happy path (correct ASCII token → 200) is covered by
    tests/test_issue_8_9.py::test_issue8_api_accepts_correct_token.
    """
    monkeypatch.setenv("CORPUSMIND_HOST", "0.0.0.0")
    monkeypatch.setenv("CORPUSMIND_AUTH_TOKEN", "secret-lab-token-123")
    from app.settings import get_settings
    get_settings.cache_clear()
    from app.main import app

    async def receive() -> dict[str, object]:
        return {"type": "http.request", "body": b"", "more_body": False}

    messages: list[MutableMapping[str, Any]] = []

    async def send(msg: MutableMapping[str, Any]) -> None:
        messages.append(msg)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/v1/projects",
        "raw_path": b"/api/v1/projects",
        "query_string": b"",
        "headers": [
            (b"host", b"test"),
            (b"authorization", "Bearer café-ñ".encode("latin-1")),
        ],
        "client": ("203.0.113.9", 12345),
        "server": ("testserver", 80),
    }
    await app(scope, receive, send)
    status = next(m["status"] for m in messages if m["type"] == "http.response.start")
    assert status == 401, "non-ASCII wrong token must be rejected, not crash"
    get_settings.cache_clear()


# --------------------------------------------------------------------------- #
# 7 — bundled reference provenance
# --------------------------------------------------------------------------- #


def test_english_freq_list_sha256_matches_registry() -> None:
    from reference_corpus.registry import BUNDLED_REFERENCES

    spec = next(r for r in BUNDLED_REFERENCES if r.name == "english-freq-top1000")
    path = REF_DATA / "en" / "english-freq-top1000.tsv"
    assert path.is_file()
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert spec.sha256 == digest, (
        "registry sha256 does not match the committed english-freq-top1000.tsv "
        "- refresh the list (wordfreq 3.1.1) and re-pin the hash"
    )
    # The mislabelled BE06 file is gone.
    assert not (REF_DATA / "en" / "be06-freq-top1000.tsv").exists()


def test_english_freq_list_is_a_real_top_1000_baseline() -> None:
    from reference_corpus.registry import BUNDLED_REFERENCES

    assert any(r.name == "english-freq-top1000" for r in BUNDLED_REFERENCES)
    rows: list[tuple[str, int]] = []
    for line in (REF_DATA / "en" / "english-freq-top1000.tsv").read_text(
        encoding="utf-8"
    ).splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        assert len(parts) >= 2
        rows.append((parts[0], int(parts[1])))
    assert len(rows) == 1000, f"expected 1000 types, got {len(rows)}"
    freqs = [f for _, f in rows]
    assert freqs == sorted(freqs, reverse=True)
    # Ultra-common function words must be present (the old BE06-labelled
    # file lacked "i", "are", "his", "said" — impossible for any real list).
    words = {w for w, _ in rows}
    for common in ("the", "and", "i", "you", "it", "we", "can", "will"):
        assert common in words, f"'{common}' missing from the English baseline"


def test_reference_tokens_metadata_present_for_documented_lists() -> None:
    from reference_corpus.registry import BUNDLED_REFERENCES

    by_name = {r.name: r.reference_tokens for r in BUNDLED_REFERENCES}
    # wordfreq lists are per-million normalized → 1M-token basis.
    for name in ("english-freq-top1000", "urdu-freq-top1000",
                 "hindi-freq-top1000", "farsi-freq-top1000"):
        assert by_name[name] == 1_000_000, name
    # Corpus-derived lists: the exact source totals recovered from their
    # per_million columns (cross-checked against the stated description).
    assert by_name["pd-persuasive"] == 301_055
    assert by_name["ellipse-learner"] == 1_685_655
    assert by_name["dialectal-arabic-tweets"] == 1_964_334
    # Full-corpus entries are ingested as real corpora; metadata stays None.
    assert by_name["bnc-baby"] is None
