#!/usr/bin/env python3
"""Run an isolated ARM kernel and Docker daemon; export only tested image pairs."""
import gzip
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

ROOT = Path("/vm-root")
TOOLS = Path("/vm-tools")
OUTPUT = Path("/output")
MAX_CONSOLE = 64 * 1024**2


def capture_console(vm, console):
    size = 0
    while chunk := vm.stdout.read(64 * 1024):
        size += len(chunk)
        if size > MAX_CONSOLE:
            console.write(b"\nVM console exceeds diagnostic limit; stopping guest.\n")
            console.flush()
            vm.terminate()
            return
        console.write(chunk)
        console.flush()


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def copy_guest_libraries(source, destination):
    for path in source.glob("*.so*"):
        target = destination / path.name
        if path.is_symlink():
            target.symlink_to(os.readlink(path))
        elif path.is_file():
            # The ELF interpreter must remain executable, not just readable.
            shutil.copy2(path, target)


def initramfs():
    root = Path("/initrd")
    root.mkdir()
    for name in ("bin", "usr/bin", "usr/lib", "proc", "sys", "dev", "newroot"):
        (root / name).mkdir(parents=True, exist_ok=True)
    shutil.copyfile("/vm-busybox", root / "bin/busybox")
    (root / "bin/busybox").chmod(0o755)
    shutil.copyfile(TOOLS / "initramfs.sh", root / "init")
    (root / "init").chmod(0o755)
    # The guest kmod and its libraries execute in the guest only. Do not use
    # host modules or host binaries in the ARM initramfs.
    shutil.copyfile(ROOT / "usr/bin/kmod", root / "usr/bin/kmod")
    (root / "usr/bin/kmod").chmod(0o755)
    copy_guest_libraries(ROOT / "usr/lib", root / "usr/lib")
    shutil.copytree(ROOT / "usr/lib/modules", root / "usr/lib/modules", symlinks=True)
    (root / "lib").symlink_to("usr/lib")
    # Reproducible ordering, no host extraction or privileged mount.
    listing = subprocess.check_output(["find", ".", "-print0"], cwd=root)
    (TOOLS / "filelist").write_bytes(b"\0".join(sorted(listing.rstrip(b"\0").split(b"\0"))) + b"\0")
    with (TOOLS / "filelist").open("rb") as files, (TOOLS / "initrd.gz").open("wb") as raw, \
            gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as out:
        archive = subprocess.Popen(["cpio", "--null", "-o", "--format=newc"],
                                   cwd=root, stdin=files, stdout=subprocess.PIPE)
        shutil.copyfileobj(archive.stdout, out)
        archive.stdout.close()
        if archive.wait():
            raise RuntimeError("ARM initramfs creation failed")


def wait_for_docker(vm, logfile):
    deadline = time.monotonic() + 45 * 60
    # Bounded service readiness, not a workflow-completion watcher.
    while time.monotonic() < deadline:
        if vm.poll() is not None:
            raise RuntimeError("ARM VM stopped before Docker was ready")
        connection = http.client.HTTPConnection("127.0.0.1", 2375, timeout=5)
        try:
            connection.request("GET", "/info")
            response = connection.getresponse()
            if response.status == 200:
                info = json.loads(response.read(1024 * 1024))
                if info.get("Architecture") not in ("armv7l", "armv7", "arm"):
                    raise RuntimeError("VM Docker server is not ARMv7")
                if not any("seccomp" in option and "profile=builtin" in option
                           for option in info.get("SecurityOptions", [])):
                    raise RuntimeError("VM Docker server has no seccomp support")
                return
        except (OSError, http.client.HTTPException):
            pass
        finally:
            connection.close()
        time.sleep(5)
    raise RuntimeError("ARM VM Docker readiness timed out; see " + str(logfile))


def main():
    OUTPUT.mkdir(exist_ok=True)
    os.chmod(ROOT / "usr/local/bin/arch-image-vm-init", 0o755)
    # Never start rootfs services with network listeners or inherited identities.
    (ROOT / "etc/fstab").write_text("")
    initramfs()
    disk = Path("/vm-root.ext4")
    run("truncate", "-s", "24G", str(disk))
    run("mkfs.ext4", "-q", "-F", "-d", str(ROOT), str(disk))
    kernel = TOOLS / "kernel"
    source = Path("/vm-kernel/zImage")
    if not source.is_file() or source.is_symlink():
        raise RuntimeError("authenticated ARMv7 package has no regular boot/zImage")
    shutil.copyfile(source, kernel)
    log = OUTPUT / "vm-console.log"
    command = [
        "qemu-system-arm", "-machine", "virt,gic-version=2", "-cpu", "cortex-a15",
        "-accel", "tcg,thread=multi", "-smp", "2", "-m", "3072", "-display", "none",
        "-monitor", "none", "-serial", "stdio", "-no-reboot", "-rtc", "base=utc",
        "-sandbox", "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny",
        "-kernel", str(kernel), "-initrd", str(TOOLS / "initrd.gz"),
        "-append", "console=ttyAMA0 root=/dev/vda rw panic=1",
        "-drive", f"file={disk},format=raw,if=none,id=rootdisk",
        "-device", "virtio-blk-device,drive=rootdisk",
        "-netdev", "user,id=net,hostfwd=tcp:127.0.0.1:2375-:2375",
        "-device", "virtio-net-device,netdev=net",
    ]
    with log.open("wb") as console:
        vm = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT)
        reader = threading.Thread(target=capture_console, args=(vm, console), daemon=True)
        reader.start()
        try:
            wait_for_docker(vm, log)
            record = json.loads((TOOLS / "emulation.json").read_text())
            record["qemu_version"] = subprocess.check_output(
                ["qemu-system-arm", "--version"], text=True).splitlines()[0]
            record["runner_rootfs"] = json.loads(
                Path("/usr/share/arch-docker-images/provenance.json").read_text())
            record["guest_rootfs"] = json.loads((TOOLS / "guest-rootfs.json").read_text())
            record["guest_docker_security"] = "ARM kernel seccomp enabled; normal pacman runtime sandbox."
            (TOOLS / "execution.json").write_text(json.dumps(record, indent=2) + "\n")
            env = dict(os.environ, DOCKER_HOST="tcp://127.0.0.1:2375",
                       BUILD_EXECUTION="emulated", BUILD_EMULATION="system",
                       BUILD_EMULATION_RECORD=str(TOOLS / "execution.json"))
            run("/project/scripts/build.sh", "/output/images", "armv7h", env=env, timeout=100 * 60)
            for name in ("base.tar.gz", "base.id", "base-devel.tar.gz", "base-devel.id",
                         "provenance.json", "checksums.json"):
                shutil.move(OUTPUT / "images" / name, OUTPUT / name)
        finally:
            vm.terminate()
            try:
                vm.wait(timeout=20)
            except subprocess.TimeoutExpired:
                vm.kill()
                vm.wait()
            reader.join(timeout=20)
            vm.stdout.close()
            with log.open("rb") as stream:
                stream.seek(max(0, log.stat().st_size - 8192))
                print(stream.read().decode(errors="replace"), flush=True)


if __name__ == "__main__":
    main()
