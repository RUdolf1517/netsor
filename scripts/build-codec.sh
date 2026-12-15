#!/bin/sh
set -eu
dir=${1:-target/upstream}
sh scripts/codec-source.sh "$dir"
cargo build --manifest-path "$dir/Cargo.toml" --target-dir "$PWD/target/shachofen" --release --locked -p shachofen-cli --features v2-draft
target/shachofen/release/shachofen --version | grep 'experimental v2'
