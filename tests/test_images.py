import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


fetch = module("fetch")
artifacts = module("artifacts")


class Trust(unittest.TestCase):
    def test_reviewed_key_has_the_pinned_primary_fingerprint(self):
        if not shutil.which("gpg"):
            self.skipTest("GnuPG unavailable")
        with tempfile.TemporaryDirectory() as temp:
            output = fetch.gpg(Path(temp), "--with-colons", "--import-options", "show-only",
                               "--import", str(ROOT / "keys/archlinuxarm.asc"))
            fetch.validate_key_records(output)
            output = fetch.gpg(Path(temp), "--with-colons", "--import-options", "show-only",
                               "--import", str(ROOT / "keys/archlinux.asc"))
            fetch.validate_key_records(output, fetch.TARGETS["x86_64"]["fingerprint"])

    def test_key_identity_and_private_material_fail_closed(self):
        valid = f"pub:-:4096:1:keyid:::::\nfpr:::::::::{fetch.FINGERPRINT}:\n"
        fetch.validate_key_records(valid)
        for text in (valid.replace(fetch.FINGERPRINT, "A" * 40), valid + valid,
                     "sec:-:4096:1:keyid:::::\n" + valid, valid.replace("pub:-", "pub:r")):
            with self.subTest(text=text), self.assertRaises(RuntimeError):
                fetch.validate_key_records(text)

    def test_signature_signer_digest_and_expiry_fail_closed(self):
        status = f"[GNUPG:] VALIDSIG {fetch.FINGERPRINT} 2026-12-29 1 0 4 0 1 10 00 {fetch.FINGERPRINT}\n"
        fetch.validate_signature_status(status)
        for text in ("", status + status, status.replace(fetch.FINGERPRINT, "A" * 40),
                     status.replace(" 1 10 00 ", " 1 2 00 "),
                     status + "[GNUPG:] EXPKEYSIG key expired\n",
                     status + "[GNUPG:] REVKEYSIG key revoked\n"):
            with self.subTest(text=text), self.assertRaises(RuntimeError):
                fetch.validate_signature_status(text)

    def test_redirects_require_the_reviewed_https_origin(self):
        redirect = fetch.StrictRedirect()
        for url in ("http://ca.us.mirror.archlinuxarm.org/os/rootfs",
                    "https://attacker.example/rootfs",
                    "https://ca.us.mirror.archlinuxarm.org@attacker.example/rootfs",
                    "https://ca.us.mirror.archlinuxarm.org:444/rootfs"):
            with self.subTest(url=url), self.assertRaises(RuntimeError):
                redirect.redirect_request(None, None, 302, "", {}, url)
        redirect = fetch.StrictRedirect("https://fastly.mirror.pkgbuild.com")
        with self.assertRaises(RuntimeError):
            redirect.redirect_request(None, None, 302, "", {},
                                      "https://ca.us.mirror.archlinuxarm.org/os/rootfs")

    def test_arch_signer_is_separate_from_arm_signer(self):
        fingerprint = fetch.TARGETS["x86_64"]["fingerprint"]
        records = f"pub:-:255:22:keyid:::::\nfpr:::::::::{fingerprint}:\n"
        fetch.validate_key_records(records, fingerprint)
        status = f"[GNUPG:] VALIDSIG {fingerprint} 2026-12-29 1 0 4 0 22 8 00 {fingerprint}\n"
        fetch.validate_signature_status(status, fingerprint)
        with self.assertRaises(RuntimeError):
            fetch.validate_key_records(records)
        with self.assertRaises(RuntimeError):
            fetch.validate_signature_status(status)


class Rootfs(unittest.TestCase):
    def archive(self, path, entries):
        with tarfile.open(path, "w:gz") as archive:
            for name, kind, data in entries:
                member = tarfile.TarInfo(name)
                if kind == "file":
                    member.size = len(data)
                    archive.addfile(member, io.BytesIO(data))
                else:
                    member.type = {"symlink": tarfile.SYMTYPE, "hardlink": tarfile.LNKTYPE,
                                   "directory": tarfile.DIRTYPE, "fifo": tarfile.FIFOTYPE,
                                   "device": tarfile.CHRTYPE}[kind]
                    if kind in ("symlink", "hardlink"):
                        member.linkname = data
                    archive.addfile(member)

    def test_sanitization_prevents_private_material_in_lower_layers(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, target = root / "original.tar.gz", root / "rootfs.tar.gz"
            self.archive(source, [
                ("./etc/shadow", "file", b"root:secret:1:0:99999:7:::\nalarm:another:1:0:99999:7:::\n"),
                ("etc/machine-id", "file", b"machine-identity"),
                ("etc/pacman.d/gnupg/private-keys-v1.d/private.key", "file", b"private key"),
                ("etc/ssh/ssh_host_ed25519_key", "file", b"SSH private key"),
                ("root/.gnupg/private.key", "file", b"private key"),
                ("var/cache/pacman/pkg/package.tar.zst", "file", b"cache"),
                ("dev/null", "device", ""),
                ("usr/bin/bash", "file", b"fixture executable"),
                ("bin", "symlink", "usr/bin"),
                ("usr/bin/sh", "hardlink", "usr/bin/bash"),
                ("usr/lib/systemd/system/system-systemd\\x2dveritysetup.slice", "file", b"unit fixture"),
            ])
            fetch.sanitize(source, target)
            with tarfile.open(target) as archive:
                names = archive.getnames()
                self.assertEqual(set(names), {"etc/shadow", "etc/machine-id", "usr/bin/bash", "bin", "usr/bin/sh",
                                             "usr/lib/systemd/system/system-systemd\\x2dveritysetup.slice"})
                self.assertEqual(archive.extractfile("etc/machine-id").read(), b"")
                shadow = archive.extractfile("etc/shadow").read()
                self.assertNotIn(b"secret", shadow)
                self.assertNotIn(b"another", shadow)
                self.assertIn(b"root:!:", shadow)
            self.assertEqual({p.name for p in root.iterdir()}, {"original.tar.gz", "rootfs.tar.gz"})

    def test_unsafe_archives_fail_without_host_extraction(self):
        bad = [
            [("../escape", "file", b"bad")],
            [("/absolute", "file", b"bad")],
            [("a", "file", b"x"), ("./a", "file", b"x")],
            [("link", "symlink", "../outside")],
            [("a", "fifo", "")],
            [("a", "hardlink", "future")],
            [("a\\b", "file", b"bad")],
            [("dir\\x2d/name", "file", b"bad")],
            [("literal\ncontrol", "file", b"bad")],
        ]
        for entries in bad:
            with self.subTest(entries=entries), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                self.archive(root / "in.tar.gz", entries)
                with self.assertRaises(RuntimeError):
                    fetch.sanitize(root / "in.tar.gz", root / "out.tar.gz")

    def test_bootstrap_prefix_is_removed_after_path_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.archive(root / "in.tar.gz", [
                ("pkglist.x86_64.txt", "file", b"informational package list"),
                ("version", "file", b"2026.12.01"),
                (".", "directory", ""),
                ("root.x86_64", "directory", ""),
                ("root.x86_64/usr/bin/bash", "file", b"fixture"),
                ("root.x86_64/usr/bin/sh", "hardlink", "root.x86_64/usr/bin/bash"),
                ("root.x86_64/bin", "symlink", "usr/bin"),
                ("root.x86_64/etc/shadow", "file", b"root:secret:1::::::\n"),
            ])
            fetch.sanitize(root / "in.tar.gz", root / "out.tar.gz", "root.x86_64")
            with tarfile.open(root / "out.tar.gz") as archive:
                self.assertEqual(set(archive.getnames()),
                                 {"usr/bin/bash", "usr/bin/sh", "bin", "etc/shadow"})
                self.assertEqual(archive.getmember("usr/bin/sh").linkname, "usr/bin/bash")
                self.assertNotIn(b"secret", archive.extractfile("etc/shadow").read())
        for path in ("other/etc/passwd", "root.x86_64/../escape", "/root.x86_64/file"):
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                fetch.strip_prefix(path, "root.x86_64")

    def test_bootstrap_metadata_exception_is_exact_and_regular(self):
        for entries in (
            [("pkglist.x86_64.txt", "symlink", "root.x86_64/etc/shadow")],
            [("version", "symlink", "root.x86_64/etc/shadow")],
            [("pkglist.x86_64.txt", "file", b"a"), ("pkglist.x86_64.txt", "file", b"b")],
            [("arbitrary.txt", "file", b"unreviewed sibling")],
        ):
            with self.subTest(entries=entries), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                self.archive(root / "in.tar.gz", entries)
                with self.assertRaises(RuntimeError):
                    fetch.sanitize(root / "in.tar.gz", root / "out.tar.gz", "root.x86_64")

    def test_zstd_bootstrap_stream_is_not_extracted_on_host(self):
        if not shutil.which("zstd"):
            self.skipTest("zstd unavailable")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.archive(root / "in.tar.gz", [("root.x86_64/usr/bin/bash", "file", b"fixture")])
            import gzip
            compressed = subprocess.run(["zstd", "--compress", "--stdout"],
                                        input=gzip.decompress((root / "in.tar.gz").read_bytes()),
                                        check=True, capture_output=True).stdout
            (root / "in.tar.zst").write_bytes(compressed)
            fetch.sanitize(root / "in.tar.zst", root / "out.tar.gz", "root.x86_64")
            self.assertFalse((root / "root.x86_64").exists())
            with tarfile.open(root / "out.tar.gz") as archive:
                self.assertEqual(archive.getnames(), ["usr/bin/bash"])
            (root / "invalid.tar.zst").write_bytes(b"invalid compressed stream")
            with self.assertRaises((RuntimeError, tarfile.ReadError)):
                fetch.sanitize(root / "invalid.tar.zst", root / "invalid-output.tar.gz")


class Handoff(unittest.TestCase):
    def test_artifact_corruption_and_symlinks_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in artifacts.FILES:
                (root / name).write_bytes(b"fixture")
            hashes = {name: artifacts.digest(root / name) for name in artifacts.FILES}
            (root / "base.tar.gz").write_bytes(b"corrupted")
            self.assertNotEqual(artifacts.digest(root / "base.tar.gz"), hashes["base.tar.gz"])
            (root / "base.tar.gz").unlink()
            (root / "base.tar.gz").symlink_to(root / "base-devel.tar.gz")
            with self.assertRaises(RuntimeError):
                artifacts.digest(root / "base.tar.gz")

    def test_manifest_validation_via_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for variant in ("base", "base-devel"):
                (root / f"{variant}.id").write_text("sha256:" + "a" * 64 + "\n")
                (root / f"{variant}.tar.gz").write_bytes(b"fixture archive")
            value = {
                "schema_version": 1, "platform": "linux/arm64",
                "signer_primary_fingerprint": fetch.FINGERPRINT,
                **{field: "a" * 64 for field in ("rootfs_sha256", "signature_sha256",
                                               "public_key_sha256", "sanitized_rootfs_sha256")},
            }
            (root / "provenance.json").write_text(json.dumps(value))
            for operation in ("create", "verify"):
                subprocess.run(["python3", str(ROOT / "scripts/artifacts.py"), operation, temp],
                               check=True, capture_output=True)
            (root / "base.tar.gz").write_bytes(b"tampered")
            result = subprocess.run(["python3", str(ROOT / "scripts/artifacts.py"), "verify", temp],
                                    capture_output=True)
            self.assertNotEqual(result.returncode, 0)


class Workflow(unittest.TestCase):
    def test_fixture_uses_upstream_package_extension(self):
        smoke = (ROOT / "scripts/smoke.sh").read_text()
        self.assertIn('fixture="/build/arch-image-smoke-1-1-any${PKGEXT}"', smoke)
        self.assertIn('pacman -U --noconfirm "$fixture"', smoke)
        self.assertNotIn(".pkg.tar.zst", smoke)

    def test_publication_is_separate_and_main_only(self):
        text = (ROOT / ".github/workflows/publish.yml").read_text()
        build = text.split("  build:\n", 1)[1].split("  publish:\n", 1)[0]
        publish = text.split("  publish:\n", 1)[1]
        self.assertIn("runs-on: ${{ matrix.runner }}", build)
        self.assertIn("fail-fast: false", build)
        self.assertNotIn("secrets.", build)
        self.assertNotIn("packages: write", build)
        self.assertIn("needs: [prepare, build]", publish)
        self.assertIn("always() && !cancelled()", publish)
        for section in (build, publish):
            self.assertIn("github.ref == 'refs/heads/main'", section)
            self.assertIn("github.repository == 'merlos/arch-docker-images'", section)
            self.assertIn("github.event_name != 'pull_request'", section)
        actions = re.findall(r"uses: ([^\s]+)", text)
        self.assertTrue(actions)
        self.assertTrue(all(re.fullmatch(r"[^@]+@[a-f0-9]{40}", action) for action in actions))
        publisher = (ROOT / "scripts/publish.py").read_text()
        self.assertNotIn("docker run", publisher)
        self.assertNotIn("docker exec", publisher)
        self.assertIn('"cosign", "sign", "--yes"', publisher)
        self.assertIn('"cosign", "attest", "--yes"', publisher)
        self.assertIn("Refusing to overwrite", publisher)

    def test_images_have_no_third_party_base_or_local_emulation(self):
        dockerfile = (ROOT / "Dockerfile").read_text()
        self.assertIn("FROM scratch AS base", dockerfile)
        self.assertIn("FROM base AS base-devel", dockerfile)
        for path in (ROOT / "scripts").glob("*.sh"):
            subprocess.run(["bash", "-n", str(path)], check=True, capture_output=True)
            self.assertNotIn("--privileged", path.read_text())
        if subprocess.check_output(["uname", "-m"], text=True).strip() != "aarch64":
            with tempfile.TemporaryDirectory() as temp:
                output = Path(temp) / "not-created"
                result = subprocess.run(["bash", str(ROOT / "scripts/build.sh"), str(output)],
                                        capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(output.exists())

    def test_landlock_exception_is_build_only(self):
        setup = (ROOT / "scripts/setup.sh").read_text()
        self.assertEqual(setup.count("pacman --disable-sandbox-filesystem -Syu"), 2)
        self.assertNotIn("--disable-sandbox-syscalls", setup)
        self.assertNotRegex(setup, r"--disable-sandbox(?:\s|$)")
        self.assertIn("Refusing persisted pacman sandbox disabling directives", setup)
        self.assertNotRegex(setup, r"(?:printf|echo|sed).*DisableSandbox.*(?:>>|/etc/pacman.conf)")
        for name in ("entrypoint.sh", "smoke.sh"):
            text = (ROOT / "scripts" / name).read_text()
            self.assertNotIn("--disable-sandbox", text)
        self.assertIn('! grep -Eq "^[[:space:]]*DisableSandbox', (ROOT / "scripts/smoke.sh").read_text())


if __name__ == "__main__":
    unittest.main()
