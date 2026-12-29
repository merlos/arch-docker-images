#!/usr/bin/env python3
"""Reviewed target catalog and secret-free workflow planning."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re

FINGERPRINT = "68B3537F39A313B3E574D06777193F152BDBE6A6"
MIRROR = "https://ca.us.mirror.archlinuxarm.org"
TARGETS = {
    "x86_64": {
        "platform": "linux/amd64", "distribution": "Arch Linux",
        "host": "x86_64", "carch": "x86_64", "runner": "ubuntu-24.04",
        "rootfs_url": "https://fastly.mirror.pkgbuild.com/iso/latest/archlinux-bootstrap-x86_64.tar.zst",
        "fingerprint": "3E80CA1A8B89F69CBA57D98A76A5EF9054449A5C",
        "key": "keys/archlinux.asc", "archive_prefix": "root.x86_64",
        "package_keyring": "archlinux",
    },
    "aarch64": {
        "platform": "linux/arm64", "distribution": "Arch Linux ARM",
        "host": "aarch64", "carch": "aarch64", "runner": "ubuntu-24.04-arm",
        "rootfs_url": MIRROR + "/os/ArchLinuxARM-aarch64-latest.tar.gz",
        "fingerprint": FINGERPRINT, "key": "keys/archlinuxarm.asc",
    },
    "armv7h": {
        "platform": "linux/arm/v7", "distribution": "Arch Linux ARM",
        "host": "armv7l", "carch": "armv7h",
        "emulator": "arm",
        "runner": ["self-hosted", "Linux", "arch-images-armv7"],
        "rootfs_url": MIRROR + "/os/ArchLinuxARM-armv7-latest.tar.gz",
        "fingerprint": FINGERPRINT, "key": "keys/archlinuxarm.asc",
    },
    "riscv64": {
        "platform": "linux/riscv64", "distribution": "Arch Linux RISC-V",
        "host": "riscv64", "carch": "riscv64", "runner": "ubuntu-24.04",
        "emulator": "riscv64", "bootstrap": "signed-packages",
        "fingerprint": "B5971F2C5C10A9A08C60030F786C63F330D7CB92",
        "key": "keys/archriscv.asc",
        "repositories": [
            ["core", "https://riscv.mirror.pkgbuild.com/repo/core"],
            ["extra", "https://riscv.mirror.pkgbuild.com/repo/extra"],
        ],
    },
    "powerpc64le": {
        "platform": "linux/ppc64le", "distribution": "Arch POWER",
        "host": "ppc64le", "carch": "powerpc64le", "runner": "ubuntu-24.04",
        "emulator": "ppc64le", "bootstrap": "signed-packages",
        "fingerprint": "D201F92AE42528456537C3F9B96775F34689694C",
        "key": "keys/archpower.asc",
        "additional_keys": [
            ["8D3D6CE8D4F0625F4D7109022205B7A06C2656A3", "keys/archpower-legacy.asc"],
            ["DE9D1B4851C66CCD9994459CFBB374D5D026D9DA", "keys/archpower-techflash.asc"],
        ],
        "repositories": [
            ["base-any", "https://repo.archlinuxpower.org/base/any"],
            ["base", "https://repo.archlinuxpower.org/base/powerpc64le"],
        ],
    },
}
# ARMv7 metadata remains available to the archived experimental tooling and to
# preserve existing registry platforms, but is not a selectable release target.
ACTIVE_TARGETS = tuple(name for name in TARGETS if name != "armv7h")


def target(architecture):
    value = TARGETS[architecture]
    if "blocked" in value:
        raise RuntimeError(f"{architecture} is gated: {value['blocked']}")
    return value


def signing_keys(selected):
    return [(selected["fingerprint"], selected["key"]), *selected.get("additional_keys", [])]


def release_month(value):
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", value) or value.startswith("0000-"):
        raise ValueError("release month must be YYYY-MM")
    return value


def plan(selection, month, refresh=False):
    # "all" means the active catalog. Unsupported targets are explicit failed
    # hosted-runner legs, not silently omitted or queued on nonexistent hardware.
    names = list(ACTIVE_TARGETS) if selection == "all" else [name.strip() for name in selection.split(",")]
    if not names or len(names) != len(set(names)):
        raise ValueError("select unique architecture names or all")
    matrix = []
    for name in names:
        if name not in TARGETS:
            raise ValueError(f"unknown architecture: {name}")
        if name not in ACTIVE_TARGETS:
            raise ValueError(f"{name} is deferred; see docs/armv7-attempts.md")
        value = TARGETS[name]
        blocked = value.get("blocked", "")
        emulated = bool(value.get("emulator"))
        matrix.append({"architecture": name,
                       "runner": "ubuntu-24.04" if blocked or emulated else value["runner"],
                       "execution": "emulated" if emulated else "native",
                       "emulator": value.get("emulator", ""),
                       "blocked": blocked})
    return {
        "matrix": {"include": matrix},
        "month": release_month(month or datetime.now(timezone.utc).strftime("%Y-%m")),
        "refresh": str(refresh).lower(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--architectures", default="all")
    parser.add_argument("--month", default="")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args()
    value = plan(args.architectures, args.month, args.refresh)
    if args.github_output:
        with args.github_output.open("a") as output:
            for key, item in value.items():
                output.write(f"{key}={json.dumps(item) if isinstance(item, dict) else item}\n")
    else:
        print(json.dumps(value, indent=2))


if __name__ == "__main__":
    main()
