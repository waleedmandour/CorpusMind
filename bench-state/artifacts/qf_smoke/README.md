# QF harness smoke test (pre-run, sandbox machine, 2026-11-29)

Provenance for QF plan v1 ("Harness verification" section). Everything here was
produced BEFORE any real model saw the bank.

1. **Bank validator** — `python benchmarks/scripts/validate_qf_bank.py`:
   CLEAN (80 items, 8 framework files, 9 cards, shards partition 4x20,
   round-robin ids, type mix 6/2/2 per framework, overreach span rule).
   The sha256 manifest it prints is pinned verbatim in the plan.

2. **Scorer self-test** — synthetic answers covering every verdict class
   (PASS, SCHEMA_FAIL x4, FABRICATED_EVIDENCE x2, MISATTRIBUTED x4 incl.
   overreach and absence-marker rules, MISSING_EVIDENCE, NO_ANSWER x2) and the
   frozen repair convention (`<think>` blocks closed and unterminated, code
   fences, prose around the JSON object): **18/18 PASS**.

3. **End-to-end smoke** — a mock OpenAI-compatible server (fixed answer script:
   QF-001 valid JSON inside `<think>`+fences; QF-002 trap-category answer;
   QF-003 prose garbage; QF-004 fabricated evidence id; QF-005 empty) was
   served on 127.0.0.1:18901, and `eval.run_qf` ran the 5-item probe against it
   three times (`--only QF-001..QF-005 --temperature 0.2`):

   | file | content |
   |---|---|
   | `r1.json`, `r2.json`, `r3.json` | raw run docs (meta + 5 records each) |
   | `majority.json` | `eval.score_qf --majority` over the three reps |

   Scored verdicts per rep: QF-001 PASS (repair convention worked),
   QF-002 MISATTRIBUTED (graduation used where attitude required),
   QF-003 SCHEMA_FAIL (no JSON), QF-004 FABRICATED_EVIDENCE (t1:s99),
   QF-005 NO_ANSWER — exactly the script the mock encodes.
   `--mcnemar` and `--holm` were exercised on the same artifacts (self-vs-self
   exact p = 1.0; Holm monotone enforcement reproduced the published
   0.00258 x m trail).

4. The mock server script is NOT committed (sandbox-only tool); its answer
   script is fully described above so the transcripts below remain
   reproducible. The committed code under test is `engine/eval/run_qf.py`,
   `engine/eval/qf_common.py`, `engine/eval/score_qf.py`,
   `benchmarks/scripts/validate_qf_bank.py` and the bank under
   `engine/eval/data/qf/`.
