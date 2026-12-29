#!/bin/bash
set -euo pipefail
[[ ( $# == 2 || $# == 3 ) && ( $2 == base || $2 == base-devel ) ]] || exit 2
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
architecture=${3:-aarch64}
host=$(python3 -c 'import sys; sys.path.insert(0,sys.argv[1]); from architectures import target; print(target(sys.argv[2])["host"])' "$root/scripts" "$architecture")
execution=${BUILD_EXECUTION:-native}
if [[ $execution == native ]]; then
  [[ $(uname -m) == "$host" || ( $architecture == armv7h && $(uname -m) == aarch64 ) ]] || {
    echo "Native $host Linux host or ARM64/ARM32 compatibility required." >&2
    exit 1
  }
elif [[ $execution != emulated || ! $architecture =~ ^(armv7h|riscv64|powerpc64le)$ || $(uname -m) != x86_64 ]]; then
  echo 'Unsupported smoke-test execution mode or host.' >&2
  exit 1
fi
image=$1
variant=$2
state=$(mktemp -d)
cleanup() {
  if [[ -f $state/cid ]]; then
    docker rm -f "$(cat "$state/cid")" >/dev/null 2>&1 || true
    rm -f "$state/cid"
  fi
  rmdir "$state" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
docker run --rm -i --cidfile "$state/cid" --cap-drop=ALL \
  --cap-add=CHOWN --cap-add=SETUID --cap-add=SETGID \
  --cap-add=DAC_OVERRIDE --cap-add=FOWNER \
  --security-opt=no-new-privileges --pids-limit=512 --memory=6g --cpus=2 \
  "$image" bash -seu -- "$variant" <<'SMOKE'
  # Foreground command starts only after the image entrypoint has initialized
  # trust, avoiding a race between detached startup and docker exec.
  variant=$1
  source /usr/share/arch-docker-images/target.env
  if [[ $EXPECTED_CARCH == armv7h ]]; then
    test "$(getconf LONG_BIT)" = 32
  else
    test "$(uname -m)" = "$EXPECTED_HOST"
  fi
  source /etc/makepkg.conf
  test "$CARCH" = "$EXPECTED_CARCH"
  grep -qx "SigLevel = Required TrustedOnly DatabaseOptional" /etc/pacman.conf
  grep -qx "LocalFileSigLevel = Required TrustedOnly" /etc/pacman.conf
  grep -qx "RemoteFileSigLevel = Required TrustedOnly" /etc/pacman.conf
  ! grep -Eq "^[[:space:]]*DisableSandbox([[:space:]]|Filesystem|Syscalls|$)" /etc/pacman.conf
  ! grep -Eq -- "--allow-weak|--allow-broken" /usr/bin/pacman-key
  pacman -Syu --noconfirm --needed glib-networking nodejs npm
if [[ $variant == base-devel ]]; then
    (getent group 1000 >/dev/null || groupadd --gid 1000 builder)
    useradd --create-home --no-user-group --non-unique --uid 1000 --gid 1000 builder
    install -d -o 1000 -g 1000 /build
    cat > /build/PKGBUILD <<'PKGBUILD'
pkgname=arch-image-smoke
pkgver=1
pkgrel=1
pkgdesc='Disposable image smoke fixture'
arch=('any')
license=('MIT')
package() {
  install -d "$pkgdir/usr/share/arch-image-smoke"
  printf 'native fixture\n' > "$pkgdir/usr/share/arch-image-smoke/fixture"
}
PKGBUILD
    runuser -u builder -- bash -euc 'cd /build && makepkg --noconfirm --cleanbuild'
    fixture="/build/arch-image-smoke-1-1-any${PKGEXT}"
    test -f "$fixture" || {
      echo 'Expected fixture archive missing:' >&2
      ls -l /build >&2
      exit 1
    }
    if pacman -U --noconfirm "$fixture" >/tmp/unsigned-check.log 2>&1; then
      echo "Unsigned package was accepted!" >&2
      exit 1
    fi
    cat /tmp/unsigned-check.log
    grep -Eq "missing required signature|invalid or corrupted package.*PGP signature" /tmp/unsigned-check.log || {
      echo 'Unsigned package failed for an unrecognized reason; refusing publication.' >&2
      exit 1
    }
    ! pacman -Q arch-image-smoke >/dev/null 2>&1
fi
SMOKE
echo "$variant $execution smoke passed: signed dependencies, platform and required signature policy."
