#!/usr/bin/env python3
"""Authenticate ARMv7 VM boot packages with the already approved ARM signer."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from architectures import FINGERPRINT, MIRROR
from fetch import (ROOT, download, gpg, validate_key_records, validate_signature_status)
from packages import assemble, package_info, read_database, resolve


def prepare(output):
    output.mkdir(mode=0o700)
    base = MIRROR + "/armv7h/core"
    key = ROOT / "keys/archlinuxarm.asc"
    records = []
    with tempfile.TemporaryDirectory(dir=output) as temp:
        staging = Path(temp)
        home = staging / "gnupg"
        home.mkdir(mode=0o700)
        validate_key_records(gpg(home, "--with-colons", "--import-options", "show-only",
                                "--import", str(key)))
        gpg(home, "--import", str(key))
        database = staging / "core.db"
        db_digest, _ = download(base + "/core.db", database, 32 * 1024**2, base)
        catalog = read_database(database, base)
        for name in ("linux-armv7", "mkinitcpio-busybox"):
            entry = resolve(name, catalog)
            url = entry["url"]
            path = staging / url.rsplit("/", 1)[1]
            signature = path.with_name(path.name + ".sig")
            sig_digest, _ = download(url + ".sig", signature, 64 * 1024, base)
            digest, size = download(url, path, 256 * 1024**2, base)
            validate_signature_status(gpg(home, "--status-fd", "1", "--verify",
                                          str(signature), str(path)))
            info = package_info(path, name, "armv7h")
            # Repack only verified payload bytes, never extract on the host.
            assemble([path], output / f"{name}.tar.gz", staging)
            (staging / "combined.tar.gz").unlink()
            records.append({"name": name, "version": info["pkgver"][0], "url": url,
                            "sha256": digest, "bytes": size, "signature_url": url + ".sig",
                            "signature_sha256": sig_digest,
                            "signer_primary_fingerprint": FINGERPRINT,
                            "sanitized_sha256": hashlib.sha256(
                                (output / f"{name}.tar.gz").read_bytes()).hexdigest()})
    value = {"kind": "system", "machine": "virt", "cpu": "cortex-a15",
             "kernel_packages": records, "verified_at": datetime.now(timezone.utc).isoformat(),
             "database": {"url": base + "/core.db", "sha256": db_digest, "trust": "discovery-only"}}
    (output / "emulation.json").write_text(json.dumps(value, indent=2) + "\n")


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
