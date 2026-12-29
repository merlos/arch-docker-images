#!/bin/bash
# Full-system ARMv7 CI runner. No host emulator installation, sockets or privilege.
set -euo pipefail
[[ $# == 1 ]] || { echo 'Usage: scripts/system.sh NEW_OUTPUT_DIRECTORY' >&2; exit 2; }
[[ ${GITHUB_ACTIONS:-} == true && $(uname -m) == x86_64 ]] || {
  echo 'Full-system emulation is restricted to an isolated x86_64 GitHub runner.' >&2
  exit 1
}
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
mkdir -- "$1"
output=$(realpath -- "$1")
context="$output/runner-context"
python3 "$root/scripts/fetch.py" --architecture x86_64 --output "$context"
python3 "$root/scripts/fetch.py" --architecture armv7h --execution emulated --output "$output/guest-context"
python3 "$root/scripts/vm/fetch.py" "$output/boot-context"
cp "$output/guest-context/rootfs.tar.gz" "$context/guest-rootfs.tar.gz"
cp "$output/guest-context/upstream.asc" "$context/guest.asc"
cp "$output/guest-context/provenance.json" "$context/guest-rootfs.json"
cp "$output/boot-context/"*.tar.gz "$output/boot-context/emulation.json" "$context/"
cp "$root/scripts/vm/Dockerfile" "$context/Dockerfile"
cp "$root/scripts/vm/"{initramfs.sh,vm-init.sh,launch.py} "$context/"
cp "$root/scripts/"{entrypoint.sh,setup.sh} "$context/"
mkdir "$context/bootstrap-packages" "$context/project"
# Copy only reviewed project inputs, never .git, host homes, tokens or sockets.
cp "$root/Dockerfile" "$root/.dockerignore" "$context/project/"
cp -a "$root/scripts" "$root/keys" "$context/project/"
python3 - "$root/scripts" "$context" <<'PY'
import shlex, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from architectures import target
for architecture, filename in (("x86_64", "target.env"), ("armv7h", "guest.env")):
    selected = target(architecture)
    values = {"EXPECTED_HOST": selected["host"], "EXPECTED_CARCH": selected["carch"],
              "UPSTREAM_FINGERPRINT": selected["fingerprint"],
              "PACKAGE_KEYRING": selected.get("package_keyring", "direct"),
              "BOOTSTRAP_METHOD": "rootfs"}
    (Path(sys.argv[2]) / filename).write_text(
        "".join(f"{key}={shlex.quote(value)}\n" for key, value in values.items()))
PY
runner="arch-image-system-runner:${GITHUB_SHA:-local}-${GITHUB_RUN_ID:-$$}-${GITHUB_RUN_ATTEMPT:-1}"
docker build --platform linux/amd64 --tag "$runner" "$context"
docker run --rm --cap-drop=ALL --cap-add=CHOWN --cap-add=DAC_OVERRIDE --cap-add=FOWNER \
  --security-opt=no-new-privileges --pids-limit=512 --memory=6g --cpus=2 \
  --env GITHUB_SHA --env GITHUB_RUN_ID --env GITHUB_RUN_ATTEMPT \
  --mount "type=bind,src=$output,dst=/output" "$runner"
python3 "$root/scripts/artifacts.py" verify "$output"
