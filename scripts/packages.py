#!/usr/bin/env python3
"""Seed a scratch rootfs from individually authenticated packages, never an image."""
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil
import tarfile
import tempfile
from architectures import target
from fetch import (ROOT, MAX_DOWNLOAD, MAX_EXPANDED, MAX_ENTRIES, download, gpg,
                   normalized, sanitize, upstream_archive, validate_key_records,
                   validate_signature_status)

MAX_PACKAGES = 512
METADATA = {".PKGINFO", ".BUILDINFO", ".MTREE", ".INSTALL"}


def dependency_name(value):
    name = re.split(r"[<>=]", value, maxsplit=1)[0]
    if not re.fullmatch(r"[a-zA-Z0-9@_+.-]+", name):
        raise RuntimeError("invalid package dependency")
    return name


def read_database(path, base):
    """Unsigned DBs are discovery hints only; trust comes from signed PKGINFO."""
    result = []
    expanded = count = 0
    with tarfile.open(path, "r|gz") as archive:
        for member in archive:
            count += 1
            expanded += member.size
            normalized(member.name)
            if count > MAX_ENTRIES or expanded > 128 * 1024**2:
                raise RuntimeError("package database exceeds limits")
            if not member.name.endswith("/desc"):
                continue
            if not member.isfile() or member.size > 1024 * 1024:
                raise RuntimeError("invalid package database record")
            fields, section = {}, None
            for line in archive.extractfile(member).read().decode().splitlines():
                if line.startswith("%") and line.endswith("%"):
                    section = line.strip("%")
                    if section in fields:
                        raise RuntimeError("duplicate database field")
                    fields[section] = []
                elif line and section:
                    fields[section].append(line)
            name = fields.get("NAME", [])
            filename = fields.get("FILENAME", [])
            if (len(name) != 1 or len(filename) != 1
                    or not re.fullmatch(r"[a-zA-Z0-9@_+.-]+", name[0])
                    or not re.fullmatch(r"[a-zA-Z0-9@_+.:-]+\.pkg\.tar\.zst", filename[0])):
                raise RuntimeError("invalid package database name/filename")
            result.append({"name": name[0], "url": base + "/" + filename[0],
                           "provides": fields.get("PROVIDES", [])})
    return result


def package_info(path, expected, carch):
    info = None
    count = expanded = 0
    with upstream_archive(path) as archive:
        for member in archive:
            count += 1
            expanded += member.size
            if (count > MAX_ENTRIES or expanded > MAX_EXPANDED
                    or not 0 <= member.size <= 2 * 1024**3):
                raise RuntimeError("package expansion exceeds limits")
            name = normalized(member.name)
            if name == ".PKGINFO":
                if info is not None or not member.isfile() or member.size > 1024 * 1024:
                    raise RuntimeError("invalid signed package metadata")
                info = {}
                for line in archive.extractfile(member).read().decode().splitlines():
                    if line and not line.startswith("#"):
                        key, separator, value = line.partition(" = ")
                        if not separator:
                            raise RuntimeError("invalid signed package metadata field")
                        info.setdefault(key, []).append(value)
    if (not info or info.get("pkgname") != [expected]
            or info.get("arch") not in ([carch], ["any"])
            or len(info.get("pkgver", [])) != 1):
        raise RuntimeError("signed package identity/architecture mismatch")
    return info


def resolve(request, catalog):
    name = dependency_name(request)
    for entry in catalog:
        if entry["name"] == name:
            return entry
    for entry in catalog:
        if any(dependency_name(p) == name for p in entry["provides"]):
            return entry
    raise RuntimeError("no bootstrap package candidate for " + request)


def assemble(paths, destination, staging):
    """Merge tar members as bytes, not host files. Sanitize before Docker ADD."""
    seen, count, expanded = {}, 0, 0
    combined = staging / "combined.tar.gz"
    with gzip.open(combined, "xb", compresslevel=1) as raw:
        with tarfile.open(fileobj=raw, mode="w|") as output:
            for path in paths:
                with upstream_archive(path) as archive:
                    for member in archive:
                        count += 1
                        expanded += member.size
                        if (count > MAX_ENTRIES or expanded > MAX_EXPANDED
                                or not 0 <= member.size <= 2 * 1024**3):
                            raise RuntimeError("bootstrap expansion exceeds limits")
                        name = normalized(member.name)
                        if not name or name in METADATA:
                            continue
                        if name in seen:
                            if member.isdir() and seen[name] == "directory":
                                continue
                            raise RuntimeError("overlapping bootstrap package path: " + name)
                        seen[name] = "directory" if member.isdir() else "other"
                        member.name = name
                        output.addfile(member, archive.extractfile(member) if member.isfile() else None)
    return sanitize(combined, destination)


def bootstrap(output, architecture, execution):
    selected = target(architecture)
    fingerprint = selected["fingerprint"]
    key = ROOT / selected["key"]
    output.mkdir(mode=0o700)
    packages = output / "bootstrap-packages"
    packages.mkdir()
    with tempfile.TemporaryDirectory(prefix="signed-packages-", dir=output) as temp:
        staging = Path(temp)
        home = staging / "gnupg"
        home.mkdir(mode=0o700)
        validate_key_records(gpg(home, "--with-colons", "--import-options", "show-only",
                                 "--import", str(key)), fingerprint)
        gpg(home, "--import", str(key))
        catalog, repositories = [], []
        for index, (name, base) in enumerate(selected["repositories"]):
            url = base + "/" + name + ".db"
            path = staging / f"repository-{index}.db"
            digest, _ = download(url, path, 32 * 1024**2, base)
            catalog.extend(read_database(path, base))
            repositories.append({"url": url, "sha256": digest, "trust": "discovery-only"})
        pending = ["base", "pacman", "gnupg"]
        records, installed = [], {}
        total = 0
        while pending:
            request = pending.pop(0)
            entry = resolve(request, catalog)
            name, url = entry["name"], entry["url"]
            if name in installed:
                info = installed[name]
            else:
                if len(installed) >= MAX_PACKAGES:
                    raise RuntimeError("bootstrap package count exceeds limit")
                path = packages / url.rsplit("/", 1)[1]
                signature = path.with_name(path.name + ".sig")
                print("Authenticating bootstrap package: " + name, flush=True)
                sig_digest, _ = download(url + ".sig", signature, 64 * 1024, url)
                digest, size = download(url, path, min(MAX_DOWNLOAD - total, 512 * 1024**2), url)
                total += size
                validate_signature_status(gpg(home, "--status-fd", "1", "--verify",
                                              str(signature), str(path)), fingerprint)
                info = package_info(path, name, selected["carch"])
                installed[name] = info
                pending.extend(info.get("depend", []))
                records.append({"name": name, "version": info["pkgver"][0], "url": url,
                                "sha256": digest, "bytes": size, "signature_url": url + ".sig",
                                "signature_sha256": sig_digest,
                                "signer_primary_fingerprint": fingerprint})
            requested = dependency_name(request)
            if requested != name and not any(
                    dependency_name(p) == requested for p in info.get("provides", [])):
                raise RuntimeError("unsigned database provider not confirmed by signed metadata")
        sanitized = output / "rootfs.tar.gz"
        count, expanded = assemble([packages / r["url"].rsplit("/", 1)[1] for r in records],
                                  sanitized, staging)
        with sanitized.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        record = {
            "schema_version": 2, "bootstrap_method": "signed-packages",
            "platform": selected["platform"], "architecture": architecture,
            "distribution": selected["distribution"], "execution_mode": execution,
            "signer_primary_fingerprint": fingerprint, "packages": records,
            "repositories": repositories,
            "public_key_sha256": hashlib.sha256(key.read_bytes()).hexdigest(),
            "sanitized_rootfs_sha256": digest, "archive_entries": count,
            "expanded_bytes": expanded, "verified_at": datetime.now(timezone.utc).isoformat(),
            "sanitization": "Verified package payloads only; standard rootfs sanitization before Docker ADD.",
        }
        (output / "provenance.json").write_text(json.dumps(record, indent=2) + "\n")
        shutil.copyfile(key, output / "upstream.asc")
    print("Verified signed-package Docker context prepared.", flush=True)
