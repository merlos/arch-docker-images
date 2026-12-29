#!/usr/bin/env python3
"""Strict secret-free handoff from build jobs to publication."""
import hashlib
import json
from pathlib import Path
import re
import sys
from architectures import FINGERPRINT, MIRROR, signing_keys, target

FILES = ("base.tar.gz", "base.id", "base-devel.tar.gz", "base-devel.id", "provenance.json")


def digest(path):
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("artifact must be a regular file")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_metadata(directory):
    for variant in ("base", "base-devel"):
        if not re.fullmatch(r"sha256:[a-f0-9]{64}\n", (directory / f"{variant}.id").read_text()):
            raise RuntimeError("invalid exported image ID")
    value = json.loads((directory / "provenance.json").read_text())
    if value.get("execution_mode", "native") not in ("native", "emulated"):
        raise RuntimeError("invalid build execution mode")
    architecture = value.get("architecture", "aarch64")
    selected = target(architecture)
    if value.get("execution_mode") == "emulated" and not selected.get("emulator"):
        raise RuntimeError("unreviewed emulated architecture")
    if architecture == "armv7h" and value.get("execution_mode") == "emulated" and "emulation" not in value:
        raise RuntimeError("ARMv7 emulation requires full-system provenance")
    if "emulation" in value:
        if architecture != "armv7h" or value.get("execution_mode") != "emulated":
            raise RuntimeError("mislabeled full-system execution")
        check_emulation(value["emulation"])
    expected_schema = 2 if selected.get("bootstrap") == "signed-packages" else 1
    if (value["schema_version"] != expected_schema or value["platform"] != selected["platform"]
            or value["signer_primary_fingerprint"] != selected["fingerprint"]):
        raise RuntimeError("invalid rootfs provenance identity")
    if expected_schema == 2:
        check_packages(value, selected)
    elif "architecture" in value:
        if (value["distribution"] != selected["distribution"]
                or value["rootfs_url"] != selected["rootfs_url"]
                or value["signature_url"] != selected["rootfs_url"] + ".sig"):
            raise RuntimeError("invalid upstream provenance source")
    fields = ["public_key_sha256", "sanitized_rootfs_sha256"]
    if expected_schema == 1:
        fields += ["rootfs_sha256", "signature_sha256"]
    for field in fields:
        if not re.fullmatch(r"[a-f0-9]{64}", value[field]):
            raise RuntimeError("invalid rootfs provenance digest")


def check_packages(value, selected):
    if (value.get("bootstrap_method") != "signed-packages"
            or value.get("distribution") != selected["distribution"]):
        raise RuntimeError("invalid package bootstrap method")
    packages = value.get("packages")
    if not isinstance(packages, list) or not 1 <= len(packages) <= 512:
        raise RuntimeError("invalid bootstrap package inventory")
    names = set()
    approved = [identity for identity, _ in signing_keys(selected)]
    if value.get("approved_signers") != approved:
        raise RuntimeError("invalid approved package signer inventory")
    for package in packages:
        name, url = package.get("name", ""), package.get("url", "")
        filename = url.rsplit("/", 1)[-1]
        if (not re.fullmatch(r"[a-zA-Z0-9@_+.-]+", name) or name in names
                or not any(url == base + "/" + filename for _, base in selected["repositories"])
                or not re.fullmatch(r"[a-zA-Z0-9@_+.:-]+\.pkg\.tar\.zst", filename)
                or package.get("signature_url") != url + ".sig"
                or package.get("signer_primary_fingerprint") not in approved
                or type(package.get("bytes")) is not int or not 0 < package["bytes"] <= 512 * 1024**2):
            raise RuntimeError("invalid bootstrap package source/identity")
        names.add(name)
        for field in ("sha256", "signature_sha256"):
            if not re.fullmatch(r"[a-f0-9]{64}", package.get(field, "")):
                raise RuntimeError("invalid bootstrap package digest")
    if not {"base", "pacman", "gnupg"} <= names:
        raise RuntimeError("incomplete bootstrap package inventory")


def check_emulation(value):
    if (value.get("kind") != "system" or value.get("machine") != "virt"
            or value.get("cpu") != "cortex-a15"
            or not isinstance(value.get("qemu_version"), str)
            or not 1 <= len(value["qemu_version"]) <= 1024):
        raise RuntimeError("invalid full-system emulator provenance")
    packages = value.get("kernel_packages", [])
    if (len(packages) != 2
            or {p.get("name") for p in packages} != {"linux-armv7", "mkinitcpio-busybox"}):
        raise RuntimeError("invalid VM boot package inventory")
    for package in packages:
        filename = package.get("url", "").rsplit("/", 1)[-1]
        if (not re.fullmatch(r"[a-zA-Z0-9@_+.:-]+\.pkg\.tar\.(xz|zst)", filename)
                or package["url"] != MIRROR + "/armv7h/core/" + filename
                or package.get("signature_url") != package["url"] + ".sig"
                or package.get("signer_primary_fingerprint") != FINGERPRINT):
            raise RuntimeError("invalid VM boot package signer/source")
        for field in ("sha256", "signature_sha256", "sanitized_sha256"):
            if not re.fullmatch(r"[a-f0-9]{64}", package.get(field, "")):
                raise RuntimeError("invalid VM boot digest")
    for field, architecture in (("runner_rootfs", "x86_64"), ("guest_rootfs", "armv7h")):
        record = value.get(field, {})
        selected = target(architecture)
        if (record.get("architecture") != architecture
                or record.get("rootfs_url") != selected["rootfs_url"]
                or record.get("signature_url") != selected["rootfs_url"] + ".sig"
                or record.get("signer_primary_fingerprint") != selected["fingerprint"]):
            raise RuntimeError("invalid VM runner rootfs identity/source")
        for name in ("rootfs_sha256", "signature_sha256", "sanitized_rootfs_sha256"):
            if not re.fullmatch(r"[a-f0-9]{64}", record.get(name, "")):
                raise RuntimeError("invalid VM runner rootfs digest")


def main():
    operation, path = sys.argv[1:]
    directory = Path(path)
    checksums = {name: digest(directory / name) for name in FILES}
    check_metadata(directory)
    manifest = directory / "checksums.json"
    if operation == "create":
        manifest.write_text(json.dumps(checksums, sort_keys=True, indent=2) + "\n")
    elif operation == "verify":
        if manifest.is_symlink() or not manifest.is_file() or json.loads(manifest.read_text()) != checksums:
            raise RuntimeError("artifact checksum manifest mismatch")
    else:
        raise RuntimeError("unknown artifact operation")


if __name__ == "__main__":
    main()
