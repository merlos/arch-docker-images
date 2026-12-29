# Agent instructions

This standalone project builds generic Arch-family container images from
signed upstream root filesystems or individually signed packages. Read `SPEC.md`.
x86_64/aarch64 use rootfs adapters. ARMv7 is deferred by user request:
exclude it from all release/validation selections and reject explicit dispatches.
Keep experimental code; investigation history is in `docs/armv7-attempts.md`.
riscv64/powerpc64le use signed-package adapters, not unsigned rootfs or ISO inputs;
their real build acceptance must be recorded separately from implementation.
Run 52543735106 passed AMD64/ARM64 native and RISC-V emulated builds/tests.
ARMv7 QEMU user-mode fails pacman's syscall filter; never disable it. A validation-only
native ARM32 compatibility trial on ARM64 is permitted without registering emulators.
ARMv7 checks require 32-bit userspace and correct package CARCH, not kernel uname.
Run 52546117045's hosted ARM64 lacked ARM32 compatibility (`exec format error`).
Run 52546872865 passed native ARM32 on another assigned ARM64 runner, along with
AMD64/ARM64 native and RISC-V/PPC64LE emulated builds. Compatibility is host-dependent;
do not assume all hosted ARM64 machines can execute ARM32.
`all` accounts for four active targets (x86_64, aarch64, riscv64, powerpc64le):
unavailable targets fail independently on
hosted runners and notify the owner, without blocking successful publication.
AMD64/ARM64 use native CI. No ARMv7 job or native opt-in is active.
RISC-V/PPC64LE use emulated CI. The user approved both pinned signing identities
and a validation-only branch push on 2026-12-29. No permission to push main or
publish follows from validation approval. `.github/workflows/validate.yml` has
contents-read only and uses isolated hosted runners.
The user also explicitly approved ArchPOWER's renewed legacy Baldeck and Techflash
package keys (full fingerprints in SPEC.md). Trust exactly the three approved
ArchPOWER keys, never the unrelated pacman@localhost master key or an entire
discovered keyring. Record each package's actual signer.
The retained, unaccepted full-system ARMv7 experiment was user-approved. `scripts/system.sh`
runs only on isolated x86_64 GitHub runners. Its private helper is built from
verified AMD64 scratch inputs and signed Arch packages; no third-party image,
privilege, KVM, host emulator installation, host socket, home or credentials.
Boot packages use the existing approved ARM signer. ARM rootfs/package extraction
is performed by Docker. The private guest Docker API is loopback-forwarded only
inside the helper container, never published on the host. Pacman installs the
guest daemon with both normal sandboxes. Both image variants/tests run inside
the ARM kernel; record system-emulation kind, verified kernel packages and roots.

- `Dockerfile`: `base` and `base-devel` targets, never a third-party base image.
- `keys/`: reviewed public upstream signing key; fingerprint in `SPEC.md`.
- `scripts/`: bounded HTTPS download/verification, native builds and smoke tests.
  `packages.py` treats unsigned repository databases as discovery only, verifies
  every package with the exact approved key, and resolves dependencies from signed
  PKGINFO. Pacman validates versions during the signed in-container transaction.
  Tar payloads are streamed/repacked on the host, never extracted or executed.
  Detect gzip/Zstandard database bytes; send an identifying project User-Agent
  (ArchPOWER rejects Python's default). Neither change relaxes TLS or signatures.
- `tests/`: offline unit/workflow contracts; never execute recipes on the host.
- `.github/workflows/publish.yml`: read-only build/tests; separate trusted publication.
  A separate main-only notification job has actions-read/issues-write, never registry
  credentials or image execution; it mentions the owner in a deduplicated failure issue.

Never disable TLS verification, accept unsigned rootfs/packages, enable weak
signatures, install local host packages/emulation, or expose host homes/sockets/secrets
to running images. Rootfs extraction belongs to Docker, not the host.
The user approved CI emulation on 2026-12-29. Only isolated trusted GitHub build
runners may register emulators using the immutable action/helper image in the
workflow. The privileged binfmt helper is the sole setup exception; image builds/
smoke tests never run privileged. No local host emulation installation.
Record native/emulated execution in provenance; emulated CI is not native
hardware acceptance. Signatures, TLS and runtime sandbox policy remain unchanged.
Rootfs basenames may contain literal systemd `\xHH` escapes; preserve those bytes,
never decode them. Traversal, control bytes and escaped directory components fail.
Do not publish from PRs. Pin actions and consumer references to immutable IDs.
The approved BuildKit compatibility exception is pacman's
`--disable-sandbox-filesystem` during image construction only. Never persist
sandbox-disabling directives or disable signatures/syscall filtering. Runtime
smoke tests use normal sandbox settings.
No GHCR token in image builds/tests. Updating the upstream key needs explicit review.
Publication wraps unchanged signed child digests in annotated OCI indexes, including
Docker-format children. Use Buildx dry-run and checksum-pinned regctl only in the
trusted publication job; verify the uploaded index digest against submitted bytes.
Architecture matrix failures must not cancel other builds. Publish only complete
tested base/base-devel architecture pairs. Monthly aliases may be partial and
mutable; manual backfills are add-only unless explicitly refreshed. Preserve
existing platforms on failures, serialize publication, sign immutable revisions
before moving aliases, and never move newer latest tags for historical backfills.
Both neutral archlinux and ARM-only archlinuxarm packages require public visibility.

Validation: `python3 -m unittest discover -s tests -v`, shell `bash -n`, and
`python3 scripts/fetch.py --help`. Native tests require the selected native Linux
host, Docker, GnuPG and Python 3.11+:
`scripts/build.sh OUTPUT_DIRECTORY [x86_64|aarch64|armv7h|riscv64|powerpc64le]`.
For emulated CI, set `BUILD_EXECUTION=emulated` only on an already configured
isolated x86_64 runner; local scripts never install emulators.
This downloads a large rootfs and rolling packages. Never claim reproducible
image bytes, Snapdragon hardware acceptance or successful publication from mocks.
Record skipped native checks and public-registry visibility requirements.
Keep this file and `SPEC.md` current when workflows/security policy change.
