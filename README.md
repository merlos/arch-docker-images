# Arch-family Docker images

Generic native containers built from a signature-verified
[official Arch Linux ARM root filesystem](https://archlinuxarm.org/about/downloads).
No third-party base image, cross-emulation or device-specific kernel.

These are **project-maintained images**, not Docker Official Images or
containers maintained by Arch Linux ARM.

| Architecture | Docker platform | Distribution | Status |
| --- | --- | --- | --- |
| x86_64 | linux/amd64 | Arch Linux | Gated pending signing/bootstrap review |
| aarch64 | linux/arm64 | Arch Linux ARM | Enabled |
| armv7h | linux/arm/v7 | Arch Linux ARM | Opt-in native runner |
| riscv64 | linux/riscv64 | Arch Linux RISC-V | Gated pending signed bootstrap/trust review |
| powerpc64le | linux/ppc64le | Arch POWER | Gated pending signed ISO adapter/trust review |

The catalog does **not** imply that all five platforms are already supported.

## Images

| Image | Contents |
| --- | --- |
| `ghcr.io/merlos/archlinux:base` | Upgraded rootfs foundation |
| `ghcr.io/merlos/archlinux:base-devel` | Foundation plus `base-devel` and Python |

The existing `ghcr.io/merlos/archlinuxarm` location is maintained as an ARM-only
compatibility package with the same tag scheme.

Publication also creates `base-<commit>-<run>-<attempt>` and
`base-devel-<commit>-<run>-<attempt>` tags. Use the published digest rather than a
mutable convenience tag for CI:

```sh
docker run --rm -it --platform linux/arm64 \
  ghcr.io/merlos/archlinux:base-devel bash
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

## Build an Arch Linux ARM package on GitHub

The `base-devel` image can provide a native, disposable package builder on
GitHub's ARM runner. These images are used for package builds by
[caur.merlos.org](https://caur.merlos.org/).

The following workflow expects a `PKGBUILD` at the repository root. Replace the
example image digest with a published `base-devel` digest:

```yaml
name: Build Arch Linux ARM package

on:
  push:
  workflow_dispatch:

permissions:
  contents: read

jobs:
  package:
    runs-on: ubuntu-24.04-arm
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683 # v4.2.2
        with:
          persist-credentials: false

      - name: Build aarch64 package
        env:
          IMAGE: ghcr.io/merlos/archlinuxarm@sha256:REPLACE_WITH_BASE_DEVEL_DIGEST
        run: |
          mkdir -p "$RUNNER_TEMP/packages"
          docker run --rm --platform linux/arm64 \
            --cap-drop=ALL \
            --cap-add=CHOWN --cap-add=SETUID --cap-add=SETGID \
            --cap-add=DAC_OVERRIDE --cap-add=FOWNER \
            --pids-limit=512 --memory=6g --cpus=2 \
            --mount "type=bind,src=$GITHUB_WORKSPACE,dst=/src,readonly" \
            --mount "type=bind,src=$RUNNER_TEMP/packages,dst=/out" \
            "$IMAGE" bash -euc '
              pacman -Syu --noconfirm --needed git sudo
              useradd --create-home builder
              printf "builder ALL=(root) NOPASSWD: /usr/bin/pacman\n" \
                > /etc/sudoers.d/makepkg
              chmod 0440 /etc/sudoers.d/makepkg
              install -d -o builder -g builder /build
              cp -a /src/. /build/
              chown -R builder:builder /build
              runuser -u builder -- bash -c \
                "cd /build && makepkg --syncdeps --noconfirm --cleanbuild"
              shopt -s nullglob
              packages=(/build/*.pkg.tar.*)
              ((${#packages[@]})) || {
                echo "makepkg produced no package archive" >&2
                exit 1
              }
              cp -- "${packages[@]}" /out/
            '

      - name: Upload package
        uses: actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02 # v4.6.2
        with:
          name: archlinuxarm-package
          path: ${{ runner.temp }}/packages/*.pkg.tar.*
          if-no-files-found: error
```

The ARM runner executes `makepkg` natively; no QEMU or cross-compilation is
involved. Review every `PKGBUILD` before running it, especially for pull
requests from forks. The workflow deliberately keeps Git credentials and other
secrets out of the build container.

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

Requires the selected native **aarch64 or ARMv7 Linux** host, Docker, GnuPG and Python 3.11+.
No host package installation or emulation setup is performed.

```sh
python3 -m unittest discover -s tests -v
scripts/build.sh /path/to/NEW-output-directory
# On a native armv7l host:
scripts/build.sh /path/to/another-NEW-output-directory armv7h
```

The native build downloads a roughly 800 MB rootfs plus updates, needs several GB
of free disk, and exports both tested images. Smoke tests install signed
dependencies and build a tiny fixture inside disposable containers.
On x86_64, offline tests run but native builds deliberately refuse.

## Publication and maintenance

Pushes to `main`, manual Actions dispatches and monthly scheduled runs perform verification, native build and
tests before a separate GHCR publication job. Pull requests run offline tests
only. No registry token is provided to image builds or tests.
Review rootfs/key updates and workflow changes before merging.

### Monthly partial releases and backfills

The schedule runs on the first day of each month at **06:17 UTC** (GitHub may
delay it). Monthly tags are:

- `2026-03` and `base-2026-03`: base image index.
- `base-devel-2026-03`: base-devel image index.

Each architecture builds independently (`fail-fast: false`). Successful complete
base/base-devel pairs are published even when another architecture fails.
The workflow remains visibly failed for a failed build; its publication job can
still succeed. No successful pairs means no new release.

Monthly tags are mutable, additive release buckets backed by signed immutable
`base-<commit>-<run>-<attempt>` and `base-devel-<commit>-<run>-<attempt>` revisions.
Consumers requiring a frozen release should pin the digest.

To add missing platforms, dispatch **Build and publish Arch images** from `main`:

```sh
gh workflow run publish.yml --ref main \
  -f architectures=armv7h \
  -f release_month=2026-03 \
  -f refresh=false
```

This preserves March's existing platform digests and adds successful missing
ones. Set `refresh=true` only to replace already-present architectures too.
Pushes/scheduled builds refresh successful architectures in their current month;
failed architectures never remove previously published platforms.
Backfilling an older month does not roll `base`/`base-devel` backwards.
A March backfill built in April uses April's available rolling packages, not a
historical March repository snapshot. Summaries show included and missing platforms.
Aliases cannot move atomically; use immutable revision tags for a consistent pair.
If alias updates were interrupted, retry the relevant complete architecture pairs
with a new run/attempt; immutable tags are never overwritten.

**ARMv7 runner:** provision an isolated native `armv7l` Linux runner with Docker,
GnuPG and Python 3.11+, labeled `self-hosted`, `Linux`, `arch-images-armv7`.
Set repository variable `ARCH_IMAGES_ARMV7_ENABLED=true` to include it in `all`.
Without that variable, default builds use aarch64 only; explicitly requesting
`armv7h` still selects its runner. Never expose a persistent secret-bearing host
or run PR builds on that runner.

**First publication:** GitHub may initially create the GHCR packages as private.
Set both `archlinux` and `archlinuxarm` package visibility to **Public** in GitHub package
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
