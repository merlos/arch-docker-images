#!/bin/bash
set -euo pipefail
[[ $# == 1 || $# == 2 ]] || { echo 'Usage: scripts/build.sh NEW_OUTPUT_DIRECTORY [ARCHITECTURE]' >&2; exit 2; }
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
architecture=${2:-aarch64}
read -r host platform carch < <(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from architectures import target; t=target(sys.argv[2]); print(t["host"],t["platform"],t["carch"])' "$root/scripts" "$architecture")
[[ $(uname -m) == "$host" ]] || { echo "Native $host Linux host required; no emulation is installed." >&2; exit 1; }
mkdir -- "$1"
output=$(realpath -- "$1")
context="$output/context"
python3 "$root/scripts/fetch.py" --architecture "$architecture" --output "$context"
cp "$root/Dockerfile" "$root/.dockerignore" "$context/"
cp "$root/scripts/entrypoint.sh" "$root/scripts/setup.sh" "$context/"
printf 'EXPECTED_HOST=%s\nEXPECTED_CARCH=%s\n' "$host" "$carch" > "$context/target.env"
build_id="${GITHUB_SHA:-local}-${GITHUB_RUN_ID:-$$}-${GITHUB_RUN_ATTEMPT:-1}"
for variant in base base-devel; do
  image="archlinuxarm-local:$variant-$build_id"
  docker build --platform "$platform" --target "$variant" --tag "$image" "$context"
  "$root/scripts/smoke.sh" "$image" "$variant" "$architecture"
  docker image inspect "$image" --format '{{.Id}}' > "$output/$variant.id"
  docker save "$image" | gzip -1 > "$output/$variant.tar.gz"
done
cp "$context/provenance.json" "$output/provenance.json"
python3 "$root/scripts/artifacts.py" create "$output"
echo 'Both native images passed smoke tests and were exported; nothing was published.'
