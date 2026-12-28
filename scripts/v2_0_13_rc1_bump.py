#!/usr/bin/env python3
"""v2.0.13 -> v2.0.13-rc1 version bump: assertion-guarded, idempotent.

Modeled on scripts/v2_0_13_bump.py (the JOBS-table pattern). This is the
PRE-RELEASE bump for 2.0.13-rc1 (metadata handling & analysis; AI assistant
coverage) per the §12 table of the build prompt.

Version-surface notes specific to a prerelease:

* npm / Cargo / docker / CITATION.cff / README / guides all use the plain
  prerelease form ``2.0.13-rc1`` (npm semver, Cargo semver, docker tags and
  CFF all allow the ``-rc1`` suffix).
* ``engine/pyproject.toml`` MUST use the PEP 440 normalized form
  ``2.0.13rc1`` — pip's PEP 440 parser rejects ``2.0.13-rc1`` in
  pyproject (it normalizes to ``2.0.13rc1`` for comparisons, but the
  literal string is invalid there). ``engine/app/__init__.py.__version__``
  keeps the human-facing ``2.0.13-rc1``; the version-lockstep test
  normalizes both sides when comparing (see test_version_lockstep.py).

The CHANGELOG ``[2.0.13-rc1]`` section was written before the bump (this
script only moves version surfaces).

Usage:
    python scripts/v2_0_13_rc1_bump.py --date 2026-12-28
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OLD, NEW = "2.0.13", "2.0.13-rc1"
# PEP 440 normalized form for engine/pyproject.toml ONLY (pip rejects the
# dashed literal in pyproject; see module docstring).
OLD_PEP440, NEW_PEP440 = "2.0.13", "2.0.13rc1"
OLD_DATE = "2026-12-26"  # the [2.0.13] date recorded in CITATION.cff

JOBS: list[tuple[str, str, str, int]] = [
    ("package.json", '"version": "{OLD}"', '"version": "{NEW}"', 1),
    ("web/package.json", '"version": "{OLD}"', '"version": "{NEW}"', 1),
    ("shared/package.json", '"version": "{OLD}"', '"version": "{NEW}"', 1),
    ("desktop/src-tauri/tauri.conf.json", '"version": "{OLD}"', '"version": "{NEW}"', 1),
    ("desktop/src-tauri/Cargo.toml", 'version = "{OLD}"', 'version = "{NEW}"', 1),
    ("web/src/hooks/useEngineVersion.ts", 'FALLBACK_VERSION = "{OLD}"', 'FALLBACK_VERSION = "{NEW}"', 1),
    # PEP 440 normalized: the one surface where the dashed form is invalid.
    ("engine/pyproject.toml", 'version = "{OLD_PEP440}"', 'version = "{NEW_PEP440}"', 1),
    ("engine/app/__init__.py", '__version__ = "{OLD}"', '__version__ = "{NEW}"', 1),
    # infra/Dockerfile carries NO version surface (the "v2.0.13-1" string in
    # it is a historical comment, protected by rule 8) — the engine image tag
    # lives only in infra/docker-compose.yml.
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
    ("README.md", "version      = {{OLD}},", "version      = {{NEW}},", 1),
    ("README.md", "{OLD_TESTS}+ backend tests", "{NEW_TESTS}+ backend tests", 1),
    ("docs/USER_GUIDE.md", "> Version {OLD} | AGPL-3.0-only", "> Version {NEW} | AGPL-3.0-only", 1),
    ("docs/USER_GUIDE.md", "analysis* (Version {OLD}) [Computer software]", "analysis* (Version {NEW}) [Computer software]", 1),
    ("docs/USER_GUIDE_AR.md", "> الإصدار {OLD} | رخصة AGPL-3.0", "> الإصدار {NEW} | رخصة AGPL-3.0", 1),
    ("docs/USER_GUIDE_AR.md", "analysis* (Version {OLD}) [Computer software]", "analysis* (Version {NEW}) [Computer software]", 1),
]

_LOCK_PROJECT_PIN = re.compile(
    r'("name": "@?corpusmind(?:-web|/shared)?",(\s+)"version": ")' + re.escape(OLD) + '(")')
_LOCK_EXPECTED = {"package-lock.json": 4, "web/package-lock.json": 2}

_CARGO_LOCK_PIN = re.compile(
    r'(name = "corpusmind-desktop"\nversion = ")' + re.escape(OLD) + '(")')

# Real, verified test count after the rc1 workstream (engine/tests def count
# as counted by test_readme_test_count_not_overstated: 1238).
_OLD_TEST_COUNT, _NEW_TEST_COUNT = "1187", "1238"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="CorpusMind v2.0.13 -> v2.0.13-rc1 bump (assertion-guarded, idempotent)")
    parser.add_argument("--date", required=True,
                        help="release date YYYY-MM-DD for CITATION.cff date-released")
    args = parser.parse_args()
    date: str = args.date
    if len(date) != 10 or date[4] != "-" or date[7] != "-":
        raise SystemExit(f"FAIL --date must be YYYY-MM-DD, got {date!r}")
    subs = {
        "{OLD}": OLD, "{NEW}": NEW, "{DATE}": date, "{OLD_DATE}": OLD_DATE,
        "{OLD_PEP440}": OLD_PEP440, "{NEW_PEP440}": NEW_PEP440,
        "{OLD_TESTS}": _OLD_TEST_COUNT, "{NEW_TESTS}": _NEW_TEST_COUNT,
    }

    def render(t: str) -> str:
        for token, value in subs.items():
            t = t.replace(token, value)
        return t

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
        n_old = text.count(old)
        n_new = text.count(new)
        # Tolerant of a partially applied bump: accept OLD (replace) or NEW (skip).
        if n_old == expected:
            p.write_text(text.replace(old, new), encoding="utf-8")
            applied += expected
            print(f"OK {rel}: {n_old} replacement(s)")
        elif n_new == expected:
            print(f"SKIP {rel}: already at {NEW}")
        else:
            raise SystemExit(
                f"FAIL {rel}: expected {expected}x {old!r} or {new!r}, "
                f"found old={n_old} new={n_new}"
            )

    for rel, expected in _LOCK_EXPECTED.items():
        p = ROOT / rel
        text = p.read_text(encoding="utf-8")
        new_text, n = _LOCK_PROJECT_PIN.subn(
            lambda m: f'{m.group(1)}{NEW}{m.group(3)}', text
        )
        if n != expected:
            # already migrated? count NEW project-own pins
            new_pin_re = re.compile(
                r'("name": "@?corpusmind(?:-web|/shared)?",(\s+)"version": ")'
                + re.escape(NEW) + '(")'
            )
            m_new = len(new_pin_re.findall(text))
            if m_new == expected:
                print(f"SKIP {rel}: already at {NEW}")
                continue
            raise SystemExit(f"FAIL {rel}: expected {expected}x project pin {OLD!r} or {NEW!r}, found old={n} new={m_new}")
        p.write_text(new_text, encoding="utf-8")
        applied += n
        print(f"OK {rel}: {n} project-own pin replacement(s)")

    cargo_lock = ROOT / "desktop/src-tauri/Cargo.lock"
    lock_text = cargo_lock.read_text(encoding="utf-8")
    lock_text, n = _CARGO_LOCK_PIN.subn(lambda m: f"{m.group(1)}{NEW}{m.group(2)}", lock_text)
    if n != 1:
        cargo_new_pin = re.compile(
            r'(name = "corpusmind-desktop"\nversion = ")' + re.escape(NEW) + '(")')
        if len(cargo_new_pin.findall(lock_text)) == 1:
            print("SKIP desktop/src-tauri/Cargo.lock: already at " + NEW)
        else:
            raise SystemExit(f"FAIL desktop/src-tauri/Cargo.lock: expected 1x project pin {OLD!r} or {NEW!r}, found old={n}")
    else:
        cargo_lock.write_text(lock_text, encoding="utf-8")
        applied += n
        print("OK desktop/src-tauri/Cargo.lock: 1 project-own pin replacement(s)")

    print(f"\nBumped {applied} surface(s) {OLD} -> {NEW}.")
    print("Post-conditions (run engine/tests/test_version_lockstep.py):")
    print("  python -m pytest tests/test_version_lockstep.py -q")


if __name__ == "__main__":
    main()
