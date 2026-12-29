# Arch-family Docker images

Generic containers built from a signature-verified
[official Arch Linux bootstrap](https://archlinux.org/download/) or
[Arch Linux ARM root filesystem](https://archlinuxarm.org/about/downloads), or
individually authenticated RISC-V/ArchPOWER packages.
No third-party base image or device-specific kernel. AMD64/ARM64 CI runs natively;
ARMv7/RISC-V/PPC64LE CI uses QEMU; an optional native ARMv7 runner is available.

These are **project-maintained images**, not Docker Official Images or
containers maintained by Arch Linux ARM.

| Architecture | Docker platform | Distribution | Status |
| --- | --- | --- | --- |
| x86_64 | linux/amd64 | Arch Linux | Enabled; both variants passed local native tests |
| aarch64 | linux/arm64 | Arch Linux ARM | Enabled |
| armv7h | linux/arm/v7 | Arch Linux ARM | Blocked: QEMU syscall sandbox; hosted ARM64 lacks ARM32 compatibility |
| riscv64 | linux/riscv64 | Arch Linux RISC-V | Both variants passed real emulated CI |
| powerpc64le | linux/ppc64le | Arch POWER | Signed-package adapter; emulated acceptance pending |

The goal is all five platforms. `architectures=all` accounts for **every target**:
unavailable targets fail independently with a reason, rather than being omitted.
The catalog does **not** imply that all five platforms have passed real builds.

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
For AMD64, the separately approved official Arch release-signing key is
`3E80CA1A8B89F69CBA57D98A76A5EF9054449A5C`, published on
[Arch's download page](https://archlinux.org/download/).
The Zstandard bootstrap is verified and safely repacked without host extraction.
RISC-V pins Felix Yan's `B5971F2C5C10A9A08C60030F786C63F330D7CB92`;
ArchPOWER pins Alexander Baldeck's `D201F92AE42528456537C3F9B96775F34689694C`.
Both were explicitly approved on 2026-12-29. Their rootfs is assembled from signed
packages, not an existing third-party image, unsigned rootfs or converted ISO.
Repository databases only locate candidates; signatures and signed package
metadata establish trust. Pacman enforces dependency versions inside Docker.
ArchPOWER additionally pins the explicitly approved renewed Baldeck key
`8D3D6CE8D4F0625F4D7109022205B7A06C2656A3` and Techflash key
`DE9D1B4851C66CCD9994459CFBB374D5D026D9DA`; other identities are not accepted.
The build records exact upstream digests and source URLs in
`/usr/share/arch-docker-images/provenance.json`.

Package signatures are required. AMD64 uses Arch's packaged `archlinux` keyring.
On ARM, the reviewed upstream build-system key is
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

Native builds require the selected architecture's Linux host, Docker,
GnuPG and Python 3.11+. AMD64 and signed-package decoding require Zstandard.
Local scripts perform no host package installation or emulation setup.
Only isolated GitHub build jobs register a checksum-addressed QEMU
helper, with an immutable setup action. Emulated checks are not native hardware
acceptance; signatures and normal runtime sandbox settings remain required.

```sh
python3 -m unittest discover -s tests -v
scripts/build.sh /path/to/NEW-output-directory
# On a native x86_64 host:
scripts/build.sh /path/to/another-NEW-output-directory x86_64
# On a native armv7l host:
scripts/build.sh /path/to/armv7-NEW-output-directory armv7h
```

The native build downloads a rootfs (roughly 128 MB for AMD64, 800 MB for ARM64)
plus updates, needs several GB
of free disk, and exports both tested images. Smoke tests install signed
dependencies and build a tiny fixture inside disposable containers.
The default architecture remains aarch64; specify x86_64 on an AMD64 host.

Validation on 2026-12-29: 61 offline tests, shell syntax and workflow YAML parsing
passed after adding the signed-package adapters. Both AMD64 variants previously
passed a real local native build, signed dependency
installation, non-root fixture build and unsigned-package rejection, and the
exported artifact checksums/metadata verified. Validation run
[52543735106](https://github.com/merlos/arch-docker-images/actions/runs/52543735106)
passed updated AMD64/ARM64 native and RISC-V emulated builds, both variants and
their runtime smoke tests. ARMv7 failed pacman's syscall sandbox under QEMU;
PPC64LE failed repository downloads. Follow-up changes identify the project in
HTTP requests, support Zstandard databases, and trial native ARM32 on ARM64.
Those changes need fresh acceptance. The ARM32 trial in run 52546117045 failed
with `exec format error`; hosted ARM64 is not a native ARMv7 replacement.
No new GHCR publication or live failure
issue was performed. The separate validation-branch workflow has read-only
permissions and never publishes images.

## Publication and maintenance

Pushes to `main`, manual Actions dispatches and monthly scheduled runs perform verification, native/emulated builds and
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

A separate notification job creates a GitHub issue mentioning `@merlos` whenever
selected architectures fail, are unavailable or do not run, or preparation/
publication fails. It includes per-architecture reasons, the run attempt link,
publication status and a same-month backfill command. An attempt creates at most
one issue. Set `ARCH_IMAGES_NOTIFY_USER` to another GitHub username if desired;
email/push delivery follows that account's GitHub notification settings.
Notification failure is visible and cannot block publication.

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
Without that variable, ARMv7 builds and tests under QEMU on a hosted AMD64 runner,
including when explicitly requested. Never expose a persistent secret-bearing host
or run PR builds on that runner.

**Pending acceptance (2026-12-29):** PPC64LE has a reviewed signed-package
bootstrap adapter, avoiding ISO conversion. Its server rejected Python's default
User-Agent on both local and hosted networks; an identifying project agent works
locally, and its Zstandard databases are now supported. Fresh hosted tests are needed.
The `filesystem` package uses the legacy Baldeck identity; its renewed, unexpired
key and the Techflash package key were subsequently reviewed and explicitly
approved. They are now pinned separately; fresh PPC64LE acceptance is still needed.
ARMv7's QEMU syscall-sandbox failure is not bypassed. The hosted ARM64 native
ARM32 trial also failed, without registering emulators. A compatible native
runner or a separately implemented full-system VM is required for ARMv7 acceptance.
Never substitute unsigned inputs to make a release appear complete.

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
