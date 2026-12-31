#!/usr/bin/env bash
# v2.0.14 FINAL release runbook — push main, push the tag, publish the
# GitHub release (the release.yml workflow builds the tagged installers).
#
# All five v2.0.14 commits are already on local main (STTR in CAF,
# Qwen3-Embedding-0.6B, Arabic مدونة terminology, sidebar entries, release
# docs + regenerated guide PDF) and the annotated tag v2.0.14 is created
# locally. The download/CorpusMind_User_Guide_v2.0.14.pdf preflight
# requirement is satisfied by the committed PDF.
#
# Provide a token with repo write access and run from the repo root:
#
#   GH_TOKEN=ghp_<fresh-token> bash scripts/v2_0_14_final_release.sh
#
# The token is used transiently via the environment and is NEVER written
# to disk by this script.
set -euo pipefail

: "${GH_TOKEN:?Set GH_TOKEN to a fresh token with repo write access}"

echo "== 0/4 sanity: token works =="
code=$(curl -s -o /dev/null -w "%{http_code}" -H "Authorization: Bearer $GH_TOKEN" https://api.github.com/user)
[ "$code" = "200" ] || { echo "token rejected by api.github.com (HTTP $code) — request a fresh one"; exit 1; }

echo "== 1/4 push main =="
git push origin main

echo "== 2/4 push tag v2.0.14 =="
if git rev-parse -q --verify "refs/tags/v2.0.14" >/dev/null; then
  echo "local tag exists — pushing"
else
  git tag -a v2.0.14 -m "CorpusMind v2.0.14 — STTR in the CAF report; Qwen3-Embedding-0.6B for Vector KWIC; Arabic corpus = مدونة; Documents/Readability/Compare groups in the sidebar"
fi
git push origin v2.0.14

echo "== 3/4 create the GitHub release =="
BODY_FILE="$(mktemp)"
python3 - <<'PY'
import json
from pathlib import Path
notes = Path("scripts/v2_0_14_release_notes.md").read_text(encoding="utf-8")
Path("scripts/v2_0_14_release_payload.json").write_text(json.dumps({
    "tag_name": "v2.0.14",
    "target_commitish": "main",
    "name": "CorpusMind v2.0.14",
    "body": notes,
    "prerelease": False,          # final release — the rc line is done
    "draft": False,
}), encoding="utf-8")
PY
curl -sf -X POST \
  -H "Authorization: Bearer $GH_TOKEN" \
  -H "Accept: application/vnd.github+json" \
  https://api.github.com/repos/waleedmandour/CorpusMind/releases \
  -d @scripts/v2_0_14_release_payload.json > "$BODY_FILE"
python3 - "$BODY_FILE" <<'PY'
import json, sys
r = json.load(open(sys.argv[1]))
print(f"release created: {r.get('html_url')} (prerelease={r.get('prerelease')})")
PY
rm -f "$BODY_FILE" scripts/v2_0_14_release_payload.json

echo "== 4/4 verify =="
curl -sf -H "Authorization: Bearer $GH_TOKEN" \
  https://api.github.com/repos/waleedmandour/CorpusMind/releases/tags/v2.0.14 \
  | python3 -c "import json,sys; r=json.load(sys.stdin); print('tag:', r['tag_name'], '| prerelease:', r['prerelease'], '| draft:', r['draft'])"

echo "DONE — release.yml now builds the tagged installers (preflight guide"
echo "PDF is committed; the test gate must pass before any asset is attached)."
