#!/usr/bin/env bash
# SPDX-FileCopyrightText: Thomas Lothian
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"
export MACOSX_DEPLOYMENT_TARGET=13.0

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ARCH="${1:-$(uname -m)}"
VERSION="$(sed -n 's/^version = "\([^"]*\)"/\1/p' "${ROOT_DIR}/Cargo.toml" | head -n 1)"
VERSION="${ATIV_VERSION:-$VERSION}"
MODE="${2:---notarize}"
case "$MODE" in
  --notarize|--notarization-candidate)
    : "${APPLE_SIGN_IDENTITY:?Set APPLE_SIGN_IDENTITY to a Developer ID Application identity (or use --development explicitly)}"
    if [[ "$MODE" == --notarize ]]; then
      : "${APPLE_NOTARY_PROFILE:?Set APPLE_NOTARY_PROFILE to an existing notarytool Keychain profile}"
    fi
    SIGN_IDENTITY="$APPLE_SIGN_IDENTITY"
    [[ "$SIGN_IDENTITY" != "-" ]] || { echo "Developer ID signing is required for distributable packages." >&2; exit 2; }
    if ! security find-identity -v -p codesigning | grep 'Developer ID Application:' | grep -F -- "$SIGN_IDENTITY" >/dev/null; then
      echo "A valid Developer ID Application identity is required." >&2; exit 2
    fi
    if [[ "$MODE" == --notarize ]]; then
      xcrun notarytool history --keychain-profile "$APPLE_NOTARY_PROFILE" --output-format json >/dev/null
    else
      [[ "${ATIV_CHANNEL:-stable}" == stable ]] || { echo "The notarization candidate requires the stable channel." >&2; exit 2; }
    fi
    ;;
  --development) SIGN_IDENTITY=- ;;
  *) echo "usage: $0 [arm64|x86_64] [--notarize|--notarization-candidate|--development]" >&2; exit 2 ;;
esac
[[ "$#" -le 2 ]] || { echo "Too many arguments." >&2; exit 2; }
case "${ARCH}" in
  arm64|aarch64) ARCH="arm64"; RUST_TARGET="aarch64-apple-darwin" ;;
  x86_64) RUST_TARGET="x86_64-apple-darwin" ;;
  *) echo "unsupported macOS architecture: ${ARCH}" >&2; exit 2 ;;
esac
[[ "$(uname -m)" == "${ARCH}" ]] || { echo "Run this packaging script on a native ${ARCH} macOS runner." >&2; exit 2; }
RUNTIME="$(python3 "$ROOT_DIR/script/ffmpeg_runtime.py" provision "macos-$ARCH")"

APP="${ROOT_DIR}/build/package-macos-${ARCH}/ATIV.app"
CONTENTS="${APP}/Contents"
MACOS="${CONTENTS}/MacOS"
RESOURCES="${CONTENTS}/Resources"
SWIFT_BUILD="${ROOT_DIR}/build/swift-release-${ARCH}"
PACKAGES="${ROOT_DIR}/packages"

rustup target add "${RUST_TARGET}"
cargo --config "${ROOT_DIR}/.cargo/config.toml" build --manifest-path "${ROOT_DIR}/Cargo.toml" --release --locked --target "${RUST_TARGET}" -p ativ-engine
swift build --package-path "${ROOT_DIR}/platform/macos" --scratch-path "${SWIFT_BUILD}" -c release --arch "${ARCH}"
SWIFT_BIN="$(swift build --package-path "${ROOT_DIR}/platform/macos" --scratch-path "${SWIFT_BUILD}" -c release --arch "${ARCH}" --show-bin-path)/ATIV"

rm -rf "${APP}"
mkdir -p "${MACOS}" "${RESOURCES}" "${PACKAGES}"
cp "${SWIFT_BIN}" "${MACOS}/ATIV"
cp "${ROOT_DIR}/target/${RUST_TARGET}/release/ativ-engine" "${MACOS}/ativ-engine"
python3 "$ROOT_DIR/script/ffmpeg_runtime.py" stage "macos-$ARCH" --runtime "$RUNTIME" --binary "$MACOS"
cp "${ROOT_DIR}/platform/macos/Info.plist" "${CONTENTS}/Info.plist"
cp "${ROOT_DIR}/platform/macos/Resources/ATIV.icns" "${RESOURCES}/ATIV.icns"
cp "${ROOT_DIR}/LICENSE" "${RESOURCES}/LICENSE"
cp "${ROOT_DIR}/THIRD_PARTY_NOTICES.md" "${RESOURCES}/THIRD_PARTY_NOTICES.md"
if [[ "$ARCH" == arm64 ]]; then
  python3 "$ROOT_DIR/script/transcription_runtime.py" stage "$APP" --identity "$SIGN_IDENTITY"
fi
chmod +x "${MACOS}/ATIV" "${MACOS}/ativ-engine" "${MACOS}/ffmpeg" "${MACOS}/ffprobe"


LABEL="$ARCH"; [[ "$ARCH" != x86_64 ]] || LABEL=intel
python3 "$ROOT_DIR/script/configure_distribution.py" "$MACOS" "macos-$LABEL"
FRAMEWORK="$("$ROOT_DIR/script/prepare_sparkle.sh")"
mkdir -p "$CONTENTS/Frameworks"
ditto "$FRAMEWORK" "$CONTENTS/Frameworks/Sparkle.framework"
cp "$(dirname "$FRAMEWORK")/LICENSE" "$RESOURCES/SPARKLE_LICENSE.txt"
python3 "$ROOT_DIR/script/collect_licenses.py" "$RESOURCES/licenses" --target "$RUST_TARGET"
SIGN_ARGS=(--force --options runtime --sign "${SIGN_IDENTITY}")
if [[ "${SIGN_IDENTITY}" != "-" ]]; then SIGN_ARGS+=(--timestamp); fi
codesign "${SIGN_ARGS[@]}" "${MACOS}/ativ-engine"
codesign "${SIGN_ARGS[@]}" "${MACOS}/ffmpeg"
codesign "${SIGN_ARGS[@]}" "${MACOS}/ffprobe"
# Move source and license resources out of the executable directory before signing the UI.
python3 "$ROOT_DIR/script/ffmpeg_runtime.py" finish "macos-$ARCH" --binary "$MACOS" --metadata "$RESOURCES/FFmpeg"
codesign "${SIGN_ARGS[@]}" "${MACOS}/ATIV"
# Sign nested Sparkle code inside-out before the enclosing bundle.
while IFS= read -r -d '' nested; do
  if [[ "$nested" == */Downloader.xpc ]]; then
    codesign "${SIGN_ARGS[@]}" --preserve-metadata=entitlements "$nested"
  else
    codesign "${SIGN_ARGS[@]}" "$nested"
  fi
done < <(find "$CONTENTS/Frameworks" -depth \( -name '*.xpc' -o -name '*.app' -o -name '*.framework' -o -name Autoupdate \) -print0)
codesign "${SIGN_ARGS[@]}" "${APP}"
codesign --verify --deep --strict "${APP}"
python3 "$ROOT_DIR/script/validate_package.py" "$APP" "macos-$LABEL"

case "$MODE" in
  --notarization-candidate) SUFFIX=-notarization-candidate ;;
  --development) SUFFIX=-development-unnotarized ;;
  --notarize) SUFFIX= ;;
esac
ZIP="${PACKAGES}/ATIV-${VERSION}-macos-${LABEL}${SUFFIX}.zip"
WORK="$(mktemp -d "${PACKAGES}/.macos-package.XXXXXXXX")"
trap 'rm -rf "$WORK"' EXIT
FINAL_ZIP="$WORK/final.zip"
# Submit a ZIP of the signed app, then staple the accepted app and package it.
if [[ "$MODE" == --notarize ]]; then
  [[ "${SIGN_IDENTITY}" != "-" ]] || { echo "Notarization requires a Developer ID signing identity." >&2; exit 2; }
  ditto -c -k --sequesterRsrc --keepParent "$APP" "$WORK/submission.zip"
  NOTARY_RESULT="${ROOT_DIR}/build/notary-${ARCH}-${VERSION}.json"
  xcrun notarytool submit "$WORK/submission.zip" --keychain-profile "$APPLE_NOTARY_PROFILE" --wait --output-format json > "$NOTARY_RESULT"
  python3 -c 'import json,sys; report=json.load(open(sys.argv[1])); sys.exit(0 if report.get("status")=="Accepted" else "Notarization was not accepted")' "$NOTARY_RESULT"
  xcrun stapler staple "$APP"
  xcrun stapler validate "$APP"
  spctl --assess --type execute --verbose=2 "$APP"
fi
ditto -c -k --sequesterRsrc --keepParent "$APP" "$FINAL_ZIP"
VERIFY="$WORK/verify"
ditto -x -k "$FINAL_ZIP" "$VERIFY"
codesign --verify --deep --strict "$VERIFY/ATIV.app"
python3 "$ROOT_DIR/script/validate_package.py" "$VERIFY/ATIV.app" "macos-$LABEL"
if [[ "$MODE" == --notarize ]]; then
  xcrun stapler validate "$VERIFY/ATIV.app"
  spctl --assess --type execute --verbose=2 "$VERIFY/ATIV.app"
fi
mv -f "$FINAL_ZIP" "$ZIP"
shasum -a 256 "$ZIP"
printf '%s\n' "$ZIP"
