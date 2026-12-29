# Arch-family Docker images

## Scope

Publish generic userspace images to `ghcr.io/merlos/archlinux`: `base` and
`base-devel`, with ARM-only compatibility publication to
`ghcr.io/merlos/archlinuxarm`. No device-specific kernels, boot images,
Snapdragon-specific variants. AMD64/ARM64 CI is native; RISC-V/PPC64LE use
emulated CI. ARMv7 is deferred.
These are project-maintained images, not Docker Official Images or upstream
Arch Linux ARM-maintained containers.

`scripts/architectures.py` is the reviewed target catalog:

| Architecture | Platform | Distribution | Enablement |
| --- | --- | --- | --- |
| x86_64 | linux/amd64 | Arch Linux | Enabled, GitHub native x86 runner; both variants passed local native tests |
| aarch64 | linux/arm64 | Arch Linux ARM | Enabled, GitHub native ARM runner |
| riscv64 | linux/riscv64 | Arch Linux RISC-V | Both variants passed real emulated validation CI |
| powerpc64le | linux/ppc64le | Arch POWER | Both variants passed real emulated validation CI |

`all` selects the four active targets above; explicit ARMv7 selections are
rejected. ARMv7 metadata and experimental scripts remain for future investigation
and preservation of existing registry platforms, not as a supported release path.
The old `ARCH_IMAGES_ARMV7_ENABLED` variable no longer enables a CI job.
See [docs/armv7-attempts.md](docs/armv7-attempts.md) for attempts and failures.
Missing bootstrap/trust
prerequisites fail independently on hosted runners rather than silently disappearing.
Never schedule untrusted PR builds on self-hosted runners.
New signing identities require explicit human review and vendored public keys.
Do not claim real support from offline tests alone.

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

For x86_64, use the official
`https://fastly.mirror.pkgbuild.com/iso/latest/archlinux-bootstrap-x86_64.tar.zst`
and its detached signature. The release-signing primary fingerprint is
`3E80CA1A8B89F69CBA57D98A76A5EF9054449A5C`, published at
https://archlinux.org/download/. The user explicitly approved adding this identity
and Arch's packaged `archlinux-keyring` trust model on 2026-12-29.
`keys/archlinux.asc` is a minimal public export fetched from the independent HTTPS
Ubuntu keyserver; no certification private keys are included. Match the full
fingerprint before verification, decode Zstandard as a bounded tar stream and
strip only the reviewed `root.x86_64/` prefix after validating member paths.
Omit the exact regular, bounded `pkglist.x86_64.txt` and `version` informational
siblings; reject other out-of-prefix members and duplicate metadata.
Do not unpack the bootstrap on the host.

For RISC-V and PPC64LE, bootstrap directly from individually authenticated
packages; neither an unsigned rootfs nor ISO conversion is needed. The user
explicitly approved these signing identities on 2026-12-29:

- Felix Yan: `B5971F2C5C10A9A08C60030F786C63F330D7CB92`, independently documented at
  https://nm.debian.org/fprs/person/felixonmars/B5971F2C5C10A9A08C60030F786C63F330D7CB92/endorsements/view/.
  RISC-V packages come from https://riscv.mirror.pkgbuild.com/repo/{core,extra}.
- Alexander Baldeck (ArchPOWER): `D201F92AE42528456537C3F9B96775F34689694C`,
  listed in upstream's key-rotation announcement
  https://github.com/kth5/archpower/discussions/150 and reviewed keyring sources
  https://github.com/kth5/archpower/tree/master/archpower-keyring.
  Packages come from https://repo.archlinuxpower.org/base/{any,powerpc64le}.

The user subsequently approved two additional ArchPOWER package identities:
Alexander Baldeck's renewed legacy key
`8D3D6CE8D4F0625F4D7109022205B7A06C2656A3` and Michael "Techflash" Garofalo's
`DE9D1B4851C66CCD9994459CFBB374D5D026D9DA`. Both are explicitly listed in the
upstream trusted-key file and in the keyring package verified with the approved
current Baldeck key. Their minimal public exports are vendored separately;
renewed, unexpired legacy material is used, not the stale expired keyserver copy.
The unrelated `pacman@localhost` master key in that package is never imported into
our build/runtime trust. Bootstrap signatures must match one of the three exact
approved identities and schema-2 provenance records the actual signer per package.
Runtime directly certifies the same explicit list, never all keyring identities.

Initial public keys are vendored from the independent HTTPS Ubuntu keyserver;
the additional ArchPOWER exports use its independently reviewed upstream keyring.
Unsigned repository databases are bounded discovery hints, not authenticated
metadata. Download and verify each package/signature with the exact pinned primary
identity (or an explicitly approved additional ArchPOWER identity) before reading
its PKGINFO or payload. Signed PKGINFO supplies dependencies
and confirms package name, architecture and virtual providers. Never execute host
recipes. Resolve base/pacman/GnuPG plus their dependency closure (at most 512
packages, 2 GiB downloaded, 8 GiB merged payload). Merge tar bytes without host
extraction, rejecting file overlaps except repeated directories; omit package
metadata and apply the standard rootfs sanitization before Docker ADD.

Inside Docker, expose the verified package archives/signatures through a read-only
BuildKit context bind mount, not a persistent image layer. Pacman first registers
the seed files with a signature-required db-only/no-scriptlet transaction, then
reinstalls them with normal upstream scriptlets/hooks. Both transactions enforce
dependency versions; discovery does not claim version compatibility. Perform the
normal signed upgrade afterwards. Directly certify the approved package signer,
not weak historical keyring certifications. Unapproved signers fail closed.
Schema-2 provenance lists every package and signature URL/digest/signer, discovery
DB digests, and the sanitized rootfs digest. It never mislabels the assembled
rootfs as having an upstream detached signature.
Repository databases may themselves be gzip or Zstandard; detect their magic
bytes, not their `.db` suffix. Requests identify this project with a User-Agent;
the ArchPOWER server rejects Python's default agent with HTTP 403.
Remove incidental trust added by package-keyring hooks before exporting
signed-package images; startup certifies the pinned signer.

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

Build natively on the selected host (`x86_64`, `aarch64` or `armv7l`) from `scratch`
and the verified rootfs. Verify the selected package architecture
(`x86_64`, `aarch64` or `armv7h`).
For RISC-V/PPC64LE, an explicitly selected `emulated` execution mode may run on an
isolated x86_64 GitHub runner. The user approved CI emulation on 2026-12-29.
Pin `docker/setup-qemu-action` and the `tonistiigi/binfmt` helper by immutable IDs;
register only the selected emulator. The helper's privileged registration is a
setup-only exception, never permission to run images/tests privileged or expose
homes, sockets or credentials to them. Do not install local host emulation.
Record execution mode in upstream provenance; native hardware acceptance remains
separate. Emulation does not relax signature/TLS/sandbox requirements.
The following ARMv7 notes describe retained experimental tooling only; no ARMv7
release/validation job is active. Historical outcomes and the unresolved
`mount: not found` boot failure are recorded in `docs/armv7-attempts.md`.
Validation run 52543735106 passed AMD64/ARM64 natively and RISC-V under emulation.
ARMv7 failed because QEMU user-mode cannot apply pacman's syscall filter; never
disable that filter. A separate validation-only trial on hosted ARM64 tests
native ARM32 compatibility without registering QEMU. Native local scripts may
accept an ARM64 host for ARMv7, but Docker must actually execute 32-bit ARM
userspace and both smoke tests must pass. Word size and package CARCH are checked,
rather than assuming a native ARM64 kernel reports `armv7l` via uname.
The native-compatibility trial in run 52546117045 failed with `exec format error`,
but the trial in run 52546872865 passed both variants on its assigned ARM64 host.
Compatibility is host-dependent, not guaranteed across the hosted runner pool.

The user approved full-system ARMv7 emulation. `scripts/system.sh` is CI-only on
isolated x86_64 GitHub runners. Build a private helper from the verified AMD64
bootstrap (`scratch`) and signed Arch packages for QEMU, Docker, cpio, Python and
e2fsprogs. Never pull a third-party helper base or install emulators on the host.
Verify `linux-armv7` and `mkinitcpio-busybox` packages against the existing exact
ARM signer; unsigned repository DBs are only discovery hints. Repack their
payloads safely and use Docker ADD/COPY for all guest filesystem extraction.

Within the unprivileged helper, construct an ext4 guest disk with `mkfs.ext4 -d`
and a cpio initramfs containing only verified ARM busybox, kmod, libraries and
kernel modules. Boot QEMU `virt`, Cortex-A15, TCG (not KVM), with the authenticated
zImage. Keep Docker's outer default seccomp, no-new-privileges, dropped capabilities
and bounded CPU/memory/pids; no host socket, home, credential or published port.
The guest initializes only the approved ARM package key and installs Docker
through HTTPS with required signatures and both normal pacman sandboxes.
Its Docker API is forwarded to loopback inside the helper's private network,
never to the real runner host. The helper's CLI builds/tests against that daemon,
so image pacman seccomp executes against an ARM kernel, not QEMU user-mode.
The BuildKit-only filesystem exception remains confined to image construction.

Require the guest Docker daemon to report ARM and seccomp support, bound VM
readiness/build time, terminate QEMU on success/failure, and export only both tested
variant archives and checksums. Keep bounded diagnostic scope separate from
publication inputs. Record `execution_mode=emulated` and `emulation.kind=system`,
machine/CPU/QEMU version, exact signed boot package URLs/digests/signers, and the
verified AMD64 helper/ARM guest root sources. Validate these identities before
publication and include boot inputs in SLSA dependencies. Full-system emulation
still does not establish native ARMv7 hardware acceptance.
Preserve
package signing with `Required TrustedOnly DatabaseOptional`; upstream package
databases are unsigned. Require trusted signatures for local and remote packages.
On ARM, authenticate the upstream package signer directly using the same reviewed key,
with a disposable local certification key, avoiding reliance on weak historical
third-party master certifications. Do not enable weak certifications or TrustAll.
GPG diagnostics remain suppressed. For Arch Linux x86_64, initialize and populate
the packaged `archlinux` keyring instead of treating the release signer as the
only package signer. Use explicit HTTPS package mirrors for both distributions.

Perform a full signed system upgrade. `base-devel` additionally installs the
upstream build-tool group and Python. No default weak passwords, SSH host keys,
machine identity or local certification private key may be distributed.
During image construction only, pass `--disable-sandbox-filesystem` to pacman:
BuildKit denies application of its Landlock downloader ruleset. Keep package
signatures and pacman's syscall sandbox enabled. Do not persist any sandbox
disable directive in pacman.conf; native runtime smoke tests retain Landlock.
Root entrypoint initializes the per-container certification key and populates
Arch's package keyring or authenticates the pinned ARM signer; non-root entrypoints
do not mutate the keyring.
Custom trust is not reset on container restart. Command defaults to bash.

Smoke tests use disposable containers without credentials, host homes, Docker
sockets or privileged mode. Confirm selected architecture, signature configuration,
signed dependency installation, non-root makepkg on a fixture, and rejection of
unsigned packages. Both variants must pass tests in the selected execution mode
before publication; never call emulated checks native acceptance.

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

The approved `validation/signed-package-bootstrap` branch runs the separate
`validate.yml` workflow: hosted native AMD64/ARM64 and hosted emulated RISC-V/
PPC64LE, independent failures, contents-read only, no registry login/publication,
OIDC or self-hosted runners. The user approved committing/pushing this branch,
not main or publication. Actual acceptance and download failures must be reported.
The earlier ARM32 native-compatibility trial was isolated in its own hosted ARM64
job; it has been removed now that the default validation path uses full-system QEMU.

A separate main-only `notify` job runs after offline/preparation/build/publication,
including partial failures. Only it has actions-read/issues-write permission; it
never executes an image. It reads jobs for the current run attempt, writes an
architecture outcome table and publication status, and creates one deduplicated
failure issue per run/attempt mentioning the repository owner (or the GitHub
username in `ARCH_IMAGES_NOTIFY_USER`). Failed, skipped, unavailable and missing
selected architecture jobs are unsuccessful; notification/API failures remain
visible. GitHub delivery follows the recipient's notification settings.
Build failures are not suppressed to make the run green. A manual target subset
reports only that subset; `all` must account for all five targets.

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
