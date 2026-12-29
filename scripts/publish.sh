#!/bin/bash
# Credential-bearing publication only: never run downloaded images here.
set -euo pipefail
[[ ${GITHUB_REPOSITORY:-} == merlos/arch-docker-images && ${GITHUB_REF:-} == refs/heads/main ]] || exit 1
[[ ${GITHUB_EVENT_NAME:-} != pull_request ]] || exit 1
[[ $# == 1 ]] || exit 2
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
exec python3 "$root/scripts/publish.py" publish "$1"
