#!/bin/bash
# PID 1 in a disposable VM, not an image entrypoint and never a host recipe.
set -euo pipefail
exec >/dev/ttyAMA0 2>&1
finish() {
  echo "ARM VM bootstrap failed; sandbox policy was not relaxed."
  sync
  poweroff -f
}
trap finish ERR
[[ $(getconf LONG_BIT) == 32 ]]
mount -t tmpfs tmpfs /run
mount -t cgroup2 cgroup2 /sys/fs/cgroup
modprobe virtio_net
interface=$(find /sys/class/net -mindepth 1 -maxdepth 1 ! -name lo -printf '%f\n')
[[ $interface =~ ^[a-zA-Z0-9]+$ ]]
ip link set lo up
ip link set "$interface" up
ip address add 10.0.2.15/24 dev "$interface"
ip route add default via 10.0.2.2
rm -f /etc/resolv.conf
printf 'nameserver 10.0.2.3\n' > /etc/resolv.conf
chmod 755 /usr/local/bin/arch-image-entrypoint
sed -i -E \
  -e 's/^[[:space:]]*SigLevel[[:space:]]*=.*/SigLevel = Required TrustedOnly DatabaseOptional/' \
  -e 's/^[#[:space:]]*LocalFileSigLevel[[:space:]]*=.*/LocalFileSigLevel = Required TrustedOnly/' \
  -e 's/^[#[:space:]]*RemoteFileSigLevel[[:space:]]*=.*/RemoteFileSigLevel = Required TrustedOnly/' \
  /etc/pacman.conf
! grep -Eq '^[[:space:]]*DisableSandbox' /etc/pacman.conf
! grep -Eq -- '--allow-weak|--allow-broken' /usr/bin/pacman-key
printf 'Server = https://ca.us.mirror.archlinuxarm.org/$arch/$repo\n' > /etc/pacman.d/mirrorlist
# Real ARM kernel: neither pacman's filesystem nor syscall sandbox is disabled.
/usr/local/bin/arch-image-entrypoint pacman -Syu --noconfirm --needed docker
echo 'ARM VM signed Docker installation passed with normal pacman sandboxes.'
mkdir -p /var/lib/docker
printf '{}\n' > /run/arch-image-docker.json
# This API is reachable only within the private QEMU user network and via the
# runner container's loopback forwarding. No host socket, port or credential.
exec dockerd --config-file=/run/arch-image-docker.json \
  --exec-opt native.cgroupdriver=cgroupfs --host=tcp://0.0.0.0:2375 --tls=false
