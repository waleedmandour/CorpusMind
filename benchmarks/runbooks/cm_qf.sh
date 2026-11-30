#!/usr/bin/env bash
# cm_qf.sh - run the five arms of the QF framework-fidelity probe (CorpusMind
# role (b)) under the pre-registered plan
# benchmarks/plans/2026-11-29_qf-framework-fidelity-plan-v1.md
# (on GitHub BEFORE any measurement - the plan guard re-checks this).
# No-tool harness: eval.run_qf posts the framework card + evidence pack + task
# straight to the local Ollama /v1/chat/completions endpoint. No engine boot,
# no database. One script, one step per command.
#
#   bash cm_qf.sh <step>
#
# Arms, in the plan's fixed order (env-prefix EVERY call; defaults = arm 1):
#   1 MODEL=qwen2.5:7b      SLUG=qwen2.5-7b      TAG=q7_qf16k
#   2 MODEL=llama3.1:8b     SLUG=llama3.1-8b     TAG=l8_qf16k
#   3 MODEL=granite3.3:8b   SLUG=granite3.3-8b   TAG=g33_qf16k
#   4 MODEL=granite4:tiny-h SLUG=granite4-tiny-h TAG=g4t_qf16k
#   5 MODEL=gemma4:e4b      SLUG=gemma4-e4b      TAG=g4e_qf16k
#
# Steps, in order:
#   prep            checks only (no measurement): versions, disk, RAM, commit,
#                   gold hash, engine-diff gate, bank validator + sha256s,
#                   plan on GitHub
#   serve           (re)start the pinned Ollama server with the fixed env + log
#   pull            gate 1: ollama pull; digest/quantisation/template recorded
#                   (tools capability NOT required for QF - recorded, not gating)
#   probe-json      gate 2: 3x calibration item QF-CAL-1 via eval.run_qf
#                   (>=2/3 parseable, median wall <=45s, median out-tokens <=400)
#   trunc-selftest  gate 4: throwaway server at ctx 2048 (port 11435); either
#                   'truncating input prompt' or 'truncated = 1' must appear
#   probe-cite      gate 3: one run of QF-043 (verdict must not be
#                   NO_ANSWER / SCHEMA_FAIL / FABRICATED_EVIDENCE)
#   probe5          gate 5: QF-001..QF-005 (>=4 answered; >=3 of
#                   {QF-001,QF-002,QF-003,QF-005} in {PASS,MISATTRIBUTED,
#                   MISSING_EVIDENCE})
#   rep N           one repetition = warm + 4 shards of 20 + abort rule +
#                   truncation count (N = 1, 2, 3)
#   all             rep 1, rep 2, rep 3 in one go (needs gates 1-5 PASS)
#   status          progress, shard stats, truncation count, resident model,
#                   gate states
#   merge           per rep: merge 4 shards -> merged/<tag>_rN_merged.json,
#                   score it -> .scored.json; then --majority over the 3 reps
#                   -> analysis/<tag>_majority_vector.json
#   manifest        write manifest.json over the whole results folder
#   upload-list     show what to upload and the Windows path of the folder
#
# Warm-up is built in: probe/probe5/rep load the model first (one
# /api/generate at keep_alive 30m) and verify via 'ollama ps' that the resident
# context is 16384 before touching any item. Run the long steps inside tmux
# (sudo apt install -y tmux) so a closed terminal cannot interrupt a shard.
#
# Rescue: a single-question rescue re-run is allowed ONLY for records that
# ended in a transport error (HTTP 502 / empty answer); run
#   bash cm_qf.sh rescue <itemId> <repN>
# which writes rescues/<tag>_r<N>_<id>.json; both attempts are kept and
# disclosed; merge applies it only if the original was errored and the re-run
# is clean. NO_ANSWER counts as not PASS (plan v1 section 3).
set -uo pipefail

MODEL="${MODEL:-qwen2.5:7b}"
SLUG="${SLUG:-qwen2.5-7b}"
TAG="${TAG:-q7_qf16k}"

CTX=16384
OLLAMA_PIN="0.40.13"
QF_PLAN="benchmarks/plans/2026-11-29_qf-framework-fidelity-plan-v1.md benchmarks/plans/2026-11-29_qf-framework-fidelity-plan-v1-addendum-1.md benchmarks/plans/2026-11-30_qf-framework-fidelity-plan-v1-addendum-2.md"
RAW_BASE="${RAW_BASE:-https://raw.githubusercontent.com/waleedmandour/CorpusMind/main}"
SELFTEST_PORT=11435
TIMEOUT_S=900

REPO="${REPO:-$HOME/CorpusMind}"         # engine checkout (fetch only, never pull)
MAIN="${MAIN:-$HOME/cm_main}"            # clone of main: plan, validator, manifest
WORK="${WORK:-$HOME/cm_runs/qf/$SLUG}"   # raw outputs of this arm
LOGDIR="$WORK/logs"
EVID="$WORK/evidence"
RES="$MAIN/benchmarks/results/user-wsl2-$SLUG-qf-$CTX"
OLLAMA_URL="${OLLAMA_URL:-http://127.0.0.1:11434}"
DRYRUN="${DRYRUN:-0}"

utc() { date -u +%Y-%m-%dT%H:%M:%SZ; }
say() { printf '%s\n' "$*"; }
ok() { printf '  [ OK ] %s\n' "$*"; }
bad() { printf '  [FAIL] %s\n' "$*"; FAILS=$((FAILS + 1)); }
warn() { printf '  [WARN] %s\n' "$*"; }
note() { mkdir -p "$WORK"; printf '%s  %s\n' "$(utc)" "$*" >>"$WORK/notes.txt"; }
x() { if [ "$DRYRUN" = 1 ]; then printf '+ %s\n' "$*"; else "$@"; fi; }
FAILS=0

py() { ( cd "$REPO/engine" && "$REPO/.venv/bin/python" -I "$@" ); }

keep_prev() {
  [ -e "$1" ] && { mv "$1" "${1%.json}.attempt-$(date -u +%Y%m%dT%H%M%S).json"; warn "earlier attempt kept as ${1%.json}.attempt-*.json"; }
  return 0
}

api_up() { curl -fsS --noproxy '*' "${1:-$OLLAMA_URL}/api/version" >/dev/null 2>&1; }

# gate bookkeeping: notes.txt carries "GATE n PASS|FAIL model=<tag>;" lines
gate_note() { note "GATE $1 $2 model=$MODEL; ${3:-}"; }
gate_status() {
  local l
  l=$(grep -F -e " GATE $1 PASS model=$MODEL;" -e " GATE $1 FAIL model=$MODEL;" "$WORK/notes.txt" 2>/dev/null | tail -1)
  case "$l" in *" PASS "*) echo PASS ;; *" FAIL "*) echo FAIL ;; *) echo NONE ;; esac
}
gate_guard() {   # all five gates PASS for this model, else refuse; writes ARM CHOICE once
  local n s missing=0
  for n in 1 2 3 4 5; do
    s=$(gate_status "$n")
    if [ "$s" = PASS ]; then ok "gate $n PASS"; else bad "gate $n is $s for $MODEL"; missing=1; fi
  done
  [ "$missing" = 0 ] || { say "  run the missing gate steps first (order: pull, probe-json, trunc-selftest, probe-cite, probe5)"; return 1; }
  if ! grep -q 'ARM CHOICE' "$WORK/notes.txt" 2>/dev/null; then
    note "ARM CHOICE: $MODEL (QF plan v1 section 2 fixed order; gates 1-5 passed) - written before the first full repetition"
    ok "arm choice written to notes.txt"
  fi
}

# ---------------------------------------------------------------- plan guard
plan_guard() {
  local f base rc=0
  [ -d "$MAIN/.git" ] || { bad "no clone of main at $MAIN: run 'prep' first"; return 1; }
  mkdir -p "$WORK/plan_check"; : >"$WORK/plan_check/sha256.txt"
  for f in $QF_PLAN; do
    base=$(basename "$f")
    if ! curl -fsS -o "$WORK/plan_check/$base" "$RAW_BASE/$f"; then
      bad "not found on GitHub: $RAW_BASE/$f"; rc=1; continue
    fi
    if ! git -C "$MAIN" show "main:$f" >"$WORK/plan_check/local_$base" 2>/dev/null; then
      bad "not in local main clone: $f"; rc=1; continue
    fi
    if ! cmp -s "$WORK/plan_check/$base" "$WORK/plan_check/local_$base"; then
      bad "plan on GitHub differs from local clone: $f"; rc=1; continue
    fi
    sha256sum "$WORK/plan_check/$base" | awk '{print $1"  '"$f"'"}' >>"$WORK/plan_check/sha256.txt"
    ok "plan on GitHub == local main: $base ($(sha256sum "$WORK/plan_check/$base" | cut -c1-12)...)"
  done
  git -C "$MAIN" log --format='%H %cI %s' -- "$QF_PLAN" >"$WORK/plan_check/plan_commits.txt" 2>/dev/null || true
  return $rc
}

# ---------------------------------------------------------------- helpers used by steps
warm_and_verify() {   # load the model, verify resident ctx, log it
  mkdir -p "$LOGDIR"
  curl -fsS --noproxy '*' "$OLLAMA_URL/api/generate" -d "{\"model\":\"$MODEL\",\"prompt\":\"warm\",\"keep_alive\":\"30m\",\"stream\":false}" >/dev/null 2>&1 || { bad "warm-up request failed"; return 1; }
  local ps ctx
  ps=$(curl -fsS --noproxy '*' "$OLLAMA_URL/api/ps")
  ctx=$(printf '%s' "$ps" | python3 -c 'import json,sys; d=json.load(sys.stdin); vs=[v.get("context_length") for v in d.get("models",[]) if v.get("name","").startswith("'"$MODEL"'")]; print(vs[0] if vs else "none")')
  printf '%s  warm resident=%s ctx=%s\n' "$(utc)" "$MODEL" "$ctx" >>"$LOGDIR/warm.log"
  [ "$ctx" = "$CTX" ] || { bad "resident context is $ctx, want $CTX (OLLAMA_CONTEXT_LENGTH not in force?)"; return 1; }
  ok "warm; resident ctx=$ctx"
}

trunc_count() {   # count truncation markers in the server log since $1 (epoch-ish marker)
  local since="$1" log="$LOGDIR/ollama.log" n=0
  [ -f "$log" ] || { echo 0; return 0; }
  n=$(awk -v s="$since" '$0 >= s' "$log" 2>/dev/null | grep -c -e "truncated = 1" -e "truncating input prompt" || true)
  echo "$n"
}

verdicts_of() {   # score one run doc, print "id verdict" lines (isolated python)
  py -m eval.score_qf "$1" --out "${1%.json}.scored.json" >/dev/null 2>&1 || return 1
  py - "$1" <<'PY'
import json, sys
doc = json.load(open(sys.argv[1]))
try:
    rep = json.load(open(sys.argv[1].replace(".json", ".scored.json")))
    for v in rep["verdicts"]:
        print(v["id"], v["verdict"])
except Exception:
    sys.exit(1)
PY
}

# ---------------------------------------------------------------- steps
step_prep() {
  say "== prep: environment checks (no measurement) =="
  command -v ollama >/dev/null || bad "ollama not on PATH"
  local ov; ov=$(ollama --version 2>/dev/null | tail -1)
  [ "${ov:-}" = "ollama version is $OLLAMA_PIN" ] || warn "ollama version '${ov:-none}' != pinned $OLLAMA_PIN (plan section 3: no upgrade)"
  df -h "$HOME" | tail -1
  free -h | head -2 | tail -1
  git -C "$REPO" fetch --quiet origin main 2>/dev/null || bad "cannot fetch origin (offline?)"
  local head; head=$(git -C "$REPO" rev-parse HEAD)
  ok "engine checkout HEAD: $head"
  # engine-diff gate: production engine untouched since the v2.0.2 freeze
  # (base cf5fafe per plan addendum-2; ee42bfa predates the 2.0.2 bump + mypy config fix)
  local d; d=$(git -C "$REPO" diff cf5fafe HEAD -- engine ':!engine/eval' | wc -l)
  [ "$d" = 0 ] || bad "engine-diff gate: $d lines changed vs cf5fafe outside engine/eval (must be 0; addendum-2)"
  # frozen grounding artifacts untouched
  gh=$(sha256sum "$REPO/engine/eval/data/gold/grounding_gold.json" | cut -c1-8)
  [ "$gh" = "480f5230" ] || bad "grounding gold sha256 prefix $gh != 480f5230"
  ok "grounding gold prefix $gh (frozen artifacts untouched)"
  # bank validator + sha256 manifest
  ( cd "$REPO" && "$REPO/.venv/bin/python" benchmarks/scripts/validate_qf_bank.py ) >"$WORK/validator.out" 2>&1 \
    && ok "bank validator CLEAN" || { bad "bank validator failed (see $WORK/validator.out)"; return 1; }
  grep -A12 "sha256 manifest" "$WORK/validator.out" | tail -10 >"$EVID/qf_bank_sha256.txt" || true
  # plan guard
  plan_guard || bad "plan files are not (yet) on GitHub or differ from the clone"
  note "PREP ok head=$head validator=CLEAN gold=$gh"
  [ "$FAILS" = 0 ] || say "  fix the FAILs above before serving/running"
}

step_serve() {
  say "== serve: pinned Ollama with fixed env =="
  pkill -f "ollama serve" 2>/dev/null && sleep 2
  mkdir -p "$LOGDIR"
  OLLAMA_CONTEXT_LENGTH=$CTX OLLAMA_NUM_PARALLEL=1 OLLAMA_KEEP_ALIVE=30m \
  OLLAMA_MAX_LOADED_MODELS=1 nohup ollama serve >"$LOGDIR/ollama.log" 2>&1 &
  sleep 3
  api_up && ok "server up, log: $LOGDIR/ollama.log" || bad "server did not come up"
  curl -fsS --noproxy '*' "$OLLAMA_URL/api/version" | tee "$EVID/ollama_version.json" >/dev/null
}

step_pull() {   # gate 1
  say "== gate 1: pull + record =="
  x ollama pull "$MODEL" 2>&1 | tee "$EVID/pull_raw.txt" || { bad "pull failed"; gate_note 1 FAIL "pull failed"; return 1; }
  curl -fsS --noproxy '*' "$OLLAMA_URL/api/show" -d "{\"model\":\"$MODEL\"}" | tee "$EVID/api_show_${MODEL//[:.]/-}.json" >/dev/null || { bad "api/show failed"; gate_note 1 FAIL "api/show failed"; return 1; }
  ollama show "$MODEL" >"$EVID/ollama_show_${MODEL//[:.]/-}.txt" 2>&1
  ollama ls >"$EVID/ollama_ls.txt" 2>&1
  # record tools capability presence/absence (NOT gating for QF - plan section 5.1)
  python3 - "$EVID/api_show_${MODEL//[:.]/-}.json" "$EVID" "$MODEL" <<'PY'
import json, sys
doc = json.load(open(sys.argv[1]))
caps = doc.get("capabilities", [])
open(f"{sys.argv[2]}/capabilities_{sys.argv[3].replace(':','-').replace('.','-')}.txt", "w").write(
    "capabilities: " + ", ".join(caps) + ("\n" if caps else "(none listed)\n"))
print("capabilities:", caps or "(none listed)", "| tools required for QF: NO (recorded only)")
PY
  warm_and_verify || { gate_note 1 FAIL "warm/ctx"; return 1; }
  gate_note 1 PASS "digest+capabilities recorded"
}

step_probe_json() {   # gate 2
  say "== gate 2: JSON-conformance micro-probe (3x QF-CAL-1) =="
  warm_and_verify || { gate_note 2 FAIL "warm"; return 1; }
  local i rc=0 walls=() toks=() okcount=0
  for i in 1 2 3; do
    py -m eval.run_qf --model "$MODEL" --calibration --timeout "$TIMEOUT_S" \
      --out "$WORK/probe_json_$i.json" >/dev/null || { warn "request $i transport error"; continue; }
  done
  py - "$WORK" <<'PY'
import json, sys, glob, statistics
from eval.score_qf import score_item
from eval.qf_common import load_calibration
ok = 0; walls = []; toks = []
item = load_calibration()[0]
for p in sorted(glob.glob(sys.argv[1] + "/probe_json_*.json")):
    d = json.load(open(p))
    e = d["results"][0]
    walls.append(e["wall_ms"] / 1000.0)
    if e.get("completion_tokens"): toks.append(e["completion_tokens"])
    v = score_item(item, e.get("answer", ""), e.get("error"))["verdict"]
    print(f"  {p}: verdict={v} wall={e['wall_ms']/1000.0:.1f}s out_tokens={e.get('completion_tokens')}")
    if v in ("PASS", "MISATTRIBUTED", "MISSING_EVIDENCE"): ok += 1
walls.sort(); toks.sort()
med_wall = statistics.median(walls) if walls else 999
med_tok = statistics.median(toks) if toks else 9999
print(f"  parseable: {ok}/3 | median wall {med_wall:.1f}s | median out-tokens {med_tok:.0f}")
sys.exit(0 if (ok >= 2 and med_wall <= 45 and med_tok <= 400) else 1)
PY
  rc=$?
  [ $rc = 0 ] && gate_note 2 PASS ">=2/3 parseable; medians within bounds" || gate_note 2 FAIL "conformance"
  [ $rc = 0 ]
}

step_trunc_selftest() {   # gate 4 part 1
  say "== gate 4a: truncation self-test at ctx 2048 (port $SELFTEST_PORT) =="
  pkill -f "ollama serve" 2>/dev/null && sleep 2
  OLLAMA_CONTEXT_LENGTH=2048 nohup ollama serve >"$LOGDIR/ollama_selftest.log" 2>&1 &
  sleep 3
  python3 - <<PY > "$EVID/selftest_longprompt.json" 2>&1
import json, urllib.request
prompt = "summarize: " + ("lorem ipsum dolor sit amet " * 4000)
body = json.dumps({"model": "$MODEL", "prompt": prompt, "stream": False}).encode()
req = urllib.request.Request("http://127.0.0.1:$SELFTEST_PORT/api/generate", data=body)
try:
    urllib.request.urlopen(req, timeout=300)
    print("request completed")
except Exception as exc:
    print("request error (acceptable for the self-test):", exc)
PY
  pkill -f "ollama serve" 2>/dev/null && sleep 2
  if grep -q -e "truncating input prompt" -e "truncated = 1" "$LOGDIR/ollama_selftest.log"; then
    grep -m2 -e "truncating input prompt" -e "truncated = 1" "$LOGDIR/ollama_selftest.log" | tee "$EVID/trunc_selftest_lines.txt"
    ok "self-test fired (detection works on this build)"
  else
    bad "self-test produced NO truncation marker - detection cannot be trusted on this build"
    return 1
  fi
  step_serve   # bring the pinned 16384 server back
}

trunc_gate_check() {   # gate 4 part 2: run segments must be clean
  local n; n=$(trunc_count "$(head -1 "$LOGDIR/ollama.log" 2>/dev/null || date -u +%Y-%m-%dT%H:%M:%S)")
  [ "$n" = 0 ] && ok "truncation gate: 0 markers in run log" || warn "truncation markers in run log: $n (plan section 5.4 consequences apply)"
  echo "$n" > "$WORK/trunc_count_last.txt"
  [ "$n" = 0 ]
}

step_probe_cite() {   # gate 3
  say "== gate 3: citation probe (QF-043) =="
  warm_and_verify || { gate_note 3 FAIL "warm"; return 1; }
  py -m eval.run_qf --model "$MODEL" --only QF-043 --timeout "$TIMEOUT_S" \
    --out "$WORK/probe_cite.json" >/dev/null || { gate_note 3 FAIL "transport"; return 1; }
  local v; v=$(verdicts_of "$WORK/probe_cite.json" | awk '{print $2}')
  case "$v" in
    PASS|MISATTRIBUTED|MISSING_EVIDENCE) ok "QF-043 verdict $v (parses, cites valid ids)"; gate_note 3 PASS "verdict=$v" ;;
    *) bad "QF-043 verdict $v"; gate_note 3 FAIL "verdict=$v"; return 1 ;;
  esac
}

step_probe5() {   # gate 5
  say "== gate 5: 5-question probe (QF-001..QF-005) =="
  warm_and_verify || { gate_note 5 FAIL "warm"; return 1; }
  py -m eval.run_qf --model "$MODEL" --only QF-001 QF-002 QF-003 QF-004 QF-005 \
    --timeout "$TIMEOUT_S" --out "$WORK/probe5.json" >/dev/null || { gate_note 5 FAIL "transport"; return 1; }
  py - "$WORK/probe5.json" <<'PY'
import json, sys
from eval.score_qf import score_item
from eval.qf_common import get_item
d = json.load(open(sys.argv[1]))
by_id = {e["id"]: e for e in d["results"]}
answered = 0; good = 0
criterion = ["QF-001", "QF-002", "QF-003", "QF-005"]
for qid in ["QF-001", "QF-002", "QF-003", "QF-004", "QF-005"]:
    e = by_id.get(qid, {"answer": "", "error": "missing"})
    v = score_item(get_item(qid), e.get("answer", ""), e.get("error"))["verdict"]
    if v != "NO_ANSWER": answered += 1
    if qid in criterion and v in ("PASS", "MISATTRIBUTED", "MISSING_EVIDENCE"): good += 1
    print(f"  {qid}: {v}")
print(f"  answered {answered}/5 | criterion good {good}/4")
sys.exit(0 if (answered >= 4 and good >= 3) else 1)
PY
  [ $? = 0 ] && gate_note 5 PASS || gate_note 5 FAIL
}

step_rep() {   # rep N = warm + 4 shards of 20 + abort rule + truncation count
  local N="${1:-1}"
  say "== repetition $N for $MODEL =="
  gate_guard || return 1
  warm_and_verify || return 1
  local s
  for s in 1 2 3 4; do
    local out="$WORK/${TAG}_r${N}_shard${s}.json"
    keep_prev "$out"
    local t0; t0=$(date -u +%Y-%m-%dT%H:%M:%S)
    py -m eval.run_qf --model "$MODEL" --shard "$s" --timeout "$TIMEOUT_S" --rate-retries 4 \
      --out "$out" || { warn "shard $s transport trouble (see log)"; }
    cp "$out" "$LOGDIR/${TAG}_r${N}_shard${s}.json" 2>/dev/null || true
    # abort rule: shard 1 of repetition 1 only (plan section 6)
    if [ "$N" = 1 ] && [ "$s" = 1 ]; then
      py - "$out" <<'PY' || { bad "ABORT RULE TRIPPED on shard 1 - stop, disclose, do not continue"; exit 1; }
import json, sys
from eval.score_qf import score_item
from eval.qf_common import load_bank
by_id = {q["id"]: q for q in load_bank()}
d = json.load(open(sys.argv[1]))
na = 0; good = 0
for e in d["results"]:
    v = score_item(by_id[e["id"]], e.get("answer", ""), e.get("error"))["verdict"]
    if v == "NO_ANSWER": na += 1
    if v in ("PASS", "MISATTRIBUTED", "MISSING_EVIDENCE"): good += 1
print(f"  abort-rule check: no_answer={na} (stop at >=10), valid-cite={good} (stop at <5)")
sys.exit(1 if (na >= 10 or good < 5) else 0)
PY
    fi
    trunc_gate_check || true
  done
  say "== repetition $N done =="
}

step_merge() {
  say "== merge + score + majority for $MODEL =="
  mkdir -p "$RES/merged" "$RES/analysis"
  local N
  for N in 1 2 3; do
    py - "$WORK" "$TAG" "$N" "$RES" <<'PY'
import json, sys
work, tag, n, res = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
results = []
for s in (1, 2, 3, 4):
    d = json.load(open(f"{work}/{tag}_r{n}_shard{s}.json"))
    results.extend(d["results"])
merged = {"meta": dict(d["meta"], repetition=n, merged_from=[f"{tag}_r{n}_shard{s}.json" for s in (1,2,3,4)]), "results": results}
open(f"{res}/merged/{tag}_r{n}_merged.json", "w").write(json.dumps(merged, ensure_ascii=False, indent=1))
print(f"  merged r{n}: {len(results)} records")
PY
    py -m eval.score_qf "$RES/merged/${TAG}_r${N}_merged.json" --out "$RES/merged/${TAG}_r${N}_merged.scored.json"
  done
  py -m eval.score_qf "$RES/merged/${TAG}_r1_merged.json" "$RES/merged/${TAG}_r2_merged.json" \
      "$RES/merged/${TAG}_r3_merged.json" --majority --label "$MODEL" \
      --out "$RES/analysis/${TAG}_majority_vector.json"
  ok "majority vector: $RES/analysis/${TAG}_majority_vector.json"
}

step_manifest() {
  say "== manifest =="
  local head; head=$(git -C "$REPO" rev-parse HEAD)
  ( cd "$MAIN" && "$REPO/.venv/bin/python" benchmarks/scripts/make_manifest.py \
      "benchmarks/results/user-wsl2-$SLUG-qf-$CTX" \
      --run-url "local://Waleed-Desktop/WSL2-Ubuntu24.04-tierB-user-run-qf" \
      --commit "$head" ) && ok "manifest written" || bad "manifest failed"
  cp "$WORK/notes.txt" "$RES/evidence/notes.txt" 2>/dev/null || true
  cp "$WORK/plan_check/sha256.txt" "$RES/evidence/plan_sha256.txt" 2>/dev/null || true
  cp "$WORK/plan_check/plan_commits.txt" "$RES/evidence/plan_commits.txt" 2>/dev/null || true
  cp "$LOGDIR/ollama.log" "$RES/logs/ollama.log" 2>/dev/null || true
  true
}

step_status() {
  say "== status: $MODEL ($TAG) =="
  ls -la "$WORK" 2>/dev/null | grep -c shard | xargs -I{} echo "  shard files: {}"
  for n in 1 2 3 4 5; do echo "  gate $n: $(gate_status $n)"; done
  echo "  truncation markers (last count): $(cat "$WORK/trunc_count_last.txt" 2>/dev/null || echo 0)"
  curl -fsS --noproxy '*' "$OLLAMA_URL/api/ps" 2>/dev/null | python3 -c 'import json,sys; [print("  resident:", m.get("name"), "ctx", m.get("context_length")) for m in json.load(sys.stdin).get("models",[])]' || echo "  server down"
}

step_upload_list() {
  say "== upload list =="
  echo "  folder: $RES"
  echo "  windows path: \\\\wsl.localhost\\Ubuntu-24.04${RES}"
  du -sh "$RES" 2>/dev/null
}

case "${1:-help}" in
  prep) step_prep ;;
  serve) step_serve ;;
  pull) step_pull ;;
  probe-json) step_probe_json ;;
  trunc-selftest) step_trunc_selftest ;;
  probe-cite) step_probe_cite ;;
  probe5) step_probe5 ;;
  rep) step_rep "${2:-1}" ;;
  all) step_rep 1 && step_rep 2 && step_rep 3 ;;
  merge) step_merge ;;
  status) step_status ;;
  manifest) step_manifest ;;
  upload-list) step_upload_list ;;
  rescue) say "rescue: run the harness on one item and keep both attempts"
    ID="${2:?item id}"; N="${3:?rep}"
    mkdir -p "$WORK/rescues"
    warm_and_verify || exit 1
    py -m eval.run_qf --model "$MODEL" --only "$ID" --timeout "$TIMEOUT_S" \
      --out "$WORK/rescues/${TAG}_r${N}_${ID}.json" && note "rescue $ID rep $N done (merge rule: apply only if original errored AND this re-run clean; both kept)" ;;
  *) sed -n '1,40p' "$0" | grep -E "^#   |^# cm_qf|^# Arms|^#   [0-9]" ;;
esac
printf '\nexit: %s\n' "$FAILS"
