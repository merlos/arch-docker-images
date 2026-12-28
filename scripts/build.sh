#!/bin/bash
set -euo pipefail
[[ $(uname -m) == aarch64 ]] || { echo 'Native aarch64 Linux host required; no emulation is installed.' >&2; exit 1; }
[[ $# == 1 ]] || { echo 'Usage: scripts/build.sh NEW_OUTPUT_DIRECTORY' >&2; exit 2; }
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
mkdir -- "$1"
output=$(realpath -- "$1")
context="$output/context"
python3 "$root/scripts/fetch.py" --output "$context"
cp "$root/Dockerfile" "$root/.dockerignore" "$context/"
cp "$root/scripts/entrypoint.sh" "$root/scripts/setup.sh" "$context/"
build_id="${GITHUB_SHA:-local}-${GITHUB_RUN_ID:-$$}-${GITHUB_RUN_ATTEMPT:-1}"
for variant in base base-devel; do
  image="archlinuxarm-local:$variant-$build_id"
  docker build --platform linux/arm64 --target "$variant" --tag "$image" "$context"
  "$root/scripts/smoke.sh" "$image" "$variant"
  docker image inspect "$image" --format '{{.Id}}' > "$output/$variant.id"
  docker save "$image" | gzip -1 > "$output/$variant.tar.gz"
done
cp "$context/provenance.json" "$output/provenance.json"
python3 "$root/scripts/artifacts.py" create "$output"
echo 'Both native images passed smoke tests and were exported; nothing was published.'
