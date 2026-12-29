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
        "blocked": "Official bootstrap signer and package keyring require explicit review.",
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
        "runner": ["self-hosted", "Linux", "arch-images-armv7"],
        "rootfs_url": MIRROR + "/os/ArchLinuxARM-armv7-latest.tar.gz",
        "fingerprint": FINGERPRINT, "key": "keys/archlinuxarm.asc",
    },
    "riscv64": {
        "platform": "linux/riscv64", "distribution": "Arch Linux RISC-V",
        "blocked": "No reviewed signed rootfs; native runner and package trust also required.",
    },
    "powerpc64le": {
        "platform": "linux/ppc64le", "distribution": "Arch POWER",
        "blocked": "Signed ISO-to-rootfs adapter, signer review and native runner required.",
    },
}


def target(architecture):
    value = TARGETS[architecture]
    if "blocked" in value:
        raise RuntimeError(f"{architecture} is gated: {value['blocked']}")
    return value


def release_month(value):
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", value) or value.startswith("0000-"):
        raise ValueError("release month must be YYYY-MM")
    return value


def plan(selection, month, refresh=False, enable_armv7=False):
    enabled = [name for name, value in TARGETS.items()
               if "blocked" not in value and (name != "armv7h" or enable_armv7)]
    names = enabled if selection == "all" else [name.strip() for name in selection.split(",")]
    if not names or len(names) != len(set(names)):
        raise ValueError("select unique architecture names or all")
    matrix = []
    for name in names:
        value = target(name)
        matrix.append({"architecture": name, "runner": value["runner"]})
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
    parser.add_argument("--enable-armv7", action="store_true",
                        help="include the opt-in native ARMv7 runner in all")
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args()
    value = plan(args.architectures, args.month, args.refresh, args.enable_armv7)
    if args.github_output:
        with args.github_output.open("a") as output:
            for key, item in value.items():
                output.write(f"{key}={json.dumps(item) if isinstance(item, dict) else item}\n")
    else:
        print(json.dumps(value, indent=2))


if __name__ == "__main__":
    main()
