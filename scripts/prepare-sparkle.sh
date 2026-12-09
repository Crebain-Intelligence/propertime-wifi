#!/bin/zsh
set -euo pipefail

root="${0:A:h:h}"
version=2.10.1
archive="$root/build/Sparkle-$version.tar.xz"
sha256=1a856d2a9edb8e628de88121d7be04cf0e2167f8641650b78fca00b14244cf27
mkdir -p "$root/build"
if [[ ! -f "$archive" ]]; then
  tmp="$(mktemp "$archive.XXXXXX")"
  trap 'rm -f "$tmp"' EXIT
  curl --fail --location --retry 3 --output "$tmp" \
    "https://github.com/sparkle-project/Sparkle/releases/download/$version/Sparkle-$version.tar.xz"
  print -r -- "$sha256  $tmp" | shasum -a 256 --check --status
  mv "$tmp" "$archive"
fi
print -r -- "$sha256  $archive" | shasum -a 256 --check --status
mkdir -p "$1"
tar -xf "$archive" -C "$1"
