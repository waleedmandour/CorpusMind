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
#   1. Ad-hoc sign every Mach-O file in the bundle, including the nested
#      PyInstaller onedir engine, the Caddy sidecar and every collected
#      .so/.dylib (they live under Contents/Resources/, where --deep
#      alone cannot be trusted to reach).
#   2. Ad-hoc sign the .app bundle itself with --deep: creates
#      Contents/_CodeSignature/CodeResources, sealing Info.plist and all
#      resources, and re-signs nested code deepest-first.
#   3. VERIFY --deep --strict: hard-fails the build if ANY part of the
#      tree is unsigned or the seals are inconsistent. This is the gate —
#      a future bundler change that drops the seal fails the release.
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

echo "== 1/4 signing nested Mach-O files =="
# file(1) says 'Mach-O ... executable / dynamically linked shared library /
# universal binary'; match all of them. Signing ~hundreds of .so files is
# a few minutes on the runners — acceptable for a release gate.
SIGNED_NESTED=0
while IFS= read -r -d '' f; do
  codesign --force --sign - "$f"
  SIGNED_NESTED=$((SIGNED_NESTED + 1))
done < <(find "$APP" -type f -print0 | while IFS= read -r -d '' f; do
  if file "$f" 2>/dev/null | grep -q 'Mach-O'; then printf '%s\0' "$f"; fi
done)
echo "   signed ${SIGNED_NESTED} nested Mach-O files"

echo "== 2/4 signing the .app bundle (ad-hoc, --deep) =="
codesign --force --deep --sign - "$APP"

echo "== 3/4 verifying (--deep --strict; any error fails the build) =="
codesign --verify --deep --strict "$APP"
# The seal must exist — the actual v2.0.8-1 defect.
if [ ! -f "$APP/Contents/_CodeSignature/CodeResources" ]; then
  echo "ERROR: Contents/_CodeSignature/CodeResources missing after signing" >&2
  exit 1
fi
echo "   OK: bundle seal present (_CodeSignature/CodeResources)"

echo "== 4/4 re-creating the DMG from the signed app =="
DMG_DIR="$(dirname "$APP")/../bundle/dmg"
mkdir -p "$DMG_DIR"
DMG_OUT="$DMG_DIR/CorpusMind_${VERSION}_${ARCH_LABEL}.dmg"
# Stage the standard drag-to-install layout the bundler produces:
# CorpusMind.app + an Applications symlink. (The bundler's .VolumeIcon.icns
# is cosmetic and is not reproduced.)
STAGING="$(mktemp -d)"
trap 'rm -rf "$STAGING"' EXIT
cp -R "$APP" "$STAGING/CorpusMind.app"
ln -s /Applications "$STAGING/Applications"
rm -f "$DMG_OUT"
hdiutil create -volname "$VOLNAME" -srcfolder "$STAGING" -ov -format UDZO "$DMG_OUT"
ls -lh "$DMG_OUT"
echo "OK: signed DMG at $DMG_OUT"
