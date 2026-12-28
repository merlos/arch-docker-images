#!/bin/bash
set -euo pipefail
[[ $(uname -m) == aarch64 ]] || { echo 'Native aarch64 Linux host required.' >&2; exit 1; }
[[ $# == 2 && ( $2 == base || $2 == base-devel ) ]] || exit 2
image=$1
variant=$2
container=''
cleanup() {
  if [[ -n $container ]]; then docker rm -f "$container" >/dev/null 2>&1 || true; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
container=$(docker run -d --rm --cap-drop=ALL \
  --cap-add=CHOWN --cap-add=SETUID --cap-add=SETGID \
  --cap-add=DAC_OVERRIDE --cap-add=FOWNER \
  --security-opt=no-new-privileges --pids-limit=512 --memory=6g --cpus=2 \
  "$image" sleep infinity)
docker exec "$container" bash -euc '
  test "$(uname -m)" = aarch64
  source /etc/makepkg.conf
  test "$CARCH" = aarch64
  grep -qx "SigLevel = Required TrustedOnly DatabaseOptional" /etc/pacman.conf
  grep -qx "LocalFileSigLevel = Required TrustedOnly" /etc/pacman.conf
  grep -qx "RemoteFileSigLevel = Required TrustedOnly" /etc/pacman.conf
  ! grep -Eq -- "--allow-weak|--allow-broken" /usr/bin/pacman-key
  pacman -Syu --noconfirm --needed glib-networking nodejs npm
'
if [[ $variant == base-devel ]]; then
  docker exec "$container" bash -euc '
    (getent group 1000 >/dev/null || groupadd --gid 1000 builder)
    useradd --create-home --no-user-group --non-unique --uid 1000 --gid 1000 builder
    install -d -o 1000 -g 1000 /build
  '
  docker exec -i --user builder --workdir /build "$container" bash -euc '
    cat > PKGBUILD
    makepkg --noconfirm --cleanbuild
  ' <<'PKGBUILD'
pkgname=arch-image-smoke
pkgver=1
pkgrel=1
pkgdesc='Disposable image smoke fixture'
arch=('aarch64')
license=('MIT')
package() {
  install -d "$pkgdir/usr/share/arch-image-smoke"
  printf 'native fixture\n' > "$pkgdir/usr/share/arch-image-smoke/fixture"
}
PKGBUILD
  docker exec "$container" bash -euc '
    test -f /build/arch-image-smoke-1-1-aarch64.pkg.tar.zst
    if pacman -U --noconfirm /build/arch-image-smoke-1-1-aarch64.pkg.tar.zst >/dev/null 2>&1; then
      echo "Unsigned package was accepted!" >&2
      exit 1
    fi
    ! pacman -Q arch-image-smoke >/dev/null 2>&1
  '
fi
echo "$variant native smoke passed: signed dependencies, platform and required signature policy."
