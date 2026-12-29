"""Offline full-system execution contracts; never boot a VM or run host recipes."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import architectures
import artifacts


def record():
    packages = []
    for name in ("linux-armv7", "mkinitcpio-busybox"):
        url = architectures.MIRROR + "/armv7h/core/" + name + "-1-armv7h.pkg.tar.xz"
        packages.append({"name": name, "url": url, "signature_url": url + ".sig",
                         "signer_primary_fingerprint": architectures.FINGERPRINT,
                         "sha256": "a" * 64, "signature_sha256": "b" * 64,
                         "sanitized_sha256": "c" * 64})
    value = {"kind": "system", "machine": "virt", "cpu": "cortex-a15",
             "qemu_version": "QEMU emulator version fixture", "kernel_packages": packages}
    for field, name in (("runner_rootfs", "x86_64"), ("guest_rootfs", "armv7h")):
        selected = architectures.target(name)
        value[field] = {"architecture": name, "rootfs_url": selected["rootfs_url"],
                        "signature_url": selected["rootfs_url"] + ".sig",
                        "signer_primary_fingerprint": selected["fingerprint"],
                        "rootfs_sha256": "a" * 64, "signature_sha256": "b" * 64,
                        "sanitized_rootfs_sha256": "c" * 64}
    return value


class SystemEmulation(unittest.TestCase):
    def test_initramfs_preserves_loader_mode_and_library_links(self):
        spec = importlib.util.spec_from_file_location("vm_launch", ROOT / "scripts/vm/launch.py")
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source"
            destination = Path(directory) / "destination"
            source.mkdir()
            destination.mkdir()
            loader = source / "ld-linux-armhf.so.3"
            loader.write_bytes(b"fixture loader; never executed")
            loader.chmod(0o755)
            library = source / "libfixture.so.1.0"
            library.write_bytes(b"fixture library")
            library.chmod(0o644)
            (source / "libfixture.so.1").symlink_to(library.name)
            launcher.copy_guest_libraries(source, destination)
            self.assertEqual((destination / loader.name).stat().st_mode & 0o777, 0o755)
            self.assertEqual((destination / library.name).stat().st_mode & 0o777, 0o644)
            self.assertEqual((destination / loader.name).read_bytes(), loader.read_bytes())
            self.assertTrue((destination / "libfixture.so.1").is_symlink())
            self.assertEqual((destination / "libfixture.so.1").readlink(), Path(library.name))

    def test_emulation_provenance_requires_exact_boot_trust(self):
        valid = record()
        artifacts.check_emulation(valid)
        for field, replacement in (("kind", "user"), ("cpu", "random"),
                                   ("kernel_packages", [])):
            value = copy.deepcopy(valid)
            value[field] = replacement
            with self.assertRaises(RuntimeError):
                artifacts.check_emulation(value)
        for field, replacement in (("signer_primary_fingerprint", "0" * 40),
                                   ("url", "https://evil.org/kernel"),
                                   ("sha256", "bad")):
            value = copy.deepcopy(valid)
            value["kernel_packages"][0][field] = replacement
            with self.assertRaises(RuntimeError):
                artifacts.check_emulation(value)

    def test_vm_run_has_no_host_privilege_or_sockets(self):
        shell = (ROOT / "scripts/system.sh").read_text()
        launcher = (ROOT / "scripts/vm/launch.py").read_text()
        self.assertIn('GITHUB_ACTIONS:-', shell)
        self.assertIn("--cap-drop=ALL", shell)
        self.assertIn("--security-opt=no-new-privileges", shell)
        self.assertIn("--memory=6g", shell)
        for forbidden in ("--privileged", "/var/run/docker.sock", "/dev/kvm",
                          "apt-get", "sudo", "/home/", "secrets."):
            self.assertNotIn(forbidden, shell + launcher)
        self.assertIn('"tcg,thread=multi"', launcher)
        self.assertIn("hostfwd=tcp:127.0.0.1:2375", launcher)
        self.assertNotIn(" -p ", shell)

    def test_guest_installs_signed_docker_with_both_sandboxes(self):
        text = (ROOT / "scripts/vm/vm-init.sh").read_text()
        self.assertIn("pacman -Syu --noconfirm --needed docker", text)
        self.assertNotIn("--disable-sandbox", text)
        self.assertIn("Required TrustedOnly DatabaseOptional", text)
        self.assertIn("Required TrustedOnly", text)
        self.assertIn("DisableSandbox", text)
        self.assertIn("allow-weak", text)
        self.assertIn("mount -t cgroup2", text)

    def test_verified_roots_are_extracted_only_by_docker(self):
        text = (ROOT / "scripts/vm/Dockerfile").read_text()
        self.assertIn("FROM scratch AS guest", text)
        self.assertIn("FROM scratch AS runner", text)
        self.assertIn("ADD guest-rootfs.tar.gz", text)
        self.assertIn("ADD linux-armv7.tar.gz", text)
        self.assertNotIn("FROM ghcr.io/", text)
        self.assertNotIn("FROM docker.io/", text)
        fetcher = (ROOT / "scripts/vm/fetch.py").read_text()
        self.assertIn("validate_signature_status", fetcher)
        self.assertNotIn("extractall", fetcher)
        self.assertNotIn(".extract(", fetcher)

    def test_workflows_do_not_schedule_deferred_armv7(self):
        for name in ("publish", "validate"):
            text = (ROOT / f".github/workflows/{name}.yml").read_text()
            self.assertNotIn("armv7h", text)
            self.assertNotIn("scripts/system.sh", text)
            self.assertNotIn("ARCH_IMAGES_ARMV7_ENABLED", text)
        build = (ROOT / "scripts/build.sh").read_text()
        self.assertIn("user-mode cannot enforce pacman seccomp", build)
        self.assertIn('value["emulation"] = record', build)

    def test_shell_syntax_includes_guest_and_initramfs(self):
        for path in (ROOT / "scripts/vm").glob("*.sh"):
            subprocess.run(["bash", "-n", str(path)], check=True, capture_output=True)

    def test_initramfs_uses_guest_modules_and_no_host_program_execution(self):
        text = (ROOT / "scripts/vm/launch.py").read_text()
        self.assertIn('ROOT / "usr/lib/modules"', text)
        self.assertIn('ROOT / "usr/bin/kmod"', text)
        self.assertIn('stdin=files', text)
        self.assertNotIn('run("chroot"', text)
        self.assertNotIn('run("mount"', text)
        self.assertIn('info.get("SecurityOptions"', text)
