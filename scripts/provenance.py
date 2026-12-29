#!/usr/bin/env python3
"""Create a SLSA v1 predicate for the tested image's upstream verification."""
import json
import os
from pathlib import Path
import sys

record = json.loads(Path(sys.argv[1]).read_text())
variant = sys.argv[2]
if variant not in ("base", "base-devel"):
    raise RuntimeError("unknown image variant")
repository = os.environ["GITHUB_REPOSITORY"]
commit = os.environ["GITHUB_SHA"]
workflow = f"https://github.com/{repository}/.github/workflows/publish.yml@refs/heads/main"
dependencies = []
if record.get("bootstrap_method") == "signed-packages":
    for package in record["packages"]:
        dependencies.extend([
            {"uri": package["url"], "digest": {"sha256": package["sha256"]}},
            {"uri": package["signature_url"], "digest": {"sha256": package["signature_sha256"]}},
        ])
else:
    dependencies = [
        {"uri": record["rootfs_url"], "digest": {"sha256": record["rootfs_sha256"]}},
        {"uri": record["signature_url"], "digest": {"sha256": record["signature_sha256"]}},
    ]
if "emulation" in record:
    for package in record["emulation"]["kernel_packages"]:
        dependencies.extend([
            {"uri": package["url"], "digest": {"sha256": package["sha256"]}},
            {"uri": package["signature_url"], "digest": {"sha256": package["signature_sha256"]}},
        ])
    for field in ("runner_rootfs", "guest_rootfs"):
        rootfs = record["emulation"][field]
        dependencies.extend([
            {"uri": rootfs["rootfs_url"], "digest": {"sha256": rootfs["rootfs_sha256"]}},
            {"uri": rootfs["signature_url"], "digest": {"sha256": rootfs["signature_sha256"]}},
        ])
value = {
    "buildDefinition": {
        "buildType": f"https://github.com/{repository}/blob/{commit}/SPEC.md",
        "externalParameters": {"platform": record["platform"], "variant": variant},
        "internalParameters": {"upstreamVerification": record},
        "resolvedDependencies": [
            {"uri": f"git+https://github.com/{repository}@{commit}", "digest": {"gitCommit": commit}},
            *dependencies,
        ],
    },
    "runDetails": {
        "builder": {"id": workflow},
        "metadata": {"invocationId": f"https://github.com/{repository}/actions/runs/{os.environ['GITHUB_RUN_ID']}"},
    },
}
print(json.dumps(value, indent=2))
