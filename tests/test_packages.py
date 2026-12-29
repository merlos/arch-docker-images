"""Offline contracts for authenticated package bootstraps; no host recipes."""
import gzip
import io
import json
import shutil
import subprocess
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import architectures
import artifacts
import fetch
import packages


def archive(path, entries):
    with tarfile.open(path, "w:gz") as output:
        for name, content in entries:
            member = tarfile.TarInfo(name)
            if content is None:
                member.type = tarfile.DIRTYPE
                output.addfile(member)
            else:
                member.size = len(content)
                output.addfile(member, io.BytesIO(content))


class PackageBootstrap(unittest.TestCase):
    def test_only_explicitly_approved_package_signers_pass(self):
        selected = architectures.target("powerpc64le")
        approved = [identity for identity, _ in architectures.signing_keys(selected)]
        for identity in approved:
            status = f"[GNUPG:] VALIDSIG {identity} 2026-12-29 1 0 4 0 1 8 00 {identity}\n"
            self.assertEqual(packages.signature_identity(status, approved), identity)
            for suffix in ("[GNUPG:] EXPKEYSIG key signer\n", "[GNUPG:] REVKEYSIG key signer\n"):
                with self.assertRaises(RuntimeError):
                    packages.signature_identity(status + suffix, approved)
        unapproved = "5E8F266C9F31E41DEBFBDC7C80701B1A8BC1A35B"
        status = f"[GNUPG:] VALIDSIG {unapproved} 2026-12-29 1 0 4 0 1 8 00 {unapproved}\n"
        with self.assertRaises(RuntimeError):
            packages.signature_identity(status, approved)

    def test_reviewed_keys_are_exact_and_public(self):
        for name in ("riscv64", "powerpc64le"):
            selected = architectures.target(name)
            for identity, path in architectures.signing_keys(selected):
                with self.subTest(name=name, identity=identity), tempfile.TemporaryDirectory() as home:
                    text = fetch.gpg(Path(home), "--with-colons", "--import-options", "show-only",
                                     "--import", str(ROOT / path))
                    fetch.validate_key_records(text, identity)

    def test_database_is_discovery_only_and_rejects_unsafe_filenames(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "repo.db"
            for filename, valid in (("bash-1-1-riscv64.pkg.tar.zst", True),
                                    ("../escape.pkg.tar.zst", False),
                                    ("https://evil/pkg.tar.zst", False)):
                archive(path, [("bash-1/desc", (
                    "%NAME%\nbash\n\n%FILENAME%\n" + filename + "\n").encode())])
                if valid:
                    self.assertEqual(packages.read_database(path, "https://example.org/core")[0]["name"],
                                     "bash")
                else:
                    with self.assertRaises(RuntimeError):
                        packages.read_database(path, "https://example.org/core")

    @unittest.skipUnless(shutil.which("zstd"), "zstd required for offline codec fixture")
    def test_zstandard_database_is_detected_without_filename_extension(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive(root / "input.gz", [("base-1/desc",
                b"%NAME%\nbase\n\n%FILENAME%\nbase.pkg.tar.zst\n")])
            payload = gzip.decompress((root / "input.gz").read_bytes())
            (root / "base.db").write_bytes(subprocess.check_output(["zstd", "-q", "-c"], input=payload))
            self.assertEqual(packages.read_database(root / "base.db", "https://example.org")[0]["name"],
                             "base")

    def test_download_identifies_project_without_weakening_transport(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(fetch.urllib.request, "build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.headers = {}
            response.read.side_effect = [b"verified later", b""]
            fetch.download("https://example.org/file", Path(temp) / "file", 100, "https://example.org")
            request = opener.return_value.open.call_args.args[0]
            self.assertIn("arch-docker-images/1.0", request.get_header("User-agent"))
            self.assertEqual(request.full_url, "https://example.org/file")

    def test_signed_metadata_controls_dependencies_and_architecture(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "package.tar.gz"
            data = b"pkgname = bash\npkgver = 1-1\narch = riscv64\ndepend = glibc>=2.0\n"
            archive(path, [(".PKGINFO", data)])
            self.assertEqual(packages.package_info(path, "bash", "riscv64")["depend"],
                             ["glibc>=2.0"])
            for name, carch in (("wrong", "riscv64"), ("bash", "powerpc64le")):
                with self.assertRaises(RuntimeError):
                    packages.package_info(path, name, carch)
            archive(path, [(".PKGINFO", data), (".PKGINFO", data)])
            with self.assertRaises(RuntimeError):
                packages.package_info(path, "bash", "riscv64")

    def test_provider_selection_is_not_dependency_version_acceptance(self):
        catalog = [{"name": "glibc", "provides": ["libc.so=6-64"]}]
        self.assertEqual(packages.resolve("libc.so=6-64", catalog)["name"], "glibc")
        with self.assertRaises(RuntimeError):
            packages.resolve("unknown", catalog)
        setup = (ROOT / "scripts/setup.sh").read_text()
        self.assertIn('-U --dbonly --noscriptlet --noconfirm "${packages[@]}"', setup)
        self.assertNotIn("--nodeps", setup)
        self.assertNotIn("--overwrite", setup)

    def test_merge_omits_metadata_sanitizes_and_rejects_file_overlaps(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            a, b = root / "a.tar.gz", root / "b.tar.gz"
            archive(a, [(".PKGINFO", b"metadata"), ("etc", None), ("etc/machine-id", b"secret")])
            archive(b, [("etc", None), ("etc/shadow", b"root:password:1:0:999:7:::\n")])
            packages.assemble([a, b], root / "result.tar.gz", root)
            with tarfile.open(root / "result.tar.gz") as result:
                self.assertNotIn(".PKGINFO", result.getnames())
                self.assertEqual(result.extractfile("etc/machine-id").read(), b"")
                self.assertIn(b"root:!:", result.extractfile("etc/shadow").read())
            (root / "combined.tar.gz").unlink()
            archive(b, [("etc/machine-id", b"overlap")])
            with self.assertRaises(RuntimeError):
                packages.assemble([a, b], root / "bad.tar.gz", root)

    def test_missing_signature_never_reads_package_payload(self):
        selected = architectures.target("riscv64")
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(packages, "gpg", return_value=""), \
                patch.object(packages, "validate_key_records"), \
                patch.object(packages, "read_database", return_value=[
                    {"name": "base", "url": selected["repositories"][0][1] + "/base.pkg.tar.zst",
                     "provides": []}]), \
                patch.object(packages, "package_info") as info, \
                patch.object(packages, "download") as download:
            download.side_effect = [("a" * 64, 1), ("a" * 64, 1), RuntimeError("no signature")]
            with self.assertRaisesRegex(RuntimeError, "no signature"):
                packages.bootstrap(Path(temp) / "context", "riscv64", "emulated")
            info.assert_not_called()

    def test_validation_workflow_cannot_publish(self):
        text = (ROOT / ".github/workflows/validate.yml").read_text()
        for forbidden in ("packages: write", "id-token", "secrets.", "docker login",
                          "scripts/publish", "self-hosted"):
            self.assertNotIn(forbidden, text)
        self.assertIn("fail-fast: false", text)
        self.assertIn("validation/signed-package-bootstrap", text)

    def test_package_inventory_checks_origins_signers_and_completeness(self):
        selected = architectures.target("powerpc64le")
        value = {"bootstrap_method": "signed-packages", "distribution": selected["distribution"],
                 "approved_signers": [identity for identity, _ in architectures.signing_keys(selected)],
                 "packages": []}
        for name in ("base", "pacman", "gnupg"):
            url = selected["repositories"][0][1] + "/" + name + ".pkg.tar.zst"
            value["packages"].append({"name": name, "url": url, "signature_url": url + ".sig",
                "signer_primary_fingerprint": selected["fingerprint"], "bytes": 1,
                "sha256": "a" * 64, "signature_sha256": "b" * 64})
        artifacts.check_packages(value, selected)
        for field, replacement in (("url", "https://evil/pkg.pkg.tar.zst"),
                                   ("signer_primary_fingerprint", "0" * 40),
                                   ("signature_sha256", "invalid")):
            invalid = json.loads(json.dumps(value))
            invalid["packages"][0][field] = replacement
            with self.assertRaises(RuntimeError):
                artifacts.check_packages(invalid, selected)
        value["packages"].pop()
        with self.assertRaises(RuntimeError):
            artifacts.check_packages(value, selected)
