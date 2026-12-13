#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION=2.11.0
SHA256=34940e60a4f8a0b1c3bcbb8a6ecc15a0708b55d0b667e9a3bfc732df354bb89e
CACHE="$ROOT_DIR/build/sparkle/$VERSION"
mkdir -p "$CACHE"
if [[ ! -f "$CACHE/Sparkle.tar.xz" ]]; then
  curl --fail --location --retry 3 --proto '=https' --proto-redir '=https' "https://github.com/sparkle-project/Sparkle/releases/download/$VERSION/Sparkle-$VERSION.tar.xz" -o "$CACHE/Sparkle.tar.xz"
fi
printf '%s  %s\n' "$SHA256" "$CACHE/Sparkle.tar.xz" | shasum -a 256 --check >&2
if [[ ! -d "$CACHE/Sparkle.framework" ]]; then tar -xJf "$CACHE/Sparkle.tar.xz" -C "$CACHE"; fi
printf '%s\n' "$CACHE/Sparkle.framework"
