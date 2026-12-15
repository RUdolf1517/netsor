#!/bin/sh
set -eu
rev=f666d2b46e13423077bd0984588ebbc6ca177dff
dir=${1:-target/upstream}
if ! test -d "$dir"; then
  git init -q "$dir"
  git -C "$dir" fetch --depth 1 https://github.com/RUdolf1517/shachofen.git "$rev"
  git -C "$dir" checkout --detach "$rev"
fi
test "$(git -C "$dir" rev-parse HEAD)" = "$rev"
test -z "$(git -C "$dir" status --porcelain --untracked-files=no)"
mkdir -p target
git -C "$dir" archive "$rev" Cargo.toml Cargo.lock crates > target/codec-src.tar
