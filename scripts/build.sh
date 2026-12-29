#!/bin/bash
set -euo pipefail
[[ $# == 1 || $# == 2 ]] || { echo 'Usage: scripts/build.sh NEW_OUTPUT_DIRECTORY [ARCHITECTURE]' >&2; exit 2; }
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
architecture=${2:-aarch64}
execution=${BUILD_EXECUTION:-native}
case "$execution" in
  native|emulated) ;;
  *) echo 'BUILD_EXECUTION must be native or emulated.' >&2; exit 2 ;;
esac
read -r host platform carch < <(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from architectures import target; t=target(sys.argv[2]); print(t["host"],t["platform"],t["carch"])' "$root/scripts" "$architecture")
if [[ $execution == native ]]; then
  [[ $(uname -m) == "$host" || ( $architecture == armv7h && $(uname -m) == aarch64 ) ]] || {
    echo "Native $host Linux host (or ARM64 with native ARM32 compatibility) required; no local emulation is installed." >&2
    exit 1
  }
else
  [[ $architecture =~ ^(armv7h|riscv64|powerpc64le)$ && $(uname -m) == x86_64 ]] || {
    echo 'Emulated mode requires a reviewed target and an already-configured x86_64 CI runner.' >&2
    exit 1
  }
fi
if [[ $execution == emulated && $architecture == armv7h && ${BUILD_EMULATION:-} != system ]]; then
  echo 'ARMv7 requires full-system emulation via scripts/system.sh; user-mode cannot enforce pacman seccomp.' >&2
  exit 1
fi
export BUILD_EXECUTION="$execution"
mkdir -- "$1"
output=$(realpath -- "$1")
context="$output/context"
python3 "$root/scripts/fetch.py" --architecture "$architecture" --execution "$execution" --output "$context"
if [[ ${BUILD_EMULATION:-} == system ]]; then
  [[ $execution == emulated && $architecture == armv7h ]]
  python3 - "$root/scripts" "$context/provenance.json" "${BUILD_EMULATION_RECORD:?}" <<'PY'
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from artifacts import check_emulation
record = json.loads(Path(sys.argv[3]).read_text())
check_emulation(record)
path = Path(sys.argv[2])
value = json.loads(path.read_text())
value["emulation"] = record
path.write_text(json.dumps(value, indent=2) + "\n")
PY
fi
cp "$root/Dockerfile" "$root/.dockerignore" "$context/"
cp "$root/scripts/entrypoint.sh" "$root/scripts/setup.sh" "$context/"
mkdir -p "$context/bootstrap-packages"
python3 - "$root/scripts" "$architecture" > "$context/target.env" <<'PY'
import shlex
import sys
sys.path.insert(0, sys.argv[1])
from architectures import signing_keys, target
selected = target(sys.argv[2])
for name, value in (
    ("EXPECTED_HOST", selected["host"]),
    ("EXPECTED_CARCH", selected["carch"]),
    ("UPSTREAM_FINGERPRINT", selected["fingerprint"]),
    ("UPSTREAM_FINGERPRINTS", " ".join(identity for identity, _ in signing_keys(selected))),
    ("PACKAGE_KEYRING", selected.get("package_keyring", "direct")),
    ("BOOTSTRAP_METHOD", selected.get("bootstrap", "rootfs")),
):
    print(f"{name}={shlex.quote(value)}")
PY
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
echo "Both $execution images passed smoke tests and were exported; nothing was published."
