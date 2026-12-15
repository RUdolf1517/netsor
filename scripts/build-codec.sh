#!/bin/sh
set -eu
sh scripts/codec-source.sh "${1:-}"
dir=$(mktemp -d target/codec-build.XXXXXXXX)
trap 'rm -rf -- "$dir"' EXIT
tar -xf target/codec-src.tar -C "$dir"
GIT_CEILING_DIRECTORIES="$PWD/target" cargo build --manifest-path "$dir/Cargo.toml" --target-dir "$PWD/target/shachofen" --release --locked -p shachofen-cli --features v2-draft
target/shachofen/release/shachofen --version | grep 'experimental v2'
