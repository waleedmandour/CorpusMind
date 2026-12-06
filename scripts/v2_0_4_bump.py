#!/usr/bin/env python3
"""v2.0.3 -> v2.0.4 version bump: assertion-guarded, idempotent.

Prepared (NOT tagged, NOT published — see the PR) so the post-2.0.3-tag
hardening ships as a NEW version instead of re-using a released one:

  - the v2.0.3 tag has already been moved once after its release, and
    re-using a version number for different binaries means installed
    copies get no update prompt and the Zenodo/CITATION metadata can
    point at the wrong build;
  - 2.0.4 carries the hardening fixes documented under CHANGELOG [2.0.3]
    (chunk-memory bound, native drag-drop registration, RTF parity,
    deadline budget) plus the test-hygiene and documentation updates.

The tag/release decision stays with the maintainer.

Historical version references (CHANGELOG history entries, "post-v2.0.1"/
"v1.2.14" comments, benchmarks/results/**, docs/release_retirement_manifest.csv)
are deliberately untouched. Fails loudly if any live surface is not in the
expected state, so a partial bump can never be committed.

Idempotent: re-running on an already-bumped tree is a no-op (exit 0).

Usage:
    python scripts/v2_0_4_bump.py --date 2026-12-06
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OLD, NEW = "2.0.3", "2.0.4"
OLD_DATE = "2026-12-05"  # the [2.0.3] release date recorded in CITATION.cff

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
    ("CITATION.cff", "date-released: {OLD_DATE}", "date-released: {DATE}", 2),
    ("README.md", "release-v{OLD}-blue", "release-v{NEW}-blue", 1),
    ("README.md", "**Current release: v{OLD}**", "**Current release: v{NEW}**", 1),
    ("README.md", "**Language support (v{OLD}):**", "**Language support (v{NEW}):**", 1),
    ("README.md", '"version":"{OLD}"', '"version":"{NEW}"', 1),
    ("README.md", "(Version {OLD})", "(Version {NEW})", 1),
    # NOTE: the doubled braces are literal braces in the README's biblatex
    # entry (render() replaces the inner {OLD}/{NEW} token, leaving one pair).
    ("README.md", "version      = {{OLD}},", "version      = {{NEW}},", 1),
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

# Cargo.lock is TOML, not npm JSON — project-scoped pin handled separately.
# The v2.0.4 bump missed this file: the lock kept saying 2.0.3, so
# `cargo check/test --locked` failed until it was synced by hand.
_CARGO_LOCK_PIN = re.compile(
    r'(name = "corpusmind-desktop"\nversion = ")' + re.escape(OLD) + '(")'
)


def main() -> None:
    parser = argparse.ArgumentParser(description="CorpusMind v2.0.3 -> v2.0.4 bump (assertion-guarded, idempotent)")
    parser.add_argument("--date", required=True, help="release date YYYY-MM-DD for CITATION.cff date-released")
    args = parser.parse_args()
    date: str = args.date
    if len(date) != 10 or date[4] != "-" or date[7] != "-":
        raise SystemExit(f"FAIL --date must be YYYY-MM-DD, got {date!r}")
    subs = {"{OLD}": OLD, "{NEW}": NEW, "{DATE}": date, "{OLD_DATE}": OLD_DATE}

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

    # Cargo.lock: project-scoped replacement (TOML format, one pin).
    cargo_lock = ROOT / "desktop/src-tauri/Cargo.lock"
    lock_text = cargo_lock.read_text(encoding="utf-8")
    lock_text, n = _CARGO_LOCK_PIN.subn(lambda m: f"{m.group(1)}{NEW}{m.group(2)}", lock_text)
    if n != 1:
        raise SystemExit(f"FAIL desktop/src-tauri/Cargo.lock: expected 1x project pin {OLD!r}, found {n}")
    cargo_lock.write_text(lock_text, encoding="utf-8")
    applied += n
    print("OK desktop/src-tauri/Cargo.lock: 1 project-own pin replacement(s)")

    print(f"\nApplied {applied} replacements across {len(JOBS)} jobs + {_LOCK_EXPECTED} npm lockfiles + Cargo.lock.")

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
        if rel == "engine/pyproject.toml":
            # The blanket substring check false-positives on dependency pins
            # like "sqlalchemy>=2.0.36" — check the actual version field.
            if re.search(r'^version = "2\.0\.3"', text, re.MULTILINE):
                stale.append(rel)
        elif OLD in text:
            stale.append(rel)
    # Lockfiles: scoped to project-own entries — third-party packages may
    # legitimately carry 2.0.3; only corpusmind* pins must have moved.
    for rel in _LOCK_EXPECTED:
        text = (ROOT / rel).read_text(encoding="utf-8")
        if re.search(r'"name": "@?corpusmind(?:-web|/shared)?",\s+"version": "' + re.escape(OLD) + '"', text):
            stale.append(rel)
    cargo_lock = (ROOT / "desktop/src-tauri/Cargo.lock").read_text(encoding="utf-8")
    if re.search(r'name = "corpusmind-desktop"\nversion = "' + re.escape(OLD) + '"', cargo_lock):
        stale.append("desktop/src-tauri/Cargo.lock")
    hook = (ROOT / "web/src/hooks/useEngineVersion.ts").read_text(encoding="utf-8")
    if f'FALLBACK_VERSION = "{OLD}"' in hook:
        stale.append("web/src/hooks/useEngineVersion.ts (live FALLBACK_VERSION)")
    cff = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    if f"version: {OLD}" in cff or f"date-released: {OLD_DATE}" in cff:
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
