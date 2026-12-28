#!/usr/bin/env python3
"""v2.0.13-rc1 -> v2.0.14 version bump: assertion-guarded, idempotent.

Follows the JOBS-table pattern of scripts/v2_0_13_rc1_bump.py. This bump
implements the rc-review version amendment:

* A ``-rc1`` suffix on an UNCHANGED release number sorts OLDER than the
  released 2.0.13 (semver: pre-release < release), so tag ``v2.0.13-rc1``
  would sort below the release it claims to follow.
* Tauri's Windows MSI target cannot carry the prerelease suffix either
  (MSI ProductVersion must be numeric).

Fix: every version surface moves to the PLAIN ``2.0.14`` (files), and the
git tag / GitHub pre-release carries the ``v2.0.14-rc1`` marker. That is
the same file-version + tag convention as the 2.0.4 pre-release, and it
makes the rc sort AFTER 2.0.13 everywhere semver is compared. Because the
files now carry a plain three-part version, the PEP 440 special case for
``engine/pyproject.toml`` (``2.0.13rc1``) disappears.

Usage:
    python scripts/v2_0_14_bump.py --date 2026-12-28
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OLD, NEW = "2.0.13-rc1", "2.0.14"
# PEP 440 normalized form the previous prerelease bump left in
# engine/pyproject.toml ONLY (the dashed literal is invalid there).
OLD_PEP440, NEW_PEP440 = "2.0.13rc1", "2.0.14"

JOBS: list[tuple[str, str, str, int]] = [
    ("package.json", '"version": "{OLD}"', '"version": "{NEW}"', 1),
    ("web/package.json", '"version": "{OLD}"', '"version": "{NEW}"', 1),
    ("shared/package.json", '"version": "{OLD}"', '"version": "{NEW}"', 1),
    ("desktop/src-tauri/tauri.conf.json", '"version": "{OLD}"', '"version": "{NEW}"', 1),
    ("desktop/src-tauri/Cargo.toml", 'version = "{OLD}"', 'version = "{NEW}"', 1),
    ("web/src/hooks/useEngineVersion.ts", 'FALLBACK_VERSION = "{OLD}"', 'FALLBACK_VERSION = "{NEW}"', 1),
    # The PEP 440 workaround dies with the prerelease suffix: a plain
    # three-part version is valid in pyproject directly.
    ("engine/pyproject.toml", 'version = "{OLD_PEP440}"', 'version = "{NEW_PEP440}"', 1),
    ("engine/app/__init__.py", '__version__ = "{OLD}"', '__version__ = "{NEW}"', 1),
    # infra/Dockerfile carries NO version surface (the "v2.0.13-1" string in
    # it is a historical comment, protected by rule 8) — the engine image tag
    # lives only in infra/docker-compose.yml.
    ("infra/docker-compose.yml", "corpusmind/engine:{OLD}", "corpusmind/engine:{NEW}", 1),
    ("scripts/generate_user_guide_pdf.py", "v{OLD}: bumped alongside the engine version lockstep.", "v{NEW}: bumped alongside the engine version lockstep.", 1),
    ("scripts/generate_arabic_guide_pdf.py", "v{OLD}: bumped alongside the engine version lockstep.", "v{NEW}: bumped alongside the engine version lockstep.", 1),
    ("CITATION.cff", "version: {OLD}", "version: {NEW}", 2),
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
    r'("name": "@?corpusmind(?:-web|/shared)?",(\s+)"version": ")'
    + re.escape(OLD) + '(")'
)
_LOCK_EXPECTED = {"package-lock.json": 4, "web/package-lock.json": 2}

_CARGO_LOCK_PIN = re.compile(
    r'(name = "corpusmind-desktop"\nversion = ")' + re.escape(OLD) + '(")'
)

# Static def + async def count in engine/tests/test_*.py after the
# rc-review amendments (counted exactly the way
# test_readme_test_count_not_overstated counts: 1249).
_OLD_TEST_COUNT, _NEW_TEST_COUNT = "1238", "1249"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="CorpusMind v2.0.13-rc1 -> v2.0.14 bump (assertion-guarded, idempotent)")
    parser.add_argument("--date", required=True,
                        help="release date YYYY-MM-DD for CITATION.cff date-released")
    args = parser.parse_args()
    date: str = args.date
    if len(date) != 10 or date[4] != "-" or date[7] != "-":
        raise SystemExit(f"FAIL --date must be YYYY-MM-DD, got {date!r}")
    subs = {
        "{OLD}": OLD, "{NEW}": NEW, "{DATE}": date,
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

    # CITATION.cff date-released — kept at the release date (idempotent).
    cff = ROOT / "CITATION.cff"
    cff_text = cff.read_text(encoding="utf-8")
    if "date-released: " + date not in cff_text:
        cff_text, n = re.subn(
            r"date-released: \d{4}-\d{2}-\d{2}", f"date-released: {date}", cff_text
        )
        if n != 2:
            raise SystemExit(f"FAIL CITATION.cff: expected 2x date-released, found {n}")
        cff.write_text(cff_text, encoding="utf-8")
        applied += n
        print(f"OK CITATION.cff: date-released -> {date}")
    else:
        print("SKIP CITATION.cff: date-released already " + date)

    print(f"\nBumped {applied} surface(s) {OLD} -> {NEW}.")
    print("Post-conditions (run engine/tests/test_version_lockstep.py):")
    print("  python -m pytest tests/test_version_lockstep.py -q")


if __name__ == "__main__":
    main()
