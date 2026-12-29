#!/bin/bash
set -euo pipefail

if [[ $(id -u) == 0 ]]; then
  source /usr/share/arch-docker-images/target.env
  # Keep existing/custom trust on restarts. Create the missing local
  # certification key rather than distributing a private key in image layers.
  if ! (
    gpgconf --homedir /etc/pacman.d/gnupg --kill all
    pacman-key --init
    if [[ $PACKAGE_KEYRING == archlinux ]]; then
      pacman-key --populate archlinux
    elif [[ $PACKAGE_KEYRING == direct ]]; then
      pacman-key --add /usr/share/arch-docker-images/upstream.asc
      read -ra fingerprints <<< "${UPSTREAM_FINGERPRINTS:-$UPSTREAM_FINGERPRINT}"
      pacman-key --lsign-key "${fingerprints[@]}"
    else
      exit 1
    fi
  ) >/dev/null 2>&1; then
    echo 'Arch image: package trust initialization failed; signature policy was not relaxed.' >&2
    exit 1
  fi
fi
exec "$@"
