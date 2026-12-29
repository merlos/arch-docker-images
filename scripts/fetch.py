#!/usr/bin/env python3
"""Verify and sanitize an upstream rootfs without extracting it on the host."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import gzip
import hashlib
import io
import json
from pathlib import Path
import posixpath
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.parse
import urllib.request
from architectures import FINGERPRINT, MIRROR, TARGETS, target

ROOT = Path(__file__).resolve().parents[1]
MAX_DOWNLOAD = 2 * 1024**3
MAX_EXPANDED = 8 * 1024**3
MAX_ENTRIES = 500_000


class StrictRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, origin=MIRROR):
        super().__init__()
        self.origin = urllib.parse.urlsplit(origin).netloc

    def redirect_request(self, request, response, code, message, headers, url):
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc != self.origin:
            raise RuntimeError("refusing off-origin or insecure upstream redirect")
        return super().redirect_request(request, response, code, message, headers, url)


def download(url, destination, limit, origin=MIRROR):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != urllib.parse.urlsplit(origin).netloc:
        raise RuntimeError("upstream URL must use the reviewed HTTPS mirror")
    digest, size = hashlib.sha256(), 0
    opener = urllib.request.build_opener(StrictRedirect(origin))
    request = urllib.request.Request(url, headers={
        "Accept-Encoding": "identity", "Cache-Control": "no-cache",
        "User-Agent": "arch-docker-images/1.0 (+https://github.com/merlos/arch-docker-images)",
    })
    with opener.open(request, timeout=120) as response, destination.open("xb") as output:
        if response.headers.get("Content-Encoding", "identity") != "identity":
            raise RuntimeError("unexpected upstream content encoding")
        while chunk := response.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                raise RuntimeError("upstream download exceeds size limit")
            output.write(chunk)
            digest.update(chunk)
    if not size:
        raise RuntimeError("empty upstream download")
    return digest.hexdigest(), size


def gpg(home, *args):
    result = subprocess.run(["gpg", "--no-options", "--homedir", str(home),
                             "--batch", "--no-tty", *args],
                            capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise RuntimeError("upstream GPG verification failed (diagnostics suppressed)")
    return result.stdout


def validate_key_records(text, fingerprint=FINGERPRINT):
    primary, fingerprints = False, []
    for line in text.splitlines():
        fields = line.split(":")
        if fields[0] in ("sec", "ssb"):
            raise RuntimeError("upstream key file must contain public material only")
        if fields[0] == "pub":
            if fields[1] in ("r", "e", "d", "i"):
                raise RuntimeError("unusable upstream public key")
            primary = True
        elif fields[0] == "sub":
            primary = False
        elif fields[0] == "fpr" and primary:
            fingerprints.append(fields[9])
            primary = False
    if fingerprints != [fingerprint]:
        raise RuntimeError("upstream primary fingerprint does not match the reviewed identity")


def validate_signature_status(text, fingerprint=FINGERPRINT):
    valid = []
    forbidden = {"BADSIG", "ERRSIG", "NO_PUBKEY", "EXPSIG", "EXPKEYSIG", "REVKEYSIG",
                 "KEYREVOKED", "KEYEXPIRED", "SIGEXPIRED", "FAILURE"}
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 2 or fields[0] != "[GNUPG:]":
            continue
        if fields[1] in forbidden:
            raise RuntimeError("invalid, expired, revoked or unverifiable upstream signature")
        if fields[1] == "VALIDSIG":
            # VALIDSIG fpr date timestamp expire version reserved pkalgo hashalgo class primary-fpr
            if len(fields) < 12 or fields[-1] != fingerprint or fields[9] not in ("8", "9", "10", "11"):
                raise RuntimeError("unexpected signer or weak upstream signature digest")
            valid.append(fields)
    if len(valid) != 1:
        raise RuntimeError("exactly one verified upstream signature is required")


def normalized(name):
    # Linux treats systemd's literal \xHH unit-name escapes as filename bytes,
    # not path separators or decoded controls. Preserve them; never unescape.
    if (not isinstance(name, str) or name.startswith("/")
            or re.search(r"[\x00-\x1f\x7f]", name)
            or re.search(r"\\(?!x[0-9a-fA-F]{2})", name)
            or "\\" in posixpath.dirname(name)):
        raise RuntimeError("unsafe rootfs member path: " + json.dumps(str(name)[:160], ensure_ascii=True))
    parts = name.split("/")
    if ".." in parts:
        raise RuntimeError("rootfs member traversal: " + json.dumps(name[:160], ensure_ascii=True))
    result = posixpath.normpath(name)
    if result in ("", "."):
        return ""
    return result.rstrip("/")


def removed(name):
    prefixes = ("etc/pacman.d/gnupg", "root/.gnupg", "root/.ssh", "home/alarm/.ssh",
                "var/cache/pacman/pkg")
    return (any(name == prefix or name.startswith(prefix + "/") for prefix in prefixes)
            or name.startswith("etc/ssh/ssh_host_")
            or name in ("var/lib/dbus/machine-id", "etc/shadow-", "etc/gshadow-",
                        "root/.bash_history", "home/alarm/.bash_history"))


@contextmanager
def upstream_archive(source):
    with Path(source).open("rb") as stream:
        zstandard = stream.read(4) == b"\x28\xb5\x2f\xfd"
    if not zstandard:
        with tarfile.open(source, "r|gz") as archive:
            yield archive
        return
    # Decode a stream, never extract a rootfs or execute its programs on the host.
    process = subprocess.Popen(["zstd", "--decompress", "--stdout", "--", str(source)],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
            yield archive
        # Drain bounded trailing bytes so a malformed stream cannot hang wait().
        trailing = 0
        while chunk := process.stdout.read(1024 * 1024):
            trailing += len(chunk)
            if trailing > 1024 * 1024:
                raise RuntimeError("unexpected data after upstream tar archive")
        if process.wait(timeout=120):
            raise RuntimeError("upstream zstd decompression failed")
    finally:
        process.stdout.close()
        if process.poll() is None:
            process.kill()
        process.wait()


def strip_prefix(name, prefix):
    name = normalized(name)
    if not prefix or not name:
        return name
    if name == prefix:
        return ""
    if not name.startswith(prefix + "/"):
        raise RuntimeError("upstream archive member outside reviewed root prefix: "
                           + json.dumps(name[:160]))
    return name[len(prefix) + 1:]


def sanitize(source, destination, prefix=""):
    """Repack verified bytes, never call extract/extractall or follow archive links."""
    seen, kinds, count, expanded = set(), {}, 0, 0
    metadata_seen = set()
    with upstream_archive(source) as archive, destination.open("xb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=1, mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w|", format=tarfile.PAX_FORMAT) as output:
                for member in archive:
                    count += 1
                    expanded += member.size
                    if (count > MAX_ENTRIES or expanded > MAX_EXPANDED
                            or not 0 <= member.size <= 2 * 1024**3):
                        raise RuntimeError("rootfs archive exceeds expansion limits")
                    # Arch ships this signed informational sibling outside the
                    # rootfs directory. Never ADD it or accept arbitrary siblings.
                    metadata = normalized(member.name)
                    limits = {"pkglist.x86_64.txt": 1024 * 1024, "version": 64 * 1024}
                    if prefix == "root.x86_64" and metadata in limits:
                        if metadata in metadata_seen or not member.isfile() or member.size > limits[metadata]:
                            raise RuntimeError("invalid upstream bootstrap metadata")
                        metadata_seen.add(metadata)
                        continue
                    name = strip_prefix(member.name, prefix)
                    if not name:
                        if not member.isdir():
                            raise RuntimeError("invalid rootfs root entry")
                        continue
                    if name in seen:
                        raise RuntimeError("duplicate normalized rootfs member")
                    seen.add(name)
                    # Device nodes are not appropriate in OCI layers; /dev is
                    # supplied by the container runtime, not the upstream tarball.
                    if not (member.isfile() or member.isdir() or member.issym() or member.islnk()):
                        if name.startswith("dev/"):
                            continue
                        raise RuntimeError("unsupported special rootfs member")
                    if member.issym():
                        target = member.linkname
                        if (re.search(r"[\x00-\x1f\x7f]", target)
                                or re.search(r"\\(?!x[0-9a-fA-F]{2})", target)
                                or "\\" in posixpath.dirname(target)):
                            raise RuntimeError("unsafe rootfs symlink")
                        joined = posixpath.normpath(
                            target.lstrip("/") if target.startswith("/")
                            else posixpath.join(posixpath.dirname(name), target))
                        if joined == ".." or joined.startswith("../"):
                            raise RuntimeError("escaping rootfs symlink")
                    if member.islnk():
                        target = strip_prefix(member.linkname, prefix)
                        if kinds.get(target) != "file" or removed(target):
                            raise RuntimeError("unsafe or forward rootfs hard link")
                        member.linkname = target
                    kinds[name] = "file" if member.isfile() else "other"
                    if removed(name):
                        continue
                    member.name = name
                    member.pax_headers = {key: value for key, value in member.pax_headers.items()
                                          if key not in ("path", "linkpath", "size")}
                    stream = archive.extractfile(member) if member.isfile() else None
                    replacement = None
                    if name in ("etc/shadow", "etc/gshadow"):
                        if not member.isfile() or member.size > 1024 * 1024:
                            raise RuntimeError("invalid rootfs password file")
                        lines = []
                        for line in stream.read().decode().splitlines():
                            fields = line.split(":")
                            if len(fields) != (9 if name == "etc/shadow" else 4):
                                raise RuntimeError("invalid rootfs shadow record")
                            fields[1] = "!"
                            lines.append(":".join(fields))
                        replacement = ("\n".join(lines) + "\n").encode()
                    elif name == "etc/machine-id" and member.isfile():
                        replacement = b""
                    if replacement is not None:
                        member.size = len(replacement)
                        stream = io.BytesIO(replacement)
                    output.addfile(member, stream)
    return count, expanded


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new output directory")
    parser.add_argument("--architecture", choices=TARGETS, default="aarch64")
    parser.add_argument("--execution", choices=("native", "emulated"), default="native")
    args = parser.parse_args()
    selected = target(args.architecture)
    if selected.get("bootstrap") == "signed-packages":
        from packages import bootstrap
        bootstrap(args.output, args.architecture, args.execution)
        return
    rootfs_url = selected["rootfs_url"]
    fingerprint = selected["fingerprint"]
    origin = "https://" + urllib.parse.urlsplit(rootfs_url).netloc
    args.output.mkdir(mode=0o700)
    key = ROOT / selected["key"]
    with tempfile.TemporaryDirectory(prefix="arch-rootfs-", dir=args.output) as temp:
        staging = Path(temp)
        home = staging / "gnupg"
        home.mkdir(mode=0o700)
        validate_key_records(gpg(home, "--with-colons", "--import-options", "show-only", "--import", str(key)),
                             fingerprint)
        gpg(home, "--import", str(key))
        original = staging / ("upstream.tar.zst" if rootfs_url.endswith(".zst") else "upstream.tar.gz")
        signature = staging / "upstream.sig"
        print("Downloading upstream rootfs and detached signature over verified HTTPS...", flush=True)
        sig_digest, _ = download(rootfs_url + ".sig", signature, 64 * 1024, origin)
        digest, size = download(rootfs_url, original, MAX_DOWNLOAD, origin)
        validate_signature_status(gpg(home, "--status-fd", "1", "--verify", str(signature), str(original)),
                                  fingerprint)
        print("Upstream signature verified; sanitizing the rootfs without host extraction...", flush=True)
        sanitized = args.output / "rootfs.tar.gz"
        count, expanded = sanitize(original, sanitized, selected.get("archive_prefix", ""))
        with sanitized.open("rb") as stream:
            sanitized_digest = hashlib.file_digest(stream, "sha256").hexdigest()
        record = {
            "schema_version": 1, "platform": selected["platform"],
            "architecture": args.architecture, "distribution": selected["distribution"],
            "execution_mode": args.execution,
            "rootfs_url": rootfs_url, "signature_url": rootfs_url + ".sig",
            "signer_primary_fingerprint": fingerprint,
            "rootfs_sha256": digest, "rootfs_bytes": size, "signature_sha256": sig_digest,
            "public_key_sha256": hashlib.sha256(key.read_bytes()).hexdigest(),
            "sanitized_rootfs_sha256": sanitized_digest, "archive_entries": count,
            "expanded_bytes": expanded, "verified_at": datetime.now(timezone.utc).isoformat(),
            "sanitization": "Remove certification/SSH secrets and caches; lock passwords; clear machine identity; omit device nodes.",
        }
        (args.output / "provenance.json").write_text(json.dumps(record, indent=2) + "\n")
        shutil.copyfile(key, args.output / "upstream.asc")
    print("Verified Docker context prepared.", flush=True)


if __name__ == "__main__":
    main()
