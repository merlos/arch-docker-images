# Agent instructions

This standalone project builds generic native Arch-family container images from
signed upstream root filesystems. Read `SPEC.md`. aarch64 is enabled; armv7h uses
an opt-in native runner. x86_64, riscv64 and powerpc64le are cataloged but gated
pending bootstrap/trust review; never enable them by accepting unsigned inputs.

- `Dockerfile`: `base` and `base-devel` targets, never a third-party base image.
- `keys/`: reviewed public upstream signing key; fingerprint in `SPEC.md`.
- `scripts/`: bounded HTTPS download/verification, native builds and smoke tests.
- `tests/`: offline unit/workflow contracts; never execute recipes on the host.
- `.github/workflows/publish.yml`: read-only build/tests; separate trusted publication.

Never disable TLS verification, accept unsigned rootfs/packages, enable weak
signatures, install host packages/emulation, or expose host homes/sockets/secrets
to running images. Rootfs extraction belongs to Docker, not the host.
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
`scripts/build.sh OUTPUT_DIRECTORY [aarch64|armv7h]`.
This downloads a large rootfs and rolling packages. Never claim reproducible
image bytes, Snapdragon hardware acceptance or successful publication from mocks.
Record skipped native checks and public-registry visibility requirements.
Keep this file and `SPEC.md` current when workflows/security policy change.
