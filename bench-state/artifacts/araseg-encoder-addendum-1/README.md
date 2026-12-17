# AraSEG encoder addendum-1 — pinned released encoders on the AraSEG dev split

Scope: intrinsic boundary P/R/F1 (macro, per the shared-task convention) for the
released AraSEG sentence-segmentation encoders (`MBZUAI/sentseg-camelbert-PA`,
`MBZUAI/sentseg-camelbert-NP`; CAMeLBERT-MSA fine-tuned, Elkholy, Elmadani,
Habash & Alhafni 2026) on the checksum-pinned AraSEG dev split, scored with the
engine's own evaluator (`engine/eval/segmentation_araseg.py`) so the numbers are
like-for-like with the frozen rule-based rows (PA 0.6705 / NP 0.5469, run
41125306050 et al.). This addendum addresses limitation 3 of Section 5.7 of the
manuscript ("stronger Arabic sentence segmenters exist and can be integrated")
by measuring one on identical footing. The extrinsic propagation analysis was
NOT re-run under the encoder segmentation; the transferability claim of 5.7
concerns the methodology, and the extrinsic deltas for an integrated neural
segmenter remain future work.

## Results (222 documents each; same gold, 12,985 boundaries)

| Segmenter | PA macro P/R/F1 | NP macro P/R/F1 |
|---|---|---|
| Built-in rule-based (frozen rows) | 0.9147 / 0.6123 / **0.6705** | 0.8857 / 0.4738 / **0.5469** |
| `sentseg-camelbert-PA@8df97e1` | 0.9634 / 0.9528 / **0.9565** | — |
| `sentseg-camelbert-NP@d8ac03e` | — | 0.9431 / 0.9325 / **0.9351** |

Deltas vs the built-in rules: PA +0.2860, NP +0.3882 macro boundary-F1.

Cross-validation: the PA run reproduces the numbers reported on the released
model card (Dev P 96.3 / R 95.3 / F1 95.6) to the printed precision
(0.9634 / 0.9528 / 0.9565); the NP model card does not print per-variant dev
numbers and was not cross-checked.

## Replication gate (run before the encoder, same environment)

`python3 -m eval.segmentation_araseg` at this commit (476ad0c) reproduced the
frozen rule-based artifacts bit-exactly on the pinned dev parquets:
PA macro_F1 0.6704949950564962 and NP macro_F1 0.5468548283533498
(= `run-41125306050/seg_intrinsic_{PA,NP}.json`). The evaluator file
`engine/eval/segmentation_araseg.py` is byte-identical to the freeze commit
ee42bfab72291072b191ebb4c7d77ec03bb1f94d (empty diff). The engine diff vs the
freeze commit does touch other files (41 files at HEAD, including a v2.0.3 fix
in `nlp/arabic/pipeline.py` confined to the CAMeL lemma/stem backend, not
`split_arabic_sentences`); the bit-exact replication above is the operative
evidence that the scored behavior is unchanged.

## Protocol (conforms to the released model cards)

- Binary token classification; the boundary decision is read at the LAST
  subtoken of each gold word (card wording).
- Long inputs: 512-token windows (510 content subwords + specials), stride 64,
  logits of overlapping windows averaged per position (card wording).
- PA: the token stream is split at AraSEG's bare `\n` marker tokens and each
  paragraph is segmented independently; markers receive no prediction. The
  pinned PA dev split carries 0 gold boundaries on its 4,844 markers (verified
  in this run), so no gold boundary is unreachable by construction.
- Decision rule: argmax over the two averaged logits (the cards print no
  threshold; P/R balance in the card is consistent with the 0.5-equivalent).
- Scoring: verbatim import of `prf1()` and the macro/micro aggregation of
  `engine/eval/segmentation_araseg.py`, applied to predicted vs gold
  bitstrings; per-document F1 macro-averaged over 222 documents.

## Data provenance

- `MBZUAI/AraSeg-2026-Shared-Task-{PA,NP}` dev parquets fetched via
  `benchmarks/scripts/fetch_araseg.sh` and SHA-256-verified against
  `benchmarks/data/araseg_sha256.txt`
  (PA_dev bce3bed0710b291187171ef016b5e79abdc34f7aee219847a09ec259f370116d;
  NP_dev 3809f2676c61ba06fa90cf404ac7f1f532b56163b07a667979fb8b858474ca21),
  converted by `benchmarks/scripts/araseg_parquet_to_jsonl.py`
  (222 kept / 0 skipped per protocol). Data was fetched to /tmp and is not
  committed, per eval/data/araseg/README.md.

## Correction history

- First pass (2026-12-17, ~04:39Z) used first-subtoken reads and greedy
  non-overlapping chunking, contradicting the model card; it scored PA macro_F1
  0.8646 and was DISCARDED. The card-conformant protocol above (last subtoken,
  sliding windows with logit averaging, per-paragraph segmentation) is what
  this addendum reports; the deviation is kept here because the correction is
  exactly the kind of thing the audit trail exists for.

## Environment

Local CPU sandbox run (no CI): Python 3.12.16, torch 2.16.0+cpu,
transformers 5.27.1, 2 threads, device cpu; PA inference 348.4 s, NP 1205.0 s.
Runner script committed alongside (`araseg_encoder_eval_v2.py`). Model cards
retrieved 2026-12-17. Licence: MIT for both checkpoints (per HF model cards)
and for the shared-task data cards (see the licence caveat in
eval/data/araseg/README.md, which carries over unchanged).
