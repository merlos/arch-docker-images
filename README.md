# Arch Linux ARM Docker images

Generic **linux/arm64** containers built from a signature-verified
[official Arch Linux ARM root filesystem](https://archlinuxarm.org/about/downloads).
No third-party base image, cross-emulation or device-specific kernel.

These are **project-maintained images**, not Docker Official Images or
containers maintained by Arch Linux ARM.

## Images

| Image | Contents |
| --- | --- |
| `ghcr.io/merlos/archlinuxarm:base` | Upgraded rootfs foundation |
| `ghcr.io/merlos/archlinuxarm:base-devel` | Foundation plus `base-devel` and Python |

Publication also creates `base-<commit>-<run>-<attempt>` and
`base-devel-<commit>-<run>-<attempt>` tags. Use the published digest rather than a
mutable convenience tag for CI:

```sh
docker run --rm -it --platform linux/arm64 \
  ghcr.io/merlos/archlinuxarm:base-devel bash
```

Root startup initializes per-container package trust. Non-root startup does not;
start as root once before using an image exclusively as a non-root user.
No full system upgrade runs implicitly at startup. For package installation,
perform a full upgrade:

```sh
pacman -Syu --noconfirm --needed YOUR_PACKAGE
```

Build packages as a non-root user, never on the host or in a credential-bearing
container. Do not mount your home, Docker socket or signing/deployment secrets.
An image alone is not a security sandbox for hostile recipes.

## Trust and verification

The vendored upstream key is pinned to
`68B3537F39A313B3E574D06777193F152BDBE6A6`, published on upstream's
[package-signing page](https://archlinuxarm.org/about/package-signing).
Rootfs signatures are verified before Docker extracts anything.
The build records exact upstream digests and source URLs in
`/usr/share/arch-docker-images/provenance.json`.

Package signatures are required. The reviewed upstream build-system key is
locally certified directly; historical SHA-1 third-party certifications are
not enabled. Upstream databases remain optional-signature because they are unsigned.
Local certification private keys are removed from exported images.

During image construction only, pacman uses `--disable-sandbox-filesystem`
because BuildKit prevents applying its Landlock downloader ruleset. Signature
verification and syscall filtering stay enabled. This option is not persisted
in the image configuration; runtime smoke tests use normal sandbox settings.

Published image digests have GitHub Actions keyless signatures and provenance.
With Cosign installed, replace `sha256:...` with the published digest:

```sh
cosign verify \
  --certificate-identity 'https://github.com/merlos/arch-docker-images/.github/workflows/publish.yml@refs/heads/main' \
  --certificate-oidc-issuer 'https://token.actions.githubusercontent.com' \
  ghcr.io/merlos/archlinuxarm@sha256:...
```

The same keyless mechanism signs a SLSA v1 in-toto provenance statement containing
the upstream rootfs verification record and tested image digests.
Rootfs sanitization removes certification/SSH secrets, locks passwords and clears
machine identity **before** Docker ADD, including from lower image layers.
Archive verification does not imply reproducible image bytes: upstream rootfs
URLs and package repositories roll forward.

## Build and test

Requires a native **aarch64 Linux** host, Docker, GnuPG and Python 3.11+.
No host package installation or emulation setup is performed.

```sh
python3 -m unittest discover -s tests -v
scripts/build.sh /path/to/NEW-output-directory
```

The native build downloads a roughly 800 MB rootfs plus updates, needs several GB
of free disk, and exports both tested images. Smoke tests install signed
dependencies and build a tiny fixture inside disposable containers.
On x86_64, offline tests run but native builds deliberately refuse.

## Publication and maintenance

Pushes to `main` and manual Actions dispatches run verification, native build and
tests before a separate GHCR publication job. Pull requests run offline tests
only. No registry token is provided to image builds or tests.
Review rootfs/key updates and workflow changes before merging.

**First publication:** GitHub may initially create the GHCR package as private.
Set the `archlinuxarm` package's visibility to **Public** in GitHub package
settings. The workflow checks anonymous manifest access and fails that final
check until public visibility is established. Re-running must not overwrite
an existing immutable tag.

This image should run on compatible 64-bit ARM Linux, including Snapdragon
hardware with a functioning host kernel and container runtime. It supplies no
GPU/Wi-Fi firmware, bootloader or kernel. Snapdragon hardware acceptance is
separate from native ARM CI.

See [SPEC.md](SPEC.md) for the security and publication contract.

The build tooling is MIT licensed. Software inside the images retains its
upstream licenses; the tooling's license does not relicense the distribution.
