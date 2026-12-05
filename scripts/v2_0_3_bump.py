#!/usr/bin/env python3
"""v2.0.2 -> v2.0.3 version bump: assertion-guarded, idempotent.

Pre-release rebuild of the 2.0.2 code base plus the upload-hardening fixes:
  - plugin-http 2.5.9 -> 2.10.0 (webview "Invalid array length" crash)
  - per-file corpus upload with size-scaled deadlines and progress events
  - local RTF -> TXT conversion (desktop) + engine-side .rtf ingestion
  - Arabic Tools: bilingual document-aware sentence grouping, broken-plural
    variable fix, dediacritize flag honored

The lockfile replacement is scoped to the project's OWN entries
("@?corpusmind...") - several third-party packages legitimately sit at
version 2.0.2 in the locks and must not move.

Historical version references (CHANGELOG history entries, "post-v2.0.1"/
"v1.2.14" comments, benchmarks/results/**, docs/release_retirement_manifest.csv)
are deliberately untouched. Fails loudly if any live surface is not in the
expected state, so a partial bump can never be committed.

Idempotent: re-running on an already-bumped tree is a no-op (exit 0).

Usage:
    python scripts/v2_0_3_bump.py --date 2026-12-05
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OLD, NEW = "2.0.2", "2.0.3"

_MONTHS = {
    "01": "jan", "02": "feb", "03": "mar", "04": "apr",
    "05": "may", "06": "jun", "07": "jul", "08": "aug",
    "09": "sep", "10": "oct", "11": "nov", "12": "dec",
}

# (relpath, old_template, new_template, expected_occurrences)
JOBS: list[tuple[str, str, str, int]] = [
    ("package.json", '"version": "{OLD}"', '"version": "{NEW}"', 1),
    ("web/package.json", '"version": "{OLD}"', '"version": "{NEW}"', 1),
    ("shared/package.json", '"version": "{OLD}"', '"version": "{NEW}"', 1),
    ("desktop/src-tauri/tauri.conf.json", '"version": "{OLD}"', '"version": "{NEW}"', 1),
    ("desktop/src-tauri/Cargo.toml", 'version = "{OLD}"', 'version = "{NEW}"', 1),
    ("web/src/hooks/useEngineVersion.ts", 'FALLBACK_VERSION = "{OLD}"', 'FALLBACK_VERSION = "{NEW}"', 1),
    ("engine/pyproject.toml", 'version = "{OLD}"', 'version = "{NEW}"', 1),
    ("engine/app/__init__.py", '__version__ = "{OLD}"', '__version__ = "{NEW}"', 1),
    ("infra/docker-compose.yml", "corpusmind/engine:{OLD}", "corpusmind/engine:{NEW}", 1),
    ("scripts/generate_user_guide_pdf.py", "v{OLD}: bumped alongside the engine version lockstep.", "v{NEW}: bumped alongside the engine version lockstep.", 1),
    ("scripts/generate_arabic_guide_pdf.py", "v{OLD}: bumped alongside the engine version lockstep.", "v{NEW}: bumped alongside the engine version lockstep.", 1),
    ("CITATION.cff", "version: {OLD}", "version: {NEW}", 2),
    ("CITATION.cff", "date-released: 2026-11-01", "date-released: {DATE}", 2),
    ("README.md", "release-v{OLD}-blue", "release-v{NEW}-blue", 1),
    ("README.md", "**Current release: v{OLD}**", "**Current release: v{NEW}**", 1),
    ("README.md", "**Language support (v{OLD}):**", "**Language support (v{NEW}):**", 1),
    ("README.md", '"version":"{OLD}"', '"version":"{NEW}"', 1),
    ("README.md", "(Version {OLD})", "(Version {NEW})", 1),
    ("README.md", "version      = {2.0.2},", "version      = {2.0.3},", 1),
    ("README.md", "month        = nov,", "month        = dec,", 1),
    ("docs/USER_GUIDE.md", "> Version {OLD} | AGPL-3.0-only", "> Version {NEW} | AGPL-3.0-only", 1),
    ("docs/USER_GUIDE.md", "analysis* (Version {OLD}) [Computer software]", "analysis* (Version {NEW}) [Computer software]", 1),
    ("docs/USER_GUIDE_AR.md", "> الإصدار {OLD} | رخصة AGPL-3.0", "> الإصدار {NEW} | رخصة AGPL-3.0", 1),
    ("docs/USER_GUIDE_AR.md", "analysis* (Version {OLD}) [Computer software]", "analysis* (Version {NEW}) [Computer software]", 1),
]

# Lockfile pins are project-scoped: only the corpusmind* package entries move.
_LOCK_PROJECT_PIN = re.compile(
    r'("name": "@?corpusmind(?:-web|/shared)?",(\s+)"version": ")' + re.escape(OLD) + '(")'
)
_LOCK_EXPECTED = {"package-lock.json": 4, "web/package-lock.json": 2}


def main() -> None:
    parser = argparse.ArgumentParser(description="CorpusMind v2.0.2 -> v2.0.3 bump (assertion-guarded, idempotent)")
    parser.add_argument("--date", required=True, help="release date YYYY-MM-DD for CITATION.cff date-released")
    args = parser.parse_args()
    date: str = args.date
    if len(date) != 10 or date[4] != "-" or date[7] != "-":
        raise SystemExit(f"FAIL --date must be YYYY-MM-DD, got {date!r}")
    month = _MONTHS[date[5:7]]
    subs = {"{OLD}": OLD, "{NEW}": NEW, "{DATE}": date, "{MONTH}": month}

    def render(t: str) -> str:
        for token, value in subs.items():
            t = t.replace(token, value)
        return t

    # Idempotency probe: nothing left carrying OLD, first surface already NEW.
    old_found = False
    for rel, old_t, _new_t, _expected in JOBS:
        old = render(old_t)
        if old in (ROOT / rel).read_text(encoding="utf-8"):
            old_found = True
            break
    probe = (ROOT / JOBS[0][0]).read_text(encoding="utf-8")
    if not old_found and render('"version": "{NEW}"') in probe:
        print(f"Already at {NEW} — nothing to do (idempotent no-op).")
        return

    applied = 0
    for rel, old_t, new_t, expected in JOBS:
        old = render(old_t)
        new = render(new_t)
        p = ROOT / rel
        text = p.read_text(encoding="utf-8")
        n = text.count(old)
        if n != expected:
            raise SystemExit(f"FAIL {rel}: expected {expected}x {old!r}, found {n}")
        p.write_text(text.replace(old, new), encoding="utf-8")
        applied += expected
        print(f"OK {rel}: {n} replacement(s)")

    # Lockfiles: project-scoped replacement only.
    for rel, expected in _LOCK_EXPECTED.items():
        p = ROOT / rel
        text = p.read_text(encoding="utf-8")
        new_text, n = _LOCK_PROJECT_PIN.subn(
            lambda m: f'{m.group(1)}{NEW}{m.group(3)}', text
        )
        if n != expected:
            raise SystemExit(f"FAIL {rel}: expected {expected}x project pin {OLD!r}, found {n}")
        p.write_text(new_text, encoding="utf-8")
        applied += n
        print(f"OK {rel}: {n} project-own pin replacement(s)")

    print(f"\nApplied {applied} replacements across {len(JOBS)} jobs + {_LOCK_EXPECTED} lockfiles.")

    # Post-conditions: no live surface still carries the old version.
    live = [
        "package.json", "web/package.json", "shared/package.json",
        "desktop/src-tauri/tauri.conf.json", "desktop/src-tauri/Cargo.toml",
        "web/src/hooks/useEngineVersion.ts",
        "engine/pyproject.toml", "engine/app/__init__.py",
        "infra/docker-compose.yml",
        "scripts/generate_user_guide_pdf.py", "scripts/generate_arabic_guide_pdf.py",
    ]
    stale: list[str] = []
    for rel in live:
        text = (ROOT / rel).read_text(encoding="utf-8")
        if OLD in text:
            stale.append(rel)
    # Lockfiles: scoped to project-own entries — third-party packages may
    # legitimately carry 2.0.2; only corpusmind* pins must have moved.
    for rel in _LOCK_EXPECTED:
        text = (ROOT / rel).read_text(encoding="utf-8")
        if re.search(r'"name": "@?corpusmind(?:-web|/shared)?",\s+"version": "' + re.escape(OLD) + '"', text):
            stale.append(rel)
    hook = (ROOT / "web/src/hooks/useEngineVersion.ts").read_text(encoding="utf-8")
    if f'FALLBACK_VERSION = "{OLD}"' in hook:
        stale.append("web/src/hooks/useEngineVersion.ts (live FALLBACK_VERSION)")
    cff = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    if f"version: {OLD}" in cff or "date-released: 2026-11-01" in cff:
        stale.append("CITATION.cff")
    for rel in ("docs/USER_GUIDE.md", "docs/USER_GUIDE_AR.md"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        if f"> Version {OLD}" in text or f"> الإصدار {OLD}" in text or f"(Version {OLD}) [Computer software]" in text:
            stale.append(rel)
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for snippet in (f"release-v{OLD}-blue", f"Current release: v{OLD}", f"(Version {OLD})"):
        if snippet in readme:
            stale.append("README.md")
    if stale:
        raise SystemExit(f"FAIL stale surfaces still mention {OLD}: {sorted(set(stale))}")
    print("Post-condition: no live surface carries the old version.")


if __name__ == "__main__":
    main()
