#!/usr/bin/env python3
"""Strict secret-free handoff from build jobs to publication."""
import hashlib
import json
from pathlib import Path
import re
import sys
from architectures import target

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
    architecture = value.get("architecture", "aarch64")
    selected = target(architecture)
    if (value["schema_version"] != 1 or value["platform"] != selected["platform"]
            or value["signer_primary_fingerprint"] != selected["fingerprint"]):
        raise RuntimeError("invalid rootfs provenance identity")
    if "architecture" in value:
        if (value["distribution"] != selected["distribution"]
                or value["rootfs_url"] != selected["rootfs_url"]
                or value["signature_url"] != selected["rootfs_url"] + ".sig"):
            raise RuntimeError("invalid upstream provenance source")
    for field in ("rootfs_sha256", "signature_sha256", "public_key_sha256", "sanitized_rootfs_sha256"):
        if not re.fullmatch(r"[a-f0-9]{64}", value[field]):
            raise RuntimeError("invalid rootfs provenance digest")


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
