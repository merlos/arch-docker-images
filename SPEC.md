# Arch Linux ARM Docker images

## Scope

Publish generic `linux/arm64` userspace images to
`ghcr.io/merlos/archlinuxarm`: `base` and `base-devel`. No ARMv7, amd64,
device-specific kernels, boot images, emulation or Snapdragon-specific variants.
These are project-maintained images, not Docker Official Images or upstream
Arch Linux ARM-maintained containers.

## Upstream trust

Use the generic `ArchLinuxARM-aarch64-latest.tar.gz` rootfs and detached signature.
Download through valid HTTPS from the official mirror
`https://ca.us.mirror.archlinuxarm.org/os/`; never follow redirects to another
origin or HTTP. The upstream `os.archlinuxarm.org` hostname currently fails TLS
hostname validation; do not bypass that failure.

The authorized signing primary fingerprint is
`68B3537F39A313B3E574D06777193F152BDBE6A6`, listed by upstream at
https://archlinuxarm.org/about/package-signing and
https://archlinuxarm.org/about/downloads. The vendored public key is fetched
from a separate HTTPS keyserver and checked against that full fingerprint.
This is explicit trust in that upstream identity, not a general keyserver trust
decision. Key changes require human review; never discover a replacement at runtime.

Use an isolated GPG home, strict signature verification and exact signer matching.
Reject expired/revoked/invalid signatures and keys; never allow weak signatures.
Bound downloads, extract no rootfs on the host, and repack verified archive bytes before
Docker ADD: reject unsafe member paths, duplicates, escaping links and special files
outside `/dev`; omit device nodes under `/dev`. Permit ordinary in-root filesystem symlinks.
Preserve literal systemd-style `\xHH` escapes in basenames without decoding them;
reject other backslashes, escaped directory components and actual control bytes.
Remove certification/SSH secrets and caches, lock password records and clear machine
identity before ADD so sensitive originals cannot remain in lower image layers.
Record original archive/signature/key and sanitized archive
SHA-256, source URLs, signer and verification time as provenance.

## Images

Build natively on aarch64 from `scratch` and the verified rootfs. Preserve
package signing with `Required TrustedOnly DatabaseOptional`; upstream package
databases are unsigned. Require trusted signatures for local and remote packages.
Authenticate the upstream package signer directly using the same reviewed key,
with a disposable local certification key, avoiding reliance on weak historical
third-party master certifications. Do not enable weak certifications or TrustAll.
GPG diagnostics remain suppressed.

Perform a full signed system upgrade. `base-devel` additionally installs the
upstream build-tool group and Python. No default weak passwords, SSH host keys,
machine identity or local certification private key may be distributed.
During image construction only, pass `--disable-sandbox-filesystem` to pacman:
BuildKit denies application of its Landlock downloader ruleset. Keep package
signatures and pacman's syscall sandbox enabled. Do not persist any sandbox
disable directive in pacman.conf; native runtime smoke tests retain Landlock.
Root entrypoint initializes the per-container certification key and authenticates
the pinned upstream signer; non-root entrypoints do not mutate the keyring.
Custom trust is not reset on container restart. Command defaults to bash.

Smoke tests use disposable containers without credentials, host homes, Docker
sockets or privileged mode. Confirm userspace aarch64, signature configuration,
signed dependency installation, non-root makepkg on a fixture, and rejection of
unsigned packages. Native tests are required before publication.

## Publication

Only this repository's main branch can publish, on push or explicit dispatch.
PRs perform offline tests only. Build/test jobs have contents-read permission,
no registry credentials, and export tested Docker archives plus checksums and
provenance. A separate publication job verifies checksums before loading/tagging;
it does not execute images. Only that job has packages-write/OIDC permissions.
Pin all external actions. Publish non-overwriting commit/run/attempt-specific variant
tags, then convenience `base`/`base-devel` tags. Publish keyless signatures and
SLSA v1 provenance for immutable digests.

GHCR packages must be public for anonymous consumption; initial visibility may
need manual adjustment in GitHub package settings. Check anonymous manifest
access, never report public availability without success.
Consumers should pin digests and verify signatures/provenance. Rolling rootfs
URLs and package repositories mean repeatable image bytes are not guaranteed.
No automatic change to caur or its managed repositories belongs to this project.
