#!/bin/sh
# Offline only. Use a trusted local release: SHA256SUMS detects corruption,
# not a replacement of both the archive and its manifest.
set -eu
die() { echo "install: $*" >&2; exit 1; }
usage() { echo 'usage: install.sh --prefix DIR [--from RELEASE_DIRECTORY]'; }
prefix=${PREFIX:-}
from=${FIRE_DIST:-}
while [ "$#" -gt 0 ]; do
    case $1 in
        --prefix) [ "$#" -ge 2 ] || die 'missing prefix'; prefix=$2; shift 2 ;;
        --from|--dist) [ "$#" -ge 2 ] || die 'missing release directory'; from=$2; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done
[ -n "$prefix" ] || { usage >&2; exit 2; }
case $prefix in /*) ;; *) prefix=$PWD/$prefix ;; esac
if [ -z "$from" ]; then
    from=$(CDPATH='' cd "$(dirname "$0")" && pwd)
    [ -f "$from/SHA256SUMS" ] || from=$from/../dist/native
fi
case $(uname -s) in
    Darwin)
        os=macos
        linker='Xcode Command Line Tools'
        [ "$(uname -m)" = arm64 ] || die 'Fire on macOS requires Apple Silicon (arm64) on macOS 26 or later (no Rosetta 2)'
        mac_major=$(sw_vers -productVersion)
        [ "${mac_major%%.*}" -ge 26 ] || die 'Fire on macOS requires macOS 26 or later' ;;
    Linux) os=linux; linker='cc and binutils (nm); the compiler needs glibc and libstdc++' ;;
    *) die 'unsupported OS (on Windows use install.ps1)' ;;
esac
case $(uname -m) in
    arm64|aarch64) arch=arm64 ;;
    x86_64|amd64) arch=x64 ;;
    *) die 'expected an arm64 or x64 host' ;;
esac
version=$(cat "$from/VERSION")
case $version in ''|*[!0-9.]*) die 'invalid VERSION' ;; esac
name=fire-$version-$os-$arch
archive=$name.tar.gz
expected=$(awk -v file="$archive" 'NF == 2 && $2 == file {print $1}' "$from/SHA256SUMS")
[ "${#expected}" -eq 64 ] || die "expected one SHA256 entry for $archive"
for dir in "$prefix/lib" "$prefix/bin"; do
    [ ! -L "$dir" ] || die "refusing linked directory: $dir"
done
for file in "$prefix/lib/fire" "$prefix/bin/fire" "$prefix/bin/firec"; do
    [ ! -e "$file" ] && [ ! -L "$file" ] || die "refusing to replace $file"
done
stage=$(mktemp -d "${TMPDIR:-/tmp}/fire-install.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
trap 'exit 1' HUP INT TERM
# Verify the same private copy that will be unpacked.
cp "$from/$archive" "$stage/archive.tar.gz"
if command -v sha256sum >/dev/null; then actual=$(sha256sum < "$stage/archive.tar.gz")
else actual=$(shasum -a 256 < "$stage/archive.tar.gz"); fi
[ "${actual%% *}" = "$expected" ] || die "SHA256 mismatch: $archive"
tar -xzf "$stage/archive.tar.gz" -C "$stage"
kit=$stage/$name
[ -x "$kit/fire" ] && [ -x "$kit/.fire-build/firec" ] && [ "$(cat "$kit/VERSION")" = "$version" ] || die 'invalid Fire kit'
# The shell driver resolves links. Relative links keep the prefix movable
# and avoid a second shell at startup.
mkdir -p "$prefix/lib" "$prefix/bin"
mv "$kit" "$prefix/lib/fire"
ln -s ../lib/fire/fire "$prefix/bin/fire"
ln -s ../lib/fire/firec "$prefix/bin/firec"
printf 'Installed Fire %s (%s-%s). Add %s/bin to PATH.\n' "$version" "$os" "$arch" "$prefix"
printf 'For build/run: %s. Cross-linking requires Zig.\n' "$linker"
