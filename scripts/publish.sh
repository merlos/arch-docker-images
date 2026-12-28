#!/bin/bash
# Credential-bearing publication only: never run the downloaded images here.
set -euo pipefail
[[ ${GITHUB_REPOSITORY:-} == merlos/arch-docker-images && ${GITHUB_REF:-} == refs/heads/main ]] || exit 1
[[ $# == 1 ]] || exit 2
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
output=$(realpath -- "$1")
python3 "$root/scripts/artifacts.py" verify "$output"
image=ghcr.io/merlos/archlinuxarm
release="${GITHUB_SHA:?}-${GITHUB_RUN_ID:?}-${GITHUB_RUN_ATTEMPT:?}"
[[ $release =~ ^[a-f0-9]{40}-[0-9]+-[0-9]+$ ]] || exit 1

for variant in base base-devel; do
  reference="$image:$variant-$release"
  error_file="$output/registry-check.stderr"
  if docker manifest inspect "$reference" >/dev/null 2>"$error_file"; then
    echo 'Refusing to overwrite an existing immutable image tag.' >&2
    exit 1
  elif ! grep -Eiq 'manifest unknown|name unknown|no such manifest' "$error_file"; then
    echo 'Registry preflight failed; refusing to interpret a network/authentication error as an absent tag.' >&2
    exit 1
  fi
done

for variant in base base-devel; do
  expected=$(cat "$output/$variant.id")
  docker load --input "$output/$variant.tar.gz" >/dev/null
  [[ $(docker image inspect "$expected" --format '{{.Architecture}}/{{.Os}}') == arm64/linux ]]
  reference="$image:$variant-$release"
  docker tag "$expected" "$reference"
  docker push "$reference"
  digest=$(docker image inspect "$reference" --format '{{json .RepoDigests}}' | \
    python3 -c 'import json,re,sys; prefix=sys.argv[1]+"@"; values=[v for v in json.load(sys.stdin) if v.startswith(prefix) and re.fullmatch(r"sha256:[a-f0-9]{64}",v[len(prefix):])]; assert len(values)==1; print(values[0])' "$image")
  printf '%s\n' "$digest" > "$output/$variant.reference"
  cosign sign --yes "$digest"
  python3 "$root/scripts/provenance.py" "$output/provenance.json" "$variant" > "$output/$variant.provenance.json"
  cosign attest --yes --type https://slsa.dev/provenance/v1 \
    --predicate "$output/$variant.provenance.json" "$digest"
done

# Mutable convenience tags move only once both immutable images are signed.
for variant in base base-devel; do
  docker tag "$(cat "$output/$variant.id")" "$image:$variant"
  docker push "$image:$variant"
  printf -- '- `%s` → `%s`\n' "$image:$variant" "$(cat "$output/$variant.reference")" >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
done

anonymous=$(mktemp -d)
trap 'rmdir "$anonymous" 2>/dev/null || true' EXIT
for variant in base base-devel; do
  if ! docker --config "$anonymous" manifest inspect "$(cat "$output/$variant.reference")" >/dev/null 2>&1; then
    echo 'Images were pushed and signed, but anonymous access failed. Set the archlinuxarm GHCR package visibility to Public, then verify anonymous pulls. Do not overwrite immutable tags.' >&2
    exit 1
  fi
done
echo 'Both signed linux/arm64 images are anonymously accessible.'
