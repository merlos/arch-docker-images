# Arch-family Docker images

## Scope

Publish generic userspace images to `ghcr.io/merlos/archlinux`: `base` and
`base-devel`, with ARM-only compatibility publication to
`ghcr.io/merlos/archlinuxarm`. No device-specific kernels, boot images,
emulation or Snapdragon-specific variants.
These are project-maintained images, not Docker Official Images or upstream
Arch Linux ARM-maintained containers.

`scripts/architectures.py` is the reviewed target catalog:

| Architecture | Platform | Distribution | Enablement |
| --- | --- | --- | --- |
| x86_64 | linux/amd64 | Arch Linux | Gated: bootstrap signer and package-keyring review |
| aarch64 | linux/arm64 | Arch Linux ARM | Enabled, GitHub native ARM runner |
| armv7h | linux/arm/v7 | Arch Linux ARM | Supported adapter; opt-in native ARMv7 runner |
| riscv64 | linux/riscv64 | Arch Linux RISC-V | Gated: no reviewed signed rootfs, package trust and runner |
| powerpc64le | linux/ppc64le | Arch POWER | Gated: signed ISO adapter, signer/package trust and runner |

Set repository variable `ARCH_IMAGES_ARMV7_ENABLED=true` only after provisioning
an isolated native runner labeled `self-hosted`, `Linux`, `arch-images-armv7`.
Without it, `all` selects aarch64 only; explicit `armv7h` dispatch still selects
that runner. Never schedule untrusted PR builds on self-hosted runners.
New signing identities require explicit human review and vendored public keys.
Do not claim the three gated platforms are supported.

## Upstream trust

Use generic `ArchLinuxARM-aarch64-latest.tar.gz` or
`ArchLinuxARM-armv7-latest.tar.gz` rootfs archives and detached signatures.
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

Build natively on the selected host (`aarch64` or `armv7l`) from `scratch` and the
verified rootfs. Verify the selected package architecture (`aarch64` or `armv7h`).
Preserve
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
sockets or privileged mode. Confirm selected architecture, signature configuration,
signed dependency installation, non-root makepkg on a fixture, and rejection of
unsigned packages. Native tests are required before publication.

## Publication

Only this repository's main branch can publish, on push, explicit dispatch or
monthly schedule (`17 6 1 * *`, first day at 06:17 UTC). GitHub schedules may be
delayed. Resolve the release month once in workflow preparation, not separately
in each build or publication step.
PRs perform offline tests only. Build/test jobs have contents-read permission,
no registry credentials, and export tested Docker archives plus checksums and
provenance per architecture. The matrix uses `fail-fast: false`; failures remain
visible but do not cancel other architectures. Only upload artifacts once both
variants pass. A separate publication job runs after partial build failure and
verifies every available artifact before registry authentication/loading/tagging;
it does not execute images. Only that job has packages-write/OIDC permissions.
No available complete artifact means no publication. Corrupt artifacts fail
closed rather than being silently omitted.

Pin all external actions. Publish OCI indexes with release-month annotations,
preserving the tested/signed child
manifest digests even when Docker load/push uses Docker media types. Resolve and
validate descriptors with Buildx dry-run, then upload the OCI index with the
version- and SHA-256-pinned regctl publication tool using Docker's registry
credentials. Check the uploaded index digest against the exact submitted bytes.
Publish non-overwriting
`<variant>-<architecture>-<commit>-<run>-<attempt>` child tags and
`<variant>-<commit>-<run>-<attempt>` index revision tags. Publish keyless signatures
and SLSA v1 provenance for child and index digests; index provenance references
each included child digest, whose own provenance retains actual upstream inputs
and verification time.

Monthly aliases are `<variant>-YYYY-MM`; bare `YYYY-MM` aliases the base index.
They may contain a partial platform set. A manual dispatch accepts
`architectures` (comma-separated names or `all`), `release_month` (YYYY-MM, blank
uses UTC month), and `refresh` (false by default). Backfills merge new platforms
with existing monthly platform digests, preserving existing digests unless
explicitly refreshed. Pushes and scheduled builds refresh successful platforms
in their month but retain previous platform digests for failed architectures.
Never silently remove a platform. Verify signatures on existing monthly indexes
and retained child digests before merging. Both variant platform sets must match.

Serialize publication across runs, read current indexes inside that serialized
job, and sign/attest both immutable revisions before moving monthly aliases.
Update `base`/`base-devel` only if the release is not older than either existing
latest release month. For unannotated legacy latest tags, only current/future
months may migrate them. Historical backfills do not roll latest backwards.
Registry aliases cannot be updated atomically; immutable revision tags identify
a consistent pair. A partially updated monthly pair may be repaired by a retry
that supplies the missing complete architecture pairs; never overwrite immutable
tags or discard existing platforms to repair it.
Monthly aliases are release buckets, not historical package snapshots: a
March backfill built in April contains the packages available when it was built.

Both GHCR packages must be public for anonymous consumption; initial visibility may
need manual adjustment in GitHub package settings. Check anonymous manifest
access, never report public availability without success.
Workflow summaries list included and missing/gated platforms. Consumers should
pin digests or immutable revision tags and verify signatures/provenance. Rolling rootfs
URLs and package repositories mean repeatable image bytes are not guaranteed.
No automatic change to caur or its managed repositories belongs to this project.
