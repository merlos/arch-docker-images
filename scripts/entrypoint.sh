#!/bin/bash
set -euo pipefail

if [[ $(id -u) == 0 ]]; then
  # Keep existing/custom trust on restarts. Create the missing local
  # certification key rather than distributing a private key in image layers.
  if ! (
    gpgconf --homedir /etc/pacman.d/gnupg --kill all
    pacman-key --init
    pacman-key --add /usr/share/arch-docker-images/upstream.asc
    pacman-key --lsign-key 68B3537F39A313B3E574D06777193F152BDBE6A6
  ) >/dev/null 2>&1; then
    echo 'Arch image: package trust initialization failed; signature policy was not relaxed.' >&2
    exit 1
  fi
fi
exec "$@"
