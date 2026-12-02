#!/usr/bin/env bash
set -euo pipefail

dir="${1:-$HOME/.minisign}"
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
mkdir -p "$dir"
chmod 700 "$dir"
real="$(cd "$dir" && pwd -P)"
case "$real/" in "$repo"/*) echo "gen-release-keys: refusing $real: it is inside the repository" >&2; exit 1 ;; esac
command -v minisign > /dev/null || { echo "gen-release-keys: minisign is not installed (apt install minisign, brew install minisign)" >&2; exit 1; }
for name in carnivore-release carnivore-release-spare; do
  for ext in key pub; do
    [[ ! -e "$real/$name.$ext" ]] || { echo "gen-release-keys: $real/$name.$ext already exists; refusing to overwrite a key" >&2; exit 1; }
  done
done
for name in carnivore-release carnivore-release-spare; do
  echo "== $name: choose a passphrase when minisign asks =="
  minisign -G -s "$real/$name.key" -p "$real/$name.pub"
done
echo
echo "Paste these two lines into macOS/release-keys.js (active first, spare second):"
printf 'active: %s\nspare:  %s\n' "$(sed -n 2p "$real/carnivore-release.pub")" "$(sed -n 2p "$real/carnivore-release-spare.pub")"
