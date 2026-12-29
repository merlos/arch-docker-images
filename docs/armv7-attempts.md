# ARMv7 investigation — deferred

Status as of 2026-12-29: **ARMv7 (`armv7h`, `linux/arm/v7`) is removed
from release and validation selections.** `all` now selects only x86_64,
aarch64, riscv64 and powerpc64le. Explicit ARMv7 release selection is rejected.
The experimental scripts and target metadata are retained for future work;
they are not a supported release path. No ARMv7 image was published during
these attempts.

## 1. Verified rootfs with QEMU user-mode

We authenticated the official Arch Linux ARM ARMv7 rootfs with the approved
signing key, sanitized it, and used Docker to extract it into a scratch image.
On isolated AMD64 CI, an immutable binfmt helper registered QEMU ARM user-mode.

Pacman failed with:

```text
error: error restricting syscalls via seccomp: 22!
error: switching to sandbox user 'alpm' failed!
```

QEMU user-mode did not satisfy pacman's syscall sandbox. We did not disable
syscall filtering, signatures or TLS to work around it. The image-construction
filesystem-only sandbox exception does not fix this syscall-filter failure.

Evidence: [52543735106](https://github.com/merlos/arch-docker-images/actions/runs/52543735106)
and [52546872865](https://github.com/merlos/arch-docker-images/actions/runs/52546872865).

## 2. Native ARM32 compatibility on hosted ARM64

We ran a separate validation-only ARMv7 job on hosted ARM64, without registering
QEMU. Checks required actual 32-bit userspace and package CARCH `armv7h`, rather
than relying on the kernel's `uname`.

- [52546117045](https://github.com/merlos/arch-docker-images/actions/runs/52546117045):
  failed with `exec /bin/sh: exec format error`; that host could not execute ARM32.
- [52546872865](https://github.com/merlos/arch-docker-images/actions/runs/52546872865):
  **both variants and smoke tests passed** on a different assigned ARM64 host.

This is a successful native compatibility trial, not a reliable hosted-runner
solution: ARM32 support is host-dependent. No dedicated native ARMv7 runner was
provisioned or validated. The temporary hosted compatibility job was removed.

## 3. Full-system ARM emulation

Implemented in `scripts/system.sh` and `scripts/vm/`. The private helper starts
from our verified AMD64 scratch bootstrap and signed Arch packages, not a
third-party base image. It authenticates `linux-armv7` and `mkinitcpio-busybox`
using the existing approved ARM signing key, and uses Docker for guest payload
extraction.

The design boots QEMU `virt`/Cortex-A15 with TCG, a verified ARM kernel,
an initramfs and an ext4 guest disk. The ARM guest is intended to install Docker
with both normal pacman sandboxes, then build/test images against its own daemon.
The API is forwarded only to loopback inside the helper container. No privileged
image execution, KVM, host emulator installation, host socket, home or credentials
are supplied. Provenance records signed boot inputs and full-system execution.

Actual CI results:

| Run / commit | Result |
| --- | --- |
| [52550494631](https://github.com/merlos/arch-docker-images/actions/runs/52550494631), `44f56de` | ARM kernel booted, but `/init` failed with error `-13` (permission denied), then panicked. |
| [52552551635](https://github.com/merlos/arch-docker-images/actions/runs/52552551635), `0cbba81` | Loader-permission fix worked: `/init` started, but failed at line 5 with `mount: not found`, then panicked. |

The first failure came from copying shared libraries with `shutil.copyfile`,
which lost the executable mode of `/lib/ld-linux-armhf.so.3`. We changed the
library copy to preserve modes and added an offline regression test.

The remaining failure is in initramfs command setup/lookup. Its exact cause has
not yet been validated or fixed. Neither full-system run reached guest Docker
readiness, image builds or runtime smoke tests. Passing offline tests is not
full-system acceptance.

## 4. Existing-image bootstrap approach considered

We reviewed [fwcd/docker-archlinux](https://github.com/fwcd/docker-archlinux).
It starts a bootstrap stage from its own `ghcr.io/fwcd/archlinux:latest`,
uses `pacstrap-docker` to install packages into `/rootfs`, then copies that tree
into a final `FROM scratch` image.

Using one of our own tested, digest-pinned images for a bootstrap stage is
possible, but **was not implemented or tested for ARMv7**. It does not by itself
solve execution of ARM pacman under QEMU user-mode. It would still need a
compatible native host or a working full-system VM. We did not adopt that
project's weak-key-signature workaround.

## Conditions for reconsideration

Resume only with explicit approval: either validate a dependable native ARM32
runner or fix and validate the full-system guest. Both `base` and `base-devel`
must pass signed-package installation, architecture checks, non-root fixture
builds and unsigned-package rejection before ARMv7 returns to the release list.
Keep signatures, TLS and syscall filtering enabled. Retaining historical
registry platforms must not be confused with new ARMv7 acceptance.
