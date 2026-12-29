#!/bin/bash
# Runs only during a trusted Docker image build, never on the host.
set -euo pipefail
source /usr/share/arch-docker-images/target.env
if [[ $EXPECTED_CARCH == armv7h ]]; then
  [[ $(getconf LONG_BIT) == 32 ]]
else
  [[ $(uname -m) == "$EXPECTED_HOST" ]]
fi
case "${1:-}" in
  base|base-devel) ;;
  *) exit 2 ;;
esac
chmod 755 /usr/local/bin/arch-image-entrypoint /usr/local/bin/arch-image-setup

# Establish the selected distribution's reviewed package trust.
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

if [[ ${BOOTSTRAP_METHOD:-rootfs} == signed-packages ]]; then
  case "$EXPECTED_CARCH" in
    riscv64)
      printf '[options]\nArchitecture = riscv64\nSigLevel = Required TrustedOnly DatabaseOptional\nLocalFileSigLevel = Required TrustedOnly\nRemoteFileSigLevel = Required TrustedOnly\n[core]\nServer = https://riscv.mirror.pkgbuild.com/repo/core\n[extra]\nServer = https://riscv.mirror.pkgbuild.com/repo/extra\n' > /etc/pacman.conf
      ;;
    powerpc64le)
      printf '[options]\nArchitecture = powerpc64le\nSigLevel = Required TrustedOnly DatabaseOptional\nLocalFileSigLevel = Required TrustedOnly\nRemoteFileSigLevel = Required TrustedOnly\n[base-any]\nServer = https://repo.archlinuxpower.org/base/any\n[base]\nServer = https://repo.archlinuxpower.org/base/powerpc64le\n' > /etc/pacman.conf
      ;;
    *) exit 1 ;;
  esac
elif [[ $PACKAGE_KEYRING == archlinux ]]; then
  # The official bootstrap ships a commented mirrorlist.
  printf 'Server = https://fastly.mirror.pkgbuild.com/$repo/os/$arch\n' > /etc/pacman.d/mirrorlist
else
  printf 'Server = https://ca.us.mirror.archlinuxarm.org/$arch/$repo\n' > /etc/pacman.d/mirrorlist
fi
/usr/local/bin/arch-image-entrypoint true
if [[ $1 == base && ${BOOTSTRAP_METHOD:-rootfs} == signed-packages ]]; then
  # Register the verified seed files, then reinstall to run upstream install
  # scripts/hooks. Both transactions require signatures and enforce dependencies.
  packages=(/bootstrap-packages/*.pkg.tar.zst)
  test -f "${packages[0]}"
  pacman --disable-sandbox-filesystem -U --dbonly --noscriptlet --noconfirm "${packages[@]}"
  pacman --disable-sandbox-filesystem -U --noconfirm "${packages[@]}"
fi
# BuildKit-only Landlock compatibility: never disable syscall filtering or
# persist the filesystem exception into the exported image's configuration.
if [[ $1 == base-devel ]]; then
  pacman --disable-sandbox-filesystem -Syu --noconfirm --needed base-devel python
else
  pacman --disable-sandbox-filesystem -Syu --noconfirm --needed base
fi
# An upgrade can replace GnuPG binaries while leaving an old daemon alive.
/usr/local/bin/arch-image-entrypoint true
source /etc/makepkg.conf
[[ $CARCH == "$EXPECTED_CARCH" ]]

passwd -l root >/dev/null
if id alarm >/dev/null 2>&1; then usermod -L alarm; fi
if [[ -d /etc/ssh ]]; then
  find /etc/ssh -maxdepth 1 -type f -name 'ssh_host_*' -delete
fi
: > /etc/machine-id
rm -f /var/lib/dbus/machine-id
gpgconf --homedir /etc/pacman.d/gnupg --kill all >/dev/null 2>&1
rm -rf /etc/pacman.d/gnupg/private-keys-v1.d /etc/pacman.d/gnupg/openpgp-revocs.d
rm -f /etc/pacman.d/gnupg/random_seed
if [[ ${BOOTSTRAP_METHOD:-rootfs} == signed-packages ]]; then
  # Keyring package hooks may add other upstream identities during construction.
  # Export none of that incidental trust; startup certifies the approved signer.
  rm -rf /etc/pacman.d/gnupg
fi
rm -rf /root/.gnupg
find /var/cache/pacman/pkg -maxdepth 1 -type f -delete
