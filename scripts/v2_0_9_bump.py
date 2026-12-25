#!/usr/bin/env python3
"""v2.0.8 -> v2.0.9 version bump: assertion-guarded, idempotent.

Modeled on scripts/v2_0_8_bump.py (same JOBS table, same project-scoped
lockfile pins, same post-conditions). Ships as a NEW pre-release: the v2.0.8
tag and its release assets stay untouched. v2.0.9 carries the statistical
validity fixes (keyness corpus sizes / rare reference counts, collocation
measure consistency, Juilland's D normalization), the reference-data
provenance fix (mislabelled BE06 list → honest wordfreq 3.1.1 baseline),
the non-ASCII Authorization 401 fix, the ESLint 9 flat config + CI lint
gate, the self-hosted lab hardening, and the grounding-gold re-freeze.

Historical version references (CHANGELOG history entries, benchmark
artifacts) are deliberately untouched. Fails loudly if any live surface is
not in the expected state, so a partial bump can never be committed.

Idempotent: re-running on an already-bumped tree is a no-op (exit 0).

Usage:
    python scripts/v2_0_9_bump.py --date 2026-12-21
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OLD, NEW = "2.0.8", "2.0.9"
OLD_DATE = "2026-12-11"  # the [2.0.8] release date recorded in CITATION.cff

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
    # v2.0.9: refresh the backend test count claim. The lockstep gate counts
    # test-function definitions (def/async def test_*), not parametrized
    # collection: 1047 + 10 v2.0.9 statistical-regression tests = 1057,
    # re-checked against tests/test_version_lockstep.py's counter.
    ("README.md", "{OLD_TESTS}+ backend tests", "{NEW_TESTS}+ backend tests", 1),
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
_CARGO_LOCK_PIN = re.compile(
    r'(name = "corpusmind-desktop"\nversion = ")' + re.escape(OLD) + '(")'
)

_OLD_TEST_COUNT, _NEW_TEST_COUNT = "1047", "1057"


def main() -> None:
    parser = argparse.ArgumentParser(description="CorpusMind v2.0.8 -> v2.0.9 bump (assertion-guarded, idempotent)")
    parser.add_argument("--date", required=True, help="release date YYYY-MM-DD for CITATION.cff date-released")
    args = parser.parse_args()
    date: str = args.date
    if len(date) != 10 or date[4] != "-" or date[7] != "-":
        raise SystemExit(f"FAIL --date must be YYYY-MM-DD, got {date!r}")
    subs = {
        "{OLD}": OLD, "{NEW}": NEW, "{DATE}": date, "{OLD_DATE}": OLD_DATE,
        "{OLD_TESTS}": _OLD_TEST_COUNT, "{NEW_TESTS}": _NEW_TEST_COUNT,
    }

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

    print(f"\nBumped {applied} surface(s) {OLD} -> {NEW}.")
    print("Post-conditions (run engine/tests/test_version_lockstep.py):")
    print("  python -m pytest tests/test_version_lockstep.py -q")


if __name__ == "__main__":
    main()
