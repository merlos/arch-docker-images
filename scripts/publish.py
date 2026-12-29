#!/usr/bin/env python3
"""Publish tested partial indexes; monthly retries are add-only by default.

Never executes an image. Registry reads fail closed on authentication/network
errors. Only immutable digests from verified artifacts or signed prior indexes
can be included in a release.
"""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import artifacts
from architectures import TARGETS, release_month, target

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "merlos/arch-docker-images"
IMAGES = ("ghcr.io/merlos/archlinux", "ghcr.io/merlos/archlinuxarm")
VARIANTS = ("base", "base-devel")
IDENTITY = f"https://github.com/{REPOSITORY}/.github/workflows/publish.yml@refs/heads/main"
MONTH_ANNOTATION = "org.arch-docker-images.release-month"
OCI_INDEX = "application/vnd.oci.image.index.v1+json"
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")


def run(*command, input=None):
    result = subprocess.run(command, input=input, capture_output=True, text=True, timeout=1800)
    if result.returncode:
        raise RuntimeError(f"{command[0]} {command[1]} failed: {result.stderr[:2000]}")
    return result.stdout


def read_manifest(reference):
    result = subprocess.run(
        ["docker", "buildx", "imagetools", "inspect", "--raw", reference],
        capture_output=True, text=True, timeout=120)
    if result.returncode:
        # Never interpret an authorization or transport failure as a missing tag.
        if (re.search(r"unauthorized|denied|timeout|tls|connection|404 page", result.stderr, re.I)
                or not re.search(r"manifest unknown|name unknown|no such manifest|:\s*not found\b",
                                 result.stderr, re.I)):
            raise RuntimeError(f"Registry preflight failed for {reference}: {result.stderr[:1000]}")
        return None
    return json.loads(result.stdout)


def manifest_digest(reference):
    # The verbose inspect exposes the registry's digest, not a locally reserialized JSON hash.
    output = run("docker", "buildx", "imagetools", "inspect", reference,
                 "--format", "{{json .Manifest}}")
    digest = json.loads(output)["digest"]
    if not DIGEST.fullmatch(digest):
        raise RuntimeError("invalid registry digest")
    return digest


def platform_name(descriptor):
    platform = descriptor["platform"]
    name = platform["os"] + "/" + platform["architecture"]
    # OCI's explicit arm64/v8 is equivalent to Docker's linux/arm64.
    if platform.get("variant") and not (platform["architecture"] == "arm64"
                                       and platform["variant"] == "v8"):
        name += "/" + platform["variant"]
    return name


def index_members(value):
    if value is None:
        return {}
    if value.get("mediaType") not in (
            "application/vnd.oci.image.index.v1+json",
            "application/vnd.docker.distribution.manifest.list.v2+json"):
        raise RuntimeError("monthly release must be a multi-platform index")
    members = {}
    allowed = {v["platform"] for v in TARGETS.values() if "blocked" not in v}
    for descriptor in value["manifests"]:
        platform = platform_name(descriptor)
        if platform not in allowed or platform in members or not DIGEST.fullmatch(descriptor["digest"]):
            raise RuntimeError("unexpected, duplicate or invalid index platform")
        members[platform] = descriptor["digest"]
    if not members:
        raise RuntimeError("empty release index")
    return members


def merge_members(existing, additions, refresh=False):
    result = dict(existing)
    for platform, digest in additions.items():
        if refresh or platform not in result:
            result[platform] = digest
    return result


def verify_signature(reference):
    run("cosign", "verify", "--certificate-identity", IDENTITY,
        "--certificate-oidc-issuer", "https://token.actions.githubusercontent.com", reference)


def verify_artifacts(directory):
    if directory.is_symlink() or not directory.is_dir():
        raise RuntimeError("artifact directory must be a real directory")
    found = {}
    for child in sorted(directory.iterdir()):
        if not child.name.startswith("tested-images-"):
            raise RuntimeError("unexpected artifact directory")
        architecture = child.name.removeprefix("tested-images-")
        selected = target(architecture)
        if child.is_symlink() or not child.is_dir():
            raise RuntimeError("artifact must be a real directory")
        checksums = {name: artifacts.digest(child / name) for name in artifacts.FILES}
        artifacts.check_metadata(child)
        manifest = child / "checksums.json"
        if manifest.is_symlink() or not manifest.is_file() or json.loads(manifest.read_text()) != checksums:
            raise RuntimeError("artifact checksum manifest mismatch")
        record = json.loads((child / "provenance.json").read_text())
        if record.get("architecture") != architecture or record["platform"] != selected["platform"]:
            raise RuntimeError("artifact architecture does not match its directory")
        found[architecture] = child
    if not found:
        raise RuntimeError("No architecture passed both variant builds/tests; nothing will be published.")
    return found


def immutable_absent(reference):
    if read_manifest(reference) is not None:
        raise RuntimeError(f"Refusing to overwrite existing immutable image tag: {reference}")


def sign_and_attest(reference, predicate, directory, name):
    path = directory / f"{name}.json"
    path.write_text(json.dumps(predicate, indent=2) + "\n")
    run("cosign", "sign", "--yes", reference)
    run("cosign", "attest", "--yes", "--type", "https://slsa.dev/provenance/v1",
        "--predicate", str(path), reference)


def publish_child(image, architecture, variant, directory, release, work):
    selected = target(architecture)
    reference = f"{image}:{variant}-{architecture}-{release}"
    immutable_absent(reference)
    expected = (directory / f"{variant}.id").read_text().strip()
    run("docker", "load", "--input", str(directory / f"{variant}.tar.gz"))
    inspected = json.loads(run("docker", "image", "inspect", expected))[0]
    actual = platform_name({"platform": {"os": inspected["Os"],
                                         "architecture": inspected["Architecture"],
                                         "variant": inspected.get("Variant", "")}})
    if actual != selected["platform"] or inspected["Id"] != expected:
        raise RuntimeError("loaded image platform/identity mismatch")
    run("docker", "tag", expected, reference)
    run("docker", "push", reference)
    digest = manifest_digest(reference)
    pinned = image + "@" + digest
    value = read_manifest(pinned)
    if value is None or value.get("config", {}).get("digest") != expected:
        raise RuntimeError("pushed manifest does not identify the tested image configuration")
    predicate = json.loads(run("python3", str(ROOT / "scripts/provenance.py"),
                               str(directory / "provenance.json"), variant))
    sign_and_attest(pinned, predicate, work, f"{variant}-{architecture}")
    return digest


def index_predicate(image, variant, month, members, release):
    return {
        "buildDefinition": {
            "buildType": f"https://github.com/{REPOSITORY}/blob/{os.environ['GITHUB_SHA']}/SPEC.md",
            "externalParameters": {"variant": variant, "releaseMonth": month},
            "internalParameters": {"platformDigests": members, "partialRelease": True,
                                   "releaseRevision": release},
            "resolvedDependencies": [
                {"uri": image + "@" + digest, "digest": {"sha256": digest.removeprefix("sha256:")}}
                for digest in members.values()
            ],
        },
        "runDetails": {
            "builder": {"id": IDENTITY},
            "metadata": {"invocationId": f"https://github.com/{REPOSITORY}/actions/runs/{os.environ['GITHUB_RUN_ID']}"},
        },
    }


def create_index(reference, image, members, month):
    # Docker load/push can produce Docker-format children. Buildx chooses a
    # Docker manifest list for those children and rejects index annotations.
    # Resolve descriptors without publishing, then wrap the unchanged children
    # in an OCI index. OCI indexes may reference Docker-format manifests.
    value = json.loads(run("docker", "buildx", "imagetools", "create", "--dry-run",
                           "--prefer-index=true",
                           *(image + "@" + digest for digest in members.values())))
    if value.get("schemaVersion") != 2 or index_members(value) != members:
        raise RuntimeError("resolved index does not match the intended platform set")
    value["mediaType"] = OCI_INDEX
    value.setdefault("annotations", {})[MONTH_ANNOTATION] = month
    payload = json.dumps(value, indent=2) + "\n"
    expected = "sha256:" + hashlib.sha256(payload.encode()).hexdigest()
    run("regctl", "manifest", "put", "--content-type", OCI_INDEX, reference, input=payload)
    if manifest_digest(reference) != expected:
        raise RuntimeError("published index digest does not match the intended OCI index")
    pinned = image + "@" + expected
    value = read_manifest(pinned)
    if (index_members(value) != members
            or value.get("mediaType") != OCI_INDEX
            or value.get("annotations", {}).get(MONTH_ANNOTATION) != month):
        raise RuntimeError("published index does not match the intended platform set/month")
    return pinned


def move_alias(reference, pinned):
    run("docker", "buildx", "imagetools", "create", "--tag", reference, pinned)
    if manifest_digest(reference) != pinned.split("@")[1]:
        raise RuntimeError("release alias digest mismatch")


def latest_allowed(value, month, current_month):
    # Legacy convenience manifests have no month. A historical backfill must
    # never replace them; current releases may migrate them to annotated indexes.
    existing_month = (value or {}).get("annotations", {}).get(MONTH_ANNOTATION)
    if existing_month:
        return month >= release_month(existing_month)
    return month >= current_month


def publish_repository(image, found, month, refresh, release, work):
    for variant in VARIANTS:
        immutable_absent(f"{image}:{variant}-{release}")
    prior, old, additions = {}, {}, {variant: {} for variant in VARIANTS}
    for variant in VARIANTS:
        monthly = f"{image}:{variant}-{month}"
        prior[variant] = read_manifest(monthly)
        if prior[variant] is not None:
            pinned_prior = image + "@" + manifest_digest(monthly)
            verify_signature(pinned_prior)
            prior[variant] = read_manifest(pinned_prior)
            if prior[variant] is None:
                raise RuntimeError("signed prior index disappeared")
            if prior[variant].get("annotations", {}).get(MONTH_ANNOTATION) != month:
                raise RuntimeError("monthly index annotation mismatch")
        old[variant] = index_members(prior[variant])
        for digest in old[variant].values():
            verify_signature(image + "@" + digest)
    # A failed alias update may leave variants with different sets. Repair them
    # using incoming complete architecture pairs; never silently drop a platform.
    for architecture, directory in found.items():
        platform = target(architecture)["platform"]
        if not refresh and all(platform in old[variant] for variant in VARIANTS):
            continue
        for variant in VARIANTS:
            additions[variant][platform] = publish_child(
                image, architecture, variant, directory, release, work)
    merged = {variant: merge_members(old[variant], additions[variant], refresh) for variant in VARIANTS}
    if not merged["base"] or set(merged["base"]) != set(merged["base-devel"]):
        raise RuntimeError("release requires matching nonempty variant platform sets")
    pinned = {}
    for variant in VARIANTS:
        reference = f"{image}:{variant}-{release}"
        immutable_absent(reference)
        pinned[variant] = create_index(reference, image, merged[variant], month)
        sign_and_attest(pinned[variant], index_predicate(image, variant, month, merged[variant], release),
                        work, f"{variant}-index")
    # Both immutable revisions are signed before any alias moves. Registry tag
    # updates are not atomic; immutable revision tags are the consistent pair.
    for variant in VARIANTS:
        alias = f"{image}:{variant}-{month}"
        move_alias(alias, pinned[variant])
    move_alias(f"{image}:{month}", pinned["base"])
    current = datetime.now(timezone.utc).strftime("%Y-%m")
    # Evaluate both aliases before moving either one.
    latest = {variant: read_manifest(f"{image}:{variant}") for variant in VARIANTS}
    if all(latest_allowed(latest[variant], month, current) for variant in VARIANTS):
        for variant in VARIANTS:
            move_alias(f"{image}:{variant}", pinned[variant])
    with tempfile.TemporaryDirectory(prefix="anonymous-registry-") as config:
        for variant in VARIANTS:
            try:
                run("docker", "--config", config, "manifest", "inspect", pinned[variant])
            except RuntimeError as error:
                raise RuntimeError(f"Images were pushed and signed, but anonymous access failed for {image}. "
                                   "Set the GHCR package visibility to Public; do not overwrite immutable tags.") from error
    expected = {value["platform"] for value in TARGETS.values()
                if image != IMAGES[1] or value["distribution"] == "Arch Linux ARM"}
    missing = sorted(expected - set(merged["base"]))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as output:
            output.write(f"### {image} — {month}\n")
            for variant in VARIANTS:
                output.write(f"- `{variant}`: `{pinned[variant]}`\n")
            output.write(f"- Included: {', '.join(sorted(merged['base']))}\n")
            output.write(f"- Missing/gated: {', '.join(missing) or 'none'}\n")
    print(f"{image}: published signed, anonymously accessible partial release {month}; missing: {missing}")


def main():
    operation, path = sys.argv[1:]
    found = verify_artifacts(Path(path))
    if operation == "verify":
        print("All available architecture artifacts verified; absent architectures are allowed.")
        return
    if operation != "publish":
        raise ValueError("operation must be verify or publish")
    if (os.environ.get("GITHUB_REPOSITORY") != REPOSITORY
            or os.environ.get("GITHUB_REF") != "refs/heads/main"
            or os.environ.get("GITHUB_EVENT_NAME") not in ("push", "schedule", "workflow_dispatch")):
        raise RuntimeError("publication is restricted to trusted main-branch events")
    month = release_month(os.environ["RELEASE_MONTH"])
    release = f"{os.environ['GITHUB_SHA']}-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
    if not re.fullmatch(r"[a-f0-9]{40}-[0-9]+-[0-9]+", release):
        raise RuntimeError("invalid immutable release identity")
    refresh_value = os.environ.get("REFRESH_PLATFORMS", "false")
    if refresh_value not in ("true", "false"):
        raise RuntimeError("invalid refresh option")
    with tempfile.TemporaryDirectory(prefix="arch-publication-") as temp:
        for image in IMAGES:
            selected = {name: directory for name, directory in found.items()
                        if image != IMAGES[1] or target(name)["distribution"] == "Arch Linux ARM"}
            if selected:
                publish_repository(image, selected, month, refresh_value == "true", release, Path(temp))


if __name__ == "__main__":
    main()
