# CorpusMind Methodology Reference

> Researcher-facing transparency document. Every statistical measure CorpusMind
> computes is defined here, with the exact formula, citation, and the worked
> example used in the unit tests. If a measure is not in this document, it is
> not in the product.
>
> This file is the source of truth for `engine/stats/measures.py`. The Python
> implementations must match the formulas here exactly — a wrong constant is a
> silent, serious validity bug.

## Notation

| Symbol | Meaning |
| --- | --- |
| `O` | Observed joint frequency of node + collocate (within the chosen span) |
| `E` | Expected frequency under independence |
| `R`, `C` | Row / column marginal frequencies (R = node freq, C = collocate freq) |
| `N` | Corpus size (in tokens) |
| `f1`, `N1` | Frequency and size of the **target** corpus (keyness) |
| `f2`, `N2` | Frequency and size of the **reference** corpus (keyness) |
| `f(x, y)` | Joint frequency of x and y |
| `f(x)`, `f(y)` | Marginal frequencies of x and y |

---

## Collocation measures

### Mutual Information (MI) — Church & Hanks (1990)

$$\text{MI} = \log_2\!\left(\frac{O}{E}\right), \quad E = \frac{R \cdot C}{N}$$

- **Use:** collocation strength
- **Sign:** positive when the pair co-occurs more than chance, zero at independence, negative when under-represented
- **Caveat:** unstable for low-frequency pairs (small `O` → large MI). Always pair with a frequency filter and a significance test.

**Reference:** Church, K. W., & Hanks, P. (1990). Word association norms, mutual information, and lexicography. *Computational Linguistics*, 16(1), 22–29.

### T-score

$$T = \frac{O - E}{\sqrt{O}}$$

- **Use:** collocation strength (significance-flavored)
- **Sign:** same as MI; positive above chance, negative below
- **Caveat:** technically a t-statistic without the full degrees-of-freedom machinery; widely used in corpus linguistics as a ranking score. Prefer log-likelihood for formal significance testing.

### Log-likelihood (G²) — Dunning (1993)

$$G^2 = 2 \sum_{ij} O_{ij} \ln\!\left(\frac{O_{ij}}{E_{ij}}\right)$$

computed over the 2×2 contingency table:

|  | Collocate present | Collocate absent | Row total |
|---|---|---|---|
| Node present | `a` | `b` | `a + b` |
| Node absent | `c` | `d` | `c + d` |
| Col total | `a + c` | `b + d` | `a + b + c + d` |

with `E_ij = (row_i_total × col_j_total) / grand_total`.

- **Use:** collocation and keyness significance
- **Distribution:** approximately χ² with 1 degree of freedom
- **Why preferred over χ²:** handles zero cells gracefully (a zero `O_ij` contributes 0 to the sum), which χ² does not

**Reference:** Dunning, T. (1993). Accurate methods for the statistics of surprise and coincidence. *Computational Linguistics*, 19(1), 61–74.

**Worked example (verified, in `tests/test_measures.py`):**
For `a=10, b=990, c=5, d=995` (total = 2000):
- `E_a = E_c = 1000 × 15 / 2000 = 7.5`
- `E_b = E_d = 1000 × 1985 / 2000 = 992.5`
- `G² = 2 × [10·ln(10/7.5) + 990·ln(990/992.5) + 5·ln(5/7.5) + 995·ln(995/992.5)]`
- `G² ≈ 1.7116`

### Dice coefficient

$$\text{Dice} = \frac{2 \cdot f(x, y)}{f(x) + f(y)}$$

- **Use:** collocation strength
- **Range:** [0, 1]
- **Property:** symmetric in x and y

### LogDice — Rychlý (2008)

$$\text{LogDice} = 14 + \log_2\!\left(\frac{2 \cdot f(x, y)}{f(x) + f(y)}\right)$$

- **Use:** collocation strength (the `+14` constant keeps the score in a friendly range for ranking, centered around 0–14 for typical collocations)
- **Property:** symmetric; the standard measure used by Sketch Engine

**Reference:** Rychlý, P. (2008). A lexicographer-friendly association score. *Proceedings of the Second Workshop on Recent Advances in Slavonic Natural Language Processing*.

### Chi-square (χ²)

$$\chi^2 = \sum_{ij} \frac{(O_{ij} - E_{ij})^2}{E_{ij}}$$

over the same 2×2 table as G².

- **Use:** collocation and keyness significance
- **Distribution:** χ² with 1 degree of freedom
- **Caveat:** unreliable when any expected cell count is < 5; prefer G² in that case
- **v1.0.1:** every collocation row now carries `chi2_min_expected` (the smallest
  expected cell count), and the UI surfaces a Cochran-rule warning when it is
  below 5

### Fisher's exact test (v1.0.1)

Two-tailed hypergeometric test on the same 2×2 table: the sum of the
probabilities of all tables (with the same marginals) whose probability is
less than or equal to the observed table's. Computed in log-space via
`lgamma` so large marginals do not overflow.

- **Use:** collocation significance for sparse pairs, where χ²/G² validity
  conditions fail (expected cells < 5)
- **Range:** [0, 1] — a p-value, not a strength score; lower = stronger association
- **Why it matters:** exact test — no distributional assumptions — the standard
  choice for distinctive collexeme analysis (Stefanowitsch & Gries 2003)

**Reference:** Pedersen, T. (1996). Fishing for exactness. *Proceedings of the SAS Users Group*.

### Collocation marginals convention (v1.0.1)

The marginals used by every collocation measure are **whole-corpus
frequencies** (the Sketch Engine / AntConc convention):

- `O` = co-occurrences within the span (same sentence by default)
- `f(x)`, `f(y)` = corpus-wide frequencies of node and collocate
- `N` = corpus size in real tokens

Collocates aggregate under the same case- and diacritic-folding rule as the
node, so `The`/`the` and (Arabic) كِتَاب/كتاب are single rows. Spans may be
asymmetric (`span_left` / `span_right`), and collocates can be filtered by
UPOS prefix or by a stopword list.

### Delta P (ΔP) — Gries (2013); Ellis (2007)

$$\Delta P_{y|x} = P(y \mid x) - P(y \mid \neg x)$$
$$\Delta P_{x|y} = P(x \mid y) - P(x \mid \neg y)$$

with `P(y|x) = f(x,y)/f(x)`, `P(y|¬x) = (f(y) − f(x,y)) / (N − f(x))`, etc.

- **Use:** collocation strength, **directional** — the only measure in the battery that distinguishes "x predicts y" from "y predicts x"
- **Range:** [−1, 1]
- **Why it matters:** many collocations are asymmetric. A near-synonym may strongly predict its hypernym but not vice versa.

**References:**
- Ellis, N. C. (2007). Associative learning in second language acquisition. *Handbook of cognitive linguistics and second language acquisition*.
- Gries, S. Th. (2013). 30-something years of collocations: Some long-standing and some more recent controversies. *Review of Cognitive Linguistics*.

---

## Keyness measures

CorpusMind reports **significance and effect size together** (§4 Principle 3).
A "key" word is never reported as important on frequency-of-occurrence-in-a-
huge-corpus grounds alone.

### Significance tests

**Log-likelihood (G²)** — same formula as above, applied to the 2×2 table
formed by treating the two corpora as rows and the term-vs-other as columns:
`a = f1, b = N1 − f1, c = f2, d = N2 − f2`.

**Chi-square (χ²)** — same 2×2 application.

#### Exact p-values and multiple-testing correction (v2.0.0)

LL/G² is asymptotically χ²₁ under H₀ (Dunning 1993), so each term gets an
**exact per-word p-value** from the χ²(1) survival function, computed with the
stdlib alone:

$$p = \mathrm{erfc}\!\left(\sqrt{\mathrm{LL}/2}\right)$$

A keyness run tests **thousands of words simultaneously**, so per-word
thresholds (the familiar χ²₁ critical value 3.84 ≈ p < 0.05) overstate
significance badly: with 5,000 words tested, ~250 true-null words are expected
to clear 3.84 by chance alone. CorpusMind therefore also reports
**Benjamini–Hochberg FDR-corrected q-values** (Benjamini & Hochberg 1995) over
the full candidate set (all tested words, before ranking/limiting):

$$q_{(i)} = \min_{j \ge i}\left(\frac{n}{j}\, p_{(j)}\right)$$

- `p_ll` — exact per-word p-value for log-likelihood
- `q_bh` — BH-adjusted q-value; **`q_bh < 0.05` is the defensible
  significance criterion** for keyword lists
- Every keyness result carries a methodology warning stating how many words
  were tested and that per-word LL thresholds are uncorrected

**Reference:** Benjamini, Y., & Hochberg, Y. (1995). Controlling the false
discovery rate: A practical and powerful approach to multiple testing.
*Journal of the Royal Statistical Society, Series B*, 57(1), 289–300.

### Effect size measures

#### Log Ratio — Hardie (2014)

$$\text{Log Ratio} = \log_2\!\left(\frac{f_1 / N_1}{f_2 / N_2}\right)$$

- **Use:** keyness effect size
- **Sign:** positive when over-represented in the target corpus, zero at parity
- **Interpretation:** a value of `+1` means the term is twice as frequent per token in the target corpus
- **v2.0.0 (zero cells):** a zero frequency is replaced with **0.5** (Hardie
  2014; the same continuity correction Odds Ratio applies via
  Haldane–Anscombe), so the value is always finite, rankable, and JSON-safe
  (`±inf` is not valid JSON). Worked example: a term absent from the target
  (`f1 = 0`) with `f2 = 100`, `N1 = 50,000`, `N2 = 1,000,000` gives
  `log2((0.5/50000)/(100/1000000)) = log2(0.1) = −3.32` (previously `−inf`);
  the mirror case `f1 = 100, f2 = 0` gives `+11.97` (previously `+inf`).
  Signed values are kept (two-sided keyword lists).

**Reference:** Hardie, A. (2014). A single, transparent measure of keywordness. *ICAME 35*.

#### %DIFF — Gabrielatos & Marchi (2012)

$$\%\text{DIFF} = \frac{\text{norm}_{f1} - \text{norm}_{f2}}{\text{norm}_{f2}} \times 100$$

where `norm_fi = (fi / Ni) × 1,000,000` (per-million-words normalized frequency).

- **Use:** keyness effect size
- **Sign:** same as Log Ratio
- **Interpretation:** percentage difference in normalized frequency
- **v2.0.0 (zero cells):** the 0.5 substitution applies to the REFERENCE
  frequency only (the denominator is the only cell that can produce `±inf`),
  so %DIFF is finite (and JSON-safe) across the whole battery rather than
  `+inf` when the reference frequency is 0. A word absent from the target
  (`f1 = 0`) keeps its raw zero and scores exactly −100%; words absent from
  both corpora return 0.0

**Reference:** Gabrielatos, C., & Marchi, A. (2012). Keyness: Appropriate metrics and practical issues. *CADS International Conference*.

#### Simple Maths — Kilgarriff (2009)

$$\text{Simple Maths} = \frac{\text{norm}_{f1} + S}{\text{norm}_{f2} + S}$$

with `S` a user-configurable smoothing constant (default 1.0).

- **Use:** combined significance + effect size score
- **Why smoothing:** without it, terms absent from the reference corpus would get an infinite score; smoothing gives them a finite but very high one

**Reference:** Kilgarriff, A. (2009). Simple maths for keywords. *Corpora 2009*.

#### Odds Ratio

$$\text{Odds Ratio} = \frac{f_1 \cdot (N_2 - f_2)}{f_2 \cdot (N_1 - f_1)}$$

- **Use:** keyness effect size
- **Sign:** 1.0 at parity, > 1 when over-represented in target, < 1 when under-represented
- **Property:** the only measure in the battery that is invariant to corpus size (a property of the odds ratio in general)
- **v1.0.1:** when any of the four cells is zero, the **Haldane–Anscombe 0.5
  continuity correction** is applied automatically, so the reported value is
  always finite and rankable (standard practice for sparse tables)

#### Reference-list keyness caveat (v1.0.1)

A bundled **top-N frequency list** is not a full corpus. A target word absent
from the list is *not* absent from the reference population — treating `f2 = 0`
as a real zero produced floods of spurious `±inf` Log Ratio / %DIFF scores.
The bridge therefore (a) **excludes** target words the list does not cover from
the ranking, and (b) returns a machine-readable `warnings` array the UI
displays. For publishable keyness, install and use a full bundled reference
corpus (BNC Baby, BAWE, Leipzig) instead of a top-N list.

---

## Dispersion measures

A plot shows unevenness; a dispersion index quantifies it. **CorpusMind reports
both** (§8.9).

### Juilland's D

$$D = 1 - \frac{CV}{\sqrt{n - 1}}$$

where `CV` is the coefficient of variation (sd / mean) of the term's
frequency across `n` corpus parts.

- **Range:** [0, 1]; 1 = perfectly even distribution, 0 = maximally concentrated
- **Use:** comparing the evenness of a term's distribution across corpus parts

**Reference:** Juilland, A., & Chang-Rodriguez, E. (1964). *Frequency dictionary of Spanish words*. Mouton.

### Gries' DP — Gries (2008)

$$DP = \frac{1}{2} \sum_{i} \left| \text{observed proportion}_i - \text{expected proportion}_i \right|$$

where `observed proportion_i` is the term's frequency in part `i` divided by
its total frequency, and `expected proportion_i` is the part's **share of
corpus size** (`size_i / N`) — the correct treatment for corpora of unequal
document lengths. When part sizes are unavailable it falls back to uniform
`1/n`.

- **Range:** [0, 1]; 0 = perfectly even, 1 = maximally concentrated
- **DP-norm (v1.0.1; corrected in v2.0.0):** `DP_norm = DP / (1 − min(sᵢ))`
  (Lijffijt & Gries 2012; Gries 2020, Eq. 13) is reported alongside DP, where
  `min(sᵢ)` is the share of the smallest corpus part. Because the maximum of
  the ½-scaled DP is exactly `1 − min(sᵢ)` (the term concentrated entirely in
  the smallest part), this normalization is bounded in [0, 1] for **any** part
  sizes — unequal ones included. Gries (2008) normalised with `DP · n/(n−1)`,
  correct only for equal-sized parts; CorpusMind ≤ v1.2.14 applied that form
  to all part sizes, so DP-norm could exceed 1 (1.2 for [10,0,0] over parts
  20/40/40; 1.8 for [10,0] over 10/90). For equal-sized parts (`min(sᵢ) = 1/n`)
  the corrected form coincides with `DP · n/(n−1)`.
- **Juilland's D caveat:** D assumes roughly equal-sized parts; CorpusMind
  computes it on raw part counts and flags it accordingly — **prefer DP (with
  size weighting) for corpora with heterogeneous document lengths**
- **Range (v1.0.1):** every dispersion result also reports `range` (number of
  documents containing the term) and `range_percent`

**References:**

- Gries, S. Th. (2008). Dispersions and adjusted frequencies in corpora. *International Journal of Corpus Linguistics*, 13(4), 403–437.
- Lijffijt, J., & Gries, S. Th. (2012). Correction to Stefan Th. Gries' "Dispersions and adjusted frequencies in corpora" (IJCL 13:4 (2008), 403–437). *International Journal of Corpus Linguistics*, 17(1), 147–149. https://doi.org/10.1075/ijcl.17.1.08lij
- Gries, S. Th. (2020). Analyzing dispersion. In M. Paquot & S. Th. Gries (Eds.), *A Practical Handbook of Corpus Linguistics* (p. 99 ff.). Springer. https://doi.org/10.1007/978-3-030-46216-1_5

---

## Readability (v1.0.1)

### Flesch Reading Ease — Flesch (1948)

$$FRE = 206.835 - 1.015 \cdot ASL - 84.6 \cdot ASW$$

with `ASL` = average sentence length (words/sentence) and `ASW` = average
syllables per word. Higher = easier. Syllables are estimated with the
vowel-group heuristic (silent -e subtracted; consonant+`le` counted as
syllabic; -ed/-es silent except after t/d and sibilants).

### Flesch–Kincaid Grade — Kincaid et al. (1975)

$$FKGL = 0.39 \cdot ASL + 11.8 \cdot ASW - 15.59$$

U.S. school-grade level.

- **Flesch scores are computed for English only** — syllable counting is not
  valid for Arabic script; for non-English corpora they are reported as `null`

### LIX — Björnsson (1968); RIX — Anderson (1983)

$$LIX = \frac{W}{S} + 100 \cdot \frac{L}{W}, \qquad RIX = \frac{L}{S}$$

with `W` = words, `S` = sentences, `L` = long words (> 6 characters).

- **Language-neutral:** LIX/RIX need only word, sentence and long-word counts,
  so they are reported for **every** language including Arabic
- **LIX interpretation:** < 30 very easy · 30–40 easy · 40–50 medium ·
  50–60 difficult · > 60 very difficult

Both are computed per document (`GET /corpora/{id}/documents/stats`) and for
the corpus as a whole (`GET /corpora/{id}/readability`).

## Lexical variation

### Type-Token Ratio (TTR)

$$\text{TTR} = \frac{|\text{types}|}{|\text{tokens}|}$$

- **Caveat:** highly sample-size-sensitive. Larger samples → lower TTR, even
  when the underlying vocabulary distribution is identical. **Not recommended
  for cross-corpus comparison.**

### Standardized TTR (STTR)

$$\text{STTR} = \frac{1}{k} \sum_{j=1}^{k} \text{TTR}(\text{chunk}_j)$$

where each chunk is a fixed-size consecutive slice (default 1000 tokens) and
`k` is the number of full chunks.

- **Use:** the **comparably valid default** for cross-corpus comparison; raw TTR is available but labeled as sample-size-sensitive (§8.5)
- **Trailing short chunk:** dropped from the mean, per standard practice

**Reference:** Baker, J. P. (1988). *Computational approaches to the study of language*. (See also Richards, 1987, on the type-token ratio problem.)

### MATTR — Covington & McFall (2010) — new in v1.0.1

$$\text{MATTR} = \frac{1}{n - w + 1} \sum_{i=1}^{n-w+1} \text{TTR}(\text{window}_i)$$

mean TTR over every consecutive `w`-token window (default 50), advanced one
token at a time; O(n) via an incremental window counter.

- **Use:** size-robust lexical diversity, stable for texts shorter than
  typical STTR chunking needs (falls back to raw TTR when `n ≤ w`)

### MTLD — McCarthy & Jarvis (2010) — new in v1.0.1

The number of sequential factor-runs (TTR falling to 0.72) per token count;
partial final factors are linearly interpolated. Higher = more diverse.

Two aggregation forms exist and differ:
- **Published form (McCarthy & Jarvis 2010; lexicalrichness):** the mean of the
  two directional MTLD scores, len/factors_forward and len/factors_backward.
- **Engine v1.0.1-v2.0.9 (deviation still present, correction scheduled):**
  len(tokens)/mean(forward_factors, backward_factors) - the harmonic mean of the
  two directional scores, which coincides with the published form only when both
  passes find the same factor count and is otherwise systematically lower (up to
  2.87% on the parity battery; `bench-state/artifacts/a6_parity.json`). By the
  project standard that a wrong constant is a validity bug, this is a defect
  against the published definition, not a neutral convention: the correction
  (three lines plus tests) is scheduled for the next freeze with a full battery
  re-run, and until then MTLD values are computed with the alternate aggregation
  and disclosed as such. No frozen gold value quotes MTLD.

### Guiraud's Root TTR — new in v1.0.1

$$\text{Guiraud} = \frac{|\text{types}|}{\sqrt{|\text{tokens}|}}$$

- **Use:** a one-number size-robust index, common in L2/child-language research

All six indices (TTR, STTR, MATTR, MTLD, HD-D, Guiraud) are returned together in
the frequency result's `lexical_diversity` object.

## Reproducibility

Every result screen in CorpusMind shows which measure(s) and parameters
(window size, smoothing constant, chunk size) produced the number on screen.
The "Export Methods Section" feature (§8.23, Phase 1) auto-drafts a
methodology paragraph citing this document and the engine version that
produced the analysis, for the user to paste into a manuscript.

---

## Phase 2 analytic frameworks

The Phase 2 measures are framework-pinned so results are citable and
comparable across studies:

### Metadiscourse (§8.15)

Hyland, K. (2005). *Metadiscourse: Exploring interaction in writing.*
Continuum.

Categories implemented (10 total):

**Interactive** (how the writer organizes the text):
- Transitions — logical relations between propositions (`however`, `therefore`, `moreover`)
- Frame markers — sequence, topic, discourse stage (`first`, `in conclusion`, `to summarize`)
- Endophoric markers — reference to other parts of the text (`see figure`, `as noted above`)
- Evidentials — attribution to other sources (`according to`, `cited in`)
- Code glosses — reformulation / explanation (`namely`, `in other words`, `e.g.`)

**Interactional** (how the writer involves the reader):
- Hedges — withhold full commitment (`perhaps`, `may`, `appear to`)
- Boosters — emphasize certainty (`clearly`, `undoubtedly`, `in fact`)
- Attitude markers — express writer's attitude (`surprisingly`, `importantly`)
- Self-mentions — first-person pronouns referring to the writer (`I`, `we`, `our`)
- Engagement markers — explicitly address the reader (`consider`, `note that`, `you`)

### Lexical bundles (§8.8)

Biber, D., Johansson, S., Leech, G., Conrad, S., & Finegan, E. (1999).
*Longman grammar of spoken and written English.* Pearson Education.

A lexical bundle is a multi-word sequence that meets BOTH:
1. A minimum frequency per million words (default: 5)
2. A minimum number of distinct texts/speakers (default: 1, but Biber et al.
   recommend ≥3 for spoken corpora and ≥5 for written)

CorpusMind reports both metrics — never raw frequency alone.

### Vocabulary profiling (§8.10)

Coxhead, A. (2000). A new academic word list. *TESOL Quarterly*, 34(2), 213–238.

The Academic Word List (AWL) contains 570 word families selected from a
3.5-million-word academic corpus. CorpusMind ships a starter subset (~60
high-frequency AWL families); Phase 3 will expand to the full 570 + integrate
open frequency corpora for the K1–K5 bands.

### Metaphor detection (§8.17)

Steen, G. J., Dorst, A. G., Herrmann, J. B., Kaal, A. A., Krennmayr, T., &
Pasma, T. (2010). *A method for linguistic metaphor identification: MIPVU.*
John Benjamins.

CorpusMind's metaphor pipeline is **MIPVU-inspired** and runs in three stages:
1. **Candidate generation** (this engine): verbs with abstract subjects — a
   heuristic starter; Phase 3 will add embedding-based comparison.
2. **LLM triage**: the AI Assistant compares contextual vs. basic meaning per
   the MIPVU decision steps (contextual meaning vs. more basic/concrete
   meaning, contrast-but-comprehensible-via-comparison test).
3. **Human verification** (load-bearing): the researcher confirms or rejects
   each candidate before it counts as a confirmed metaphor in any export or
   statistic. Current evidence shows LLMs alone under-perform supervised
   detectors and especially struggle to filter literal false positives — the
   verification step is not optional UI polish, it is load-bearing for
   validity.

### Grammar pattern detection (§8.12)

Detectors are **dependency-parse-driven** (not regex over surface text),
following Universal Dependencies conventions. They handle both UD v2 labels
(`aux:pass`, `acl:relc`) and spaCy legacy labels (`auxpass`, `relcl`) —
`en_core_web_sm` still uses the latter.

Universal Dependencies: <https://universaldependencies.org/>

---

## Phase 3 — Arabic analytic framework

### Arabic morphology (§8.21)

**Backend:** CAMeL Tools (`camel_tools.morphology.analyzer.Analyzer`)
with the `calima-msa-r13` morphology database (Modern Standard Arabic).
Dialect-specific databases are available for Egyptian (`calima-egy-r13`),
Gulf (`calima-glf-01`), and Levantine (`calima-lev-01`).

Pasha, M., Al-Badrashiny, M., Diab, M., El Kholy, A., Eskander, R.,
Habl, N., ... & Roth, R. (2014). *MADAMIRA: A fast, comprehensive tool
for morphological analysis and disambiguation of Arabic.* Proceedings of
LREC 2014.

The `calima-msa-*` databases are the CALIMA reimplementation of the SAMA /
MADAMIRA analysis pipeline, exposed via CAMeL Tools' Python API.

### Root extraction (الجذر) and pattern identification (الوزن)

Arabic morphology is root-and-pattern based. Most Arabic words derive from
a triliteral (three-consonant) root by applying a morphological pattern
that interleaves vowels and affixes among the root consonants.

**Example:**
- Root: **ك.ت.ب** (k-t-b, "write")
- Pattern: **المَ1ْ2َ3َة** → **المَكْتَبَة** ("the library")
- Pattern: **يُ1ْ2ِ3** → **يُكْتِب** ("he writes")
- Pattern: **1ُ2ّا3** → **كُتّاب** ("writers")

CorpusMind extracts the root and pattern for each token using CAMeL Tools'
morphology analyzer. The 1-2-3 placeholders in patterns represent the
three root consonants. This is the standard convention in Arabic
linguistics (Wright 1896; Ryding 2005).

### Buckwalter transliteration

The Buckwalter transliteration maps Arabic script to ASCII Latin
characters. It is a one-to-one, lossless encoding that preserves all
phonological distinctions. Useful for researchers who can't read Arabic
script but need to cite specific word forms in published work.

Buckwalter, T. (2004). *Buckwalter Arabic transliteration.* Linguistic
Data Consortium.

### Dialect identification (§8.21)

Phase 3 ships a heuristic starter (lexicon-based) covering four varieties:
MSA (Modern Standard Arabic), Egyptian, Gulf, and Levantine. Phase 4 will
swap in the full CAMeL `DialectIdentifier` model (274 MB, trained to
differentiate between 25 Arabic city dialects + MSA) behind the same
interface — results stay comparable because the model + version is pinned
per project (§4 Principle 8).

Bouamor, H., Habash, N., Oflazer, K., & Rambow, O. (2019). *The MADAR
Arabic Dialect Corpus and Lexicon.* Proceedings of LREC 2019.

### Register detection

Arabic has a diglossic situation: Classical Arabic (Qoran/Classical),
Modern Standard Arabic (MSA), and the regional dialects. CorpusMind's
register detector distinguishes these three registers using a
lexicon-based heuristic. Phase 4 will integrate a proper classifier.

### Normalization

Three normalization operations are applied (user-controlled):

1. **Alef variants:** أ (alef hamza above), إ (alef hamza below), آ (alef
   madda) → ا (plain alef)
2. **Teh marbuta:** ة → ه
3. **Alef maksura:** ى → ي

These are the standard normalizations used in Arabic computational
linguistics (Sawalha & Atwell 2013; Al-Thubaity 2014). They are
**lossy** — the original forms are preserved alongside the normalized
text for reproducibility.

## HD-D — McCarthy & Jarvis (2010) — new in v1.2.0, standard scale from v2.0.0

HD-D is the vocd-D replacement: instead of averaging TTR over random samples,
it computes the **expected number of types in a random 42-token sample** and
divides by 42. For each type with corpus frequency $f$, the hypergeometric
probability that the type appears **at least once** in a random 42-token sample
is $1 - P(X{=}0)$, where:

$$P(X{=}0) = \frac{\binom{N-f}{42}}{\binom{N}{42}}
           = \prod_{i=0}^{41} \frac{N-f-i}{N-i}$$

Summing $1 - P(X{=}0)$ over all types gives the expected type count $E[V(42)]$;
dividing by the sample size puts the index on the standard 0–1 scale:

$$\text{HD-D} = \frac{1}{42} \sum_{t} \left(1 - P(X_t = 0)\right)$$

- **Range:** $(0, 1]$. Worked example: 500 all-distinct tokens → each type has
  $P(X{=}0) = (500-42)/500$, so the sum is $500 \cdot 42/500 = 42$ and
  HD-D $= 42/42 = 1.0$ (maximally diverse). A text of one repeated type → 0.
  Natural text typically lands in ~0.4–0.95.
- **Use:** length-robust lexical diversity for learner corpora (short texts
  fall back to raw TTR when $n \le 42$, because a 42-token sample then covers
  the whole text).
- **Where:** `stats/measures.py::hd_d`, reported in the CAF battery and
  usable via the frequency lexical-diversity battery.
- **Scale note (v2.0.0):** the implementation now matches the published
  Σ(1−P₀)/42 definition (verified against the `lexical-diversity` reference
  implementation). Pre-2.0.0 values are on a different scale **and** a different
  per-type aggregation; they are not recoverable by dividing by 42 — recompute.

**Reference:** McCarthy, P. M., & Jarvis, S. (2010). MTLD, vocd-D, and HD-D:
A validation study of sophisticated approaches to lexical diversity
assessment. *Behavior Research Methods*, 42(2), 381–392.

## Vector KWIC — new in v1.2.0

Vector KWIC (Analysis Tools → Vector KWIC) implements semantic
concordancing following Anthony, L. (2025). "Concordancing with AI:
Applications of word and sentence embeddings." *Applied Corpus
Linguistics*, 5(3), 100164.

**Mode A — keyword + semantic re-rank.** Candidate lines are produced by
the deterministic concordancer (`search_concordance`, unchanged). Each
line's context window (left + node + right, default ±6 tokens) is embedded
with a local sentence-embedding model, and lines are re-ranked by the
cosine similarity between the context vector and the embedding of the
user's research query:

$$\text{sim}(q, L) = \cos(\mathbf{e}_q, \mathbf{e}_L)
= \frac{\mathbf{e}_q \cdot \mathbf{e}_L}{\lVert\mathbf{e}_q\rVert\,\lVert\mathbf{e}_L\rVert}$$

**Mode B — semantic sentence search.** With no node word, the corpus is
scanned sentence-by-sentence (capped at 6,000 sentences; the cap is echoed
in the response as `scanned`) and the top-k sentences most similar to the
query are returned — meaning, not strings.

**Embedding model chain.** request parameter → `CORPUSMIND_EMBEDDING_MODEL`
setting → default **bge-m3** (BAAI; 100+ languages, strong Arabic). The
model name is echoed in every response for reproducibility and citability.
A missing model returns HTTP 409 with a one-click setup hint
(`ollama pull bge-m3`) that reuses the normal Ollama pull flow.

**Honesty rules.** Similarity is *raw cosine similarity between sentence
embeddings* — higher means semantically closer to the query, nothing more.
No confidence percentages, no certainty claims. Vectors are cached in
`kwic_vector_cache` keyed by (corpus, line, model, window) and reused only
when the model name matches exactly. Similarities are rounded to 4 decimal
places; the optional Arabic-normalization toggle normalizes text before
embedding (see below). Mode A embeds at most 1,500 candidate lines per
request (reported as `total`).

**Endpoint:** `POST /api/v1/corpora/{cid}/concordance/vector`.
**Tests:** `tests/test_vector_kwic.py` (deterministic mock embedder).

## Learner Research — new in v1.2.0

Three tools under the "Learner Research" group serve learner-corpus
research (Contrastive Interlanguage Analysis and CAF measurement).

### CAF battery

Complexity–Accuracy–Fluency indices per corpus, or grouped by the
corpus-level L1 / CEFR proficiency facets (with per-document overrides via
`Document.meta`):

- **Complexity (lexical):** TTR, STTR (1000-token chunks), MATTR (window 50),
  MTLD, HD-D (all above), Guiraud's Root TTR.
- **Complexity (syntactic, EN):** mean sentence length, mean clause length
  and clauses per sentence, where a clause is counted from the dependency
  layer (tokens headed by `acl`, `advcl`, `ccomp`, `xcomp`, `csubj`,
  `acl:relcl`, `conj` with VERB/AUX pos). When no parser layer is
  available (Arabic pipeline placeholder), clause indices are `null` —
  never 0. Arabic complexity proxies: mean word length and root-type ratio
  (distinct roots ÷ tokens from the CAMeL morph layer).
- **Fluency/length:** mean sentence length, SD, and a sentence-length
  histogram (1–5, 6–10, 11–15, 16–20, 21+ tokens).
- **Accuracy (heuristic, honestly labelled):** the error-free-sentence
  ratio counts sentences with no rule candidate from the error-pattern
  finder below; the AR spelling-candidate rate counts spelling-candidate
  tokens ÷ tokens. These are *proxies*, not validated error counts.

Formulas and citations are served with every response (`formulas`,
`citations`) and shown in the UI. Exportable index table.

**References:** Housen, A., & Kuiken, F. (2009). Complexity, accuracy and
fluency in second language acquisition. *Applied Linguistics*, 30(4),
461–473; Housen, A., Kuiken, F., & Vedder, I. (Eds.) (2012/2022 CAF
lineage); Lu, X. (2012). The relationship of lexical richness to the
quality of ESL learners' oral narratives. *The Modern Language Journal*,
96(2), 190–208; and the automation work cited per-index above.

### CIA Compare

Contrastive Interlanguage Analysis (Granger, 1998) in two guided moves:
(1) **learner corpus vs reference corpus** — keyness with a
language-matched reference (engine corpus or bundled frequency list,
reusing the §Keyness machinery) plus CAF deltas; (2) **L1 group vs L1
group** — a second learner corpus compared on the same battery. Output is
one combined, exportable report (over-/under-used keywords + CAF deltas +
citations).

**Reference:** Granger, S. (1998). The computer learner corpus: A versatile
new source of data for SLA research. In S. Granger (Ed.), *Learner English
on Computer* (pp. 3–18). Longman.

### Error-pattern candidates

Rule-based *candidate* detection, deliberately framed like the metaphor
finder: candidates carry a stable `line_ref` (`doc:sent:idx`), a reason,
and `verified_count: 0` — only the human (or a later LLM triage step) can
confirm an error. Seed rules — English: article choice (a/an, orthographic
heuristic), lexical preposition confusions, subject–verb agreement bigrams,
curated common misspellings; Arabic (matched on dediacritized text):
hamza variants, ة/ه, ى/ي confusions against curated wrong→right maps.
This follows the ERRANT lineage (Bryant & Ng 2024–25 multilingual
extensions) without claiming its performance.

### AI-vs-learner comparator

`POST /api/v1/learner/caf-text` runs the same CAF battery over a pasted
AI-produced text and returns per-index deltas against the selected learner
corpus — a light, local response to the 2025 LLM-vs-student-writing
studies. The text is parsed with the same pipeline (no corpus ingestion,
nothing persisted).

## Arabic normalization in search & aggregation — new in v1.2.0

The "Arabic normalization" toggle (Concordancer, Frequency, Collocation,
Keyness, Vector KWIC) applies the §Phase 3 normalization (أ إ آ → ا,
ة → ه, ى → ي, plus harakat/tatweel stripping) at *match time* and
*aggregation time*:

- **Aggregation paths** (frequency, collocation marginals, keyness word
  lists) group by a SQL scalar function `arnorm()` registered on every
  SQLite connection in `storage/session.py` — the same normalization the
  ingestion-time cleaning applies, now available to un-cleaned corpora.
- **Matching paths** (concordance word/lemma matching incl. phrase
  verification) use the Python mirror `ar_norm()` in `stats/service.py`;
  the two implementations are kept deliberately in lockstep and tested.
- **Regex queries ignore normalization** (they run on raw text) — the
  response metadata flags this (`normalization_skipped`) rather than
  failing silently.
- Normalization is an *orthographic* choice, not a lemmatizer: morphological
  variation is out of scope, and the raw forms are always displayed in KWIC
  output.

**Parity note:** n-grams, document statistics, the groups pivot,
dispersion, LIX/RIX readability and the metadata facets are script-generic
and work unchanged for Arabic; Arabic readability is reported honestly as
LIX/RIX + descriptive length statistics (no fake "Arabic Flesch").

## UD v2 syntax upgrade — new in v1.2.7 (§2)

The Dependency tool gains three views computed from the **same dependency
parses** produced at ingestion (§8.1) — no second pipeline, no re-parsing:

1. **UD relation profile.** Every dependency edge in the corpus is counted
   over the **37 UD v2 universal relations**, grouped by grammatical
   function (core arguments, non-core arguments, nominal dependents,
   clausal dependents, modifiers, function words, coordination, fixed
   multiword expressions, loose joinings, punctuation, clause head).
   Relation subtypes collapse onto their base relation (`nsubj:pass` →
   `nsubj`), following the universal inventory's own rule.
2. **Valency frames.** For a chosen verb lemma, the observed argument
   frames (combinations of `nsubj/obj/iobj/xcomp/ccomp/obl` realized by
   its children when it heads a clause), with oblique prepositions tracked
   separately so `obl` frames stay comparable across prepositions.
3. **Sentence tree.** One sentence's head/rel sequence, rendered in the UI
   as a displaCy-style arc diagram (drawn in-house with SVG — no external
   renderer, offline-safe).

**Label normalization.** The bundled spaCy English models emit the
ClearNLP/OntoNotes label scheme (`ROOT`, `dobj`, `pobj`, `prep`, `attr`,
`acomp`, `auxpass`, `nsubjpass`, …). Profiles normalize these onto the
universal inventory at read time — `dobj` → `obj`, `pobj` → `obl`,
`prep` → `case`, `acomp` → `xcomp`, `attr` → `nmod`, `ROOT` → `root`,
etc. This is a documented, *label-level* approximation: structural
reanalysis (e.g. UD-style copula promotion) is out of scope. Unknown
labels pass through unchanged rather than being silently dropped.

**Citation:**

- Nivre, J., de Marneffe, M.-C., Ginter, F., Hajič, J., Manning, C.D.,
  Pyysalo, S., Schuster, S., Tyers, F., & Zeman, D. (2020). Universal
  Dependencies v2: An evolving multilingual treebank collection. In
  *Proceedings of LREC 2020*. https://universaldependencies.org

## SFG Transitivity & Modality — new in v1.2.7 (§2)

A sixth lens on the Discourse page implementing the transitivity process
types and the modality system of Systemic Functional Linguistics, over
the dependency parses:

- **Transitivity process types** — material, mental, relational,
  behavioural, verbal, existential. Clause units are the verbs heading
  root/subordinate/coordinated clauses. Each clause receives **at most
  one** process-type reading: structural cues first (existential *there
  be*; copula present → relational), then lexical starter sets (verbal →
  mental → behavioural → material → relational, in fixed priority order).
- **Modality** — probability and usuality (modalization) and obligation
  and inclination (modulation), detected from modal auxiliaries, modal
  adverbs, and catenative constructions; modality may co-occur with any
  process type in the same clause.
- **Honest unmatched reporting.** Clauses where no cue fires are counted
  in `unmatched_percent` instead of being force-bucketed into the closest
  category. This is a starter heuristic — the full IFG system includes
  circumstantial ranges, ergative analysis, and clause-complex
  TAXESIS that no lexicon can cover.

**Citation:**

- Halliday, M.A.K., & Matthiessen, C.M.I.M. (2014). *Halliday's
  Introduction to Functional Grammar* (4th ed.). London: Routledge.

## Persuasion Index — new in v1.2.7 (§4)

The Discourse page gains the `persuasion_gong2026` lens, powered by
the **persuasion-index** package (Gong et al. 2026, EMNLP; Apache-2.0):
15 interpretable dimensions (Evidence, Specificity, Authority/Credibility,
Logic/Cohesion, Argumentation, Opponent's View, Sentiment, Politeness,
Reciprocity, Impact, Commitment, Scarcity/Urgency, Engagement, Propaganda,
Style) scored **per document** and aggregated to corpus-level **0–100
indices** (the mean across scored documents).

- **Aggregation scope is always reported** — the response carries
  `scored_documents` (documents are iterated in id order, capped at 50)
  so averages are never presented as corpus-wide truths.
- **Radar grouping.** The UI's radar groups the 15 dimensions onto the
  classical rhetorical triad — logos (evidence & reasoning), ethos
  (credibility & relationship), pathos (affect & impact) — five Logos,
  four Ethos, and six Pathos dimensions.
  This grouping is our analysis-facing interpretation, not a claim about
  the upstream paper's own structure.
- **Main dependency.** `persuasion-index` has been a main (non-optional)
  dependency since v1.2.8, so the 503-with-install-hint path is unreachable
  on normal installs and exists only for degraded installs. Its optional
  LIWC / concreteness /
  NRC-VAD resources are **not bundled** (license-restricted); the package
  degrades those subfeatures to neutral baselines on its own.
- **Disclaimer (also shown in the UI):** the Persuasion Index measures
  rhetorical *strategies* — how a text persuades — **not** whether its
  arguments are true. A high score is not a quality verdict and a low
  score is not a refutation.

**Citation:**

- Gong, L., Wang, Z., Xu, Y., & Mendelsohn, J. (2026). Persuasion Index:
  A theory-guided framework for persuasion analysis (persuasion-index
  v0.3.0). EMNLP 2026 Main Conference. Apache-2.0.
  https://github.com/krystalgong/Persuasion_Index_Code (arXiv:2606.14580)

## Cialdini 2007 persuasion cue lens — new in v1.2.10

A seventh lens on the Discourse page, `cialdini2007`: the six persuasion
principles of Cialdini's *Influence* (Revised Edition 2007), chapters 2–7 —
reciprocation, commitment & consistency, social proof, liking, authority,
scarcity — as lexical cue sets riding the same generic cue machinery as the
other registered taxonomies (multi-word cues = lowercased sentence
substring; single-word cues = exact token match). It inherits the v1.2.7
keyness battery, Gries' DP dispersion and comparison support unchanged. The
2021 seventh principle (**Unity**) belongs to a different edition and is
deliberately excluded from the registry and pinned out by test.

- **Indicator counts, not mechanism classifications.** A cue hit is
  *evidence that a lexical marker of a principle is present*, not proof the
  persuasion mechanism was actually deployed: "expert" in a sentence is an
  authority *cue*, and does not establish that an authority *appeal* was
  made, let alone that it succeeded. Raw category counts must therefore be
  read as surface-cue frequencies — the direct analogue of the SFG lens's
  honest `unmatched_percent` hedge. This applies to **every lexical cue
  lens** in the registry (Hyland 2005, Halliday & Hasan 1976, Martin &
  White 2005, Cialdini 2007); the Cialdini lens ships the hedge in its
  UI-visible citation, and generalizing the notice to the older cue lenses'
  citations is queued for the next release.
- **Cue-list precision is unvalidated.** The cue sets are house
  "starter subsets" — the most frequent surface markers, chosen by
  inspection, not a closed inventory validated against annotated data.
  **κ-validation against a hand-annotated gold sample is the agreed
  follow-up** (queued for a follow-up release); until it lands, counts are
  exploratory and must not be reported as validated instrument scores.
- **Known precision risks (gold-sample watchlist).** The authority cues
  "official", "certified" and "leading" are high-frequency in unrelated
  contexts ("certified public accountant", "leading indicator",
  "official statement") and top the list for review when the gold sample
  is built; they are retained in v1.2.10 for recall, flagged here for
  precision.
- **Co-occurrence (generic cue-lens capability).** The response carries
  `cooccurrence` — for every unordered category pair, the number of
  sentences containing cues from *both* — computed inside the same match
  loop as the frequency counts so the two can never drift apart. Available
  to every registered cue lens; `null` for the lexicon (USAS),
  parse-driven (SFG) and persuasion lenses, whose detection loops are
  structured differently. Co-occurrence is co-occurrence, not causation.
- **Language coverage.** Each registry lens declares the languages its cue
  sets/lexicons actually support (`languages`); the UI badge renders this
  from the API rather than hardcoding it. All four cue lenses are
  English-only; the bundled USAS top-level lexicon covers English and
  Arabic.

**Citation:**

- Cialdini, R.B. (2007). *Influence: The Psychology of Persuasion* (Revised
  Edition). New York: HarperBusiness. Chapters 2–7. The 2021 "Unity"
  principle (7th edition, Cialdini 2021) is not covered.

---

## Normalization and language coverage (v1.2.11)

### Per-language normalizers

Matching/aggregation normalization is now dispatched per corpus language.
Each normalizer has a SQL scalar implementation (registered in
`storage/session.py`) and a Python mirror (`nlp/normalizers.py`); parity
over shared fixtures is pinned by `tests/test_language_parity.py`. The
Arabic normalizer is byte-for-byte unchanged since v1.2.0.

| Language | SQL scalar | Rules | Digits |
| --- | --- | --- | --- |
| Arabic (ar) | `arnorm` | harakat + tatweel stripped; أ إ آ → ا; ة → ه; ى → ي; lowercase (no-op on Arabic) | Arabic-Indic ٠-٩ preserved |
| Farsi (fa) | `fanorm` | NFC; ي → ی; ك → ک; NO teh-marbuta/alef-maksura/alef rules; ZWNJ per mode | Latin + ٠-٩ + ۰-۹ preserved |
| Urdu (ur) | `urnorm` | as fa, plus bare Arabic he ه → gol he ہ; do-chashmi he ھ and bari ye ے stay distinct | as fa |
| Hindi (hi) | `hinorm` | NFC; nukta removed (क़ → क); chandrabindu → anusvara (हैँ → हैं); NO case operations | Latin + Devanagari ०-९ preserved |
| English (en) | — (lowercase) | case folding + NFD diacritic strip in the Python folder | Latin preserved |

**ZWNJ (U+200C).** Meaningful inside Persian/Urdu words (می‌روم). It is
preserved at ingestion (parsing never strips it), preserved by the default
`keep` mode, and the request-level `zwnj` parameter offers the documented
matching conventions: `space` (ZWNJ → space, splitting the compound) and
`strip` (ZWNJ removed, merging with joined spellings). The choice is
reported in the query metadata and the Methods text. A per-corpus cleaning
option (`strip_zwnj`) applies the same convention to stored text.

**Digits** are never folded across scripts: ۱۲۳ (Extended Arabic-Indic),
१२३ (Devanagari) and 123 (Latin) are distinct tokens. The optional
`remove_numbers` cleaning step treats all four ranges as numbers.

**Activation.** The legacy `normalize_arabic` request flag keeps its exact
v1.2.0 behavior (Arabic folding, whatever the corpus language) so every
existing Arabic workflow is unchanged. The v1.2.11 `normalize: true` flag
dispatches to the corpus language's own normalizer. Both are recorded in
the result metadata and the reproducibility recipe.

### Language detection guard

`nlp/script_detect.py` is an honest, documented heuristic used only when
no corpus language is supplied (learner CAF auto-detection). It maps
Arabic-script text to ar/ur/fa by distinctive letters (Urdu-specific ٹ ڈ ڑ
ں ھ ے; Persian پ چ ژ گ and ZWNJ; Persian-codepoint kaf/yeh) BEFORE falling
back to ar, and any Devanagari text to hi. It exists so Persian and Urdu
are never silently routed into Arabic resources. Near-miss inputs are
pinned by `tests/test_script_detect.py`. The corpus language field the UI
always sets remains the authoritative signal.

### Per-language coverage limits (honest)

- **ur/hi/fa**: statistics (frequency/STTR, collocation, keyness,
  dispersion, n-grams) run wherever tokenization runs. POS, lemmatization
  and dependency parse require the optional Stanza backend
  (`pip install -e ".[urdu-hindi-farsi]"`; models download on first use,
  tested with stanza 1.15.0). Sentiment, discourse cue lenses (beyond the
  bilingual USAS), vocabulary bands, and learner error rules are
  en/ar-only and return explicit 503/409 statuses instead of wrong
  results. Flesch stays English-only; LIX/RIX are reported for all
  languages. **Urdu word segmentation** is imperfect (spaces are
  unreliable in running Urdu); the tokenizer handles common cases and
  sentence-level statistics inherit that uncertainty — this is a data
  property, not a bug, and results should be read accordingly.
- **fa/ur keyness baselines** are derived from wordfreq 3.1.1 (CC BY-SA
  4.0 data), not from designed reference corpora — cite them as baseline
  frequency lists, not gold references.
- The full machine-readable capability matrix is `GET /api/v1/languages`.
