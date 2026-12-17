#!/bin/sh
set -eu
sh scripts/codec-source.sh "${1:-}"
dir=$(mktemp -d target/codec-build.XXXXXXXX)
trap 'rm -rf -- "$dir"' EXIT
tar -xf target/codec-src.tar -C "$dir"
mkdir -p "$dir/crates/shachofen-cli/examples"
cp codec/netsor-v2.rs "$dir/crates/shachofen-cli/examples/"
GIT_CEILING_DIRECTORIES="$PWD/target" cargo build --manifest-path "$dir/Cargo.toml" --target-dir "$PWD/target/shachofen" --release --locked -p shachofen-cli --features v2-draft --bin shachofen --example netsor-v2
cp target/shachofen/release/examples/netsor-v2 target/shachofen/release/netsor-v2
target/shachofen/release/shachofen --version | grep 'experimental v2'
