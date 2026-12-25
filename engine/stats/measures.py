"""
Corpus statistics — formulas verbatim from the CorpusMind mission §12.

Each function is pure, typed, and unit-testable against published worked
examples. This is not a place for "creative" deviations: a wrong constant in
a keyness formula is a silent, serious validity bug (§17).

Conventions (matching the mission):
  O = observed joint frequency
  E = expected frequency under independence
  N = corpus size
  R, C = row / column marginal frequencies (R = node freq, C = collocate freq)
  f1, N1 = freq + size of target corpus (keyness)
  f2, N2 = freq + size of reference corpus (keyness)
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import structlog

# --------------------------------------------------------------------------- #
# Collocation measures
# --------------------------------------------------------------------------- #


def expected_joint(R: int, C: int, N: int) -> float:
    """E = R·C / N  within the chosen span (Church & Hanks 1990)."""
    if N <= 0:
        raise ValueError("N must be positive")
    return (R * C) / N


def mutual_information(O: float, R: int, C: int, N: int) -> float:
    """MI = log2(O / E)  (Church & Hanks 1990)."""
    if O <= 0:
        return float("-inf")
    return math.log2(O / expected_joint(R, C, N))


def t_score(O: float, R: int, C: int, N: int) -> float:
    """T = (O − E) / sqrt(O)."""
    if O <= 0:
        return 0.0
    return (O - expected_joint(R, C, N)) / math.sqrt(O)


def dice_coefficient(joint: int, fx: int, fy: int) -> float:
    """Dice = 2·f(x,y) / (f(x) + f(y))."""
    denom = fx + fy
    if denom <= 0:
        return 0.0
    return (2 * joint) / denom


def log_dice(joint: int, fx: int, fy: int) -> float:
    """LogDice = 14 + log2( 2·f(x,y) / (f(x) + f(y)) )  (Rychlý 2008).

    The +14 constant keeps the score in a friendly range for ranking.
    """
    d = dice_coefficient(joint, fx, fy)
    if d <= 0:
        return float("-inf")
    return 14 + math.log2(d)


def log_likelihood_2x2(a: int, b: int, c: int, d: int) -> float:
    """G² = 2 · Σ Oᵢⱼ · ln(Oᵢⱼ / Eᵢⱼ)  over the 2×2 contingency table (Dunning 1993).

    Cells (a, b, c, d) are the four observed counts:
        a = node-with-collocate        b = node-without-collocate
        c = collocate-without-node     d = neither
    """
    total = a + b + c + d
    if total <= 0:
        return 0.0

    # row / column marginals
    r1, r2 = a + b, c + d
    c1, c2 = a + c, b + d

    def cell(o: int, e: float) -> float:
        return 0.0 if o == 0 else o * math.log(o / e)

    e_a = (r1 * c1) / total
    e_b = (r1 * c2) / total
    e_c = (r2 * c1) / total
    e_d = (r2 * c2) / total

    return 2 * (cell(a, e_a) + cell(b, e_b) + cell(c, e_c) + cell(d, e_d))


def chi_square_2x2(a: int, b: int, c: int, d: int) -> float:
    """Pearson χ² on the 2×2 contingency table."""
    total = a + b + c + d
    if total <= 0:
        return 0.0
    r1, r2 = a + b, c + d
    c1, c2 = a + c, b + d

    def term(o: int, e: float) -> float:
        return 0.0 if e == 0 else ((o - e) ** 2) / e

    return (
        term(a, (r1 * c1) / total)
        + term(b, (r1 * c2) / total)
        + term(c, (r2 * c1) / total)
        + term(d, (r2 * c2) / total)
    )


def delta_p(joint: int, fx: int, fy: int, N: int) -> tuple[float, float]:
    """ΔP = P(y|x) − P(y|¬x), returned in both directions (Gries 2013; Ellis 2007).

    Returns (delta_p_y_given_x, delta_p_x_given_y).
    """
    if fx <= 0 or fy <= 0 or N <= 0:
        return 0.0, 0.0
    # P(y|x) = joint / fx ; P(y|¬x) = (fy - joint) / (N - fx)
    p_y_given_x = joint / fx
    p_y_given_not_x = (fy - joint) / (N - fx) if (N - fx) > 0 else 0.0
    # P(x|y) = joint / fy ; P(x|¬y) = (fx - joint) / (N - fy)
    p_x_given_y = joint / fy
    p_x_given_not_y = (fx - joint) / (N - fy) if (N - fy) > 0 else 0.0
    return p_y_given_x - p_y_given_not_x, p_x_given_y - p_x_given_not_y


# --------------------------------------------------------------------------- #
# Keyness — significance + effect size
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class KeynessRow:
    """One row of a keyness comparison. `measures` carries every computed score
    so the UI can sort/rank by any combination, per §8.7."""
    term: str
    f1: int           # freq in target corpus
    f2: int           # freq in reference corpus
    N1: int           # target corpus size
    N2: int           # reference corpus size
    measures: dict[str, float]


def _norm_freq(f: int | float, N: int) -> float:
    """Per-million-words normalized frequency."""
    return (f / N) * 1_000_000 if N > 0 else 0.0


def log_ratio(f1: int, f2: int, N1: int, N2: int) -> float:
    """Log Ratio = log2( (f1/N1) / (f2/N2) )  (Hardie 2014) — effect size.

    Zero cells use the 0.5 substitution (Hardie 2014; same continuity
    correction odds_ratio applies via Haldane–Anscombe), so the result is
    always finite and rankable — and JSON-safe (±inf is not valid JSON and
    breaks JSON.parse clients). Interpretation: each unit = a doubling of
    the relative-frequency ratio; negative = less frequent in the target."""
    if N1 <= 0 or N2 <= 0:
        return 0.0
    if f1 <= 0 and f2 <= 0:
        return 0.0
    f1s = max(f1, 0.5)
    f2s = max(f2, 0.5)
    return math.log2((f1s / N1) / (f2s / N2))


def pct_diff(f1: int, f2: int, N1: int, N2: int) -> float:
    """%DIFF = ((norm_f1 − norm_f2) / norm_f2) × 100  (Gabrielatos & Marchi 2012).

    The 0.5 substitution applies to the REFERENCE frequency only — the
    denominator is the only cell that can make %DIFF infinite. Substituting
    the numerator too distorted already-finite values: a word absent from
    the target (f1 = 0) scored −90% instead of exactly −100%. With f1 = 0
    the raw zero is kept, so the result is exactly −100.0; a word absent
    from the reference (f2 = 0) is scored against 0.5/N2, keeping %DIFF
    finite (and JSON-safe) across the whole battery. Words absent from
    BOTH corpora return 0.0."""
    if N1 <= 0 or N2 <= 0:
        return 0.0
    if f1 <= 0 and f2 <= 0:
        return 0.0
    nf1 = _norm_freq(f1, N1)
    nf2 = _norm_freq(max(f2, 0.5), N2)
    return ((nf1 - nf2) / nf2) * 100


def simple_maths(f1: int, f2: int, N1: int, N2: int, *, smooth: float = 1.0) -> float:
    """Simple Maths = (norm_f1 + SMOOTH) / (norm_f2 + SMOOTH)  (Kilgarriff 2009)."""
    nf1, nf2 = _norm_freq(f1, N1), _norm_freq(f2, N2)
    return (nf1 + smooth) / (nf2 + smooth)


def odds_ratio(f1: int, f2: int, N1: int, N2: int) -> float:
    """Odds Ratio = (f1 · (N2−f2)) / (f2 · (N1−f1))."""
    denom = f2 * (N1 - f1)
    if denom <= 0:
        return float("inf") if f1 > 0 else 0.0
    return (f1 * (N2 - f2)) / denom


def odds_ratio_haldane(f1: int, f2: int, N1: int, N2: int) -> float:
    """Odds Ratio with the Haldane–Anscombe 0.5 continuity correction,
    applied automatically whenever any of the four cells is zero
    (standard practice — the raw OR is undefined/infinite there).
    Identical to :func:`odds_ratio` when no cell is zero."""
    b, d = N1 - f1, N2 - f2
    if f1 > 0 and f2 > 0 and b > 0 and d > 0:
        return odds_ratio(f1, f2, N1, N2)
    return ((f1 + 0.5) * (d + 0.5)) / ((f2 + 0.5) * (b + 0.5))


def fisher_exact_2x2(a: int, b: int, c: int, d: int) -> float:
    """Two-tailed Fisher's exact test on the 2×2 table (hypergeometric).

    Sum of the probabilities of every table (same marginals) whose
    probability is ≤ the observed table's — the standard 'sum of tables not
    more likely' definition. Computed in log-space via lgamma so large
    marginals don't overflow. Sparse-data-safe where χ²/LL are not.
    """
    total = a + b + c + d
    if total <= 0:
        return 0.0
    row1, col1 = a + b, a + c

    def log_hypge(x: int) -> float:
        # log P(x) = log C(row1, x) + log C(total-row1, col1-x) - log C(total, col1)
        def log_choose(n: int, k: int) -> float:
            if k < 0 or k > n:
                return float("-inf")
            return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)
        return log_choose(row1, x) + log_choose(total - row1, col1 - x) - log_choose(total, col1)

    a_min = max(0, row1 + col1 - total)
    a_max = min(row1, col1)
    if a_max < a_min:
        return 0.0
    p_obs = log_hypge(a)
    # tables at least as extreme as the observed one (± log tolerance)
    log_sum = float("-inf")
    for x in range(a_min, a_max + 1):
        lp = log_hypge(x)
        if lp <= p_obs + 1e-9:
            # log-space running sum
            if lp == float("-inf"):
                continue
            log_sum = lp if log_sum == float("-inf") else (
                max(log_sum, lp) + math.log1p(math.exp(min(lp, log_sum) - max(lp, log_sum)))
            )
    return min(1.0, math.exp(log_sum)) if log_sum != float("-inf") else 0.0


def chi2_min_expected(a: int, b: int, c: int, d: int) -> float:
    """Smallest expected cell count of the 2×2 table — the Cochran validity
    diagnostic for χ² (all expected cells should be ≥ 5). Callers surface it
    as a warning flag instead of silently trusting χ² on sparse tables."""
    total = a + b + c + d
    if total <= 0:
        return 0.0
    r1, r2 = a + b, c + d
    c1, c2 = a + c, b + d
    return min(r1 * c1, r1 * c2, r2 * c1, r2 * c2) / total


def keyness_ll(f1: int, f2: int, N1: int, N2: int) -> float:
    """Log-likelihood for keyness — 2×2 table where the two corpora are the rows
    and the term-vs-other is the column."""
    return log_likelihood_2x2(a=f1, b=N1 - f1, c=f2, d=N2 - f2)


def keyness_chi2(f1: int, f2: int, N1: int, N2: int) -> float:
    return chi_square_2x2(a=f1, b=N1 - f1, c=f2, d=N2 - f2)


def compute_keyness_row(
    term: str,
    f1: int,
    f2: int,
    N1: int,
    N2: int,
    *,
    smooth: float = 1.0,
) -> KeynessRow:
    """Compute the full §12 keyness battery for one term."""
    measures = {
        "log_likelihood": keyness_ll(f1, f2, N1, N2),
        "chi_square": keyness_chi2(f1, f2, N1, N2),
        "log_ratio": log_ratio(f1, f2, N1, N2),
        "pct_diff": pct_diff(f1, f2, N1, N2),
        "simple_maths": simple_maths(f1, f2, N1, N2, smooth=smooth),
        # Haldane–Anscombe-corrected so zero cells yield a finite, rankable
        # value instead of ±inf (v1.0.1 linguistics QA).
        "odds_ratio": odds_ratio_haldane(f1, f2, N1, N2),
    }
    return KeynessRow(term=term, f1=f1, f2=f2, N1=N1, N2=N2, measures=measures)


def split_keywords_by_direction(
    rows: Sequence[tuple[KeynessRow, float, float]],
    *,
    limit: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split fully-scored keyness rows into positive/negative keyword dicts.

    `rows` are (row, log_likelihood, log_ratio) triples read from the FULL
    measure battery (before any requested measure-subset filtering) and
    already sorted by log_likelihood descending. G² is UNSIGNED, so the
    positive/negative direction must come from the signed effect size
    (log_ratio, Hardie 2014): positive = log_ratio > 0, negative =
    log_ratio < 0, and a term with log_ratio == 0 appears in neither list.
    Both lists keep the log_likelihood-descending order and are truncated
    to `limit` — callers run the Benjamini–Hochberg step over ALL tested
    terms before this split, so truncation here never affects q_bh.
    """
    positive: list[dict[str, Any]] = []
    negative: list[dict[str, Any]] = []
    for row, _ll, lr in rows:
        entry: dict[str, Any] = {"term": row.term, "f1": row.f1, "f2": row.f2, **row.measures}
        if lr > 0:
            positive.append(entry)
        elif lr < 0:
            negative.append(entry)
    return positive[:limit], negative[:limit]


def p_value_ll(ll: float) -> float:
    """Exact p-value for one degree of freedom: survival function of χ²(1).

    LL/G² is asymptotically χ²₁ under H₀ (Dunning 1993); the survival
    function of χ²(1) is p = erfc(sqrt(ll / 2)) — exact to float precision
    with the stdlib alone (no scipy)."""
    if ll <= 0:
        return 1.0
    return math.erfc(math.sqrt(ll / 2.0))


def benjamini_hochberg(p_values: list[float]) -> list[float]:
    """BH step-up q-values (Benjamini & Hochberg 1995), order-preserving.

    Returns one q per input, in input order. q_i = min over ranks j >= rank_i
    of (n / j) · p_(j), computed as a running minimum from the largest p down.
    Controls the expected false discovery rate at the level the caller
    compares q against (conventionally 0.05)."""
    n = len(p_values)
    if n == 0:
        return []
    order = sorted(range(n), key=lambda i: p_values[i])
    q = [0.0] * n
    running = 1.0
    for rank_from_top, idx in enumerate(reversed(order), start=1):
        rank = n - rank_from_top + 1
        running = min(running, p_values[idx] * n / rank)
        q[idx] = min(1.0, running)
    return q


# --------------------------------------------------------------------------- #
# Dispersion
# --------------------------------------------------------------------------- #


def juillands_d(freqs: list[int], sizes: list[int] | None = None) -> float:
    """Juilland's D = 1 − (CV / sqrt(n−1)) across n corpus parts. Range 0–1, higher = more even.

    v2.0.9: when ``sizes`` (per-part token totals) is given, D is computed
    over the per-part RELATIVE frequencies (fᵢ / sizeᵢ) — the textbook
    definition, which is what makes D comparable across parts of unequal
    length. The coefficient of variation is scale-invariant, so equal-sized
    parts give exactly the same value as the old raw-count computation;
    unequal parts previously collapsed to spuriously low D (two parts with
    identical relative frequency but 1,000 vs 100 tokens scored D≈0.18
    instead of 1.0). Without ``sizes`` the raw counts are used (equal-parts
    assumption), so existing callers keep their behaviour.

    v2.0.9 audit follow-up: ``sizes`` that is length-mismatched or contains
    a non-positive part size previously triggered the raw-count fallback
    SILENTLY — the caller had no way to know the documented normalization
    did not happen. The fallback is kept (zero-token parts are degenerate
    but the call should still answer), but it now logs a warning naming the
    reason, so a downstream surprise is diagnosable instead of silent.
    """
    n = len(freqs)
    if n < 2:
        return 1.0
    values: list[float] = list(freqs)
    if sizes is not None and len(sizes) == n and all(s > 0 for s in sizes):
        values = [f / s for f, s in zip(freqs, sizes, strict=True)]
    elif sizes is not None:
        structlog.get_logger(__name__).warning(
            "juillands_d_sizes_degenerate_fallback",
            reason=(
                "sizes was provided but is length-mismatched or contains a "
                "non-positive part size; falling back to raw counts "
                "(equal-parts assumption)"
            ),
            n_parts=n,
            n_sizes=len(sizes),
            sizes=list(sizes),
        )
    mean = sum(values) / n
    if mean == 0:
        return 0.0
    var = sum((v - mean) ** 2 for v in values) / n
    sd = math.sqrt(var)
    cv = sd / mean
    return max(0.0, 1 - (cv / math.sqrt(n - 1)))


def gries_dp(observed: list[int], sizes: list[int] | None = None) -> float:
    """Gries' DP = 0.5 · Σ |observed_proportionᵢ − expected_proportionᵢ|  (Gries 2008).

    `observed` is the per-part raw frequencies. Expected proportions are the
    part SIZES as a share of the corpus (sizeᵢ / Σsize) when ``sizes`` is
    given — the correct treatment for corpora of unequal document lengths —
    and fall back to uniform (1/n_parts) when it is not.
    """
    n = len(observed)
    if n == 0:
        return 0.0
    total = sum(observed)
    if total == 0:
        return 0.0
    if sizes is not None:
        size_total = sum(sizes)
        if size_total <= 0 or len(sizes) != n:
            expected = 1.0 / n
        else:
            expected = None  # per-part, computed in the loop below
    else:
        expected = 1.0 / n

    acc = 0.0
    for i, f in enumerate(observed):
        e = (sizes[i] / size_total) if expected is None else expected
        acc += abs((f / total) - e)
    return 0.5 * acc


def gries_dp_norm(observed: list[int], sizes: list[int] | None = None) -> float:
    """DP-norm = DP / (1 − min(sᵢ))  (Lijffijt & Gries 2012; Gries 2020, Eq. 13)
    — bounded in [0, 1] for any part sizes, because max DP = 1 − min(sᵢ) (the
    item concentrated entirely in the smallest part). For equal-sized parts
    (min(sᵢ) = 1/n) this coincides with the familiar DP·n/(n−1) — the form
    Gries (2008) proposed, valid only for equal-sized parts. Returns plain
    DP when n < 2.

    Zero-size parts (empty documents) are excluded from the minimum: DP is
    maximal when ALL occurrences sit in the smallest part, and a part with no
    tokens cannot hold any occurrence, so it cannot be the part that bounds
    the maximum — including it would under-state the normalization (e.g.
    [0,10,0] over parts 0/50/50 scored 0.5 instead of 1.0). If fewer than two
    parts have tokens there is nothing to normalize and plain DP (necessarily
    0) is returned."""
    n = len(observed)
    dp = gries_dp(observed, sizes)
    if n < 2:
        return dp
    if sizes is not None and sum(sizes) > 0 and len(sizes) == n:
        positive = [s for s in sizes if s > 0]
        if len(positive) < 2:
            return dp
        s_min = min(positive) / sum(sizes)
    else:
        s_min = 1.0 / n
    return dp / (1.0 - s_min)


# --------------------------------------------------------------------------- #
# Lexical variation
# --------------------------------------------------------------------------- #


def type_token_ratio(tokens: list[str]) -> float:
    if not tokens:
        return 0.0
    return len(set(tokens)) / len(tokens)


def mattr(tokens: list[str], *, window: int = 50) -> float:
    """Moving-Average TTR (Covington & McFall 2010): mean TTR over every
    consecutive `window`-token window, advanced one token at a time.
    Falls back to raw TTR when the input is shorter than the window.
    O(n) via an incremental window counter."""
    n = len(tokens)
    if n == 0:
        return 0.0
    if n <= window:
        return type_token_ratio(tokens)
    from collections import Counter

    counts: Counter = Counter(tokens[:window])
    ttr_sum = len(counts) / window
    for i in range(window, n):
        old = tokens[i - window]
        counts[old] -= 1
        if counts[old] == 0:
            del counts[old]
        counts[tokens[i]] += 1
        ttr_sum += len(counts) / window
    return ttr_sum / (n - window + 1)


def _mtld_half(tokens: list[str], threshold: float) -> float:
    from collections import Counter

    types: Counter = Counter()
    run_len = 0
    factors = 0.0
    for t in tokens:
        run_len += 1
        types[t] += 1
        if len(types) / run_len <= threshold:
            factors += 1.0
            types = Counter()
            run_len = 0
    if run_len > 0:
        ttr = len(types) / run_len
        # partial factor: linear interpolation of the unfinished factor
        factors += (1.0 - ttr) / (1.0 - threshold)
    return factors


def mtld(tokens: list[str], *, threshold: float = 0.72) -> float:
    """Measure of Textual Lexical Diversity (McCarthy & Jarvis 2010): the
    number of factor-runs (TTR falling to `threshold`) per 100 tokens,
    averaged over the forward and backward pass."""
    if not tokens:
        return 0.0
    forward = _mtld_half(tokens, threshold)
    backward = _mtld_half(list(reversed(tokens)), threshold)
    if forward == 0 or backward == 0:
        return 0.0
    return len(tokens) / ((forward + backward) / 2.0)


def guiraud(tokens: list[str]) -> float:
    """Guiraud's Root TTR = types / √tokens — a size-robust one-number index."""
    n = len(tokens)
    if n == 0:
        return 0.0
    return len(set(tokens)) / math.sqrt(n)


def sttr(tokens: list[str], *, chunk_size: int = 1000) -> float:
    """Standardized TTR — mean TTR over fixed-size consecutive chunks.

    Raw TTR is highly sample-size-sensitive; STTR (Baker 1988 / Richards 1987)
    is the comparably valid default (§8.5). Falls back to raw TTR if the input
    is shorter than one chunk.
    """
    if not tokens:
        return 0.0
    if len(tokens) <= chunk_size:
        return type_token_ratio(tokens)
    chunks = [tokens[i : i + chunk_size] for i in range(0, len(tokens), chunk_size)]
    # drop the trailing short chunk so it doesn't drag the mean (standard practice)
    full = [c for c in chunks if len(c) == chunk_size]
    if not full:
        return type_token_ratio(tokens)
    return sum(type_token_ratio(c) for c in full) / len(full)


def hd_d(tokens: list[str], *, sample_size: int = 42) -> float:
    """HD-D (McCarthy & Jarvis 2010) — hypergeometric distribution diversity.

    HD-D = (Σ_types (1 − P(X_t = 0))) / 42, where P(X_t = 0) is the hypergeometric
    probability that a type with frequency f never appears in a random 42-token
    sample from N tokens. The sum is the expected number of types in the sample
    (E[V(42)]); dividing by 42 puts the index on the standard 0–1 scale (500
    all-distinct tokens → 1.0). Matches the published `lexical-diversity`
    implementation (Σ(1−P0)/42). Texts ≤ 42 tokens fall back to raw TTR, because
    a 42-token sample then covers the whole text.

    Raises ValueError if sample_size < 1 (an empty sample has no defined
    expected type count); the result is clamped to ≤ 1.0 against float noise
    on the all-distinct upper bound (1.0000000000000062 → 1.0).
    """
    from collections import Counter
    from math import prod

    if sample_size < 1:
        raise ValueError("sample_size must be at least 1")
    n = len(tokens)
    if n == 0:
        return 0.0
    b = min(sample_size, n)
    if n <= sample_size:
        return len(set(tokens)) / n
    total = 0.0
    for f in Counter(tokens).values():
        # P(X=0) via a stable, overflow-free product.
        p0 = prod((n - f - i) / (n - i) for i in range(b))
        total += 1.0 - p0
    return min(1.0, total / b)
