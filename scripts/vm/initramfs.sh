#!/bin/busybox sh
# Runs only inside the full-system ARM guest, from authenticated boot payloads.
set -eu
/bin/busybox --install -s /bin
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev
export PATH=/bin:/usr/bin
for module in virtio_mmio virtio_blk ext4; do
  /usr/bin/kmod modprobe "$module"
done
count=0
until test -b /dev/vda; do
  count=$((count + 1))
  test "$count" -lt 60
  sleep 1
done
mount -t ext4 -o rw /dev/vda /newroot
mount --move /proc /newroot/proc
mount --move /sys /newroot/sys
mount --move /dev /newroot/dev
exec switch_root /newroot /usr/local/bin/arch-image-vm-init
