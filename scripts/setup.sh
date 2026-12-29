#!/bin/bash
# Runs only during a trusted Docker image build, never on the host.
set -euo pipefail
source /usr/share/arch-docker-images/target.env
[[ $(uname -m) == "$EXPECTED_HOST" ]]
case "${1:-}" in
  base|base-devel) ;;
  *) exit 2 ;;
esac
chmod 755 /usr/local/bin/arch-image-entrypoint /usr/local/bin/arch-image-setup

# Establish direct trust in the same reviewed signer used to verify the rootfs.
# Do not inherit rootfs certification secrets or enable weak certifications.
if [[ $1 == base ]]; then
  install -d -m 700 /etc/pacman.d/gnupg
  gpgconf --homedir /etc/pacman.d/gnupg --kill all >/dev/null 2>&1
  rm -rf /etc/pacman.d/gnupg
fi
if grep -Eq -- '--allow-weak|--allow-broken|--ignore-time-conflict' /usr/bin/pacman-key; then
  echo 'Refusing weakened upstream pacman-key script.' >&2
  exit 1
fi
sed -i -E \
  -e 's/^[[:space:]]*SigLevel[[:space:]]*=.*/SigLevel = Required TrustedOnly DatabaseOptional/' \
  -e 's/^[#[:space:]]*LocalFileSigLevel[[:space:]]*=.*/LocalFileSigLevel = Required TrustedOnly/' \
  -e 's/^[#[:space:]]*RemoteFileSigLevel[[:space:]]*=.*/RemoteFileSigLevel = Required TrustedOnly/' \
  /etc/pacman.conf
grep -qx 'SigLevel = Required TrustedOnly DatabaseOptional' /etc/pacman.conf
grep -qx 'LocalFileSigLevel = Required TrustedOnly' /etc/pacman.conf
grep -qx 'RemoteFileSigLevel = Required TrustedOnly' /etc/pacman.conf
if grep -Eq '^[[:space:]]*DisableSandbox([[:space:]]|Filesystem|Syscalls|$)' /etc/pacman.conf; then
  echo 'Refusing persisted pacman sandbox disabling directives.' >&2
  exit 1
fi

/usr/local/bin/arch-image-entrypoint true
# BuildKit-only Landlock compatibility: never disable syscall filtering or
# persist the filesystem exception into the exported image's configuration.
if [[ $1 == base-devel ]]; then
  pacman --disable-sandbox-filesystem -Syu --noconfirm --needed base-devel python
else
  pacman --disable-sandbox-filesystem -Syu --noconfirm
fi
# An upgrade can replace GnuPG binaries while leaving an old daemon alive.
/usr/local/bin/arch-image-entrypoint true
source /etc/makepkg.conf
[[ $CARCH == "$EXPECTED_CARCH" ]]

passwd -l root >/dev/null
if id alarm >/dev/null 2>&1; then usermod -L alarm; fi
find /etc/ssh -maxdepth 1 -type f -name 'ssh_host_*' -delete
: > /etc/machine-id
rm -f /var/lib/dbus/machine-id
gpgconf --homedir /etc/pacman.d/gnupg --kill all >/dev/null 2>&1
rm -rf /etc/pacman.d/gnupg/private-keys-v1.d /etc/pacman.d/gnupg/openpgp-revocs.d
rm -f /etc/pacman.d/gnupg/random_seed
rm -rf /root/.gnupg
find /var/cache/pacman/pkg -maxdepth 1 -type f -delete
