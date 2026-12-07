# Reference corpora & wordlists (§13.5)

This directory holds (or symlinks to) bundled reference corpora and wordlists
used by Suite A's keyness (§8.7) and vocabulary (§8.10) analyses.

## License gate — release-blocking

**Nothing may be bundled into a release build unless its license is recorded
in `THIRD_PARTY_LICENSES.md`.** The build refuses to proceed if it finds an
unlicensed asset here (Phase 1 implements this gate as a CI check).

## Layout

```
reference-corpora/
  en/                  # BE06 top-1000, Leipzig news, persuasive, learner lists
  ar/                  # CAMeL Arabic top-1000, dialectal tweets, Quranic freq
  fa/ hi/ ur/          # Persian / Hindi / Urdu top-1000 frequency lists
wordlists/
  awl-sublists.tsv     # full Coxhead AWL — all 570 families in 10 sublists
  en/                  # English wordlists (top-200 frequency)
  ar/                  # Arabic wordlists (roots, patterns, lemmas)
frameworks/            # 12 theoretical-lens YAML templates (discourse analysis)
tagsets/               # USAS semantic tagset lexicons (en + ar) + license
camel/                 # CAMeL catalogue snapshot used by the in-app installer
sentiment/             # sentiment lexicon notes
```

## Default policy

- **English reference corpus**: ship an open-frequency-corpus-derived approximation
  (e.g. derived from OpenSubtitles or similar CC-licensed data). Do NOT bundle
  the BNC or COCA without confirmed institutional licensing — they are not
  redistributable under permissive terms.
- **Arabic reference corpus**: ship an open Modern Standard Arabic frequency
  list derived from CC-licensed news corpora. Do NOT bundle the Quranic Arabic
  Corpus as the *default* reference — it is a specialized register, not a
  general-reference baseline. Offer it as an optional specialized reference.
- **CEFR wordlists (§8.10)**: ship an open frequency-band-based approximation
  by default. The English Vocabulary Profile (EVP) carries redistribution
  restrictions and MUST NOT be bundled without confirmed rights. Advanced
  users can plug in a licensed CEFR list via Settings → Vocabulary.

## Status (shipped)

The reference data ships with the app: open-licence frequency lists for all
five supported languages (en, ar, fa, hi, ur), the complete 570-family AWL,
the 12 theoretical-lens framework templates, and the USAS semantic tagset
lexicons. Larger corpora (BNC-scale) remain downloadable through Corpus Hub
rather than bundled.
