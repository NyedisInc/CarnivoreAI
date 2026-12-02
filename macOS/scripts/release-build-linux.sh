#!/usr/bin/env bash
set -euo pipefail

die() { printf 'release-build-linux: %s\n' "$*" >&2; exit 1; }

mode=""
signdir=""
case "${1:-}" in
  --unsigned-proof) mode=proof; shift ;;
  --prepare) mode=prepare; shift ;;
  --sign) mode=sign; shift; signdir="${1:-}"; [[ -n "$signdir" ]] || die "usage: --sign <dir holding the prepared release>"; shift ;;
  *) die "usage: $0 --prepare | --sign <dir> | --unsigned-proof" ;;
esac
mac_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
key="${CARNIVORE_RELEASE_KEY:-$HOME/.minisign/carnivore-release.key}"
pub="${CARNIVORE_RELEASE_PUB:-$HOME/.minisign/carnivore-release.pub}"
out="dist-linux"

for arg in "$@"; do
  k="$(printf '%s' "${arg%%=*}" | tr 'A-Z' 'a-z' | tr -d '_')"
  while [[ "$k" == -* ]]; do k="${k#-}"; done
  case "$k" in c | config | *electronfuses*) die "refusing the build argument '${arg%%=*}': the config and the Electron fuses are not overridable" ;; esac
done

if [[ "$mode" == prepare || "$mode" == sign ]]; then
  [[ -f "$pub" ]] || die "the release public key is not at $pub (set CARNIVORE_RELEASE_PUB). Nothing was built."
  publine="$(sed -n 2p "$pub")"
  [[ -n "$publine" ]] || die "the public key file $pub has no key on line 2. Nothing was built."
  (cd "$mac_dir" && PUBLINE="$publine" node -e 'process.exit(require("./release-keys").RELEASE_PUBLIC_KEYS.includes(process.env.PUBLINE) ? 0 : 1)') ||
    die "the public key in $pub is not pinned in macOS/release-keys.js: the app could not verify this release. Nothing was built."
fi
if [[ "$mode" == prepare ]]; then
  [[ "${CARNIVORE_SKIP_PAYLOAD:-}" != "1" ]] || die "refusing CARNIVORE_SKIP_PAYLOAD=1: a release .deb carries the engine payload. Nothing was built."
fi

if [[ "$mode" == sign ]]; then
  command -v minisign > /dev/null || die "minisign is not installed (brew install minisign). Nothing was signed."
  [[ -f "$key" ]] || die "the release signing key is not at $key (set CARNIVORE_RELEASE_KEY). Nothing was signed."
  [[ -d "$signdir" ]] || die "no such directory: $signdir. Nothing was signed."
  signdir="$(cd "$signdir" && pwd -P)"
  manifest="$signdir/latest-linux.json"
  [[ -f "$manifest" ]] || die "no latest-linux.json in $signdir (run --prepare on the build host first). Nothing was signed."
  recheck_js='
const fs = require("node:fs"), crypto = require("node:crypto"), path = require("node:path");
const dir = process.env.DIR;
const m = JSON.parse(fs.readFileSync(path.join(dir, "latest-linux.json"), "utf8"));
const fail = (why) => { process.stderr.write(why + "\n"); process.exit(1); };
if (typeof m.version !== "string" || m.file !== "carnivore_" + m.version + "_amd64.deb") fail("the manifest file " + JSON.stringify(m.file) + " is not carnivore_<version>_amd64.deb for version " + JSON.stringify(m.version));
const f = path.join(dir, m.file);
if (!fs.existsSync(f)) fail("the manifest names " + m.file + ", which is not in " + dir);
const body = fs.readFileSync(f);
if (m.size !== body.length) fail("the manifest size " + m.size + " does not match the .deb (" + body.length + " bytes)");
const sum = crypto.createHash("sha512").update(body).digest("hex");
if (m.sha512 !== sum) fail("the manifest sha512 does not match the .deb");
const side = path.join(dir, m.file + ".sha512");
if (!fs.existsSync(side) || fs.readFileSync(side, "utf8").trim().split(/\s+/)[0] !== sum) fail(m.file + ".sha512 is missing or does not match the .deb");
process.stdout.write(f);'
  deb="$(DIR="$signdir" node -e "$recheck_js")" || die "the prepared release failed its re-check (see the line above). Nothing was signed."
  minisign -S -s "$key" -m "$deb" -x "$deb.minisig"
  minisign -S -l -s "$key" -m "$manifest" -x "$manifest.minisig"
  minisign -V -p "$pub" -m "$deb" -x "$deb.minisig" > /dev/null || die "the .deb signature does not verify against $pub"
  minisign -V -p "$pub" -m "$manifest" -x "$manifest.minisig" > /dev/null || die "the manifest signature does not verify against $pub"
  printf 'signed release in %s: %s\n' "$signdir" "$(basename "$deb")"
  exit 0
fi

cd "$mac_dir"
node scripts/release-preflight.js || die "the release preflight refused this build (see the line above)"
if [[ "$mode" == prepare ]]; then node scripts/electron-policy.js check || die "the Electron policy refused this build (see the line above)"; fi
node scripts/electron-fuses-check.js check || die "the Electron fuse floor refused this build (see the line above)"
node_modules/.bin/electron-builder --linux deb --x64 "-c.directories.output=$out" "$@"
node scripts/electron-fuses-check.js built-linux -- "-c.directories.output=$out" || die "the built Electron's fuses were refused (see the line above)"

version="$(node -p "require('./package.json').version")"
deb="$out/carnivore_${version}_amd64.deb"
[[ -f "$deb" ]] || die "the build wrote no $deb"
if [[ "$mode" == prepare ]]; then
  listing="$(dpkg-deb -c "$deb")" || die "cannot list the contents of $deb"
  for need in 'payload-x86_64/python/' 'payload-x86_64/bin/tmux'; do
    grep -q -- "$need" <<< "$listing" || die "the built .deb has no $need: refusing to release a hollow package"
  done
  ! grep -qE '^[-d].{7}w' <<< "$listing" || die "the built .deb contains a world-writable file: refusing to release it"
fi
if [[ "$mode" == proof ]]; then
  printf 'unsigned proof build: %s\nsha256 %s\n' "$deb" "$(sha256sum "$deb" | cut -d' ' -f1)"
  exit 0
fi

(cd "$out" && sha512sum "$(basename "$deb")" > "$(basename "$deb").sha512")
DEB="$deb" VERSION="$version" node -e '
const fs = require("node:fs"), crypto = require("node:crypto");
const body = fs.readFileSync(process.env.DEB);
const v = process.env.VERSION;
fs.writeFileSync(process.env.DEB.replace(/carnivore_.*$/, "latest-linux.json"), JSON.stringify({
  version: v, file: require("node:path").basename(process.env.DEB), size: body.length,
  sha512: crypto.createHash("sha512").update(body).digest("hex"), releasedAt: new Date().toISOString(),
  releaseUrl: `https://github.com/NyedisInc/CarnivoreAI/releases/tag/v${v}`,
}) + "\n");'
printf 'prepared release in %s: %s (sign it on the Mac with --sign)\n' "$mac_dir/$out" "$(basename "$deb")"
