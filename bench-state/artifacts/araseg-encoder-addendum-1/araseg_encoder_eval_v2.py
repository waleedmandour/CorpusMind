"""AraSEG addendum-1 (v2, release-conformant): run the pinned released AraSEG
encoders (CAMeLBERT-MSA fine-tuned, MBZUAI/sentseg-camelbert-{PA,NP}) on the
checksum-pinned AraSEG dev split (222 documents) and score their boundary
predictions with the CorpusMind engine's own evaluator.

Protocol, conformed to the model cards of MBZUAI/sentseg-camelbert-*:
- binary token classification: "does a sentence boundary follow this word";
- the label of a word is predicted on its LAST subtoken (card: "The label of
  a word is predicted on its last subtoken");
- long inputs: 512-token windows with stride 64, logits of overlapping
  windows averaged (card: "sequences are processed in 512-token windows with
  a stride of 64; logits of overlapping windows are averaged");
- PA: "each paragraph is segmented on its own" — the token stream is split at
  AraSEG's bare '\\n' marker tokens and each paragraph is segmented
  independently; markers receive no prediction (the pinned PA dev split has
  0 gold boundaries on markers, verified);
- decision rule: argmax over the two averaged logits.

Scoring: verbatim import of engine/eval/segmentation_araseg.py prf1() and the
same macro/micro aggregation as its evaluate(), applied to predicted vs gold
boundary bitstrings, so encoder numbers are like-for-like with the frozen
rule-based rows.

Usage (background-friendly):
    python3 araseg_encoder_eval_v2.py --engine /path/to/engine \
        --data-pa /tmp/araseg/PA/dev.jsonl --data-np /tmp/araseg/NP/dev.jsonl \
        --model-pa MBZUAI/sentseg-camelbert-PA --revision-pa <sha> \
        --model-np MBZUAI/sentseg-camelbert-NP --revision-np <sha> \
        --outdir /path/to/artifacts
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import platform
import time
from datetime import UTC, datetime
from pathlib import Path


def load_engine_eval(engine_dir: Path):
    mod_path = engine_dir / "eval" / "segmentation_araseg.py"
    spec = importlib.util.spec_from_file_location("cm_seg_eval", mod_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_task(task: str, data_path: Path, model_id: str, revision: str,
             engine_dir: Path, outdir: Path, batch: int, log) -> dict:
    import torch
    import transformers
    from transformers import AutoModelForTokenClassification, AutoTokenizer

    ev = load_engine_eval(engine_dir)
    docs = ev.load_documents(data_path, None)
    if not docs:
        raise SystemExit(f"no documents loaded from {data_path}")

    tok = AutoTokenizer.from_pretrained(model_id, revision=revision)
    model = AutoModelForTokenClassification.from_pretrained(
        model_id, revision=revision, dtype=torch.float32)
    model.eval()
    max_pos = int(model.config.max_position_embeddings)   # 512
    content = max_pos - 2                                  # 510
    stride = 64
    eos_id = 1  # config id2label: 0=O, 1=EOS

    # ---- build per-document paragraphs and windows -------------------------
    windows: list[tuple[int, int, int]] = []   # (para_idx, start, end) content slice
    para_words: list[list[str]] = []           # words of each paragraph
    para_owner: list[int] = []                 # doc index of each paragraph
    para_word0: list[int] = []                 # index of paragraph's first word in doc
    sub_ids: list[list[int]] = []              # content subword ids per paragraph
    sub_last: list[list[int]] = []             # last-subword absolute index per word

    unk = tok.unk_token_id
    for di, doc in enumerate(docs):
        words = doc["tokens"]
        para: list[str] = []
        w0 = 0
        for wi, w in enumerate(words):
            if not w.strip():                       # bare '\n' marker: paragraph separator
                if para:
                    para_words.append(para); para_owner.append(di); para_word0.append(w0)
                    para = []
                w0 = wi + 1
                continue
            para.append(w)
        if para:
            para_words.append(para); para_owner.append(di); para_word0.append(w0)

    for pi, words in enumerate(para_words):
        ids: list[int] = []
        last: list[int] = []
        for w in words:
            sw = tok(w, add_special_tokens=False)["input_ids"] or [unk]
            ids.extend(sw)
            last.append(len(ids) - 1)
        sub_ids.append(ids)
        sub_last.append(last)
        n = len(ids)
        if n <= content:
            windows.append((pi, 0, n))
        else:
            for s in range(0, n, stride):
                windows.append((pi, s, min(s + content, n)))

    log(f"[{task}] docs={len(docs)} words={sum(len(d['tokens']) for d in docs)} "
        f"paragraphs={len(para_words)} windows={len(windows)}")

    # ---- accumulate averaged logits per paragraph/position -----------------
    import numpy as np
    sums: list[np.ndarray | None] = [None] * len(para_words)
    counts: list[np.ndarray | None] = [None] * len(para_words)

    order = sorted(range(len(windows)), key=lambda i: windows[i][2] - windows[i][1])
    t0 = time.time()
    with torch.no_grad():
        for bi in range(0, len(order), batch):
            idxs = order[bi: bi + batch]
            batch_windows = [windows[i] for i in idxs]
            input_ids = []
            for pi, s, e in batch_windows:
                seg = sub_ids[pi][s:e][:content]
                input_ids.append([tok.cls_token_id] + seg + [tok.sep_token_id])
            maxlen = max(len(x) for x in input_ids)
            pad = tok.pad_token_id
            ids_t = torch.full((len(input_ids), maxlen), pad, dtype=torch.long)
            att_t = torch.zeros((len(input_ids), maxlen), dtype=torch.long)
            for r, seq in enumerate(input_ids):
                ids_t[r, :len(seq)] = torch.tensor(seq)
                att_t[r, :len(seq)] = 1
            logits = model(input_ids=ids_t, attention_mask=att_t).logits
            lg = logits.float().numpy()
            for r, (pi, s, e) in enumerate(batch_windows):
                seg = lg[r, 1:1 + (e - s), :]          # content positions
                if sums[pi] is None:
                    sums[pi] = np.zeros((len(sub_ids[pi]), seg.shape[1]), dtype=np.float64)
                    counts[pi] = np.zeros(len(sub_ids[pi]), dtype=np.int64)
                sums[pi][s:e] += seg
                counts[pi][s:e] += 1
            if (bi // batch) % 20 == 0:
                done, total = bi + len(idxs), len(order)
                rate = done / max(1e-9, time.time() - t0)
                log(f"[{task}] windows {done}/{total} ({rate:.1f}/s)")
    elapsed = time.time() - t0

    # ---- decode: per word, averaged logits at LAST subtoken -> argmax ------
    pred_bits = [[0] * len(d["tokens"]) for d in docs]
    for pi, words in enumerate(para_words):
        avg = sums[pi] / counts[pi][:, None]
        di = para_owner[pi]
        w0 = para_word0[pi]
        for wi_w, last_abs in enumerate(sub_last[pi]):
            if avg[last_abs].argmax() == eos_id:
                pred_bits[di][w0 + wi_w] = 1

    # ---- score with the engine's own evaluator ------------------------------
    per_doc = []
    micro = {"tp": 0, "fp": 0, "fn": 0}
    for di, doc in enumerate(docs):
        m = ev.prf1(pred_bits[di], doc["labels"])
        per_doc.append({"doc_id": doc["doc_id"], "tokens": len(doc["tokens"]), **m})
        for k in ("tp", "fp", "fn"):
            micro[k] += int(m[k])
    n = len(per_doc)
    macro = {k: sum(d[k] for d in per_doc) / n if n else 0.0
             for k in ("precision", "recall", "f1")}
    tp, fp, fn = micro["tp"], micro["fp"], micro["fn"]
    p_micro = tp / (tp + fp) if tp + fp else 0.0
    r_micro = tp / (tp + fn) if tp + fn else 0.0
    f1_micro = 2 * p_micro * r_micro / (p_micro + r_micro) if p_micro + r_micro else 0.0
    perfect = sum(1 for d in per_doc if d["fp"] == 0 and d["fn"] == 0)

    report = {
        "task": task,
        "segmenter": f"{model_id}@{revision}",
        "documents": n,
        "tokens_total": sum(len(d["tokens"]) for d in docs),
        "macro_P": macro["precision"],
        "macro_R": macro["recall"],
        "macro_F1": macro["f1"],
        "micro_P": p_micro,
        "micro_R": r_micro,
        "micro_F1": f1_micro,
        "micro_tp": tp,
        "micro_fp": fp,
        "micro_fn": fn,
        "perfect_documents": perfect,
        "encoder_protocol": {
            "base_model": "CAMeL-Lab/bert-base-arabic-camelbert-msa",
            "conforms_to": "MBZUAI/sentseg-camelbert-* model card (retrieved 2026-12-17)",
            "decision_rule": "argmax over averaged {O, EOS} logits at the LAST subtoken of each word",
            "long_document_rule": "512-token windows (510 content + specials), stride 64, logits averaged per position",
            "paragraph_rule": task == "PA" and
                "token stream split at bare '\\n' markers; each paragraph segmented independently; markers get no prediction (0 gold boundaries on markers in the pinned dev split)" or
                "no paragraph markers in NP dev; each document segmented as one span",
            "paragraphs": len(para_words),
            "windows": len(windows),
            "batch_size": batch,
            "evaluator": "engine/eval/segmentation_araseg.py prf1 + macro/micro aggregation (verbatim import)",
        },
        "environment": {
            "python": platform.python_version(),
            "torch": torch.__version__,
            "transformers": transformers.__version__,
            "device": "cpu",
            "torch_threads": torch.get_num_threads(),
            "inference_seconds": round(elapsed, 2),
            "utc_completed": datetime.now(UTC).isoformat(timespec="seconds"),
        },
        "per_doc": per_doc,
    }

    out_m = outdir / f"seg_intrinsic_encoder_{task}.json"
    out_p = outdir / f"encoder_predictions_{task}.jsonl"
    out_m.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    with out_p.open("w", encoding="utf-8") as fh:
        for di, doc in enumerate(docs):
            fh.write(json.dumps(
                {"doc_id": doc["doc_id"], "n_tokens": len(doc["tokens"]),
                 "pred_bits": pred_bits[di], "gold_bits": doc["labels"]},
                ensure_ascii=False, separators=(",", ":")) + "\n")
    summary = {k: v for k, v in report.items() if k != "per_doc"}
    log("RESULT " + json.dumps({k: summary[k] for k in
        ("task", "macro_P", "macro_R", "macro_F1", "micro_F1", "perfect_documents", "documents")}))
    log(f"metrics -> {out_m}\npreds   -> {out_p}")
    return summary


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", required=True, type=Path)
    ap.add_argument("--data-pa", required=True, type=Path)
    ap.add_argument("--data-np", required=True, type=Path)
    ap.add_argument("--model-pa", default="MBZUAI/sentseg-camelbert-PA")
    ap.add_argument("--revision-pa", default="8df97e1068c89bfa2b6617d12e0e5859092ff351")
    ap.add_argument("--model-np", default="MBZUAI/sentseg-camelbert-NP")
    ap.add_argument("--revision-np", default="d8ac03e86db7888f6f393edf828f770776515f55")
    ap.add_argument("--outdir", required=True, type=Path)
    ap.add_argument("--tasks", default="PA,NP")
    ap.add_argument("--batch", type=int, default=32)
    args = ap.parse_args()

    def log(msg: str) -> None:
        print(f"{datetime.now(UTC).isoformat(timespec='seconds')} {msg}", flush=True)

    args.outdir.mkdir(parents=True, exist_ok=True)
    tasks = [t.strip().upper() for t in args.tasks.split(",") if t.strip()]
    for t in tasks:
        data = args.data_pa if t == "PA" else args.data_np
        model = args.model_pa if t == "PA" else args.model_np
        rev = args.revision_pa if t == "PA" else args.revision_np
        run_task(t, data, model, rev, args.engine, args.outdir, args.batch, log)


if __name__ == "__main__":
    main()
