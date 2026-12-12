#!/usr/bin/env bash
# Ad-hoc sign a Tauri macOS .app bundle and rebuild its DMG.
#
# Why this exists (v2.0.8-1 field report): with signingIdentity=null (no
# Apple Developer secrets), tauri-bundler ships the .app WITHOUT a
# bundle-level signature — no Contents/_CodeSignature/CodeResources. The
# executables themselves carry linker ad-hoc signatures (arm64 ld always
# emits one), so the build passes and the smoke tests run, but Gatekeeper
# validates the WHOLE BUNDLE of a quarantined (downloaded) app and rejects
# an unsealed bundle with "App is damaged and can't be opened" — reported
# on an M1 with the v2.0.8-1 aarch64 DMG. x86_64 never hits the kernel's
# mandatory-signature path, which is why the Intel DMG never surfaced it.
#
# What this does, in order:
#   1. Ad-hoc sign every Mach-O file OUTSIDE *.framework — the nested
#      PyInstaller onedir engine, the Caddy sidecar and every collected
#      .so/.dylib (they live under Contents/Resources/). Framework members
#      (Python.framework) keep their PyInstaller signatures: the first
#      re-sign run proved codesign refuses their paths ("bundle format is
#      ambiguous"), and the CI smoke test already proves those signatures
#      load on this exact runner OS.
#   2. Ad-hoc sign the .app bundle WITHOUT --deep: creates
#      Contents/_CodeSignature/CodeResources, sealing Info.plist and all
#      resources by hash. (--deep would re-walk Python.framework and hit
#      the same ambiguity.)
#   3. VERIFY --strict (non-deep): hard-fails the build if the seal or the
#      main executable's signature is invalid. This is the gate — a future
#      bundler change that drops the seal fails the release.
#   4. Re-create the DMG from the SIGNED app (the bundler's DMG contains
#      the unsigned bundle), overwriting the bundler's output so the
#      existing release-attach globs keep working.
#
# An ad-hoc signature is the maximum achievable WITHOUT Apple Developer
# ID signing + notarization: the app then opens via the standard
# Gatekeeper flow (right-click -> Open / System Settings -> Open Again,
# or `xattr -dr com.apple.quarantine` on the app). It removes the
# "damaged" classification, not the unidentified-developer warning.
#
# Usage: ci_macos_adhoc_sign.sh <path/to/App.app> <aarch64|x64> <version> [volname]
set -euo pipefail

APP="$1"
ARCH_LABEL="$2"          # aarch64 (arm64 job) | x64 (Intel job) — matches tauri's DMG naming
VERSION="$3"             # tauri.conf.json version, e.g. 2.0.8 — read by the caller
VOLNAME="${4:-CorpusMind}"

if [ ! -d "$APP" ]; then
  echo "ERROR: app bundle not found: $APP" >&2
  exit 1
fi

echo "== 1/4 signing nested Mach-O files (framework contents excluded) =="
# Plain Mach-O files (executables, .so, .dylib) — file(1) matches 'Mach-O
# ... executable / dynamically linked shared library / universal binary'.
# Everything inside a *.framework is SKIPPED: the first re-sign run proved
# codesign refuses paths like Python.framework/Python ("bundle format is
# ambiguous (could be app or framework)" — PyInstaller ships the versioned
# layout as real copies, not symlinks) and that failure killed the whole
# pipeline. Framework members keep their PyInstaller signatures, which the
# CI smoke test already proves loadable on this exact runner OS.
SIGNED_NESTED=0
while IFS= read -r -d '' f; do
  case "$f" in *.framework/*) continue ;; esac
  if file "$f" 2>/dev/null | grep -q 'Mach-O'; then
    codesign --force --sign - "$f"
    SIGNED_NESTED=$((SIGNED_NESTED + 1))
  fi
done < <(find "$APP" -type f -print0)
echo "   signed ${SIGNED_NESTED} nested Mach-O files"

echo "== 2/4 signing the .app bundle (ad-hoc, no --deep) =="
# NO --deep: it would re-walk and re-sign the nested Python.framework with
# the same ambiguity that killed the flat loop. Without it, codesign signs
# the main executable and creates the bundle seal; the framework tree and
# every other resource are sealed into _CodeSignature/CodeResources by
# hash, and framework members keep their own working signatures.
codesign --force --sign - "$APP"

echo "== 3/4 verifying (--strict; any error fails the build) =="
# Non-deep strict verify: validates the bundle seal + the main executable.
# (--verify --deep would re-walk the ambiguous framework and fail for the
# same reason --deep signing would.)
codesign --verify --strict "$APP"
# The seal must exist — the actual v2.0.8-1 defect.
if [ ! -f "$APP/Contents/_CodeSignature/CodeResources" ]; then
  echo "ERROR: Contents/_CodeSignature/CodeResources missing after signing" >&2
  exit 1
fi
echo "   OK: bundle seal present (_CodeSignature/CodeResources)"

echo "== 4/4 re-creating the DMG from the signed app =="
# dirname($APP) ends in .../bundle/macos, so one level up IS .../bundle —
# the DMG dir is .../bundle/dmg. The first dispatch run wrote to
# .../bundle/bundle/dmg (one 'bundle' too many) and the release-attach glob
# silently picked up the bundler's UNSIGNED dmg instead — this assertion
# makes that class of path bug impossible to repeat silently.
DMG_DIR="$(dirname "$APP")/../dmg"
mkdir -p "$DMG_DIR"
case "$(cd "$DMG_DIR" && pwd -P)" in
  */bundle/dmg) ;;
  *) echo "ERROR: DMG_DIR is not .../bundle/dmg: $DMG_DIR" >&2; exit 1 ;;
esac
# Remove every dmg in the attach-glob directory first: after this step the
# glob must only match the SIGNED artifact.
rm -f "$DMG_DIR"/*.dmg
DMG_OUT="$DMG_DIR/CorpusMind_${VERSION}_${ARCH_LABEL}.dmg"
# Stage the standard drag-to-install layout the bundler produces:
# CorpusMind.app + an Applications symlink. (The bundler's .VolumeIcon.icns
# is cosmetic and is not reproduced.)
STAGING="$(mktemp -d)"
trap 'rm -rf "$STAGING"' EXIT
cp -R "$APP" "$STAGING/CorpusMind.app"
ln -s /Applications "$STAGING/Applications"
hdiutil create -volname "$VOLNAME" -srcfolder "$STAGING" -ov -format UDZO "$DMG_OUT"
ls -lh "$DMG_OUT"
echo "OK: signed DMG at $DMG_OUT"
