#!/usr/bin/env bash
# v2.0.14-rc1 release runbook — push, tag, publish the GitHub PRE-RELEASE.
#
# The rc1 implementation, the rc-review amendments, the v2.0.14 version
# bump, CHANGELOG and both guide PDFs are already committed on local main.
# Files carry 2.0.14; the TAG carries the pre-release marker (v2.0.14-rc1)
# because a -rc1 suffix on an unchanged release number sorts OLDER than
# the released 2.0.13 under semver and Tauri's MSI target needs a numeric
# product version. Provide a token with repo write access and run:
#
#   GH_TOKEN=ghp_<token> bash scripts/v2_0_14_rc1_release.sh
#
# The token needs the classic "repo" scope (or fine-grained Contents +
# Releases read/write on waleedmandour/CorpusMind). It is used transiently
# via the environment and is NEVER written to disk by this script.
set -euo pipefail

: "${GH_TOKEN:?Set GH_TOKEN to a fresh token with repo write access}"
export GIT_ASKPASS="${GIT_ASKPASS:-$PWD/scripts/git_askpass.sh}"

echo "== 1/4 push main =="
git push origin main

echo "== 2/4 tag v2.0.14-rc1 =="
if git rev-parse -q --verify "refs/tags/v2.0.14-rc1" >/dev/null; then
  echo "tag already exists locally — skipping"
else
  git tag -a v2.0.14-rc1 -m "CorpusMind v2.0.14-rc1 (pre-release) — metadata handling & analysis; AI assistant coverage"
fi
git push origin v2.0.14-rc1

echo "== 3/4 create the GitHub pre-release =="
BODY_FILE="$(mktemp)"
python3 - <<'PY'
import json
from pathlib import Path
notes = Path("scripts/v2_0_14_rc1_release_notes.md").read_text(encoding="utf-8")
Path("scripts/v2_0_14_rc1_release_payload.json").write_text(json.dumps({
    "tag_name": "v2.0.14-rc1",
    "target_commitish": "main",
    "name": "CorpusMind v2.0.14-rc1 (pre-release)",
    "body": notes,
    "prerelease": True,          # §14: never mark a rc as a full release
    "draft": False,
}), encoding="utf-8")
PY
curl -sf -X POST \
  -H "Authorization: Bearer $GH_TOKEN" \
  -H "Accept: application/vnd.github+json" \
  https://api.github.com/repos/waleedmandour/CorpusMind/releases \
  -d @scripts/v2_0_14_rc1_release_payload.json > "$BODY_FILE"
python3 - "$BODY_FILE" <<'PY'
import json, sys
r = json.load(open(sys.argv[1]))
print(f"release created: {r.get('html_url')} (prerelease={r.get('prerelease')})")
PY
rm -f "$BODY_FILE" scripts/v2_0_14_rc1_release_payload.json

echo "== 4/4 verify =="
curl -sf -H "Authorization: Bearer $GH_TOKEN" \
  https://api.github.com/repos/waleedmandour/CorpusMind/releases/tags/v2.0.14-rc1 \
  | python3 -c "import json,sys; r=json.load(sys.stdin); print('tag:', r['tag_name'], '| prerelease:', r['prerelease'], '| draft:', r['draft'])"

echo "DONE — release workflow (release.yml) now builds the tagged artifacts;"
echo "its preflight requires the committed guide PDFs, which are already in download/."
