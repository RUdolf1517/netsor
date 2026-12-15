#!/bin/sh
set -eu
rev=f666d2b46e13423077bd0984588ebbc6ca177dff
digest=ef7bc605792dcaab6fafbef513392c428f943c0c67bdc7ccf0d57533d22f6123
mkdir -p target
if [ -n "${1:-}" ]; then
    test "$(git -C "$1" rev-parse HEAD)" = "$rev"
    test -z "$(git -C "$1" status --porcelain --untracked-files=no)"
    git -C "$1" archive "$rev" Cargo.toml Cargo.lock crates > target/codec-src.tar
else
    archive=target/shachofen-$rev.tar.gz
    verify() { printf '%s  %s\n' "$digest" "$archive" | sha256sum -c -; }
    if ! verify >/dev/null 2>&1; then
        curl -q --proto '=https' -fsSL --retry 3 --connect-timeout 15 --max-time 240 \
            "https://codeload.github.com/RUdolf1517/shachofen/tar.gz/$rev" -o "$archive"
        verify
    fi
    tmp=$(mktemp -d target/codec.XXXXXXXX)
    trap 'rm -rf -- "$tmp"' EXIT
    tar -xzf "$archive" -C "$tmp" --strip-components=1 --no-same-owner \
        "shachofen-$rev/Cargo.toml" "shachofen-$rev/Cargo.lock" "shachofen-$rev/crates"
    tar -cf target/codec-src.tar -C "$tmp" Cargo.toml Cargo.lock crates
fi
